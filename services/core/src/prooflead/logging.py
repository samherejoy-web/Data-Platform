"""JSON logs with a request ID. Personal data and secrets do not go in the logs."""

import json
import logging
import re
import sys
import time
import traceback
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from prooflead.errors import error_response

request_id: ContextVar[str | None] = ContextVar("request_id", default=None)

_SENSITIVE_KEY = re.compile(
    r"email|phone|authorization|token|password|secret|cookie|body|(^|_)name$", re.IGNORECASE
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_STANDARD = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "color_message"}
_REDACTED = "[redacted]"

log = logging.getLogger("prooflead.request")


def _redact(value: object) -> object:
    if isinstance(value, dict):
        return {
            str(key): _REDACTED if _SENSITIVE_KEY.search(str(key)) else _redact(item)
            for key, item in value.items()
        }
    if isinstance(value, list | tuple):
        return [_redact(item) for item in value]
    if value is None or isinstance(value, bool | int | float):
        return value
    return _EMAIL.sub(_REDACTED, str(value))


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": _redact(record.getMessage()),
            "request_id": request_id.get(),
        }
        extra = {key: value for key, value in vars(record).items() if key not in _STANDARD}
        line.update(_redact(extra))  # type: ignore[call-overload]
        if record.exc_info and record.exc_info[0]:
            # An exception message can hold data, so log only its type and place.
            line["error"] = record.exc_info[0].__name__
            line["stack"] = [
                f"{frame.filename}:{frame.lineno} {frame.name}"
                for frame in traceback.extract_tb(record.exc_info[2])
            ]
        return json.dumps(line)


class _JsonHandler(logging.StreamHandler):  # type: ignore[type-arg]
    """Marks our handler, so that a second call can replace it."""


def configure_logging() -> None:
    root = logging.getLogger()
    for handler in list(root.handlers):
        if isinstance(handler, _JsonHandler):
            root.removeHandler(handler)
    handler = _JsonHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    # Uvicorn has its own text handlers. Send its records to the JSON handler.
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    # The HTTP client logs full URLs at INFO level.
    logging.getLogger("httpx2").setLevel(logging.WARNING)


class RequestMiddleware:
    """Gives each request an ID, logs it, and hides the detail of unknown errors."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        current = uuid.uuid4().hex
        context = request_id.set(current)
        started = time.monotonic()
        status: int | None = None

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["x-request-id"] = current
            await send(message)

        try:
            try:
                await self.app(scope, receive, send_with_id)
            except Exception:
                log.exception("unknown error")
                if status is not None:
                    # The response has started. Stop it without the original detail.
                    raise RuntimeError("response failed") from None
                response = error_response(500, "internal_error", "Something went wrong.")
                await response(scope, receive, send_with_id)
            # Log the route template. The real path and query can hold personal data.
            log.info(
                "request",
                extra={
                    "method": scope["method"],
                    "route": getattr(scope.get("route"), "path", None),
                    "status": status,
                    "duration_ms": round((time.monotonic() - started) * 1000),
                },
            )
        finally:
            request_id.reset(context)
