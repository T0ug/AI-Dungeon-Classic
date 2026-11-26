import pytest

from app.backends.base import BackendUnavailable
from app.engine import NothingToUndo, create_story


def test_start_generates_opening_continuation(make_engine, story):
    engine, backend = make_engine([" a light in the window. The door is ajar.\n> You go"])
    report = engine.start(story)
    assert report.accepted
    assert story.turns[0].mode == "start"
    assert story.turns[0].result == " a light in the window. The door is ajar."
    # a primeira geração recebe contexto + abertura, sem marcador nenhum
    assert backend.calls[0]["prompt"] == story.context + "\n\n" + story.opening
    assert backend.calls[0]["model"] == "aidungeon"


def test_do_action_goes_to_prompt_with_marker(make_engine, story):
    engine, backend = make_engine([" a door.", "The door opens. A merchant smiles at you.\nYou ask him about the village."])
    engine.start(story)
    report = engine.act(story, "do", "open the door")
    assert report.accepted
    assert backend.calls[1]["prompt"].endswith(" a door.\n> You open the door.\n")
    last = story.turns[-1]
    assert last.action_raw == "open the door"
    assert last.action_formatted == "\n> You open the door.\n"
    assert last.result == "The door opens. A merchant smiles at you."
    assert last.result_raw.endswith("village.")
    assert last.seed == backend.calls[1]["seed"]
    assert last.prompt == backend.calls[1]["prompt"]


def test_retries_with_new_seed_and_saves_only_accepted(make_engine, story):
    engine, backend = make_engine([" a door.", "> You run", "", "A crow lands on the roof."])
    engine.start(story)
    report = engine.act(story, "do", "look up")
    assert report.accepted and report.retries == 2
    seeds = [c["seed"] for c in backend.calls[1:]]
    assert len(set(seeds)) == 3
    assert [a.accepted for a in report.attempts] == [False, False, True]
    assert len(story.turns) == 2
    assert story.turns[-1].result == "A crow lands on the roof."
    assert story.turns[-1].metrics["retries"] == 2


def test_gives_up_after_three_retries(make_engine, story):
    engine, backend = make_engine([" a door.", "", "", "", ""])
    engine.start(story)
    report = engine.act(story, "do", "wait")
    assert not report.accepted
    assert len(report.attempts) == 4  # 1 + 3 novas tentativas
    assert report.message
    assert len(story.turns) == 1  # nada rejeitado entra na história


def test_zero_retries_matches_original(make_engine, story):
    story.settings.generation.max_retries = 0
    engine, backend = make_engine([" a door.", " a door."])
    engine.start(story)
    report = engine.act(story, "continue")
    assert not report.accepted and len(report.attempts) == 1
    assert "parecida" in report.attempts[0].rejection


def test_similar_result_is_regenerated(make_engine, story):
    engine, _ = make_engine([" a door.", "The goblin attacks you.", "The goblin attacks you!", "The goblin flees."])
    engine.start(story)
    engine.act(story, "do", "fight")
    report = engine.act(story, "do", "fight again")
    assert report.accepted and report.retries == 1
    assert story.turns[-1].result == "The goblin flees."


def test_retry_regenerates_only_last_result(make_engine, story):
    engine, backend = make_engine([" a door.", "The door is locked.", "The door swings open."])
    engine.start(story)
    engine.act(story, "do", "open the door")
    prompt_before = backend.calls[1]["prompt"]
    report = engine.retry(story)
    assert report.accepted
    assert len(story.turns) == 2
    assert story.turns[-1].action_formatted == "\n> You open the door.\n"
    assert story.turns[-1].result == "The door swings open."
    assert backend.calls[2]["prompt"] == prompt_before


def test_retry_rejects_same_result_again(make_engine, story):
    engine, _ = make_engine([" a door.", "The door is locked.", "The door is locked.", "It opens."])
    engine.start(story)
    engine.act(story, "do", "open the door")
    report = engine.retry(story)
    assert report.retries == 1
    assert story.turns[-1].result == "It opens."


def test_failed_retry_keeps_previous_result(make_engine, story):
    story.settings.generation.max_retries = 0
    engine, _ = make_engine([" a door.", "The door is locked.", ""])
    engine.start(story)
    engine.act(story, "do", "open the door")
    report = engine.retry(story)
    assert not report.accepted
    assert story.turns[-1].result == "The door is locked."


def test_retry_of_opening(make_engine, story):
    engine, backend = make_engine([" a door.", " a skeleton."])
    engine.start(story)
    engine.retry(story)
    assert len(story.turns) == 1 and story.turns[0].mode == "start"
    assert story.turns[0].result == " a skeleton."
    assert backend.calls[1]["prompt"] == backend.calls[0]["prompt"]


def test_undo_removes_last_full_turn(make_engine, story):
    engine, _ = make_engine([" a door.", "It is dark."])
    engine.start(story)
    engine.act(story, "do", "enter")
    removed = engine.undo(story)
    assert removed.result == "It is dark."
    assert len(story.turns) == 1
    engine.undo(story)
    with pytest.raises(NothingToUndo):
        engine.undo(story)


def test_story_and_continue_modes(make_engine, story):
    engine, backend = make_engine([" a door.", " It breathes fire.", " The tower shakes."])
    engine.start(story)
    engine.act(story, "story", "Suddenly, a dragon lands.")
    assert backend.calls[1]["prompt"].endswith("\nSuddenly, a dragon lands.")
    assert story.turns[-1].result == " It breathes fire."
    engine.act(story, "continue")
    assert backend.calls[2]["prompt"].endswith("\nSuddenly, a dragon lands. It breathes fire.")
    assert story.turns[-1].action_formatted == ""


def test_backend_failure_does_not_change_story(make_engine, story):
    engine, _ = make_engine(error=BackendUnavailable("sem Ollama"))
    with pytest.raises(BackendUnavailable):
        engine.start(story)
    assert story.turns == []


def test_create_story_requires_text():
    with pytest.raises(ValueError):
        create_story("x", context=" ", opening="")


def test_invalid_mode(make_engine, story):
    engine, _ = make_engine()
    with pytest.raises(ValueError):
        engine.act(story, "start", "x")
