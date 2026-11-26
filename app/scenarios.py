"""Cenários iniciais. Só montam o contexto permanente e a abertura.

Como no original, nada de regras de jogo: nem missões, nem combate, nem
inventário controlado pelo programa. O inventário vira uma frase do contexto
("You have a staff and a spellbook.") e o mundo surge da narrativa.
Os textos foram escritos para este projeto.
"""

from __future__ import annotations

import random
from dataclasses import dataclass


@dataclass(frozen=True)
class Character:
    items: tuple[str, ...]
    openings: tuple[str, ...]


@dataclass(frozen=True)
class Scenario:
    label: str  # nome na interface (português)
    setting: str  # completa "You are X, a wizard ..."
    characters: dict[str, Character]


SCENARIOS: dict[str, Scenario] = {
    "fantasy": Scenario(
        label="Fantasia",
        setting="living in the kingdom of Eldoria",
        characters={
            "wizard": Character(
                ("a staff", "a spellbook"),
                (
                    "You arrive at an abandoned tower deep inside a mysterious forest. As you approach the entrance, you notice",
                    "You are studying in the library of the mage academy when a scroll falls from a high shelf. You unroll it and read",
                    "The village elder begs you to investigate the strange lights that appear every night in the hills. You climb the hill at dusk and see",
                ),
            ),
            "knight": Character(
                ("a longsword", "a steel shield"),
                (
                    "You ride into the burning village, searching for the raiders who attacked it. Near the well, you find",
                    "The king summons you to the throne room. He looks pale and tired as he tells you",
                ),
            ),
            "rogue": Character(
                ("a pair of daggers", "a set of lockpicks"),
                (
                    "You climb through the window of the merchant's house in the middle of the night. Inside, you see",
                    "You sit in the corner of a crowded tavern, waiting for your contact. The door opens and",
                ),
            ),
            "ranger": Character(
                ("a longbow", "a hunting knife"),
                (
                    "You follow the tracks of a wounded beast deep into the forest. The tracks end at",
                    "From the top of a hill you watch an army camping in the valley below. Among the tents, you notice",
                ),
            ),
            "peasant": Character(
                ("a pitchfork", "a loaf of bread"),
                (
                    "You are working in the fields when a stranger in a black cloak walks up to you and says",
                    "Your goat has run into the forbidden woods again. You follow it between the dark trees until",
                ),
            ),
        },
    ),
    "mystery": Scenario(
        label="Mistério",
        setting="living in the city of Ravenport",
        characters={
            "detective": Character(
                ("a revolver", "a worn notebook"),
                (
                    "You are sitting in your office on a rainy night when the phone rings. A woman's voice whispers",
                    "The body was found in the locked library of the Blackwood mansion. You kneel beside it and notice",
                ),
            ),
            "journalist": Character(
                ("a camera", "a press badge"),
                (
                    "An anonymous letter arrives at the newspaper with your name on it. Inside, there is a photograph of",
                    "The mayor's assistant agrees to meet you under the old bridge at midnight. When you arrive,",
                ),
            ),
            "spy": Character(
                ("a silenced pistol", "a forged passport"),
                (
                    "The night train crosses the border. You walk to the dining car and see your target sitting",
                    "Your handler does not show up at the safe house. Instead, on the kitchen table, you find",
                ),
            ),
        },
    ),
    "apocalypse": Scenario(
        label="Apocalipse",
        setting="surviving in the ruins of the old world",
        characters={
            "scavenger": Character(
                ("a crowbar", "a gas mask"),
                (
                    "You crawl through the collapsed entrance of an old shopping mall, hoping to find food. In the darkness, you hear",
                    "You find a working radio in the wreck of a truck. When you turn it on, a voice says",
                ),
            ),
            "soldier": Character(
                ("an assault rifle", "a field radio"),
                (
                    "Your squad has not answered the radio for three days. You reach their last known position and find",
                    "The convoy stops at a broken bridge. While the others argue, you look across the river and see",
                ),
            ),
            "medic": Character(
                ("a first aid kit", "a pistol"),
                (
                    "A group of travelers arrives at the gates of your settlement, carrying a wounded child. Their leader says",
                    "You wake up in an abandoned hospital with no memory of how you got there. On the wall someone has written",
                ),
            ),
        },
    ),
    "cyberpunk": Scenario(
        label="Cyberpunk",
        setting="living in the neon-lit megacity of New Kowloon",
        characters={
            "hacker": Character(
                ("a cyberdeck", "a stolen access card"),
                (
                    "You jack into the corporate network from a cheap motel room. Behind the first firewall, you find",
                    "A message appears on every screen in your apartment at the same time. It says",
                ),
            ),
            "mercenary": Character(
                ("a smart pistol", "a mono-blade"),
                (
                    "Your fixer meets you in a noodle bar and slides a data chip across the table. The job is",
                    "The extraction goes wrong on the forty-second floor of the Halcyon Biotech tower. The alarms start and",
                ),
            ),
            "courier": Character(
                ("a motorbike", "a sealed package"),
                (
                    "You race through the flooded streets with a package you were told never to open. Behind you,",
                    "The client is not at the drop-off point. Instead, a child in a dirty raincoat walks up to you and",
                ),
            ),
        },
    ),
    "medieval": Scenario(
        label="Medieval",
        setting="living in a small kingdom torn apart by war",
        characters={
            "squire": Character(
                ("a short sword", "an old horse"),
                (
                    "Your lord has fallen in battle, and only you know where he hid the royal seal. As you ride away from the battlefield,",
                    "The tournament is about to begin when your knight falls ill. The herald looks at you and",
                ),
            ),
            "monk": Character(
                ("a lantern", "a copy of the scriptures"),
                (
                    "A wounded soldier knocks on the monastery door in the middle of the night. He grabs your arm and says",
                    "While copying an ancient book, you find a hidden page between the covers. It describes",
                ),
            ),
            "merchant": Character(
                ("a cart full of wool", "a purse of silver coins"),
                (
                    "You arrive at the gates of the walled city just as the guards are closing them. The captain looks at your cart and",
                    "Bandits block the road ahead of your cart. Their leader steps forward and",
                ),
            ),
            "blacksmith": Character(
                ("a heavy hammer", "a leather apron"),
                (
                    "A knight rides into your village and throws a broken sword on your anvil. He says",
                    "Soldiers arrive at dawn with orders to take every weapon in the village. Their sergeant points at you and",
                ),
            ),
        },
    ),
}

CUSTOM = "custom"


class ScenarioError(ValueError):
    pass


def article(word: str) -> str:
    return "an" if word[:1].lower() in "aeiou" else "a"


def join_items(items: list[str]) -> str:
    items = [i.strip() for i in items if i.strip()]
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return ", ".join(items[:-1]) + " and " + items[-1]


def list_scenarios() -> list[dict]:
    result = []
    for key, scenario in SCENARIOS.items():
        result.append(
            {
                "id": key,
                "label": scenario.label,
                "setting": scenario.setting,
                "characters": [
                    {"id": name, "items": list(c.items), "openings": len(c.openings)}
                    for name, c in scenario.characters.items()
                ],
            }
        )
    result.append({"id": CUSTOM, "label": "Personalizado", "setting": "", "characters": []})
    return result


def compose(
    scenario_id: str,
    character: str,
    name: str = "",
    items: list[str] | None = None,
    prompt_index: int | None = None,
    rng: random.Random | None = None,
) -> dict:
    """Monta título, contexto permanente e abertura de um cenário.

    "You are Arthur, a wizard living in the kingdom of Eldoria. You have a staff and a spellbook."
    """
    scenario = SCENARIOS.get(scenario_id)
    if scenario is None:
        raise ScenarioError(f"Cenário desconhecido: {scenario_id}")
    char = scenario.characters.get(character)
    if char is None:
        raise ScenarioError(f"Classe desconhecida em {scenario.label}: {character}")

    name = " ".join(name.split())
    items = list(char.items) if items is None else items
    who = f"{name}, {article(character)} {character}" if name else f"{article(character)} {character}"
    context = f"You are {who} {scenario.setting}."
    inventory = join_items(items)
    if inventory:
        context += f" You have {inventory}."

    count = len(char.openings)
    if prompt_index is None:
        prompt_index = (rng or random).randrange(count)
    prompt_index %= count

    return {
        "title": f"{scenario.label}: {name or character}",
        "context": context,
        "opening": char.openings[prompt_index],
        "prompt_index": prompt_index,
        "prompt_count": count,
    }
