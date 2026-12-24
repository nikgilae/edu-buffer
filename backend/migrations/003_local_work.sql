CREATE TABLE work_drafts (
    id uuid PRIMARY KEY,
    kind text NOT NULL CHECK (kind IN ('plan', 'attendance')),
    owner_id uuid NOT NULL REFERENCES accounts(id),
    module_id text NOT NULL REFERENCES modules(id),
    lesson_id text REFERENCES lessons(id),
    revision integer NOT NULL DEFAULT 0 CHECK (revision >= 0),
    payload jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((kind = 'attendance') = (lesson_id IS NOT NULL))
);
CREATE UNIQUE INDEX work_plan_owner_module ON work_drafts(owner_id, module_id) WHERE kind = 'plan';
CREATE UNIQUE INDEX work_attendance_owner_lesson ON work_drafts(owner_id, lesson_id) WHERE kind = 'attendance';
CREATE INDEX work_drafts_module_idx ON work_drafts(module_id);

CREATE TABLE work_versions (
    id uuid PRIMARY KEY,
    draft_id uuid NOT NULL REFERENCES work_drafts(id),
    version integer NOT NULL CHECK (version > 0),
    revision integer NOT NULL CHECK (revision >= 0),
    content jsonb NOT NULL,
    sent_at timestamptz NOT NULL DEFAULT now(),
    author_id uuid NOT NULL REFERENCES accounts(id),
    UNIQUE (draft_id, version)
);

CREATE TABLE move_requests (
    id uuid PRIMARY KEY,
    lesson_id text NOT NULL REFERENCES lessons(id),
    module_id text NOT NULL REFERENCES modules(id),
    author_id uuid NOT NULL REFERENCES accounts(id),
    original jsonb NOT NULL,
    reviewed_source jsonb NOT NULL,
    proposed_start timestamptz NOT NULL,
    proposed_end timestamptz NOT NULL CHECK (proposed_end > proposed_start),
    proposed_room text NOT NULL,
    reason text NOT NULL CHECK (length(btrim(reason)) > 0),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected')),
    comment text,
    created_at timestamptz NOT NULL DEFAULT now(),
    decided_at timestamptz,
    decided_by uuid REFERENCES accounts(id),
    CHECK ((status = 'pending') = (decided_at IS NULL)),
    CHECK ((decided_at IS NULL) = (decided_by IS NULL))
);
CREATE UNIQUE INDEX move_one_pending ON move_requests(lesson_id) WHERE status = 'pending';
CREATE INDEX move_author_idx ON move_requests(author_id, created_at DESC);
CREATE INDEX move_module_idx ON move_requests(module_id);
