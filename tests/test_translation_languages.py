"""Histórico com idiomas mistos: agrupar e traduzir sem reinterpretar português como inglês."""

import pytest

from app.story import Story, Turn
from app.translation.display import build_display, fill_translations, key, units


def turn(mode, result, tid, action="", action_language="en", result_language="en"):
    return Turn(mode=mode, action_raw=action, action_formatted=action, result_raw=result, result=result,
                id=tid, action_language=action_language, result_language=result_language)


def test_legacy_story_and_turn_languages_default_to_english():
    story = Story.from_dict({"title": "Old", "opening": "A gate.", "turns": [
        {"mode": "continue", "action_raw": "", "action_formatted": "", "result_raw": " Rain falls.",
         "result": " Rain falls."},
    ]})
    assert story.field_languages == {}
    assert story.turns[0].action_language == story.turns[0].result_language == "en"
    assert len(units(story)) == 1 and units(story)[0]["en"] == "A gate. Rain falls."


def test_units_split_at_language_changes_in_opening_continue_and_story():
    story = Story(title="Mixed", opening="The gate is shut.")
    story.turns = [
        turn("start", " Uma luz se acende.", "t0", result_language="pt"),
        turn("continue", " O sino toca.", "t1", result_language="pt"),
        turn("do", "A guarda se aproxima.", "t2", "\n> You wait.\n", result_language="pt"),
        turn("story", " The clouds part.", "t3", "\nA chuva para.", action_language="pt"),
    ]
    got = [(u["kind"], u["turn_ids"], u["language"], u["en"]) for u in units(story)]
    assert got == [
        ("narr", ["opening"], "en", "The gate is shut."),
        ("narr", ["t0", "t1"], "pt", " Uma luz se acende. O sino toca."),
        ("act", ["t2"], "en", "> You wait."),
        ("narr", ["t2"], "pt", "A guarda se aproxima."),
        ("narr", ["t3"], "pt", "A chuva para."),
        ("narr", ["t3"], "en", " The clouds part."),
    ]


def test_only_english_is_translated_and_portuguese_never_uses_english_cache():
    story = Story(title="Mixed", opening="No.")
    story.turns = [turn("do", "No.", "t1", "\n> You wait.\n", result_language="pt")]
    calls = []

    def translate(text):
        calls.append(text)
        return f"PT({text})"

    assert fill_translations(story, translate) == 2
    assert calls == ["No.", "You wait."]
    display = build_display(story)
    assert display[0]["pt"] == "PT(No.)"
    assert display[1]["pt"] == "> PT(You wait.)"
    assert display[2]["pt"] == "No." and display[2]["language"] == "pt"
    assert fill_translations(story, translate) == 0

    story.field_languages["opening"] = "pt"
    assert fill_translations(story, translate) == 0
    assert key("No.") not in story.translations  # tradução inglesa obsoleta é removida


def test_portuguese_opening_and_continuations_need_no_translator():
    story = Story(title="Porta", opening="Você espera.", field_languages={"opening": "pt"})
    story.turns = [turn("start", " O portão se abre.", "t0", result_language="pt")]

    def unexpected(_):
        raise AssertionError("Português nativo não deve passar pelo tradutor")

    assert fill_translations(story, unexpected) == 0
    assert build_display(story)[0]["pt"] == "Você espera. O portão se abre."
    assert Story.from_dict(story.to_dict()).to_dict() == story.to_dict()


@pytest.mark.parametrize("patch", [
    {"field_languages": {"opening": "fr"}},
    {"field_languages": "pt"},
    {"turns": [{"mode": "continue", "action_raw": "", "action_formatted": "", "result_raw": "x",
                "result": "x", "result_language": "fr"}]},
])
def test_invalid_language_metadata_is_rejected(patch):
    with pytest.raises(ValueError):
        Story.from_dict({"title": "Invalid", **patch})
