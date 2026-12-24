from typing import Literal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from prooflead.errors import ApiError


class Item(BaseModel):
    count: int
    kind: Literal["a", "b"] = "a"


@pytest.fixture
def routes(app: FastAPI) -> None:
    @app.get("/boom")
    def boom() -> None:
        raise RuntimeError("secret-xyz")

    @app.post("/items")
    def items(item: Item) -> None:
        return None

    @app.get("/conflict")
    def conflict() -> None:
        raise ApiError(409, "version_conflict", "The record changed.", {"version": "Old."})


pytestmark = pytest.mark.usefixtures("routes", "signed_in")


def test_unknown_error_hides_detail(client: TestClient) -> None:
    response = client.get("/boom")

    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "secret-xyz" not in response.text
    assert response.headers["x-request-id"]


def test_validation_error_shape(client: TestClient) -> None:
    response = client.post("/items", json={"count": "secret-xyz"})

    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert set(error["fields"]) == {"count"}
    assert "secret-xyz" not in response.text


def test_missing_field_is_named(client: TestClient) -> None:
    response = client.post("/items", json={})

    assert response.json()["error"]["fields"] == {"count": "This field is required."}


def test_broken_json_is_an_invalid_request(client: TestClient) -> None:
    response = client.post(
        "/items", content="{secret-xyz", headers={"content-type": "application/json"}
    )

    assert response.status_code == 422
    assert set(response.json()["error"]["fields"]) == {"body"}
    assert "secret-xyz" not in response.text


def test_api_error_shape(client: TestClient) -> None:
    response = client.get("/conflict")

    assert response.status_code == 409
    assert response.json() == {
        "error": {
            "code": "version_conflict",
            "message": "The record changed.",
            "fields": {"version": "Old."},
        }
    }


@pytest.mark.parametrize(
    ("method", "path", "status", "code"),
    [("GET", "/nothing", 404, "not_found"), ("DELETE", "/items", 405, "method_not_allowed")],
)
def test_framework_errors_have_the_same_shape(
    client: TestClient, method: str, path: str, status: int, code: str
) -> None:
    response = client.request(method, path)

    assert response.status_code == status
    assert response.json()["error"]["code"] == code
    assert response.json()["error"]["fields"] == {}
