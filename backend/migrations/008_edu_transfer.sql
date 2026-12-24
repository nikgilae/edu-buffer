ALTER TABLE transfer_jobs DROP CONSTRAINT transfer_jobs_method_check,
    ADD CONSTRAINT transfer_jobs_method_check CHECK (method IN ('simulator','manual','edu'));
ALTER TABLE transfer_rows DROP CONSTRAINT transfer_rows_status_check,
    ADD CONSTRAINT transfer_rows_status_check CHECK (status IN
        ('pending','manual_required','failed','unknown','review','conflict','simulated','manual','confirmed','obsolete')),
    ADD COLUMN readback_guard jsonb;
