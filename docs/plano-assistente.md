# Plano: assistente de aventura com IA (versão 0.8.0)

Este arquivo guarda o plano inteiro do assistente de aventura e o ponto em que o
trabalho parou, para continuar em qualquer máquina, com ou sem o Claude. Atualize as
seções "Estado atual" e "O que falta" sempre que uma etapa terminar.

## O que é o assistente

Um segundo modelo, que conversa com o jogador em português, entende como o harness
monta o prompt do narrador e ajusta a aventura por ele. Ele nunca narra a história: o
narrador continua sendo o modelo escolhido para a aventura.

Dois usos:

1. **Criação com IA.** Em Nova aventura, o jogador escolhe **Manual** (o formulário de
   hoje) ou **Com IA**. Com IA, escolhe o modelo do assistente e conversa: o assistente
   pergunta (gênero, tom, protagonista, mundo, ritmo, idioma, modelo narrador...) e
   monta título, contexto permanente, memória, abertura, modelo, preset e a instrução de
   sistema do narrador (quando o narrador é de chat). No fim, **preenche o formulário**
   e mostra um resumo; o jogador revisa, pode editar e clica **Começar**.
2. **Ajustes durante o jogo.** Um painel **Assistente**, usado em paralelo com o
   narrador (não espera a geração terminar). O jogador pede ("narrador mais sombrio",
   "respostas mais curtas", "lembre que a espada quebrou", "mais falas dos outros
   personagens") e o assistente, olhando o contexto atual do narrador, responde com uma
   **proposta**: o que muda em cada campo, antes e depois, com **Aplicar**. Depois de
   aplicada, **Desfazer ajuste** volta ao que era.

## Decisões tomadas (27/11/2026, com o dono do projeto)

| Pergunta | Decisão |
|---|---|
| Modelos do assistente | Só modelos que aceitam instrução de sistema: backends de chat (Ollama por `/api/chat`, OpenAI, Claude, 9router). Fora: `/v1/completions` e modelos base/GPT-2. O narrador pode ser qualquer modelo. |
| Fim da criação | O assistente **preenche o formulário** Nova aventura e mostra um resumo; o jogador confirma em **Começar**. |
| Ajustes no jogo | **Proposta com antes/depois + Aplicar**; depois de aplicada, **Desfazer ajuste**. Nada muda sem o clique. |
| O que o assistente muda no jogo | **Textos e instrução do narrador** (título, contexto permanente, memória, abertura, `prompt.system_prompt`) e **parâmetros da narração** dentro de limites seguros (temperatura, tamanho da resposta, penalidade de repetição, tamanho mínimo, Strict Player Agency). **Não** troca modelo nem preset no jogo (pode sugerir, o jogador troca em Configurações). Nunca mexe nos turnos. |
| Preset na criação | **O assistente escolhe o melhor preset** com base em tudo o que alinhou com o jogador (modelo e tamanho dele, tipo chat ou texto puro, tamanho das respostas, ritmo, idioma, memória da máquina, custo), não só pelo nome do modelo, e explica a escolha no resumo. Experiência do dono do projeto: o **Qwen 3.5 — Narrativa (16k)** vai bem com modelos de chat pequenos, de **2B a 4B**, que são os que ele mais usa. |
| Conversa | **Salva na aventura** (continua ao reabrir, aparece no celular, vai na exportação JSON). Nunca entra no prompt do narrador. |

## Estado atual (01/12/2026)

| Etapa | Situação |
|---|---|
| 0. Preparação (instrução do narrador no formulário, aplicar campos reaproveitável) | **Concluída** |
| 1. Núcleo no servidor (prompts, protocolo, validação, conversa salva, rotas) | **Concluída** |
| 2. Criação com IA (Nova aventura → Com IA) | **Concluída** |
| 3. Assistente durante o jogo (painel, propostas, aplicar, desfazer) | **Concluída** |
| Itens do desenho que faltavam (Depuração, fila, custo, guia dos presets, `num_predict`) | **Concluídos** em 01/12/2026 (ver "O que falta") |
| 4. Qualidade das conversas com modelos reais | A fazer, agora sobre a 0.8.0 publicada (precisa do dono do projeto com os modelos dele) |
| 5. Revisão e verificação (navegador e celular) | A fazer, agora sobre a 0.8.0 publicada |
| 6. README, versão 0.8.0 e instalador | **Concluída e publicada** (release v0.8.0, 01/12/2026) |

Ponto de partida: release 0.7.1 (`main`), 476 testes. Trabalho no branch **`assistente`**.
Suíte no fim da etapa 0: **484 passed**; etapa 1: **506**; etapa 2: **512**; etapa 3: **518**;
itens do desenho e etapa 6: **533 passed**.
A versão em `app/__init__.py` é `0.8.0`.

O branch `assistente` foi enviado ao GitHub em 27/11/2026. Em 01/12/2026, a pedido do dono
do projeto, ele foi juntado no `main` e publicado como **v0.8.0**, antes das etapas 4 e 5:
o que elas acharem sai numa 0.8.x.

## O que falta (01/12/2026)

Tudo o que ainda não foi feito, em ordem. Os detalhes de cada etapa ficam nas seções
delas, mais abaixo.

### Etapas

| Etapa | O que falta | Quem |
|---|---|---|
| 4. Qualidade com modelos reais | Rodar o roteiro da etapa 4 (8 itens) com o Qwen 3.5 de 2B ou 4B como narrador e assistente. Com a Depuração de cada resposta (na tela) e os arquivos das conversas, ajustar a instrução do assistente (`app/assistant_prompts.py`) e o guia dos presets (`PRESET_GUIDE`), com um teste para cada regra nova. | O dono do projeto joga e manda os arquivos; o ajuste vem depois. |
| 5. Revisão e verificação | Revisão do código do assistente (lista na etapa 5), incluindo o que entrou em 01/12/2026; decidir as limitações conhecidas abaixo; conferir no navegador (PC e celular, dois aparelhos) e num celular de verdade. | Claude; o celular de verdade, o dono. |
| 0.8.x | O que as etapas 4 e 5 acharem: corrigir no branch, versão 0.8.1 (ou seguinte), `build.bat` e publicar quando o dono pedir, como na 0.8.0. | Claude, com o OK do dono para publicar. |

### Previsto no desenho: feito em 01/12/2026

Os seis itens que o desenho previa e o código ainda não tinha, feitos antes da etapa 4
para o dono testar tudo de uma vez. Testes em `tests/test_assistant_extras.py`
(servidor) e `tests/test_assistant_extras_ui.py` (funções do `app.js` no Node).

1. **Depuração do assistente na tela.** Embaixo de cada resposta, uma seção recolhível
   "Depuração" (no painel e na criação): a primeira resposta bruta do modelo, cada
   correção automática com os erros que o jogo devolveu, a resposta à correção, a
   resposta final e os tokens. O resumo diz "· 1 correção" ou "· proposta recusada", e a
   seção continua aberta quando o chat é redesenhado. O servidor passou a guardar
   `first_raw` (só quando a correção mudou o bloco) e `usage` em cada resposta.
   Embaixo da caixa de texto, **"O que o assistente recebe agora"** mostra a instrução de
   sistema e as mensagens do próximo pedido, montadas pela mesma função do envio
   (`assistant_request` em `app/server.py`, rota `GET /api/assistant/preview`, liberada
   no modo remoto).
2. **"Na fila do Ollama".** Com uma narração em andamento no Ollama e o assistente também
   no Ollama, enquanto ele não escreveu nada a página mostra "na fila do Ollama: com uma
   narração em andamento, o assistente pode começar só quando ela terminar…". O Ollama
   não informa a fila: o servidor deduz pelas duas pontas (`LiveFeed.backend` e
   `AssistantFeed.waiting_backend`) e manda `queued` em `/api/assistant-live`.
3. **Tokens com assistente por API.** Com OpenAI, Claude ou 9router, embaixo do seletor:
   "cada mensagem envia ≈ X tokens (…) e recebe até Y. O provedor cobra por token." (a
   mesma conta do envio, com `CHARS_PER_TOKEN`). Embaixo de cada resposta, os tokens
   enviados e recebidos, somando as correções: a contagem do provedor quando ele
   informa, senão a estimativa (com "≈"). Com Ollama a contagem fica só na Depuração.
4. **Resumo das mensagens antigas: decidido não fazer.** O modelo só vê as últimas que
   cabem (até 24 mensagens, 16 mil caracteres) e os campos atuais da aventura guardam o
   que foi decidido, então um resumo não chegaria ao modelo. `trim_conversation`
   continua guardando as 200 últimas e agora tira junto os registros de `applied` das
   mensagens descartadas (sem o cartão não há Desfazer, e a lista não cresce sem fim).
5. **Guia dos presets na interface.** Embaixo do seletor de preset, em Nova aventura e em
   Configurações: "Para … Evite …", dos textos de `PRESET_GUIDE` (que `/api/presets`
   passou a mandar). O do Qwen 3.5 — Narrativa diz "narradores de chat locais pequenos,
   de 2B a 4B (Qwen 3.5, Llama 3.2, Gemma e outros)".
6. **`num_predict` do ajuste conferido com o contexto.** `validate_adjustment` recusa um
   `num_predict` que chegue à metade do `num_ctx` da aventura (na Classic 2019, 1024 de
   contexto: até 511), como a criação já fazia. A instrução do assistente diz o limite no
   estado da aventura.

Achados na conferência no navegador, corrigidos junto:

- O seletor de modelo do painel voltava sozinho para o modelo salvo na conversa quando o
  painel era redesenhado (por exemplo, quando uma narração começava): a mensagem
  seguinte ia para o modelo antigo, que podia ser uma API paga. Agora ele volta só
  quando a conversa muda de modelo (outra aventura aberta, ou outro aparelho trocou); a
  escolha ainda não usada sobrevive a redesenhar e a fechar e abrir o painel
  (`syncPanelModel` em `web/app.js`, com teste).
- A resposta ao vivo do painel (e o "na fila do Ollama") aparecia embaixo dos atalhos,
  longe da pergunta; agora fica logo embaixo da conversa.

### Limitações conhecidas (aceitas por enquanto)

Vêm das pendências das etapas 2 e 3 e dos itens acima; a etapa 5 decide se alguma
precisa mudar.

- O rascunho da criação com IA é lembrado por aparelho (o id fica no navegador): começar
  no PC e continuar no celular não acontece sozinho.
- Uma resposta do assistente por vez em cada página: perguntando numa aventura e
  trocando para outra, o Enviar espera a primeira terminar.
- O texto ao vivo de uma resposta pedida por outro aparelho não aparece; ela aparece
  inteira quando é gravada.
- Uma aventura com campos muito longos e um assistente local diferente do narrador (8192
  de contexto) ainda pode passar do contexto só com a instrução, e aí o Ollama corta o
  começo dela. Raro; a etapa 4 diz se precisa de mais.
- A estimativa de custo por mensagem conta caracteres ÷ 3; o provedor conta com o
  tokenizador dele, então o valor real varia um pouco (a linha de cada resposta usa a
  contagem do provedor).
- "Na fila do Ollama" é dedução: com `OLLAMA_NUM_PARALLEL` acima de 1, o assistente pode
  já estar rodando junto com a narração; o texto troca pela resposta assim que ela
  começa.

## Como continuar em outra máquina

Precisa de Windows, Python 3.10+, Node.js (alguns testes rodam funções do `app.js` no
Node; sem ele esses testes são pulados) e, para a etapa 4, o Ollama com o Qwen 3.5 (2B ou
4B).

```powershell
git clone https://github.com/T0ug/AI-Dungeon-Classic.git
cd AI-Dungeon-Classic
git checkout assistente
.\setup.bat
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
node --check web\app.js
```

Numa cópia que já existe: `git fetch origin`, depois `git checkout assistente` e
`git pull`. A suíte deve dar **533 passed**.

Para continuar com o Claude Code, abra a pasta do projeto e peça, por exemplo:

> Leia `docs/plano-assistente.md` e continue pela seção "O que falta". A etapa 4
> precisa de mim com os modelos de verdade; sem isso, faça a etapa 5. Siga as "Regras
> do projeto" e rode a suíte de testes no fim de cada etapa.

Ao terminar cada etapa, atualize "Estado atual" e "O que falta" e faça commit no branch.

## Regras do projeto

As mesmas de `docs/plano-modo-remoto.md` ("Regras do projeto"), em resumo:

- Interface e comentários em português do Brasil, comentários explicando o porquê, sem
  emojis. JavaScript puro, sem framework, sem build, sem CDN; Python só com a biblioteca
  padrão e `requirements.txt`.
- Testes novos em cada etapa; a suíte e `node --check web\app.js` passando no fim.
  Funções do `app.js` extraídas pelos testes continuam autossuficientes (ou o stub do
  teste é atualizado).
- Nunca abrir porta em `0.0.0.0` nos testes. Nunca usar o Ollama de verdade em testes
  automáticos (o dono costuma estar jogando); os testes usam `FakeChatBackend`. Sessões
  curtas com modelos reais (etapa 4) só manualmente.
- Rota nova precisa entrar na allowlist remota (`_REMOTE_ROUTES` em `app/remote.py`) ou
  no `LOCAL_ONLY` do teste `test_every_route_of_the_app_is_either_allowed_or_pc_only`.
- O desktop (tela larga, mouse) não muda além do que esta funcionalidade acrescenta; no
  celular, o painel segue o padrão das folhas (`plano-modo-remoto.md`, etapa 3).

## Desenho técnico

### Como o assistente "informa o harness": bloco de proposta

O assistente responde em texto (a conversa) e, quando tiver algo para aplicar, inclui
**um** bloco no fim da mensagem:

```
<proposta>
{"tipo": "ajuste", "campos": {"memory": "...", "inference.temperature": 0.9},
 "motivos": {"memory": "Registra que a espada quebrou na ponte.", "inference.temperature": "Mais variação no tom."}}
</proposta>
```

- O servidor separa o bloco do texto, interpreta o JSON (tolerante a cercas
  ```` ```json ````), **valida** e guarda a proposta junto da mensagem. O jogador vê só o
  texto e o cartão da proposta.
- Proposta inválida (JSON quebrado, campo fora da lista, valor fora do limite, modelo que
  não existe): o servidor devolve ao assistente, numa mensagem oculta, os erros
  encontrados e pede o bloco corrigido (no máximo 2 vezes). Os erros aparecem na
  Depuração do assistente. Se ainda falhar, a conversa segue sem proposta e o assistente
  explica que não conseguiu montar.
- **Por que não "tool calling" nativo:** os modelos locais pequenos erram chamadas de
  ferramenta com frequência, e Ollama, OpenAI e Claude usam formatos diferentes. O bloco
  funciona igual em qualquer modelo de chat e é validado do mesmo jeito. O esquema é o
  mesmo que uma chamada de ferramenta usaria; dá para acrescentar ferramentas nativas
  depois sem mudar o resto.
- A saída do assistente é **dado**, nunca comando: só campos da lista, só valores
  validados, e nada é aplicado sem o clique do jogador.

Dois tipos de proposta:

- `"tipo": "aventura"` (criação): `title`, `context`, `memory`, `opening`,
  `texts_language` (`en`/`pt`), `narrator` (`backend`, `model`, `preset`),
  `language_mode` (`en`, `direct_pt`, `argos`, `llm` + tradutor), `system_prompt` (só
  com narrador de chat) e, opcionalmente, os parâmetros da lista do ajuste.
- `"tipo": "ajuste"` (jogo): qualquer subconjunto de `title`, `context`, `memory`,
  `opening`, `prompt.system_prompt`, `inference.temperature`, `inference.top_p`,
  `inference.repeat_penalty`, `inference.num_predict`, `generation.min_words`,
  `generation.player_agency`, cada um com um motivo curto.

Limites seguros (`app/assistant.py`, uma tabela só): temperatura 0,1–1,5; top_p 0,5–1;
repeat_penalty 1,0–1,3; num_predict 40–600 (e abaixo da metade do contexto: na criação,
o do preset; no ajuste, o da aventura); min_words 0–200; textos com os mesmos tamanhos
máximos das rotas de hoje. `system_prompt` passa de 4000 para 8000 caracteres (o do Qwen 3.5 já tem ~2000) e
só é proposto quando o narrador está em modo chat.

### O que o assistente sabe (instrução de sistema dele)

Montada no servidor a cada mensagem (`app/assistant_prompts.py`), em português, em
blocos:

1. **Papel e conversa:** ajudar o jogador a montar ou ajustar a aventura; perguntar
   pouco por vez (uma a três perguntas), oferecer sugestões concretas, resumir antes de
   propor, nunca narrar a aventura nem escrever ações do jogador.
2. **Manual do harness**, que é o que torna as propostas boas para o narrador:
   - como o prompt é montado: contexto permanente sempre no topo, memória logo depois,
     a abertura completa a última frase e sai depois de N turnos, turnos antigos saem
     quando falta espaço, quantos tokens cabem (do preset/aventura atual);
   - por tipo de narrador: **texto puro** (GPT-2 do AI Dungeon, modelos base) só
     continua texto: tudo em prosa, inglês, segunda pessoa, curto, sem instruções, e a
     abertura termina no meio de uma frase; **chat** (Qwen, Llama, Wayfarer, APIs) lê
     a instrução de sistema, que define postura, estilo, tamanho e regras do narrador,
     e o contexto permanente fica com os fatos do mundo;
   - idioma: os campos são escritos no idioma do narrador (inglês para texto puro e
     para os modos com tradução; português no Português direto), e a conversa com o
     jogador é sempre em português.
3. **Catálogo de agora:** modelos disponíveis por backend (de `/api/backends`), se cada
   um é chat ou texto puro, o tamanho quando o nome ou o Ollama informa (2B, 4B, 8B...),
   o preset que o nome sugere (`suggest_preset`, só como ponto de partida), o **guia dos
   presets** (ver "Escolha do preset") e os cenários prontos como exemplos de tom.
4. **Estado da aventura** (só no ajuste): campos atuais, instrução do narrador atual,
   parâmetros, o relatório do painel Contexto (`engine.context_report`: o que o
   narrador recebe e quanto ocupa) e os últimos turnos que couberem no orçamento do
   assistente.
5. **Formato da proposta** e dois exemplos curtos.

### Conversa salva

- **Mudança na etapa 1:** a conversa **não** fica dentro do save. O narrador lê a
  aventura no começo da geração e grava no fim, com a trava presa: no mesmo arquivo, a
  resposta do assistente esperaria a narração terminar ou seria apagada pela gravação do
  narrador. Ela fica em `saves/assistente/<id>.json`, ao lado do save
  (`StorageManager.load_assistant`/`save_assistant`), sem disputar a trava; vai junto na
  exportação JSON (chave `assistant`) e na importação, e vai para a Lixeira junto com a
  aventura. O `payload` das rotas traz `assistant`, e gravar a conversa sobe a revisão
  da aventura (`StorySync.touched`) sem torná-la "a aventura em uso".
- A conversa: `{backend, model, messages: [...], applied: [...]}`.
  Cada mensagem: `id`, `role`, `content` (o texto visível), `proposal` (validada, com os
  valores "antes" de cada campo), `status` (`nova`, `aplicada`, `descartada`,
  `desatualizada`), hora. `applied` guarda, por ajuste, antes e depois de cada campo
  (para o Desfazer). Limite de mensagens guardadas: as 200 últimas. As antigas saem sem
  resumo (decisão de 01/12/2026: o modelo só vê as últimas que cabem e os campos da
  aventura guardam o que foi decidido), e os registros de `applied` delas saem junto.
- Cada resposta do assistente guarda também `raw` (a resposta bruta final), `debug` (as
  correções automáticas, com os erros), `first_raw` (a primeira resposta, quando a
  correção mudou o bloco) e `usage` (tokens enviados e recebidos, número de chamadas, se
  é estimativa e o backend), que a Depuração mostra.
- Na criação, antes de existir aventura: rascunho em
  `saves/assistente/rascunhos/<id>.json` (sobrevive a recarregar a página e aparece no
  celular). Ao clicar Começar com `assistant_draft`, ele vira a conversa da aventura e o
  rascunho some.
- A conversa nunca entra no prompt do narrador; a exportação JSON a leva, a exportação
  em texto não.

### Servidor

- `app/assistant.py`: monta as mensagens (instrução + histórico que couber + a mensagem
  nova), chama `complete_chat` do backend escolhido com streaming, separa e valida a
  proposta, faz a correção automática, grava a conversa.
- Rotas (todas de jogo, liberadas no modo remoto):
  - `POST /api/assistant/drafts` (novo rascunho de criação), `GET /api/assistant/drafts/{id}`,
    `POST /api/assistant/drafts/{id}/messages`;
  - `POST /api/stories/{id}/assistant/messages`;
  - `POST /api/stories/{id}/assistant/apply` (`message_id`, com `expect_*`);
  - `POST /api/stories/{id}/assistant/undo` (`apply_id`);
  - `POST /api/stories/{id}/assistant/discard` (`message_id`);
  - `PUT /api/stories/{id}/assistant/model` (`backend`, `model`);
  - `GET /api/assistant-live` (resposta sendo escrita, como `/api/live`) e
    `POST /api/assistant/stop`.
- **Em paralelo com o narrador:** a resposta do assistente **não** pega a trava de
  geração. Há uma trava própria por aventura (uma resposta do assistente por vez; a
  segunda pergunta recebe "o assistente ainda está respondendo"). Gravar a mensagem e
  **Aplicar** pegam a trava de geração só pelo instante de ler e gravar; com uma
  narração em andamento, Aplicar espera ela terminar (o botão fica "Aplicar quando a
  narração terminar") em vez de mudar o prompt no meio.
- **Proposta desatualizada:** cada proposta guarda o valor "antes" de cada campo.
  Aplicar confere campo a campo; se algum mudou (o jogador editou, outro aparelho
  aplicou), recusa com "o campo X mudou depois da proposta; peça de novo". O Desfazer só
  volta um campo que ainda está com o valor "depois".
- Aplicar e desfazer usam o mesmo caminho das rotas de hoje (`PATCH /api/stories/{id}`
  e `PUT /settings`), refatorado em funções (etapa 0), com tradução e idioma dos campos
  tratados igual.
- Tudo grava pelo `TrackedStorage`: a revisão sobe e os outros aparelhos veem a conversa
  e o ajuste pela sincronização que já existe.

### Escolha do preset

Na criação, o preset é uma **decisão do assistente**, não só o que o nome do modelo
sugere. Ele decide com o que alinhou com o jogador: o modelo narrador e o tamanho dele,
se é de chat ou texto puro, respostas curtas ou longas, ritmo, quanto da história precisa
caber no contexto, idioma (Português direto exige chat), memória da máquina e custo por
API. A proposta traz o preset escolhido e uma frase com o motivo, que aparece no resumo.

- **Guia dos presets** (`PRESET_GUIDE`, junto de `PRESETS` em `app/config.py`): para cada
  preset, uma descrição curta, para que tipo e tamanho de modelo serve, o que ele faz
  (contexto, tamanho da resposta, instrução do narrador, Strict Player Agency,
  continuações) e quando **não** usar. É a mesma fonte para o assistente e para a dica
  embaixo do seletor de preset (Nova aventura e Configurações: "Para … Evite …").
  Ponto de partida, a confirmar na etapa 4:
  - **Qwen 3.5 — Narrativa (16k):** narrador de chat em parágrafo curto (até 150
    tokens), instrução de narrador detalhada, Strict Player Agency em "gerar de novo",
    contexto de 16k. Vai bem com modelos de chat pequenos, **de 2B a 4B** (experiência do
    dono do projeto), não só os Qwen 3.5. Primeira escolha para modelos de chat locais
    pequenos, a menos que o jogador peça respostas longas.
  - **Modelo de chat local:** respostas mais longas (até 250 tokens), contexto de 8k,
    instrução genérica; para modelos de chat maiores ou quando o jogador quer parágrafos
    mais longos.
  - **Wayfarer / LatitudeGames:** modelos de aventura da LatitudeGames.
  - **Modelo de chat por API:** OpenAI, Claude, 9router (prompt limitado a 6000 tokens
    pelo custo).
  - **Classic 2019** (GPT-2 do AI Dungeon) e **Modelo base moderno** (texto puro): sem
    instrução de narrador.
- A **validação** recusa combinações que não funcionam: preset de chat com narrador de
  texto puro (ou `/v1/completions`), Classic 2019 com modelo que não é GPT-2, Português
  direto com preset de texto puro.
- Os parâmetros que o jogador pediu (respostas mais longas, por exemplo) vão por cima do
  preset escolhido, como a criação já aceita desde a etapa 0.
- Durante o jogo o assistente continua sem trocar o preset (decisão acima): se outro
  preset serviria melhor, ele diz qual e por quê, e o jogador troca em Configurações.

### Ollama: dois modelos ao mesmo tempo

Assistente e narrador locais no mesmo Ollama disputam memória: se forem modelos
diferentes, o Ollama pode descarregar um para carregar o outro, e os dois ficam lentos;
sem `OLLAMA_NUM_PARALLEL`, um pedido espera o outro. O plano:

- o seletor do assistente sugere, nesta ordem: o **mesmo modelo do narrador** (se for de
  chat), um modelo por **API**, outro modelo local (com o aviso "dois modelos locais
  diferentes disputam a placa de vídeo; a narração pode ficar mais lenta");
- `keep_alive` e `num_ctx` próprios para o assistente (8192 por padrão no local; com o
  mesmo modelo do narrador, o `num_ctx` do narrador, ver a revisão no fim da etapa 3);
- com uma narração em andamento no Ollama, enquanto o assistente (também no Ollama) não
  escreveu nada, a página mostra "na fila do Ollama…" em vez de "o assistente está
  pensando…".

### Interface

- **Nova aventura:** no topo do formulário, **Manual | Com IA**. Com IA: seletor do
  modelo do assistente (só chat), a conversa (mensagens, caixa de texto, Enviar/Parar) e
  um cartão "Até agora" com o que a última proposta já definiu. Quando chega a proposta
  final, o formulário Manual é preenchido (inclusive o campo novo **Instrução do
  narrador**) com o aviso "Preenchido pelo assistente: revise e clique Começar".
- **Durante o jogo:** vista **Assistente** no painel esquerdo (botão no topo, item no
  Menu do celular), ao lado de Raciocínio. Conversa, seletor do modelo, atalhos
  ("Narrador mais sombrio", "Respostas mais curtas", "Mais diálogos", "Atualizar a
  memória com o que aconteceu") e os cartões de proposta: cada campo com antes/depois
  e o motivo, **Aplicar** e **Descartar**; aplicada, vira **Desfazer ajuste**.
  Aplicar fica travado durante a narração (de qualquer aparelho) e libera sozinho.
- **Celular:** a vista é uma folha de tela cheia como as outras; campos com 16 px;
  cartões de proposta com o antes/depois empilhado.
- Depuração do assistente (no painel e na criação): embaixo de cada resposta, recolhível,
  a resposta bruta, cada correção automática com os erros de validação, a proposta
  recusada e os tokens; embaixo da caixa de texto, "O que o assistente recebe agora"
  (instrução de sistema e mensagens do próximo pedido).
- Assistente por API: a estimativa de tokens por mensagem embaixo do seletor e, embaixo
  de cada resposta, os tokens enviados e recebidos.

## Etapa 0: preparação (concluída)

### O que foi feito (27/11/2026)

- `NewStoryIn` aceita `system_prompt` (até `SYSTEM_PROMPT_MAX` = 8000) e `inference` e
  `generation` opcionais (os mesmos modelos de Configurações), aplicados por cima do
  preset com `apply_settings` antes da abertura; valores inválidos recusam a criação sem
  gravar nada.
- `change_settings(story, patch)` e `edit_story_fields(story, fields, language, canonical)`
  dentro de `create_app`: `PUT /settings` e `PATCH /api/stories/{id}` agora só chamam
  essas funções, que o assistente vai usar na etapa 1. Comportamento das rotas igual.
- Formulário Nova aventura: campo **Instrução do narrador** (`#nm-system-label`), visível
  só com preset de chat, preenchido com a instrução do preset (`syncNarratorPrompt`,
  `presetSystemPrompt`). Só vai para o servidor se o jogador editar
  (`system_prompt_changed`); "Voltar à instrução do preset" desfaz. Assim a instrução
  padrão continua localizada para o Português direto pelo servidor.
- `system_prompt` até 8000 caracteres também em Configurações (`PromptIn` e o
  `maxlength` do formulário).
- Testes: `tests/test_assistant_prep.py` (8); o limite antigo em `test_chat_mode.py`
  passou para 8001. Conferido no navegador: GPT-2 esconde o campo, Qwen 3.5 mostra a
  instrução do preset, a edição sobrevive à troca de preset e chega ao narrador.

### O plano original da etapa 0

- **Instrução do narrador no formulário Nova aventura** (`system_prompt` em `NewStoryIn`,
  campo visível com narrador de chat, preenchido pelo preset escolhido). Útil já no modo
  Manual, e é onde a criação com IA vai escrever.
- Parâmetros opcionais em `NewStoryIn` (os da lista do ajuste).
- Refatorar o que `PATCH /api/stories/{id}` e `PUT /settings` fazem em funções
  (`apply_story_fields`, `apply_settings`) que as rotas e o assistente usam.
- `system_prompt` até 8000 caracteres (rota, formulário de Configurações e validação).
- Testes das rotas com os campos novos.

## Etapa 1: núcleo no servidor (concluída)

### O que foi feito (27/11/2026)

- `app/config.py`: `PRESET_GUIDE` (para que modelo serve, o que faz, quando evitar), com
  o Qwen 3.5 — Narrativa como primeira escolha para chats locais de 2B a 4B.
- `app/assistant.py` (sem servidor nem rede): `split_reply` e `parse_block` (bloco
  `<proposta>`, tolerante a cercas e a raciocínio `<think>`), `validate_creation` (modelo
  instalado, preset existente e compatível, idioma, instrução só com preset de chat,
  parâmetros nos limites, `num_predict` cabendo no contexto do preset) e
  `creation_to_new_story`, `validate_adjustment` (só `ADJUST_FIELDS`, limites de
  `PARAM_LIMITS`, instrução só com narrador de chat, sem mudança vazia), `Catalog` com o
  tamanho do modelo pelo nome (`model_size_b`), `assistant_model_problem` (só chat),
  `history_for_model` (as mensagens que cabem, começando pelo jogador, com o status das
  propostas), `AssistantFeed` (texto ao vivo e Parar) e `run_reply` (pede a resposta,
  confere a proposta e pede correção até 2 vezes).
- `app/assistant_prompts.py`: `build_system_prompt("criacao" | "ajuste", ...)` com papel,
  manual do harness, catálogo, guia dos presets, limites, estado da aventura (campos,
  instrução, parâmetros, ocupação do prompt, turnos que saíram, últimos turnos) e formato.
- `app/storage.py`: conversa e rascunhos ao lado do save (ver "Conversa salva").
- `app/server.py`: rotas do assistente (lista abaixo), `apply_values` usando
  `change_settings`/`edit_story_fields` da etapa 0 (textos no idioma do narrador; o
  Desfazer devolve também o idioma e o original de antes), `adopt_draft` no Começar,
  exportação e importação da conversa, erros `assistant_busy` e `stale_proposal`.
- `app/remote.py`: rotas do assistente na allowlist remota.
- Testes: `tests/test_assistant.py` (22). O teste de classificação de rotas troca também
  `{draft_id}`.

### O plano original da etapa 1

- `app/assistant_prompts.py` (instrução, manual do harness, catálogo, formato) e
  `app/assistant.py` (conversa, chamada com streaming, proposta, validação, correção,
  gravação).
- `PRESET_GUIDE` em `app/config.py` (um item por preset de `PRESETS`; teste que confere
  que nenhum preset fica sem guia) e o tamanho do modelo no catálogo.
- Rotas e feed ao vivo; allowlist remota.
- Testes com `FakeChatBackend` roteirizado: proposta válida; preset incompatível com o
  modelo recusado; o guia dos presets e a regra "Qwen 3.5 Narrativa para chat de 2B a 4B"
  estão na instrução do assistente; JSON quebrado corrigido na
  segunda tentativa; campo proibido e valor fora do limite recusados; desatualizada;
  aplicar e desfazer; narração em andamento; duas aventuras; conversa salva e limitada;
  rascunho que vira conversa da aventura; a instrução do assistente contém o manual e o
  estado atual; nada da conversa entra no prompt do narrador.

## Etapa 2: criação com IA (concluída)

### O que foi feito (27/11/2026)

- `index.html`: no topo de Nova aventura, **Manual | Com IA** (`data-new-mode`). O
  formulário de sempre ficou dentro de `#nm-manual` (com as ações Cancelar/Começar em
  `#nm-manual-actions`); Com IA é a seção `#nm-ai`: seletor do assistente (`#as-model`),
  aviso de dois modelos locais (`#as-model-hint`), conversa (`#as-chat`) com três
  atalhos, resposta ao vivo (`#as-live`), cartão **Até agora** (`#as-card`) com
  **Revisar e começar**, caixa de texto com Enviar/Parar e **Recomeçar a conversa**. No
  formulário, `assistant_draft` e `assistant_params` (ocultos), o aviso
  "Preenchido pelo assistente" (`#nm-from-ai`) e a linha dos parâmetros (`#nm-params`).
- `app.js` (seção "assistente de aventura: criação com IA"): `isChatModelName`,
  `assistantModelOptions` (só modelos de chat, na ordem: o mesmo do narrador, API,
  outros locais), `assistantModelHint`, `setNewMode`, `restoreAssistantDraft` (o id do
  rascunho fica no navegador: a conversa volta depois de recarregar),
  `sendAssistantMessage` (cria o rascunho na primeira mensagem, troca o modelo se mudou,
  mostra a pergunta na hora), `pollAssistantLive` (400 ms), `stopAssistantReply`,
  `fillFormFromProposal` (cenário Personalizado sem recompor, todos os campos, modelo,
  preset, idioma, tradutor, instrução marcada como editada, parâmetros e o rascunho),
  `proposalSummaryRows` (o resumo), `clearAssistantDraft` (depois de Começar ou
  Recomeçar). `newStoryBody` leva `assistant_draft` e os parâmetros.
- `style.css`: seletor Manual | Com IA, balões, cartão (uma coluna em painel estreito).
- Testes: `tests/test_assistant_ui.py` (6).
- Conferido no navegador com um assistente falso que escreve devagar (pergunta e depois
  propõe): seletor sem GPT-2 e com API primeiro (narrador GPT-2); resposta ao vivo com
  "montando a proposta…"; cartão com os 9 itens; formulário preenchido (Qwen 3.5,
  qwen35_narrative, instrução, temperatura 0,85, Personalizado); **Começar** cria a
  aventura com tudo isso e a conversa (4 mensagens) vira a da aventura; em 390×844 a
  conversa fica legível, sem rolagem lateral, campo com 16 px; a conversa volta depois
  de recarregar; Parar grava "(Resposta interrompida.)"; Recomeçar apaga o rascunho.

### Pendências conhecidas da etapa 2

- O rascunho de criação é lembrado por aparelho (o id fica no navegador): começar a
  conversa no PC e continuar no celular não acontece sozinho.
- Nenhuma conversa com modelo de verdade ainda (etapa 4).

### O plano original da etapa 2

- Manual | Com IA no formulário, seletor só com modelos de chat, conversa, "Até agora",
  preenchimento do formulário com a proposta final.
- Testes no Node (funções do `app.js` com DOM falso) e no navegador com backend falso.

## Etapa 3: assistente durante o jogo (concluída)

### O que foi feito (27/11/2026)

- `index.html`: botão **Assistente** no topo (e no Menu do celular) e a vista
  `#assistant-panel` no painel esquerdo: seletor do modelo (`#ap-model`), aviso de dois
  modelos locais, conversa (`#ap-chat`), quatro atalhos (Mais sombrio, Respostas mais
  curtas, Mais diálogos, Atualizar a memória), resposta ao vivo (`#ap-live`) e caixa de
  texto com Enviar/Parar. Sem aventura aberta, só um aviso (`#ap-empty`).
- `app.js` (seção "assistente de aventura: ajustes durante o jogo"):
  - cada proposta vira um cartão (`proposalCard`, `proposalView`): campo, motivo, antes
    e depois (textos em caixas com rolagem, números como "0.7 → 0.9"), **Aplicar** e
    **Descartar**; aplicada, **Desfazer ajuste** enquanto os campos ainda estiverem com o
    valor aplicado (editados à mão depois, o Desfazer some para não apagar a edição);
    proposta feita antes de o campo mudar aparece como desatualizada, sem Aplicar;
  - Aplicar e Desfazer ficam travados durante a narração (desta página ou de outro
    aparelho) e liberam sozinhos: `renderSyncStatus` chama `refreshAssistantLocks`, que
    só redesenha quando a trava, a aventura ou a resposta mudam
    (`assistantPanelSignature`; a sincronização roda a cada 2 s e redesenhar sempre
    engoliria cliques);
  - `sendPanelMessage` (o modelo vai junto na primeira mensagem; troca de modelo pelo
    `PUT .../assistant/model`), `assistantStoryAction` (Aplicar e Desfazer devolvem a
    aventura inteira, aplicada com `applyPayload`), `discardProposal`;
  - o texto ao vivo foi para uma função comum (`assistantLivePoller`), usada pela
    criação (`creationLive`) e pelo painel (`panelLive`, que só mostra o texto na
    aventura em que a pergunta foi feita).
- Sincronização entre aparelhos: `applyPayload` e `applyRemoteStory` guardam a conversa
  (`state.assistantConv`). Gravar a conversa sobe a revisão da aventura; quando a
  aventura buscada é igual à da tela (`applySync` compara), só o painel do assistente é
  atualizado: sem redesenhar a história e sem o aviso "a aventura mudou em outro
  aparelho" a quem está com a Memória aberta. A pergunta já gravada no servidor não
  aparece duas vezes enquanto a resposta chega.
- `style.css`: cartões de proposta, antes/depois, ações; o painel segue as folhas do
  celular.
- Testes: `tests/test_assistant_ui.py` (+4: estados do cartão, valores em palavras,
  redesenho só quando a trava muda, ligações), `test_multi_device.py` (caso "só a
  conversa mudou"; o caso "mudança simples" passou a mudar a aventura de fato) e o menu
  em `test_phone_layout.py`.
- Conferido no navegador com PC (1920×1030) e celular (390×844, porta remota) e um
  assistente falso que propõe memória, temperatura e instrução: a resposta chegou ao
  vivo **com a narração em andamento**; Aplicar travado com aviso e liberado quando a
  narração terminou; Aplicar mudou os três campos e o painel Contexto; o celular viu a
  conversa e o Desfazer; com a Memória aberta no PC, uma mensagem nova do celular não
  gerou aviso; o Desfazer pelo celular voltou os campos no PC (aí, sim, com o aviso da
  Memória) e marcou como desatualizada a proposta feita sobre o valor desfeito;
  Descartar tirou o Aplicar. Servidor sem erros.

### Contexto do assistente no Ollama (revisão antes da etapa 4)

- **Mesmo modelo do narrador, mesmo contexto.** O Ollama recarrega o modelo quando o
  `num_ctx` pedido muda. Com o assistente em 8192 e o Qwen 3.5 Narrativa em 16384, usar
  o mesmo modelo para os dois (a recomendação do plano) causaria uma recarga a cada
  troca. Agora, com o mesmo modelo do narrador da aventura no Ollama, o assistente usa o
  `num_ctx` do narrador (`assistant_inference(backend, num_ctx)`; no mínimo 4096).
- **A instrução sempre cabe.** No Ollama, um prompt maior que o contexto perde o
  começo, que é a instrução do assistente. `history_budget` calcula quanto da conversa
  cabe junto com a instrução e a resposta (3 caracteres por token, margem de 300
  tokens); a pergunta mais nova vai sempre. Medido: instrução de criação ~8 mil
  caracteres (~2,7 mil tokens), de ajuste ~10 mil; com 8192 de contexto, a conversa
  enviada fica em 9 a 11 mil caracteres; com 16384, nos 16 mil de sempre. Campos longos
  no estado da aventura são cortados em 4000 caracteres (`STATE_FIELD_CHARS`).
- Testes em `tests/test_assistant.py` (+2).

### Pendências conhecidas da etapa 3

- Uma resposta do assistente por vez nesta página: perguntando numa aventura e trocando
  para outra, o Enviar espera a primeira terminar.
- O texto ao vivo de uma resposta pedida por outro aparelho não aparece aqui; a resposta
  aparece inteira quando ela é gravada.
- Nenhuma conversa com modelo de verdade ainda (etapa 4).
- Uma aventura com campos muito longos e um assistente local diferente do narrador (8192
  de contexto) ainda pode passar do contexto só com a instrução; aí o Ollama corta o
  começo. Raro; a etapa 4 diz se precisa de mais.

### O plano original da etapa 3

- Vista Assistente, atalhos, cartões de proposta, Aplicar/Descartar/Desfazer, travas
  durante a narração, propostas desatualizadas, sincronização entre aparelhos, folha no
  celular.
- Testes no Node e no navegador com dois aparelhos (como na etapa 2 do modo remoto).

## Etapa 4: qualidade com modelos reais (a fazer)

### Roteiro para o dono do projeto

Rodar pelo código-fonte, no branch `assistente`: `desktop.bat` (ou `start.bat`). As
aventuras de teste ficam na pasta `saves\` do projeto, separadas das do jogo instalado,
e as duas cópias podem ficar abertas juntas. Usar o Qwen 3.5 de 2B ou 4B como
narrador e, de preferência, também como assistente (o mesmo modelo não recarrega).

| # | O que fazer | O que observar |
|---|---|---|
| 1 | Nova aventura → **Com IA** → assistente = o mesmo Qwen do narrador. Pedir uma fantasia sombria. | Quantas perguntas ele faz e se são úteis; se o resumo **Até agora** faz sentido; se a abertura termina num ponto em que o narrador continua; se o preset é o **Qwen 3.5 — Narrativa** e o motivo; se aparece "Não consegui montar uma proposta válida". |
| 2 | **Revisar e começar**, jogar 3 ou 4 turnos. | Se o narrador segue a instrução e o tom combinados. |
| 3 | Painel **Assistente**: "narrador mais sombrio", depois "lembre que perdi a espada", depois "respostas mais curtas". Aplicar cada um e jogar um turno. | Se cada proposta muda só o necessário (instrução, memória, tamanho); se o antes/depois está claro; se o efeito aparece no turno seguinte. |
| 4 | Pedir algo ao assistente **durante** uma narração. | Se a resposta vem em paralelo ou só depois da narração (o Ollama pode atender um pedido por vez: nesse caso aparece "na fila do Ollama…" até a narração acabar); se a narração ficou lenta. |
| 5 | **Desfazer ajuste** num dos ajustes. | Se os campos voltam e o turno seguinte volta ao jeito de antes. |
| 6 | Nova aventura Com IA pedindo para **jogar em português**. | Se ele escolhe Português direto com o Qwen e escreve os campos em português. |
| 7 | (se tiver o GPT-2 `aidungeon`) Nova aventura Com IA pedindo o narrador clássico. | Se ele escolhe o `classic_2019`, escreve tudo em inglês, em prosa curta, sem instrução de narrador. |
| 8 | (opcional) Assistente por API (OpenAI ou Claude). | A diferença de qualidade em relação ao Qwen local. |

A **Depuração** embaixo de cada resposta mostra na hora a resposta bruta, as correções
automáticas e os erros. Para cada problema: o número da linha e o arquivo da conversa,
que guarda tudo isso (`raw`, `first_raw`, `debug`, `usage`):
`saves\assistente\rascunhos\<id>.json` (criação) ou `saves\assistente\<id da aventura>.json`
(durante o jogo). Com eles a instrução do assistente é ajustada, e cada ajuste vira um
teste.

### O plano original da etapa 4

- Sessões curtas, manuais, com o dono do projeto: Qwen 3.5 local como assistente e
  narrador; um modelo por API; GPT-2 como narrador (o assistente tem de escrever prosa
  em inglês e uma abertura que termina no meio da frase).
- Roteiro de conversas: criar fantasia, mistério e uma história em português direto;
  ajustar tom, tamanho, memória e agência no meio de uma partida.
- **Escolha do preset:** com narradores de chat de 2B a 4B (Qwen 3.5 e pelo menos um de
  outra família), o assistente deve propor o Qwen 3.5 — Narrativa; pedindo respostas
  longas ou usando um modelo maior, conferir se a escolha muda e se o motivo faz sentido.
  O guia é corrigido com o que se observar.
- Ajustar a instrução do assistente com o que der errado; cada ajuste vira um teste que
  confere a regra na instrução.

## Etapa 5: revisão e verificação (a fazer)

- Revisão com foco em: proposta que escapa da lista ou dos limites, aplicar no meio da
  narração, corrida entre dois aparelhos aplicando, conversa crescendo sem limite,
  custo de API (mensagens longas), regressões no formulário Manual e em Configurações.
- As limitações conhecidas de "O que falta": fazer, ou aceitar e registrar; cada uma que
  for feita ganha teste. Revisar também o que entrou em 01/12/2026 (Depuração, "O que o
  assistente recebe agora", custo por API, fila do Ollama, guia dos presets).
- Navegador (1920×1030 e 390×844, dois aparelhos) e celular de verdade.

## Etapa 6: README, versão e instalador (concluída)

### O que foi feito (01/12/2026)

- README: notas da 0.8.0 no topo; Assistente na lista do painel esquerdo; linhas **Nova
  aventura** (Manual, Com IA, Instrução do narrador, guia do preset) e **Assistente** na
  tabela de controles; seção "Assistente de aventura" (criar com IA, ajustar durante o
  jogo, em paralelo com a narração, que modelo usar, assistente por API, Depuração, o
  Qwen 3.5 — Narrativa para chats de 2B a 4B); conversas do assistente na tabela do app
  instalado; os testes do assistente; três limitações (testado com modelos simulados,
  rascunho por aparelho e uma resposta por página, estimativa de tokens por caracteres).
- `app/__init__.py`: `0.8.0`.
- `build.bat`: testes (533), PyInstaller e Inno Setup sem erro;
  `dist\installer\AIDungeonClassic-Setup-0.8.0.exe` (65,8 MB) e o `.sha256` dele, no mesmo
  formato das versões anteriores. Sem Ollama instalado nesta máquina, o build usou a cópia
  de `build\ollama`.
- Programa congelado (`dist\AI Dungeon Classic`) conferido sem instalar, com pastas
  temporárias e `AIDC_REMOTE_HOST=127.0.0.1`: versão 0.8.0, os 6 presets com o guia, os
  modelos do Ollama, a prévia do assistente (`/api/assistant/preview`), modo remoto com QR
  code, pareamento, `/api/assistant-live` liberado e `/api/providers` recusado (403) pela
  porta remota.
- Instalado por cima da 0.7.1 nesta máquina (silencioso; `%APPDATA%` intacto): abre na
  0.8.0, com o Ollama e o modo remoto de volta na porta 8765.

### Publicação (01/12/2026, a pedido do dono do projeto)

- `assistente` juntado no `main` (avanço direto, sem commit de merge), tag `v0.8.0`, push
  do `main`, do branch e da tag.
- Release "AI Dungeon Classic 0.8.0" (Latest) com `AIDungeonClassic-Setup-0.8.0.exe` e o
  `.sha256`, notas no formato da 0.7.1 (Novidades, Instalação, Validação), dizendo que
  ainda não houve rodada com modelos reais (etapa 4).

### O plano original da etapa 6

- README: seção "Assistente de aventura" (criação, ajustes, modelos aceitos, o que ele
  pode mudar, o aviso dos dois modelos locais, custo por API), linha na tabela de
  controles, notas da 0.8.0.
- `app/__init__.py` em `0.8.0`, `build.bat`, conferir o programa gerado.
- Publicar só quando o dono do projeto pedir.

## Riscos e pontos em aberto

- **Modelos pequenos** podem fazer perguntas demais, propor campos fracos ou quebrar o
  JSON: a correção automática e o formulário revisável seguram o pior; a etapa 4 mede o
  quanto.
- **Custo por API:** cada mensagem do assistente manda a instrução (com o manual) e o
  estado da aventura. A estimativa de tokens por mensagem fica embaixo do seletor quando
  o backend é pago, e cada resposta mostra os tokens enviados e recebidos.
- **Idioma dos campos** com tradução ligada: o assistente escreve no idioma do narrador;
  a rota de aplicar usa a mesma tradução e marcação de idioma do `PATCH` de hoje.
- **Narrador de texto puro:** não há instrução de sistema; o ajuste de "postura" vira
  mudança no contexto permanente e na memória, e o assistente precisa dizer isso.
