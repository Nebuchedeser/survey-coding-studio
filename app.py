"""Streamlit interface for assisted coding of one open-ended survey question."""

import csv
import io
from collections import Counter
from dataclasses import asdict
from pathlib import Path

import plotly.graph_objects as go
import streamlit as st

from survey_studio import (
    ModelError,
    SuggestionBatch,
    draft_codebook,
    evaluate,
    generate_suggestion,
    read_codebook,
    read_gold,
    read_responses,
)

DATA = Path(__file__).resolve().parent / "data"
DEMO_QUESTION = "Thinking about your most recent use of a fictional public service centre, what one thing should we improve?"
BATCH_SIZES = (5, 10, 25, 50, 100)
QUEUE_FILTERS = (
    "All responses", "Ready to review", "Waiting for a suggestion",
    "Failed suggestions", "Reviewed",
)


def load_dataset(responses_csv, codebook_csv, gold_csv, question):
    responses = read_responses(responses_csv)
    codebook = read_codebook(codebook_csv)
    gold = read_gold(gold_csv, responses, codebook) if gold_csv is not None else {}
    batch = st.session_state.get("batch")
    if batch is not None:
        batch.stop()
    st.session_state.dataset = (responses, codebook, gold, question)
    st.session_state.suggestions = {}
    st.session_state.failures = {}
    st.session_state.review = {}
    st.session_state.batch = None
    st.session_state.batch_report = None
    st.session_state.reference_codebook = tuple(codebook)
    st.session_state.codebook_draft = None
    st.session_state.pop("codebook_notice", None)
    st.session_state.generation = st.session_state.get("generation", 0) + 1


def setup():
    with st.sidebar:
        st.header("Dataset")
        if st.button("Load the 100-response demo", width="stretch"):
            load_dataset(
                (DATA / "responses.csv").read_bytes(),
                (DATA / "codebook.csv").read_bytes(),
                (DATA / "gold.csv").read_bytes(),
                DEMO_QUESTION,
            )
        with st.form("import"):
            st.caption("Upload UTF-8 CSV files for one survey question.")
            question = st.text_input("Survey question (up to 500 characters)", max_chars=500)
            st.caption("Up to 5 MiB per file, 5,000 responses, and 2,000 characters per response. The codebook can have up to 20 categories.")
            responses = st.file_uploader("Responses · id, text", type="csv")
            codebook = st.file_uploader("Codebook · code, label, description", type="csv")
            gold = st.file_uploader("Reference labels · id, code (optional)", type="csv")
            if st.form_submit_button("Load uploaded data"):
                if not responses or not codebook:
                    st.error("Upload a responses CSV and a codebook CSV.")
                else:
                    try:
                        load_dataset(
                            responses.getvalue(),
                            codebook.getvalue(),
                            gold.getvalue() if gold else None,
                            question.strip(),
                        )
                    except ValueError as exc:
                        st.error(str(exc))
        st.caption("Loading a dataset starts a new review. Download your work before switching datasets or closing the session.")


def request_suggestion(response, codebook, question):
    try:
        st.session_state.suggestions[response.id] = generate_suggestion(response, codebook, question)
    except ModelError as error:
        st.session_state.failures[response.id] = str(error)
    else:
        st.session_state.failures.pop(response.id, None)


def collect_batch_results():
    batch = st.session_state.batch
    if batch is None:
        return st.session_state.batch_report
    snapshot = batch.snapshot()
    st.session_state.suggestions.update(snapshot.suggestions)
    st.session_state.failures.update(snapshot.failures)
    for response_id in snapshot.suggestions:
        st.session_state.failures.pop(response_id, None)
    if not snapshot.active:
        st.session_state.batch = None
        st.session_state.batch_report = snapshot
    return snapshot


def show_batch_progress(snapshot):
    ready = len(snapshot.suggestions)
    failed = len(snapshot.failures)
    messages = {
        "running": "Coding in the background",
        "stopping": "Stopping after the current response",
        "stopped": "Batch stopped",
        "completed": "Batch complete",
        "interrupted": "Batch interrupted",
    }
    st.progress(
        (ready + failed) / snapshot.total,
        text=f"{messages[snapshot.status]} · {ready + failed}/{snapshot.total} attempted · {ready} ready · {failed} failed",
    )
    if snapshot.error:
        st.warning(snapshot.error)


@st.fragment(run_every=1)
def live_batch_progress(batch):
    show_batch_progress(batch.snapshot())


def start_batch(responses, codebook, question):
    if st.session_state.batch is None:
        st.session_state.batch = SuggestionBatch(responses, codebook, question)


def batch_controls(batch_candidates, retry, codebook, question, snapshot):
    batch = st.session_state.batch
    size_column, start_column, update_column = st.columns(3, vertical_alignment="bottom")
    size = size_column.selectbox("Batch size", BATCH_SIZES, disabled=batch is not None)
    label = "Retry failed suggestions" if retry else "Start background coding"
    selected = batch_candidates[:size]
    start_column.button(
        label, disabled=batch is not None or not selected, width="stretch",
        on_click=start_batch, args=(selected, codebook, question),
    )
    if snapshot is not None:
        update_column.button("Refresh queue", width="stretch")
    if batch is not None:
        live_batch_progress(batch)
        st.button(
            "Stop after current response", disabled=snapshot.status == "stopping", on_click=batch.stop,
        )
        st.caption("Keep reviewing while coding runs. Refresh the queue to see new suggestions.")
    elif snapshot is not None:
        show_batch_progress(snapshot)


def navigate(next_response):
    st.session_state.next_response = next_response


def save_review(response_id, code, next_response):
    st.session_state.review[response_id] = code
    navigate(next_response)


def clear_review(response_id, code_key):
    st.session_state.review.pop(response_id, None)
    st.session_state[code_key] = None


def save_manual_review(response_id, code_key, next_response):
    code = st.session_state[code_key]
    if code is None:
        st.session_state.review_error = "Choose a category before saving."
    else:
        save_review(response_id, code, next_response)


def review_one(responses, codebook, question, snapshot):
    labels = {category.code: category.label for category in codebook}
    by_id = {response.id: response for response in responses}
    generation = st.session_state.generation
    review = st.session_state.review
    suggestions = st.session_state.suggestions
    failures = st.session_state.failures
    queue_filter = st.selectbox("Review queue", QUEUE_FILTERS, key=f"queue-{generation}")
    response_ids = list(by_id)
    queues = {
        "All responses": response_ids,
        "Ready to review": [i for i in response_ids if i in suggestions and i not in review],
        "Waiting for a suggestion": [
            i for i in response_ids if i not in suggestions and i not in failures and i not in review
        ],
        "Failed suggestions": [i for i in response_ids if i in failures],
        "Reviewed": [i for i in response_ids if i in review],
    }
    visible_ids = queues[queue_filter]
    response_key = f"response-{generation}"
    next_response = st.session_state.pop("next_response", None)
    if next_response in visible_ids:
        st.session_state[response_key] = next_response
    elif st.session_state.get(response_key) not in visible_ids:
        st.session_state[response_key] = visible_ids[0] if visible_ids else None
    current = st.session_state[response_key]
    if current is None:
        ordered_ids = response_ids
    else:
        position = response_ids.index(current)
        ordered_ids = response_ids[position:] + response_ids[:position]
    retry = queue_filter == "Failed suggestions"
    eligible = set(queues["Failed suggestions" if retry else "Waiting for a suggestion"])
    batch_candidates = [by_id[i] for i in ordered_ids if i in eligible]
    batch_controls(batch_candidates, retry, codebook, question, snapshot)
    error = st.session_state.pop("review_error", None)
    if error:
        st.warning(error)
    st.caption(f"{len(visible_ids)} of {len(responses)} responses")
    if not visible_ids:
        st.info("No responses match this filter.")
        return
    selected = st.selectbox("Response ID", visible_ids, key=response_key)
    response = by_id[selected]
    st.text(response.text)

    position = visible_ids.index(selected)
    following = visible_ids[position + 1:] + visible_ids[:position]
    next_pending = next((
        response_id for response_id in following
        if queue_filter != "All responses" or response_id not in review
    ), None)
    single_button, skip_button = st.columns(2)
    if single_button.button(
        "Stream a suggestion", type="primary", key=f"suggest-{generation}-{selected}",
        disabled=selected in suggestions or st.session_state.batch is not None,
    ):
        with st.spinner("Requesting a suggestion from the local model"):
            request_suggestion(response, codebook, question)
        st.rerun()
    skip_button.button(
        "Skip", disabled=next_pending is None, on_click=navigate, args=(next_pending,),
    )

    suggestion = suggestions.get(selected)
    if selected in failures:
        st.warning(failures[selected])
    if suggestion:
        st.markdown("**Model suggestion**")
        st.text(f"{suggestion.code} · {labels[suggestion.code]}")
        st.text(suggestion.evidence)
        st.text(suggestion.rationale)
        st.button(
            "Accept and next", key=f"accept-{generation}-{selected}",
            on_click=save_review, args=(selected, suggestion.code, next_pending),
        )
    code_key = f"code-{generation}-{selected}"
    with st.form(f"review-{generation}-{selected}"):
        st.selectbox(
            "Reviewer code",
            [None, *labels],
            index=1 + list(labels).index(review[selected]) if selected in review else 0,
            format_func=lambda code: f"{code} · {labels[code]}" if code else "Choose a category",
            key=code_key,
        )
        st.form_submit_button(
            "Save and next", on_click=save_manual_review, args=(selected, code_key, next_pending),
        )
    if selected in review:
        st.success(f"Saved reviewer code {review[selected]} · {labels[review[selected]]}")
        st.button(
            "Clear reviewer code", key=f"clear-{generation}-{selected}",
            on_click=clear_review, args=(selected, code_key),
        )


def export_rows(responses, codebook, review, suggestions, failures):
    labels = {category.code: category.label for category in codebook}
    rows = []
    for response in responses:
        suggestion = suggestions.get(response.id)
        reviewer_code = review.get(response.id, "")
        if suggestion:
            model_status = "valid"
        elif response.id in failures:
            model_status = "failed"
        else:
            model_status = "pending"
        rows.append({
            "id": response.id,
            "text": response.text,
            "model_code": suggestion.code if suggestion else "",
            "model_evidence": suggestion.evidence if suggestion else "",
            "model_rationale": suggestion.rationale if suggestion else "",
            "model_status": model_status,
            "final_code": reviewer_code,
            "final_label": labels.get(reviewer_code, ""),
            "review_status": "reviewed" if reviewer_code else "pending",
        })
    return rows


def spreadsheet_value(value):
    # A spreadsheet can interpret survey text starting with these characters as a formula.
    if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
        return "'" + value
    return value


def csv_bytes(rows):
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(rows[0]))
    writer.writeheader()
    for row in rows:
        writer.writerow({key: spreadsheet_value(value) for key, value in row.items()})
    return buffer.getvalue().encode("utf-8-sig")


def codebook_editor(codebook, question):
    state = st.session_state
    busy = state.batch is not None
    if busy:
        st.caption("Stop the coding batch or refresh the queue once it finishes to edit the codebook.")
    if state.pop("codebook_notice", False):
        st.success("Codebook updated. Check saved decisions for responses affected by the new categories.")

    st.caption('Try “Add more specific codes for online transactions.”')
    instruction = st.chat_input("Ask for changes to the codebook", max_chars=800, disabled=busy)
    if instruction and instruction.strip():
        state.codebook_draft = None
        with st.spinner("Drafting codebook changes"):
            try:
                draft = draft_codebook(instruction.strip(), codebook, question)
            except ModelError as error:
                st.warning(str(error))
            else:
                state.codebook_draft = (instruction.strip(), draft)

    pending = state.get("codebook_draft")
    if pending:
        request, draft = pending
        with st.chat_message("user"):
            st.text(request)
        current = {category.code: category for category in codebook}
        st.subheader("Proposed changes")
        st.dataframe([
            {
                "Change": "Edit" if category.code in current else "Add",
                "Code": category.code,
                "Category": category.label,
                "Definition": category.description,
            }
            for category in draft if category != current.get(category.code)
        ], hide_index=True)
        st.caption("Applying clears existing model suggestions. Saved reviewer codes are kept.")
        apply_column, discard_column = st.columns(2)
        if apply_column.button("Apply changes", type="primary", disabled=busy):
            responses, _, gold, question = state.dataset
            state.dataset = (responses, draft, gold, question)
            state.suggestions = {}
            state.failures = {}
            state.batch_report = None
            state.codebook_draft = None
            state.generation += 1
            state.codebook_notice = True
            st.rerun()
        if discard_column.button("Discard draft"):
            state.codebook_draft = None
            st.rerun()

    st.subheader("Current codebook")
    st.dataframe([
        {"Code": category.code, "Category": category.label, "Definition": category.description}
        for category in codebook
    ], hide_index=True)
    st.download_button(
        "Download codebook CSV", csv_bytes([asdict(category) for category in codebook]),
        "codebook.csv", "text/csv", on_click="ignore",
    )


def review_summary(codebook, review):
    if not review:
        st.info("Save a reviewer code to see the category totals.")
        return
    totals = Counter(review.values())
    categories = sorted(codebook, key=lambda category: -totals[category.code])
    st.caption("These counts use the codes you saved.")
    st.dataframe([
        {"Code": category.code, "Category": category.label, "Reviewed answers": totals[category.code]}
        for category in categories
    ], hide_index=True)


def evaluation_panel(gold, codebook):
    if not gold:
        st.info("Load optional reference labels to evaluate model suggestions.")
        return
    predictions = {key: None for key in st.session_state.failures}
    predictions.update({key: value.code for key, value in st.session_state.suggestions.items()})
    result = evaluate(gold, predictions, codebook)
    cols = st.columns(4)
    cols[0].metric("Reference rows", result.total)
    cols[1].metric("Valid suggestions", f"{result.valid}/{result.total}")
    cols[2].metric("Accuracy", f"{result.accuracy:.1%}" if result.attempted else "—")
    cols[3].metric("Macro F1", f"{result.macro_f1:.3f}" if result.attempted else "—")
    st.caption(
        f"Attempted {result.attempted} · Failed {result.invalid} · "
        f"Pending {result.unattempted}. Accuracy uses all reference rows. "
        "Reviewer decisions do not enter the model score."
    )
    if result.attempted:
        plot = go.Figure(go.Heatmap(
            z=result.matrix,
            x=list(result.labels),
            y=[category.code for category in codebook],
            texttemplate="%{z}",
            colorscale="Blues",
            hovertemplate="Reference %{y}<br>Model %{x}<br>Count %{z}<extra></extra>",
        ))
        plot.update_layout(
            xaxis_title="Model code", yaxis_title="Reference code",
            xaxis_type="category", yaxis_type="category",
            yaxis_autorange="reversed", height=460,
        )
        st.plotly_chart(plot, width="stretch")
    else:
        st.info("Generate model suggestions to populate the confusion matrix.")


def main():
    st.set_page_config(page_title="Survey Coding Studio", layout="wide")
    st.title("Survey Coding Studio")
    setup()
    if "dataset" not in st.session_state:
        st.info("Load the demo or upload your dataset from the sidebar.")
        return
    responses, codebook, gold, question = st.session_state.dataset
    st.session_state.setdefault("reference_codebook", tuple(codebook))
    snapshot = collect_batch_results()
    if question:
        st.text(question)
    responses_count, model_count = st.columns(2)
    reviewed = len(st.session_state.review)
    st.progress(reviewed / len(responses), text=f"{reviewed} of {len(responses)} reviewed")

    workflow, editor, summary, evaluation, export = st.tabs(
        ["Code and review", "Codebook", "Summary", "Evaluate model", "Export"]
    )
    with workflow:
        with st.expander("View codebook"):
            st.dataframe([{"Code": c.code, "Category": c.label, "Definition": c.description} for c in codebook], hide_index=True)
        review_one(responses, codebook, question, snapshot)
    with editor:
        codebook_editor(codebook, question)
    with summary:
        review_summary(codebook, st.session_state.review)
    with evaluation:
        if gold and tuple(codebook) != st.session_state.reference_codebook:
            st.info("Evaluation is paused. The reference labels were made for the original codebook.")
        else:
            evaluation_panel(gold, codebook)
    with export:
        review = st.session_state.review.copy()
        suggestions = st.session_state.suggestions.copy()
        failures = st.session_state.failures.copy()
        batch = st.session_state.batch
        rows = export_rows(responses, codebook, review, suggestions, failures)

        def download_csv():
            # Read new suggestions when the file is downloaded.
            if batch:
                latest = batch.snapshot()
                return csv_bytes(export_rows(
                    responses, codebook, review,
                    suggestions | latest.suggestions, failures | latest.failures,
                ))
            return csv_bytes(rows)

        st.caption("Final codes come from saved reviewer decisions. Pending final codes are blank. Import ID and code columns as text in spreadsheet software to retain leading zeros.")
        st.download_button("Download coding CSV", download_csv, "survey-coding.csv", "text/csv", on_click="ignore")
        st.dataframe(rows, hide_index=True)
    responses_count.metric("Responses", len(responses))
    model_count.metric("Valid suggestions", len(st.session_state.suggestions))


if __name__ == "__main__":
    main()
