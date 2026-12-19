"""Exercise the LLM API with stub HTTP responses at the component boundary."""

import asyncio
import base64
from io import BytesIO
import json
from urllib.error import HTTPError, URLError

import jsonschema
import pytest

from conftest import OLLAMA, OLLAMA_MOUTH, VISION_MODEL
import llm_registry
from main import extract_prompt_for

PNG = b"\x89PNG\r\n\x1a\n" + b"test image"
IMAGE = base64.b64encode(PNG).decode()
WORK = [
    ("/api/llm/ask", {"question": "q", "images": [IMAGE]}),
    ("/api/llm/extract", {"images": [IMAGE]}),
]


def ndjson(*events):
    return BytesIO(b"".join(json.dumps(event).encode() + b"\n" for event in events))


def answer(content="ok", *, model=None):
    return ndjson({"message": {"content": content}, "done": True, "model": model})


# JSON Schema for the structured extraction result (mirrors EXTRACT_PROMPT).
EXTRACT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": ["string", "null"]},
        "date": {"type": ["string", "null"]},
        "body": {"type": ["string", "null"]},
        "reagents": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "amount": {"type": ["string", "null"]},
                    "cas_number": {"type": ["string", "null"]},
                },
                "required": ["name"],
            },
        },
        "instruments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "model": {"type": ["string", "null"]},
                },
                "required": ["name"],
            },
        },
        "conditions": {
            "type": "object",
            "properties": {
                "temperature": {"type": ["string", "null"]},
                "time": {"type": ["string", "null"]},
                "other": {"type": ["string", "null"]},
            },
        },
        "results": {"type": ["string", "null"]},
        "tags": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["title", "date", "body", "reagents", "instruments", "conditions", "results", "tags"],
}

SAMPLE_EXTRACTION = {
    "title": "Polymer synthesis run 12",
    "date": "2026-08-01",
    "body": "Mixed styrene 2.0 g with AIBN 20 mg at 70 C for 6 h.",
    "reagents": [
        {"name": "styrene", "amount": "2.0 g", "cas_number": "100-42-5"},
        {"name": "AIBN", "amount": "20 mg", "cas_number": None},
    ],
    "instruments": [{"name": "oil bath", "model": None}],
    "conditions": {"temperature": "70 C", "time": "6 h", "other": None},
    "results": "White precipitate obtained.",
    "tags": ["polymer", "radical"],
}

def test_status_and_notice_probe_only_when_requested(logged_in, configure_llm):
    calls = []

    def opener(request, *, timeout):
        calls.append(request.full_url)
        return ndjson({"models": [{"name": "other"}]})

    configure_llm(openers={"ollama": opener})
    expected = {"code": "model_not_listed", "args": {"field": "model", "model": VISION_MODEL}}
    for query in ("", "?notices=0", "?notices=true"):
        row, = logged_in.get("/api/llm/choices" + query).json()["choices"]
        assert row["available"] and row["notice"] is None
    assert calls == []
    row, = logged_in.get("/api/llm/choices?notices=1").json()["choices"]
    assert row["available"] and row["notice"] == expected
    assert calls == [OLLAMA + "/api/tags"]
    assert logged_in.get("/api/llm/status").json() == {"enabled": True, "reason": None}


@pytest.mark.parametrize("configured,names,notice", [
    ("gemma3", ["gemma3:latest"], False),
    ("gemma3:latest", ["gemma3"], False),
    ("gemma3", ["gemma3:12b"], True),
    ("gemma3", ["gemma3-next"], True),
    ("gemma3", [], False),
])
def test_ollama_checks_listing_without_disabling_mouth(logged_in, configure_llm, configured, names, notice):
    def opener(request, *, timeout):
        return ndjson({"models": [{"name": name} for name in names]})

    configure_llm([{**OLLAMA_MOUTH, "model": configured}], openers={"ollama": opener})
    row, = logged_in.get("/api/llm/choices?notices=1").json()["choices"]
    assert row["available"]
    assert bool(row["notice"]) is notice


def test_unreachable_status_hides_upstream_details(logged_in, configure_llm):
    def opener(request, *, timeout):
        assert request.full_url.endswith("/api/tags")
        raise URLError("refused by private host")

    configure_llm(openers={"ollama": opener})
    assert logged_in.get("/api/llm/status").json() == {"enabled": False, "reason": "unreachable"}
    response = logged_in.put("/api/llm/choice", json={"id": "ollama"})
    assert response.status_code == 409 and response.json()["code"] == "unreachable"


@pytest.mark.parametrize("models,listed_model,image_model", [
    ({}, VISION_MODEL, VISION_MODEL),
    ({"chat": "text-model", "vision": "image-model"}, "text-model", "image-model"),
])
def test_ask_and_extract_send_request_options_and_use_final_metadata(
    logged_in, configure_llm, monkeypatch, models, listed_model, image_model,
):
    calls, requests = [], []

    def opener(request, *, timeout):
        assert request.full_url == OLLAMA + "/api/chat"
        calls.append(json.loads(request.data))
        return answer(json.dumps(SAMPLE_EXTRACTION), model="reported-model")

    real_astream = llm_registry.astream

    def capture(mouth, request, **kwargs):
        requests.append(request)
        return real_astream(mouth, request, **kwargs)

    monkeypatch.setattr(llm_registry, "astream", capture)
    configure_llm([{**OLLAMA_MOUTH, "models": models}], openers={"ollama": opener})
    row, = logged_in.get("/api/llm/choices").json()["choices"]
    assert row["model"] == listed_model
    metadata = {
        "mouth_id": "ollama", "label": "Ollama",
        "model": "reported-model", "model_source": "reported",
    }
    for endpoint, payload in WORK:
        response = logged_in.post(endpoint, json={**payload, "model": "ignored"})
        assert response.status_code == 200
        body = response.json()
        if endpoint.endswith("/ask"):
            assert json.loads(body.pop("answer")) == SAMPLE_EXTRACTION
        else:
            data = body.pop("data")
            jsonschema.validate(data, EXTRACT_SCHEMA)
            assert data == SAMPLE_EXTRACTION
        assert body == metadata
    for request, schema in zip(requests, (None, {"type": "object"}), strict=True):
        assert request.timeout == 120
        assert request.rules["version"] == "benchlens-1"
        assert request.lang == "en"
        assert "lang" not in request.rules
        assert request.rules["text"] == llm_registry.SYSTEM_RULES
        assert request.system.startswith(llm_registry.SYSTEM_RULES)
        assert request.schema == schema
    assert "format" not in calls[0]
    assert calls[1]["format"] == {"type": "object"}
    assert "temperature" not in calls[0]["options"]
    assert calls[1]["options"]["temperature"] == 0.1
    for call, request in zip(calls, requests, strict=True):
        assert call["model"] == image_model
        assert call["options"]["num_ctx"] == 32768
        assert "think" not in call
        assert call["messages"] == [{
            "role": "user", "images": [IMAGE],
            "content": llm_registry.SYSTEM_RULES + "\n\n---\n\n" + request.messages[0].text,
        }]


@pytest.mark.parametrize("work,options,expected_lang,expected_hint", [
    (0, {"ui_lang": "ja"}, "ja", None),
    (0, {"ui_lang": "en", "language": "ja"}, "en", None),
    (0, {"ui_lang": "auto"}, "en", None),
    (0, {}, "en", None),
    (1, {"language": "ja", "ui_lang": "en"}, "ja", "in Japanese"),
    (1, {"language": "en", "ui_lang": "ja"}, "en", "in English"),
    (1, {"language": "auto", "ui_lang": "ja"}, "ja", None),
    (1, {"ui_lang": "ja"}, "ja", None),
    (1, {"language": "klingon", "ui_lang": "auto"}, "en", None),
    (1, {}, "en", None),
])
def test_request_language(
    logged_in, configure_llm, monkeypatch, work, options, expected_lang, expected_hint,
):
    real_astream = llm_registry.astream

    def capture(mouth, request, **kwargs):
        assert request.lang == expected_lang
        prompt = request.messages[-1].text
        for hint in ("in Japanese", "in English"):
            assert (hint in prompt) == (hint == expected_hint)
        return real_astream(mouth, request, **kwargs)

    monkeypatch.setattr(llm_registry, "astream", capture)
    configure_llm(openers={"ollama": lambda request, timeout: answer("{}")})
    endpoint, payload = WORK[work]
    assert logged_in.post(endpoint, json={**payload, **options}).status_code == 200


@pytest.mark.parametrize("output", [
    '{"title": "note"}',
    '```\n{"title": "note"}\n```',
    '```json\n{"title": "note"}\n```',
    'Result: {"title": "note"}',
    '{"title": "note"} End of result.',
    'Result: {"title": "note"} End of result. }',
])
def test_extract_uses_component_json_reader(logged_in, configure_llm, output):
    configure_llm(openers={"ollama": lambda request, timeout: answer(output)})
    response = logged_in.post(WORK[1][0], json=WORK[1][1])
    assert response.status_code == 200
    assert response.json()["data"] == {"title": "note"}


@pytest.mark.parametrize("output", [
    '{"private answer": NaN}',
    'Use {name}: {"title": "private answer"}',
    '[{"title": "private answer"}]',
    'unparseable private answer',
])
def test_extract_returns_bad_json_without_exposing_reply(logged_in, configure_llm, output, caplog):
    configure_llm(openers={"ollama": lambda request, timeout: answer(output)})
    response = logged_in.post(WORK[1][0], json=WORK[1][1])
    assert response.status_code == 502
    assert response.json() == {"detail": "LLM request failed", "code": "bad_json", "args": {}}
    assert "private answer" not in caplog.text


def test_ollama_oversized_input_returns_413_before_http(logged_in, configure_llm):
    def unexpected(request, *, timeout):
        pytest.fail("Ollama should reject oversized input before HTTP")

    configure_llm([{**OLLAMA_MOUTH, "num_ctx": 300}], openers={"ollama": unexpected})
    response = logged_in.post(WORK[0][0], json={"question": "q" * 300})
    assert response.status_code == 413
    assert response.json() == {
        "detail": "The input is too long for the model",
        "code": "input_too_large",
        "args": {"limit": 300},
    }


def test_ollama_context_refusal_returns_413(logged_in, configure_llm):
    body = b'{"error":"request (42000 tokens) exceeds the available context size (32768 tokens)"}'

    def opener(request, *, timeout):
        assert json.loads(request.data)["truncate"] is False
        raise HTTPError(request.full_url, 400, "context", {}, BytesIO(body))

    configure_llm(openers={"ollama": opener})
    response = logged_in.post(WORK[0][0], json=WORK[0][1])
    assert response.status_code == 413
    assert response.json() == {"detail": "LLM input is too large", "code": "context_too_large", "args": {}}


@pytest.mark.parametrize("terminal,code", [
    ([], "truncated"), ([{"error": "private upstream failure"}], "backend_error"),
])
def test_partial_text_is_discarded_without_done(logged_in, configure_llm, terminal, code):
    def opener(request, *, timeout):
        return ndjson({"message": {"content": "private partial answer"}}, *terminal)

    configure_llm(openers={"ollama": opener})
    response = logged_in.post(WORK[0][0], json=WORK[0][1])
    assert response.status_code == 502
    assert response.json() == {"detail": "LLM request failed", "code": code, "args": {}}
    assert "private" not in response.text


def test_rules_not_delivered_returns_500(logged_in, configure_llm, monkeypatch):
    def unexpected_http(*args, **kwargs):
        pytest.fail("A request without a user message must never reach HTTP")

    configure_llm(openers={"ollama": unexpected_http})
    real_astream = llm_registry.astream

    def without_user(mouth, request, **kwargs):
        request.messages = []
        return real_astream(mouth, request, **kwargs)

    monkeypatch.setattr(llm_registry, "astream", without_user)
    response = logged_in.post(WORK[0][0], json=WORK[0][1])
    assert response.status_code == 500
    assert response.json() == {
        "detail": "Could not deliver LLM rules in the required location",
        "code": "rules_not_delivered", "args": {},
    }


@pytest.mark.parametrize("status,body,expected_status,code", [
    (404, b"model 'test-vision-model' not found", 409, "no_model"),
    (404, b"map not found", 502, "http_404"),
    (500, b"internal path /srv/ollama/models", 502, "http_500"),
])
def test_ollama_http_errors_are_safe(logged_in, configure_llm, status, body, expected_status, code):
    def opener(request, *, timeout):
        raise HTTPError(request.full_url, status, "private", {}, BytesIO(body))

    configure_llm(openers={"ollama": opener})
    response = logged_in.post(WORK[0][0], json=WORK[0][1])
    assert response.status_code == expected_status
    assert response.json()["code"] == code
    if code == "http_500":
        assert response.json()["detail"] == "LLM error: the model server returned status 500"
    assert body.decode() not in response.text


@pytest.mark.parametrize("payload,code,args", [
    ({"images": ["!"]}, "image_type_unsupported", {}),
    ({"images": ["aGVsbG8="]}, "image_type_unsupported", {}),
    ({"images": [IMAGE, IMAGE]}, "images_too_many", {"count": 2, "limit": 1}),
    ({"images": [IMAGE]}, "image_too_large", {"bytes": len(PNG), "limit": 10}),
])
def test_image_preflight_returns_400(logged_in, configure_llm, payload, code, args):
    configure_llm([{**OLLAMA_MOUTH, "image_limits": {"max_count": 1, "max_image_bytes": 10}}])
    for endpoint, body in WORK:
        response = logged_in.post(endpoint, json={**body, **payload})
        assert response.status_code == 400
        assert response.json()["detail"].startswith("Invalid image")
        assert response.json()["code"] == code and response.json()["args"] == args


def test_extract_requires_image_and_mouth_must_support_images(logged_in, configure_llm):
    response = logged_in.post(WORK[1][0], json={"images": []})
    assert response.status_code == 400
    assert response.json() == {"detail": "Select at least one image", "code": "images_required", "args": {}}
    configure_llm([{**OLLAMA_MOUTH, "images": False}])
    response = logged_in.post(WORK[0][0], json=WORK[0][1])
    assert response.status_code == 409 and response.json()["code"] == "images_unsupported"


def test_chat_decodes_images_off_the_event_loop(logged_in, configure_llm, monkeypatch):
    configure_llm(openers={"ollama": lambda *args, **kwargs: answer()})
    decode = llm_registry._decode_images
    calls = []

    def decode_in_worker(images):
        with pytest.raises(RuntimeError, match="no running event loop"):
            asyncio.get_running_loop()
        calls.append(images)
        return decode(images)

    monkeypatch.setattr(llm_registry, "_decode_images", decode_in_worker)
    assert logged_in.post(WORK[0][0], json=WORK[0][1]).status_code == 200
    assert calls == [[IMAGE]]


def test_openai_uses_configured_model_and_key_without_probing(logged_in, configure_llm, monkeypatch):
    mouth = {
        "id": "cloud", "kind": "openai-api", "base_url": "https://api.example.test/v1",
        "model": "configured-model", "images": True, "api_key_env": "TEST_CLOUD_KEY",
    }

    def opener(request, *, timeout):
        assert request.full_url == mouth["base_url"] + "/chat/completions"
        assert request.get_header("Authorization") == "Bearer test-key"
        assert json.loads(request.data)["model"] == mouth["model"]
        return BytesIO(
            b'data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\n'
            b'data: [DONE]\n\n'
        )

    monkeypatch.delenv("TEST_CLOUD_KEY", raising=False)
    configure_llm([mouth], default="cloud", openers={"cloud": opener})
    assert logged_in.get("/api/llm/status").json() == {"enabled": False, "reason": "key_env_missing"}
    response = logged_in.post(WORK[0][0], json=WORK[0][1])
    assert response.status_code == 409 and response.json()["code"] == "key_env_missing"
    monkeypatch.setenv("TEST_CLOUD_KEY", "test-key")
    assert logged_in.get("/api/llm/status").json() == {"enabled": True, "reason": None}
    response = logged_in.post(WORK[0][0], json={**WORK[0][1], "model": "expensive-model"})
    assert response.status_code == 200
    assert response.json()["answer"] == "ok"


def test_openai_ask_and_extract_keep_question_images_and_temperature(logged_in, configure_llm):
    calls = []
    mouth = {"id": "cloud", "kind": "openai-api", "base_url": "http://localhost:11434/v1",
             "model": "test-vision-model", "images": True}

    def opener(request, *, timeout):
        calls.append(json.loads(request.data))
        reply = {"choices": [{"delta": {"content": "{}"}, "finish_reason": "stop"}]}
        return BytesIO(f"data: {json.dumps(reply)}\n\ndata: [DONE]\n\n".encode())

    configure_llm([mouth], default="cloud", openers={"cloud": opener})
    prompt = "Describe the picture."
    assert logged_in.post("/api/llm/ask", json={"question": prompt, "images": [IMAGE]}).status_code == 200
    response = logged_in.post("/api/llm/extract", json={"images": [IMAGE], "language": "ja"})
    assert response.status_code == 200 and response.json()["data"] == {}
    assert "temperature" not in calls[0] and "response_format" not in calls[0]
    assert calls[1]["temperature"] == 0.1
    assert calls[1]["response_format"] == {"type": "json_schema", "json_schema": {
        "name": "answer", "schema": {"type": "object"}, "strict": False,
    }}
    for call, expected in zip(calls, (prompt, extract_prompt_for("ja")), strict=True):
        user, = call["messages"]
        assert user == {"role": "user", "content": [
            {"type": "text", "text": llm_registry.SYSTEM_RULES + "\n\n---\n\n" + expected},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + IMAGE}},
        ]}


def test_work_and_status_require_login(client):
    assert client.get("/api/llm/status").status_code == 401
    for endpoint, payload in WORK:
        assert client.post(endpoint, json=payload).status_code == 401


def test_docs_routes_are_disabled(client):
    response = client.get("/openapi.json")
    assert response.status_code == 404 or "openapi" not in response.text.lower()
    assert "swagger" not in client.get("/docs").text.lower()
