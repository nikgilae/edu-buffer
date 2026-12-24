ALTER TABLE modules ADD COLUMN source_context text,
    ADD COLUMN external_version text,
    ADD COLUMN synced_at timestamptz,
    ADD COLUMN catalog_active boolean NOT NULL DEFAULT true;
CREATE UNIQUE INDEX modules_external_identity ON modules(source_context, external_id)
    WHERE source_context IS NOT NULL AND external_id IS NOT NULL;

ALTER TABLE groups ADD COLUMN source_context text,
    ADD COLUMN external_id text;
CREATE UNIQUE INDEX groups_external_identity ON groups(source_context, external_id)
    WHERE source_context IS NOT NULL AND external_id IS NOT NULL;

ALTER TABLE plan_rows ADD COLUMN source_context text,
    ADD COLUMN external_id text,
    ADD COLUMN teacher_name text,
    ADD COLUMN source_active boolean NOT NULL DEFAULT true;
CREATE UNIQUE INDEX plan_external_identity ON plan_rows(source_context, module_id, external_id)
    WHERE source_context IS NOT NULL AND external_id IS NOT NULL;
-- An upstream reordering can reuse a position of an archived row.
ALTER TABLE plan_rows DROP CONSTRAINT plan_rows_module_id_position_key;
CREATE UNIQUE INDEX plan_active_position ON plan_rows(module_id, position) WHERE source_active;

ALTER TABLE lessons ADD COLUMN source_context text,
    ADD COLUMN external_key text,
    ADD COLUMN rasp_row_id text,
    ADD COLUMN rasp_row_ids text[] NOT NULL DEFAULT '{}',
    ADD COLUMN external_teacher_id text,
    ADD COLUMN source_period date,
    ADD COLUMN calendar_active boolean NOT NULL DEFAULT true,
    ADD COLUMN review_reason text,
    ADD COLUMN synced_at timestamptz;
CREATE UNIQUE INDEX lessons_external_identity ON lessons(source_context, external_key)
    WHERE source_context IS NOT NULL AND external_key IS NOT NULL;
CREATE INDEX lessons_source_month_idx ON lessons(source_context, source_period);

CREATE TABLE edu_refreshes (
    source_context text NOT NULL,
    period date NOT NULL,
    last_success_at timestamptz,
    last_attempt_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL CHECK (status IN ('ok', 'error')),
    error_code text,
    error_message text,
    settings jsonb,
    issues jsonb NOT NULL DEFAULT '[]',
    PRIMARY KEY (source_context, period)
);

CREATE TABLE edu_journals (
    lesson_id text PRIMARY KEY REFERENCES lessons(id),
    identity text NOT NULL,
    rasp_row_id text NOT NULL,
    data jsonb,
    last_success_at timestamptz,
    last_attempt_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL CHECK (status IN ('ok', 'error', 'review')),
    error_code text,
    error_message text
);
