-- New teaching assignments exist only in the buffer. Legacy profile IDs are
-- retained for previously prepared jobs, but are no longer required.
ALTER TABLE transfer_profiles
    ALTER COLUMN external_user_id DROP NOT NULL,
    ALTER COLUMN external_teacher_id DROP NOT NULL;
