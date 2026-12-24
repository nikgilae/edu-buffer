"""Read-only Edu HTTP contracts observed in the development archive."""

import json
import logging
import os
import time
from dataclasses import dataclass
from datetime import date
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from app.config import ROOT

logger = logging.getLogger(__name__)

EDU_BASE = "https://edu.donstu.ru"
SETTINGS = "/api/RaspManagerInfo"
CALENDAR = "/api/RaspManager"
CATALOG = "/api/SuggestedModules/List"
TYPES = "/api/SuggestedModules/LessonsTypes"
MODULE = "/api/SuggestedModules/Module"
VERSIONS = "/api/SuggestedModules/Versions"
JOURNAL = "/api/Journals/Next/StudentsList"
GROUP_SCHEDULE = "/api/Rasp"
READ_PATHS = {SETTINGS, CALENDAR, CATALOG, TYPES, MODULE, VERSIONS, JOURNAL, GROUP_SCHEDULE}


class ReadError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Context:
    kind: str
    space: str
    year: str

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.space}:{self.year}"

    @classmethod
    def from_key(cls, key: str):
        return cls(*key.split(":", 2))


def context_for(month: date, kind: str | None = None) -> Context:
    kind = kind or os.environ.get("EDU_READ_SOURCE", "fixture")
    start_year = month.year if month.month >= 9 else month.year - 1
    if kind == "fixture":
        return Context("fixture", "1", f"{start_year}-{start_year + 1}")
    if kind == "edu":
        return Context("edu", os.environ.get("EDU_EDUCATION_SPACE_ID", "1"),
                       f"{start_year}-{start_year + 1}")
    raise ReadError("configuration", "Источник чтения Edu не настроен")


class FixtureTransport:
    def __init__(self):
        self.fixture = json.loads((ROOT / "fixtures/edu/school-x.json").read_text(encoding="utf-8"))

    def get(self, path: str, params: dict):
        data = self.fixture
        if path == SETTINGS:
            result = data["settings"]
        elif path == TYPES:
            result = data["types"]
        elif path == CATALOG:
            result = data["catalog"] if params["year"] == data["academic_year"] else {"list": []}
        elif path == CALENDAR:
            year = int(params["year"].split("-")[0]) + (int(params["month"]) < 9)
            result = data["calendar"].get(f"{year:04d}-{int(params['month']):02d}", {"raspList": []})
        elif path == MODULE:
            result = data["modules"].get(str(params["moduleId"]))
        elif path == VERSIONS:
            result = data["versions"].get(str(params["moduleID"]))
        elif path == JOURNAL:
            result = data["journals"].get(str(params["raspRowID"]))
        else:
            raise ReadError("contract", "Операция чтения не предусмотрена")
        if result is None:
            return 404, {}
        return 200, {"state": 1, "data": result}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HttpTransport:
    def __init__(self):
        if os.environ.get("EDU_READ_SOURCE") != "edu":
            raise ReadError("configuration", "Чтение реального Edu ещё не подключено")
        token = os.environ.get("EDU_ACCESS_TOKEN", "").strip()
        if not token:
            raise ReadError("configuration", "Учётная запись Edu ещё не подключена")
        try:
            self.timeout = int(os.environ.get("EDU_READ_TIMEOUT_SECONDS", "12"))
            if not 1 <= self.timeout <= 60:
                raise ValueError
        except ValueError as error:
            raise ReadError("configuration", "Тайм-аут чтения Edu должен быть от 1 до 60 секунд") from error
        self.headers = {"Accept": "application/json", "Authorization": f"Bearer {token}"}
        for env, header in [
            ("EDU_CLIENT_VERSION", "Client-Version"), ("EDU_FP", "fp"),
            ("EDU_USER_ID", "User-Id"), ("EDU_CURRENT_PATH", "Current-Path"),
            ("EDU_COOKIE", "Cookie"),
        ]:
            value = os.environ.get(env)
            if value:
                self.headers[header] = value
        self.opener = build_opener(ProxyHandler({}), NoRedirect())

    def get(self, path: str, params: dict):
        if path not in READ_PATHS:
            raise ReadError("contract", "Операция чтения не предусмотрена")
        address = EDU_BASE + path + "?" + urlencode(params)
        for attempt in range(2):
            try:
                with self.opener.open(Request(address, headers=self.headers, method="GET"), timeout=self.timeout) as response:
                    raw = response.read(16 * 1024 * 1024 + 1)
                    if len(raw) > 16 * 1024 * 1024:
                        raise ReadError("contract", "Размер ответа Edu превышает допустимый объём")
                    return response.status, json.loads(raw)
            except HTTPError as error:
                return error.code, {}
            except (TimeoutError, URLError, OSError) as error:
                cause = error.reason if isinstance(error, URLError) else error
                # Only repeat transient GET failures. Never log query parameters,
                # response data or the original exception text.
                logger.warning("Edu GET %s failed (%s), attempt %d", path, type(cause).__name__, attempt + 1)
                if attempt == 0 and isinstance(cause, (TimeoutError, ConnectionError)):
                    time.sleep(1)
                    continue
                raise ReadError("network", "Источник Edu недоступен. Повторите обновление позже.") from error
            except (ValueError, UnicodeError) as error:
                raise ReadError("contract", "Edu вернул ответ неизвестного формата") from error


class EduReader:
    def __init__(self, context: Context, transport=None):
        self.context = context
        self.transport = transport if transport is not None else (
            FixtureTransport() if context.kind == "fixture" else HttpTransport()
        )

    def data(self, path: str, params: dict) -> dict:
        if path not in READ_PATHS:
            raise ReadError("contract", "Операция чтения не предусмотрена")
        status, envelope = self.transport.get(path, params)
        if status == 401:
            raise ReadError("session_expired", "Сессия Edu завершена. Ответственному необходимо повторно авторизовать источник.")
        if status == 403:
            raise ReadError("forbidden", "Источник Edu не предоставил доступ к данным")
        if status != 200:
            raise ReadError("http", f"Источник Edu вернул HTTP {status}")
        if not isinstance(envelope, dict) or envelope.get("state") != 1 or isinstance(envelope.get("state"), bool):
            raise ReadError("application", "Источник Edu сообщил об ошибке чтения")
        result = envelope.get("data")
        if not isinstance(result, dict):
            raise ReadError("contract", "Edu вернул ответ неизвестного формата")
        return result

    def settings(self):
        return self.data(SETTINGS, {"year": self.context.year, "educationSpaceID": self.context.space})

    def types(self):
        return self.data(TYPES, {"educationSpaceID": self.context.space})

    def catalog(self):
        return self.data(CATALOG, {
            "isView": "false", "isVerificator": "true", "year": self.context.year,
            "educationSpaceID": self.context.space, "loadArchive": "false",
            "includeRatings": "false", "expertise": "false",
        })

    def calendar(self, month: date):
        return self.data(CALENDAR, {
            "educationSpaceID": self.context.space, "month": month.month,
            "showJournalFilled": "false", "year": self.context.year, "showAll": "true",
        })

    def module(self, module_id: str):
        return self.data(MODULE, {"moduleId": module_id})

    def versions(self, module_id: str):
        return self.data(VERSIONS, {"moduleID": module_id})

    def journal(self, row_id: str):
        return self.data(JOURNAL, {"raspRowID": row_id})

    def group_schedule(self, group_id: str):
        return self.data(GROUP_SCHEDULE, {"idGroup": group_id, "year": self.context.year})
