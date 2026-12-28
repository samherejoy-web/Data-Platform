"""One error shape for all API responses."""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

_HTTP_CODES = {404: "not_found", 405: "method_not_allowed"}


class ApiError(Exception):
    def __init__(
        self, status: int, code: str, message: str, fields: dict[str, str] | None = None
    ) -> None:
        super().__init__(code)
        self.status = status
        self.code = code
        self.message = message
        self.fields = fields or {}
        self.headers: dict[str, str] = {}


def error_response(
    status: int, code: str, message: str, fields: dict[str, str] | None = None
) -> JSONResponse:
    error = {"code": code, "message": message, "fields": fields or {}}
    return JSONResponse({"error": error}, status_code=status)


async def _api_error(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, ApiError)  # noqa: S101 - narrows the type for mypy
    response = error_response(error.status, error.code, error.message, error.fields)
    response.headers.update(error.headers)
    return response


async def _validation_error(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RequestValidationError)  # noqa: S101
    fields = {}
    for item in error.errors():
        source, *path = item["loc"]
        # For broken JSON the path is a character position, not a field name.
        if item["type"] == "json_invalid":
            path = []
        name = ".".join(str(part) for part in path) or str(source)
        # Pydantic messages can repeat the rejected value, so we use our own.
        fields[name] = (
            "This field is required." if item["type"] == "missing" else "This value is not valid."
        )
    return error_response(422, "invalid_request", "The request is not valid.", fields)


async def _http_error(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, HTTPException)  # noqa: S101
    code = _HTTP_CODES.get(error.status_code, "http_error")
    response = error_response(error.status_code, code, str(error.detail))
    response.headers.update(error.headers or {})
    return response


def add_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(HTTPException, _http_error)
