# Projeto: Ecoa — Celular como caixa de som do PC via navegador — Guia de Execução

> **Nota:** este é o plano original, escrito antes dos testes no iPhone. Alguns pontos mudaram
> na Etapa 0: não há HTTPS nem AudioWorklet (caminho A), e o modo padrão passou a ser WebRTC.
> O que vale hoje está em [`decisoes.md`](decisoes.md).

> Documento de especificação para o Claude Code.
> Objetivo: um servidor leve que roda no PC (Windows), captura todo o som que a máquina
> está tocando e o transmite pela rede local para uma página web. Qualquer dispositivo
> (iPhone, Android, notebook) abre a página e passa a funcionar como caixa de som,
> com **o menor atraso possível**, para que filmes e séries continuem sincronizados com
> a imagem no PC.
>
> "Ecoa" é um nome provisório. Troque à vontade.
>
> **Este documento é um passo a passo.** A Parte A é material de referência (consulte
> sempre que precisar). A Parte B são as etapas de implementação, em ordem. Execute
> uma etapa por vez, validando o checkpoint antes de avançar.

---

## Como usar este documento

1. Leia a **Parte A** inteira antes de começar. Ela explica *por que* cada escolha
   técnica existe, e quase todas giram em torno de latência.
2. A **Etapa 0 é obrigatória e decide a arquitetura do player**. Ela existe porque o
   Safari do iPhone tem restrições que só se confirmam testando no aparelho.
3. Execute as etapas da **Parte B** em ordem. Ao fim de cada uma, confira o
   **Checkpoint**. Só avance se ele passar.
4. Decisões não especificadas aqui: escolha a opção mais simples e registre em
   `docs/decisoes.md` com uma linha de justificativa.
5. Commits no padrão Conventional Commits, em português, no mínimo um por etapa.

---

# PARTE A — Referência

## A1. O problema em uma frase

O vídeo aparece no PC instantaneamente, mas o som precisa ser capturado, enviado pelo
Wi-Fi e tocado no celular. Esse caminho **sempre** tem atraso. O objetivo do projeto é
mantê-lo abaixo do ponto em que as pessoas percebem a voz fora da boca.

## A2. Metas de latência

Referência: recomendação ITU-R BT.1359. Em média, as pessoas **começam a perceber** o
som atrasado em relação à imagem por volta de **125 ms**, e o consideram
**inaceitável** a partir de cerca de **185 ms**. (Som *adiantado* é percebido bem antes,
a partir de ~45 ms, mas isso não acontece aqui: o som sempre chega depois.)

| Métrica (ponta a ponta: som sai do Windows → sai do alto-falante do celular) | Meta |
|---|---|
| Latência típica em Wi-Fi 5 GHz | **≤ 80 ms** |
| Latência máxima aceitável | **≤ 120 ms** |
| Cortes audíveis (underruns) em 2 h de filme | **0 a 2** |
| Deriva de sincronia ao longo de 2 h | **≤ 10 ms** (corrigida automaticamente) |
| Uso de CPU do servidor no PC | **< 3 %** |

Orçamento aproximado de onde vão esses 80 ms:

| Trecho | Estimativa |
|---|---|
| Captura WASAPI loopback (período do Windows) | ~10 ms |
| Empacotamento (blocos de 10 ms) | ~10 ms |
| Rede local Wi-Fi | 2–15 ms (com picos) |
| Buffer anti-oscilação no navegador (ajustável) | 30–50 ms |
| Saída de áudio do celular (`baseLatency` + `outputLatency`) | 5–20 ms |

**Fones Bluetooth no celular destroem essa meta**: eles somam 150–300 ms sozinhos. O uso
pensado é o alto-falante do aparelho ou fone com fio. A página deve avisar isso.

## A3. Arquitetura

```
┌──────────────────────── PC (Windows) ────────────────────────┐
│                                                              │
│  Filme/série toca normalmente (VLC, navegador, app)          │
│        │                                                     │
│        ▼                                                     │
│  Saída padrão do Windows ──► WASAPI loopback (captura)       │
│                                   │  PCM 48 kHz, estéreo     │
│                                   ▼                          │
│                         Servidor Ecoa (Python, asyncio)      │
│                          • fatia em blocos de 10 ms          │
│                          • fila curta por cliente            │
│                          • HTTP: entrega a página            │
│                          • WebSocket: envia o áudio          │
└───────────────────────────────┬──────────────────────────────┘
                                │  Wi-Fi local (sem internet)
          ┌─────────────────────┼─────────────────────┐
          ▼                     ▼                     ▼
      iPhone (Safari)     Android (Chrome)      Notebook
      página do Ecoa      página do Ecoa        página do Ecoa
      • buffer pequeno e adaptativo
      • correção de deriva de relógio
      • Web Audio → alto-falante
```

Princípio que guia tudo: **em nenhum ponto o áudio pode se acumular**. Se um cliente
fica para trás, descartam-se blocos antigos em vez de enfileirá-los. Áudio atrasado é
pior que um corte de 10 ms.

## A4. Stack tecnológica

**Servidor (PC)**
- Python 3.12, `asyncio`
- `aiohttp`: serve a página estática e o WebSocket na mesma porta
- `PyAudioWPatch`: fork do PyAudio com suporte a **WASAPI loopback**, que captura o som
  do Windows **sem precisar de cabo virtual**
- `numpy`: conversão float32 → int16 e downmix de 5.1 para estéreo
- `qrcode`: imprime no terminal um QR code com o endereço da página
- `cryptography`: gera certificado autoassinado, se a Etapa 0 decidir por HTTPS
- (Etapa 6) `pystray` para ícone na bandeja e `PyInstaller` para gerar um `.exe`

**Cliente (navegador)**
- HTML + JavaScript puro, **sem framework e sem etapa de build**. A página é pequena e
  precisa carregar instantaneamente.
- Web Audio API: `AudioContext` com `AudioWorklet` (caminho A) ou agendamento de
  `AudioBufferSourceNode` (caminho B). A Etapa 0 decide.

**Por que PCM cru e não Opus/MP3?**
Estéreo 48 kHz em 16 bits dá ~1,5 Mbit/s. Isso é nada para um Wi-Fi local, e PCM cru
tem **zero atraso de codec** e zero CPU para codificar/decodificar. Compressão fica como
melhoria futura, só para redes fracas (ver A11).

**Por que WebSocket e não WebRTC?**
WebSocket dá controle total do buffer, que é exatamente onde se ganha ou se perde
latência, e o servidor fica trivial. WebRTC (via `aiortc`) usa UDP e lida melhor com
perda de pacotes, mas traz uma pilha muito mais pesada, codec Opus obrigatório e um
buffer interno do navegador que não controlamos bem no Safari. Fica como **plano C** se o
TCP do WebSocket se mostrar instável no Wi-Fi.

## A5. Protocolo

Tudo passa por **um único WebSocket** em `/ws`.

**Mensagens de controle (texto, JSON)**

| Direção | Tipo | Campos | Quando |
|---|---|---|---|
| servidor → cliente | `hello` | `sampleRate`, `channels`, `frameSamples`, `version` | ao conectar |
| servidor → cliente | `ping` | `t` (relógio monotônico do servidor, µs) | a cada 1 s |
| cliente → servidor | `pong` | `t` (ecoado) | resposta ao ping |
| cliente → servidor | `stats` | `bufferMs`, `targetMs`, `underruns`, `drops`, `rate`, `latencyMs` | a cada 2 s |

O `ping`/`pong` dá o tempo de ida e volta (RTT). A estimativa de latência mostrada ao
usuário é `RTT/2 + buffer atual + baseLatency + outputLatency + ~20 ms` (captura e
empacotamento).

**Blocos de áudio (binário)**

```
offset  tamanho  campo
0       4        seq        uint32 little-endian, incrementa a cada bloco
4       8        captureUs  uint64 LE, relógio monotônico do servidor na captura
12      N        pcm        int16 LE intercalado (L R L R ...)
```

Bloco padrão: 10 ms = 480 amostras × 2 canais × 2 bytes = **1.920 bytes de PCM**.
O cliente usa `seq` para detectar blocos perdidos ou descartados.

## A6. Captura no Windows (servidor)

- Usar **WASAPI loopback no dispositivo de saída padrão**. Ele captura a mistura final
  de tudo o que o Windows está tocando.
- O formato vem do próprio dispositivo (normalmente float32, 48 kHz, 2 canais).
  Converter para int16. Se houver mais de 2 canais, fazer downmix para estéreo.
  **Não reamostrar no servidor**: envie a taxa nativa no `hello`.
- **Pegadinha conhecida:** o loopback **para de entregar dados** quando nada está
  tocando. Isso gera buracos e bagunça o relógio do cliente. Solução simples: o servidor
  abre um stream de saída tocando **silêncio** no mesmo dispositivo, o que mantém o
  loopback sempre ativo.
- Se o usuário trocar o dispositivo de saída padrão do Windows (plugar fone, HDMI), o
  servidor deve detectar e reabrir a captura.
- A captura roda em uma thread própria (callback do PyAudio) e entrega blocos para o
  loop `asyncio` via `loop.call_soon_threadsafe`.

## A7. Distribuição (servidor)

- Cada cliente tem uma **fila própria limitada** (ex.: 5 blocos = 50 ms). Fila cheia →
  descarta o bloco **mais antigo** e conta um `drop`.
- Desligar o algoritmo de Nagle (`TCP_NODELAY`) no socket, para cada bloco sair na hora.
- Um cliente lento nunca pode atrasar os outros nem a captura.
- Clientes desconectados são removidos sem afetar o resto.

## A8. Reprodução (cliente) — o coração do projeto

### Buffer adaptativo
- **Alvo inicial (`targetMs`)**: 40 ms. Ao conectar, acumula até o alvo antes de tocar.
- **Underrun** (buffer < 5 ms): toca silêncio, conta o evento, volta a acumular até o
  alvo e **aumenta o alvo em 10 ms** (até no máximo 150 ms).
- **Estabilidade**: depois de 30 s sem underrun, **reduz o alvo em 5 ms** (até o mínimo
  configurado, padrão 30 ms).
- **Excesso** (buffer > alvo + 60 ms, ex.: rajada depois de uma travada do Wi-Fi):
  descarta blocos para voltar ao alvo **de uma vez**. Em filme, voltar à sincronia rápido
  é melhor que "acelerar" o som por vários segundos.
- Um controle na página, **"Menos atraso ↔ Mais estável"**, define o alvo mínimo.

### Correção de deriva de relógio
O cristal do PC e o do celular nunca batem exatamente. Uma diferença típica de 50 ppm
dá ~3 ms por minuto, ou **~360 ms ao fim de um filme de 2 h**. Sem correção, a sincronia
vai se perdendo devagar.
- Medir o nível médio do buffer (média móvel de alguns segundos).
- Ajustar a taxa de leitura entre **0,995 e 1,005** (±0,5 %) com um controlador
  proporcional simples, para manter o buffer no alvo. Variações desse tamanho são
  inaudíveis.

### Caminho A — `AudioWorklet` + ring buffer (preferido)
- O thread principal recebe os blocos do WebSocket e os escreve num ring buffer
  (`SharedArrayBuffer` se disponível, senão via `port.postMessage`).
- O worklet consome 128 amostras por chamada, lendo com interpolação linear na taxa
  ajustada pela correção de deriva.
- É o caminho de menor latência e sem cliques entre blocos.
- **Exige contexto seguro (HTTPS)** para `audioWorklet` existir fora de `localhost`.

### Caminho B — agendamento de `AudioBufferSourceNode` (alternativa sem HTTPS)
- Cada bloco vira um `AudioBuffer` agendado com `start(quando)` em sequência exata.
- A deriva é corrigida com `playbackRate` (0,995–1,005).
- Funciona em HTTP puro, mas pode gerar pequenos cliques nas emendas e roda no thread
  principal, que é mais sensível a travadas da página.

### Detalhes obrigatórios do navegador
- **O áudio só começa após um toque**: botão grande "Conectar e ouvir" cria/retoma o
  `AudioContext`. Regra de todos os navegadores móveis.
- Criar o contexto com `new AudioContext({ sampleRate, latencyHint: "interactive" })`.
  Se o navegador recusar a taxa, reamostrar no cliente.
- **iPhone no modo silencioso**: o Web Audio fica mudo com a chave lateral em silencioso.
  Usar `navigator.audioSession.type = "playback"` quando existir (Safari recente) e
  mostrar um aviso quando não existir.
- **Tela apagando**: o Safari suspende o áudio quando a tela bloqueia ou a aba vai para
  segundo plano. Usar a Screen Wake Lock API (`navigator.wakeLock`, exige HTTPS). Sem
  HTTPS, recorrer ao truque de um vídeo mudo em loop.
- Volume na página via `GainNode`. Os botões físicos do celular também funcionam.
- Reconexão automática do WebSocket com espera crescente (0,5 s, 1 s, 2 s… até 5 s).

## A9. HTTPS na rede local

Várias APIs que o player quer (`AudioWorklet`, Wake Lock) só existem em **contexto
seguro**. Endereços como `http://192.168.0.10:8765` não contam como seguros. Opções:

| Opção | Como | Atrito |
|---|---|---|
| Certificado autoassinado | Servidor gera na 1ª execução; o celular aceita o aviso "conexão não privada" uma vez | Baixo, mas **precisa confirmar na Etapa 0 que o WebSocket `wss://` funciona no Safari depois disso** |
| `mkcert` + instalar a CA no iPhone | Ajustes → Geral → Sobre → Ajustes de Confiança de Certificados | Médio, feito uma vez por aparelho |
| Sem HTTPS (caminho B) | Nada a fazer | Zero, mas player inferior e sem Wake Lock |

## A10. Rede, firewall e segurança

- O servidor escuta em `0.0.0.0` numa porta fixa (padrão **8765**), só na rede local.
  Não há nenhum componente na internet.
- Na primeira execução o Firewall do Windows pergunta: liberar **apenas para redes
  privadas**. A rede Wi-Fi precisa estar marcada como *Privada* no Windows.
- Ao iniciar, o servidor imprime o endereço e um **QR code**. O QR inclui um **token
  aleatório** (`?t=...`) gerado a cada execução. Conexões sem token válido são
  recusadas, para que visitas na mesma rede não ouçam seu PC sem querer.
- Wi-Fi de **5 GHz**, PC de preferência **no cabo de rede**. O modo de economia de
  energia do Wi-Fi do celular pode agrupar pacotes e gerar picos. O fluxo contínuo de
  áudio costuma manter o rádio acordado, mas isso entra nos testes.

## A11. Fora do escopo (por enquanto)

- Transmissão pela internet (só rede local).
- Sincronizar vários celulares entre si como um sistema multi-room. Cada cliente é
  independente; ver "Ideias futuras".
- Compressão (Opus via WebCodecs) para redes fracas.
- Servidor em macOS/Linux. A arquitetura permite, mas o MVP é só Windows.
- Contornar proteções de áudio (DRM) de qualquer app.
- Transmitir vídeo.

## A12. Estrutura de pastas esperada

```
ecoa/
├── server/
│   ├── __main__.py      # CLI: python -m server --porta 8765 --buffer 40 --https
│   ├── capture.py       # WASAPI loopback + stream de silêncio + troca de dispositivo
│   ├── broadcast.py     # filas por cliente, descarte, TCP_NODELAY
│   ├── web.py           # rotas aiohttp: /, /ws, /static, /teste-sync
│   ├── certs.py         # certificado autoassinado (se HTTPS)
│   └── config.py        # porta, token, alvo de buffer, caminhos
├── web/
│   ├── index.html       # botão Conectar, status, volume, controle de latência
│   ├── player.js        # WebSocket, buffer adaptativo, deriva, estatísticas
│   ├── worklet.js       # processador do AudioWorklet (caminho A)
│   ├── sync-test.html   # flash + bip para calibrar (Etapa 5)
│   └── style.css
├── spikes/              # protótipos da Etapa 0 (descartáveis)
├── tests/
├── requirements.txt
├── DECISIONS.md
└── README.md
```

---

# PARTE B — Passo a Passo de Implementação

## Etapa 0 — Provas de conceito (decide a arquitetura)

Protótipos rápidos em `spikes/`, sem capricho. O objetivo é **responder perguntas**, não
produzir código final.

1. **Captura**: script que grava 10 s do som do Windows via WASAPI loopback em `.wav`.
   Tocar um vídeo do YouTube enquanto isso e ouvir o arquivo.
2. **Player HTTP (caminho B)**: servidor mínimo que manda um tom ou o loopback por
   WebSocket e página que agenda `AudioBufferSourceNode`. Testar **no iPhone**.
3. **Player HTTPS (caminho A)**: mesmo teste com certificado autoassinado + `wss://` +
   `AudioWorklet`. Confirmar no iPhone que, depois de aceitar o aviso de certificado, o
   WebSocket conecta.
4. Em ambos, verificar no iPhone: modo silencioso, tela bloqueando, troca de aba.
5. **Medir a latência** do jeito simples: abrir no PC um vídeo com flash e bip, filmar
   com **outro** celular a tela do PC e o iPhone tocando, e contar os quadros entre o
   flash e o som (a 30 fps, cada quadro ≈ 33 ms; a 240 fps em câmera lenta, ≈ 4 ms).

**Decisão (registrar em `docs/decisoes.md`):**
- HTTPS + Worklet funcionou bem no iPhone → **caminho A**, com HTTPS por padrão.
- HTTPS deu problema no Safari → **caminho B** em HTTP.
- Latência ou cortes inaceitáveis por causa do TCP no Wi-Fi → avaliar **WebRTC (plano C)**
  antes de seguir.

**Checkpoint:** WAV capturado soa correto; som tocou no iPhone por pelo menos um dos
caminhos; latência medida e anotada; decisão registrada.

## Etapa 1 — Fundação do projeto

- Criar `ecoa/` com a estrutura de A12, `requirements.txt`, `README.md` e `.gitignore`.
- `git init` e primeiro commit.
- CLI com `--porta`, `--buffer`, `--https`/`--http`, `--sem-token`.
- Servidor `aiohttp` servindo `web/index.html`.

**Checkpoint:** `python -m server` sobe, imprime o endereço da rede local, e a página
abre no celular.

## Etapa 2 — Captura e transmissão (MVP do servidor)

- `capture.py`: loopback no dispositivo padrão, conversão para int16, downmix, blocos de
  10 ms, stream de silêncio para manter o loopback ativo.
- `broadcast.py`: filas por cliente com descarte do mais antigo e `TCP_NODELAY`.
- `/ws`: envia `hello` e depois os blocos binários no formato de A5.
- Testes unitários: montagem/leitura do cabeçalho, downmix, política de descarte da fila.

**Checkpoint:** um cliente de teste em Python conecta, recebe ~100 blocos por segundo,
`seq` sem buracos com rede boa, CPU do servidor < 3 %.

## Etapa 3 — Player MVP (um dispositivo)

- `index.html` + `player.js` no caminho escolhido na Etapa 0, com **alvo de buffer fixo**
  (sem adaptação ainda).
- Botão "Conectar e ouvir", indicador de status (conectando / tocando / sem sinal),
  volume.
- Tratamento do modo silencioso do iPhone e da tela (A8).

**Checkpoint:** um episódio de série de 20 min assistido com o som no iPhone, sem cortes
frequentes, com latência medida ≤ 120 ms.

## Etapa 4 — Robustez

- Buffer adaptativo completo (A8): underrun, estabilidade, excesso.
- Correção de deriva por taxa de leitura.
- Reconexão automática e detecção de troca do dispositivo de saída no servidor.
- Vários clientes ao mesmo tempo (iPhone + Android + notebook).
- Envio de `stats` e log no servidor por cliente.

**Checkpoint:** filme de 2 h com no máximo 2 cortes audíveis e deriva final ≤ 10 ms
(conferir com o método de medição da Etapa 0 no começo e no fim); desligar e religar o
Wi-Fi do celular reconecta sozinho; 3 clientes simultâneos sem afetar uns aos outros.

## Etapa 5 — Sincronia para filmes

- Mostrar na página a **latência estimada** (fórmula em A5) e o estado do buffer.
- Página `/teste-sync`, aberta **no PC**: quadrado que pisca + bip a cada segundo. Quem
  olha a tela do PC e ouve o celular percebe na hora se está sincronizado.
- Dica de compensação no player de vídeo: mostrar "no VLC, ajuste o atraso de áudio para
  **−X ms**" (teclas J/K), com X = latência estimada. Áudio adiantado no VLC anula o
  atraso da rede.
- Aviso na página quando o navegador indicar saída Bluetooth (latência alta), se for
  detectável. Senão, aviso fixo no README e na página.

**Checkpoint:** com a compensação aplicada no VLC, o teste de flash + bip fica dentro de
±30 ms, medido por filmagem.

## Etapa 6 — Conforto de uso

- QR code no terminal com token (A10).
- Ícone na bandeja do Windows (`pystray`) com: endereço/QR, clientes conectados, sair.
- Executável único com PyInstaller e opção de iniciar com o Windows.
- Página instalável na tela inicial do celular (manifest PWA simples).

**Checkpoint:** em um PC sem Python, o `.exe` roda, mostra o QR, e o iPhone conecta
escaneando.

## Etapa 7 — Documentação e entrega

- `README.md` com: o que é, como instalar, como usar no iPhone/Android, firewall,
  dicas de rede, como calibrar com o VLC, limitações conhecidas.
- `docs/decisoes.md` completo.
- Tabela com as latências medidas nos aparelhos testados.

**Checkpoint:** alguém que não participou do projeto consegue usar seguindo só o README.

---

## Checklist de Aceitação Final

- [ ] Captura o som de qualquer app do Windows sem cabo virtual
- [ ] iPhone (Safari) e Android (Chrome) tocam pelo navegador, sem instalar app
- [ ] Latência típica ≤ 80 ms e máxima ≤ 120 ms em Wi-Fi 5 GHz (medida, não estimada)
- [ ] Filme de 2 h sem perder a sincronia (deriva ≤ 10 ms) e com no máximo 2 cortes
- [ ] Reconecta sozinho após queda de Wi-Fi
- [ ] Vários dispositivos ao mesmo tempo, independentes
- [ ] Acesso protegido por token; nada exposto fora da rede local
- [ ] Página mostra latência estimada e dica de compensação no VLC
- [ ] CPU do servidor < 3 %
- [ ] `.exe` funcional e README completo

## Regras de Trabalho

- **Latência é o requisito número 1.** Qualquer mudança que adicione buffer, fila ou
  processamento precisa justificar quantos milissegundos custa.
- Nada de acumular áudio: em dúvida, descarte.
- Toda medição de latência relevante vai para uma tabela no README, com aparelho, rede
  e método.
- Testar **no iPhone de verdade** a cada etapa do player. Simulador e desktop não
  reproduzem as restrições do Safari móvel.
- Sem frameworks no front-end e sem etapa de build.
- Commits no padrão Conventional Commits, em português, uma linha, no mínimo um por
  etapa.

## Decisões já tomadas (não precisam ser perguntadas)

- Windows primeiro; servidor em Python.
- Captura por WASAPI loopback (`PyAudioWPatch`), sem cabo virtual.
- Transporte por WebSocket com PCM 16 bits cru, blocos de 10 ms.
- Página única em JavaScript puro, servida pelo próprio servidor na mesma porta.
- Só rede local, com token no endereço.
- Buffer adaptativo no cliente com alvo inicial de 40 ms e correção de deriva por taxa.
- O caminho do player (A ou B) e o uso de HTTPS **são decididos na Etapa 0**, com base em
  testes no iPhone.

## Ideias futuras

- **Plano C (WebRTC)** se o WebSocket sofrer no Wi-Fi.
- **Opus via WebCodecs** para redes fracas ou muitos clientes.
- **Multi-room sincronizado**: todos os aparelhos com o mesmo atraso, usando o relógio do
  servidor (`captureUs`) e uma latência-alvo comum.
- **Atrasar o vídeo automaticamente**: um app de player próprio no PC que já aplica a
  latência medida, sem precisar mexer no VLC.
- Servidor para macOS (ScreenCaptureKit) e Linux (monitor do PulseAudio/PipeWire).
