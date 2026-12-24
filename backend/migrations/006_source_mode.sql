CREATE TABLE deployment_source (
    singleton smallint PRIMARY KEY DEFAULT 1 CHECK (singleton = 1),
    mode text NOT NULL CHECK (mode IN ('fixture', 'edu')),
    created_at timestamptz NOT NULL DEFAULT now()
);
