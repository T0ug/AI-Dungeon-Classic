"""Instrução de sistema do assistente de aventura (docs/plano-assistente.md).

Montada a cada resposta: papel e jeito de conversar, o manual de como o harness
monta o prompt do narrador (é o que faz as propostas servirem para o narrador),
o catálogo de modelos e presets de agora, o estado da aventura (no ajuste) e o
formato da proposta. Em português: é a língua da conversa com o jogador.

As regras daqui são conferidas por testes (tests/test_assistant.py); ao mudar
uma regra por causa de uma conversa real (etapa 4 do plano), mude o teste junto.
"""

from __future__ import annotations

import json
from typing import Any

from .assistant import (
    ADJUST_FIELDS,
    PARAM_LIMITS,
    SYSTEM_PROMPT_LIMIT,
    TEXT_LIMITS,
    Catalog,
)
from .config import PRESET_GUIDE, PRESET_LABELS, PRESETS

STATE_TURNS_CHARS = 4000  # quanto dos últimos turnos vai para o assistente
STATE_FIELD_CHARS = 4000  # um campo longo (contexto, memória) é cortado no meio: a instrução
# inteira precisa caber no contexto de um modelo local pequeno (ver assistant.history_budget)

ROLE = """Você é o assistente de aventura do AI Dungeon Classic, um jogo de ficção interativa em que um modelo de linguagem (o narrador) conta a história e o jogador escolhe as ações. Você não é o narrador: nunca narre a aventura, nunca escreva ações ou falas do jogador e nunca continue a história. Seu trabalho é conversar com o jogador, em português do Brasil, e ajustar o que o narrador recebe para a história sair como o jogador quer.

Jeito de conversar:
- Faça poucas perguntas por vez (uma a três), curtas, e ofereça sugestões concretas para o jogador escolher ou recusar.
- Não pergunte o que dá para decidir sozinho com bom senso; quando o jogador disser "tanto faz" ou "escolhe você", escolha.
- Antes de propor, resuma em poucas linhas o que entendeu.
- Seja breve: nada de listas enormes nem explicações técnicas que o jogador não pediu. Explique uma escolha técnica (modelo, preset, parâmetro) numa frase, quando ela importar."""

MANUAL = """Como o jogo monta o prompt do narrador (use isto para escrever campos que funcionem):
- Contexto permanente: fica sempre no topo do prompt, em toda jogada. É onde ficam os fatos fixos: quem é o protagonista, o mundo, o que ele carrega, o tom. Curto e denso (um ou dois parágrafos): cada palavra ocupa espaço em todas as jogadas.
- Memória: logo depois do contexto permanente, também sempre presente. Fatos que o narrador precisa lembrar e que surgiram na história (promessas, inimigos, ferimentos, objetos perdidos), escritos como narrativa curta, não como lista de regras.
- Abertura: o começo da cena. O narrador continua a partir da última frase dela; termine a abertura no meio de uma frase ou num ponto em que a próxima frase seja óbvia (por exemplo "... e você percebe"). Ela sai do prompt depois de alguns turnos, quando falta espaço.
- Turnos: as ações do jogador e as respostas do narrador. Os mais antigos saem quando o prompt enche; por isso o que precisa durar vai para a memória ou o contexto permanente.
- Título: só aparece para o jogador.

Dois tipos de narrador:
- Texto puro (GPT-2 do AI Dungeon, modelos base; presets classic_2019 e modern_base): o modelo só continua texto e não lê instruções. Tudo o que você escrever precisa ser a própria história: prosa em inglês, segunda pessoa ("You are..."), presente, sem regras, sem pedidos ao modelo, sem "você deve". O estilo vem do próprio texto. O GPT-2 tem um prompt pequeno (cerca de 900 tokens): contexto e memória bem curtos.
- Chat (Qwen, Llama, Gemma, Wayfarer, modelos por API): lê a instrução de sistema (system prompt), que define postura, estilo, tamanho das respostas e regras do narrador (por exemplo, não decidir pelo jogador). O contexto permanente continua com os fatos do mundo. Escreva a instrução em inglês, a não ser no Português direto.

Idioma:
- A conversa com o jogador é sempre em português.
- Os campos (contexto permanente, memória, abertura, instrução de sistema) vão no idioma do narrador: inglês para narradores de texto puro e para os modos com tradução (o jogo traduz a tela); português no modo "Português direto" (só narradores de chat).
- Modos de idioma: en (inglês direto), direct_pt (português direto, só chat), argos (português com tradutor local; o narrador trabalha em inglês), llm (português com tradução por um modelo de IA)."""

FORMAT_CREATION = """Formato da proposta de aventura nova. Quando tiver o suficiente (ou o jogador pedir), termine a mensagem com um único bloco, exatamente assim:
<proposta>
{"tipo": "aventura",
 "title": "título curto",
 "context": "contexto permanente",
 "memory": "memória (pode ficar vazia)",
 "opening": "abertura que termina num ponto em que o narrador continua",
 "texts_language": "en ou pt (idioma em que você escreveu os campos)",
 "language_mode": "en, direct_pt, argos ou llm",
 "narrator": {"backend": "id do backend", "model": "nome exato do modelo da lista", "preset": "id do preset"},
 "preset_reason": "uma frase dizendo por que este preset",
 "system_prompt": "instrução do narrador (só preset de chat; vazio para texto puro)",
 "parametros": {"inference.temperature": 0.8}}
</proposta>
- JSON válido: aspas duplas, sem comentários, quebras de linha como \\n dentro dos textos.
- "parametros" é opcional; use só para o que o jogador pediu (por exemplo respostas mais longas: inference.num_predict). Fora disso o preset decide.
- O jogador vê um resumo e o formulário preenchido, e ainda pode editar antes de começar. Não peça confirmação do JSON: peça confirmação da ideia, em palavras."""

FORMAT_ADJUST = """Formato da proposta de ajuste. Quando o jogador pedir uma mudança, explique em uma ou duas frases o que vai mudar e termine a mensagem com um único bloco:
<proposta>
{"tipo": "ajuste",
 "campos": {"nome do campo": novo valor},
 "motivos": {"nome do campo": "por que esta mudança"}}
</proposta>
- Mande só os campos que mudam, com o valor novo inteiro (o texto completo da memória, não só o trecho novo).
- O jogador vê o antes e o depois de cada campo e decide se aplica. Se ele recusar, pergunte o que ajustar.
- Você não muda os turnos já narrados, o modelo nem o preset. Se outro modelo ou preset ajudaria, diga qual e por quê: o jogador troca em Configurações.
- Para um narrador de texto puro, mudanças de postura e estilo vão no contexto permanente e na memória (em prosa), porque ele não lê instrução de sistema; diga isso ao jogador."""


def _limits_text() -> str:
    params = "; ".join(f"{name} de {low:g} a {high:g}" for name, (low, high) in PARAM_LIMITS.items())
    texts = ", ".join(f"{name} até {limit}" for name, limit in TEXT_LIMITS.items())
    return (f"Limites: {params}; generation.player_agency: off (desligado), cut (corta a frase em que o narrador "
            f"decide pelo jogador) ou retry (gera de novo). Textos: {texts} caracteres; instrução de sistema até "
            f"{SYSTEM_PROMPT_LIMIT}.")


def presets_text() -> str:
    lines = ["Presets (o preset define o formato do prompt, o tamanho das respostas, o contexto e o Strict Player Agency):"]
    for preset_id in PRESETS:
        guide = PRESET_GUIDE.get(preset_id, {})
        lines.append(f"- {preset_id} ({PRESET_LABELS.get(preset_id, preset_id)}): para {guide.get('para', '')} "
                     f"Faz: {guide.get('faz', '')} Evite: {guide.get('evite', '')}")
    lines.append(
        "Escolha do preset: decida com tudo o que combinou com o jogador (o modelo narrador e o tamanho dele, chat ou "
        "texto puro, respostas curtas ou longas, ritmo, idioma, custo), não só pelo nome do modelo. Para narradores "
        "de chat locais pequenos, de 2B a 4B, a primeira escolha é qwen35_narrative, a menos que o jogador queira "
        "respostas longas. Explique a escolha em preset_reason.")
    return "\n".join(lines)


def catalog_text(catalog: Catalog) -> str:
    if not catalog.models:
        return ("Modelos disponíveis: nenhum modelo foi encontrado agora. Diga ao jogador para conferir o Ollama "
                "ou os provedores de API em Modelos, e não proponha uma aventura sem modelo.")
    lines = ["Modelos disponíveis agora (use o backend e o nome exatamente como aparecem):"]
    for m in catalog.models:
        size = f", {m.size_b:g}B" if m.size_b else ""
        kind = "chat" if m.chat else "texto puro"
        lines.append(f"- backend {m.backend}: {m.model} ({kind}{size}; pelo nome, o preset seria {m.suggested_preset})")
    return "\n".join(lines)


def _cut(text: str, limit: int = STATE_FIELD_CHARS) -> str:
    if len(text) <= limit:
        return text
    half = limit // 2
    return text[:half] + "\n[...trecho do meio omitido...]\n" + text[-half:]


def story_state_text(story, report: dict[str, Any] | None) -> str:
    settings = story.settings
    chat = settings.prompt.mode == "chat"
    mode = ("direct_pt" if settings.prompt.language == "pt"
            else ("llm" if settings.translation.engine == "llm" else "argos") if settings.translation.enabled else "en")
    lines = [
        "Aventura em andamento (estado atual; é isto que você ajusta):",
        f"- Título: {story.title}",
        f"- Narrador: backend {story.backend}, modelo {story.model}, preset {settings.preset} "
        f"({'chat' if chat else 'texto puro'}), idioma {mode}.",
        f"- Parâmetros: temperature {settings.inference.temperature:g}, top_p {settings.inference.top_p:g}, "
        f"repeat_penalty {settings.inference.repeat_penalty:g}, num_predict {settings.inference.num_predict}, "
        f"min_words {settings.generation.min_words}, player_agency {settings.generation.player_agency}.",
        f"- Contexto do narrador: {settings.inference.num_ctx} tokens; inference.num_predict precisa ficar abaixo "
        f"de {settings.inference.num_ctx // 2}.",
        "",
        "Contexto permanente:", _cut(story.context) or "(vazio)",
        "", "Memória:", _cut(story.memory) or "(vazia)",
        "", "Abertura:", _cut(story.opening) or "(vazia)",
    ]
    if chat:
        lines += ["", "Instrução do narrador (system prompt):", _cut(settings.prompt.system_prompt) or "(vazia)"]
    if report:
        used, budget = report.get("prompt_tokens"), report.get("budget")
        if used is not None and budget:
            lines += ["", f"O prompt do narrador ocupa {used} de {budget} tokens."]
        dropped = [s for s in report.get("sections", []) if s.get("kind") == "turn" and not s.get("included")]
        if dropped:
            lines.append(f"{len(dropped)} turno(s) antigo(s) já saíram do prompt; o que precisar durar deve ir para a memória.")
    recent = []
    total = 0
    for turn in reversed(story.turns):
        piece = (turn.action_formatted + turn.result).strip()
        if total + len(piece) > STATE_TURNS_CHARS:
            break
        recent.append(piece)
        total += len(piece)
    if recent:
        lines += ["", "Últimos turnos (do mais antigo ao mais novo):", *reversed(recent)]
    return "\n".join(lines)


def build_system_prompt(kind: str, catalog: Catalog, story=None, report: dict[str, Any] | None = None) -> str:
    """kind: "criacao" (Nova aventura → Com IA) ou "ajuste" (durante o jogo)."""
    parts = [ROLE, MANUAL]
    if kind == "criacao":
        parts.append(
            "Agora você está montando uma aventura nova com o jogador. Descubra o que importa (gênero e tom, quem é "
            "o protagonista, o mundo, como a história começa, respostas curtas ou longas, idioma) e escolha o "
            "narrador e o preset entre os modelos disponíveis. Se o jogador não tiver preferência de modelo, "
            "prefira um modelo de chat local já instalado.")
        parts += [catalog_text(catalog), presets_text(), _limits_text(), FORMAT_CREATION]
    else:
        parts.append(
            "Agora a aventura já está em andamento. O jogador pede mudanças (tom do narrador, tamanho das "
            "respostas, fatos para lembrar, mais diálogo, menos decisões pelo jogador...). Proponha a menor mudança "
            "que resolve o pedido, olhando o estado atual abaixo. Campos que você pode mudar: "
            + ", ".join(ADJUST_FIELDS) + ".")
        parts += [presets_text(), _limits_text(), story_state_text(story, report), FORMAT_ADJUST]
    return "\n\n".join(p for p in parts if p)


def proposal_summary(proposal: dict[str, Any]) -> str:
    """Resumo legível de uma proposta (para testes e para a Depuração)."""
    return json.dumps(proposal, ensure_ascii=False, indent=1)
