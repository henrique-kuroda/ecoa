"""Fontes de áudio: o som do Windows (WASAPI loopback) ou um tom de teste.

As duas entregam blocos de 10 ms em int16 estéreo intercalado para um callback
on_bloco(pcm_bytes, captura_us).

A captura também abre um stream de saída tocando silêncio no mesmo dispositivo, porque o
loopback do WASAPI para de entregar dados quando nada está tocando.
"""

import math
import threading
import time

import numpy as np
import pyaudiowpatch as pa

MS_POR_BLOCO = 10


def achar_dispositivos(p: pa.PyAudio) -> tuple[dict, dict]:
    """Retorna (saída padrão, loopback correspondente)."""
    wasapi = p.get_host_api_info_by_type(pa.paWASAPI)
    saida = p.get_device_info_by_index(wasapi["defaultOutputDevice"])
    for lb in p.get_loopback_device_info_generator():
        if saida["name"] in lb["name"]:
            return saida, lb
    raise RuntimeError(f"Loopback não encontrado para a saída '{saida['name']}'")


class Captura:
    """Captura o loopback e chama on_bloco(pcm_bytes, captura_us) a cada 10 ms."""

    def __init__(self, on_bloco, manter_vivo: bool = True):
        self.on_bloco = on_bloco
        self.manter_vivo = manter_vivo
        self.p: pa.PyAudio | None = None
        self.stream_in = None
        self.stream_silencio = None
        self.taxa = 0
        self.canais_dev = 0
        self.amostras_bloco = 0
        self.nome_saida = ""
        self._acc = np.zeros((0, 2), dtype=np.int16)
        self._lock = threading.Lock()
        self.callbacks = 0
        self.maior_intervalo_ms = 0.0
        self._ultimo_cb = None

    def iniciar(self) -> None:
        self.p = pa.PyAudio()
        saida, lb = achar_dispositivos(self.p)
        self.nome_saida = saida["name"]
        self.taxa = int(lb["defaultSampleRate"])
        self.canais_dev = int(lb["maxInputChannels"])
        self.amostras_bloco = self.taxa * MS_POR_BLOCO // 1000

        if self.manter_vivo:
            canais_saida = int(saida["maxOutputChannels"])
            zeros_por_amostra = canais_saida * 2

            def cb_silencio(_dados, n, _info, _status):
                return (b"\x00" * (n * zeros_por_amostra), pa.paContinue)

            self.stream_silencio = self.p.open(
                format=pa.paInt16,
                channels=canais_saida,
                rate=self.taxa,
                output=True,
                output_device_index=saida["index"],
                frames_per_buffer=self.amostras_bloco,
                stream_callback=cb_silencio,
            )

        self.stream_in = self.p.open(
            format=pa.paInt16,
            channels=self.canais_dev,
            rate=self.taxa,
            input=True,
            input_device_index=lb["index"],
            frames_per_buffer=self.amostras_bloco,
            stream_callback=self._cb,
        )

    def _cb(self, dados, n, _info, _status):
        agora = time.perf_counter()
        if self._ultimo_cb is not None:
            self.maior_intervalo_ms = max(self.maior_intervalo_ms, (agora - self._ultimo_cb) * 1000)
        self._ultimo_cb = agora
        self.callbacks += 1

        a = np.frombuffer(dados, dtype=np.int16).reshape(-1, self.canais_dev)
        if self.canais_dev == 1:
            a = np.repeat(a, 2, axis=1)
        elif self.canais_dev > 2:
            a = a[:, :2]  # som surround: fica só com frente esquerda/direita

        captura_us = time.monotonic_ns() // 1000
        with self._lock:
            self._acc = np.concatenate([self._acc, a]) if len(self._acc) else a.copy()
            while len(self._acc) >= self.amostras_bloco:
                bloco = self._acc[: self.amostras_bloco]
                self._acc = self._acc[self.amostras_bloco :]
                self.on_bloco(bloco.tobytes(), captura_us)
        return (None, pa.paContinue)

    def parar(self) -> None:
        for s in (self.stream_in, self.stream_silencio):
            if s is not None:
                s.stop_stream()
                s.close()
        if self.p is not None:
            self.p.terminate()


class FonteTom:
    """Gera 440 Hz em blocos de 10 ms no ritmo do relógio, imitando a captura. Útil para testes."""

    def __init__(self, on_bloco, taxa: int = 48000):
        self.on_bloco, self.taxa = on_bloco, taxa
        self.amostras_bloco = taxa * MS_POR_BLOCO // 1000
        self.nome_saida = "tom de teste de 440 Hz"
        self._parar = threading.Event()

    def iniciar(self) -> None:
        threading.Thread(target=self._rodar, daemon=True).start()

    def _rodar(self) -> None:
        n, inicio, i = self.amostras_bloco, time.perf_counter(), 0
        while not self._parar.is_set():
            t = (np.arange(n) + i * n) / self.taxa
            onda = (np.sin(2 * math.pi * 440 * t) * 0.3 * 32767).astype(np.int16)
            self.on_bloco(np.repeat(onda[:, None], 2, axis=1).tobytes(), time.monotonic_ns() // 1000)
            i += 1
            espera = inicio + i * MS_POR_BLOCO / 1000 - time.perf_counter()
            if espera > 0:
                time.sleep(espera)

    def parar(self) -> None:
        self._parar.set()
