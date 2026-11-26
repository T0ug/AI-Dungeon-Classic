import json

import httpx
import pytest

from app.backends import BackendError, BackendUnavailable, ModelNotFound, OpenAICompatClient
from app.config import InferenceSettings


def client_with(handler, **kwargs):
    return OpenAICompatClient("http://local/v1", transport=httpx.MockTransport(handler), **kwargs)


def ok_response(text=" a door.", **extra):
    body = {"choices": [{"text": text, "finish_reason": "stop"}], "usage": {"prompt_tokens": 30, "completion_tokens": 4}}
    body.update(extra)
    return httpx.Response(200, json=body)


def test_payload_is_text_completion():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization")
        seen["body"] = json.loads(request.content)
        return ok_response(timings={"predicted_ms": 2000})

    result = client_with(handler, api_key="k").complete("You notice", "qwen", InferenceSettings(), seed=9)
    body = seen["body"]
    assert seen["url"] == "http://local/v1/completions"
    assert seen["auth"] == "Bearer k"
    assert "messages" not in body and "system" not in body
    assert body["prompt"] == "You notice" and body["model"] == "qwen"
    assert body["max_tokens"] == 60 and body["seed"] == 9 and body["stream"] is False
    assert body["stop"] == [">", "<|endoftext|>"]
    assert body["top_k"] == 40 and body["repeat_penalty"] == 1.1764 and body["repetition_penalty"] == 1.1764
    assert result.text == " a door." and result.generated_tokens == 4 and result.prompt_tokens == 30
    assert result.tokens_per_second == pytest.approx(2.0)
    assert result.done_reason == "stop"


def test_without_extras_and_stop_limits():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return ok_response()

    settings = InferenceSettings(stop=["a", "b", "c", "d", "e"])
    client_with(handler, send_extras=False).complete("x", "m", settings, seed=1)
    assert "top_k" not in seen["body"] and "repeat_penalty" not in seen["body"]
    assert seen["body"]["stop"] == ["a", "b", "c", "d"]


def test_empty_stop_is_omitted():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return ok_response()

    client_with(handler).complete("x", "m", InferenceSettings(stop=[]), seed=1)
    assert "stop" not in seen["body"]


@pytest.mark.parametrize(
    "response, error",
    [
        (httpx.Response(401, json={"error": {"message": "bad key"}}), BackendError),
        (httpx.Response(404, json={"error": "not found"}), ModelNotFound),
        (httpx.Response(500, json={"error": {"message": "boom"}}), BackendError),
        (httpx.Response(200, json={"unexpected": True}), BackendError),
    ],
)
def test_errors(response, error):
    with pytest.raises(error):
        client_with(lambda request: response).complete("x", "m", InferenceSettings(), seed=1)


def test_connection_refused():
    def handler(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(BackendUnavailable):
        client_with(handler).complete("x", "m", InferenceSettings(), seed=1)
    assert not client_with(handler).status("m").reachable


def test_status_lists_models():
    def handler(request):
        assert request.url.path == "/v1/models"
        return httpx.Response(200, json={"data": [{"id": "qwen3-1.7b-base"}, {"id": "llama"}]})

    client = client_with(handler)
    assert client.status("qwen3-1.7b-base").model_available
    st = client.status("other")
    assert st.reachable and not st.model_available and "qwen3-1.7b-base" in st.message


def test_single_model_server_accepts_any_name():
    def handler(request):
        return httpx.Response(200, json={"data": [{"id": "model.gguf"}]})

    assert client_with(handler).status("whatever").model_available
