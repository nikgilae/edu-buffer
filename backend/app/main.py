from contextlib import asynccontextmanager

import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError

from app.api import access, auth, edu, learning, work, materials, transfer
from app.api.dependencies import Db
from app.config import DATABASE_URL, READ_SOURCE
from app.storage.source_mode import verify_mode

@asynccontextmanager
async def lifespan(app):
    with psycopg.connect(DATABASE_URL, connect_timeout=5) as conn:
        verify_mode(conn)
    yield


app = FastAPI(title="Edu Buffer", version="0.1.0", lifespan=lifespan)


@app.middleware("http")
async def protect_requests(request: Request, call_next):
    if request.url.path.startswith("/api/"):
        origin = request.headers.get("origin")
        if request.method not in ("GET", "HEAD", "OPTIONS") and origin:
            expected = f"{request.url.scheme}://{request.headers.get('host')}"
            if origin != expected:
                return JSONResponse({"detail": "Запрос из другого источника отклонён"}, status_code=403)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        return response
    return await call_next(request)


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, error: RequestValidationError):
    return JSONResponse({"detail": "Проверьте заполнение полей", "fields": [list(item["loc"]) for item in error.errors()]}, status_code=422)


@app.get("/api/health")
def health(conn: Db):
    conn.execute("SELECT 1")
    return {"status": "ok", "mode": "edu-read" if READ_SOURCE == "edu" else "demo"}


app.include_router(auth.router, prefix="/api")
app.include_router(access.router, prefix="/api")
app.include_router(learning.router, prefix="/api")
app.include_router(edu.router, prefix="/api")
app.include_router(work.router, prefix="/api")

app.include_router(materials.router, prefix="/api")

app.include_router(transfer.router, prefix="/api")
