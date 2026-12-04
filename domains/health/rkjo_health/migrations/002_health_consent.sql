-- 002: consent policies, consents and minimal append-only audit.
-- Idempotent. PROTOTYPE: test data only.
-- Principles (same as security/authority.py): deny by default, no cache,
-- revocation never deletes, history is kept, audit is append-only.

CREATE TABLE IF NOT EXISTS health_consent_policy (
    tenant_id    TEXT NOT NULL,
    purpose      TEXT NOT NULL CHECK (purpose IN ('context_access', 'personalization')),
    version      INTEGER NOT NULL CHECK (version > 0),
    text_sha256  TEXT NOT NULL CHECK (text_sha256 ~ '^[0-9a-f]{64}$'),
    effective_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (tenant_id, purpose, version)
);
ALTER TABLE health_consent_policy ENABLE ROW LEVEL SECURITY;
ALTER TABLE health_consent_policy FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS health_consent_policy_read ON health_consent_policy;
CREATE POLICY health_consent_policy_read ON health_consent_policy
    FOR SELECT USING (tenant_id = rkjo_health_current_tenant());
REVOKE ALL ON health_consent_policy FROM PUBLIC;
GRANT SELECT ON health_consent_policy TO rkjo_health_app;  -- written by operators only

CREATE TABLE IF NOT EXISTS health_consent (
    consent_id     UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id      TEXT NOT NULL,
    patient_id     TEXT NOT NULL,
    purpose        TEXT NOT NULL,
    policy_version INTEGER NOT NULL,
    granted_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    revoked_at     TIMESTAMPTZ,
    FOREIGN KEY (tenant_id, patient_id)
        REFERENCES health_patient (tenant_id, patient_id),
    FOREIGN KEY (tenant_id, purpose, policy_version)
        REFERENCES health_consent_policy (tenant_id, purpose, version)
);
-- One active consent per patient and purpose.
CREATE UNIQUE INDEX IF NOT EXISTS health_consent_one_active
    ON health_consent (tenant_id, patient_id, purpose)
    WHERE revoked_at IS NULL;

ALTER TABLE health_consent ENABLE ROW LEVEL SECURITY;
ALTER TABLE health_consent FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS health_consent_select ON health_consent;
CREATE POLICY health_consent_select ON health_consent FOR SELECT
    USING (
        tenant_id = rkjo_health_current_tenant()
        AND (rkjo_health_current_patient() IS NULL
             OR patient_id = rkjo_health_current_patient())
    );

-- New rows are always active.
DROP POLICY IF EXISTS health_consent_insert ON health_consent;
CREATE POLICY health_consent_insert ON health_consent FOR INSERT
    WITH CHECK (
        tenant_id = rkjo_health_current_tenant()
        AND (rkjo_health_current_patient() IS NULL
             OR patient_id = rkjo_health_current_patient())
        AND revoked_at IS NULL
    );

-- Only an active row can be updated, and only into a revoked one:
-- a revoked consent can never be reactivated.
DROP POLICY IF EXISTS health_consent_revoke ON health_consent;
CREATE POLICY health_consent_revoke ON health_consent FOR UPDATE
    USING (
        tenant_id = rkjo_health_current_tenant()
        AND (rkjo_health_current_patient() IS NULL
             OR patient_id = rkjo_health_current_patient())
        AND revoked_at IS NULL
    )
    WITH CHECK (
        tenant_id = rkjo_health_current_tenant()
        AND (rkjo_health_current_patient() IS NULL
             OR patient_id = rkjo_health_current_patient())
        AND revoked_at IS NOT NULL
    );

REVOKE ALL ON health_consent FROM PUBLIC;
GRANT SELECT, INSERT ON health_consent TO rkjo_health_app;
GRANT UPDATE (revoked_at) ON health_consent TO rkjo_health_app;  -- no DELETE

-- Minimal audit: fixed columns, no free text, never conversation content.
CREATE TABLE IF NOT EXISTS health_audit_event (
    event_id       BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tenant_id      TEXT NOT NULL,
    patient_id     TEXT,
    event_type     TEXT NOT NULL
        CHECK (event_type IN ('consent_granted', 'consent_revoked', 'consent_check')),
    purpose        TEXT CHECK (purpose IN ('context_access', 'personalization')),
    policy_version INTEGER,
    outcome        TEXT NOT NULL CHECK (outcome IN ('ok', 'allow', 'deny')),
    occurred_at    TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE health_audit_event ENABLE ROW LEVEL SECURITY;
ALTER TABLE health_audit_event FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS health_audit_event_select ON health_audit_event;
CREATE POLICY health_audit_event_select ON health_audit_event FOR SELECT
    USING (
        tenant_id = rkjo_health_current_tenant()
        AND (rkjo_health_current_patient() IS NULL
             OR patient_id = rkjo_health_current_patient())
    );

DROP POLICY IF EXISTS health_audit_event_insert ON health_audit_event;
CREATE POLICY health_audit_event_insert ON health_audit_event FOR INSERT
    WITH CHECK (
        tenant_id = rkjo_health_current_tenant()
        AND (rkjo_health_current_patient() IS NULL
             OR patient_id = rkjo_health_current_patient())
    );

REVOKE ALL ON health_audit_event FROM PUBLIC;
GRANT SELECT, INSERT ON health_audit_event TO rkjo_health_app;  -- append-only
