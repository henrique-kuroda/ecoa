# Decisões

Uma linha por decisão, com a justificativa. Mais recentes no fim.

## Etapa 0 — provas de conceito (em andamento)

- **Python 3.13 em vez de 3.12**: é o que está instalado e o PyAudioWPatch já tem wheel para ele.
- **WASAPI loopback funciona sem cabo virtual**: tom de 440 Hz capturado certo, 1 bloco a cada ~10 ms (maior intervalo 12,9 ms).
- **O loopback ignora o volume e o mudo do Windows** (testado com `spikes/teste_mudo.py`): o servidor silencia as caixas do PC enquanto houver celular ouvindo e restaura ao fim. Ouvir PC e celular juntos, com ~130 ms de diferença, soa como eco.
- **Página aberta no próprio PC não recebe áudio**: tocar o som capturado no PC faz ele voltar para a captura e virar eco infinito, o que aconteceu no primeiro teste.
- **Wi-Fi do iPhone trava 40–140 ms a cada 15–30 s** (PC no cabo): RTT medido pelo ping do WebSocket. Buffer de 40–50 ms não segura; alvo inicial passou para 80 ms.
- **Linha do tempo fixa no player**: travamento vira silêncio curto, sem mudar a latência. Antes, cada travamento reiniciava o buffer e empurrava a latência, e o corte de rajada no reinício gerava uma cascata de cortes. Latência constante é o que permite compensar no VLC.
- **2º teste no iPhone (caminho B, alvo 100 ms)**: latência estável em ~138 ms e deriva corrigida (ajuste ~0 %), mas ~3 s de silêncio em 7,7 min, em 7 travamentos de 120 a 690 ms, um a cada 30–100 s. Travamentos desse tamanho batem com o TCP esperando retransmissão no Wi-Fi: um pacote perdido segura todos os seguintes. Isso aciona o plano C (WebRTC/UDP) previsto na Etapa 0.
- **Certificado autoassinado aceito pelo aviso do Safari não serviu**: a página HTTPS não conectou o áudio no iPhone.
- **Sem HTTPS**: instalar uma CA no iPhone é trabalho demais; o produto precisa funcionar só abrindo o endereço. O caminho A (AudioWorklet) sai, porque exige HTTPS; Wake Lock também.
- **Próximo teste: WebRTC (aiortc + Opus por UDP)**, que funciona em HTTP no Safari e não trava a fila inteira quando um pacote se perde.
