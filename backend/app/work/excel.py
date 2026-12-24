"""Local preview of the official thematic-plan XLSX columns."""

from io import BytesIO
from zipfile import ZipFile
from decimal import Decimal, InvalidOperation
from openpyxl import load_workbook

from app.work.drafts import Problem
from app.domain.office_archive import validate_archive

MAX_FILE = 5 * 1024 * 1024
REQUIRED = {"Дисциплина", "Тема", "Тип встречи", "Продолжительность, часов", "Преподаватель"}
OPTIONAL = {"№", "Описание", "Максимальное кол-во студентов", "Раздел", "Оборудование"}


def normalize(value):
    return " ".join(str(value or "").split()).casefold()


def preview(content: bytes, current: dict):
    if not content or len(content) > MAX_FILE:
        raise Problem(422, "file_size", "Выберите Excel-файл размером до 5 МиБ.")
    try:
        with ZipFile(BytesIO(content)) as archive:
            validate_archive(archive, 40 * 1024 * 1024)
            if "[Content_Types].xml" not in archive.namelist():
                raise ValueError("invalid workbook")
        book = load_workbook(BytesIO(content), read_only=True, data_only=False, keep_links=False)
    except Exception as exc:
        raise Problem(422, "file_format", "Файл не является корректным Excel XLSX.") from exc
    changes, errors, seen = [], [], set()
    try:
        sheet = book.active
        if not sheet or sheet.max_row is None or sheet.max_column is None or sheet.max_row > 2001 or sheet.max_column > 100:
            raise Problem(422, "file_size", "В шаблоне слишком много строк или столбцов.")
        iterator = sheet.iter_rows(values_only=False)
        header = next(iterator, ())
        columns = {}
        for index, cell in enumerate(header):
            name = str(cell.value or "").strip()
            if name in columns:
                errors.append({"row": 1, "message": f"Повторяется столбец «{name}»."})
            if name in REQUIRED | OPTIONAL:
                columns[name] = index
        missing = REQUIRED - columns.keys()
        if missing:
            errors.append({"row": 1, "message": "Нет обязательных столбцов: " + ", ".join(sorted(missing))})
        if errors:
            return {"changes": [], "errors": errors, "revision": current["revision"], "source_token": current["source_token"]}
        for number, cells in enumerate(iterator, 2):
            if not any(cell.value is not None for cell in cells):
                continue
            if any(cell.data_type == "f" for cell in cells):
                errors.append({"row": number, "message": "Формулы не поддерживаются. Укажите значения."})
                continue
            value = lambda name: cells[columns[name]].value if name in columns and columns[name] < len(cells) else None
            if any(not normalize(value(name)) for name in REQUIRED):
                errors.append({"row": number, "message": "Заполните обязательные поля."})
                continue
            try:
                duration = Decimal(str(value("Продолжительность, часов")).replace(",", "."))
                if not duration.is_finite() or duration <= 0:
                    raise InvalidOperation()
            except (InvalidOperation, ValueError):
                errors.append({"row": number, "message": "Продолжительность должна быть положительным числом."})
                continue
            candidates = [row for row in current["rows"] if
                          normalize(row["discipline"]) == normalize(value("Дисциплина")) and
                          normalize(row["meeting_type"]) == normalize(value("Тип встречи")) and
                          normalize(row["teacher_name"]) == normalize(value("Преподаватель")) and
                          Decimal(str(row["hours"])) == duration]
            if normalize(value("№")):
                try:
                    position = Decimal(str(value("№")))
                    if not position.is_finite() or position != position.to_integral_value():
                        raise InvalidOperation()
                    candidates = [row for row in candidates if row["position"] == position]
                except (InvalidOperation, ValueError):
                    candidates = []
            if len(candidates) != 1:
                errors.append({"row": number, "message": "Строка плана не найдена по дисциплине, преподавателю, типу и часам." if not candidates else "Несколько соответствий. Укажите номер строки плана в столбце №."})
                continue
            row = candidates[0]
            if row["row_id"] in seen:
                errors.append({"row": number, "message": "Эта строка плана уже сопоставлена в файле."})
                continue
            seen.add(row["row_id"])
            topic = str(value("Тема")).strip()
            description = str(value("Описание") or "").strip() if "Описание" in columns else row["description"]
            if len(topic) > 500 or len(description) > 4000:
                errors.append({"row": number, "message": "Тема или описание превышает допустимую длину."})
                continue
            changes.append({"row": number, "row_id": row["row_id"], "position": row["position"],
                            "previous_topic": row["topic"], "previous_description": row["description"],
                            "topic": topic, "description": description,
                            "match": "По номеру и данным строки" if normalize(value("№")) else "Однозначное совпадение данных строки"})
    except Problem:
        raise
    except Exception as exc:
        raise Problem(422, "file_format", "Не удалось прочитать строки Excel. Проверьте файл.") from exc
    finally:
        book.close()
    if not changes and not errors:
        errors.append({"row": 1, "message": "В файле нет строк для импорта."})
    return {"changes": changes, "errors": errors, "revision": current["revision"],
            "source_token": current["source_token"]}
