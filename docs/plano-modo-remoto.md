# Plano: modo remoto pela rede local (versão 0.7.0)

Este arquivo guarda o plano inteiro do modo remoto e o ponto em que o trabalho parou,
para continuar em qualquer máquina, com ou sem o Claude. Atualize a seção
"Estado atual" sempre que uma etapa terminar.

## O que é o modo remoto

Com o harness rodando no PC, o jogador liga **Modo remoto** e qualquer aparelho na
mesma rede (celular em modo retrato, tablet, outro PC) abre um link ou lê um QR
code e continua a mesma aventura no navegador. Não precisa de internet nem de app
de celular: o próprio harness serve a página para a rede local.

A decisão (tomada em 27/11/2026) foi **não** fazer um app de celular do zero: a
página web já é a interface, então bastam quatro partes:

1. **Rede:** um segundo servidor, opcional, escutando na rede local (porta fixa).
2. **Segurança:** pareamento por token no link/QR, rotas de administração só no PC.
3. **Sincronização:** vários aparelhos na mesma aventura sem perder nada.
4. **Layout de celular:** a página usável em 360–430 px de largura, com toque e teclado virtual.

## Estado atual (27/11/2026)

| Etapa | Situação |
|---|---|
| 1. Rede, pareamento e segurança | **Concluída e testada** |
| 2. Sincronização entre aparelhos | **Concluída e conferida no navegador** |
| 3. Layout de celular | **Concluída e conferida no navegador** (falta celular de verdade, etapa 5) |
| 4. Revisão e correções | **Concluída** (revisão enxuta, depois da 5) |
| 5. Verificação no navegador e num celular de verdade | **Concluída** (navegador e celular de verdade; feita antes da 4) |
| 6. README, versão 0.7.0 e instalador | **Concluída e publicada** (release v0.7.0) |

Suíte de testes no fim da etapa 6: **466 passed** (`node --check web/app.js` sem erro).
Numa máquina nova, rode `setup.bat` (ou `pip install -r requirements.txt`) antes: sem o
`segno`, dois testes do QR code falham.
A versão em `app/__init__.py` é `0.7.0`; o README tem a seção "Modo remoto".

O modo remoto foi publicado na **0.7.0** (27/11/2026): `main`, `modo-remoto` e a tag `v0.7.0`
apontam para o mesmo commit, e a release no GitHub tem o instalador e o `.sha256`.

## Como continuar em outra máquina

Precisa de Windows, Python 3.10+, Node.js (alguns testes rodam funções do `app.js`
no Node; sem ele esses testes são pulados) e, para jogar, o Ollama.

```powershell
git clone https://github.com/T0ug/AI-Dungeon-Classic.git
cd AI-Dungeon-Classic
git checkout modo-remoto
.\setup.bat
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

Para continuar com o Claude Code, abra a pasta do projeto e peça, por exemplo:

> Leia `docs/plano-modo-remoto.md` e continue o plano a partir da etapa 2
> (conferir o que falta), depois a etapa 3. Siga as regras da seção "Regras do
> projeto" e rode a suíte de testes no fim de cada etapa.

Ao terminar cada etapa, atualize a tabela "Estado atual" e faça commit no branch.

## Regras do projeto

Valem para qualquer etapa:

- Todo texto da interface e todo comentário de código em **português do Brasil**, no
  estilo do que já existe (comentários explicam o *porquê*). Sem emojis.
- JavaScript puro, sem framework, sem build e sem CDN: tudo funciona offline.
  Python: só biblioteca padrão e o que está em `requirements.txt` (fastapi, uvicorn,
  httpx, segno para o QR code etc.).
- Os testes existentes continuam passando e cada etapa traz testes novos. Antes de
  encerrar: `.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider` e
  `node --check web\app.js`.
- Vários testes (`tests/test_direct_portuguese_ui.py`, `tests/test_reasoning_panel.py`,
  `tests/test_multi_device.py` e outros) **extraem funções do `web/app.js` pelo nome**
  e rodam no Node com stubs. Mudou uma dessas funções: mantenha-a autossuficiente ou
  atualize o stub do teste.
- **Nunca** abrir um socket em `0.0.0.0` ou num IP da rede durante o desenvolvimento
  ou nos testes: o Windows mostra o aviso do Firewall na tela. Nos testes, usar
  `TestClient(app, base_url="http://192.168.0.10:8765")` com o controlador em
  `NullListener` (ver etapa 1) ou abrir só em `127.0.0.1`
  (`AIDC_REMOTE_HOST=127.0.0.1`). A fixture `never_listen_on_the_network` em
  `tests/conftest.py` impede isso na suíte.
- Não usar o Ollama de verdade para gerar texto em testes longos: o dono do projeto
  costuma estar jogando na mesma máquina e o Ollama é compartilhado. Os testes usam
  `FakeBackend`, `FakeChatBackend` e `WordTokenizer` (`tests/conftest.py`).
- No PowerShell, aspas tipográficas (‘ ’ “ ”) também delimitam strings: para editar
  JS ou textos com elas, use um editor ou a ferramenta de edição, não scripts de
  substituição em PowerShell. Arquivos em UTF-8 sem BOM, com LF.
- Testes que travam de propósito: `test_every_route_of_the_app_is_either_allowed_or_pc_only`
  (`tests/test_remote_mode.py`) falha se uma rota nova não estiver classificada na
  allowlist remota (`_REMOTE_ROUTES` em `app/remote.py`) ou em `LOCAL_ONLY` do teste;
  `test_page_has_the_remote_view_wired_into_the_right_panel` exige **um único**
  `.innerHTML` no `app.js` (o do QR code).

## Etapa 1: rede, pareamento e segurança (concluída)

### O que foi feito

- **`app/remote.py`** (novo): `RemoteController` sobe um **segundo** `uvicorn.Server`
  para o mesmo app FastAPI numa thread, em `0.0.0.0` (ou `AIDC_REMOTE_HOST`), na porta
  8765 (ou `AIDC_REMOTE_PORT`, ou a salva em `remote.json`; ocupada, cai numa livre e
  avisa em `note`). O servidor local em 127.0.0.1 e a janela do desktop não mudam.
  Liga e desliga sem reiniciar o app.
- Token de pareamento `secrets.token_urlsafe(32)` salvo com `{token, port, enabled}` em
  `<pasta de dados>/remote.json`. "Desconectar aparelhos" troca o token.
- Descoberta do IP da rede só com a biblioteca padrão (truque do UDP para
  10.255.255.255 e `getaddrinfo`), filtrando IPs privados.
- QR code em SVG gerado pelo `segno`.
- **`RemoteGuard`**, middleware ASGI registrado logo após criar o app. Decide
  "remoto" pela **porta do listener** (`scope["server"][1]`), nunca pelo IP de quem pede.
  Pela porta remota:
  - Host precisa ser um IP da rede com a porta remota (senão 400). Origin, em
    métodos que alteram algo, precisa bater com o Host (senão 403).
  - `GET /pair?k=<token>` confere com `hmac.compare_digest`, grava o cookie
    `aidc_remote` (HttpOnly, SameSite=Strict, 30 dias) e redireciona 303 para `/`.
    Token errado: página 403 em português.
  - Sem cookie: 401 JSON `{"kind": "pairing"}` em `/api/*`, página explicativa no resto.
  - Com cookie: **allowlist** (nega tudo o que não estiver listado). Rotas de
    administração (provedores e chaves de API, baixar e apagar modelos, tradutores,
    ligar o Ollama, `/api/remote`) dão 403 "Esta função está disponível só no PC."
  - Corpo acima de 1 MB (20 MB na importação) dá 413; `Transfer-Encoding` dá 411.
  - Pelo 127.0.0.1: o Host precisa ser loopback e o Origin, se vier, também.
- `/docs`, `/redoc` e `/openapi.json` desligados.
- Rotas novas: `GET/POST /api/remote` (só no PC), `GET /api/remote-client`, e
  `"remote_client"` em `GET /api/status`.
- **Brecha de chave de API corrigida** (`app/providers.py`): trocar o endereço de um
  provedor sem mandar a chave junto apaga a chave salva; com chave em variável de
  ambiente a troca é recusada.
- `desktop.py` e `run.py` criam o controlador, ligam o modo remoto se ele estava
  ligado e desligam ao sair.
- Interface no PC: botão **Remoto** no topo (fica com a cor de destaque quando ligado),
  painel à direita com a chave liga/desliga, links com "Copiar", QR code,
  "Desconectar aparelhos" e ajuda (mesma rede Wi-Fi, Firewall na primeira vez, rede
  marcada como Privada, sem criptografia). No aparelho remoto, `body.remote-client`
  esconde tudo com a classe `.pc-only`.
- `segno` em `requirements.txt` e em `hiddenimports` de `packaging/aidungeon.spec`.
- Testes: `tests/test_remote_mode.py` (45 testes).

### Referência rápida (para as próximas etapas)

- `RemoteController(path, host=None, port=None, addresses=None, starter=None, reserved_ports=())`:
  `attach(app)`, `start()`, `start_if_enabled()`, `stop()`, `set_enabled(bool)`,
  `rotate()`, `status()`, `is_remote(scope)`.
- Simular o aparelho remoto num teste: `RemoteController(path, host="0.0.0.0", port=8765,
  addresses=["192.168.0.10"], starter=NullListener)`, `create_app(..., remote=controller)`,
  `controller.set_enabled(True)` e `TestClient(app, base_url="http://192.168.0.10:8765")`.
- Erros JSON da guarda: `kind` = `pairing` (401), `local_only` (403), `host` (400),
  `origin` (403), `too_large` (413), `length_required` (411), `invalid` (400).
- JS: `state.remoteClient`, `state.remote`, `detectRemoteClient()`, `refreshRemote()`,
  `renderRemote(st)`, `changeRemote(body)`, `rotateRemote()`; `api()` recarrega a
  página ao receber 401 `pairing`.

### Pendências conhecidas da etapa 1

- Nada foi testado em `0.0.0.0` nem num celular de verdade (fica para a etapa 5): o
  aviso do Firewall, o acesso pela rede e a leitura do QR pela câmera.
- `log_level="warning"` do segundo servidor vale para o processo todo: depois que o
  modo remoto sobe, o log de acessos do servidor local também some do `app.log`.
  Aceito de propósito (mantém o link com o token fora do log).
- Desligar o modo remoto no meio de uma geração pedida pelo celular leva ~3 s; a
  geração termina e é salva, mas aquele pedido recebe 500 e o uvicorn registra um
  `CancelledError`.
- Pela porta remota, Host por nome (`nome-do-pc.local`) dá 400: só IPs privados
  descobertos são aceitos. Com VPN ou adaptadores virtuais, o primeiro IP (o do QR)
  pode não ser o do Wi-Fi; todos aparecem como links.
- O token fica em texto puro em `remote.json` (as chaves de API usam DPAPI).
- Duas instâncias do jogo dividem o mesmo `remote.json`.
- `SameSite=Strict` + redirect: se o link for aberto a partir de outro app, o
  navegador pode não mandar o cookie no redirect; a página "não conectado" tem um
  "Tente de novo". Não conferido em navegadores de celular.

## Etapa 2: sincronização entre aparelhos (concluída)

O PC e o celular podem estar com a mesma aventura aberta. Antes, um turno feito no
aparelho A só aparecia no B recarregando; o B levava um 409 seco se enviasse
enquanto o A gerava; o B não conseguia parar a geração do A; e Desfazer, Tentar de
novo ou Editar de um aparelho desatualizado podiam destruir turnos do outro.

### O que foi pedido, e o que existe no código

Servidor:

1. **Contador de revisão por aventura**, em memória, que sobe a cada gravação (geração,
   tradução, tradução de trecho) e na remoção. Existe: a classe de sincronização em
   `app/server.py` (`saved()`, `rev`, e também `seq`, que conta gravações de todas as
   aventuras).
2. **`GET /api/sync?story=<id>&rev=<n>`**, barato (sem ler arquivo, sem trava):
   `{rev, busy, busy_story_id, live_version, translate_version, latest, seq, latest_seq}`,
   ou `{unchanged: true, rev}` quando nada mudou. `busy_story_id` é marcado assim que a
   trava é pega, inclusive enquanto a entrada em português é traduzida antes da
   geração. Está na allowlist remota. Existe.
3. **Concorrência otimista**: `undo`, `retry`, `PUT turns/{tid}` (inclusive com
   `discard_after`) e `PUT turns/{tid}/version` aceitam `expect_turns` e `expect_last`;
   se não baterem, 409 `{"kind": "stale", "error": "A aventura mudou em outro aparelho. ..."}`
   e nada muda. São opcionais. O formulário de Configurações manda só o que mudou
   (`settingsDiff` no `app.js`). Existe.
4. **Gravação mais robusta no Windows** (`app/storage.py`): `_when_free` repete
   `os.replace` e as leituras quando dão `PermissionError` (arquivo aberto por outra
   leitura naquele instante). Existe.

Página (`web/app.js`):

5. **Consulta a cada 2 s** com a aba visível (pausa escondida; consulta na hora ao voltar,
   em `focus` e em `online`), sem duas consultas ao mesmo tempo (`scheduleSync`,
   `syncTick`, `syncNow`; 700 ms enquanto outro aparelho gera). Existe.
6. **Aplicação leve** quando a revisão muda: atualiza história, barra rápida e contexto
   sem resetar o formulário de Configurações em edição, sem apagar o relatório e sem
   rolar a tela se o leitor não estava no fim. Memória ou Editar abertos ficam como
   estão, com o aviso "A aventura mudou em outro aparelho" (`.form-stale`). Existe;
   conferir os casos.
7. **Outro aparelho gerando** (`state.remoteBusy`, `setRemoteBusy`): trava os mesmos
   controles que `setBusy`, mostra Parar (POST `/api/stop`, global), mostra a narração
   do outro aparelho ao vivo e o raciocínio no painel, e o status "Outro aparelho está
   gerando…". No fim, espera a trava livre **e** a revisão subir antes de buscar a
   aventura. Existe.
8. Enviar durante a geração do outro aparelho não perde o texto digitado e mostra um
   aviso; 409 `stale` dispara nova sincronização e mostra a mensagem. Existe.
9. Desfazer, Tentar de novo, Editar e a troca de versão mandam `expect_turns`/`expect_last`. Existe.
10. **Celular dormindo ou rede caindo**: erro de rede (status 0) ou volta do segundo
    plano no meio de uma geração não deixam erro nem `state.busy` preso; a página
    consulta `/api/sync` até a trava soltar e busca a aventura (`state.recovery`). Existe;
    conferir.
11. Aviso "Outra aventura está em uso em outro aparelho: <título>" com botão para
    abrir (sem trocar sozinho), quando outra aventura foi gravada depois que esta foi
    aberta aqui. **Era o que o agente estava ajustando quando parou** (lógica com
    `seq`/`latest_seq`/`state.syncSeqBase`); os testes dele passavam depois dos ajustes.

Testes: `tests/test_multi_device.py`.

### Conferência (27/11/2026)

Diff do servidor (`StorySync`, `TrackedStorage`, `check_expected`, `/api/sync`,
`_when_free`) e da página (`syncNow`, `applySync`, `applyRemoteStory`,
`checkOtherStory`, recuperação) lido por inteiro. No navegador, com duas abas (PC em
`localhost:8798`, aparelho remoto pareado em `127.0.0.1:8799` com
`AIDC_REMOTE_HOST=127.0.0.1`) e um backend falso que narra devagar:

- Turno feito no PC: a aba remota trava os controles, mostra "Outro aparelho está
  gerando…", Parar no lugar de Enviar, a narração ao vivo e, no fim, o turno novo.
- Parar na aba remota interrompe a geração pedida pelo PC; fica o trecho já narrado.
- Desfazer numa aba desatualizada: 409 "A aventura mudou em outro aparelho" e nenhum
  turno apagado no servidor.
- Aventura criada pelo outro aparelho: aviso "Outra aventura está em uso em outro
  aparelho: <título>" com o botão de abrir (item 11).
- Pedido de jogada perdido no caminho (fetch rejeitado com o pedido já enviado): status
  "A conexão com o jogo caiu. Reconectando…", a página espera a trava soltar, busca a
  aventura, limpa a caixa (era a ação digitada ali) e avisa que a jogada foi concluída.
- Memória aberta enquanto o outro aparelho joga: o texto digitado fica, aparece o aviso
  `.form-stale` e o aviso geral.
- Console sem erros além do 409 esperado.

### Pendências conhecidas da etapa 2

- Durante a recuperação de um pedido perdido, a página não mostra a narração ao vivo
  da própria jogada (só "Reconectando…"); o texto aparece quando a trava solta.
- Se o outro aparelho fizer duas gerações seguidas sem intervalo, esta página só busca
  a aventura quando a trava fica livre numa consulta (aceito: o resultado final é o mesmo).

## Etapa 3: layout de celular em modo retrato (concluída)

### O que foi feito (27/11/2026)

- **Meta tags e ícone**: viewport com `viewport-fit=cover` e
  `interactive-widget=resizes-content` (sem `maximum-scale`), `theme-color`, tags do
  iOS, `web/manifest.json` (servido em `/static`) e a rota nova `GET /icon.png`
  (`assets/icon.png`, 256 px), incluída na allowlist remota. Sem service worker.
- **Altura e teclado**: `syncAppHeight()` põe a altura do `visualViewport` em `--app-h`
  (`body { height: var(--app-h, 100dvh) }` só no celular/toque) e mantém no fim quem
  estava no fim. Áreas seguras (`env(safe-area-inset-*)`) no topo, na caixa de texto,
  nos painéis e nas folhas.
- **Topo até 560 px**: uma linha com o título (o nome do jogo some quando há aventura),
  o ponto de status (tocar mostra a mensagem) e o botão **Menu** (`#btn-menu`). O menu
  (`#menu-sheet`) só clica nos botões do topo, que continuam no DOM; Remoto tem
  `pc-only`. A folha **Opções** (`#options-sheet`) recebe, no celular, os controles de
  verdade (Raw baseline, Texto original, Rolagem automática e a barra rápida) por
  `placeComposerOptions()`, que os devolve ao lugar numa tela larga.
- **Painéis**: folhas de tela cheia até 560 px. `showView` fecha a camada do outro lado
  sempre que `narrowScreen` vale (corrige o painel escondido até 1100 px). No toque,
  `syncLayerHistory()` (chamado por um `MutationObserver` nas camadas) mantém **uma**
  entrada no histórico enquanto há camada aberta, e `onPopState()` fecha tudo no gesto
  de voltar; fechar pelo × tira a entrada que sobrou.
- **Caixa de texto**: Do/Say/Story e as ações do turno numa linha (no celular, símbolos
  » ↻ ↶ ✎ com `aria-label`; a folha Opções tem a legenda), campo e Enviar na outra.
  Com o campo focado (`.composer.typing`), a linha das ações some. Campo até 6rem.
- **Rolagem**: "grudar no fim" (`renderLiveStory`, `applyPayload` e `applyRemoteStory`
  só rolam se o leitor estava a 80 px do fim); senão aparece a pílula **novo texto ↓**
  (`#new-text`, `noteNewText()`). Com a Rolagem automática desligada, nada rola nem
  aparece.
- **Campos** com 16 px em `(max-width: 560px), (pointer: coarse)`.
- **Toque** (`pointer: coarse`): alvos de 44 px, `:active` visível, sem o realce do
  navegador; o seletor de versão vira uma linha própria com setas de 44 px.
- **Hover**: todo `:hover` está dentro de `@media (hover: hover)`; sem hover, o modo de
  edição mostra o contorno tracejado fixo.
- **Balão de tradução**: folha presa embaixo no celular; fecha ao arrastar a história
  (`touchmove`). No modo traduzido, tocar num parágrafo mostra o original em inglês
  (`openOriginalBubble`, `data-original`), e o balão sobrevive a um redesenho.
- **Foco**: todo foco dado pelo código passa por `autoFocus()`, que não faz nada no
  toque. `enterkeyhint="send"` (`"enter"` no modo Story). No toque, Enter com o campo
  vazio não manda Continuar, e no modo Story quebra a linha.
- **Avisos**: `#notice-text` + × (só no celular), no máximo três linhas (tocar mostra o
  resto); os informativos somem em 6 s no celular, alertas e erros ficam.
- Testes: `tests/test_phone_layout.py` (13); stubs atualizados em
  `test_direct_portuguese_ui.py` (`autoFocus`) e `test_multi_device.py` (`noteNewText`).

### Conferência no navegador (27/11/2026)

- 1920×1030, mouse: posição e tamanho de **todos** os elementos com id iguais aos do
  commit anterior (comparação medida, versão antiga servida no lugar da nova).
- 900×800, mouse: Contexto e depois Raciocínio deixam só um painel aberto; nenhuma
  entrada no histórico; opções no lugar de sempre; aviso informativo não some.
- 390×844, toque emulado, pela porta remota: largura sem rolagem lateral, topo numa
  linha, ações com 44 px, Menu e Opções, Memória e Nova aventura em tela cheia sem
  subir o teclado, voltar fecha a folha (uma entrada só), × tira a entrada, pílula
  "novo texto" durante a geração do PC sem puxar a tela, balão de tradução embaixo,
  original no modo traduzido, Enter vazio não envia, Enter com texto envia e o teclado
  não volta a subir, aviso informativo some e erro fica até o ×.

### Pendências conhecidas da etapa 3

- Nada foi visto num celular de verdade (etapa 5): teclado do iOS com `--app-h`, áreas
  seguras com notch, câmera lendo o QR, gesto de voltar do Android.
- A emulação do painel de testes não dispara `resize` nem `change` das media queries ao
  trocar o tamanho; `placeComposerOptions` foi conferida chamando direto. Num navegador
  de verdade, girar a tela dispara o `change`.
- Os símbolos » ↻ ↶ ✎ dependem da fonte do sistema (há em Android e iOS); se algum
  aparecer como quadrado num aparelho, trocar por texto curto.
- O seletor do tradutor no balão não tem o estilo escuro dos outros (já era assim).

### O plano original da etapa 3

A página é aberta em celulares (360–430 px de largura, toque, teclado virtual) pelo
modo remoto. Problemas de hoje: a barra do topo quebra em 4–5 linhas; a história fica
com ~250–350 px; os painéis laterais são camadas sem fundo escurecido e dois podem
abrir ao mesmo tempo (o da direita esconde o da esquerda: bug real até 1100 px); o
iOS dá zoom em todo campo (fonte < 16 px); o teclado cobre a caixa de texto; os alvos
de toque têm ~29 px (as setas de versão, ~18 px, coladas em texto clicável); várias
coisas só existem no hover (dicas `title`, marca do modo de edição, o original em
inglês no modo traduzido); a rolagem automática puxa a história para baixo a cada
350 ms durante a geração, e não dá para ler; o balão de tradução abre no ponto do
toque como um popover de mouse.

**O desktop (tela larga, mouse) tem que ficar exatamente como está.** A camada de
celular fica atrás de media queries: `@media (max-width: 560px)` para o layout e
`(pointer: coarse)` para o tamanho de toque, com **uma** constante `matchMedia` por
consulta no `app.js` (já existe `narrowScreen` para 1100 px; criar, por exemplo,
`phoneScreen` e `coarsePointer`) para o JS e o CSS não se desencontrarem.

O que fazer:

1. **Meta tags** no `index.html`: `content="width=device-width, initial-scale=1,
   viewport-fit=cover, interactive-widget=resizes-content"` (nunca `maximum-scale`),
   `<meta name="theme-color" content="#0d0e0b">`, `apple-mobile-web-app-capable` e
   `status-bar-style`, um `apple-touch-icon` e um manifest pequeno servido em
   `/static` (nome "AI Dungeon Classic", `display: standalone`; o ícone de `assets` já
   é servido em `/favicon.ico`; se precisar de rota para PNG, criar no `server.py` e
   incluir na allowlist remota). Sem service worker (a rede local é HTTP puro).
2. **Altura e teclado**: `body` com `100dvh` e `100%` de reserva; um listener de
   `visualViewport` `resize` que define `--app-h` (no iOS o teclado não redimensiona o
   layout), e `height: var(--app-h, 100dvh)`. Áreas seguras: `env(safe-area-inset-*)`
   na barra do topo, na caixa de texto e no fim das folhas.
3. **Barra do topo até 560 px**: uma linha com o nome curto ou o título da aventura
   (com reticências), o ponto de status como botão que mostra a mensagem ao tocar
   (hoje é só `title`) e um botão **Menu**. O menu é uma folha com Nova aventura,
   Carregar, Memória, Raciocínio, Contexto, Modelos, Depuração (e Remoto, se não for
   aparelho remoto), reaproveitando `toggleView` e as funções `open*Dialog`. Os botões
   atuais ficam no DOM para o desktop e somem no celular.
4. **Painéis até 560 px**: folhas de tela cheia com cabeçalho fixo e botão de fechar de
   44 px. **Uma folha por vez** sempre que `narrowScreen` valer (no `showView`, fechar a
   camada do outro lado): isso também corrige o bug do painel esquerdo escondido até
   1100 px. `overscroll-behavior: contain`, e `history.pushState` ao abrir + `popstate`
   fechando, para o gesto de voltar do Android fechar o painel em vez de sair da página.
5. **Caixa de texto até 560 px**: linha 1 com Do/Say/Story (controle segmentado) e
   Continuar / Tentar de novo / Desfazer / Editar compactos (rótulos curtos, cada um
   com pelo menos 44 px de altura em toque); linha 2 com o campo e Enviar/Parar.
   A barra rápida (Modelo, Idioma) e as opções que hoje somem abaixo de 560 px (Raw
   baseline, Texto original, Rolagem automática) vão para uma folha **Opções** no menu,
   em vez de `display: none`. Com o campo focado, esconder a linha secundária para o
   teclado deixar espaço para a história; altura máxima do campo ~6rem.
6. **Rolagem automática**: trocar "sempre puxar para o fim" por "grudar no fim": seguir
   o texto ao vivo só se o leitor estava a ~80 px do fim; senão, mostrar uma pílula
   "novo texto" acima da caixa que pula para o fim. No desktop, só se o significado da
   caixa de seleção continuar (ligada = grudar no fim; desligada = nunca rolar).
7. **Campos**: em `(max-width: 560px), (pointer: coarse)`, todo `input`, `select` e
   `textarea` com `font-size: 16px` (campo principal, seletores da barra rápida,
   configurações, diálogos, grade de cenários, caixa de modelos, `#rs-budget`,
   `#rs-view`, `#tr-bubble-translator`), para o iOS não dar zoom ao focar.
8. **Alvos de toque** em `(pointer: coarse)`: botões, `.button-link`, `.small-btn`,
   `.tab`, `.icon`, `.panel-close` com mínimo de 44 px de altura/largura; o seletor de
   versão (‹ i/n ›) vira uma linha própria abaixo do parágrafo com setas de 44 px;
   áreas maiores para caixas de seleção/rádios e para o Apagar da lista de aventuras.
9. **Hover**: regras `:hover` dentro de `@media (hover: hover)`; no modo de edição em
   toque, contorno tracejado fixo em `[data-turn]`/`[data-edit]`;
   `-webkit-tap-highlight-color: transparent` com estados `:active` visíveis.
10. **Balão de tradução no celular**: folha inferior (fixa, largura total, acima da área
    segura) em vez das coordenadas do toque; fechar ao rolar o `#main`, além do
    `wheel`; no modo traduzido (`renderTranslated`), tocar num parágrafo oferece "Ver
    original" nessa folha (hoje o original em inglês só aparece no `title`).
11. **Foco**: proteger as chamadas `input.focus()` feitas pelo código (depois de cada
    geração, ao trocar de modo, ao abrir Editar/Memória) com `!coarsePointer`, para o
    teclado não subir por cima da narração; `enterkeyhint="send"` no `#input`; em toque,
    Enter com o campo **vazio** não manda Continuar (precisa do botão), e no modo Story o
    Enter quebra linha (teclado de celular não tem Shift+Enter).
12. **Avisos no celular**: com botão de fechar (×), no máximo 2–3 linhas; avisos
    informativos somem sozinhos depois de alguns segundos; erros ficam até fechar.
13. **Aparelho remoto**: com `remote_client`, o menu não mostra Remoto e as telas de
    administração escondidas na etapa 1 continuam escondidas.

`window.confirm` pode continuar (funciona no celular). Nada novo pode depender de hover.
Não quebrar as funções que os testes extraem pelo nome.

Conferir: `node --check`, a suíte inteira, e no navegador em 390×844 e em 1920×1030
(etapa 5).

## Etapa 4: revisão e correções (concluída)

Feita depois da etapa 5 e em versão **enxuta**, por escolha do dono do projeto: uma
revisão só (sem a rodada de revisores e verificadores em paralelo), com prioridade para
a segurança, mais as quatro observações da verificação.

### O que a revisão conferiu (27/11/2026)

- **Segurança da guarda**: decisão pela porta de entrada; allowlist que nega o resto;
  Host só com IP da rede (barra DNS rebinding); cookie `SameSite=Strict` mais a
  conferência do Origin (barram CSRF de um site aberto no celular); token comparado
  com `hmac.compare_digest`; limites de corpo; `/docs` desligado; uvicorn em
  `warning` (o link com o token não vai para o log); `Referrer-Policy: no-referrer` no
  pareamento. Sondado com o TestClient pela porta remota: `..` codificado de vários
  jeitos (`%2f`, `%2e%2e`, `%5c`, barra invertida), `/STATIC`, `/api/Remote`,
  `/api/remote/`, OPTIONS, Origin forjado e `null`, Host forjado: tudo recusado (404 do
  StaticFiles, 403 `local_only`, 403 `origin` ou 400 `host`). Nada a corrigir.
- **Corridas**: traduções seguram a trava só para ler e gravar e anotam a revisão certa;
  aventura apagada no meio dá 404 tratado; contagens partem do horário de abertura.
  Nada a corrigir.
- **Regressões**: `desktop.py` reserva a porta local aleatória e religa o modo remoto em
  paralelo; o `.spec` leva o `segno` e as pastas `web/` (com `manifest.json`) e
  `assets/` (com `icon.png`) inteiras. O app congelado só é conferido na etapa 6.

### Correções (as quatro observações da etapa 5)

1. **Parar de outro aparelho**: o relatório da geração tem `cancelled`
   (`GenerationReport`); a página que pediu a jogada, se não foi ela que apertou Parar,
   avisa "A geração foi interrompida em outro aparelho: ficou o trecho já narrado." (ou
   "... Nada foi salvo neste turno.").
2. **Status depois da volta**: `refreshStatus` e `syncNow` marcam `state.serverDown`;
   a primeira sincronização que responde confere o status na hora (1,4 s no navegador,
   antes até 30 s).
3. **Mensagem no aparelho remoto**: "O PC não respondeu. Confira se o jogo continua
   aberto lá, com o modo remoto ligado, e se este aparelho está no mesmo Wi-Fi." (no
   PC continua a mensagem de antes).
4. **Consultas sem servidor**: com o pedido dado por perdido, `pollLive` não consulta
   (2 consultas durante a queda no navegador, antes umas 20); a sincronização percebe
   a volta.

Testes novos em `test_multi_device.py` e `test_translategemma_and_stop.py`; conferido
no navegador com os dois aparelhos.

### Riscos aceitos (anotados, sem mudança)

- O Parar é global: um Parar que chegue logo depois de uma geração terminar e outra
  começar para a nova (janela menor que 1 s; o jogador queria parar mesmo).
- O token fica em texto puro no `remote.json` (quem lê a pasta de dados do usuário já
  tem acesso ao jogo); o link de pareamento pode ficar no histórico do navegador do
  celular até o próximo "Desconectar aparelhos".
- Um aparelho pareado pode mudar as configurações da aventura (modelo, num_ctx etc.) e
  assim pesar no PC: é de propósito, aparelho pareado é da casa.

### O plano original da etapa 4


Mesmo método das versões anteriores: um revisor por área procura problemas no diff
das etapas 1–3, cada achado passa por um verificador cético que tenta refutá-lo, e só
os confirmados são corrigidos (com teste). Áreas:

- **Segurança da guarda**: algum caminho da porta remota que escape da allowlist
  (`/static` com `..`, HEAD/OPTIONS, rota nova sem classificação, cookie aceito sem
  token, Host/Origin forjados, DNS rebinding, CSRF de outro site no celular, o token
  aparecendo em log ou no histórico).
- **Corridas da sincronização**: duas gerações seguidas, Parar de outro aparelho,
  troca de versão durante a tradução, aventura apagada enquanto outro aparelho a
  mostra, celular acordando no meio de uma geração, `rev`/`seq` depois de reiniciar o app.
- **Layout de celular**: regressão no desktop, folhas que ficam abertas por baixo,
  `popstate` em excesso, foco e teclado, tradução em folha inferior.
- **Regressões gerais**: modo desktop (`desktop.py`), `run.py`, instalador
  (o `segno` precisa estar no app congelado), tradução, versões do Tentar de novo.

## Etapa 5: verificação (concluída)

**Resultado da parte 2 (27/11/2026):** o dono do projeto rodou o roteiro abaixo num
celular de verdade, pela rede Wi-Fi de casa, e os 12 itens passaram sem falha.

A ordem foi trocada a pedido do dono do projeto: a verificação vem antes da revisão
adversarial (etapa 4), para a revisão já partir dos problemas que os testes acharem.

### Parte 1: navegador no PC (27/11/2026, concluída)

Servidor de conferência com backend falso que narra devagar, saves e dados em pasta
temporária, PC em `localhost:8798` (1920×1030, mouse) e "celular" pela porta remota
`127.0.0.1:8799` (390×844, toque emulado), começando sem nenhuma aventura:

- PC: primeira aventura pelo "Começar uma aventura"; painel Remoto liga pela chave,
  mostra link, QR code e "Ligado, na porta 8799", botão do topo aceso.
- Celular sem pareamento: página "Este aparelho ainda não está conectado" (401);
  cookie de um pareamento antigo não vale; token errado: "Este link expirou" (403);
  link certo: abre a aventura do PC.
- Pela porta remota, `/api/remote`, `/api/providers`, baixar modelo, iniciar Ollama,
  `/docs` e `/static/../`: todos 403 `local_only`; nada `.pc-only` visível.
- Jogo inteiro pelo celular: Do, Say, Story, » Continuar, ↻ Tentar de novo (guarda as
  duas versões), troca de versão pelas setas, ↶ Desfazer, ✎ Editar (contorno tracejado,
  formulário em tela cheia, salva e fecha), Memória, Configurações (temperatura),
  Carregar, Modelos (sem os botões de administração), Nova aventura (outro cenário).
- Dois aparelhos: aventura criada no celular gera o aviso com Abrir no PC; jogada do
  celular aparece ao vivo no PC e o Parar do PC a interrompe (fica o trecho narrado);
  PC enviando durante a jogada do celular: aviso de ocupado, texto mantido, aviso troca
  para "A outra geração terminou"; Tentar de novo de uma tela desatualizada: 409 e o
  turno do celular intacto.
- "Desconectar aparelhos": o celular cai para "não conectado" na consulta seguinte;
  o link novo pareia de novo.
- Modo remoto desligado com o celular jogando: "A conexão com o jogo caiu.
  Reconectando…", desiste em ~7 s com aviso, texto mantido; religado, o celular volta
  sem parear de novo e a jogada vai.
- Servidor sem nenhum erro no log; no console, só os erros esperados dos próprios testes.

Não deu para conferir aqui: lista de modelos (o backend falso não é Ollama; o PC dá o
mesmo 503), tradução de verdade, celular de verdade.

### Observações para a etapa 4 (não quebram o jogo)

1. Quando outro aparelho aperta Parar, quem pediu a jogada não recebe aviso nenhum: a
   narração só termina no meio.
2. Depois que a conexão volta, o ponto de status fica "servidor offline" (vermelho) até a
   próxima conferência, que roda a cada 30 s, mesmo com a sincronização já funcionando.
3. No aparelho remoto, o aviso de conexão perdida é "O servidor do jogo não respondeu. Ele
   ainda está rodando?"; ali a causa mais provável é o modo remoto desligado no PC, o PC
   dormindo ou o Wi-Fi.
4. Durante a recuperação de um pedido perdido, a narração ao vivo continua sendo
   consultada a cada 350 ms mesmo sem servidor (barulho no console, bateria do celular).

### Parte 2: celular de verdade (roteiro para o dono do projeto)

Preparação no PC:

1. No branch `modo-remoto`, abrir o jogo como sempre (`desktop.bat` ou `start.bat`). Se
   for outra máquina, rodar `setup.bat` antes (instala o `segno`). As aventuras são as de
   verdade (`saves/`): o formato dos saves não mudou.
2. Botão **Remoto** → marcar "Permitir acesso pela rede local".
3. O Windows pergunta pelo Firewall (aparece como **Python**, porque o jogo roda pelo
   Python do `.venv`; no app instalado será o AI Dungeon Classic): marcar **Redes
   privadas** e permitir (pede administrador). Se não perguntar e o celular não abrir,
   conferir em Configurações → Rede e Internet → Wi-Fi → (rede) → **Rede privada**.
4. O painel deve mostrar "Ligado, na porta 8765", um link `http://192.168.x.x:8765/pair?k=…`
   e o QR code.

No celular (mesmo Wi-Fi do PC, não o de visitantes):

| # | O que fazer | O que deve acontecer |
|---|---|---|
| 1 | Ler o QR com a câmera e abrir o link | Abre a aventura do PC, sem rolagem para os lados |
| 2 | Olhar o topo e a caixa de texto | Uma linha no topo (título, ponto, Menu); » ↻ ↶ ✎ aparecem como símbolos, não quadrados |
| 3 | Tocar no campo e digitar uma ação | Teclado não cobre o campo; a linha de botões some; sem zoom ao tocar |
| 4 | Enviar e acompanhar | Narração aparece ao vivo; teclado não volta a subir sozinho no fim |
| 5 | Rolar para cima durante uma geração | A tela não é puxada; aparece "novo texto ↓" |
| 6 | Menu → Memória, Contexto, Opções | Folhas em tela cheia; o gesto/botão de voltar do Android fecha a folha sem sair da página |
| 7 | Girar o celular (paisagem e volta) | Layout se ajusta; nada fica cortado |
| 8 | Jogar no PC enquanto o celular olha | Celular mostra "Outro aparelho está gerando…" e o texto ao vivo; Parar no celular para a geração do PC |
| 9 | Enviar e bloquear a tela do celular no meio | Ao desbloquear: "Reconectando…" e depois o turno aparece (ou o aviso de que foi concluído) |
| 10 | Adicionar à tela inicial (opcional) | Ícone do jogo; abre sem a barra do navegador |
| 11 | No PC: Remoto → **Desconectar aparelhos** | O celular passa a mostrar "não está conectado"; o QR novo conecta de novo |
| 12 | No PC: desligar a chave do modo remoto | Celular: "Reconectando…" e depois o aviso de que o servidor não respondeu |

Anotar, para cada falha: o número da linha, o modelo do celular e o navegador (Chrome,
Safari, Samsung Internet), e se possível um print.

- **Navegador, no próprio PC**: subir um servidor de conferência em 127.0.0.1 com
  backend falso e pastas temporárias de saves e dados (nunca as do usuário), com
  `AIDC_REMOTE_HOST=127.0.0.1` para o listener remoto. Conferir em 1920×1030 (desktop
  igual ao de antes) e em 390×844 (celular), as duas portas lado a lado, os fluxos da
  etapa 2 e os itens da etapa 3. A página leva ~10 s para carregar a aventura;
  reiniciar o servidor depois de mudar Python.
- **Celular de verdade** (feito pelo dono do projeto, porque abre a rede): ligar o modo
  remoto, aceitar o Firewall do Windows para redes privadas (pede administrador),
  conferir que o Wi-Fi está como rede Privada, ler o QR com a câmera, jogar alguns
  turnos, girar a tela, abrir o teclado, deixar o celular dormir no meio de uma geração,
  "Desconectar aparelhos".

## Etapa 6: README, versão e instalador (concluída)

### O que foi feito (27/11/2026)

- README: notas da 0.7.0 no topo, aviso do botão Remoto depois da tabela dos três jeitos
  de rodar, linhas **Remoto** e **Rolagem automática** na tabela de controles, seção
  "Modo remoto" (ligar, Firewall, rede Privada, Wi-Fi de convidados, VPN, segurança, o
  que fica só no PC, vários aparelhos) com "No celular", `remote.json` na tabela do app
  instalado, os testes do modo remoto, `AIDC_REMOTE_PORT` e `AIDC_REMOTE_HOST`, e duas
  limitações (sem criptografia e só por IP; Parar global).
- `app/__init__.py`: `0.7.0`.
- `build.bat`: testes (466), PyInstaller e Inno Setup sem erro;
  `dist\installer\AIDungeonClassic-Setup-0.7.0.exe` (61,6 MB) e o `.sha256` dele, no mesmo
  formato das versões anteriores. Sem Ollama instalado nesta máquina, o build usou a cópia
  de `build\ollama`.
- Programa congelado (`dist\AI Dungeon Classic`) conferido sem instalar, com pastas
  temporárias e `AIDC_REMOTE_HOST=127.0.0.1`: versão 0.7.0, modo remoto liga, **QR code
  gerado** (o `segno` foi junto), pareamento, `/icon.png`, `manifest.json` e 403 em
  `/api/providers` pela porta remota; desliga e fecha normalmente.

### Publicação (27/11/2026, a pedido do dono do projeto)

- `modo-remoto` juntado no `main` (avanço direto, sem commit de merge), tag `v0.7.0`, push
  do `main`, do branch e da tag.
- Release "AI Dungeon Classic 0.7.0" (Latest) com `AIDungeonClassic-Setup-0.7.0.exe` e o
  `.sha256`, notas no formato da 0.6.3 (Novidades, Instalação, Validação).

### O plano original da etapa 6


- README: seção "Modo remoto" (como ligar, Firewall, rede Privada, Wi-Fi de visitantes
  bloqueia, sem criptografia: só em rede de casa, "Desconectar aparelhos", o que fica só
  no PC), linha na tabela de recursos, `AIDC_REMOTE_PORT` e `AIDC_REMOTE_HOST` em
  "Variáveis de ambiente", notas da 0.7.0.
- `app/__init__.py`: `__version__ = "0.7.0"` (o instalador lê a versão dali; conferir
  `packaging/` e `build.bat`).
- Instalador: `cmd /c "<caminho completo>\build.bat"` (o `cmd /c build.bat` sozinho não
  herda a pasta). Apagar `dist\installer\AIDungeonClassic-Setup-<versão>.exe` antes,
  senão o Inno Setup dá "EndUpdateResource failed (110)". Abrir o app instalado e
  conferir que o QR code aparece (`segno` congelado).
- Publicar (push no `main` e release) só quando o dono do projeto pedir.
