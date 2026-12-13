"""Mudo automático das caixas do PC.

O loopback do WASAPI captura o som antes do volume e do mudo do Windows. Por isso dá para
silenciar as caixas do PC sem afetar a transmissão: ouvir o PC e o celular ao mesmo tempo,
com ~100 ms de diferença, soa como eco.
"""

import logging

log = logging.getLogger("ecoa")


def endpoint_volume():
    """Controle de volume da saída padrão do Windows (pycaw)."""
    from pycaw.pycaw import AudioUtilities

    alto_falantes = AudioUtilities.GetSpeakers()
    if hasattr(alto_falantes, "EndpointVolume"):
        return alto_falantes.EndpointVolume
    from ctypes import POINTER, cast  # versões antigas do pycaw

    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import IAudioEndpointVolume

    interface = alto_falantes.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(interface, POINTER(IAudioEndpointVolume))


class MudoDoPC:
    """Silencia as caixas do PC enquanto houver alguém ouvindo e restaura o estado original no fim."""

    def __init__(self, ativo: bool):
        self.vol = None
        self.mudo_original = None
        if ativo:
            try:
                self.vol = endpoint_volume()
            except Exception as e:  # sem saída de áudio padrão, por exemplo
                log.warning("Não foi possível controlar o volume do PC: %s", e)

    def atualizar(self, ouvintes: int) -> None:
        if not self.vol:
            return
        if ouvintes and self.mudo_original is None:
            self.mudo_original = self.vol.GetMute()
            self.vol.SetMute(1, None)
            log.info("Caixas do PC silenciadas enquanto houver alguém ouvindo")
        elif not ouvintes and self.mudo_original is not None:
            self.vol.SetMute(self.mudo_original, None)
            self.mudo_original = None
            log.info("Som das caixas do PC restaurado")
