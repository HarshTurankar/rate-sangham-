# Final changes (15 Nov 2026) — completed after developer handover

1. **Neon pooled connection guard** (`db_backend.py`): the app sets its schema with `SET search_path` per connection, which Neon's pooled (transaction-mode) endpoint does not keep between transactions. The app now refuses a pooled URL (hostname containing `-pooler`) at start-up with a clear message, instead of failing later with "relation does not exist" or writing to the wrong schema.
2. `DEPLOY_RENDER.md` and `README.txt` now say to use Neon's **direct** connection string (Connection pooling OFF).
3. Removed the out-of-date `TEST_REVIEW_RESULTS.txt`.

## Verified
- `python -m unittest test_dual test_recovery test_security`: 21 tests OK (SQLite).
- `python pg_suite.py <folder> <postgres url>`: 19 tests OK (PostgreSQL 16).
- Guard refuses `...-pooler...neon.tech` and accepts the direct hostname.
