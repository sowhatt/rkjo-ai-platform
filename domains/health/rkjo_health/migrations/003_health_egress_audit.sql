-- Egress audit: enumerated codes only, never message content.
ALTER TABLE health_audit_event DROP CONSTRAINT IF EXISTS health_audit_event_event_type_check;
ALTER TABLE health_audit_event ADD CONSTRAINT health_audit_event_event_type_check
    CHECK (event_type IN ('consent_granted', 'consent_revoked', 'consent_check', 'egress_check'));

ALTER TABLE health_audit_event
    ADD COLUMN IF NOT EXISTS provider TEXT
        CHECK (provider ~ '^[a-z0-9][a-z0-9._-]{0,63}$'),
    ADD COLUMN IF NOT EXISTS content_class TEXT
        CHECK (content_class IN ('public', 'user_text')),
    ADD COLUMN IF NOT EXISTS reason_code TEXT
        CHECK (reason_code ~ '^[a-z_]{1,40}$');
