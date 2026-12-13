# Decisões

Uma linha por decisão, com a justificativa. Mais recentes no fim.

## Etapa 0 — provas de conceito

- **Python 3.13 em vez de 3.12**: é o que está instalado e o PyAudioWPatch já tem wheel para ele.
- **WASAPI loopback funciona sem cabo virtual**: tom de 440 Hz capturado certo, 1 bloco a cada ~10 ms (maior intervalo 12,9 ms).
- **O loopback ignora o volume e o mudo do Windows** (testado com `experimentos/teste_mudo.py`): o servidor silencia as caixas do PC enquanto houver celular ouvindo e restaura ao fim. Ouvir PC e celular juntos, com ~130 ms de diferença, soa como eco.
- **Página aberta no próprio PC não recebe áudio**: tocar o som capturado no PC faz ele voltar para a captura e virar eco infinito, o que aconteceu no primeiro teste.
- **Wi-Fi do iPhone trava 40–140 ms a cada 15–30 s** (PC no cabo): RTT medido pelo ping do WebSocket. Buffer de 40–50 ms não segura; alvo inicial passou para 80 ms.
- **Linha do tempo fixa no player**: travamento vira silêncio curto, sem mudar a latência. Antes, cada travamento reiniciava o buffer e empurrava a latência, e o corte de rajada no reinício gerava uma cascata de cortes. Latência constante é o que permite compensar no VLC.
- **2º teste no iPhone (caminho B, alvo 100 ms)**: latência estável em ~138 ms e deriva corrigida (ajuste ~0 %), mas ~3 s de silêncio em 7,7 min, em 7 travamentos de 120 a 690 ms, um a cada 30–100 s. Travamentos desse tamanho batem com o TCP esperando retransmissão no Wi-Fi: um pacote perdido segura todos os seguintes. Isso aciona o plano C (WebRTC/UDP) previsto na Etapa 0.
- **Certificado autoassinado aceito pelo aviso do Safari não serviu**: a página HTTPS não conectou o áudio no iPhone.
- **Sem HTTPS**: instalar uma CA no iPhone é trabalho demais; o produto precisa funcionar só abrindo o endereço. O caminho A (AudioWorklet) sai, porque exige HTTPS; Wake Lock também.
- **Próximo teste: WebRTC (aiortc + Opus por UDP)**, que funciona em HTTP no Safari e não trava a fila inteira quando um pacote se perde.
- **3º teste no iPhone (WebSocket, 22 min, buffer 80–110 ms)**: ~16 s de silêncio somados, 3 ressincronizações e um pico de ida e volta de ~2 s no Wi-Fi. Confirma que o TCP sofre no Wi-Fi do iPhone.

## Versão pública (protótipo limpo)

- **WebRTC é o modo padrão** e o WebSocket fica como alternativa nos ajustes. No PC, o WebRTC conecta em ~1 s com buffer automático de ~30 ms e ~75 ms de atraso estimado. **Ainda falta o teste longo no iPhone.**
- **Uma porta só, só HTTP**: o código do HTTPS, da CA local e do caminho A (AudioWorklet) saiu. Está no histórico do Git, no primeiro commit.
- **Página aberta no PC mostra um QR code** com o endereço da rede local, e o servidor abre essa página sozinho ao iniciar. Abrir no celular passa a ser apontar a câmera.
- **Endereços 169.254.x ficam de fora**: são de placas de rede sem conexão e confundiam a escolha.
- **Log em arquivo só com `--log`** e estatísticas por ouvinte só com `-v`: o terminal mostra apenas quem entrou e saiu.
- **`iniciar.bat`** cria o ambiente na primeira vez e roda o servidor: dá para usar sem conhecer Python.
