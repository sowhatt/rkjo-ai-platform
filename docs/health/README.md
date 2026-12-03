# RKJO Health AI: foundation (prototype)

Status: **technical prototype on test data only.** Nothing here is validated
clinically or legally, and no real patient data may be loaded.

## Layout

`domains/health/rkjo_health/`: `patient` (isolation done), `consent`,
`medical_safety`, `medical_knowledge`, `data_protection`, `audit`
(documented stubs, see the sprint backlog S1-03 to S1-09).

## Isolation (S1-04)

- `migrations/001_health_rls.sql`: row level security on `health_patient`,
  forced, with `USING` and `WITH CHECK`. No tenant context matches no row.
- `rkjo_health.rls.scoped_transaction`: runs as `rkjo_health_app` and sets
  tenant (and optionally patient) context with transaction-local settings.
- `tests/health/test_rls_isolation.py`: negative tests, including a guard that
  fails if any `health_*` table lacks forced RLS and a policy.

## Rules for contributors

1. The application must connect as a role that is not superuser, not table
   owner and without BYPASSRLS (grant `rkjo_health_app` to the login role).
   Superusers ignore RLS: the CI `rkjo` user is a superuser, so tests switch
   to `rkjo_health_app` explicitly.
2. Only `rkjo_health.rls` may set `rkjo.*` settings. They are plain settings:
   code running as the app role could change them, so reviewers must reject
   any other use.
3. `display_ref` and similar fields hold pseudonyms, never real names.
4. A tenant-level context sees every patient of that tenant. Care-relationship
   rules (a clinician sees only their patients) are not implemented.

## Known limits

- Emergency rules, consent, PII detection and the egress guard do not exist yet.
- `RAGAnsweringService(require_execution_context=True)` refuses retrieval
  without a tenant context. It is opt-in and not yet wired into a health
  composition (planned with the end-to-end pipeline, S1-08).
- Set `RKJO_REQUIRE_DB_TESTS=1` in CI so the RLS tests fail instead of
  skipping when PostgreSQL is unreachable.
