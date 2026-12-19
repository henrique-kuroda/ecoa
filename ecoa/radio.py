"""Modo "tela desligada": o som vai como uma rádio de internet, um stream contínuo por HTTP.

Navegadores de celular encerram conexões WebRTC pouco depois que a tela apaga (o Chrome do
Android corta em cerca de 1 minuto). Um <audio> tocando um stream comum é tratado como música:
continua com a tela desligada e ganha controles na tela de bloqueio. O preço é mais atraso,
porque o navegador guarda um pouco do stream antes de tocar.

Formatos:
  wav — PCM cru, 1,5 Mbit/s. O Chrome lê o stream em blocos de 32 KB; com PCM cada bloco tem
        só ~170 ms de som, então o atraso fica baixo. Padrão.
  mp3 — 192 kbit/s, para navegadores que não tocam WAV em stream. Cada bloco de 32 KB tem
        ~1,4 s de som, então o atraso fica maior.
"""

import asyncio
import struct

import av
import numpy as np

from .reforco import Reforco

KBPS = 192
FILA_MAX = 25  # pedaços de 10–24 ms: até ~250 ms esperando a rede antes de descartar


def cabecalho_wav(taxa: int) -> bytes:
    """Cabeçalho WAV de um stream sem fim: os tamanhos vão no máximo, como fazem as rádios."""
    canais, bits = 2, 16
    bloco = canais * bits // 8
    return (b"RIFF" + struct.pack("<I", 0xFFFFFFFF) + b"WAVE"
            + b"fmt " + struct.pack("<IHHIIHH", 16, 1, canais, taxa, taxa * bloco, bloco, bits)
            + b"data" + struct.pack("<I", 0xFFFFFFFF))


class OuvinteRadio:
    """Um ouvinte do stream, com reforço de volume (e codificador MP3) próprios."""

    def __init__(self, taxa: int, formato: str = "wav"):
        self.taxa = taxa
        self.formato = formato
        self.reforco = Reforco(taxa)
        self.fila: asyncio.Queue[bytes] = asyncio.Queue(maxsize=FILA_MAX)
        self.descartes = 0
        self.cod = None
        if formato == "mp3":
            self._abrir_mp3()

    @property
    def tipo(self) -> str:
        return "audio/mpeg" if self.formato == "mp3" else "audio/wav"

    def inicio(self) -> bytes:
        return cabecalho_wav(self.taxa) if self.formato == "wav" else b""

    def _abrir_mp3(self) -> None:
        self.cod = av.CodecContext.create("libmp3lame", "w")
        self.cod.sample_rate = self.taxa
        self.cod.layout = "stereo"
        self.cod.format = "s16p"
        self.cod.bit_rate = KBPS * 1000
        self.pts = 0

    def empurrar(self, pcm: bytes) -> None:
        """Recebe um bloco s16 estéreo intercalado e enfileira o que sair dele no formato do stream."""
        pcm = self.reforco.processar(pcm)
        if self.cod is None:
            self._enfileirar(pcm)
            return
        dados = np.frombuffer(pcm, dtype=np.int16).reshape(1, -1)
        quadro = av.AudioFrame.from_ndarray(dados, format="s16", layout="stereo")
        quadro.sample_rate = self.taxa
        quadro.pts = self.pts
        self.pts += dados.shape[1] // 2
        saida = b"".join(bytes(p) for p in self.cod.encode(quadro))
        if saida:
            self._enfileirar(saida)

    def _enfileirar(self, dados: bytes) -> None:
        if self.fila.full():
            self.fila.get_nowait()
            self.descartes += 1
        self.fila.put_nowait(dados)
