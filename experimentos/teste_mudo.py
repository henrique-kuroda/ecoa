"""O loopback continua capturando com o Windows no mudo ou com volume baixo?

Toca um tom baixinho e mede o nível capturado em três situações, restaurando o volume no fim.
É o teste que justifica o mudo automático das caixas do PC.

Uso (na raiz do repositório):
    python experimentos/teste_mudo.py
"""

import sys
import time
from pathlib import Path

import numpy as np
import pyaudiowpatch as pa

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from captura_wav import tocar_tom  # noqa: E402
from ecoa.captura import Captura  # noqa: E402
from ecoa.volume import endpoint_volume  # noqa: E402


def medir(segundos: float = 1.5) -> float:
    blocos: list[bytes] = []
    cap = Captura(lambda pcm, _t: blocos.append(pcm))
    cap.iniciar()
    p = pa.PyAudio()
    tom = tocar_tom(p)
    time.sleep(segundos)
    tom.stop_stream(); tom.close(); p.terminate()
    cap.parar()
    a = np.frombuffer(b"".join(blocos[20:]), dtype=np.int16).astype(np.float32) / 32768
    return float(np.sqrt(np.mean(a**2))) if len(a) else 0.0


def main():
    vol = endpoint_volume()
    mudo_original = vol.GetMute()
    nivel_original = vol.GetMasterVolumeLevelScalar()
    try:
        vol.SetMute(0, None)
        print(f"Normal (volume {nivel_original:.0%}):  RMS {medir():.4f}")
        vol.SetMute(1, None)
        print(f"Windows no mudo:          RMS {medir():.4f}")
        vol.SetMute(0, None)
        vol.SetMasterVolumeLevelScalar(0.05, None)
        print(f"Volume em 5%:             RMS {medir():.4f}")
    finally:
        vol.SetMasterVolumeLevelScalar(nivel_original, None)
        vol.SetMute(mudo_original, None)
        print("Volume restaurado.")


if __name__ == "__main__":
    main()
