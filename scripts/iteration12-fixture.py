#!/usr/bin/env python3
"""Extend a restored synthetic fixture to the size of the December pilot."""
import os
import sys
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "backend/tests")]
from app.materials import files, service
from test_materials import pdf_document

with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as conn:
    if conn.execute("SELECT mode FROM deployment_source").fetchone()["mode"] != "fixture" or not conn.info.dbname.startswith("edu_buffer_restore12"):
        raise RuntimeError("Только отдельная восстановленная демонстрационная база")
    conn.execute("""INSERT INTO groups(id,name) SELECT 'load12-g'||n,'Учебная группа '||n FROM generate_series(1,60) n""")
    conn.execute("""INSERT INTO modules(id,external_id,name,academic_year,semester,education_space,annotation)
                    SELECT 'load12-m'||n,'load12-m'||n,'Учебный модуль '||n,'2026-2027','1','Школа Икс','Вымышленные данные'
                    FROM generate_series(1,90) n""")
    conn.execute("""INSERT INTO module_groups(module_id,group_id)
                    SELECT 'load12-m'||n,'load12-g'||(1+(n-1)%60) FROM generate_series(1,90) n""")
    conn.execute("""INSERT INTO plan_rows(id,module_id,position,discipline,topic,meeting_type,description,hours,teacher_name)
                    SELECT 'load12-p'||m||'-'||n,'load12-m'||m,n,'Учебная дисциплина','Тема '||n,'Практика','Учебное описание',2,'Учебный преподаватель'
                    FROM generate_series(1,90) m CROSS JOIN generate_series(1,28) n""")
    conn.execute("""INSERT INTO lessons(id,module_id,group_id,plan_row_id,teacher_id,teacher_name,starts_at,ends_at,room)
                    SELECT 'load12-l'||m||'-'||n,'load12-m'||m,'load12-g'||(1+(m-1)%60),'load12-p'||m||'-'||n,
                    'load12-teacher'||m,'Учебный преподаватель',
                    timestamptz '2026-12-01 09:00+03'+n*interval '1 day',
                    timestamptz '2026-12-01 10:35+03'+n*interval '1 day','Учебная аудитория'
                    FROM generate_series(1,90) m CROSS JOIN generate_series(1,8) n""")
    conn.execute("""INSERT INTO plan_rows(id,module_id,position,discipline,topic,meeting_type,description,hours,teacher_name)
                    SELECT 'load12-extra-'||n,'M1',n,'Учебная дисциплина','Тема '||n,'Практика','Учебное описание',2,'Учебный преподаватель'
                    FROM generate_series(4,119) n""")
    teacher = conn.execute("SELECT id,role FROM accounts WHERE login='teacher.demo'").fetchone()
    document = pdf_document()
    service.save_document(conn, teacher, "M1", "Контроль восстановления", "Силлабус",
                          files.validate_file("restore.pdf", document), document)
    for table in ("modules", "groups", "plan_rows", "lessons", "material_versions"):
        print(table, conn.execute("SELECT count(*) AS total FROM " + table).fetchone()["total"])
