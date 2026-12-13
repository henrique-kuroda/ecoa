# Ecoa

Servidor no PC (Windows) que transmite o som da máquina para uma página web: qualquer celular na mesma rede abre o endereço e vira caixa de som, com o menor atraso possível para filmes e séries.

Ainda está na **Etapa 0** (provas de conceito). A especificação completa está em [PROJETO_ECOA_SPEAKER_WEB.md](PROJETO_ECOA_SPEAKER_WEB.md) e as decisões tomadas até aqui em [DECISIONS.md](DECISIONS.md).

## Rodar o protótipo

```bash
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python spikes\servidor_spike.py
```

No celular, abra `http://<IP do PC>:8765` e toque em **Caminho C (WebRTC)**. Enquanto houver alguém ouvindo, as caixas do PC ficam mudas.

Opções do servidor: `--fonte tom` (tom de teste de 440 Hz), `--nao-mutar-pc`, `--porta`.
