CREATE TABLE transfer_profiles (
    account_id uuid PRIMARY KEY REFERENCES accounts(id),
    source_context text NOT NULL,
    external_user_id text NOT NULL,
    external_teacher_id text NOT NULL,
    confirmed_by uuid NOT NULL REFERENCES accounts(id),
    reason text NOT NULL CHECK (length(btrim(reason)) > 0),
    confirmed_at timestamptz NOT NULL DEFAULT now(),
    closed_at timestamptz
);

CREATE TABLE transfer_jobs (
    id uuid PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES accounts(id),
    kind text NOT NULL CHECK (kind IN ('plan','attendance','document','event','grade','syllabus','move')),
    object_id text NOT NULL,
    version_key text NOT NULL,
    version_number integer NOT NULL CHECK (version_number > 0),
    recipient text NOT NULL,
    method text NOT NULL CHECK (method IN ('simulator','manual')),
    snapshot jsonb NOT NULL,
    created_by uuid NOT NULL REFERENCES accounts(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(account_id,kind,object_id,version_key,recipient)
);
CREATE INDEX transfer_jobs_account_idx ON transfer_jobs(account_id,created_at);

CREATE TABLE transfer_rows (
    id uuid PRIMARY KEY,
    job_id uuid NOT NULL REFERENCES transfer_jobs(id),
    row_key text NOT NULL,
    target jsonb NOT NULL,
    expected jsonb NOT NULL,
    baseline jsonb,
    source_value jsonb,
    observed jsonb,
    status text NOT NULL CHECK (status IN ('pending','manual_required','failed','unknown','review','conflict','simulated','manual','obsolete')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    last_outcome text,
    message text,
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(job_id,row_key)
);

CREATE TABLE simulated_values (
    account_id uuid NOT NULL REFERENCES accounts(id),
    target_key text NOT NULL,
    value jsonb,
    writes integer NOT NULL DEFAULT 0 CHECK (writes >= 0),
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(account_id,target_key)
);

CREATE TABLE transfer_audit (
    id uuid PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES accounts(id),
    job_id uuid REFERENCES transfer_jobs(id),
    row_id uuid REFERENCES transfer_rows(id),
    actor_id uuid NOT NULL REFERENCES accounts(id),
    action text NOT NULL,
    detail jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX transfer_audit_account_idx ON transfer_audit(account_id,created_at DESC);
