CREATE TABLE modules (
    id text PRIMARY KEY,
    external_id text,
    name text NOT NULL,
    academic_year text NOT NULL,
    semester text NOT NULL,
    education_space text NOT NULL,
    annotation text NOT NULL
);

CREATE TABLE groups (
    id text PRIMARY KEY,
    name text NOT NULL
);

CREATE TABLE module_groups (
    module_id text NOT NULL REFERENCES modules(id),
    group_id text NOT NULL REFERENCES groups(id),
    PRIMARY KEY (module_id, group_id)
);

CREATE TABLE plan_rows (
    id text PRIMARY KEY,
    module_id text NOT NULL REFERENCES modules(id),
    position integer NOT NULL CHECK (position > 0),
    discipline text NOT NULL,
    topic text NOT NULL,
    meeting_type text NOT NULL,
    description text NOT NULL,
    hours numeric(5, 2) NOT NULL CHECK (hours > 0),
    UNIQUE (module_id, id),
    UNIQUE (module_id, position)
);

CREATE TABLE lessons (
    id text PRIMARY KEY,
    module_id text NOT NULL,
    group_id text NOT NULL,
    plan_row_id text NOT NULL,
    teacher_id text NOT NULL,
    teacher_name text NOT NULL,
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL CHECK (ends_at > starts_at),
    room text NOT NULL,
    FOREIGN KEY (module_id, group_id) REFERENCES module_groups(module_id, group_id),
    FOREIGN KEY (module_id, plan_row_id) REFERENCES plan_rows(module_id, id)
);
CREATE INDEX lessons_module_date_idx ON lessons(module_id, starts_at);

CREATE TABLE accounts (
    id uuid PRIMARY KEY,
    login text UNIQUE NOT NULL CHECK (login = lower(login)),
    display_name text NOT NULL,
    password_hash text NOT NULL,
    role text NOT NULL CHECK (role IN ('teacher', 'responsible')),
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL,
    revoked_at timestamptz
);

CREATE TABLE assignments (
    account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    module_id text NOT NULL REFERENCES modules(id),
    group_ids text[] CHECK (group_ids IS NULL OR cardinality(group_ids) > 0),
    lesson_ids text[] CHECK (lesson_ids IS NULL OR cardinality(lesson_ids) > 0),
    PRIMARY KEY (account_id, module_id)
);

CREATE TABLE sessions (
    token_hash text PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX sessions_account_idx ON sessions(account_id);
