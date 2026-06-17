# Upgrade Notes — v2.1.2 Legacy → v3.0

## Summary

This document describes every meaningful change made during the upgrade from
the v2.1.2 prototype to v3.0.  The overarching goal was to harden the
prototype into something production-worthy: consistent database layer,
elimination of in-memory state, proper SQL, and tighter architecture.

---

## 1 — Database layer: MongoDB + MockDB → MySQL (exclusive)

### What was removed
| File | What was removed |
|------|-----------------|
| `app.py` | `from pymongo import MongoClient` / `from bson import ObjectId` |
| `app.py` | Entire `MockDB`, `MockCollection`, `MockCursor` class hierarchy (~150 lines) |
| `app.py` | `MONGO_URI`, `DB_NAME` constants and the `try/except MongoClient` block |
| `salary/routes.py` | `from bson import ObjectId` imports (6 occurrences) |
| `salary/routes.py` | `_get_mongo_client_or_none()`, `_process_approve_request()`, `_process_reject_request()` and their `_fallback` siblings |
| `requirements.txt` | `pymongo==4.5.0` |

### What was added
- `mysql-connector-python` connection pool (`pooling.MySQLConnectionPool`,
  `pool_size=5`) configured entirely through environment variables.
- Per-request connection management via Flask's `g` object and
  `teardown_appcontext` — connections are automatically returned to the pool
  at the end of every request (committed on success, rolled back on error).
- `init_db()` creates all eight tables idempotently using
  `CREATE TABLE IF NOT EXISTS`.  No separate migration step is needed on
  first run.
- All CRUD uses parameterised `%s` placeholders — zero string interpolation
  in SQL.

---

## 2 — Primary key strategy

| Before | After |
|--------|-------|
| MongoDB `ObjectId` (24-char hex) | MySQL `INT AUTO_INCREMENT` |
| `mock_id_<timestamp>_<rand>` strings | Same `INT AUTO_INCREMENT` |
| Mixed: session stored string IDs, routes used ObjectId conversion try/except | Uniform: session stores `int`, routes accept `<int:id>` URL converters |

This eliminates the entire `try ObjectId(…) except use-as-string` pattern
that appeared in `personal_info`, `update_employee`, `approve_salary_request`,
`reject_salary_request`, and `get_salary_summary`.

---

## 3 — `salary/` blueprint wiring

The prototype initialised the salary blueprint **inside** the `if __name__ == '__main__'`
block, meaning it was never registered when the app was imported by a test
runner or WSGI server.

**v3.0** moves blueprint registration into `create_app()` so it is always
active, regardless of how the application is started.

The `init_salary_module(db, log_audit_event)` signature changed to
`init_salary_module(app)`.  The blueprint now retrieves the DB connection
via `current_app.get_db()` (a method attached to the app in `create_app`),
and the audit logger via `current_app.log_audit_event`.  This avoids
module-level globals that were only set at startup.

---

## 4 — Transactional salary approval / rejection

The prototype had four separate code paths for approve/reject:

1. MongoDB with real transactions (`start_session` / `start_transaction`)
2. MockDB "fallback" with manual rollback
3. Reject with MongoDB transactions
4. Reject MockDB fallback

All four are replaced by a single path each that uses a MySQL transaction:

```python
conn.start_transaction()
# …writes…
conn.commit()
# on exception:
conn.rollback()
```

---

## 5 — Removed dead/duplicated code

- `salary/templates/` and `salary/static/` directories inside the
  `salary/` package were duplicates of the top-level `templates/salary/`
  and `static/` directories.  The package-level copies are removed; only
  the top-level ones are kept.
- The `__pycache__` directories and compiled `.pyc` files are not included
  in the upgraded output.
- Commented-out MySQL blocks (the old `# import mysql.connector` stubs,
  `# MYSQL_CONFIG`, `# get_mysql_connection()`, `# MySQL query (uncomment…)`)
  are gone — MySQL is now the only driver.

---

## 6 — Bug fixes

| Bug | Fix |
|-----|-----|
| `salary/routes.py` — `session['user_id']` used inside `_process_approve_request` which received a MongoDB `session` parameter, shadowing Flask's `session` | Renamed MongoDB session parameter; not applicable after MySQL rewrite |
| `MockCursor.__list__` defined but never called (Python calls `__iter__` for `list()`); `list(cursor)` worked but only by accident | MySQL cursor natively supports `fetchall()`; no cursor wrapper needed |
| `approve_leave` / `reject_leave` checked `result.modified_count` from MockCollection but the check happened **after** `return redirect(...)` in some branches | Rewritten to check `cur.rowcount` before redirect |
| `audit_logs` route logged the view event **before** fetching logs, so the audit entry itself always appeared in the result | Moved `log_audit_event` call to **after** the DB fetch |
| `get_performance_reviews` returned raw Python `datetime` objects inside a `jsonify()` response, causing a `TypeError` | Added explicit `.isoformat()` serialisation loop |
| `update_employee` — if password was not changed, the route still tried to update `password` with `None`, overwriting the existing hash | Separate SQL branches for with/without password update |

---

## 7 — Architecture / code quality

- **Application factory pattern** (`create_app()`) replaces module-level
  app creation, making the app importable for testing without side-effects.
- **`login_required` decorator** extracted (was missing from main app; only
  `admin_required` existed, so non-admin routes silently redirected instead
  of returning a clean 401/redirect for unauthenticated users).
- **Environment-variable configuration** for all secrets and connection
  parameters via `.env.example`.  Hard-coded credentials removed from
  source code.
- **`requirements.txt`** trimmed to the four packages actually used:
  `Flask`, `Werkzeug`, `mysql-connector-python`, `python-dotenv`.

---

## 8 — What was intentionally left as-is

- HTML templates — no visual changes were made in this upgrade pass.
- Static JS/CSS — no frontend changes.
- `salary/services.py` — pure calculation logic; only the `get_employee_performance_score`
  signature changed (`db` → `conn`) to pass a MySQL connection instead of a
  MongoDB db handle.
- Sample / demo data seeding logic is preserved, now in `_seed_demo_data()`.

---

## How to run

```bash
# 1. Create MySQL database
mysql -u root -p -e "CREATE DATABASE IF NOT EXISTS employee_management CHARACTER SET utf8mb4;"

# 2. Configure environment
cp .env.example .env
# edit .env with your MySQL password and a real SECRET_KEY

# 3. Install dependencies
pip install -r requirements.txt

# 4. Start
python app.py
# Tables are created automatically on first run.
# Demo credentials: admin@company.com / 123456  ·  john@company.com / 654321
```
