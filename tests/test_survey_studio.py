import json
import unittest
import urllib.error
from io import BytesIO
from time import monotonic, sleep
from unittest.mock import patch

from survey_studio import (
    Category,
    ModelConnectionError,
    ModelError,
    Response,
    SuggestionBatch,
    draft_codebook,
    evaluate,
    parse_suggestion,
    read_codebook,
    read_gold,
    read_responses,
    stream_suggestion,
)


CODEBOOK = [
    Category("01", "Waiting", "Time spent queuing"),
    Category("02", "Clarity", "Clear information about requirements"),
]
RESPONSE = Response("0001", "The queue was long.")


class CSVTests(unittest.TestCase):
    def test_bom_multiline_and_leading_zeros(self):
        responses = read_responses('id,text\r\n0001,"Line one,\r\nline two"\r\n'.encode("utf-8-sig"))
        codebook = read_codebook(b"code,label,description\n01,Waiting,Time in line\n")
        self.assertEqual(responses, [Response("0001", "Line one,\r\nline two")])
        self.assertEqual(codebook[0].code, "01")
        self.assertEqual(read_gold(b"id,code\n0001,01\n", responses, codebook), {"0001": "01"})

    def test_bad_csv_is_rejected(self):
        for data in (
            b"id,id,text\n0001,0001,Hello\n",
            b"id,text\n0001,Hello\n0001,Bye\n",
            b"id,text\n0001,Hello,extra\n",
            b"id,text\n0001\n",
            b"id,text\n0001,  \n",
            b"id,text\n0001,\"unterminated",
            b"id,text\n",
            b"id,text\n0001,\x00\n",
            b"id,text\n0001,\xff\n",
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                read_responses(data)

    def test_unknown_reference_id_code_and_duplicate(self):
        for data in (
            b"id,code\n1,01\n",
            b"id,code\n0001,1\n",
            b"id,code\n0001,01\n0001,02\n",
        ):
            with self.subTest(data=data), self.assertRaises(ValueError):
                read_gold(data, [RESPONSE], CODEBOOK)


class ModelTests(unittest.TestCase):
    def test_parse_valid_output(self):
        suggestion = parse_suggestion(
            '{"code":"01","evidence":"queue was long","rationale":"A long queue indicates a wait."}',
            RESPONSE,
            CODEBOOK,
        )
        self.assertEqual(suggestion.code, "01")
        self.assertEqual(suggestion.evidence, "queue was long")

    def test_reject_wrong_codes_fabrication_and_invalid_objects(self):
        for raw in (
            '{"code":"1","evidence":"queue","rationale":"Wait"}',
            '{"code":1,"evidence":"queue","rationale":"Wait"}',
            '{"code":"01","evidence":"ten-minute queue","rationale":"Wait"}',
            '{"code":"01","evidence":"queue","rationale":" "}',
            '{"code":"01","code":"02","evidence":"queue","rationale":"Wait"}',
            '{"code":"01","evidence":"queue","rationale":"Wait","extra":true}',
            r'{"code":"01","evidence":"queue","rationale":"Wait\ud800"}',
            r'{"code":"01","evidence":"queue","rationale":"Wait\u0000"}',
            '["01","queue","Wait"]',
            '```json\n{"code":"01","evidence":"queue","rationale":"Wait"}\n```',
        ):
            with self.subTest(raw=raw), self.assertRaises(ModelError):
                parse_suggestion(raw, RESPONSE, CODEBOOK)

    @patch("survey_studio.urllib.request.build_opener")
    def test_sse_chunks_and_request(self, opener):
        opener.return_value.open.return_value = BytesIO(
            b': comment\n\n'
            b'data: {"choices":[{"delta":{"role":"assistant"}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":"abc"}}]}\n\n'
            b'data: {"choices":[{"delta":{"content":"def"}}]}\n\n'
            b'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
            b'data: [DONE]\n\n'
        )
        self.assertEqual(
            list(stream_suggestion(
                RESPONSE, CODEBOOK, base_url="http://local/v1/", model="local-model",
                question="What should we improve?",
            )),
            ["abc", "def"],
        )
        request = opener.return_value.open.call_args.args[0]
        self.assertEqual(request.full_url, "http://local/v1/chat/completions")
        payload = json.loads(request.data)
        self.assertEqual(payload["model"], "local-model")
        self.assertTrue(payload["stream"])
        supplied_data = json.loads(payload["messages"][1]["content"])
        self.assertEqual(supplied_data["response"], RESPONSE.text)
        self.assertEqual(supplied_data["question"], "What should we improve?")
        self.assertNotIn(RESPONSE.id, payload["messages"][1]["content"])

    @patch("survey_studio.urllib.request.build_opener")
    def test_incomplete_empty_malformed_or_truncated_stream(self, opener):
        for data in (
            b'data: {"choices":[{"delta":{"content":"partial"}}]}\n',
            b'data: [DONE]\n',
            b'data: invalid json\n',
            b'data: {"error":{"message":"unavailable"}}\n',
            b'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n',
        ):
            with self.subTest(data=data), self.assertRaises(ModelError):
                opener.return_value.open.return_value = BytesIO(data)
                list(stream_suggestion(RESPONSE, CODEBOOK))

    @patch("survey_studio.urllib.request.build_opener")
    def test_unavailable_server_has_actionable_error(self, opener):
        opener.return_value.open.side_effect = urllib.error.URLError("connection refused")
        with self.assertRaisesRegex(ModelConnectionError, "Check that the model is running"):
            list(stream_suggestion(RESPONSE, CODEBOOK))

    @patch("survey_studio._stream_model")
    def test_codebook_edits_keep_existing_ids_and_assign_new_ones(self, model):
        model.return_value = [json.dumps({
            "updates": [{"code": "02", "label": "Clarity", "description": "Unclear fee instructions."}],
            "additions": [{"label": "Failed payment", "description": "Payments rejected at checkout."}],
        })]
        draft = draft_codebook("Add detail for online transactions.", CODEBOOK, "What should improve?")
        self.assertEqual(draft, [
            CODEBOOK[0],
            Category("02", "Clarity", "Unclear fee instructions."),
            Category("03", "Failed payment", "Payments rejected at checkout."),
        ])
        self.assertEqual(set(model.call_args.args[1]), {"request", "question", "codebook", "available_slots"})

    @patch("survey_studio._stream_model")
    def test_codebook_draft_rejects_bad_codes_and_excess_additions(self, model):
        update = {"code": "99", "label": "New", "description": "Some details."}
        model.return_value = [json.dumps({"updates": [update], "additions": []})]
        with self.assertRaisesRegex(ModelError, "unknown or repeated"):
            draft_codebook("Edit a code.", CODEBOOK, "")
        model.return_value = [json.dumps({"updates": [], "additions": [
            {"label": str(i), "description": "A new category."} for i in range(19)
        ]})]
        with self.assertRaisesRegex(ModelError, "at most 20"):
            draft_codebook("Add many codes.", CODEBOOK, "")

    @patch("survey_studio.urllib.request.build_opener")
    def test_context_limit_fails_only_the_oversized_row(self, opener):
        refusal = urllib.error.HTTPError(
            "http://local", 400, "Bad request", {}, BytesIO(b'{"error":{"type":"exceed_context_size_error"}}')
        )
        answer = json.dumps({"code": "01", "evidence": "queue", "rationale": "Waiting."})
        event = {"choices": [{"delta": {"content": answer}, "finish_reason": "stop"}]}
        opener.return_value.open.side_effect = [refusal, BytesIO(f"data: {json.dumps(event)}\n".encode())]
        batch = SuggestionBatch([Response("long", "long response"), RESPONSE], CODEBOOK, "Question")
        deadline = monotonic() + 3
        while batch.snapshot().active and monotonic() < deadline:
            sleep(0.01)
        snapshot = batch.snapshot()
        self.assertEqual(snapshot.status, "completed")
        self.assertIn("Shorten", snapshot.failures["long"])
        self.assertEqual(snapshot.suggestions[RESPONSE.id].code, "01")


class EvaluationTests(unittest.TestCase):
    def test_invalid_and_missing_are_scored_as_misses(self):
        gold = {"1": "01", "2": "02", "3": "01", "4": "02", "5": "02", "6": "01"}
        predictions = {"1": "01", "2": "01", "3": None, "4": "99", "6": "01", "extra": "02"}
        scores = evaluate(gold, predictions, CODEBOOK)
        self.assertEqual(scores.labels, ("01", "02", "Invalid", "Unattempted"))
        self.assertEqual(scores.matrix, ((2, 0, 1, 0), (1, 0, 1, 1)))
        self.assertEqual((scores.total, scores.attempted, scores.valid, scores.correct), (6, 5, 3, 2))
        self.assertEqual((scores.invalid, scores.unattempted), (2, 1))
        self.assertAlmostEqual(scores.accuracy, 2 / 6)
        self.assertAlmostEqual(scores.valid_accuracy, 2 / 3)
        self.assertAlmostEqual(scores.per_code[0].precision, 2 / 3)
        self.assertAlmostEqual(scores.per_code[0].recall, 2 / 3)
        self.assertAlmostEqual(scores.macro_f1, 1 / 3)

    def test_empty_reference_has_zero_scores(self):
        scores = evaluate({}, {}, CODEBOOK)
        self.assertEqual(scores.accuracy, 0)
        self.assertEqual(scores.valid_accuracy, 0)
        self.assertEqual(scores.macro_f1, 0)


if __name__ == "__main__":
    unittest.main()
