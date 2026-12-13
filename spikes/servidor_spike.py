"""Etapa 0: servidor de teste que transmite o som do PC para o navegador.

Três caminhos para comparar no iPhone:
  A — WebSocket + AudioWorklet (exige HTTPS, porta 8766; descartado, mas mantido para comparação)
  B — WebSocket + agendamento de AudioBufferSourceNode (HTTP, porta 8765)
  C — WebRTC: Opus por UDP, jitter buffer do próprio navegador (HTTP, porta 8765)

Uso:
    python spikes/servidor_spike.py                # transmite o som do Windows
    python spikes/servidor_spike.py --fonte tom    # transmite um tom de 440 Hz (bom para ouvir cliques)
"""

import argparse
import asyncio
import datetime as dt
import fractions
import ipaddress
import json
import logging
import math
import socket
import ssl
import struct
import threading
import time
from pathlib import Path

import av
import numpy as np
from aiohttp import WSMsgType, web
from aiortc import MediaStreamTrack, RTCConfiguration, RTCPeerConnection, RTCSessionDescription
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from loopback import Captura

AQUI = Path(__file__).parent
WEB = AQUI / "web"
CERTS = AQUI / "certs"
FILA_MAX = 5  # blocos de 10 ms: no máximo 50 ms acumulados por cliente
CABECALHO = struct.Struct("<IQ")  # seq uint32, captura_us uint64

log = logging.getLogger("spike")


# ---------------------------------------------------------------- rede e certificado

def ips_locais() -> list[str]:
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:  # descobre a interface da rota padrão; UDP "connect" não envia pacote nenhum
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def _salvar_chave(caminho: Path, chave) -> None:
    caminho.write_bytes(chave.private_bytes(serialization.Encoding.PEM,
                                            serialization.PrivateFormat.PKCS8,
                                            serialization.NoEncryption()))


def certificados(ips: list[str]) -> ssl.SSLContext:
    """Cria uma CA local (instalada uma vez no celular) e um certificado de servidor assinado por ela.

    Certificado autoassinado aceito só pelo aviso do Safari não vale para o WebSocket; com a CA
    instalada e marcada como confiável no iPhone, a página e o wss:// passam a funcionar.
    """
    CERTS.mkdir(exist_ok=True)
    ca_crt, ca_key, ca_der = CERTS / "ca.crt", CERTS / "ca.key", CERTS / "ca.der"
    agora = dt.datetime.now(dt.timezone.utc)

    if not (ca_crt.exists() and ca_key.exists()):
        chave_ca = ec.generate_private_key(ec.SECP256R1())
        nome_ca = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"Ecoa CA local ({socket.gethostname()})")])
        cert_ca = (
            x509.CertificateBuilder()
            .subject_name(nome_ca).issuer_name(nome_ca)
            .public_key(chave_ca.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(agora - dt.timedelta(days=1))
            .not_valid_after(agora + dt.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=False, content_commitment=False,
                                         key_encipherment=False, data_encipherment=False,
                                         key_agreement=False, key_cert_sign=True, crl_sign=True,
                                         encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(chave_ca.public_key()), critical=False)
            .sign(chave_ca, hashes.SHA256())
        )
        ca_crt.write_bytes(cert_ca.public_bytes(serialization.Encoding.PEM))
        _salvar_chave(ca_key, chave_ca)
        log.info("CA local criada em %s", CERTS)
    cert_ca = x509.load_pem_x509_certificate(ca_crt.read_bytes())
    chave_ca = serialization.load_pem_private_key(ca_key.read_bytes(), password=None)
    ca_der.write_bytes(cert_ca.public_bytes(serialization.Encoding.DER))

    crt, key, marca = CERTS / "servidor.crt", CERTS / "servidor.key", CERTS / "ips.txt"
    assinatura = ",".join(ips)
    if not (crt.exists() and key.exists() and marca.exists() and marca.read_text() == assinatura):
        chave = ec.generate_private_key(ec.SECP256R1())
        sans = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
        sans += [x509.IPAddress(ipaddress.ip_address(ip)) for ip in ips]
        cert = (
            x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Ecoa")]))
            .issuer_name(cert_ca.subject)
            .public_key(chave.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(agora - dt.timedelta(days=1))
            .not_valid_after(agora + dt.timedelta(days=397))  # limite do iOS para servidor TLS
            .add_extension(x509.SubjectAlternativeName(sans), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False,
                                         key_encipherment=False, data_encipherment=False,
                                         key_agreement=False, key_cert_sign=False, crl_sign=False,
                                         encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(chave_ca.public_key()),
                           critical=False)
            .sign(chave_ca, hashes.SHA256())
        )
        crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + ca_crt.read_bytes())
        _salvar_chave(key, chave)
        marca.write_text(assinatura)
        log.info("Certificado do servidor gerado para %s", assinatura)

    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(crt, key)
    return ctx


# ---------------------------------------------------------------- volume do PC

class MudoDoPC:
    """Silencia as caixas do PC enquanto houver celular ouvindo (o loopback não é afetado)."""

    def __init__(self, ativo: bool):
        self.ativo = ativo
        self.vol = None
        self.mudo_original = None
        if ativo:
            from teste_mudo import endpoint_volume
            self.vol = endpoint_volume()

    def atualizar(self, ouvintes: int) -> None:
        if not self.vol:
            return
        if ouvintes and self.mudo_original is None:
            self.mudo_original = self.vol.GetMute()
            self.vol.SetMute(1, None)
            log.info("Caixas do PC silenciadas enquanto houver celular ouvindo")
        elif not ouvintes and self.mudo_original is not None:
            self.vol.SetMute(self.mudo_original, None)
            self.mudo_original = None
            log.info("Som das caixas do PC restaurado")


# ---------------------------------------------------------------- fontes de áudio

class FonteTom:
    """Gera 440 Hz em blocos de 10 ms num ritmo de relógio, imitando a captura."""

    def __init__(self, on_bloco, taxa: int = 48000):
        self.on_bloco, self.taxa = on_bloco, taxa
        self.amostras_bloco = taxa // 100
        self.nome_saida = "tom de 440 Hz"
        self._parar = threading.Event()

    def iniciar(self):
        threading.Thread(target=self._rodar, daemon=True).start()

    def _rodar(self):
        n, inicio, i = self.amostras_bloco, time.perf_counter(), 0
        while not self._parar.is_set():
            t = (np.arange(n) + i * n) / self.taxa
            onda = (np.sin(2 * math.pi * 440 * t) * 0.3 * 32767).astype(np.int16)
            self.on_bloco(np.repeat(onda[:, None], 2, axis=1).tobytes(), time.monotonic_ns() // 1000)
            i += 1
            espera = inicio + i * 0.01 - time.perf_counter()
            if espera > 0:
                time.sleep(espera)

    def parar(self):
        self._parar.set()


# ---------------------------------------------------------------- distribuição

class Cliente:
    def __init__(self, ws: web.WebSocketResponse, nome: str):
        self.ws, self.nome = ws, nome
        self.fila: asyncio.Queue[bytes] = asyncio.Queue(maxsize=FILA_MAX)
        self.descartes = 0
        self.local = False


class TrilhaAudio(MediaStreamTrack):
    """Faixa de áudio WebRTC alimentada pela captura. O aiortc codifica em Opus (blocos de 20 ms)."""

    kind = "audio"

    def __init__(self, taxa: int):
        super().__init__()
        self.taxa = taxa
        self.time_base = fractions.Fraction(1, taxa)
        self.fila: asyncio.Queue[bytes] = asyncio.Queue(maxsize=6)  # no máximo 60 ms
        self.pts = 0
        self.descartes = 0

    def empurrar(self, pcm: bytes) -> None:
        if self.fila.full():
            self.fila.get_nowait()
            self.descartes += 1
        self.fila.put_nowait(pcm)

    async def recv(self) -> av.AudioFrame:
        pcm = await self.fila.get()
        dados = np.frombuffer(pcm, dtype=np.int16).reshape(1, -1)  # s16 intercalado: (1, amostras*2)
        quadro = av.AudioFrame.from_ndarray(dados, format="s16", layout="stereo")
        quadro.sample_rate = self.taxa
        quadro.pts = self.pts
        quadro.time_base = self.time_base
        self.pts += dados.shape[1] // 2
        return quadro


class Transmissor:
    def __init__(self):
        self.clientes: set[Cliente] = set()
        self.trilhas: set[TrilhaAudio] = set()
        self.seq = 0
        self.loop: asyncio.AbstractEventLoop | None = None

    def bloco_da_thread(self, pcm: bytes, captura_us: int):
        """Chamado pela thread de captura."""
        if self.loop is not None:
            self.loop.call_soon_threadsafe(self._distribuir, pcm, captura_us)

    def _distribuir(self, pcm: bytes, captura_us: int):
        pacote = CABECALHO.pack(self.seq & 0xFFFFFFFF, captura_us) + pcm
        self.seq += 1
        for c in self.clientes:
            if c.local:
                continue
            if c.fila.full():
                c.fila.get_nowait()  # descarta o mais antigo: nunca acumular atraso
                c.descartes += 1
            c.fila.put_nowait(pacote)
        for t in self.trilhas:
            t.empurrar(pcm)


def apelido(ua: str) -> str:
    for chave in ("iPhone", "iPad", "Android", "Windows", "Mac"):
        if chave in ua:
            return chave
    return "?"


def criar_app(tx: Transmissor, fonte, *, locais: set[str], loopback: bool,
              mudo: MudoDoPC, porta_https: int) -> web.Application:
    def ouvintes() -> int:
        return sum(1 for c in tx.clientes if not c.local) + len(tx.trilhas)

    conexoes_rtc: set[RTCPeerConnection] = set()

    async def oferta_rtc(req: web.Request):
        nome = f"{apelido(req.headers.get('User-Agent', ''))}@{req.remote} (webrtc)"
        if loopback and req.remote in locais:
            log.info("  %s recusado: página no próprio PC", nome)
            return web.json_response({"erro": "local"}, status=403)
        dados = await req.json()
        pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        conexoes_rtc.add(pc)
        trilha = TrilhaAudio(fonte.taxa)

        async def encerrar():
            tx.trilhas.discard(trilha)
            mudo.atualizar(ouvintes())
            conexoes_rtc.discard(pc)
            await pc.close()

        @pc.on("connectionstatechange")
        async def _estado():
            log.info("  %s: %s", nome, pc.connectionState)
            if pc.connectionState == "connected":
                tx.trilhas.add(trilha)
                mudo.atualizar(ouvintes())
                log.info("+ conectou %s (ouvintes: %d)", nome, ouvintes())
            elif pc.connectionState in ("failed", "closed"):
                await encerrar()
                log.info("- saiu %s (ouvintes: %d)", nome, ouvintes())

        await pc.setRemoteDescription(RTCSessionDescription(sdp=dados["sdp"], type=dados["type"]))
        pc.addTrack(trilha)
        await pc.setLocalDescription(await pc.createAnswer())
        return web.json_response({"sdp": pc.localDescription.sdp, "type": pc.localDescription.type})

    async def stats_rtc(req: web.Request):
        dados = await req.json()
        log.info("  %s@%s (webrtc) %s", apelido(req.headers.get("User-Agent", "")), req.remote,
                 json.dumps(dados, ensure_ascii=False))
        return web.Response(status=204)

    async def fechar_rtc(_app):
        await asyncio.gather(*(pc.close() for pc in list(conexoes_rtc)))

    async def pagina(req: web.Request):
        log.info("  página aberta por %s@%s (%s)", apelido(req.headers.get("User-Agent", "")),
                 req.remote, req.scheme)
        return web.FileResponse(WEB / "index.html", headers={"Cache-Control": "no-store"})

    async def certificado_ca(req: web.Request):
        log.info("  certificado da CA baixado por %s", req.remote)
        return web.FileResponse(CERTS / "ca.der", headers={
            "Content-Type": "application/x-x509-ca-cert",
            "Content-Disposition": 'attachment; filename="ecoa-ca.crt"',
        })

    async def ws_handler(req: web.Request):
        ws = web.WebSocketResponse(heartbeat=None, max_msg_size=1 << 16)
        await ws.prepare(req)
        sock = req.transport.get_extra_info("socket") if req.transport else None
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        nome = f"{apelido(req.headers.get('User-Agent', ''))}@{req.remote} ({req.scheme})"
        cli = Cliente(ws, nome)
        # Tocar o som capturado no próprio PC faz ele voltar para a captura: eco infinito.
        cli.local = loopback and req.remote in locais
        await ws.send_str(json.dumps({"type": "hello", "sampleRate": fonte.taxa, "channels": 2,
                                      "frameSamples": fonte.amostras_bloco, "version": "spike",
                                      "local": cli.local, "httpsPort": porta_https}))
        tx.clientes.add(cli)
        mudo.atualizar(ouvintes())
        log.info("+ conectou %s%s (clientes: %d)", nome, " [no próprio PC: sem áudio]" if cli.local else "",
                 len(tx.clientes))

        async def enviar():
            while True:
                await ws.send_bytes(await cli.fila.get())

        async def pingar():
            while True:
                await ws.send_str(json.dumps({"type": "ping", "t": time.monotonic_ns() // 1000}))
                await asyncio.sleep(1)

        tarefas = [asyncio.create_task(enviar()), asyncio.create_task(pingar())]
        try:
            async for msg in ws:
                if msg.type != WSMsgType.TEXT:
                    continue
                dados = json.loads(msg.data)
                if dados.get("type") == "pong":
                    rtt = (time.monotonic_ns() // 1000 - dados["t"]) / 1000
                    await ws.send_str(json.dumps({"type": "rtt", "ms": rtt}))
                elif dados.get("type") == "stats":
                    dados.pop("type")
                    dados["descartesServidor"] = cli.descartes
                    log.info("  %s %s", nome, json.dumps(dados, ensure_ascii=False))
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            for t in tarefas:
                t.cancel()
            tx.clientes.discard(cli)
            mudo.atualizar(ouvintes())
            log.info("- saiu %s (clientes: %d)", nome, len(tx.clientes))
        return ws

    async def sync(_req):
        return web.FileResponse(WEB / "sync.html", headers={"Cache-Control": "no-store"})

    app = web.Application()
    app.router.add_get("/", pagina)
    app.router.add_get("/sync", sync)
    app.router.add_get("/ca.crt", certificado_ca)
    app.router.add_post("/offer", oferta_rtc)
    app.router.add_post("/stats-rtc", stats_rtc)
    app.on_shutdown.append(fechar_rtc)
    app.router.add_get("/ws", ws_handler)
    app.router.add_static("/static", WEB, append_version=False)
    return app


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--porta", type=int, default=8765)
    ap.add_argument("--porta-https", type=int, default=8766)
    ap.add_argument("--fonte", choices=["loopback", "tom"], default="loopback")
    ap.add_argument("--nao-mutar-pc", action="store_true",
                    help="não silenciar as caixas do PC enquanto houver celular ouvindo")
    args = ap.parse_args()

    tx = Transmissor()
    tx.loop = asyncio.get_running_loop()
    loopback = args.fonte == "loopback"
    fonte = Captura(tx.bloco_da_thread) if loopback else FonteTom(tx.bloco_da_thread)
    fonte.iniciar()
    mudo = MudoDoPC(ativo=loopback and not args.nao_mutar_pc)

    ips = ips_locais()
    locais = {"127.0.0.1", "::1", *ips}
    app = criar_app(tx, fonte, locais=locais, loopback=loopback, mudo=mudo, porta_https=args.porta_https)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", args.porta).start()
    await web.TCPSite(runner, "0.0.0.0", args.porta_https, ssl_context=certificados(ips)).start()

    log.info("Fonte: %s (%d Hz)", fonte.nome_saida, fonte.taxa)
    for ip in ips:
        log.info("Caminho B (HTTP):  http://%s:%d", ip, args.porta)
        log.info("Caminho A (HTTPS): https://%s:%d", ip, args.porta_https)
    try:
        await asyncio.Event().wait()
    finally:
        mudo.atualizar(0)
        fonte.parar()
        await runner.cleanup()


if __name__ == "__main__":
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    pasta_logs = AQUI / "logs"
    pasta_logs.mkdir(exist_ok=True)
    arquivo_log = pasta_logs / f"servidor-{dt.datetime.now():%Y%m%d-%H%M%S}.log"
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S",
                        handlers=[logging.StreamHandler(), logging.FileHandler(arquivo_log, encoding="utf-8")])
    for barulhento in ("aioice", "aiortc"):
        logging.getLogger(barulhento).setLevel(logging.WARNING)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
