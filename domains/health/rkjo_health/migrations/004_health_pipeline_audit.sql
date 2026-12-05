-- Pipeline audit: safety alerts and one outcome per request. Codes only.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'health_audit_event'::regclass
          AND conname = 'health_audit_event_event_type_v4'
    ) THEN
        ALTER TABLE health_audit_event DROP CONSTRAINT IF EXISTS health_audit_event_event_type_v3;
        ALTER TABLE health_audit_event DROP CONSTRAINT IF EXISTS health_audit_event_event_type_check;
        ALTER TABLE health_audit_event ADD CONSTRAINT health_audit_event_event_type_v4
            CHECK (event_type IN ('consent_granted', 'consent_revoked', 'consent_check',
                                  'egress_check', 'safety_alert', 'pipeline_outcome'));
    END IF;
END $$;

ALTER TABLE health_audit_event
    ADD COLUMN IF NOT EXISTS safety_level SMALLINT
        CHECK (safety_level BETWEEN 0 AND 4);
