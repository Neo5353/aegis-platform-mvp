# Aegis Platform MVP

A runnable full-stack MVP of the Aegis enterprise agent workflow platform plan.

It implements the core operating model from the plan:

- chat-first request intake
- editable dynamic plans
- registry-defined specialist agents stored as Markdown
- human approval gates before system-of-record writes
- redacted artifacts and raw payload hashes
- approvals and hash-chained audit evidence
- seeded procurement, access-review, claims, and campaign workflow paths
- settings for model governance, retention, and auto-commit graduation
- metrics for requests, steps, traces, approvals, and agent confidence

This is intentionally self-contained: Python stdlib HTTP server + SQLite + vanilla browser UI. Production systems like Temporal, Nango, OPA/OpenFGA, OpenBao, Mem0, Graphiti, and TurboVec are represented as explicit boundaries/data models rather than silently faked as deployed infrastructure.

## Run locally

```bash
cd /Users/neo/hermes-projects/aegis-platform
python3 backend/app.py --seed --port 8765
```

Open:

```text
http://127.0.0.1:8765
```

## API smoke checks

```bash
curl http://127.0.0.1:8765/api/health
curl http://127.0.0.1:8765/api/bootstrap
curl -X POST http://127.0.0.1:8765/api/seed
curl -X POST http://127.0.0.1:8765/api/steps/req_acme_step_04/approve   -H 'Content-Type: application/json'   -d '{"decision":"approved"}'
```

## Test

```bash
python3 -m unittest discover -s tests -v
```

## Repository layout

```text
backend/app.py                 stdlib API server + SQLite domain model
web/index.html                 SPA shell
web/assets/app.js              frontend state/actions
web/assets/styles.css          Aegis UI styling
agent-registry/                versioned Markdown agent definitions
docs/source-plan.html          local copy of the reviewed build plan
tests/test_api.py              unit tests for seed, approval, override, audit chain
```

## Demo flow

1. Open Workspace.
2. Select “Vendor onboarding — Acme Corp.”
3. Click the active “Verify and write vendor record” step.
4. Override payment terms, then approve the gate.
5. Open Audit and Metrics to see evidence, artifacts, trace stats, and approval records update.

## Production next steps

- Replace the local workflow runner with Temporal workflows/activities.
- Replace mocked broker boundaries with Nango + MCP servers.
- Put OPA/OpenFGA/OpenBao behind the settings and approval routes.
- Split the SQLite model into Postgres + object storage + WORM audit sink.
- Add SSO and real per-object authorization.
- Add CI deployment targets and container orchestration.
