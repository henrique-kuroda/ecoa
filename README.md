# Ecoa

**Transforme qualquer celular em caixa de som do seu PC, pelo navegador.**

O Ecoa roda no Windows, captura todo o som que o PC está tocando e transmite pela rede local. No celular basta abrir um endereço (ou apontar a câmera para o QR code), sem instalar app e sem configurar nada. Foi feito para assistir filmes e séries com o som saindo do celular, então o foco é **atraso baixo e constante**.

> **Status: protótipo.** Funciona e é usável, mas ainda está na fase de provas de conceito. Veja [Limitações](#limitações).

*English summary: Ecoa streams your Windows PC audio to any browser on the local network (WebRTC/Opus, ~75–150 ms latency), turning phones into wireless speakers. No app, no HTTPS setup on the phone. Docs are in Portuguese.*

## Como funciona

```mermaid
flowchart LR
    A[Som do Windows] -->|WASAPI loopback| B[Servidor Python]
    B -->|WebRTC · Opus por UDP| C[Navegador do celular]
    B -.->|tela desligada: stream WAV/MP3 por HTTP| C
    B -.->|alternativa: WebSocket · PCM| C
```

- **Captura sem cabo virtual**: usa o loopback do WASAPI, que grava o que sai na saída de áudio padrão.
- **WebRTC por padrão**: o áudio vai em Opus por UDP. Se um pacote se perde no Wi-Fi, o navegador disfarça aqueles 20 ms e segue. Por TCP, um pacote perdido segurava todos os seguintes e virava buracos de até 700 ms.
- **Sem eco**: enquanto alguém estiver ouvindo, as caixas do PC ficam no mudo (a captura não é afetada), e a página aberta no próprio PC não toca o som.
- **Sem HTTPS**: tudo roda em HTTP na rede local, então o celular não precisa instalar certificado.

## Requisitos

- Windows 10 ou 11
- [Python](https://www.python.org/downloads/) 3.11 ou mais novo (testado no 3.13)
- PC e celular **na mesma rede** (o PC pode estar no cabo)
- No celular, qualquer navegador atual: Safari, Chrome, Firefox

## Como usar

### Jeito fácil

1. Baixe o projeto (botão **Code → Download ZIP** no GitHub) e extraia.
2. Dê dois cliques em **`iniciar.bat`**. Na primeira vez ele prepara o ambiente, o que leva cerca de um minuto.
3. Se o Windows perguntar sobre o firewall, **permita o acesso em redes privadas**. Sem isso o celular não alcança o PC.
4. O navegador do PC abre uma página com um **QR code**. Aponte a câmera do celular para ele e toque no botão de play.

### Pelo terminal

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m ecoa
```

| Opção | O que faz |
|---|---|
| `--porta 8765` | Porta HTTP (padrão 8765) |
| `--fonte tom` | Transmite um bip contínuo de 440 Hz em vez do som do PC, para testar |
| `--nao-mutar-pc` | Não coloca as caixas do PC no mudo enquanto alguém ouve |
| `--sem-navegador` | Não abre a página do QR code ao iniciar |
| `--log` | Salva o log em `logs/` |
| `-v` | Mostra no terminal as estatísticas de rede de cada ouvinte |

## Sincronia com o vídeo

Todo som transmitido chega um pouco atrasado: cerca de **75–150 ms** no Wi-Fi, conforme a rede e o aparelho. A partir de ~125 ms dá para notar a voz descolada da boca. Como o atraso do Ecoa fica constante, dá para compensar no player:

- **VLC**: cada toque na tecla **J** adianta o áudio em 50 ms. Comece com 2 toques (−100 ms) e ajuste.
- A página do celular mostra o **atraso estimado**. O link **Teste de sincronia** na página do PC pisca a tela e apita ao mesmo tempo, para conferir de ouvido.

Nos **Ajustes** da página dá para fixar o buffer: menos buffer dá menos atraso e mais cortes; mais buffer, o contrário. No WebRTC o padrão é automático.

> Fones **Bluetooth** somam 150–300 ms por conta própria. Para filmes, prefira o alto-falante do celular ou fone com fio.

## Tocar com a tela do celular desligada

O modo padrão (WebRTC) para quando a tela do celular apaga: o Chrome do Android encerra a conexão cerca de 1 minuto depois, para economizar bateria. Para ouvir com a tela desligada, abra **Ajustes** e escolha **Tela desligada**. O som passa a ir como uma rádio de internet, que o celular trata como música: continua tocando com a tela apagada e aparece nos controles da tela de bloqueio.

O preço é mais atraso: **~300 ms** no Android (stream WAV) e por volta de **1 s** no iPhone (stream MP3, o formato que o Safari toca em stream). Para música, não faz diferença. Para filme, compense no player (no VLC, tecla **J**).

Se ainda assim parar, confira se a economia de bateria do celular não está pondo o navegador para dormir. No Samsung: Configurações → Bateria → Limites de uso em segundo plano.

## Som baixo

Se o filme ou vídeo estiver baixo mesmo com o celular no máximo, abra **Ajustes** na página e aumente o **Reforço de volume** (até 400%). O ganho é aplicado no PC, separado para cada aparelho. Um limitador segura os picos (explosões, música alta) para o som não distorcer: o volume desce na hora e volta devagar.

## Limitações

- **Só Windows**: a captura depende do WASAPI.
- **Sem senha**: qualquer aparelho na mesma rede que abrir o endereço ouve o som do PC. Use em redes de confiança (sua casa), não em Wi-Fi público.
- **iPhone**: o modo WebSocket foi testado por mais de 20 minutos (~120–140 ms de atraso, com cortes quando o Wi-Fi trava). O WebRTC foi validado no navegador do PC e ainda precisa de um teste longo no iPhone. Com a tela bloqueada, o som para nos modos WebRTC e WebSocket.
- **Tela desligada**: o modo foi validado no navegador do PC; ainda falta o teste com a tela apagada em Android e iPhone.
- O áudio surround vira estéreo (só frente esquerda e direita).

## Estrutura

```
ecoa/            servidor (python -m ecoa)
  captura.py     WASAPI loopback e tom de teste
  servidor.py    HTTP, WebRTC e WebSocket
  radio.py       stream WAV/MP3 do modo tela desligada
  reforco.py     reforço de volume com limitador, por ouvinte
  volume.py      mudo automático das caixas do PC
  web/           página do player e teste de sincronia
experimentos/    scripts de teste da captura e do mudo
docs/            plano original e registro de decisões
iniciar.bat      prepara o ambiente e inicia
```

Para entender as escolhas técnicas, comece por [`docs/decisoes.md`](docs/decisoes.md). O plano completo, com as etapas que faltam, está em [`docs/especificacao.md`](docs/especificacao.md).

## Licença

[MIT](LICENSE)
