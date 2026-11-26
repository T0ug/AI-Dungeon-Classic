import random

import pytest

from app.engine import create_story
from app.scenarios import SCENARIOS, ScenarioError, compose, join_items, list_scenarios

REQUIRED = {"fantasy", "mystery", "apocalypse", "cyberpunk", "medieval", "custom"}


def test_all_required_scenarios_exist():
    assert {s["id"] for s in list_scenarios()} == REQUIRED


def test_compose_with_name_and_items():
    out = compose("fantasy", "wizard", name="Arthur", items=["a staff", "a spellbook"], prompt_index=0)
    assert out["context"] == "You are Arthur, a wizard living in the kingdom of Eldoria. You have a staff and a spellbook."
    assert out["opening"].endswith("you notice")
    assert out["title"] == "Fantasia: Arthur"


def test_compose_without_name_uses_article():
    out = compose("apocalypse", "scavenger", items=[], prompt_index=0)
    assert out["context"] == "You are a scavenger surviving in the ruins of the old world."


def test_default_items_and_inventory_join():
    out = compose("mystery", "detective", prompt_index=0)
    assert out["context"].endswith("You have a revolver and a worn notebook.")
    assert join_items(["a", "b", "c"]) == "a, b and c"
    assert join_items([" ", "x"]) == "x"


def test_prompt_index_wraps_and_random_choice():
    out = compose("fantasy", "wizard", prompt_index=99)
    assert 0 <= out["prompt_index"] < out["prompt_count"]
    picked = {compose("fantasy", "wizard", rng=random.Random(i))["prompt_index"] for i in range(30)}
    assert len(picked) > 1


def test_unknown_scenario_or_class():
    with pytest.raises(ScenarioError):
        compose("space", "pilot")
    with pytest.raises(ScenarioError):
        compose("fantasy", "pilot")


@pytest.mark.parametrize("scenario_id", sorted(SCENARIOS))
def test_every_opening_is_usable(scenario_id):
    for character, data in SCENARIOS[scenario_id].characters.items():
        for i in range(len(data.openings)):
            out = compose(scenario_id, character, name="Kim", prompt_index=i)
            story = create_story(out["title"], out["context"], out["opening"])
            assert story.opening == out["opening"]
            assert not out["opening"].endswith((" ", "."))  # o modelo completa a frase
