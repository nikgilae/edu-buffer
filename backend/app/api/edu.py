from datetime import date

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.api.dependencies import Db, Responsible
from app.config import display_now
from app.integrations.edu.reader import ReadError, context_for
from app.integrations.edu.sync import refresh, refresh_state

router = APIRouter(prefix="/admin/edu", tags=["edu-read"])


class RefreshRequest(BaseModel):
    month: date


def configured_context(month):
    if not 1900 <= month.year <= 2100:
        raise HTTPException(422, "Выберите допустимый период")
    try:
        return context_for(month)
    except ReadError as error:
        raise HTTPException(422, error.message) from error


@router.get("/status")
def status(conn: Db, user: Responsible, month: date | None = None):
    period = (month or display_now().date()).replace(day=1)
    context = configured_context(period)
    return {"source": context.kind, **refresh_state(conn, context.key, period)}


@router.post("/refresh")
def refresh_calendar(form: RefreshRequest, conn: Db, user: Responsible):
    period = form.month.replace(day=1)
    context = configured_context(period)
    try:
        return {"source": context.kind, **refresh(conn, period, context.kind, wait=False)}
    except ReadError as error:
        if error.code == "busy":
            raise HTTPException(409, error.message) from error
        raise
