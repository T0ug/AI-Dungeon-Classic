import pytest

from app.action_formatter import EmptyActionError
from app.engine import TurnNotFound


def played(make_engine, story, responses=None):
    responses = responses or [" a door.", "The door opens.", "A ghost appears.", " It screams."]
    engine, backend = make_engine(responses)
    engine.start(story)
    engine.act(story, "do", "open the door")
    engine.act(story, "say", "Hello?")
    engine.act(story, "continue")
    return engine, backend


def test_edit_result_keeps_later_turns(make_engine, story):
    engine, _ = played(make_engine, story)
    target = story.turns[1]
    engine.edit_turn(story, target.id, result="The door is locked.")
    assert story.turns[1].result == "The door is locked."
    assert story.turns[1].edited
    assert len(story.turns) == 4


def test_edit_with_discard_removes_later_turns(make_engine, story):
    engine, _ = played(make_engine, story)
    engine.edit_turn(story, story.turns[1].id, result="The door is locked.", discard_after=True)
    assert len(story.turns) == 2
    assert story.turns[-1].result == "The door is locked."


def test_edited_text_goes_into_next_prompt(make_engine, story):
    engine, backend = played(make_engine, story, [" a door.", "The door opens.", "A ghost appears.", " It screams.", "Silence."])
    engine.edit_turn(story, story.turns[2].id, action='You say "Who is there?"', result="Nobody answers.")
    engine.act(story, "continue")
    prompt = backend.calls[-1]["prompt"]
    assert '\n> You say "Who is there?"\nNobody answers.' in prompt


def test_edit_action_marker_is_normalized(make_engine, story):
    engine, _ = played(make_engine, story)
    engine.edit_turn(story, story.turns[1].id, action="> You kick the door.")
    assert story.turns[1].action_formatted == "\n> You kick the door.\n"


def test_continuation_keeps_leading_space(make_engine, story):
    engine, _ = played(make_engine, story)
    engine.edit_turn(story, story.turns[0].id, result="a dusty staircase.  ")
    assert story.turns[0].result == " a dusty staircase."
    assert story.full_text().startswith(story.opening + " a dusty staircase.")


def test_story_mode_action_edit(make_engine, story):
    engine, _ = make_engine([" a door.", " It roars."])
    engine.start(story)
    engine.act(story, "story", "A dragon lands.")
    engine.edit_turn(story, story.turns[1].id, action="A huge dragon lands.\r\n")
    assert story.turns[1].action_formatted == "\nA huge dragon lands."


def test_opening_result_can_be_cleared(make_engine, story):
    engine, _ = played(make_engine, story)
    engine.edit_turn(story, story.turns[0].id, result="")
    assert story.turns[0].result == ""


def test_invalid_edits(make_engine, story):
    engine, _ = played(make_engine, story)
    with pytest.raises(EmptyActionError):
        engine.edit_turn(story, story.turns[1].id, result="  ")
    with pytest.raises(EmptyActionError):
        engine.edit_turn(story, story.turns[1].id, action=">")
    with pytest.raises(ValueError):
        engine.edit_turn(story, story.turns[3].id, action="You wait.")  # continue nÃ£o tem aÃ§Ã£o
    with pytest.raises(TurnNotFound):
        engine.edit_turn(story, "x" * 32, result="ok")


def test_update_story_memory_goes_into_prompt(make_engine, story):
    engine, backend = played(make_engine, story, [" a door.", "The door opens.", "A ghost appears.", " It screams.", "Silence."])
    warning = engine.update_story(story, memory="You are afraid of ghosts.", title="  Nova  ")
    assert warning is None and story.title == "Nova"
    engine.act(story, "continue")
    assert backend.calls[-1]["prompt"].startswith(story.context + "\n\nYou are afraid of ghosts.\n\n")


def test_update_story_warns_when_too_large(make_engine, story):
    engine, _ = played(make_engine, story)
    warning = engine.update_story(story, memory="word " * 2000)
    assert warning and "Encurte" in warning
    assert story.memory.startswith("word")  # salvo mesmo assim


def test_preview_does_not_call_model(make_engine, story):
    engine, backend = played(make_engine, story)
    calls = len(backend.calls)
    built = engine.preview(story)
    assert len(backend.calls) == calls
    assert built.prompt.endswith(" It screams.")


def test_transcript(make_engine, story):
    engine, _ = played(make_engine, story)
    text = story.transcript()
    assert text.startswith("Teste\n=====")
    assert "you notice a door.\n\n> You open the door.\n\nThe door opens." in text
    assert '> You say "Hello?"\n\nA ghost appears. It screams.' in text
