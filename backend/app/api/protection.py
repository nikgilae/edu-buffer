"""Bound request input before parsing JSON or multipart data."""
import logging

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

from app.config import PUBLIC_ORIGIN, SECURE_COOKIE

logger = logging.getLogger("edu-buffer")


class RequestGuard:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def secured_send(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = MutableHeaders(scope=message)
                headers["Cache-Control"] = "no-store"
                headers["X-Content-Type-Options"] = "nosniff"
                headers["X-Frame-Options"] = "DENY"
                headers["Referrer-Policy"] = "no-referrer"
                headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
            await send(message)

        async def reject(status, detail):
            await JSONResponse({"detail": detail}, status_code=status)(scope, receive, secured_send)

        headers = Headers(scope=scope)
        if scope["method"] not in ("GET", "HEAD", "OPTIONS"):
            origin = headers.get("origin")
            expected = PUBLIC_ORIGIN or f"{scope['scheme']}://{headers.get('host')}"
            if (origin is not None and origin != expected) or headers.get("sec-fetch-site") == "cross-site":
                await reject(403, "Запрос из другого источника отклонён")
                return
            if SECURE_COOKIE and origin is None:
                await reject(403, "Требуется запрос из кабинета")
                return
            limit = 4096 if scope["path"] == "/api/auth/login" else 22 * 1024 * 1024
            length = headers.get("content-length")
            if length is not None and (not length.isdecimal() or int(length) > limit):
                await reject(413, "Превышен допустимый размер запроса")
                return
            body = bytearray()
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                chunk = message.get("body", b"")
                if len(body) + len(chunk) > limit:
                    await reject(413, "Превышен допустимый размер запроса")
                    return
                body.extend(chunk)
                if not message.get("more_body"):
                    break
            original_receive = receive
            sent_body = False

            async def replay():
                nonlocal sent_body
                if sent_body:
                    return await original_receive()
                sent_body = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}

            receive = replay
        try:
            await self.app(scope, receive, secured_send)
        except Exception as error:
            # Exception text and SQL parameters can contain academic data.
            logger.error("Request failed (%s)", type(error).__name__)
            if started:
                raise
            await reject(503, "Сервис временно недоступен. Повторите позже.")
