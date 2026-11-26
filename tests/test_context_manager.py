import pytest

from app.config import ContextSettings
from app.context_manager import ContextManager, ContextTooLarge
from app.story import Turn
from app.tokenizer import get_tokenizer


def turn(i, mode="do"):
    return Turn(mode=mode, action_raw=f"a{i}", action_formatted=f"\n> You act{i}.\n", result_raw="", result=f"Result{i}.")


def build(tokenizer, turns, action="\n> You wait.\n", settings=None, context="CTX.", memory="", opening="OPENING", num_ctx=1024, num_predict=60):
    return ContextManager(tokenizer).build(
        context=context, memory=memory, opening=opening, turns=turns, action=action,
        settings=settings or ContextSettings(), num_ctx=num_ctx, num_predict=num_predict,
    )


def test_order_context_memory_opening_turns_action(tokenizer):
    turns = [Turn(mode="start", action_raw="", action_formatted="", result_raw="", result=" a door.")]
    built = build(tokenizer, turns, memory="You fear spiders.")
    assert built.prompt == "CTX.\n\nYou fear spiders.\n\nOPENING a door.\n> You wait.\n"
    assert built.opening_included


def test_first_generation_uses_opening_as_action(tokenizer):
    built = build(tokenizer, [], action="You arrive at a tower and notice ", opening="")
    # prompt_replace: um espaço final é removido
    assert built.prompt == "CTX.\n\nYou arrive at a tower and notice"


def test_only_last_n_turns(tokenizer):
    turns = [turn(i) for i in range(12)]
    built = build(tokenizer, turns, settings=ContextSettings(memory_turns=8))
    assert built.included_turns == list(range(4, 12))
    assert [d["index"] for d in built.dropped_turns] == [0, 1, 2, 3]
    assert "act3" not in built.prompt and "act4" in built.prompt


def test_opening_dropped_after_two_turns_like_original(tokenizer):
    start = Turn(mode="start", action_raw="", action_formatted="", result_raw="", result=" X.")
    one = build(tokenizer, [start, turn(1)])
    two = build(tokenizer, [start, turn(1), turn(2)])
    assert one.opening_included and "OPENING" in one.prompt
    assert not two.opening_included and "OPENING" not in two.prompt
    # o resultado da abertura sai junto com ela
    assert " X." not in two.prompt
    assert "regra do original" in two.opening_note


def test_opening_kept_while_fits_when_rule_disabled(tokenizer):
    turns = [turn(i) for i in range(5)]
    built = build(tokenizer, turns, settings=ContextSettings(keep_opening_turns=-1))
    assert built.opening_included


def test_budget_drops_oldest_pairs_whole(tokenizer):
    turns = [turn(i) for i in range(6)]
    # cada par tem 4 palavras ("\n> You actN.\n" + "ResultN."); base = "CTX." + ação (3)
    settings = ContextSettings(max_prompt_tokens=4 + 4 * 2 + 1, memory_turns=8, keep_opening_turns=0)
    built = build(tokenizer, turns, settings=settings)
    assert built.included_turns == [4, 5]
    assert built.prompt_tokens <= built.budget
    assert {d["reason"] for d in built.dropped_turns} == {"orçamento de tokens"}
    # nada cortado no meio
    assert built.prompt.endswith("Result5.\n> You wait.\n")


def test_opening_leaves_before_pairs_when_over_budget(tokenizer):
    turns = [turn(1)]
    settings = ContextSettings(max_prompt_tokens=8, keep_opening_turns=-1)
    built = build(tokenizer, turns, settings=settings, opening="a b c d e f g")
    assert not built.opening_included
    assert built.included_turns == [0]
    assert "orçamento" in built.opening_note


def test_budget_respects_num_ctx_minus_num_predict(tokenizer):
    built = build(tokenizer, [], settings=ContextSettings(max_prompt_tokens=5000), num_ctx=1024, num_predict=60)
    assert built.budget == 964


def test_context_too_large_is_reported_not_cut(tokenizer):
    with pytest.raises(ContextTooLarge) as err:
        build(tokenizer, [], context="word " * 50, settings=ContextSettings(max_prompt_tokens=20))
    assert err.value.tokens > err.value.budget
    assert "Encurte" in err.value.user_message


def test_warning_when_latest_turn_does_not_fit(tokenizer):
    big = Turn(mode="do", action_raw="", action_formatted="\n> You x.\n", result_raw="", result="w " * 100)
    built = build(tokenizer, [big], settings=ContextSettings(max_prompt_tokens=20, keep_opening_turns=0))
    assert built.included_turns == []
    assert any("mais recente" in w for w in built.warnings)


def test_real_gpt2_tokenizer_counts_tokens():
    tok = get_tokenizer("gpt2")
    if not tok.exact:
        pytest.skip("tiktoken/gpt2 não disponível")
    # "Hello world" = 2 tokens no BPE do GPT-2
    assert tok.count("Hello world") == 2
    assert tok.count("\n> You open the door.\n") == 8
