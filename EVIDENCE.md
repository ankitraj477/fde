# Verification & Deployment Evidence

## 1. Neon PostgreSQL Setup & Migration Rehearsal
- **Project**: `crimson-smoke-94401732`
- **Production branch**: `production` (`br-quiet-rain-biyisq65`)
- **Rehearsal / Test branch**: `test` (`br-withered-sunset-biqz45w5`)
- **Connection design**:
  - App runtime (`DATABASE_URL`): Neon pooled endpoint (`-pooler`) with zero session state.
  - Alembic SQL migrations (`DATABASE_URL_UNPOOLED`): Neon direct unpooled endpoint.

Migration rehearsal on `test` branch:
```text
$ alembic upgrade head
INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
INFO  [alembic.runtime.migration] Will assume transactional DDL.
INFO  [alembic.runtime.migration] Running upgrade  -> 0001_initial, Initial SQL schema for Synq FDE service

$ alembic current
0001_initial (head)
```

## 2. Pytest Suite Against Real Neon PostgreSQL (`test` branch)
Includes unit, API, role/company isolation, full `events.jsonl` replay, and multi-connection concurrency tests (`tests/test_concurrency.py` using `ThreadPoolExecutor` + separate `psycopg.connect` connections):

```text
$ pytest -v
21 passed, 1 warning in 64.28s
```
All 21 tests passed after the final code edit:
- `tests/test_answers.py` (5 passed): operations no-fallback on finance docs, finance visibility, conflicting terms omitting `net_days`, insufficient evidence for prose/withdrawn docs, supplier & question normalization
- `tests/test_concurrency.py` (3 passed): concurrent out-of-order revisions 1..6 ending at revision 6, concurrent exact retries (`1 applied`, `5 retry`), concurrent duplicate (`applied` + `duplicate_revision`) vs conflicting (`applied` + `409`)
- `tests/test_events.py` (9 passed): revision ordering, withdrawal permanence, higher-rev restore, JSON key-order-independent retry, `409` payload conflict, `duplicate_revision`, stale conflict `409`, malformed `4xx`
- `tests/test_fixture_replay.py` (1 passed): full 12-line `events.jsonl` replay and all reader queries
- `tests/test_security.py` (3 passed): Alder/Birch isolation, reader-cannot-ingest / feed-cannot-query `403`, missing/invalid token `401`

## 3. Fixture Replay (`events.jsonl`) on `production` Branch
```text
$ python -m scripts.replay_events
Line 1  [alder_feed evt-001] -> HTTP 200 (applied)
Line 2  [birch_feed evt-001] -> HTTP 200 (applied)
Line 3  [alder_feed evt-002] -> HTTP 200 (applied)
Line 4  [alder_feed evt-003] -> HTTP 200 (stale)
Line 5  [alder_feed evt-002] -> HTTP 200 (retry)
Line 6  [alder_feed evt-004] -> HTTP 200 (duplicate_revision)
Line 7  [alder_feed evt-005] -> HTTP 200 (applied)
Line 8  [alder_feed evt-006] -> HTTP 200 (applied)
Line 9  [alder_feed evt-007] -> HTTP 200 (stale)
Line 10 [alder_feed evt-008] -> HTTP 200 (applied)
Line 11 [alder_feed evt-009] -> HTTP 200 (applied)
Line 12 [alder_feed evt-010] -> HTTP 409 (expected conflict): Conflicting contents for document 'terms-01' at revision 2.
```

## 4. Live Smoke Checks & Final Database State (`production` Branch)
- `GET /health` -> `200 {"status": "ok"}`
- `POST /answers`:
  - `alder_ops` + `"Kite Bearings"` -> `200` `answered`, `net_days: 30` (`terms-02` rev 1; does not fall back past `terms-01` rev 3 `finance`)
  - `alder_finance` + `"Kite Bearings"` -> `200` `conflicting_evidence`, no `net_days` (`terms-01` rev 3 `net 45` vs `terms-02` rev 1 `net 30`)
  - `birch_ops` + `"Kite Bearings"` -> `200` `answered`, `net_days: 90` (`terms-01` rev 1)
  - `alder_ops` + `"Finch Metals"` -> `200` `insufficient_evidence` (withdrawn at rev 4)
  - `alder_ops` + `"Wren Plastics"` -> `200` `insufficient_evidence` (`finance` only)
  - `alder_finance` + `"Wren Plastics"` -> `200` `answered`, `net_days: 75` (`terms-05` rev 2)

Final Neon `production` rows:
- `documents`: 6 rows (`alder`: `terms-01` rev 3 `finance`, `terms-02` rev 1 `operations`, `terms-03` rev 4 `withdraw`, `terms-04` rev 1 `operations`, `terms-05` rev 2 `finance`; `birch`: `terms-01` rev 1 `operations`).
- `ingest_events`: 10 rows (`evt-002` retry did not add a duplicate row; `evt-010` `409` did not modify state).

## 5. Container Note
`Dockerfile` and `docker-compose.yml` are included for clean-checkout container builds and local Postgres runs. On this Windows host, Docker Desktop's engine daemon was not running, so live execution and tests ran directly against Neon PostgreSQL.
