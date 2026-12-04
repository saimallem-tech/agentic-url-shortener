# Agentic Engineering Workflow for a URL Shortener

This local prototype combines a runnable URL shortener with a reproducible engineering workflow. The workflow supports recorded replay and live model-assisted planning and HTTP contract test generation. Replay uses checked-in candidates. Live brownfield execution compiles a model-proposed expiration rule into a narrowly scoped, reviewable application diff. Validation runs the packaged tests and the model-generated contract.

## What was built

| Component | What it does |
| --- | --- |
| `shortener.py` | Starts a local HTTP server backed by SQLite. Supports link creation, redirects, expiration, and aggregate click counts. |
| `workflow.py` | Runs the engineering stages, persists revision lineage, records human approvals, and validates and exports the candidate. |
| `model.py` | Connects to Codex CLI or a compatible model endpoint. Validates the structured plan, test data, and permitted expiration edit. |
| `scenarios/` | Defines the greenfield, brownfield, and ambiguous requirements and their validation suites. |
| `test_shortener.py`, `test_workflow.py` | Exercise the HTTP API, expiration semantics, approval gates, rollback, resume, and model transport. |
| [API and schema](API.md), `evidence/` | Describe the interface and contain captured runs that can be reviewed offline. |

The assignment did not specify a programming language. This prototype uses Python and SQLite to keep the setup dependency-free.

## Setup

Extract the ZIP and open a terminal in the extracted `schwab-prototype` directory. Replay mode and the application require Python 3.10 or newer with SQLite 3.35 or newer. Check the installed versions first:

```sh
python3 --version
python3 -c "import sqlite3; print(sqlite3.sqlite_version)"
```

Run the standard tests, then start the service:

```sh
python3 -m unittest -v
python3 shortener.py
```

In a second terminal:

```sh
curl -sS -X POST http://127.0.0.1:8080/links -H 'Content-Type: application/json' -d '{"url":"https://example.org","alias":"example"}'
curl -i http://127.0.0.1:8080/r/example
curl -sS http://127.0.0.1:8080/links/example/stats
```

The service binds to loopback and creates a local SQLite file. Use a fresh alias on subsequent runs and substitute it in all three commands. A fresh link returns HTTP 201, one redirect returns HTTP 302, and the stats call returns `{"clicks": 1}`. Stop the server with Ctrl+C. The POST endpoint accepts an optional positive integer `ttl_seconds`. Unknown or expired redirects return 404, duplicate aliases return 409, and invalid input returns 400. Statistics count successful redirects and remain available after expiry.

## Demo runs

Start each new run in a fresh output directory outside the packaged `evidence/` folder. Use the same directory with `--resume` when continuing a paused run. The clarification and denied-release commands intentionally exit with status 1. Run them individually if your shell stops on nonzero exit codes. The approval flags record operator decisions for the local demo.

```sh
python3 workflow.py greenfield --out runs/greenfield --approve-design --approve-release
python3 workflow.py brownfield --out runs/brownfield --approve-design --approve-release
python3 workflow.py ambiguous --out runs/ambiguous-paused
python3 workflow.py ambiguous --out runs/ambiguous-paused --resume --decision aggregate --approve-design --approve-release
python3 workflow.py brownfield --out runs/release-denied --approve-design
```

1. **Greenfield.** Start with no candidate. Validate creation, redirect headers, click counts, duplicate aliases, and invalid URLs before exporting the candidate.
2. **Brownfield.** Start with a baseline that has an expiration column but ignores it. An actual test fails on an expired redirect. The bounded retry uses the recorded repair and runs the regression suite again. The repair changes the existing atomic SQL operation and preserves click counts and non-expiring links.
3. **Ambiguous.** Start with “Track unique visitors.” Without the analytics decision, the run stops before implementation. Resuming the same run with the decision invalidates the draft design, records the approved requirement, and validates total redirect counts. No visitor identifiers are stored. This is a narrowed reporting requirement, and would require stakeholder agreement.
4. **Release denied.** Omit the release flag to stop after validation. The workflow restores the baseline in the temporary workspace and exports no candidate.

The `evidence/` folder contains sample local run outputs. Inspect `events.jsonl`, revision records, and the test logs to follow the decisions and results. A successful run writes a reviewable `candidate.py`. No production deployment is performed.

## Architecture

```text
Requirements → design → implementation approval
                          ├─ candidate preparation ─┐
                          └─ test plan preparation ──┴→ validation
                                                        → documentation
                                                        → release approval
                                                        → candidate export
```

The scenario JSON records the requirement, design, and relevant tests. The orchestrator executes the stage dependencies, waits for both preparation branches, and records versioned artifacts with the hashes of their inputs. A failed validation can trigger one retry. Runtime timeouts and approval denials stop the run and restore the candidate baseline. The application has an HTTP handler and a SQLite-backed store. A single SQL statement checks expiry and increments the counter so expired requests cannot inflate totals.

## Engineering summary

- **Validation.** HTTP integration tests cover creation, redirects, analytics, duplicates, and invalid destinations. Store tests cover expiration and aggregate-only analytics. The brownfield evidence includes a failed attempt and a passing repair.
- **Governance.** Replay uses checked-in plans. Live proposals are validated as data and included in the design artifact for review. Tests execute in a temporary working directory. Only a validated candidate with release approval is exported. The service does not fetch redirect targets or log client identifiers.
- **Observability.** JSON events record decisions, stage revisions, input lineage, approvals, test exit codes, retries, and rollbacks. Per-run metrics report outcome, step recovery time where measured, and end-to-end duration. Aggregate success rate is computed from run outcomes.
- **Trade-offs.** SQLite simplifies setup. A public service would need authentication for administrative APIs, abuse prevention, rate limits, and deployment-specific durability and load testing.
- **Prototype limits.** Live generation covers acceptance criteria, design, risk analysis, and a bounded HTTP contract test. The test is validated JSON and runs against the loopback service through a fixed test harness. The live brownfield scenario also generates a source change through a constrained compiler. The supported edit is intentionally limited to the redirect expiration rule. The prototype does not support arbitrary source edits or a production-grade audit store. Resume re-evaluates the workflow with persisted lineage and revisits approval gates. The local rollback restores an isolated file, with no database migration or production rollback.

## Live model planning

Use `ASSESSMENT_PROVIDER=codex` with an authenticated Codex CLI, or set `ASSESSMENT_MODEL_URL` to your provider's OpenAI-compatible chat completions endpoint, `ASSESSMENT_MODEL` to a model that supports JSON-object output, and optionally set `ASSESSMENT_MODEL_KEY` in your shell. Use only one provider configuration. For Codex, check `codex login status` first and run `export ASSESSMENT_PROVIDER=codex` before the commands below. For a compatible HTTP provider, leave `ASSESSMENT_PROVIDER` unset and supply the model and endpoint variables. The model receives the scenario requirements and reference design. No résumé or source files are sent by the adapter.

```sh
python3 workflow.py greenfield --out runs/live --live
python3 workflow.py greenfield --out runs/live --resume --live --approve-design
python3 workflow.py greenfield --out runs/live --resume --live --approve-design --approve-release
```

The first command intentionally stops at design approval. Read `design-*.json` before choosing whether to continue. The second command runs the tests and intentionally stops at release approval. Inspect the reports before running the third command. Pass release approval only after reviewing the candidate and validation results. Resuming with the same requirement reuses its stored proposal. If the model call fails, the run stops unless you supply `--allow-replay-fallback`. The automated transport test uses a local test endpoint. The checked-in `evidence/live-provider/` run used the authenticated Codex provider and recorded a new test covering four redirects and an exact count of four. The run paused at each approval gate before exporting the tested candidate. See `generated-contract.json`, `tests-attempt-1.txt`, and `events.jsonl`. The packaged evidence uses synthetic inputs.

## Live brownfield code change

```sh
ASSESSMENT_PROVIDER=codex python3 workflow.py brownfield --out runs/live-brownfield --live
ASSESSMENT_PROVIDER=codex python3 workflow.py brownfield --out runs/live-brownfield --live --resume --approve-design
ASSESSMENT_PROVIDER=codex python3 workflow.py brownfield --out runs/live-brownfield --live --resume --approve-design --approve-release
```

The model proposes whether links without expiration remain valid and how the exact expiration timestamp is compared. The compiler accepts only the two comparison operators and a Boolean, and edits just the known SQL predicate and its parameter binding. Validation first runs against the baseline and records the failing expiry checks. The single repair attempt applies the generated edit and reruns checks for old links, exact expiration, preserved analytics, and the model-generated HTTP contract. Review `application-change.diff` and both test reports before approving release.

The successful run is in `evidence/live-code-change/`. The earlier `evidence/rejected-model-test/` run shows why the validation gate matters: the model proposed three redirects with an expected count of five. No candidate was exported. The input validator now rejects that inconsistency before applying a change.

## Review checklist

For a quick walkthrough, open the packaged evidence before running a provider:

1. **Working API:** Use the three curl commands to create a link, redirect it, and confirm the click count.
2. **Greenfield:** Open `evidence/greenfield/events.jsonl` and the test report. Follow the design through implementation and test preparation to validation and release.
3. **Brownfield:** Open `evidence/live-code-change/application-change.diff`. Compare `tests-attempt-1.txt` with `tests-attempt-2.txt`. The baseline failed two expiration checks and the generated change passed all four selected checks.
4. **Ambiguous request:** Open `evidence/resumed-clarification/events.jsonl`. Find `clarification_needed` and `replan` to see the same run stop and resume after the scope was clarified.
5. **Governance:** Open `evidence/denied-release/events.jsonl` to see release approval withheld, the isolated workspace rolled back, and the run stopped. The absence of `candidate.py` is expected.
6. **Final outputs:** Open `metrics.json` for outcome, attempts reflected in the retry count, rollback count, timing, and measured recovery time when available. Check `release_review-*.json` and `candidate.py` in a successful run for the release decision and exported code.

The standard test log records eight passes and one expected skip. The skipped case requires a generated contract and is exercised separately in the live evidence. Metrics are per invocation, so use `events.jsonl` to review the complete history of a resumed run.

## Troubleshooting

- **Output directory already exists.** Use a new name for a fresh run. Use `--resume` only with the original scenario and mode.
- **No candidate was exported.** Check the final `safe_stop` event. Resolve the clarification, review the approval stage, or inspect the most recent test report as applicable.
- **Live model call failed.** Check the provider configuration and authentication. Replay runs locally without a provider. If you explicitly allow replay fallback, check `events.jsonl` to see whether fallback occurred.
- **SQLite is too old.** Run the version check above and use a newer Python build linked against SQLite 3.35 or newer.
