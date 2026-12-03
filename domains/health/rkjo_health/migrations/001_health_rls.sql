-- 001: health foundation, tenant and patient isolation by row level security.
-- Idempotent. Must be applied by the schema owner (or a superuser).
-- PROTOTYPE: test data only, no real patient data.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'rkjo_health_app') THEN
        CREATE ROLE rkjo_health_app NOLOGIN NOSUPERUSER NOBYPASSRLS;
    END IF;
END
$$;
-- Re-assert on every run, in case the role pre-existed with wider attributes.
ALTER ROLE rkjo_health_app NOSUPERUSER NOBYPASSRLS;

-- Session context. NULL or empty means "no context", which matches no row.
CREATE OR REPLACE FUNCTION rkjo_health_current_tenant() RETURNS text
LANGUAGE sql STABLE AS
$$ SELECT NULLIF(current_setting('rkjo.tenant_id', true), '') $$;

CREATE OR REPLACE FUNCTION rkjo_health_current_patient() RETURNS text
LANGUAGE sql STABLE AS
$$ SELECT NULLIF(current_setting('rkjo.patient_id', true), '') $$;

-- Pseudonymous patient reference. display_ref must never hold a real name.
CREATE TABLE IF NOT EXISTS health_patient (
    tenant_id   TEXT NOT NULL,
    patient_id  TEXT NOT NULL,
    display_ref TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (tenant_id, patient_id)
);

ALTER TABLE health_patient ENABLE ROW LEVEL SECURITY;
ALTER TABLE health_patient FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS health_patient_isolation ON health_patient;
CREATE POLICY health_patient_isolation ON health_patient
    USING (
        tenant_id = rkjo_health_current_tenant()
        AND (
            rkjo_health_current_patient() IS NULL
            OR patient_id = rkjo_health_current_patient()
        )
    )
    WITH CHECK (
        tenant_id = rkjo_health_current_tenant()
        AND (
            rkjo_health_current_patient() IS NULL
            OR patient_id = rkjo_health_current_patient()
        )
    );

REVOKE ALL ON health_patient FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE, DELETE ON health_patient TO rkjo_health_app;
