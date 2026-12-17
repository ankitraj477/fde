# Synq AI — Forward Deployed Engineer Take-Home Service

A deterministic procurement terms service built with **Python, FastAPI, PostgreSQL (Neon), Psycopg 3, Alembic (SQL migrations), Pytest, and Docker**. It ingests out-of-order supplier document events (`POST /events`) and answers `"What are the payment terms?"` with exact citations (`POST /answers`), enforcing company isolation and `operations` vs `finance` visibility rules.

## Project Structure

```text
app/
  main.py            # FastAPI app, pool lifespan, /health, POST /events, POST /answers, UI route
  db.py              # .env loader, URL normalization, Psycopg 3 ConnectionPool
  auth.py            # Bearer token SHA-256 hashing + company/role SQL lookup
  ingestion.py       # EventIn schema, atomic SQL transaction, FOR UPDATE lock, 409 checks
  answers.py         # Answer schemas, deterministic line parser, visibility rules
  static/index.html  # Basic web UI for testing
migrations/          # Alembic versioned SQL migrations (raw SQL DDL)
scripts/
  seed_credentials.py
  replay_events.py
tests/               # Unit, API, security, replay, and real Postgres concurrency tests
```

## Quick Start (Neon or Local Docker PostgreSQL)

1. **Create `.env` from the template** (never commit `.env` to git):
   ```powershell
   Copy-Item .env.example .env
   ```
   Set `DATABASE_URL` (pooled) and `DATABASE_URL_UNPOOLED` (direct), or start local Postgres with `docker compose up -d postgres`.

2. **Create a virtual environment and run SQL migrations**:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   alembic upgrade head
   ```

3. **Seed demo feed and reader credentials** (writes generated tokens into `.env`, stores only SHA-256 hashes in Postgres):
   ```powershell
   python -m scripts.seed_credentials --write-env .env
   ```

4. **Run the API**:
   ```powershell
   .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
   ```
   - Web UI: `http://127.0.0.1:8000/`
   - Swagger Docs: `http://127.0.0.1:8000/docs`
   - Health Check: `http://127.0.0.1:8000/health`

5. **Replay `events.jsonl` in a fresh database**:
   ```powershell
   python -m scripts.replay_events
   ```
   Line 12 (`alder_feed`, `evt-010`) intentionally triggers an expected `HTTP 409` because it conflicts with the earlier stale revision 2 of `terms-01`. The script logs that `409` and continues cleanly.

6. **Run all tests (including real PostgreSQL concurrency tests)**:
   ```powershell
   pytest -v
   ```
   *(Note: `pytest` truncates all tables before each test, so run it against a separate `test` branch/database rather than your live demo database.)*

## Full Container Run (App + Postgres)

```powershell
Copy-Item .env.example .env
docker compose up -d --build
docker compose exec api python -m scripts.seed_credentials --write-env .env
docker compose exec api python -m scripts.replay_events
```

## Smoke Check Examples

Check readiness:
```bash
curl -s http://localhost:8000/health
```

Query as Alder Operations (sees only `terms-02`, net 30 days; does not fall back past `terms-01` rev 3 Finance):
```bash
curl -s -X POST http://localhost:8000/answers \
  -H "Authorization: Bearer $ALDER_OPS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"supplier":"Kite Bearings","question":"What are the payment terms?"}'
```

Query as Alder Finance (sees both `terms-01` rev 3 net 45 and `terms-02` rev 1 net 30 -> `conflicting_evidence` without `net_days`):
```bash
curl -s -X POST http://localhost:8000/answers \
  -H "Authorization: Bearer $ALDER_FINANCE_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"supplier":"Kite Bearings","question":"What are the payment terms?"}'
```

## Neon PostgreSQL Deployment

### Direct vs Pooled Connections & Session State
- **Application (`DATABASE_URL`)**: Uses Neon's **pooled** connection string (`-pooler` hostname, PgBouncer transaction pooling).
  - Our transaction design has **zero session state**: every HTTP request borrows a connection with `autocommit=True`, runs standalone `SELECT` queries, and wraps multi-step ingestion inside `with conn.transaction():`. We use no `SET` session variables, temporary tables, or session-level advisory locks; row locking uses transaction-scoped `SELECT ... FOR UPDATE`.
- **Migrations (`DATABASE_URL_UNPOOLED` / `DIRECT_DATABASE_URL`)**: Uses Neon's **direct** (unpooled) connection string for `alembic upgrade head`.

### Migration Rehearsal on a Neon Branch
1. Create a temporary branch from `production`:
   ```bash
   neon checkout test --create
   ```
2. Run `alembic upgrade head` and `pytest -v` against the branch.
3. Switch back to `production` (`neon checkout production`) and delete the rehearsal branch when done (`neon branches delete test`).

### Rolling Back a Bad Release Without Losing Newly Ingested Records
1. **Application rollback first**: Redeploy the previous known-good container image tag while leaving the Neon database intact so zero newly ingested records in `ingest_events` or `documents` are lost.
2. **Backward-compatible migrations**: Keep migrations additive (nullable new columns / new tables) while old containers may still be running or rolled back to; defer destructive drops until a later cleanup release.

---

## Operations Note

1. **Checking application readiness**: Call `GET /health` (executes `SELECT 1` on PostgreSQL; returns `200 {"status": "ok"}` or `503`), and confirm `alembic current` matches `head`.
2. **Diagnosing repeated errors after a deploy**:
   - `503`: Check Neon compute status, `DATABASE_URL`, and connection limits.
   - `500` (`UndefinedTable` / `UndefinedColumn`): Confirm `alembic upgrade head` ran against `DATABASE_URL_UNPOOLED`.
   - `401` / `403`: Verify `api_credentials` was seeded in the active branch and a reader token isn't calling `POST /events`.
   - `409`: Check upstream feed retries for mutated payloads on the same `event_id` or conflicting contents on the same `(document_id, revision)`.
   - Never log Bearer tokens, DB credentials, or `finance`-only excerpts.
3. **Helping a customer verify an answer**: Inspect the returned `citations` (`document_id`, `revision`, `line`), confirm the user's role (`operations` vs `finance`), and check whether the latest revision was `withdraw`n or moved to `finance` (no fallback to older revisions).
4. **Known limitations**: Supports only `"What are the payment terms?"` and exact lines matching `Payment terms: net N days.`; no batch ingestion endpoint or token expiry/rotation API.
5. **Next engineering priority**: Add structured JSON request/audit logging with correlation IDs and token rotation/revocation support.
6. **Key implementation decision**: Separating `document_revisions` from `documents` and locking `documents` via `INSERT ... ON CONFLICT DO NOTHING` + `SELECT ... FOR UPDATE` so concurrent requests serialize cleanly and stale revision conflicts (`409`) are still caught.
7. **Test that catches a real mistake**: `test_operations_cannot_access_finance_docs_and_never_falls_back` (prevents leaking or falling back to older `operations` revisions after a document becomes `finance`-only) and `test_concurrent_out_of_order_revisions_keep_highest` (proves real multi-connection race safety).

## AI Assistance Disclosure
*(Update with your final personal verification notes before submitting)*:
- Used an AI coding assistant to scaffold the FastAPI structure, Psycopg 3 queries, Alembic SQL migration, test suite, and documentation.
- Personally reviewed and verified the transaction locking order, visibility/no-fallback logic, `events.jsonl` replay, and Neon test results.
