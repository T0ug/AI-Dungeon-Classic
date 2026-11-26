"""Configurações: parâmetros de inferência, contexto, geração e presets."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _from_dict(cls, data: dict[str, Any] | None):
    """Cria o dataclass ignorando chaves desconhecidas e usando o padrão nas ausentes."""
    data = data or {}
    names = {f.name for f in fields(cls)}
    return cls(**{k: v for k, v in data.items() if k in names})


@dataclass
class InferenceSettings:
    """Opções enviadas ao backend. Valores iniciais = gpt2_generator.py original
    (temperature 0.4, top_k 40, top_p 0.9, 60 tokens) + penalidade 1/0.85."""

    temperature: float = 0.4
    top_p: float = 0.9
    top_k: int = 40
    repeat_penalty: float = 1.1764
    repeat_last_n: int = 900
    num_ctx: int = 1024
    num_predict: int = 60
    stop: list[str] = field(default_factory=lambda: [">", "<|endoftext|>"])
    keep_alive: str = "30m"

    @classmethod
    def from_dict(cls, data):
        return _from_dict(cls, data)


@dataclass
class ContextSettings:
    max_prompt_tokens: int = 900
    # Pares ação/resultado mantidos no prompt. 8 = versão do lançamento
    # (21/11/2019); a partir de 02/12/2019 o original passou a usar 20.
    memory_turns: int = 8
    # A abertura sai do prompt quando a história já tem este número de turnos
    # (o original usava 2). -1 = manter enquanto couber.
    keep_opening_turns: int = 2
    # "gpt2" = contagem exata para o GPT-2; "approx" = estimativa conservadora
    # (3 caracteres por token) para modelos sem tokenizer local.
    tokenizer: str = "gpt2"

    @classmethod
    def from_dict(cls, data):
        return _from_dict(cls, data)


AGENCY_MODES = ("off", "cut", "retry")


@dataclass
class GenerationSettings:
    # Novas tentativas automáticas. 0 = comportamento do original (o turno é
    # descartado e o jogador tenta outra ação).
    max_retries: int = 3
    similarity_threshold: float = 0.90
    check_internal_repetition: bool = True
    # Raw Baseline: gera sem stop (como em 2019) e guarda a saída bruta da
    # primeira tentativa ao lado do resultado processado. Nunca entra no contexto.
    raw_baseline: bool = False
    # Strict Player Agency (experimental): "off", "cut" (corta a frase em que o
    # modelo decide ou fala pelo jogador) ou "retry" (gera de novo).
    player_agency: str = "off"
    # Tamanho mínimo da resposta, em palavras (0 = desligado). Uma resposta
    # aceita mais curta que isso é continuada no mesmo turno, até
    # max_extensions vezes; se continuar curta, é aceita assim mesmo.
    min_words: int = 0
    max_extensions: int = 2

    @classmethod
    def from_dict(cls, data):
        return _from_dict(cls, data)


PROMPT_MODES = ("raw", "chat")

# Instrução recomendada pelo Wayfarer 2 + as regras do harness. Em inglês: é o
# que o modelo lê.
DEFAULT_SYSTEM_PROMPT = (
    "You're a masterful storyteller and gamemaster. Write in second person present tense (You are), "
    "crafting vivid, engaging narratives with authority and confidence.\n"
    "Continue the story after the player's action. Write one or two paragraphs. "
    "Never write the player's actions or speech, and never decide for the player. "
    "Never start a line with '>'. No commentary, titles or markdown."
)


@dataclass
class PromptSettings:
    """Formato do prompt. "raw" = texto puro (como em 2019, /api/generate raw);
    "chat" = mensagens com instrução de sistema, para modelos de chat."""

    mode: str = "raw"
    system_prompt: str = DEFAULT_SYSTEM_PROMPT

    @classmethod
    def from_dict(cls, data):
        return _from_dict(cls, data)


TRANSLATION_ENGINES = ("argos", "llm")


@dataclass
class TranslationSettings:
    """Tradução PT↔EN. O modelo da história continua vendo só inglês."""

    enabled: bool = False
    # "argos": tradutor local (CTranslate2 + OPUS-MT pt-BR). "llm": um modelo de
    # IA (Ollama, OpenAI, Claude, 9router) escolhido em backend/model.
    engine: str = "argos"
    backend: str = "ollama"
    model: str = ""

    @classmethod
    def from_dict(cls, data):
        return _from_dict(cls, data)


@dataclass
class StorySettings:
    preset: str = "classic_2019"
    inference: InferenceSettings = field(default_factory=InferenceSettings)
    context: ContextSettings = field(default_factory=ContextSettings)
    generation: GenerationSettings = field(default_factory=GenerationSettings)
    translation: TranslationSettings = field(default_factory=TranslationSettings)
    # Saves anteriores à 0.6 não têm esta seção e carregam como texto puro.
    prompt: PromptSettings = field(default_factory=PromptSettings)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "StorySettings":
        data = data or {}
        return cls(
            preset=data.get("preset", "classic_2019"),
            inference=InferenceSettings.from_dict(data.get("inference")),
            context=ContextSettings.from_dict(data.get("context")),
            generation=GenerationSettings.from_dict(data.get("generation")),
            translation=TranslationSettings.from_dict(data.get("translation")),
            prompt=PromptSettings.from_dict(data.get("prompt")),
        )


def _modern_base() -> StorySettings:
    """Ponto de partida para modelos base atuais (Qwen3-Base, Llama 3 base...).

    Mesmo harness; muda o que depende do modelo: contexto maior, penalidade de
    repetição mais leve, mais turnos na memória e contagem de tokens estimada.
    """
    return StorySettings(
        preset="modern_base",
        inference=InferenceSettings(
            temperature=0.7,
            top_p=0.9,
            top_k=40,
            repeat_penalty=1.1,
            repeat_last_n=256,
            num_ctx=4096,
            num_predict=80,
            stop=[">", "<|endoftext|>", "<|im_end|>"],
        ),
        context=ContextSettings(max_prompt_tokens=3500, memory_turns=16, keep_opening_turns=-1, tokenizer="approx"),
        # 80 tokens às vezes param numa frase curta: continua até umas 25 palavras.
        generation=GenerationSettings(min_words=25),
    )


def _api_chat() -> StorySettings:
    """Modelos de chat por API (OpenAI, Claude, 9router).

    Recebem a conversa estruturada (instrução de narrador, ações como mensagens
    do usuário, a história como respostas do assistente): é o único modo que
    essas APIs oferecem. O prompt é limitado a 6000 tokens para o custo por turno
    ficar previsível; num_predict vira o tamanho pedido ao modelo.
    """
    return StorySettings(
        preset="api_chat",
        inference=InferenceSettings(
            temperature=0.8,
            top_p=1.0,
            top_k=0,
            repeat_penalty=1.0,
            repeat_last_n=0,
            num_ctx=200000,
            num_predict=150,
            # Sem ">" no stop: no modo chat, process_output já corta no ">", e o
            # stop pararia a geração dentro da tag <think> de modelos que raciocinam.
            stop=[],
        ),
        context=ContextSettings(max_prompt_tokens=6000, memory_turns=30, keep_opening_turns=-1, tokenizer="approx"),
        generation=GenerationSettings(max_retries=1),
        prompt=PromptSettings(mode="chat"),
    )


def _wayfarer() -> StorySettings:
    """Modelos de aventura da LatitudeGames (Wayfarer, Muse...), base Mistral Nemo.

    Valores da página do modelo: temperature 0.8 e repetition_penalty 1.05. Eles
    foram treinados em ChatML, por isso <|im_end|> também encerra a geração, e
    recebem o prompt em modo chat, com a instrução recomendada pela LatitudeGames.
    """
    return StorySettings(
        preset="wayfarer",
        inference=InferenceSettings(
            temperature=0.8,
            top_p=0.95,
            top_k=0,
            repeat_penalty=1.05,
            repeat_last_n=256,
            num_ctx=8192,
            num_predict=150,
            # Sem ">": ver _api_chat (o corte no ">" fica com process_output).
            stop=["<|im_end|>", "<|endoftext|>"],
        ),
        context=ContextSettings(max_prompt_tokens=7000, memory_turns=30, keep_opening_turns=-1, tokenizer="approx"),
        generation=GenerationSettings(),
        prompt=PromptSettings(mode="chat"),
    )


def _local_chat() -> StorySettings:
    """Modelos de chat no Ollama (qwen3.5, Llama Instruct, Impish...).

    Recebem /api/chat com a instrução de narrador e a história como conversa,
    em vez de texto puro (que eles tratam como pergunta de assistente). Os stops
    são os fins de turno dos templates mais comuns (ChatML, Llama 3, Gemma).
    """
    return StorySettings(
        preset="local_chat",
        inference=InferenceSettings(
            temperature=0.8,
            top_p=0.95,
            top_k=40,
            repeat_penalty=1.05,
            repeat_last_n=256,
            num_ctx=8192,
            num_predict=250,
            stop=["<|im_end|>", "<|eot_id|>", "<end_of_turn>"],
        ),
        context=ContextSettings(max_prompt_tokens=7000, memory_turns=30, keep_opening_turns=-1, tokenizer="approx"),
        generation=GenerationSettings(min_words=0),
        prompt=PromptSettings(mode="chat"),
    )


PRESETS: dict[str, dict[str, Any]] = {
    "classic_2019": StorySettings().to_dict(),
    "modern_base": _modern_base().to_dict(),
    "local_chat": _local_chat().to_dict(),
    "wayfarer": _wayfarer().to_dict(),
    "api_chat": _api_chat().to_dict(),
}

PRESET_LABELS = {
    "classic_2019": "Classic 2019",
    "modern_base": "Modelo base moderno",
    "local_chat": "Modelo de chat local (Ollama)",
    "wayfarer": "Wayfarer / LatitudeGames",
    "api_chat": "Modelo de chat por API",
}

CHAT_BACKENDS = ("openai", "anthropic", "9router")


def preset_settings(name: str = "classic_2019") -> StorySettings:
    if name not in PRESETS:
        raise KeyError(f"Preset desconhecido: {name}")
    return StorySettings.from_dict(PRESETS[name])


ADVENTURE_MODEL_NAMES = ("wayfarer", "latitudegames", "muse", "harbinger", "hearthfire", "equinox")


def suggest_preset(model: str, backend: str = "ollama") -> str:
    """Preset sugerido pelo backend e pelo nome do modelo.

    APIs de chat → api_chat; GPT-2 do AI Dungeon → classic_2019; modelos da
    LatitudeGames → wayfarer; nomes com "base" → modern_base; os demais modelos
    do Ollama → local_chat. O /v1/completions só tem texto puro: lá, tudo que não
    é GPT-2 fica com modern_base. (web/app.js tem uma cópia: suggestPreset.)
    """
    if backend in CHAT_BACKENDS:
        return "api_chat"
    name = model.lower()
    if "aidungeon" in name or "gpt2" in name or "gpt-2" in name:
        return "classic_2019"
    if backend == "openai_compat":
        return "modern_base"
    if any(n in name for n in ADVENTURE_MODEL_NAMES):
        return "wayfarer"
    if "base" in name:
        return "modern_base"
    return "local_chat"


@dataclass
class AppConfig:
    host: str = "127.0.0.1"
    port: int = 8000
    ollama_url: str = "http://localhost:11434"
    model: str = "aidungeon"
    saves_dir: Path = PROJECT_ROOT / "saves"
    request_timeout: float = 180.0
    # Servidor /v1/completions (llama.cpp usa 8080, KoboldCpp 5001, LM Studio 1234)
    compat_url: str = "http://127.0.0.1:8080/v1"
    compat_key: str | None = None
    compat_extras: bool = True
    # Chaves de API, tradutores e logs. None = app.paths.user_data_dir()
    data_dir: Path | None = None

    @classmethod
    def from_env(cls) -> "AppConfig":
        return cls(
            port=int(os.environ.get("AIDC_PORT", 8000)),
            ollama_url=os.environ.get("AIDC_OLLAMA_URL", "http://localhost:11434").rstrip("/"),
            model=os.environ.get("AIDC_MODEL", "aidungeon"),
            saves_dir=Path(os.environ.get("AIDC_SAVES_DIR", PROJECT_ROOT / "saves")),
            compat_url=os.environ.get("AIDC_COMPAT_URL", "http://127.0.0.1:8080/v1").rstrip("/"),
            compat_key=os.environ.get("AIDC_COMPAT_KEY") or None,
            compat_extras=os.environ.get("AIDC_COMPAT_EXTRAS", "1") != "0",
        )
