"""Etapa 0: o loopback continua capturando com o Windows no mudo ou com volume baixo?

Toca um tom baixinho e mede o nível capturado em três situações, restaurando o volume no fim.
"""

import time

import numpy as np
import pyaudiowpatch as pa
from pycaw.pycaw import AudioUtilities

from captura_wav import tocar_tom
from loopback import Captura


def endpoint_volume():
    alto_falantes = AudioUtilities.GetSpeakers()
    if hasattr(alto_falantes, "EndpointVolume"):
        return alto_falantes.EndpointVolume
    from ctypes import POINTER, cast

    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import IAudioEndpointVolume

    interface = alto_falantes.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(interface, POINTER(IAudioEndpointVolume))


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
