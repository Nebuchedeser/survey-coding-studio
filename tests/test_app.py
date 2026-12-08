"""Exercise the Streamlit review flow with deterministic streamed replies."""

import csv
import io
import json
from pathlib import Path
from threading import Event
from time import monotonic, sleep
import unittest
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

from survey_studio import Category, ModelConnectionError, ModelError, Suggestion

APP = Path(__file__).resolve().parents[1] / "app.py"


class AppTests(unittest.TestCase):
    def setUp(self):
        self.app = AppTest.from_file(str(APP), default_timeout=90).run()
        self.button("Load the 100-response demo").click().run()
        self.assertFalse(self.app.exception)

    def button(self, label):
        return next(widget for widget in self.app.button if widget.label == label)

    def selectbox(self, label):
        return next(widget for widget in self.app.selectbox if widget.label == label)

    def wait_for_batch(self, batch):
        deadline = monotonic() + 3
        while batch.snapshot().active and monotonic() < deadline:
            sleep(0.01)
        self.assertFalse(batch.snapshot().active)

    def test_stream_review_export_and_score_independence(self):
        def reply(response, codebook, **kwargs):
            yield json.dumps({
                "code": codebook[0].code,
                "evidence": response.text[:18],
                "rationale": "The quote identifies a service concern.",
            })

        with patch("survey_studio.stream_suggestion", side_effect=reply):
            self.button("Stream a suggestion").click().run()
        self.assertFalse(self.app.exception)
        first = self.app.session_state.dataset[0][0]
        self.assertEqual(self.app.session_state.suggestions[first.id].code, "01")
        self.assertEqual(self.app.metric[1].value, "1")
        self.button("Accept and next").click().run()
        self.assertEqual(self.app.session_state.review[first.id], "01")
        self.assertEqual(self.selectbox("Response ID").value, "0002")
        self.selectbox("Response ID").select(first.id).run()
        # A browser sends a form's selection and submit event in the same rerun.
        self.selectbox("Reviewer code").select("02")
        self.button("Save and next").click().run()
        self.assertFalse(self.app.exception)
        self.assertEqual(self.app.session_state.review[first.id], "02")
        self.assertEqual(self.app.session_state.suggestions[first.id].code, "01")
        rows = self.app.dataframe[-1].value
        self.assertEqual(rows.iloc[0]["id"], first.id)
        self.assertEqual(rows.iloc[0]["final_code"], "02")
        self.assertEqual(rows.iloc[1]["final_code"], "")
        summary = self.app.dataframe[-2].value
        self.assertEqual(summary.iloc[0]["Code"], "02")
        self.assertEqual(summary.iloc[0]["Reviewed answers"], 1)

    def test_transport_failure_allows_manual_review(self):
        with patch("survey_studio.stream_suggestion", side_effect=ModelConnectionError("Server offline.")):
            self.button("Stream a suggestion").click().run()
        self.assertFalse(self.app.exception)
        self.assertTrue(any("Server offline." in item.value for item in self.app.warning))
        self.selectbox("Reviewer code").select("03")
        self.button("Save and next").click().run()
        rows = self.app.dataframe[-1].value
        self.assertEqual(rows.iloc[0]["model_status"], "failed")
        self.assertEqual(rows.iloc[0]["final_code"], "03")

    def test_codebook_draft_only_changes_coding_after_approval(self):
        state = self.app.session_state
        responses, original, gold, _ = state.dataset
        state.review["0001"] = "04"
        state.suggestions["0002"] = Suggestion("04", responses[1].text[:10], "test")
        added = Category("11", "Failed online payment", "Card payment failed during checkout.")
        prompt = "Add a code for failed online payments."
        with patch("survey_studio._stream_model") as model:
            model.return_value = [json.dumps({
                "updates": [],
                "additions": [{"label": added.label, "description": added.description}],
            })]
            self.app.chat_input[0].set_value(prompt).run()
            self.assertEqual(state.dataset[1], original)
            self.assertIn("0002", state.suggestions)
            self.button("Discard draft").click().run()
            self.assertEqual(state.dataset[1], original)
            self.app.chat_input[0].set_value(prompt).run()
            self.button("Apply changes").click().run()

        self.assertFalse(self.app.exception)
        self.assertEqual(state.dataset[1], [*original, added])
        self.assertEqual(state.dataset[2], gold)
        self.assertEqual(state.review, {"0001": "04"})
        self.assertEqual(state.suggestions, {})
        self.assertTrue(any("Evaluation is paused" in item.value for item in self.app.info))

    def test_clear_targets_the_rendered_row_even_when_filter_changes(self):
        state = self.app.session_state
        state.review.update({"0001": "01", "0002": "02"})
        state.failures.update({"0001": "retrying", "0002": "failed"})
        self.selectbox("Review queue").select("Failed suggestions").run()
        self.assertEqual(self.selectbox("Response ID").value, "0001")
        # A retry succeeds between displaying the button and handling its click.
        del state.failures["0001"]
        self.button("Clear reviewer code").click().run()
        self.assertFalse(self.app.exception)
        self.assertEqual(state.review, {"0002": "02"})
        self.assertEqual(self.selectbox("Response ID").value, "0002")

    def test_single_then_batch_uses_five_new_responses(self):
        def result(row, book, question):
            return Suggestion(book[0].code, row.text[:8], "test")

        with patch("survey_studio.generate_suggestion", side_effect=result) as model:
            self.button("Stream a suggestion").click().run()
            self.button("Start background coding").click().run()
            if self.app.session_state.batch:
                self.wait_for_batch(self.app.session_state.batch)
        self.assertEqual([call.args[0].id for call in model.call_args_list],
                         [f"{i:04d}" for i in range(1, 7)])

    def test_download_includes_finished_worker_without_refresh(self):
        release = Event()

        def result(row, book, question):
            if not release.wait(5):
                raise RuntimeError("The test did not release the batch.")
            return Suggestion(book[0].code, row.text[:8], "test")

        with patch("survey_studio.generate_suggestion", side_effect=result), patch("streamlit.download_button") as button:
            try:
                self.button("Start background coding").click().run()
                batch = self.app.session_state.batch
                download = button.call_args.args[1]
                self.assertFalse(self.app.exception)
            finally:
                release.set()
            self.wait_for_batch(batch)
            rows = list(csv.DictReader(io.StringIO(download().decode("utf-8-sig"))))
        self.assertEqual([r["id"] for r in rows if r["model_status"] == "valid"],
                         [f"{i:04d}" for i in range(1, 6)])
        self.assertTrue(all(r["final_code"] == "" for r in rows))

    def test_selected_batch_size_runs_in_background_while_reviewing(self):
        entered = Event()
        release = Event()

        def reply(response, codebook, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("The test did not release the batch.")
            yield json.dumps({
                "code": codebook[0].code,
                "evidence": response.text[:18],
                "rationale": "The response mentions a service concern.",
            })

        self.button("Skip").click().run()
        self.assertEqual(self.selectbox("Response ID").value, "0002")
        self.selectbox("Batch size").select(10).run()
        with patch("survey_studio.stream_suggestion", side_effect=reply) as stream:
            try:
                self.button("Start background coding").click().run()
                self.assertTrue(entered.wait(2))
                batch = self.app.session_state.batch
                self.assertTrue(batch.snapshot().active)
                self.selectbox("Reviewer code").select("02")
                self.button("Save and next").click().run()
                self.assertEqual(self.app.session_state.review, {"0002": "02"})
                self.assertEqual(self.selectbox("Response ID").value, "0003")
            finally:
                release.set()
            self.wait_for_batch(batch)
            self.button("Refresh queue").click().run()
        self.assertFalse(self.app.exception)
        self.assertEqual(stream.call_count, 10)
        self.assertEqual(list(self.app.session_state.suggestions), [f"{i:04d}" for i in range(2, 12)])
        self.selectbox("Review queue").select("Ready to review").run()
        self.assertEqual(self.selectbox("Response ID").options, [f"{i:04d}" for i in range(3, 12)])

    def test_failed_rows_can_be_retried_without_reprocessing_ready_rows(self):
        first_call = Event()
        release = Event()

        def reply(response, codebook, **kwargs):
            if response.id == "0001" and not first_call.is_set():
                first_call.set()
                if not release.wait(5):
                    raise RuntimeError("The test did not release the batch.")
                raise ModelError("Invalid suggestion.")
            yield json.dumps({
                "code": codebook[0].code,
                "evidence": response.text[:18],
                "rationale": "The response mentions a service concern.",
            })

        with patch("survey_studio.stream_suggestion", side_effect=reply) as stream:
            try:
                self.button("Start background coding").click().run()
                self.assertTrue(first_call.wait(2))
                batch = self.app.session_state.batch
            finally:
                release.set()
            self.wait_for_batch(batch)
            self.selectbox("Review queue").select("Failed suggestions").run()
            self.assertEqual(self.selectbox("Response ID").options, ["0001"])
            self.button("Retry failed suggestions").click().run()
            retry = self.app.session_state.batch
            if retry is not None:
                self.wait_for_batch(retry)
                self.button("Refresh queue").click().run()
        self.assertFalse(self.app.exception)
        self.assertEqual([call.args[0].id for call in stream.call_args_list], [
            "0001", "0002", "0003", "0004", "0005", "0001",
        ])
        self.assertEqual(self.app.session_state.failures, {})
        self.assertEqual(len(self.app.session_state.suggestions), 5)

    def test_stop_keeps_current_suggestion_and_leaves_rest_pending(self):
        entered = Event()
        release = Event()

        def reply(response, codebook, **kwargs):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("The test did not release the batch.")
            yield json.dumps({
                "code": codebook[0].code,
                "evidence": response.text[:18],
                "rationale": "The response mentions a service concern.",
            })

        with patch("survey_studio.stream_suggestion", side_effect=reply) as stream:
            try:
                self.button("Start background coding").click().run()
                self.assertTrue(entered.wait(2))
                batch = self.app.session_state.batch
                self.button("Stop after current response").click().run()
                self.assertEqual(batch.snapshot().status, "stopping")
            finally:
                release.set()
            self.wait_for_batch(batch)
            self.assertEqual(batch.snapshot().status, "stopped")
            self.button("Refresh queue").click().run()
        self.assertFalse(self.app.exception)
        self.assertEqual(stream.call_count, 1)
        self.assertEqual(list(self.app.session_state.suggestions), ["0001"])
        self.assertEqual(self.app.session_state.failures, {})


if __name__ == "__main__":
    unittest.main()
