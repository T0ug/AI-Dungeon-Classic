"""TranslateGemma (formato oficial, só narração, em tempo real) e o botão Parar."""

import json
import random
import threading

import httpx
from fastapi.testclient import TestClient

from app.backends import OllamaClient
from app.backends.base import GenerationResult
from app.config import AppConfig, TranslationSettings
from app.engine import StoryEngine, create_story
from app.server import create_app
from app.storage import StorageManager
from app.translation.service import TranslationService, narration_only, translategemma_prompt

from conftest import FakeBackend, FakeChatBackend, WordTokenizer


# -- formato oficial e rota (só narração) --------------------------------------------


def test_official_translategemma_prompt():
    prompt = translategemma_prompt("You open the door.", "en", "pt")
    assert prompt == (
        "You are a professional English (en) to Portuguese (pt-BR) translator. Your goal is to accurately "
        "convey the meaning and nuances of the original English text while adhering to Portuguese grammar, "
        "vocabulary, and cultural sensitivities.\n"
        "Produce only the Portuguese translation, without any additional explanations or commentary. "
        "Please translate the following English text into Portuguese:\n\n\nYou open the door."
    )


def test_ollama_translate_prompt_is_one_user_message_on_cpu():
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        body = "".join(json.dumps(c) + "\n" for c in (
            {"message": {"content": "Você abre"}, "done": False},
            {"message": {"content": " a porta."}, "done": False},
            {"message": {"content": ""}, "done": True}))
        return httpx.Response(200, content=body.encode())

    client = OllamaClient("http://ollama", transport=httpx.MockTransport(handler))
    pieces = []
    out = client.translate_prompt("PROMPT", "translategemma:4b", on_stream=pieces.append)
    assert out == "Você abre a porta." and pieces == ["Você abre", " a porta."]
    body = sent[0]
    assert body["messages"] == [{"role": "user", "content": "PROMPT"}]  # sem system
    assert body["options"]["num_gpu"] == 0 and body["options"]["temperature"] == 0
    assert "think" not in body


class FakeOllama:
    """Cliente com chat (modelos comuns) e translate_prompt (modelos de tradução)."""

    label = "Ollama"

    def __init__(self):
        self.prompts = []

    def chat(self, system, user, model, temperature=0.2, max_tokens=2048):
        return f"[chat]{user}"

    def translate_prompt(self, prompt, model, max_tokens=1024, on_stream=None, cancelled=None):
        self.prompts.append((model, prompt))
        text = prompt.rsplit("\n\n\n", 1)[1]
        if on_stream:
            on_stream("[pt]")
            on_stream(text)
        return f"[pt]{text}"


class FakeLibrary:
    def __init__(self, installed=True):
        self.installed = installed

    def status(self):
        return {"installed": self.installed, "packages": [], "job": None, "credit": ""}


def gemma_service(argos_installed=True):
    ollama = FakeOllama()
    service = TranslationService(FakeLibrary(argos_installed), {"ollama": ollama})
    service.argos.translate = lambda text, src, tgt: f"[argos-{tgt}]{text}"
    return service, ollama


def test_translategemma_translates_only_narration_and_argos_takes_the_input():
    service, ollama = gemma_service()
    settings = TranslationSettings(enabled=True, engine="llm", backend="ollama", model="translategemma:4b")
    assert narration_only(settings)
    streamed = []
    assert service.translate("The door creaks.", "en", "pt", settings, on_stream=streamed.append) == "[pt]The door creaks."
    assert streamed == ["[pt]", "The door creaks."]
    assert "Please translate the following English text into Portuguese:\n\n\nThe door creaks." in ollama.prompts[0][1]
    # o que o jogador escreve em português vai para o inglês pelo Argos
    assert service.translate("abro a porta", "pt", "en", settings) == "[argos-en]abro a porta"
    assert len(ollama.prompts) == 1


def test_input_without_argos_explains_what_to_download():
    service, _ = gemma_service(argos_installed=False)
    settings = TranslationSettings(enabled=True, engine="llm", backend="ollama", model="translategemma:4b")
    try:
        service.translate("abro a porta", "pt", "en", settings)
    except Exception as exc:  # noqa: BLE001
        assert "Argos" in str(exc)
    else:
        raise AssertionError("deveria pedir o Argos")


def test_other_llms_keep_the_chat_format():
    service, ollama = gemma_service()
    settings = TranslationSettings(enabled=True, engine="llm", backend="ollama", model="qwen3:4b")
    assert service.translate("Hi.", "en", "pt", settings) == "[chat]Hi."
    assert service.translate("Oi.", "pt", "en", settings) == "[chat]Oi."
    assert not ollama.prompts


def test_long_text_goes_in_chunks_with_the_same_layout():
    from app.translation.service import CHUNK_CHARS, chunk_for_translation

    paragraph = " ".join(f"Sentence number {i} is here." for i in range(200))  # ~5.8 mil caracteres
    text = paragraph + "\n\nA second short line."
    parts = chunk_for_translation(text)
    assert len(parts) >= 4 and all(len(chunk) <= CHUNK_CHARS for chunk, _ in parts)
    assert "".join(chunk + sep for chunk, sep in parts) == text  # remonta igual
    service, ollama = gemma_service()
    settings = TranslationSettings(enabled=True, engine="llm", backend="ollama", model="translategemma:4b")
    out = service.translate(text, "en", "pt", settings)
    assert len(ollama.prompts) == len([c for c, _ in parts if c.strip()])
    assert out.count("[pt]") == len(ollama.prompts)  # cada pedaço traduzido uma vez
    assert out.endswith("is here.\n\nA second short line.")  # a quebra de linha original ficou


def test_cut_translation_is_an_error_not_a_result():
    from app.backends.base import BackendError

    def handler(request):
        body = "".join(json.dumps(c) + "\n" for c in (
            {"message": {"content": "Metade"}, "done": False},
            {"message": {"content": ""}, "done": True, "done_reason": "length"}))
        return httpx.Response(200, content=body.encode())

    client = OllamaClient("http://ollama", transport=httpx.MockTransport(handler))
    try:
        client.translate_prompt("PROMPT", "translategemma:4b")
    except BackendError as exc:
        assert "cortada" in str(exc)
    else:
        raise AssertionError("uma tradução cortada não pode ser devolvida como pronta")


# -- narração traduzida depois da jogada, em tempo real ------------------------------


def gemma_app(tmp_path, responses):
    service, ollama = gemma_service()
    app = create_app(AppConfig(saves_dir=tmp_path / "s", data_dir=tmp_path / "d"), backend=FakeBackend(responses),
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path / "s"), translation=service)
    return TestClient(app), ollama


def test_narration_is_translated_after_the_turn_returns(tmp_path):
    client, ollama = gemma_app(tmp_path, [" a door.", " The goblin waves."])
    body = {"title": "T", "context": "You are a wizard.", "opening": "You see", "language": "en", "translate": True,
            "translation_engine": "llm", "translation_backend": "ollama", "translation_model": "translategemma:4b"}
    data = client.post("/api/stories", json=body).json()
    sid = data["story"]["id"]
    # a jogada volta sem esperar o TranslateGemma: a narração fica pendente
    assert not ollama.prompts
    assert any(u["pt"] is None and u["kind"] == "narr" for u in data["display"])
    assert all(u["key"] for u in data["display"])
    translated = client.post(f"/api/stories/{sid}/translate").json()
    assert all(u["pt"] is not None for u in translated["display"])
    assert any(u["pt"].startswith("[pt]") for u in translated["display"] if u["kind"] == "narr")
    assert client.get("/api/translate-live").json()["streams"] == []  # nada em andamento
    # a ação do jogador na tela vem pelo Argos, não pelo TranslateGemma
    act = client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "olho em volta"}).json()
    client.post(f"/api/stories/{sid}/translate")
    acts = [u for u in client.get(f"/api/stories/{sid}").json()["display"] if u["kind"] == "act"]
    assert acts and all(u["pt"].startswith("> [argos-pt]") for u in acts)
    assert all("olho em volta" not in p for _, p in ollama.prompts)
    assert act["story"]["turns"][-1]["action_raw"] == "olho em volta"


def test_translate_newest_paragraph_first_one_per_request(tmp_path):
    client, ollama = gemma_app(tmp_path, [" a door.", " The goblin waves.", " A troll growls."])
    body = {"title": "T", "context": "Ctx.", "opening": "You see", "language": "en", "translate": True,
            "translation_engine": "llm", "translation_backend": "ollama", "translation_model": "translategemma:4b"}
    sid = client.post("/api/stories", json=body).json()["story"]["id"]
    client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "olho"})
    client.post(f"/api/stories/{sid}/act", json={"mode": "do", "text": "corro"})
    first = client.post(f"/api/stories/{sid}/translate").json()
    narr = [u for u in first["display"] if u["kind"] == "narr"]
    # só o mais novo (o troll) foi traduzido neste pedido, e já está gravado
    assert [u["pt"] is not None for u in narr] == [False, False, True] and len(ollama.prompts) == 1
    saved = client.get(f"/api/stories/{sid}").json()["display"]
    assert [u["pt"] is not None for u in saved if u["kind"] == "narr"] == [False, False, True]
    client.post(f"/api/stories/{sid}/translate")
    client.post(f"/api/stories/{sid}/translate")
    final = client.get(f"/api/stories/{sid}").json()["display"]
    assert all(u["pt"] is not None for u in final)


def test_clicked_action_never_goes_to_translategemma(tmp_path):
    client, ollama = gemma_app(tmp_path, [" a door."])
    sid = client.post("/api/stories", json={"title": "T", "context": "Ctx.", "opening": "You see"}).json()["story"]["id"]
    out = client.post(f"/api/stories/{sid}/passages/translate",
                      json={"text": "> You open the door.", "engine": "llm", "backend": "ollama",
                            "model": "translategemma:4b"}).json()
    assert out["text"] == "> [argos-pt]You open the door." and out["translator"] == "Argos (local)"
    assert not ollama.prompts


# -- botão Parar ---------------------------------------------------------------------


class StreamingBackend(FakeChatBackend):
    """Transmite pedaço por pedaço, para testar o Parar no meio."""

    supports_stream = True

    def __init__(self, chunks, thinking=()):
        super().__init__([])
        self.chunks, self.thinking = list(chunks), list(thinking)
        self.stop_after = None  # pede Parar depois deste pedaço de narração

    def complete_chat(self, system, messages, model, settings, seed, on_stream=None):
        self.calls.append({"messages": messages})
        for t in self.thinking:
            on_stream("thinking", t)
        text = ""
        for i, c in enumerate(self.chunks):
            text += c
            if self.stop_after is not None and i == self.stop_after:
                self.engine.cancel_requested.set()
            on_stream("content", c)
        return GenerationResult(text=text, prompt_tokens=10, done_reason="stop")


def stream_engine(chunks, thinking=()):
    backend = StreamingBackend(chunks, thinking)
    engine = StoryEngine(backend, WordTokenizer(), rng=random.Random(1))
    backend.engine = engine
    story = create_story(title="T", context="Ctx.", opening="You see", model="qwen3:4b", preset="local_chat")
    return engine, backend, story


def test_stop_before_the_first_attempt_saves_nothing():
    engine, _, story = stream_engine([" A door."])
    engine.cancel_requested.set()
    report = engine.start(story)
    assert not report.accepted and "interrompida" in report.message and story.turns == []
    assert report.cancelled and report.to_dict()["cancelled"] is True  # a página avisa quem não apertou Parar


def test_stop_while_thinking_saves_nothing():
    engine, backend, story = stream_engine([" A door."], thinking=["hmm", " let me think"])
    # o jogador aperta Parar quando chega o primeiro pedaço do raciocínio
    engine.stream_listener = lambda event: event["type"] == "thinking" and engine.cancel_requested.set()
    report = engine.start(story)
    assert not report.accepted and "interrompida" in report.message and story.turns == []
    assert backend.calls  # a geração começou e foi interrompida no meio


def test_stop_while_narrating_keeps_what_was_written():
    engine, backend, story = stream_engine([" The door", " creaks open.", " A cold", " wind blows."])
    backend.stop_after = 1  # para depois de " creaks open."
    report = engine.start(story)
    assert report.accepted and report.cancelled
    result = story.turns[0].result
    assert "creaks open." in result and "wind" not in result
    assert any("Parar" in n for n in story.turns[0].metrics["notes"])


def test_stop_with_text_that_processes_to_nothing_saves_nothing():
    # só a abertura de uma fala ainda sem fechar: o pós-processamento corta tudo
    engine, backend, story = stream_engine([' "Who goes', " there?\""])
    backend.stop_after = 0
    report = engine.start(story)
    assert not report.accepted and report.message.startswith("Geração interrompida") and story.turns == []


def test_stop_during_a_continuation_keeps_what_it_wrote():
    class Seq(StreamingBackend):
        """1ª chamada: resposta curta; 2ª (continuação automática): para no meio."""

        def complete_chat(self, system, messages, model, settings, seed, on_stream=None):
            self.chunks = [" The door opens."] if not self.calls else [" A cold wind blows.", " Leaves", " swirl"]
            self.stop_after = None if not self.calls else 0
            return super().complete_chat(system, messages, model, settings, seed, on_stream)

    backend = Seq([])
    engine = StoryEngine(backend, WordTokenizer(), rng=random.Random(1))
    backend.engine = engine
    story = create_story(title="T", context="Ctx.", opening="You see", model="qwen3:4b", preset="local_chat")
    story.settings.generation.min_words = 30  # força a continuação automática
    engine.start(story)
    result = story.turns[0].result
    assert "door opens." in result and "cold wind blows." in result and "swirl" not in result


def test_stop_counts_while_the_lock_is_held(tmp_path):
    app = create_app(AppConfig(saves_dir=tmp_path / "s", data_dir=tmp_path / "d"), backend=FakeBackend([]),
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path / "s"))
    client = TestClient(app)
    app.state.lock.acquire()  # ex.: traduzindo a entrada do jogador, antes da geração começar
    try:
        assert client.post("/api/stop").json() == {"stopping": True}
        assert app.state.engine.cancel_requested.is_set()
    finally:
        app.state.lock.release()


def test_abort_closes_a_generation_still_waiting_for_the_first_chunk():
    """Parar enquanto o Ollama ainda lê o prompt (nenhum pedaço chegou): a conexão
    é fechada na hora e a geração termina como interrompida."""
    import http.server
    import time

    from app.backends.base import StreamAborted
    from app.config import InferenceSettings

    class Slow(http.server.BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802
            self.rfile.read(int(self.headers["Content-Length"]))
            time.sleep(5)  # "lendo o prompt"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"message":{"content":"late"},"done":true}\n')

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        client = OllamaClient(f"http://127.0.0.1:{server.server_address[1]}")
        settings = InferenceSettings(num_ctx=2048, num_predict=50, stop=[])
        outcome = {}

        def run():
            started = time.perf_counter()
            try:
                client.complete_chat("sys", [{"role": "user", "content": "x"}], "m", settings, 1,
                                     on_stream=lambda k, t: None)
                outcome["result"] = "terminou"
            except StreamAborted:
                outcome["result"] = "interrompida"
            outcome["seconds"] = time.perf_counter() - started

        worker = threading.Thread(target=run)
        worker.start()
        time.sleep(0.5)
        assert client.abort_generation() == 1
        worker.join(timeout=10)
        assert outcome == {"result": "interrompida", "seconds": outcome["seconds"]} and outcome["seconds"] < 3
        # a tradução usa outra conexão: abort_generation não a afeta
        assert client.abort_generation() == 0
    finally:
        server.shutdown()


def test_stop_endpoint_only_acts_during_a_generation(tmp_path):
    app = create_app(AppConfig(saves_dir=tmp_path / "s", data_dir=tmp_path / "d"), backend=FakeBackend([" a door."]),
                     tokenizer=WordTokenizer(), storage=StorageManager(tmp_path / "s"))
    client = TestClient(app)
    assert client.post("/api/stop").json() == {"stopping": False}
    assert not app.state.engine.cancel_requested.is_set()
    # um Parar antigo não interrompe a próxima geração
    app.state.engine.cancel_requested.set()
    data = client.post("/api/stories", json={"title": "T", "context": "Ctx.", "opening": "You see"}).json()
    assert data["story"]["turns"][0]["result"].strip() == "a door."


def test_a_generation_that_was_not_stopped_is_not_marked_cancelled():
    engine, _, story = stream_engine([" The door", " creaks open."])
    report = engine.start(story)
    assert report.accepted and report.cancelled is False
