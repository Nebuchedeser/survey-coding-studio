# Survey Coding Studio demo data

> Thinking about your most recent use of a fictional public service centre, what one thing should we improve?

All 100 responses are synthetic English examples written for this project. The service centre is fictional, and the files contain no participant records.

| File | Columns | Purpose |
|---|---|---|
| `responses.csv` | `id,text` | Responses for coding |
| `codebook.csv` | `code,label,description` | Ten mutually exclusive codes with scope and boundary guidance |
| `gold.csv` | `id,code` | Reference assignments for evaluation |

The files use UTF-8 CSV. Treat IDs and codes as text so that values such as `0001` and `01` retain their leading zeros. The reference file joins to the responses by `id` and should be used only for scoring. Each block of ten responses in file order contains one example from each category, so the first ten provide a short demo across the full codebook.

## Coding rule

Assign one code to the primary improvement requested or clearly implied. If a response mentions multiple topics, prioritise the specific action or the issue the respondent emphasises. Code `10` covers praise alone, vague feedback, and unrelated remarks.

| Response ID | Reference code | Coding decision |
|---|---|---|
| `0012` | `06` | Displaying ticket numbers addresses the respondent's difficulty hearing announcements. |
| `0064` | `10` | The remark is about a nearby café. |
| `0066` | `03` | The respondent received conflicting document requirements and describes staff positively. |
| `0075` | `09` | The respondent prioritises an update on filed paperwork. |
| `0081` | `07` | The request is for seating in the waiting area. |
| `0082` | `01` | The respondent explicitly identifies queue delay as the main complaint. |

The fixture author assigned the reference codes while constructing the examples. The labels have no independent annotation or inter-rater reliability estimate. The equal class counts help exercise every code during evaluation. Performance on these examples cannot estimate accuracy on live survey responses, where class frequencies, wording, and ambiguity may differ.
