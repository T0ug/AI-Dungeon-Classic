import pytest

from app.action_formatter import EmptyActionError, Mode, format_action
from app.text_utils import first_to_second_person


class TestSecondPerson:
    def test_first_person_becomes_second(self):
        assert first_to_second_person("I search my backpack.") == "You search your backpack."

    def test_contractions_and_object_pronouns(self):
        assert first_to_second_person("I'm sure he saw me.") == "You're sure he saw you."
        assert first_to_second_person("Where am I?") == "Where are you?"

    def test_capitalized_possessive_keeps_case(self):
        assert first_to_second_person("My sword glows.") == "Your sword glows."

    def test_dialogue_inside_quotes_is_preserved(self):
        text = 'I tell him "I am tired and my feet hurt."'
        assert first_to_second_person(text) == 'You tell him "I am tired and my feet hurt."'

    def test_unclosed_quote_counts_as_dialogue(self):
        assert first_to_second_person('I shout "I will find my way') == 'You shout "I will find my way'

    def test_words_containing_pronouns_are_untouched(self):
        assert first_to_second_person("I admire the museum.") == "You admire the museum."

    def test_curly_quotes_are_standardized(self):
        assert first_to_second_person("I say “my name”") == 'You say "my name"'


class TestDo:
    def test_adds_you_and_period(self):
        assert format_action(Mode.DO, "open the door") == "\n> You open the door.\n"

    def test_first_person_input(self):
        assert format_action(Mode.DO, "I search my backpack") == "\n> You search your backpack.\n"

    def test_does_not_duplicate_you(self):
        assert format_action(Mode.DO, "You look around") == "\n> You look around.\n"

    def test_verb_starting_with_capital_i(self):
        # o original deixava "Inspect it." sem sujeito
        assert format_action(Mode.DO, "Inspect it") == "\n> You inspect it.\n"

    def test_keeps_existing_punctuation(self):
        assert format_action(Mode.DO, "run!") == "\n> You run!\n"
        assert format_action(Mode.DO, 'shout "Help!"') == '\n> You shout "Help!"\n'

    def test_preserves_spoken_words(self):
        assert format_action(Mode.DO, 'tell him "I hate my job"') == '\n> You tell him "I hate my job".\n'

    def test_leading_quote_is_speech(self):
        assert format_action(Mode.DO, '"Hello?"') == '\n> You say "Hello?"\n'

    def test_empty_is_rejected(self):
        with pytest.raises(EmptyActionError):
            format_action(Mode.DO, "   ")


class TestSay:
    def test_wraps_in_quotes(self):
        assert format_action(Mode.SAY, "Who are you?") == '\n> You say "Who are you?"\n'

    def test_existing_quotes_are_not_doubled(self):
        assert format_action(Mode.SAY, '"Who are you?"') == '\n> You say "Who are you?"\n'

    def test_adds_period_when_missing(self):
        assert format_action(Mode.SAY, "I am a wizard") == '\n> You say "I am a wizard."\n'

    def test_empty_is_rejected(self):
        with pytest.raises(EmptyActionError):
            format_action(Mode.SAY, '""')


class TestStoryAndContinue:
    def test_story_has_no_action_marker(self):
        assert format_action(Mode.STORY, "  Suddenly, a dragon lands. ") == "\nSuddenly, a dragon lands."

    def test_continue_adds_nothing(self):
        assert format_action(Mode.CONTINUE) == ""

    def test_start_is_not_a_player_mode(self):
        with pytest.raises(ValueError):
            format_action(Mode.START, "x")
