import json

import httpx
import pytest

from app.backends import BackendError, BackendTimeout, BackendUnavailable, ModelNotFound, OllamaClient
from app.config import InferenceSettings


def client_with(handler):
    return OllamaClient(transport=httpx.MockTransport(handler))


def test_payload_is_raw_completion_without_chat_markers():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"response": " a door.", "eval_count": 4, "eval_duration": 2_000_000_000,
                                         "prompt_eval_count": 40, "done_reason": "stop"})

    result = client_with(handler).complete("You notice", "aidungeon", InferenceSettings(), seed=7)
    body = seen["body"]
    assert seen["url"].endswith("/api/generate")
    assert body["raw"] is True and body["stream"] is False
    assert body["prompt"] == "You notice"
    assert "system" not in body and "messages" not in body and "template" not in body
    opts = body["options"]
    assert opts == {
        "temperature": 0.4, "top_p": 0.9, "top_k": 40, "repeat_penalty": 1.1764, "repeat_last_n": 900,
        "num_ctx": 1024, "num_predict": 60, "stop": [">", "<|endoftext|>"], "seed": 7,
    }
    assert body["keep_alive"] == "30m"
    assert result.text == " a door."
    assert result.generated_tokens == 4 and result.prompt_tokens == 40
    assert result.tokens_per_second == pytest.approx(2.0)


def test_connection_refused():
    def handler(request):
        raise httpx.ConnectError("refused")

    with pytest.raises(BackendUnavailable) as err:
        client_with(handler).complete("x", "aidungeon", InferenceSettings(), seed=1)
    assert "Ollama" in err.value.user_message


def test_timeout():
    def handler(request):
        raise httpx.ReadTimeout("slow")

    with pytest.raises(BackendTimeout):
        client_with(handler).complete("x", "aidungeon", InferenceSettings(), seed=1)


@pytest.mark.parametrize("use_chat", [False, True], ids=["raw", "chat"])
@pytest.mark.parametrize("num_ctx,timeout,expected_read", [
    (1024, 180.0, 180.0),
    (8192, 180.0, 180.0),
    (16384, 180.0, 300.0),
    (16384, 600.0, 600.0),
    (16384, httpx.Timeout(180.0, connect=7.0, write=11.0, pool=13.0), 300.0),
    (16384, httpx.Timeout(180.0, read=None, connect=7.0, write=11.0, pool=13.0), None),
], ids=["classic", "8k-boundary", "16k", "longer-custom", "separate-phases", "unlimited-read"])
def test_large_context_extends_only_finite_read_timeout(use_chat, num_ctx, timeout, expected_read):
    seen = []

    def handler(request):
        seen.append(dict(request.extensions["timeout"]))
        return httpx.Response(200, json={"response": "It rains.", "message": {"content": "It rains."}})

    original = httpx.Timeout(timeout).as_dict()
    backend = OllamaClient(timeout=timeout, transport=httpx.MockTransport(handler))

    def generate(context):
        settings = InferenceSettings(num_ctx=context)
        if use_chat:
            backend.complete_chat("Narrate.", [{"role": "user", "content": "Wait."}], "test", settings, 1)
        else:
            backend.complete("You wait.", "test", settings, 1)

    try:
        generate(num_ctx)
        generate(1024)  # uma chamada maior não altera permanentemente o timeout do cliente
    finally:
        backend.close()

    assert seen == [{**original, "read": expected_read}, original]


def test_model_not_found():
    def handler(request):
        return httpx.Response(404, json={"error": "model 'nope' not found"})

    with pytest.raises(ModelNotFound) as err:
        client_with(handler).complete("x", "nope", InferenceSettings(), seed=1)
    assert "nope" in err.value.user_message


def test_server_error_message():
    def handler(request):
        return httpx.Response(500, json={"error": "boom"})

    with pytest.raises(BackendError) as err:
        client_with(handler).complete("x", "aidungeon", InferenceSettings(), seed=1)
    assert "boom" in err.value.user_message


def test_status_with_model():
    def handler(request):
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.18"})
        return httpx.Response(200, json={"models": [{"name": "aidungeon:latest"}, {"name": "qwen3:0.6b"}]})

    status = client_with(handler).status("aidungeon")
    assert status.reachable and status.model_available and status.version == "0.40.18"


def test_status_without_model():
    def handler(request):
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "1"})
        return httpx.Response(200, json={"models": [{"name": "qwen3:0.6b"}]})

    status = client_with(handler).status("aidungeon")
    assert status.reachable and not status.model_available
    assert "aidungeon" in status.message


def test_status_offline():
    def handler(request):
        raise httpx.ConnectError("refused")

    status = client_with(handler).status("aidungeon")
    assert not status.reachable and not status.model_available
