from app.output_processor import ValidationSettings, find_rejection, process_output


def proc(raw, after_newline=True):
    return process_output(raw, after_newline=after_newline).text


class TestActionMarker:
    def test_cuts_invented_action_after_marker(self):
        raw = "The door opens. A merchant smiles at you.\n> You ask him about the village."
        assert proc(raw) == "The door opens. A merchant smiles at you."

    def test_marker_at_start_leaves_nothing(self):
        assert proc("> You run away.") == ""

    def test_end_of_text_token(self):
        assert proc("The cave is dark.<|endoftext|>Chapter 2") == "The cave is dark."


class TestTrailingAction:
    def test_plan_example(self):
        raw = "The door opens. A merchant smiles at you.\nYou ask him about the village."
        assert proc(raw) == "The door opens. A merchant smiles at you."

    def test_second_person_narration_is_kept(self):
        raw = "The wind howls.\nYou hear footsteps behind you."
        assert proc(raw) == "The wind howls.\nYou hear footsteps behind you."

    def test_single_line_is_kept(self):
        # igual ao original: só remove quando há mais de uma linha
        assert proc("You ask the guard for help.") == "You ask the guard for help."


class TestIncompleteSentence:
    def test_removes_incomplete_tail(self):
        assert proc("The goblin attacks. You raise your staff and") == "The goblin attacks."

    def test_keeps_closing_quote_after_punctuation(self):
        assert proc('The man says "Hello there." He then') == 'The man says "Hello there."'

    def test_text_without_punctuation_is_kept(self):
        assert proc(" a small wooden door", after_newline=False) == " a small wooden door"


class TestQuotes:
    def test_closes_quote_when_speech_ended(self):
        assert proc('The old man nods. "You must hurry. The king awaits') == 'The old man nods. "You must hurry."'

    def test_cuts_dangling_quote(self):
        assert proc('He looks at you. "') == "He looks at you."


class TestNormalization:
    def test_removes_markup_and_blank_lines(self):
        raw = "The **room** is #dark.\n\n\nA rat squeaks."
        assert proc(raw) == "The room is dark.\nA rat squeaks."

    def test_curly_quotes(self):
        assert proc("He says “Run.”") == 'He says "Run."'

    def test_leading_space_kept_for_continuation(self):
        assert proc(" that there is no one around.\n\n", after_newline=False) == " that there is no one around."

    def test_leading_newline_dropped_after_action(self):
        assert proc("\nThe door creaks.") == "The door creaks."

    def test_notes_explain_changes(self):
        notes = process_output("It rains. You", after_newline=True).notes
        assert "frase incompleta removida do final" in notes


class TestRejection:
    settings = ValidationSettings()

    def test_empty(self):
        assert find_rejection("  ", [], self.settings) == "resposta vazia após o processamento"

    def test_similar_to_previous(self):
        reason = find_rejection("The goblin attacks you again.", ["The goblin attacks you again!"], self.settings)
        assert reason and reason.startswith("muito parecida")

    def test_different_is_accepted(self):
        assert find_rejection("A bird sings outside.", ["The goblin attacks you."], self.settings) is None

    def test_internal_repetition(self):
        text = "You walk down the hall. You walk down the hall. You walk down the hall."
        reason = find_rejection(text, [], self.settings)
        assert reason and reason.startswith("frase repetida")

    def test_internal_repetition_can_be_disabled(self):
        text = "You walk down the hall. You walk down the hall."
        assert find_rejection(text, [], ValidationSettings(check_internal_repetition=False)) is None
