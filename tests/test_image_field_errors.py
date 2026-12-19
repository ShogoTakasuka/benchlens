"""Check image field validation and the maximum size of a 422 detail list."""

import json

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from auth_router import AccountRoute
from main import request_validation_error_response
from test_llm import WORK, answer
from test_llm_cli import cli, mark_logged_in


@pytest.mark.parametrize("endpoint,payload", WORK, ids=["ask", "extract"])
@pytest.mark.parametrize("images", [
    pytest.param([1, 1, 1], id="numbers"),
    pytest.param([{}], id="object"),
    pytest.param([[]], id="nested-list"),
    pytest.param([None], id="null"),
    pytest.param(["ok", 1], id="mixed"),
    pytest.param([1] * 200_000, id="many-numbers"),
])
def test_invalid_images_report_one_field_error(logged_in, endpoint, payload, images):
    response = logged_in.post(endpoint, json={**payload, "images": images})

    assert response.status_code == 422
    assert response.json()["detail"] == [{
        "loc": ["body", "images"],
        "msg": "Value error, images must be a list of strings",
        "type": "value_error",
    }]


@pytest.mark.parametrize("endpoint,payload", WORK, ids=["ask", "extract"])
def test_string_images_reach_the_llm(logged_in, configure_llm, endpoint, payload):
    images = payload["images"] * 25
    sent_images = []

    def opener(request, *, timeout):
        sent_images.append(json.loads(request.data)["messages"][0]["images"])
        return answer("{}")

    configure_llm(openers={"ollama": opener})
    response = logged_in.post(endpoint, json={**payload, "images": images})

    assert response.status_code == 200
    assert sent_images == [images]


@pytest.mark.parametrize("endpoint,payload", WORK, ids=["ask", "extract"])
def test_claude_image_limit_reports_submitted_count(logged_in, cli, endpoint, payload):
    make, users = cli
    root, *_ = make("claude", structured=True)
    mark_logged_in(root, users[0], "claude")

    response = logged_in.post(endpoint, json={**payload, "images": payload["images"] * 30})

    assert response.status_code == 400
    assert response.json()["code"] == "images_too_many"
    assert response.json()["args"] == {"count": 30, "limit": 20}


@pytest.mark.parametrize("route_class", [APIRoute, AccountRoute], ids=["main", "account"])
def test_validation_response_keeps_only_first_twenty_errors(route_class):
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, request_validation_error_response)
    app.router.route_class = route_class

    @app.post("/validate")
    async def validate(values: list[str]):
        return values

    with TestClient(app) as client:
        response = client.post("/validate", json=[1] * 25)

    assert response.status_code == 422
    assert response.json()["detail"] == [
        {"loc": ["body", index], "msg": "Input should be a valid string", "type": "string_type"}
        for index in range(20)
    ]
