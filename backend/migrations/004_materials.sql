CREATE TABLE materials (
    id uuid PRIMARY KEY,
    owner_id uuid NOT NULL REFERENCES accounts(id),
    module_id text NOT NULL REFERENCES modules(id),
    kind text NOT NULL CHECK (kind IN ('document', 'event', 'syllabus')),
    revision integer NOT NULL CHECK (revision > 0),
    payload jsonb NOT NULL,
    archived boolean NOT NULL DEFAULT false,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX materials_owner_module ON materials(owner_id,module_id,kind);
CREATE UNIQUE INDEX materials_syllabus_owner ON materials(owner_id,module_id) WHERE kind='syllabus';

CREATE TABLE material_versions (
    id uuid PRIMARY KEY,
    material_id uuid NOT NULL REFERENCES materials(id),
    version integer NOT NULL CHECK (version > 0),
    revision integer NOT NULL CHECK (revision > 0),
    content jsonb NOT NULL,
    file_content bytea,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(material_id, version)
);

CREATE TABLE grade_entries (
    event_id uuid NOT NULL REFERENCES materials(id),
    student_id text NOT NULL,
    group_id text NOT NULL REFERENCES groups(id),
    student_name text NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    scores jsonb NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY(event_id,student_id)
);
CREATE INDEX grades_event_group ON grade_entries(event_id,group_id);

CREATE TABLE grade_history (
    id uuid PRIMARY KEY,
    event_id uuid NOT NULL,
    student_id text NOT NULL,
    revision integer NOT NULL,
    old_scores jsonb,
    new_scores jsonb NOT NULL,
    reason text NOT NULL,
    author_id uuid NOT NULL REFERENCES accounts(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY(event_id,student_id) REFERENCES grade_entries(event_id,student_id),
    UNIQUE(event_id,student_id,revision)
);
