# AI Dungeon Classic — harness local

Recriação local da experiência do AI Dungeon 2 (2019): o modelo GPT-2 XL ajustado
para o AI Dungeon roda no Ollama, e este programa faz o que o código original fazia
em volta dele — monta o prompt, formata as ações, corta o que o modelo inventa e
guarda a história.

Não é um chatbot. No preset Classic 2019, o modelo recebe uma narrativa incompleta e a
continua (`/api/generate` com `raw: true`, sem system prompt, sem template de chat). Para
modelos de chat atuais há um **modo chat** opcional (veja "Formato do prompt").

> **Versão 0.8.0**: **assistente de aventura**. Um segundo modelo, de chat, conversa com você
> em português e cria a aventura junto com você (Nova aventura → **Com IA**: título, contexto,
> memória, abertura, modelo, preset e a instrução do narrador, para revisar antes de começar)
> ou ajusta a que está em andamento (botão **Assistente**: "narrador mais sombrio", "respostas
> mais curtas"), sempre com uma proposta de antes e depois que só vale quando você clica em
> **Aplicar**. Veja "Assistente de aventura".
>
> **Versão 0.7.1**: **segundo plano**. No app de janela, com o modo remoto ligado, fechar a
> janela deixa o jogo rodando na bandeja do Windows para continuar pelo celular; abrir o
> atalho de novo só traz a janela de volta.
>
> **Versão 0.7.0**: **modo remoto**. O jogo que roda neste PC pode ser aberto no celular,
> num tablet ou em outro computador da rede de casa, pelo navegador, sem app e sem internet:
> liga no botão **Remoto** e conecta lendo um QR code. A página ganhou um layout de celular
> (retrato, toque e teclado virtual), e vários aparelhos podem jogar a mesma aventura ao mesmo
> tempo: cada um vê o que o outro faz, ao vivo, e o Parar vale de qualquer um. Veja "Modo remoto".
>
> Até a 0.6.3: núcleo narrativo, testes, interface com
> Do/Say/Story/Continuar/Tentar de novo/Desfazer/Editar, memória, cenários prontos,
> carregar e exportar aventuras, painel de depuração, salvamento automático, outros
> modelos (Ollama, servidores `/v1/completions`, OpenAI, Claude e 9router), Raw Baseline,
> Strict Player Agency, **jogar em português** com tradução PT↔EN e, na 0.6, **modo chat**
> para modelos de chat, **tamanho mínimo da resposta** e remoção do raciocínio `<think>`.
> O preset **Qwen 3.5 — Narrativa (16k)** gera com instrução de narrador, contexto de
> 16.384 tokens e até 100 turnos dentro do orçamento. A 0.6.2 reduz sua saída para
> **até 150 tokens** e acrescenta **Português direto**, sem passar por um tradutor. A 0.6.3
> corta os turnos antigos **em blocos** (o Ollama reaproveita o cache do prompt), **calibra a
> estimativa de tokens** pela contagem real do modelo e permite **clicar num trecho para
> traduzi-lo**, como o "Traduzir" do Chrome.

Há três jeitos de rodar:

| Jeito | Para quê |
|---|---|
| **Instalador** (`AIDungeonClassic-Setup-<versão>.exe`) | Jogar em outra máquina: instala o jogo com janela própria e um Ollama embutido. Veja "Instalador". |
| `desktop.bat` | Janela própria, rodando pelo código-fonte deste projeto. |
| `start.bat` | No navegador, em <http://127.0.0.1:8000>. |

Nos três, o botão **Remoto** abre o jogo também para o celular ou outro aparelho da mesma
rede Wi-Fi (veja "Modo remoto"). No app de janela, com o modo remoto ligado, fechar a janela
deixa o jogo rodando na bandeja do Windows para o celular continuar.

## Requisitos

- Windows 10/11
- Python 3.10 ou mais novo (testado com 3.12)
- [Ollama](https://ollama.com) com o modelo `aidungeon` criado
  (GGUF: [lukasstraub2/gpt2-aidungeon2-gguf](https://huggingface.co/lukasstraub2/gpt2-aidungeon2-gguf))

## Instalação

Dê dois cliques em `setup.bat`. Ele:

1. cria o ambiente virtual em `.venv`;
2. instala as dependências de `requirements.txt`;
3. baixa o tokenizer do GPT-2 para `.cache/tiktoken` (única etapa que usa internet);
4. verifica se o Ollama está rodando e se o modelo `aidungeon` existe.

## Como jogar

Dê dois cliques em `start.bat`. O jogo abre em <http://127.0.0.1:8000> (só nesta máquina).

A tela tem três colunas até embaixo: o painel esquerdo, a história com a caixa de ação no meio
e o painel direito. Os painéis ficam sempre visíveis; os botões do topo só trocam o que cada um
mostra. **Esquerda:** Raciocínio (padrão), Assistente, Nova aventura e Carregar. **Direita:** Contexto
(padrão), Depuração, Memória, Modelos e a edição de um trecho. Nada abre por cima da história:
ao concluir ou cancelar um formulário, o painel volta ao padrão. Em janelas com menos de 1100 px
de largura, os painéis viram camadas abertas pelos botões e fechadas pelo ×, uma de cada vez.
Em telas de celular (até 560 px) a página muda de forma: veja "No celular", em "Modo remoto".

| Controle | O que faz |
|---|---|
| **Do** | Uma ação. `open the door` vira `> You open the door.` e `I search my bag` vira `> You search your bag.` |
| **Say** | Uma fala. `Who are you?` vira `> You say "Who are you?"` |
| **Story** | Um trecho que você escreve direto na narrativa, sem marcador. O modelo continua a partir dele. |
| **Continuar** | O modelo segue a história sem nova ação. Enter com a caixa vazia faz o mesmo (como no original). |
| **Tentar de novo** | Gera de novo só o último resultado, mantendo a ação. Nenhuma resposta se perde: cada uma vira uma versão do turno, sem limite, e o seletor `‹ 2/3 ›` ao lado do texto volta a qualquer uma. A versão escolhida é a que entra no contexto; as novas tentativas evitam repetir as anteriores. |
| **Desfazer** | Remove o último turno inteiro. |
| **Editar** | Liga o modo de edição: clique em qualquer trecho (abertura, ação ou resultado) para alterá-lo. Ao editar um turno antigo, você escolhe manter ou descartar os turnos seguintes. O texto editado entra no prompt como está. |
| **Memória** | Fatos que o modelo deve lembrar, escritos como narrativa. Entram logo depois do contexto permanente e nunca saem do prompt. O mesmo diálogo edita o contexto permanente e o título, e mostra quantos tokens o próximo prompt vai usar. |
| **Carregar** | Lista as aventuras salvas, exporta a atual em texto (.txt) ou JSON e importa um JSON exportado (por exemplo, de outra máquina). **Apagar** manda a aventura para a Lixeira do Windows, de onde dá para restaurar. |
| **Contexto** | Painel à direita com o que o modelo recebe agora, em texto: contexto permanente, memória, abertura e cada turno, com os tokens de cada trecho. No topo, uma barra de tokens usados e livres. Trechos que ficaram de fora (janela de turnos ou falta de espaço) aparecem recolhidos, com o motivo. Atualiza a cada jogada. |
| **Modelo / Idioma** (embaixo da caixa de texto, lado a lado) | Troca o modelo do jogo ou escolhe inglês direto, português direto ou tradução no meio da aventura. Se o tipo de modelo mudar (por exemplo, de GPT-2 para um modelo de chat), o preset é trocado junto; a escolha do idioma é mantida quando compatível. |
| **Modelos** | Três abas. **Modelos locais**: qual Ollama está em uso, modelos instalados (com opção de remover) e downloads com barra de progresso. **Provedores de API**: chaves e endereços de OpenAI, Claude, 9router e `/v1/completions`. **Tradutores**: baixar ou remover o tradutor local. |
| **Texto original** | Com a tradução ligada, mostra o texto que o modelo vê, no idioma em que cada trecho foi salvo. |
| **Parar** | Durante a geração, o botão Enviar vira **Parar** e interrompe o modelo na hora, inclusive enquanto ele lê o prompt ou pensa. Parando antes de a narração começar, nada é salvo; no meio da narração, o trecho já escrito vira o resultado do turno. |
| **TranslateGemma** | Tradutor de narração (Google, `translategemma:4b`, 3,3 GB, baixe em Modelos ou com `ollama pull translategemma:4b`). Em **Idioma → Português com tradução por modelo de IA**, escolha o `translategemma:4b`: ele traduz **só a narração** (inglês → português), no formato oficial do modelo, e o que você escreve em português vai para o inglês pelo **Argos** (baixe em Modelos → Tradutores). A tradução é feita depois da jogada, em tempo real: o português aparece sendo escrito no parágrafo e dá para jogar enquanto isso. Roda na CPU, para não tirar o narrador da GPU; num PC como um i7-3770 leva cerca de 40–60 s por parágrafo. Também dá para usá-lo sob demanda, clicando num parágrafo (balão de tradução). |
| **Narração ao vivo** | Enquanto o modelo escreve, a sua ação aparece na história e a narração vai sendo escrita logo abaixo, no ritmo da geração (modelos do Ollama, em chat ou texto puro). É uma prévia: ao terminar, entra o texto final, já pós-processado. Se uma tentativa for rejeitada, a prévia recomeça. |
| **Raciocínio** | Painel à esquerda só com o raciocínio do modelo (a narração fica na história), em tempo real, antes da narração. Ligue "Pensar antes de narrar" no painel (modelos de chat do Ollama com raciocínio, como o Qwen3). O raciocínio fica guardado em cada turno para rever depois, mas **nunca entra no contexto**. Há um limite de tokens de raciocínio, reservado no orçamento do prompt; passando dele, o modelo narra sem raciocínio. Cada turno fica mais lento. |
| **Clique num trecho** | Abre um balão de tradução, como o "Traduzir" do Chrome: escolha o tradutor (Argos ou qualquer modelo de chat) e o trecho aparece em português, com "Mostrar original" para voltar. Funciona também em inglês direto. "Traduzir todos" traduz os trechos que faltam. A tradução fica guardada na aventura e nunca entra no prompt. No modo de edição aparece sempre o original. |
| **Nova aventura** | **Manual**: cenários prontos (Fantasia, Mistério, Apocalipse, Cyberpunk, Medieval) ou Personalizado. Você escolhe classe, nome e inventário; o contexto e a abertura são montados e continuam editáveis. "Outra abertura" troca a cena inicial. Com preset de chat aparece também a **Instrução do narrador**, editável. **Com IA**: o assistente conversa com você e preenche o formulário (veja "Assistente de aventura"). Embaixo do seletor de preset, para que modelo ele serve e quando evitar. |
| **Assistente** | Painel à esquerda para pedir ajustes à aventura em andamento, em paralelo com a narração. Cada pedido vira uma proposta com antes e depois de cada campo, **Aplicar** e **Descartar**; depois de aplicada, **Desfazer ajuste**. Veja "Assistente de aventura". |
| **Raw baseline** | Mostra, abaixo de cada turno, a saída bruta do modelo antes do pós-processamento. Veja "Raw Baseline" abaixo. |
| **Depuração** | Prompt exato enviado, resposta bruta e processada, tokens, tokens/s, seed, turnos dentro e fora do contexto, tentativas rejeitadas. "Pré-visualizar próximo prompt" monta o prompt de um Continuar sem chamar o modelo. |
| **Configurações** | Modelo, backend, preset, formato do prompt (texto puro ou chat, com a instrução de sistema) e todos os parâmetros de inferência, contexto e geração desta aventura. |
| **Remoto** | Painel à direita que libera o jogo para outros aparelhos da rede local: link, QR code e "Desconectar aparelhos". Aceso enquanto o modo remoto está ligado. Veja "Modo remoto". |
| **Rolagem automática** | Ligada, a história acompanha o texto novo enquanto você está no fim dela. Se você subiu para reler, a tela fica parada e aparece **novo texto ↓**, que leva ao fim. Desligada, a tela nunca rola sozinha. |

Para o GPT-2 do AI Dungeon, escreva em inglês ou ligue a tradução. Com um modelo de chat
multilíngue, como o Qwen 3.5, você pode escolher **Português direto**. Nesse modo, Do preserva
o que você escreveu (`observo a porta` vira `> observo a porta.`) e Say usa `> Você diz "..."`.
Shift+Enter quebra linha na caixa de texto.

Os cenários só montam o texto inicial ("You are Kai, a hacker living in the neon-lit
megacity of New Kowloon. You have a cyberdeck and a stolen access card."). Não há
missões, combate nem inventário controlado pelo programa: o mundo surge da narrativa,
como no original.

A primeira geração depois de abrir o Ollama demora mais, porque o modelo é carregado
na memória. Em CPU, espere algo como 5 a 10 tokens por segundo.

## Assistente de aventura

Um segundo modelo, de chat, que conversa com você em português, sabe como este programa
monta o prompt do narrador e mexe na aventura por ele. Ele nunca narra: a história continua
com o modelo escolhido para a aventura.

**Criar com IA.** Em **Nova aventura**, escolha **Com IA** e o modelo do assistente, e conte o
que quer: gênero, tom, quem você é, como começa. Ele pergunta o que faltar e monta título,
contexto permanente, memória, abertura, o modelo narrador, o preset e, com narrador de chat,
a instrução do narrador. O cartão **Até agora** mostra o que já está definido e por que ele
escolheu aquele preset. **Revisar e começar** preenche o formulário Manual: dá para mudar
qualquer campo antes de clicar em **Começar**. Até lá a conversa fica salva, e o aparelho em
que ela começou a reabre se você recarregar a página; **Recomeçar a conversa** descarta.

**Ajustar durante o jogo.** O botão **Assistente** abre a conversa da aventura aberta. Peça o
que quiser mudar ("deixe o narrador mais sombrio", "quero respostas mais curtas", "lembre que
perdi a espada") ou use os atalhos. O assistente olha o que o narrador recebe agora e responde
com uma **proposta**: cada campo com o antes, o depois e o motivo. Nada muda sem **Aplicar**;
depois de aplicada, **Desfazer ajuste** volta ao que era. Ele pode mudar o título, o contexto
permanente, a memória, a abertura, a instrução do narrador e, dentro de limites seguros, a
temperatura, o top_p, a penalidade de repetição, o tamanho da resposta, o tamanho mínimo e o
Strict Player Agency. Não troca o modelo nem o preset durante o jogo (pode sugerir; a troca é
em Configurações) e nunca mexe nos turnos.

O assistente roda **em paralelo com a narração**: dá para conversar enquanto o narrador
escreve, e o Aplicar espera a narração terminar (o botão libera sozinho). A conversa fica
salva junto com a aventura, aparece nos outros aparelhos do modo remoto e vai na exportação
JSON. Ela nunca entra no prompt do narrador.

**Que modelo usar.** Só modelos que aceitam instrução de sistema: modelos de chat do Ollama
(Qwen, Llama, Gemma...), OpenAI, Claude e 9router. O GPT-2 do AI Dungeon e os modelos base não
servem de assistente (servem de narrador, e o assistente sabe escrever para eles). O seletor
sugere primeiro o **mesmo modelo do narrador**: dois modelos locais diferentes disputam a
memória da placa de vídeo e deixam a narração mais lenta, e o seletor avisa quando for o caso.
O Ollama costuma atender um pedido por vez: perguntando durante uma narração, a resposta
espera, e a página mostra "na fila do Ollama…".

**Assistente por API.** Cada mensagem envia a instrução do assistente (o manual do jogo e o
estado da aventura, uns 3 mil tokens) e a parte da conversa que couber. Embaixo do seletor
aparece a estimativa de tokens por mensagem e, embaixo de cada resposta, os tokens enviados e
recebidos. O provedor cobra por token.

**Depuração.** Embaixo de cada resposta, **Depuração** mostra a resposta bruta do modelo e,
quando a proposta veio com erro, o que o jogo devolveu a ele e a correção. O jogo pede até
duas correções; sem acerto, a resposta avisa que não conseguiu montar a proposta. **O que o
assistente recebe agora**, embaixo da caixa de texto, mostra a instrução e as mensagens do
próximo pedido.

Para narradores de chat locais pequenos, de 2B a 4B, o preset que melhor funciona é o
**Qwen 3.5 — Narrativa (16k)**, e é o que o assistente costuma escolher para eles.

## Modo remoto

O jogo continua rodando neste PC (o modelo, o Ollama e as aventuras ficam aqui), e o
celular, um tablet ou outro computador da casa abrem a mesma aventura no navegador. Não
precisa de app nem de internet: o próprio jogo entrega a página para a rede local.

**Para ligar:**

1. Clique em **Remoto**, no topo, e marque **Permitir acesso pela rede local**.
2. Na primeira vez, o Windows pergunta pelo Firewall se o programa pode usar a rede (com o
   código-fonte aparece como **Python**; no app instalado, como **AI Dungeon Classic**).
   Marque **Redes privadas** e permita. Pede uma conta de administrador.
3. No celular, conectado ao **mesmo Wi-Fi**, aponte a câmera para o QR code do painel ou
   abra o link mostrado ali.

Depois de conectado, o aparelho pode abrir direto o endereço do PC (por exemplo,
`http://192.168.0.10:8765`) por 30 dias. A escolha ligado/desligado fica salva: se o modo
remoto estava ligado, ele volta junto com o jogo.

**Jogar só pelo celular (segundo plano).** No app de janela (o instalado ou o `desktop.bat`),
com o modo remoto ligado, o **X** da janela não fecha o jogo: a janela some e um ícone aparece
na bandeja do Windows, perto do relógio (às vezes dentro da setinha ^). O servidor, o Ollama e
a porta da rede continuam no ar, e o celular segue jogando. Na primeira vez, o Windows mostra um
aviso explicando isso. Pelo ícone:

- clique (ou **Abrir o jogo**, no menu do botão direito): a janela volta;
- o menu mostra o endereço do modo remoto;
- **Sair** fecha o jogo de vez (e o Ollama que ele abriu).

Com o modo remoto desligado, o X fecha o jogo como sempre. Abrir o atalho do jogo com ele
já aberto (inclusive escondido na bandeja) só mostra a janela que já existe, em vez de abrir
uma segunda cópia. No `start.bat` (navegador) não há bandeja: o jogo roda enquanto a janela
do console estiver aberta.

**Se o celular não abrir o link:**

- o Wi-Fi do PC precisa estar marcado como rede **Privada** (Configurações → Rede e Internet
  → Wi-Fi → a sua rede);
- Wi-Fi de convidados costuma isolar os aparelhos uns dos outros: use a rede principal;
- com VPN ou adaptadores de rede virtuais, o PC pode ter mais de um endereço: o painel mostra
  todos os links; tente o outro.

**Segurança.** A conexão não é criptografada (é HTTP puro na rede local): use só na rede da
sua casa, nunca em Wi-Fi público. Só entra quem abriu o link de pareamento ou leu o QR code,
que levam um segredo; **Desconectar aparelhos** troca o segredo e todos precisam conectar de
novo. Pelos outros aparelhos dá para jogar, criar, carregar, editar e configurar aventuras,
mas chaves de API, download e remoção de modelos e tradutores, iniciar o Ollama e o próprio
modo remoto continuam só no PC.

**Vários aparelhos ao mesmo tempo.** Cada página confere a cada 2 segundos se algo mudou.
Quando um aparelho joga, os outros que estão na mesma aventura travam os controles, mostram
"Outro aparelho está gerando…" e a narração ao vivo, e qualquer um pode apertar **Parar**
(quem pediu a jogada é avisado). Desfazer, Tentar de novo, editar e trocar de versão feitos
numa tela desatualizada são recusados em vez de apagar o que o outro criou. Um formulário
aberto (Memória, Editar) não perde o que foi digitado. Se outro aparelho começar outra
aventura, aparece um aviso com o botão **Abrir**; a página nunca troca sozinha. Se o celular
dormir ou o Wi-Fi cair no meio de uma jogada, a página reconecta e mostra o resultado.

### No celular

- O topo tem só o título, o ponto de status (toque nele para ver a mensagem) e **Menu**, com
  os botões do topo; **Opções**, no menu, traz Raw baseline, Texto original, Rolagem
  automática, Modelo e Idioma.
- Os painéis abrem em tela cheia, um por vez; o gesto ou botão de voltar do Android fecha o
  painel em vez de sair do jogo.
- Ao lado de Do/Say/Story ficam **»** Continuar, **↻** Tentar de novo, **↶** Desfazer e
  **✎** Editar. Com o teclado aberto, essa linha some para a história ter espaço.
- Enter envia; com a caixa vazia não faz nada (Continuar é o botão »); no modo Story, Enter
  quebra a linha.
- Tocar num trecho abre o balão de tradução embaixo da tela. Com a tradução ligada, tocar num
  parágrafo mostra o original em inglês.
- "Adicionar à tela inicial" no navegador cria um ícone que abre o jogo sem a barra de endereço.

## Instalador

`build.bat` gera dois resultados:

- `dist\AI Dungeon Classic\`: o programa (cerca de 40 MB), que já roda sem instalar;
- `dist\installer\AIDungeonClassic-Setup-<versão>.exe`: o instalador, que precisa do
  [Inno Setup 6](https://jrsoftware.org/isinfo.php) (`winget install --id JRSoftware.InnoSetup -e`).

Antes de empacotar, o `build.bat` roda os testes e copia um Ollama mínimo do Ollama
instalado nesta máquina para `build\ollama` (`packaging\collect_ollama.py`). Sem Ollama
instalado, ele reaproveita a cópia que já estiver em `build\ollama`; não apague essa pasta.
O `desktop.bat` e o `start.bat` também usam essa cópia quando não há outro Ollama.

O instalador:

- instala só para o seu usuário, sem pedir administrador, em `%LOCALAPPDATA%\Programs\AI Dungeon Classic`;
- cria atalho no menu Iniciar (e na área de trabalho, se você marcar);
- traz o **Ollama embutido** em `ollama\`: o `ollama.exe` com as bibliotecas de CPU e o Vulkan,
  cerca de 126 MB. Ficam de fora as bibliotecas CUDA e ROCm (mais de 3 GB).

Onde fica cada coisa no app instalado:

| O quê | Onde |
|---|---|
| Aventuras | `%APPDATA%\AI Dungeon Classic\saves` (continuam lá se você desinstalar) |
| Conversas do assistente | `%APPDATA%\AI Dungeon Classic\saves\assistente` (as de criação, antes de a aventura começar, em `rascunhos`) |
| Logs (jogo e Ollama embutido) | `%APPDATA%\AI Dungeon Classic\logs` |
| Modo remoto (porta, segredo de pareamento, ligado/desligado) | `%APPDATA%\AI Dungeon Classic\remote.json` |
| Modelos | pasta padrão do Ollama, `%USERPROFILE%\.ollama\models` |

**Qual Ollama o jogo usa.** Ao abrir, o jogo procura nesta ordem:

1. um Ollama que já esteja aberto;
2. o Ollama instalado no Windows;
3. o embutido.

Nos casos 2 e 3, é o jogo que inicia o Ollama, e ele o encerra quando você fecha a janela.
O embutido roda na CPU e usa a placa de vídeo pelo Vulkan quando ela for dedicada (placas
integradas são ignoradas). Para tirar o máximo de uma placa NVIDIA ou AMD, instale o Ollama
oficial: o jogo passa a usá-lo no lugar do embutido.

**Primeira vez numa máquina nova:** instale, abra o jogo, clique em **Modelos** e baixe o
"AI Dungeon 2" (2,1 GB).

A janela usa o WebView2 da Microsoft, que já vem no Windows 11. No Windows 10, se a janela
não abrir, instale o "Microsoft Edge WebView2 Runtime".

## Modelos

O botão **Modelos** mostra qual Ollama está em uso e lista os modelos instalados, com
tamanho, família e quantização; cada um pode ser removido. Também oferece para baixar:

| Modelo | Origem | Tamanho | Nome no jogo |
|---|---|---|---|
| AI Dungeon 2 (GPT-2 XL 1.5B) | `hf.co/lukasstraub2/gpt2-aidungeon2-gguf:Q8_0` (MIT) | 2,1 GB | `aidungeon` |
| Qwen3 1.7B Base Q8_0 | `hf.co/mradermacher/Qwen3-1.7B-Base-GGUF:Q8_0` (Apache-2.0) | 1,8 GB | `qwen3-1.7b-base` |
| Qwen3 1.7B Base Q4_K_M | `hf.co/mradermacher/Qwen3-1.7B-Base-GGUF:Q4_K_M` (Apache-2.0) | 1,1 GB | `qwen3-1.7b-base-q4` |
| Wayfarer 2 12B (LatitudeGames) | `hf.co/LatitudeGames/Wayfarer-2-12B-GGUF:Q4_K_M` (Apache-2.0) | 7,5 GB | `wayfarer-2-12b` |
| Impish LLaMA 3B (roleplay) | `hf.co/SicariusSicariiStuff/Impish_LLAMA_3B_GGUF:Q4_K_M` (Llama 3.2) | 2,0 GB | `impish-3b` |

**Qual escolher.** Para este harness, o formato do modelo pesa mais que o tamanho. Modelos de
**chat** (como `qwen3.5:2b` ou `qwen3:0.6b`) em texto puro muitas vezes respondem como
assistente ("Por favor, escreva um trecho…"); por isso recebem a história como conversa,
com instrução de narrador. O Qwen 3.5 no Ollama tem o preset específico
"Qwen 3.5 — Narrativa (16k)"; outros modelos de chat usam "Modelo de chat local"
(veja "Formato do prompt").
Funcionam melhor:

- **Wayfarer 2 12B**, da LatitudeGames, a empresa do AI Dungeon: treinado com aventuras em
  segunda pessoa no formato "> You…", com falha e morte de verdade e sem o otimismo dos
  modelos de chat. Usa o preset "Wayfarer / LatitudeGames" (os valores da página do modelo). Pede
  uns 8 GB de RAM ou de memória de vídeo; numa máquina só com CPU e 8 GB fica lento ou não cabe.
- **Impish LLaMA 3B**: roleplay e aventura, pouco censurado, leve o bastante para a CPU.
- **aidungeon** (GPT-2 de 2019): continua sendo o mais fiel ao original e não tem filtro.

Em "Outro modelo" você baixa qualquer nome da biblioteca do Ollama ou qualquer GGUF do Hugging
Face (`hf.co/usuário/repositório:quantização`), com um apelido opcional. O download corre em
segundo plano e pode ser cancelado. O arquivo do `aidungeon` no Hugging Face é o mesmo GGUF
usado para criar o modelo local deste projeto (mesmo sha256).

## Outros modelos

O modelo, o backend e o preset são escolhidos em **Nova aventura** (bloco "Modelo") e
podem ser trocados no meio da história em **Depuração → Configurações**. Trocar o
modelo de uma aventura em andamento é um bom experimento: mesma história, mesmo
harness, outro modelo.

**Backends**

| Backend | Quando usar |
|---|---|
| Ollama | Qualquer modelo instalado no Ollama. Texto puro: `/api/generate` com `raw: true`. Modo chat: `/api/chat`. |
| `/v1/completions` | llama.cpp (`llama-server`), KoboldCpp, LM Studio, vLLM. Só texto puro: nunca `/v1/chat/completions`. Endereço em `AIDC_COMPAT_URL`. No modo chat, o jogo avisa e pede o formato "Texto puro". |

O endpoint `/v1/completions` do próprio Ollama aplica o template de chat a modelos de chat
e de raciocínio (como o `qwen3`), e a resposta volta vazia. Para modelos do Ollama, use o
backend Ollama.

**Presets**

| Preset | Para | Formato | Diferenças |
|---|---|---|---|
| Classic 2019 | o GPT-2 do AI Dungeon | texto puro | os valores da tabela abaixo |
| Modelo base moderno | Qwen3-Base, Llama base e parecidos | texto puro | contexto 4096 (prompt até 3500), 16 turnos, abertura fica enquanto couber, temperature 0.7, repeat_penalty 1.1 sobre os últimos 256 tokens, 80 tokens por geração, contagem de tokens estimada, tamanho mínimo de 25 palavras |
| Modelo de chat local (Ollama) | Qwen3, Llama Instruct, Impish e outros modelos de chat | chat | contexto 8192 (prompt até 7000), 30 turnos, abertura fica enquanto couber, temperature 0.8, top_p 0.95, top_k 40, repeat_penalty 1.05 sobre 256 tokens, 250 tokens por geração, stop `<\|im_end\|>`, `<\|eot_id\|>`, `<end_of_turn>` |
| Qwen 3.5 — Narrativa (16k) | Qwen 3.5 de chat no Ollama | chat | contexto 16384 (prompt estimado até 15000), até 100 turnos, abertura enquanto couber, 150 tokens por geração, 2 novas tentativas, Strict Player Agency em "retry", sem continuação automática |
| Wayfarer / LatitudeGames | Wayfarer, Muse, Harbinger... | chat | contexto 8192 (prompt até 7000), 30 turnos, temperature 0.8, repeat_penalty 1.05, 150 tokens, stop `<\|im_end\|>`, `<\|endoftext\|>` |
| Modelo de chat por API | OpenAI, Claude, 9router | chat | prompt até 6000 tokens, 30 turnos, 1 nova tentativa, sem stop |

O preset é sugerido pelo backend e pelo nome do modelo:

| Modelo | Preset |
|---|---|
| backend OpenAI, Claude ou 9router | Modelo de chat por API |
| `aidungeon`, `gpt2`, `gpt-2` | Classic 2019 |
| `wayfarer`, `latitudegames`, `muse`, `harbinger`, `hearthfire`, `equinox` | Wayfarer / LatitudeGames |
| nome com `base` | Modelo base moderno |
| nome com `qwen3.5`, `qwen3_5` ou `qwen3-5`, no Ollama e sem `base` | Qwen 3.5 — Narrativa (16k) |
| os demais modelos do Ollama | Modelo de chat local |
| os demais no `/v1/completions` (só texto puro) | Modelo base moderno |

**Corte em blocos e estimativa calibrada.** Fora o Classic 2019, os presets cortam os turnos
antigos em blocos ("Cortar turnos antigos em blocos de", em Configurações: 4 no modelo base,
8 nos modelos de chat, 10 no Qwen 3.5). O começo do prompt fica igual por vários turnos, e o
Ollama reaproveita o que já processou em vez de reler o histórico inteiro a cada jogada.
Saves antigos recebem o valor do seu preset. Na contagem estimada, depois de cada geração o
jogo compara o tamanho do prompt com a contagem real devolvida pelo backend e passa a usar
essa proporção com 8% de margem (o painel Contexto mostra "calibrado (… caracteres/token)").
Em inglês isso libera cerca de 25% do orçamento que os 3 caracteres/token fixos desperdiçavam.
Trocar de modelo volta para a estimativa conservadora até a próxima geração.

Aplicar um preset substitui os parâmetros da aventura, inclusive o formato do prompt,
preservando a escolha de idioma e tradução quando compatível. Trocar o modelo na barra de
baixo aplica o preset sugerido quando ele difere do preset da aventura. Português direto
requer o formato chat; para modelos de texto puro, use inglês ou tradução.

### Qwen 3.5 como narrador direto

Selecione `qwen3.5:2b` no backend Ollama e aplique **Qwen 3.5 — Narrativa (16k)**.
Em uma aventura existente, use **Depuração → Configurações → Aplicar preset** se ela
ainda estiver com os parâmetros antigos. Ao abrir um save Qwen da 0.6.1, o teto padrão de
250 tokens passa a 150, e a instrução padrão é atualizada. Valores personalizados de saída
(por exemplo, 160) e instruções personalizadas são preservados. Saves já gravados com a
escolha de idioma da 0.6.2 conservam seus valores explícitos.
O modelo gera a narrativa diretamente; não há uma etapa de rascunho pelo GPT-2 ou de edição
por um segundo modelo. O preset Classic 2019 continua disponível para o GPT-2.

A instrução orienta o modelo a manter o tom de aventura, respeitar os fatos estabelecidos
e narrar consequências da ação sem inventar novas escolhas ou falas do jogador. O contexto
permanente e a memória entram junto dela. A instrução é editável e não garante que o modelo
sempre cumpra essas regras. Strict Player Agency em "retry" acrescenta uma checagem heurística
de determinadas falas e decisões inventadas; ela não detecta toda ação indevida.

O orçamento de **15.000 tokens estimados** inclui instrução, contexto, memória, abertura,
histórico selecionado, marcas das mensagens e ação atual. A janela de **16.384** deixa uma
folga de 1.384 tokens: 150 para a resposta e 1.234 de margem adicional. A contagem começa com
três caracteres por token e depois se calibra pela contagem real do Ollama (veja "Corte em
blocos e estimativa calibrada"); ela não reproduz exatamente o tokenizer nem o template do Qwen.

**Histórico salvo não é contexto ilimitado.** O preset considera até 100 turnos, mas só envia
os que couberem no orçamento, retirando primeiro a abertura e depois os turnos mais antigos
inteiros. Nenhum turno é apagado do save por ficar fora do prompt. O painel **Contexto** mostra
o que foi incluído e o motivo de cada exclusão. Fatos antigos importantes podem ser registrados
na **Memória** para permanecerem no contexto.

A instrução pede uma passagem de aproximadamente **100–150 tokens**. A saída solicitada ao
Ollama tem teto de **150 tokens por tentativa**, com `think: false` e continuações automáticas
desligadas; o texto final pode ser menor, pois não há um mínimo obrigatório. São permitidas duas novas
tentativas após uma rejeição, totalizando até três gerações, mas somente um resultado é aceito
no turno. A janela de 16k é uma configuração do jogo; a capacidade máxima declarada pelo modelo
não é aplicada automaticamente. Contextos maiores podem aumentar o uso de memória e a latência.

Na CPU, processar um histórico longo pode levar minutos, principalmente na primeira geração
com esse contexto. Para chamadas de geração com `num_ctx` acima de 8.192, o cliente Ollama
usa pelo menos **cinco minutos de timeout de leitura**, preservando um limite configurado maior
ou sem limite. Os timeouts de conexão e envio não aumentam. Esse prazo vale por tentativa;
novas tentativas podem aumentar o tempo total. O cache do Ollama pode ajudar nas próximas
jogadas, mas não garante que elas terminem mais rápido.

**Texto puro: use modelos base.** No texto puro o harness entrega uma narrativa incompleta
para o modelo continuar. Modelos de chat (como o `qwen3:0.6b` da biblioteca do Ollama) até
continuam o texto, mas escapam para frases de assistente ("Answer:", "Describe what would
happen next..."); para eles, use o modo chat. Para o Qwen3-1.7B-Base, baixe um GGUF da
versão **Base** e:

- no Ollama: crie um `Modelfile` com `FROM ./arquivo.gguf` e rode `ollama create qwen3-base -f Modelfile`;
- ou no llama.cpp: `llama-server -m arquivo.gguf --port 8080` e escolha o backend `/v1/completions`.

**Contagem de tokens.** Para o GPT-2 a contagem é exata (tiktoken `gpt2`). Para outros
modelos não há tokenizer local: o preset moderno estima 3 caracteres por token, o que conta
tokens a mais e deixa margem para o prompt não passar do `num_ctx`. O painel de depuração
mostra a contagem real do backend ao lado da estimada.

### Formato do prompt: texto puro ou chat

Em **Configurações → Formato do prompt**:

| Formato | O que o modelo recebe |
|---|---|
| Texto puro (como em 2019) | A narrativa como um texto só, para continuar: contexto, memória, abertura, `> You ...` e resultados. Ollama: `/api/generate` com `raw: true`. Padrão do Classic 2019 e do modelo base moderno. |
| Chat com instrução | Mensagens: uma instrução de sistema editável, seguida do contexto permanente e da memória, e a história como conversa. A instrução padrão e os pedidos internos acompanham o idioma escolhido. Ollama: `/api/chat`; OpenAI, Claude e 9router: a mesma conversa estruturada. Padrão dos presets de chat local, Qwen 3.5 Narrativa, Wayfarer e chat por API. |

A instrução padrão parte da recomendada pelo Wayfarer 2 ("You're a masterful storyteller and
gamemaster. Write in second person present tense...") e acrescenta as regras do harness:
continuar a história depois da ação, um ou dois parágrafos, nunca escrever as ações ou falas do
jogador, nunca começar uma linha com `>`, sem comentários, títulos ou markdown. O preset
Qwen 3.5 Narrativa usa uma instrução própria, com regras de continuidade e agência do jogador.
Em Português direto, as instruções padrão são localizadas e o sistema inclui a orientação
para narrar em português brasileiro. Instruções personalizadas permanecem editáveis.

A conversa no modo chat:

```
[system]     instrução + "Story setting:" + contexto permanente + memória
[user]       (Start the story.)                         ← só com a abertura no contexto
[assistant]  abertura + a continuação gerada
[user]       > You open the door.                       ← Do/Say; Story: o texto; Continuar: (Continue the story.)
[assistant]  resultado do turno
...
[user]       a ação atual
```

- A seleção de turnos e o orçamento são os mesmos do texto puro (janela de turnos, abertura,
  limite de tokens); a contagem considera a instrução e a marca de cada mensagem.
- Na primeira geração, a mensagem pede para continuar a abertura exatamente de onde ela para.
- O pós-processamento é o mesmo (corte no `>`, frase incompleta, aspas...), assim como Raw
  Baseline, tradução, Strict Player Agency, Tentar de novo, Editar e Desfazer.
- O painel de depuração mostra as mensagens em blocos `[system]`, `[user]` e `[assistant]`, e o
  painel Contexto ganha a seção "Instrução (system)" no topo.
- Aventuras salvas antes da 0.6 abrem em texto puro.

**Raciocínio `<think>`.** Modelos com raciocínio (como o qwen3.5) às vezes escrevem
`<think>…</think>` antes da resposta. O pós-processamento remove esses blocos (e os de
`<thinking>`) antes de tudo; uma abertura sem fechamento corta dali até o fim, e um
fechamento solto descarta o que vem antes dele. Uma tag sem o `>` no fim do texto (`<think`,
quando o servidor parou no stop `>` da própria tag) também conta como abertura sem fechamento.
Por isso os presets em modo chat não mandam `>` no stop: o corte no `>` fica com o
pós-processamento. Quando o raciocínio estava no começo de uma continuação no meio da frase, o
espaço que separa a resposta do texto anterior é mantido. No modo chat o Ollama já recebe
`"think": false`.

### Tamanho mínimo da resposta

Em **Configurações → Geração**: "Tamanho mínimo" (palavras; 0 = desligado) e "Continuações
automáticas" (máximo, padrão 2). Quando uma resposta aceita tem menos palavras que o mínimo, o
jogo gera uma continuação do **mesmo turno**, com seed nova, e junta ao texto:

- texto puro: o prompt é o original + o texto aceito até agora;
- chat: as mesmas mensagens + a resposta parcial (assistente) + `(Continue.)` (usuário).

A continuação passa pelo pós-processamento, pelo Strict Player Agency e pelas mesmas checagens de
repetição de uma resposta (frase repetida no texto unido, parecida demais com o resultado anterior
ou com o próprio texto já aceito); uma continuação reprovada é descartada. Para se vier vazia ou
for descartada, se o backend der erro (o texto já aceito fica), se o prompt da continuação mais
o `num_predict` não couber no `num_ctx`, ou depois do número máximo de continuações; uma resposta que continua curta é aceita assim mesmo, com uma nota. As
continuações aparecem no painel de depuração (seed e texto) e a saída bruta delas fica no turno,
depois de `[continuação automática N]`. O Classic 2019 deixa o mínimo em 0, como em 2019.

## Provedores de API: OpenAI, Claude e 9router

Em **Modelos → Provedores de API** você cola a chave e clica em **Salvar**. O jogo testa
a conexão e lista os modelos. Depois, em **Nova aventura** ou em **Configurações**, escolha o
backend e o modelo **numa lista**, sem precisar saber o nome exato. "Outro (digitar)…" aceita
qualquer nome.

| Provedor | Endereço padrão | Chave |
|---|---|---|
| OpenAI | `https://api.openai.com/v1` | obrigatória (platform.openai.com) |
| Claude (Anthropic) | `https://api.anthropic.com` | obrigatória (console.anthropic.com) |
| 9router | `http://localhost:20128/v1` | a do painel do 9router, se ele pedir |
| `/v1/completions` | `http://127.0.0.1:8080/v1` | opcional |

- As chaves ficam em `%APPDATA%\AI Dungeon Classic\providers.json`, criptografadas com a proteção
  de dados do Windows (DPAPI): só o seu usuário, nesta máquina, consegue lê-las. Elas nunca
  vão para os saves, para a exportação nem de volta para a interface. Sem chave salva, valem
  as variáveis `OPENAI_API_KEY`, `ANTHROPIC_API_KEY` e `NINEROUTER_API_KEY`.
- Essas APIs só têm modo de **chat**. Com o preset de API (formato "Chat com instrução"), o jogo
  manda a conversa estruturada: a instrução de sistema, as ações como mensagens do usuário e a
  história como respostas do assistente (veja "Formato do prompt"). No formato "Texto puro", a
  história inteira vai numa mensagem só, com uma instrução de narrador fixa. Nos dois casos a
  resposta passa pelo mesmo pós-processamento dos modelos locais. Não é o "texto puro" de 2019:
  é uma comparação com modelos de chat.
- Use o preset **Modelo de chat por API**, sugerido sozinho: prompt de até 6000 tokens, 30 turnos
  de memória e 1 nova tentativa. **OpenAI e Claude cobram por uso.**
- Modelos novos recusam alguns parâmetros (por exemplo, `temperature` ou `stop` nos modelos de
  raciocínio). Quando a API recusa um, o jogo tenta de novo sem ele e lembra disso.

## Jogar em português

O seletor **Idioma** está na barra abaixo da caixa de texto. Em **Nova aventura** e em
**Configurações**, use **Idioma da partida → Como jogar**. Há três caminhos:

| Opção | Como funciona |
|---|---|
| Inglês direto | Jogue diretamente em inglês, sem tradutor. |
| Português direto (sem tradutor) | Um modelo de chat, como o Qwen 3.5, recebe suas ações em português e narra em português brasileiro. Não usa Argos nem outro modelo para traduzir. |
| Português com Argos ou com modelo de IA | O jogo traduz português→inglês antes de gerar e inglês→português para exibir; você escolhe o tradutor. |

**Português direto:** selecione um modelo de chat e essa opção de idioma. O harness ajusta
a instrução de sistema e os pedidos de início/continuação. Em Nova aventura, escreva os
textos iniciais no idioma desejado; o modo direto os envia como estão. Trocar o idioma em
uma aventura existente **não reescreve o histórico**, o contexto ou a memória. Os novos
resultados usam o idioma escolhido, e o save registra separadamente os idiomas da ação e
da resposta. Tentar de novo conserva a ação anterior e gera a resposta no idioma atual.

### Tradução PT↔EN

O GPT-2 do AI Dungeon foi treinado em inglês. Com a tradução ligada, você escreve e lê em
português: novas entradas são traduzidas para inglês e as respostas para português. Em uma
aventura criada com tradução desde o início, o modelo recebe a história em inglês:

```
você escreve "empurro a laje com meu cajado"
  → português→inglês   "I push the slab with my staff"
  → formatador          "> You push the slab with your staff."
  → modelo (só inglês)  "You shove the slab away from the door..."
  → inglês→português    "Você empurra a laje para longe da porta..."   (o que aparece na tela)
```

- **Ligar:** escolha português com tradução no seletor de idioma. Ao ligar numa aventura
  em andamento, os trechos em inglês ganham tradução para exibição; os originais são preservados.
  Trechos já gerados em português direto continuam em português, inclusive no contexto do modelo.
- **Contexto, abertura e memória** podem ser escritos em português (marque "português" em "Os
  textos acima estão em"). O jogo guarda o original e manda a tradução ao modelo. Uma abertura
  que termina no meio da frase ("…você nota") continua incompleta em inglês ("…you notice").
- A tela traduz **parágrafos inteiros**, para uma continuação que começa no meio de uma frase não
  sair traduzida solta. As traduções ficam guardadas na aventura.
- **Texto original**, na barra de controles, mostra o texto que o modelo recebe; passar o
  mouse sobre um parágrafo traduzido também mostra o original.
- **Editar:** o texto em inglês é o que o modelo vê. Há também um campo "Reescrever em
  português", que é traduzido e substitui o inglês.
- O painel de depuração mostra a sua entrada original e a tradução enviada.

**Tradutores**

| Tradutor | Como é | Onde configurar |
|---|---|---|
| Local (Argos) | Modelos OPUS-MT pt-BR rodando no CTranslate2, na CPU, sem internet depois de baixados (uns 140 MB). Rápido: menos de 1 s por turno. Tradução literal. | Modelos → Tradutores → **Baixar tradutores** |
| Modelo de IA | Qualquer modelo do Ollama, da OpenAI, do Claude ou do 9router. Tradução mais natural, porém mais lenta (no Ollama local) ou paga. | Configurações → Tradução → "Modelo de IA", com backend e modelo |

Os modelos do tradutor local são do OPUS-MT (Tiedemann e Thottingal, EAMT 2020), licença
CC-BY 4.0, empacotados pelo Argos Translate. O jogo usa só o CTranslate2 e o sentencepiece,
sem o pacote `argostranslate`, que traria o PyTorch junto.

## Raw Baseline

Liga na caixa **Raw baseline** (ou em Configurações). Com ele ligado:

1. as gerações rodam **sem stop**, como em 2019: o modelo gera todos os tokens e o harness
   corta depois no `>`;
2. a saída bruta da **primeira tentativa** fica guardada no turno e aparece abaixo dele, em
   cinza, e no painel de depuração;
3. o resultado processado vem **da mesma amostra**. A comparação mostra só o efeito do
   harness: o corte no `>`, a frase incompleta, as aspas e, quando houve nova tentativa, o
   que teria saído sem ela.

A saída bruta nunca entra no contexto. Uma segunda chamada com a mesma seed não serviria:
nos testes, o Ollama devolveu textos diferentes para o mesmo prompt e a mesma seed. Por isso
o baseline vem da própria geração.

## Strict Player Agency (experimental)

Em **Configurações → Geração**. Desligado por padrão, como no original.

| Modo | O que faz |
|---|---|
| Desligado | Nada além do pós-processamento clássico. |
| Cortar | Corta o resultado a partir da primeira frase em que o modelo decide ou fala pelo jogador. Se isso for logo a primeira frase, gera de novo. |
| Gerar de novo | Rejeita o resultado e tenta outra seed. |

A detecção é uma heurística: `You say "..."` com uma fala que o jogador não escreveu, e
"you decide / choose / agree / refuse / promise / give up / abandon..." quando o verbo não
veio da ação do jogador. Em português direto, reconhece também padrões de fala como
`Você diz "..."` e algumas decisões em português. Frases de percepção, como "Você ouve
passos atrás da porta.", podem passar. Ela erra
nos dois sentidos e não garante que o modelo nunca decida pelo jogador; heurísticas
agressivas também podem piorar a narrativa.

## Como funciona

```
entrada do jogador
  → ActionFormatter   "\n> You open the door.\n"
  → ContextManager    contexto + memória + abertura + últimos 8 turnos + ação (≤ 900 tokens)
                      (modo chat: as mesmas partes viram mensagens, com a instrução de sistema)
  → backend           Ollama: POST /api/generate, raw: true  |  POST /v1/completions
                      (modo chat: Ollama POST /api/chat | OpenAI, Claude, 9router)
  → OutputProcessor   tira <think>, corta em ">", remove frase incompleta, trata aspas, remove ação inventada
                      (+ Strict Player Agency, se ligado)
  → validação         vazio? parecido demais com o anterior? frase repetida?  → nova tentativa (até 3, seed nova)
  → tamanho mínimo    curta demais? continua o mesmo turno (se ligado)
  → StoryEngine       só o resultado aceito entra na história
  → StorageManager    saves/<id>.json
```

| Módulo | Arquivo |
|---|---|
| OllamaClient | `app/backends/ollama.py` (interface genérica em `app/backends/base.py`) |
| Cliente `/v1/completions` | `app/backends/openai_compat.py` |
| ActionFormatter | `app/action_formatter.py` |
| ContextManager | `app/context_manager.py` |
| OutputProcessor | `app/output_processor.py` e `app/text_utils.py` |
| StoryEngine | `app/engine.py` e `app/story.py` |
| StorageManager | `app/storage.py` |
| ScenarioManager | `app/scenarios.py` |
| Configuração e presets | `app/config.py` |
| API HTTP | `app/server.py` |
| Interface | `web/` |
| Gerenciador do Ollama (inicia e encerra) | `app/ollama_manager.py` |
| Aba Modelos (baixar, listar, remover) | `app/model_library.py` |
| OpenAI, Claude e 9router | `app/backends/chat.py` |
| Chaves de API | `app/providers.py` e `app/secret_store.py` |
| Tradução PT↔EN | `app/translation/` |
| Janela própria (pywebview) | `desktop.py` |
| Empacotamento | `packaging/` e `build.bat` |

### Preset Classic 2019

| Parâmetro | Valor | Origem |
|---|---|---|
| temperature | 0.4 | `gpt2_generator.py` |
| top_k / top_p | 40 / 0.9 | `gpt2_generator.py` |
| num_predict | 60 | `gpt2_generator.py` |
| repeat_penalty | 1.1764 | `sample.py` multiplicava por 0.85 os logits já vistos (1/0.85) |
| repeat_last_n | 900 | o original penalizava todo o contexto |
| num_ctx | 1024 | contexto do GPT-2 (o Modelfile do `aidungeon` define 900; o harness sempre manda 1024) |
| stop | `>`, `<\|endoftext\|>` | o original gerava 60 tokens e cortava no `>` depois |
| turnos na memória | 8 | versão do lançamento (21/11/2019); a partir de 02/12/2019 o original usava 20 |
| abertura sai após | 2 turnos | `latest_result()` do original |
| novas tentativas | 3 | não existia no original (use 0 para o comportamento original) |
| formato do prompt | texto puro | `/api/generate` com `raw: true`, como o original |
| tamanho mínimo | 0 (desligado) | não existia no original |

A penalidade de repetição do Ollama não é idêntica à do original: para logits
positivos dá o mesmo efeito, mas o original tinha um bug que favorecia tokens
repetidos com logit negativo. Depois do top-k 40 isso quase nunca pesa.

### Diferenças em relação ao código original

Cada uma está marcada no código com um comentário `Diferença:`.

| Original | Aqui | Por quê |
|---|---|---|
| Cortava antes da aspa de fechamento em `says "Hi."` e depois apagava a fala inteira | O corte inclui a aspa de fechamento | Bug que destruía diálogos |
| Aspas ímpares: cortava a partir da última aspa | Se a fala termina em `.`, `!` ou `?`, fecha a aspa; senão corta | Preserva falas completas |
| Trocava `."` por `".` no resultado | Não troca | Alterava o texto sem motivo |
| `Say` não usava o marcador `>` (bug em `play.py`) | `> You say "..."` | Mesmo formato das ações |
| `Inspect it` ficava sem "You" (testava a letra I) | `You inspect it.` | Testa a primeira palavra |
| Conversão 1ª→2ª pessoa com regex sem escape | Troca por palavra, fora das aspas | Evitava barras invertidas no texto |
| Similaridade > 0.9: desfazia o turno e pedia outra ação | Gera de novo até 3 vezes | Configurável; 0 = original |
| Saída vazia: tentava de novo sem limite | Até 3 novas tentativas | Evita loop infinito |
| Sem controle de tokens | Orçamento de 900 tokens, removendo pares antigos inteiros | O Ollama cortaria o prompt sem avisar |
| Filtro de palavrões | Não existe | Fora do escopo |

## Testes

```powershell
.\.venv\Scripts\python.exe -m pytest
```

Os testes usam respostas simuladas do modelo (não precisam do Ollama). Cobrem conversão
para segunda pessoa, falas entre aspas, montagem do contexto, limite de tokens, corte no
`>`, frases incompletas, aspas, repetição, Retry, Undo, edição de turnos, memória,
cenários, salvamento, exportação, falhas do Ollama, o cliente `/v1/completions`, presets,
troca de modelo, Raw Baseline, Strict Player Agency, OpenAI/Claude/9router (com respostas
simuladas), chaves criptografadas, a tradução, o modo chat (montagem das mensagens, `/api/chat`,
painel Contexto), o tamanho mínimo, a remoção do `<think>` e o preset Qwen 3.5 Narrativa
(janela maior, orçamento, persistência, migração e limite de 150 tokens). Também cobrem
português direto, ações sem tradução, instruções localizadas, troca de idioma e Retry com
histórico em idiomas distintos. O modo remoto é testado sem abrir porta na rede (o
servidor da rede local é simulado ou abre só em 127.0.0.1): pareamento, a guarda de acesso,
rotas só do PC, vários aparelhos na mesma aventura (revisões, recusa de operações
desatualizadas, Parar de outro aparelho, reconexão) e o layout de celular. O assistente de
aventura é testado com modelos simulados: o formato da proposta, a validação e os limites, a
correção automática, aplicar e desfazer, propostas desatualizadas, a conversa salva, a
instrução que ele recebe, o contexto no Ollama e a fila atrás da narração. Se o Node estiver
instalado, várias funções do `web/app.js` rodam nele com um DOM simulado, e um
teste confere que a sugestão de preset do `web/app.js` é igual à do Python. Um teste usa o tradutor local de verdade se
ele estiver baixado.

## Variáveis de ambiente

| Variável | Padrão |
|---|---|
| `AIDC_MODEL` | `aidungeon` (modelo padrão das novas aventuras) |
| `AIDC_OLLAMA_URL` | `http://localhost:11434` |
| `AIDC_COMPAT_URL` | `http://127.0.0.1:8080/v1` (llama.cpp; KoboldCpp usa 5001, LM Studio 1234) |
| `AIDC_COMPAT_KEY` | sem chave |
| `AIDC_COMPAT_EXTRAS` | `1` (envia top_k e repeat_penalty; use `0` para servidores que recusam campos extras) |
| `AIDC_PORT` | `8000` (no app de desktop a porta é escolhida sozinha) |
| `AIDC_SAVES_DIR` | `saves` (app instalado: `%APPDATA%\AI Dungeon Classic\saves`) |
| `AIDC_OLLAMA_EXE` | caminho de um `ollama.exe` a usar quando o Ollama estiver fechado |
| `AIDC_OLLAMA_PREFER` | `bundled` força o Ollama embutido (para testar numa máquina que já tem Ollama) |
| `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `NINEROUTER_API_KEY` | chaves usadas quando não há uma salva em Provedores |
| `AIDC_DATA_DIR` | `%APPDATA%\AI Dungeon Classic` (chaves, tradutores, logs, modo remoto) |
| `AIDC_REMOTE_PORT` | `8765` (porta do modo remoto; ocupada, o jogo usa outra e avisa no painel) |
| `AIDC_REMOTE_HOST` | `0.0.0.0` (todas as redes; `127.0.0.1` testa o modo remoto só nesta máquina) |

`start.bat --check` só verifica o Ollama; `start.bat --no-browser` não abre o navegador.

## Limitações

- O pós-processamento não garante que o modelo nunca decida pelo jogador. Ele corta o
  que vem depois do `>` e a última linha com "you ask"/"you say", como o original; o
  Strict Player Agency é só uma heurística.
- A contagem de tokens é exata só para o GPT-2; para os outros modelos é uma estimativa
  conservadora.
- O pós-processamento nasceu para o inglês e o formato `> You ...` do AI Dungeon. O modo
  português direto inclui suporte a ações e a padrões básicos de agência em português;
  a checagem continua heurística, sem compreensão semântica completa.
- No modo chat a contagem de tokens não vê o template do modelo: as marcas `[system]`,
  `[user]` e `[assistant]` fazem as vezes dele na estimativa.
- As tentativas rejeitadas aparecem no painel de depuração, mas não são salvas.
- Um turno editado guarda o prompt e a resposta bruta da geração original (para estudo);
  só o texto processado é substituído.
- Uma aventura apagada vai para a Lixeira do Windows. Se não der (fora do Windows, por
  exemplo), ela vai para a pasta `saves\.apagadas`.
- OpenAI, Claude e 9router foram testados com respostas simuladas; a conexão real depende da
  sua chave (use **Testar** em Provedores).
- O tradutor local é literal: às vezes troca palavras ("goblin" → "duende") ou erra
  expressões. Nomes próprios podem ser traduzidos.
- O modo remoto não tem criptografia (HTTP na rede local) e só aceita o endereço IP do PC:
  `http://nome-do-pc.local:8765` não funciona. O segredo de pareamento fica em texto puro no
  `remote.json`.
- O Parar vale para o jogo inteiro: se for apertado no exato instante em que uma geração
  termina e outra começa, ele interrompe a nova.
- O assistente de aventura foi testado com modelos simulados. Com modelos de verdade, a
  qualidade depende do modelo: os pequenos podem perguntar demais ou errar o formato da
  proposta (o jogo pede correção, e nada muda sem você aplicar).
- A conversa de criação com IA é lembrada por aparelho: começar no PC e continuar no celular
  não acontece sozinho. Uma resposta do assistente por vez em cada página.
- A estimativa de tokens do assistente por API conta caracteres; o provedor conta com o
  tokenizador dele, então o valor cobrado varia um pouco.
