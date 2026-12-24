ALTER TABLE access_audit ALTER COLUMN actor_id DROP NOT NULL;
ALTER TABLE access_audit ADD COLUMN operator_name text;
ALTER TABLE access_audit DROP CONSTRAINT access_audit_action_check;
ALTER TABLE access_audit ADD CHECK (action IN ('created', 'revoked', 'renewed_by_operator', 'sessions_revoked_by_operator'));
ALTER TABLE access_audit ADD CHECK ((actor_id IS NOT NULL AND operator_name IS NULL) OR
                                    (actor_id IS NULL AND operator_name IS NOT NULL));
