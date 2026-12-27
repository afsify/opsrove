# OpsRove Stage 25 — Narrow Markdown field recognition

**COMPLETE.** The verification gates passed and the correction was retained.

## Reproduction and correction

Five fresh Juniper Quay SOP controls were uploaded one at a time to Cedar through the authenticated API in a disposable verification schema. Each plain line and its bold equivalent used the same field and value. For example, `What is the room inspection deadline?` returned line 2 for `Room inspection deadline: 17:00` and abstained for `**Room inspection deadline:** 17:00` before the change.

The former `evidence_field` split the line at the first colon. For a bold label, the field still began with `**`, so the equality check in `supported_passage` rejected it. The value still began with the closing `**` and would also have failed the value-format check.

Python now makes a temporary copy of the line where `**Label:** value` reads `Label: value` for the field and value checks. The stored line still contains every asterisk. The answer and citation use that stored line. The same parser supplies labels to the existing eligible-question suggestions.

| Fresh control | Before | After |
| --- | ---: | ---: |
| Plain direct question with exact evidence | 5/5 | 5/5 |
| Bold-label direct question with exact evidence | 0/5 | 5/5 |
| Bold-label Stage 23 wording with exact evidence | Unmeasured | 5/5 |

Exact evidence checks covered the answer text, document ID and filename, line number, source quotation, and context. The candidate also abstained on missing evidence, two unsupported bold layouts, an ambiguous value, duplicate evidence and a conflict between plain and bold lines. A Delta viewer could not ask, and foreign document and citation lookups returned 404. The fact was absent from a normal Delta answer.

Recognition is limited to a line starting with `**Label:**`, followed by a space or tab and a value in an existing time or duration format. Forms such as `**Label**: value`, a bolded full line, and list-prefixed bold labels are outside this change.

## Files

- [Knowledge service](../backend/app/modules/knowledge/service.py) contains the field and value parsing change.
- [Qualification script](../tests/qualify_markdown_fields.py) defines the five independent pairs and the focused safety checks. It uploads synthetic lines at runtime and removes the disposable schema during cleanup.
- This handoff records the batch.

## Verification commands

Run from the OpsRove root with the dedicated cluster started via `.\db.ps1 start`. The baseline uses the pre-change service. All other checks use the candidate. The build runs from `frontend` with `npm.cmd run build -- --outDir <temporary-directory>`. The temporary build was compared byte for byte with `frontend/dist` and then removed.

```powershell
$env:OPS_LOCAL_HTTP = '1'
$env:PYTHONPATH = "$PWD;$PWD\tests;$PWD\docs"
.\.venv\Scripts\python.exe tests/qualify_markdown_fields.py baseline
.\.venv\Scripts\python.exe tests/qualify_markdown_fields.py candidate
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe smoke.py
.\.venv\Scripts\python.exe -c "from smoke_recovery import smoke; smoke('tests/smoke_sop_question_hint.mjs')"
```

The verification wrapper invoked `qualify_sop_rewording.run()` for the Stage 23 controls. For frozen comparisons, it invoked `evaluate_knowledge.evaluate("all")`, `evaluate_knowledge.evaluate("all", "challenge")`, and `evaluate_holdout.evaluate()`, all through the project venv. The comparisons use the Stage 23 regression reports and exclude timing and the service file's hash. Database ownership, demo table fingerprints, protected file hashes and fixture cleanup use `qualify_first_time_knowledge.snapshot()`.

## Results and cleanup

- All 38 tests passed. All five Stage 23 control pairs returned the same exact evidence across both question forms. Stage 23 abstention and isolation checks passed.
- All 108 frozen outcomes matched the recorded results across Stage 7 (32), Challenge (40), and Holdout (36). The frozen input hashes matched.
- Edge exited before opening the app on the first smoke attempt in the sandbox. On the approved retry outside it, the README smoke and Stage 24 guidance smoke both passed. The guidance was readable and accessible at 1240px and 390px, required explicit submission, and returned the exact line 2 citation. The viewer, abstention and four tenant-denial checks also passed.
- All 18 demo table fingerprints and database ownership matched Stage 24 and stayed stable through verification. Protected files outside the service edit matched the prior receipt. The browser retry also verified preservation. No fixture schemas remained. PostgreSQL and both smoke servers stopped, and exclusive binds on loopback ports 55489 and 8765 confirmed release.
- The existing TestClient dependency deprecation warning appeared. The six historical Python exercises remain pending.
