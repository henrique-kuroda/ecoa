"""Reforço de volume por ouvinte: ganho com limitador de picos.

Filmes e vídeos mal mixados costumam ter o diálogo baixo. Só aumentar o ganho faz os picos
(explosões, música) passarem do máximo e distorcerem. Aqui o som sobe até `ganho` vezes e,
quando um bloco tem um pico que passaria do teto, o ganho cai na hora e volta devagar,
como num limitador de estúdio. Com o reforço desligado o áudio passa intacto.
"""

import math

import numpy as np

REFORCO_MAX = 4.0               # +12 dB
TETO = 10 ** (-1 / 20)          # -1 dBFS: folga para o Opus não estourar na decodificação
SOLTURA_S = 0.4                 # tempo para o ganho voltar depois de um pico


class Reforco:
    def __init__(self, taxa: int, ganho: float = 1.0):
        self.taxa = taxa
        self.ganho = 1.0        # pedido pelo ouvinte
        self.atual = 1.0        # aplicado de fato (fica abaixo do pedido logo depois de um pico)
        self.definir(ganho)

    def definir(self, ganho) -> None:
        try:
            g = float(ganho)
        except (TypeError, ValueError):
            return
        if math.isfinite(g):
            self.ganho = min(REFORCO_MAX, max(1.0, g))

    def processar(self, pcm: bytes) -> bytes:
        """Recebe e devolve um bloco s16 estéreo intercalado."""
        if self.ganho == 1.0 and self.atual == 1.0:
            return pcm
        x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32).reshape(-1, 2) / 32768
        pico = float(np.abs(x).max())
        # Maior ganho que este bloco aguenta sem passar do teto. Nunca abaixo de 1: o original não estoura.
        limite = max(1.0, TETO / pico) if pico > 0 else self.ganho
        alvo = min(self.ganho, limite)
        if alvo < self.atual:
            novo = alvo                                      # ataque: na hora
        else:
            passo = 1 - math.exp(-len(x) / self.taxa / SOLTURA_S)
            novo = self.atual + (alvo - self.atual) * passo  # soltura: devagar
            if abs(novo - alvo) < 1e-3:
                novo = alvo
        rampa = np.minimum(np.linspace(self.atual, novo, len(x), dtype=np.float32), limite)
        self.atual = novo
        y = np.clip(x * rampa[:, None], -1.0, 32767 / 32768)
        return (y * 32768).astype(np.int16).tobytes()
