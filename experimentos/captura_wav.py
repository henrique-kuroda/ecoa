"""Grava alguns segundos do som do Windows em WAV, para conferir se a captura funciona.

Uso (na raiz do repositório):
    python experimentos/captura_wav.py                 # grava o que estiver tocando
    python experimentos/captura_wav.py --tom-teste     # toca um tom de 440 Hz baixinho e confere se foi capturado
"""

import argparse
import math
import sys
import time
import wave
from pathlib import Path

import numpy as np
import pyaudiowpatch as pa

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ecoa.captura import Captura  # noqa: E402


def tocar_tom(p: pa.PyAudio, freq: float = 440.0, volume: float = 0.08):
    wasapi = p.get_host_api_info_by_type(pa.paWASAPI)
    saida = p.get_device_info_by_index(wasapi["defaultOutputDevice"])
    taxa = int(saida["defaultSampleRate"])
    canais = int(saida["maxOutputChannels"])
    fase = [0]

    def cb(_d, n, _i, _s):
        t = (np.arange(n) + fase[0]) / taxa
        fase[0] += n
        onda = (np.sin(2 * math.pi * freq * t) * volume * 32767).astype(np.int16)
        return (np.repeat(onda[:, None], canais, axis=1).tobytes(), pa.paContinue)

    return p.open(format=pa.paInt16, channels=canais, rate=taxa, output=True,
                  output_device_index=saida["index"], stream_callback=cb)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--segundos", type=float, default=10)
    ap.add_argument("--saida", default="captura.wav")
    ap.add_argument("--tom-teste", action="store_true")
    args = ap.parse_args()

    blocos: list[bytes] = []
    cap = Captura(lambda pcm, _t: blocos.append(pcm))
    cap.iniciar()
    print(f"Capturando '{cap.nome_saida}': {cap.taxa} Hz, {cap.canais_dev} canais, "
          f"blocos de {cap.amostras_bloco} amostras")

    p_tom = stream_tom = None
    if args.tom_teste:
        p_tom = pa.PyAudio()
        stream_tom = tocar_tom(p_tom)
        print("Tocando tom de teste de 440 Hz...")

    time.sleep(args.segundos)
    cap.parar()
    if stream_tom:
        stream_tom.stop_stream()
        stream_tom.close()
        p_tom.terminate()

    pcm = b"".join(blocos)
    caminho = Path(args.saida)
    with wave.open(str(caminho), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(cap.taxa)
        w.writeframes(pcm)

    a = np.frombuffer(pcm, dtype=np.int16).reshape(-1, 2).astype(np.float32) / 32768
    esperado = int(args.segundos * 1000 / 10)
    rms = float(np.sqrt(np.mean(a**2))) if len(a) else 0.0
    print(f"Blocos: {len(blocos)} (esperado ~{esperado}), callbacks: {cap.callbacks}, "
          f"maior intervalo entre callbacks: {cap.maior_intervalo_ms:.1f} ms")
    print(f"RMS: {rms:.4f} ({'com som' if rms > 1e-4 else 'SILÊNCIO'})")
    if len(a) > cap.taxa:
        trecho = a[-cap.taxa:, 0]
        espectro = np.abs(np.fft.rfft(trecho * np.hanning(len(trecho))))
        freq = np.argmax(espectro[20:]) + 20  # resolução de 1 Hz com 1 s de áudio
        print(f"Frequência dominante no último segundo: {freq} Hz")
    print(f"Arquivo salvo em {caminho.resolve()}")


if __name__ == "__main__":
    main()
