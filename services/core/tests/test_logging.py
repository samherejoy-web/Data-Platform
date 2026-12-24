import json
import logging
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from prooflead.logging import configure_logging


def log_lines(capsys: pytest.CaptureFixture[str]) -> list[dict[str, Any]]:
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def test_logs_redact(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging()

    logging.getLogger("prooflead.test").info(
        "sign in",
        extra={
            "email": "a@b.example",
            "phone": "+1 202 555 0100",
            "authorization": "Bearer abc",
            "token": "abc",
            "context": {"user_email": "a@b.example", "items": [{"token": "abc"}]},
            "account_id": "acc-1",
        },
    )

    (line,) = log_lines(capsys)
    assert line["message"] == "sign in"
    for key in ("email", "phone", "authorization", "token"):
        assert line[key] == "[redacted]"
    assert line["context"] == {"user_email": "[redacted]", "items": [{"token": "[redacted]"}]}
    assert line["account_id"] == "acc-1"


def test_logs_redact_an_email_in_the_message(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging()

    logging.getLogger("prooflead.test").warning("no user %s", "a@b.example")

    (line,) = log_lines(capsys)
    assert line["message"] == "no user [redacted]"


def test_logs_do_not_contain_exception_messages(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging()

    try:
        raise ValueError("secret-xyz")
    except ValueError:
        logging.getLogger("prooflead.test").exception("failed")

    output = capsys.readouterr().out
    assert "secret-xyz" not in output
    assert json.loads(output)["error"] == "ValueError"


@pytest.mark.usefixtures("signed_in")
def test_request_id_is_in_the_header_and_the_log(
    app: FastAPI, client: TestClient, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging()

    @app.get("/people/{person}")
    def person_route(person: str) -> None:
        logging.getLogger("prooflead.test").info("inside")

    response = client.get("/people/a@b.example?phone=2025550100")

    request_id = response.headers["x-request-id"]
    lines = log_lines(capsys)
    assert [line["request_id"] for line in lines] == [request_id, request_id]
    assert lines[1]["route"] == "/people/{person}"
    assert lines[1]["status"] == 200
    assert "2025550100" not in json.dumps(lines)
    assert "a@b.example" not in json.dumps(lines)


def test_each_request_gets_a_new_id(client: TestClient) -> None:
    first = client.get("/health/live", headers={"x-request-id": "from-outside"})
    second = client.get("/health/live")

    assert first.headers["x-request-id"] != "from-outside"
    assert first.headers["x-request-id"] != second.headers["x-request-id"]
