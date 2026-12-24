from datetime import date, timedelta
from typing import Literal

from fastapi import HTTPException

from app.config import MOSCOW

View = Literal["list", "day", "week", "month"]
Mode = Literal["mine", "all"]


def date_bounds(selected: date, view: View) -> tuple[date, date]:
    if not 1900 <= selected.year <= 2100:
        raise HTTPException(422, "Выберите дату с 1900 по 2100 год")
    if view == "week":
        first = selected - timedelta(days=selected.weekday())
        return first, first + timedelta(days=7)
    if view == "month":
        first = selected.replace(day=1)
        return first, (first + timedelta(days=32)).replace(day=1)
    return selected, selected + timedelta(days=1)


def lesson_local(lesson: dict) -> dict:
    start = lesson["starts_at"].astimezone(MOSCOW)
    end = lesson["ends_at"].astimezone(MOSCOW)
    return {
        **lesson,
        "starts_at": start,
        "ends_at": end,
        "date": start.date(),
        "start_time": start.strftime("%H:%M"),
        "end_time": end.strftime("%H:%M"),
    }
