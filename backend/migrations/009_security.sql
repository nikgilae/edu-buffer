CREATE TABLE login_attempt_limits (
    key text PRIMARY KEY,
    window_until timestamptz NOT NULL,
    attempts integer NOT NULL CHECK (attempts > 0)
);
CREATE INDEX login_attempt_limits_expiry ON login_attempt_limits(window_until);

CREATE TABLE access_audit (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor_id uuid NOT NULL,
    account_id uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('created', 'revoked')),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX access_audit_account ON access_audit(account_id, created_at DESC);
