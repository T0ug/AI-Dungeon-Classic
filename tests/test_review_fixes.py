"""Correções da revisão: continuações checadas, <think> cortado pelo stop, abertura no START,
notas no relatório, formato na pré-visualização e campo da instrução escondido."""

import random
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.backends.base import BackendUnavailable
from app.config import AppConfig, preset_settings
from app.engine import StoryEngine
from app.output_processor import process_output, strip_reasoning
from app.server import create_app
from app.storage import StorageManager
from conftest import FakeBackend, FakeChatBackend, FakeTranslator, WordTokenizer

ROOT = Path(__file__).resolve().parent.parent
NOTE = "raciocínio <think> removido"


def engine_with(backend):
    return StoryEngine(backend, WordTokenizer(), rng=random.Random(3))


def classic_started(story, responses, min_words=10, max_extensions=2):
    backend = FakeBackend([" a door."] + responses)
    engine = engine_with(backend)
    engine.start(story)
    story.settings.generation.min_words = min_words
    story.settings.generation.max_extensions = max_extensions
    return engine, backend


# -- continuações: repetição, similaridade e erro do backend -----------------------------


def test_continuation_repeating_the_accepted_sentence_is_discarded(story):
    engine, backend = classic_started(story, ["It is dark.", " It is dark.", " It is dark."])
    report = engine.act(story, "do", "look around")
    turn = story.turns[-1]
    assert turn.result == "It is dark."  # o trecho repetido não entra
    assert len(backend.calls) == 3  # parou na primeira continuação reprovada
    ext = turn.metrics["extensions"]
    assert len(ext) == 1 and ext[0]["processed"] == "" and ext[0]["rejection"]
    assert any("descartada" in n for n in turn.metrics["notes"])
    assert any(n.startswith("resposta curta aceita") for n in turn.metrics["notes"])
    assert report.result == "It is dark."


def test_chat_continuation_that_rewrites_the_partial_answer_is_discarded(story):
    story.settings = preset_settings("local_chat")
    backend = FakeChatBackend([" a door.", "The hall is dark and cold.",
                               "The hall is dark and cold. A bat flies past you."])
    engine = engine_with(backend)
    engine.start(story)
    story.settings.generation.min_words = 10
    engine.act(story, "do", "look around")
    turn = story.turns[-1]
    assert turn.result == "The hall is dark and cold."
    assert "frase repetida" in turn.metrics["extensions"][0]["rejection"]
    # o texto bruto da continuação descartada continua registrado
    assert "A bat flies past you." in turn.result_raw


def test_continuation_too_similar_to_the_accepted_text_is_discarded(story):
    engine, _ = classic_started(story, ["The hall is dark and cold.", " The hall is dark and so cold."])
    engine.act(story, "do", "look around")
    turn = story.turns[-1]
    assert turn.result == "The hall is dark and cold."
    assert "parecida" in turn.metrics["extensions"][0]["rejection"]


def test_good_continuation_is_still_joined(story):
    engine, _ = classic_started(story, ["It is dark.", " A bat flies past you and screeches loudly."])
    engine.act(story, "do", "look around")
    assert story.turns[-1].result == "It is dark. A bat flies past you and screeches loudly."
    assert story.turns[-1].metrics["extensions"][0]["rejection"] is None


class FailingCall(FakeBackend):
    def __init__(self, responses, fail_at):
        super().__init__(responses)
        self.fail_at = fail_at

    def complete(self, prompt, model, settings, seed):
        if len(self.calls) + 1 == self.fail_at:
            self.calls.append({"prompt": prompt, "seed": seed})
            raise BackendUnavailable("Ollama fora do ar")
        return super().complete(prompt, model, settings, seed)


def test_backend_error_in_a_continuation_keeps_the_accepted_answer(story):
    backend = FailingCall([" a door.", "It is dark."], fail_at=3)
    engine = engine_with(backend)
    engine.start(story)
    story.settings.generation.min_words = 10
    report = engine.act(story, "do", "look around")
    assert report.accepted and len(story.turns) == 2
    turn = story.turns[-1]
    assert turn.result == "It is dark."
    ext = turn.metrics["extensions"]
    assert len(ext) == 1 and ext[0]["error"] == "Ollama fora do ar" and ext[0]["processed"] == ""
    assert any(n.startswith("continuação automática falhou") for n in turn.metrics["notes"])


# -- notas finais no relatório ao vivo ----------------------------------------------------


def test_short_answer_and_num_ctx_notes_reach_the_live_report(story):
    engine, _ = classic_started(story, ["It is dark."], min_words=25)
    story.settings.inference.num_ctx = 83  # prompt + num_predict passa de num_ctx
    data = engine.act(story, "do", "look around").to_dict()
    notes = data["attempts"][-1]["notes"]
    assert "continuação automática não feita: o prompt não caberia em num_ctx" in notes
    assert any(n.startswith("resposta curta aceita: 3 palavras") for n in notes)
    assert notes == story.turns[-1].metrics["notes"]


# -- <think> cortado pelo stop ">" e espaço inicial -------------------------------------


def test_truncated_think_tag_is_treated_as_unclosed():
    assert process_output("<think").text == ""
    out = process_output("The door opens. <think")
    assert out.text == "The door opens." and NOTE in out.notes
    assert process_output("plan the scene</think").text == ""
    assert strip_reasoning("< THINKING ") == ("", True)
    assert strip_reasoning("You think") == ("You think", False)


def test_truncated_think_is_rejected_and_retried(story):
    story.settings = preset_settings("api_chat")
    backend = FakeChatBackend(["<think", " a door."])
    engine = engine_with(backend)
    report = engine.start(story)
    assert report.attempts[0].rejection == "resposta vazia após o processamento"
    assert story.turns[0].result == " a door."


def test_chat_presets_do_not_stop_at_the_marker():
    for name in ("api_chat", "wayfarer", "local_chat", "qwen35_narrative"):
        assert ">" not in preset_settings(name).inference.stop
    assert preset_settings("classic_2019").inference.stop == [">", "<|endoftext|>"]
    assert ">" in preset_settings("modern_base").inference.stop


def test_reasoning_at_start_keeps_the_separator_mid_sentence():
    assert process_output("<think>plan</think>a door.", after_newline=False).text == " a door."
    assert process_output("<think>plan</think>\n\nA door.", after_newline=False).text == " A door."
    assert process_output('<think>x</think>"Hi," he says.', after_newline=False).text == ' "Hi," he says.'
    assert process_output("<think>plan</think>, and a door.", after_newline=False).text == ", and a door."
    assert process_output("<think>plan</think>A door.", after_newline=True).text == "A door."


def test_reasoning_at_start_does_not_glue_the_opening(story):
    story.opening = "You approach and notice"
    engine = engine_with(FakeBackend(["<think>plan</think>a door."]))
    engine.start(story)
    assert story.opening + story.turns[0].result == "You approach and notice a door."


# -- abertura no START --------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["raw", "chat"])
def test_context_panel_marks_the_opening_as_included_before_the_first_generation(story, mode):
    story.settings.prompt.mode = mode
    engine = engine_with(FakeChatBackend())
    report = engine.context_report(story)
    opening = [s for s in report["sections"] if s["kind"] == "opening"]
    assert opening and opening[0]["included"] and opening[0]["reason"] is None


def test_start_report_says_the_opening_is_included(story):
    engine = engine_with(FakeBackend([" a door."]))
    report = engine.start(story)
    assert report.opening_included and story.turns[0].metrics["opening_included"]


# -- servidor e interface ---------------------------------------------------------------------


NEW = {"title": "Torre", "context": "You are Arthur, a wizard.", "opening": "You arrive at a tower and notice"}


def test_preview_reports_the_prompt_mode(tmp_path):
    backend = FakeChatBackend([" a door."])
    app = create_app(AppConfig(saves_dir=tmp_path), backend=backend, tokenizer=WordTokenizer(),
                     storage=StorageManager(tmp_path), translation=FakeTranslator())
    client = TestClient(app)
    story_id = client.post("/api/stories", json=NEW).json()["story"]["id"]
    assert client.get(f"/api/stories/{story_id}/preview").json()["prompt_mode"] == "raw"
    client.put(f"/api/stories/{story_id}/settings", json={"prompt": {"mode": "chat"}})
    preview = client.get(f"/api/stories/{story_id}/preview").json()
    assert preview["prompt_mode"] == "chat" and preview["messages"]


def test_system_prompt_field_starts_hidden():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert '<label class="wide" data-chat-only hidden>' in html
