-- The calendar's display labels are independent from the editable plan rows.
-- Existing snapshots keep their original keys and use the plan labels until
-- the next successful Edu calendar refresh.
ALTER TABLE lessons ADD COLUMN calendar_title text;
ALTER TABLE lessons ADD COLUMN calendar_theme text;
