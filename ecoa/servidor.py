"""Servidor do Ecoa: captura o som do Windows e transmite para a página web na rede local.

Três modos de transmissão, escolhidos pela página:
  WebRTC (padrão)  — Opus por UDP; o navegador cuida do jitter buffer e disfarça pacotes perdidos.
  Tela desligada   — MP3 contínuo por HTTP, como uma rádio; continua tocando com a tela apagada.
  WebSocket        — PCM cru em blocos de 10 ms por TCP, tocado numa linha do tempo fixa.

Uso (na raiz do repositório):
    python -m ecoa                 # transmite o som do Windows
    python -m ecoa --fonte tom     # transmite um tom de 440 Hz (para testar sem tocar nada)
    python -m ecoa --help
"""

import argparse
import asyncio
import datetime as dt
import fractions
import io
import json
import logging
import secrets
import socket
import struct
import sys
import time
import webbrowser
from pathlib import Path

import av
import numpy as np
import segno
from aiohttp import WSMsgType, web
from aiortc import MediaStreamTrack, RTCConfiguration, RTCPeerConnection, RTCSessionDescription

from .captura import Captura, FonteTom
from .radio import OuvinteRadio
from .reforco import Reforco
from .volume import MudoDoPC

WEB = Path(__file__).parent / "web"
LOGS = Path(__file__).parent.parent / "logs"
FILA_MAX = 5  # blocos de 10 ms: no máximo 50 ms acumulados por cliente
CABECALHO = struct.Struct("<IQ")  # seq uint32, captura_us uint64
SEM_CACHE = {"Cache-Control": "no-store"}

log = logging.getLogger("ecoa")


# ---------------------------------------------------------------- rede

def ips_locais() -> list[str]:
    """IPs deste PC na rede local, com o da rota padrão primeiro."""
    principal = None
    try:  # descobre a interface da rota padrão; "connect" em UDP não envia pacote nenhum
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            principal = s.getsockname()[0]
    except OSError:
        pass
    outros = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            outros.add(info[4][0])
    except OSError:
        pass
    # 127.x é o próprio PC e 169.254.x é endereço automático de placa sem rede: nenhum serve ao celular
    validos = sorted(ip for ip in outros if not ip.startswith(("127.", "169.254.")))
    if principal and not principal.startswith(("127.", "169.254.")):
        validos = [principal] + [ip for ip in validos if ip != principal]
    return validos


def apelido(req: web.Request) -> str:
    ua = req.headers.get("User-Agent", "")
    tipo = next((t for t in ("iPhone", "iPad", "Android", "Windows", "Mac", "Linux") if t in ua), "?")
    return f"{tipo}@{req.remote}"


# ---------------------------------------------------------------- distribuição

class Cliente:
    """Ouvinte pelo WebSocket. A fila curta descarta o bloco mais antigo para nunca acumular atraso."""

    def __init__(self, ws: web.WebSocketResponse, taxa: int):
        self.ws = ws
        self.reforco = Reforco(taxa)
        self.fila: asyncio.Queue[bytes] = asyncio.Queue(maxsize=FILA_MAX)
        self.descartes = 0
        self.local = False


class TrilhaAudio(MediaStreamTrack):
    """Faixa de áudio WebRTC alimentada pela captura. O aiortc codifica em Opus (quadros de 20 ms)."""

    kind = "audio"

    def __init__(self, taxa: int):
        super().__init__()
        self.taxa = taxa
        self.time_base = fractions.Fraction(1, taxa)
        self.fila: asyncio.Queue[bytes] = asyncio.Queue(maxsize=6)  # no máximo 60 ms
        self.pts = 0
        self.reforco = Reforco(taxa)

    def empurrar(self, pcm: bytes) -> None:
        if self.fila.full():
            self.fila.get_nowait()
        self.fila.put_nowait(pcm)

    async def recv(self) -> av.AudioFrame:
        pcm = self.reforco.processar(await self.fila.get())
        dados = np.frombuffer(pcm, dtype=np.int16).reshape(1, -1)  # s16 intercalado: (1, amostras*2)
        quadro = av.AudioFrame.from_ndarray(dados, format="s16", layout="stereo")
        quadro.sample_rate = self.taxa
        quadro.pts = self.pts
        quadro.time_base = self.time_base
        self.pts += dados.shape[1] // 2
        return quadro


class Transmissor:
    def __init__(self, loop: asyncio.AbstractEventLoop):
        self.loop = loop
        self.clientes: set[Cliente] = set()
        self.trilhas: set[TrilhaAudio] = set()
        self.radios: set[OuvinteRadio] = set()
        self.seq = 0

    def bloco_da_thread(self, pcm: bytes, captura_us: int) -> None:
        """Chamado pela thread de captura a cada 10 ms."""
        self.loop.call_soon_threadsafe(self._distribuir, pcm, captura_us)

    def _distribuir(self, pcm: bytes, captura_us: int) -> None:
        cabecalho = CABECALHO.pack(self.seq & 0xFFFFFFFF, captura_us)
        self.seq += 1
        for c in self.clientes:
            if c.local:
                continue
            if c.fila.full():
                c.fila.get_nowait()
                c.descartes += 1
            c.fila.put_nowait(cabecalho + c.reforco.processar(pcm))
        for t in self.trilhas:
            t.empurrar(pcm)
        for r in self.radios:
            r.empurrar(pcm)

    def ouvintes(self) -> int:
        return sum(1 for c in self.clientes if not c.local) + len(self.trilhas) + len(self.radios)


# ---------------------------------------------------------------- aplicação web

def criar_app(tx: Transmissor, fonte, *, urls: list[str], bloquear_local: bool,
              mudo: MudoDoPC) -> web.Application:
    locais = {"127.0.0.1", "::1", *(u.split("//")[1].split(":")[0] for u in urls)}
    conexoes_rtc: set[RTCPeerConnection] = set()
    reforcos: dict[str, Reforco] = {}  # WebRTC e rádio: a página muda o reforço depois de conectar

    def eh_local(req: web.Request) -> bool:
        # Tocar o som capturado no próprio PC faz ele voltar para a captura: eco infinito.
        return bloquear_local and req.remote in locais

    async def pagina(req: web.Request):
        log.debug("  página aberta por %s", apelido(req))
        return web.FileResponse(WEB / "index.html", headers=SEM_CACHE)

    async def sincronia(_req: web.Request):
        return web.FileResponse(WEB / "sincronia.html", headers=SEM_CACHE)

    async def info(req: web.Request):
        return web.json_response({"local": eh_local(req), "urls": urls, "fonte": fonte.nome_saida},
                                 headers=SEM_CACHE)

    async def qr(_req: web.Request):
        if not urls:
            raise web.HTTPNotFound()
        saida = io.BytesIO()
        segno.make(urls[0], error="m").save(saida, kind="svg", scale=6, border=2, dark="#000", light="#fff")
        return web.Response(body=saida.getvalue(), content_type="image/svg+xml", headers=SEM_CACHE)

    async def oferta_rtc(req: web.Request):
        nome = f"{apelido(req)} (WebRTC)"
        if eh_local(req):
            return web.json_response({"erro": "local"}, status=403)
        dados = await req.json()
        pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))  # só rede local: sem STUN/TURN
        conexoes_rtc.add(pc)
        trilha = TrilhaAudio(fonte.taxa)
        trilha.reforco.definir(dados.get("reforco", 1))
        id_trilha = secrets.token_urlsafe(12)
        reforcos[id_trilha] = trilha.reforco

        @pc.on("connectionstatechange")
        async def _estado():
            if pc.connectionState == "connected":
                tx.trilhas.add(trilha)
                mudo.atualizar(tx.ouvintes())
                log.info("+ %s conectou (ouvintes: %d)", nome, tx.ouvintes())
            elif pc.connectionState in ("failed", "closed") and pc in conexoes_rtc:
                conexoes_rtc.discard(pc)
                reforcos.pop(id_trilha, None)
                saiu = trilha in tx.trilhas
                tx.trilhas.discard(trilha)
                mudo.atualizar(tx.ouvintes())
                await pc.close()
                if saiu:
                    log.info("- %s saiu (ouvintes: %d)", nome, tx.ouvintes())

        await pc.setRemoteDescription(RTCSessionDescription(sdp=dados["sdp"], type=dados["type"]))
        pc.addTrack(trilha)
        await pc.setLocalDescription(await pc.createAnswer())
        return web.json_response({"sdp": pc.localDescription.sdp, "type": pc.localDescription.type,
                                  "id": id_trilha})

    async def mudar_reforco(req: web.Request):
        dados = await req.json()
        reforco = reforcos.get(str(dados.get("id")))
        if reforco is None:
            raise web.HTTPNotFound()
        reforco.definir(dados.get("ganho"))
        log.debug("  %s reforço %d%%", apelido(req), round(reforco.ganho * 100))
        return web.Response(status=204)

    async def radio(req: web.Request):
        if eh_local(req):
            raise web.HTTPForbidden()
        nome = f"{apelido(req)} (tela desligada, {req.match_info['formato']})"
        ouvinte = OuvinteRadio(fonte.taxa, req.match_info["formato"])
        resp = web.StreamResponse(headers={"Content-Type": ouvinte.tipo, **SEM_CACHE})
        await resp.prepare(req)
        await resp.write(ouvinte.inicio())
        sock = req.transport.get_extra_info("socket") if req.transport else None
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        ouvinte.reforco.definir(req.query.get("reforco", 1))
        id_radio = req.query.get("id") or secrets.token_urlsafe(12)
        reforcos[id_radio] = ouvinte.reforco
        tx.radios.add(ouvinte)
        mudo.atualizar(tx.ouvintes())
        log.info("+ %s conectou (ouvintes: %d)", nome, tx.ouvintes())
        try:
            while True:
                await resp.write(await ouvinte.fila.get())
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            tx.radios.discard(ouvinte)
            if reforcos.get(id_radio) is ouvinte.reforco:
                del reforcos[id_radio]
            mudo.atualizar(tx.ouvintes())
            log.info("- %s saiu (ouvintes: %d, descartes: %d)", nome, tx.ouvintes(), ouvinte.descartes)
        return resp

    async def stats(req: web.Request):
        log.debug("  %s %s", apelido(req), json.dumps(await req.json(), ensure_ascii=False))
        return web.Response(status=204)

    async def ws_handler(req: web.Request):
        ws = web.WebSocketResponse(heartbeat=None, max_msg_size=1 << 16)
        await ws.prepare(req)
        sock = req.transport.get_extra_info("socket") if req.transport else None
        if sock is not None:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

        nome = f"{apelido(req)} (WebSocket)"
        cli = Cliente(ws, fonte.taxa)
        cli.local = eh_local(req)
        await ws.send_str(json.dumps({"type": "hello", "sampleRate": fonte.taxa, "channels": 2,
                                      "frameSamples": fonte.amostras_bloco, "local": cli.local}))
        tx.clientes.add(cli)
        mudo.atualizar(tx.ouvintes())
        if not cli.local:
            log.info("+ %s conectou (ouvintes: %d)", nome, tx.ouvintes())

        async def enviar():
            while True:
                await ws.send_bytes(await cli.fila.get())

        async def pingar():  # mede a ida e volta da rede para a página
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
                elif dados.get("type") == "reforco":
                    cli.reforco.definir(dados.get("ganho"))
                    log.debug("  %s reforço %d%%", nome, round(cli.reforco.ganho * 100))
                elif dados.get("type") == "stats":
                    dados.pop("type")
                    dados["descartesServidor"] = cli.descartes
                    log.debug("  %s %s", nome, json.dumps(dados, ensure_ascii=False))
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            for t in tarefas:
                t.cancel()
            tx.clientes.discard(cli)
            mudo.atualizar(tx.ouvintes())
            if not cli.local:
                log.info("- %s saiu (ouvintes: %d)", nome, tx.ouvintes())
        return ws

    async def fechar_rtc(_app):
        await asyncio.gather(*(pc.close() for pc in list(conexoes_rtc)))

    app = web.Application()
    app.router.add_get("/", pagina)
    app.router.add_get("/sincronia", sincronia)
    app.router.add_get("/info", info)
    app.router.add_get("/qr.svg", qr)
    app.router.add_post("/offer", oferta_rtc)
    app.router.add_post("/reforco", mudar_reforco)
    app.router.add_get(r"/radio.{formato:wav|mp3}", radio)
    app.router.add_post("/stats", stats)
    app.router.add_get("/ws", ws_handler)
    app.on_shutdown.append(fechar_rtc)
    return app


# ---------------------------------------------------------------- execução

def argumentos() -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="python -m ecoa",
                                 description="Transmite o som do PC para qualquer navegador da rede local.")
    ap.add_argument("--porta", type=int, default=8765, help="porta HTTP (padrão: 8765)")
    ap.add_argument("--fonte", choices=["windows", "tom"], default="windows",
                    help="'windows' transmite o som do PC; 'tom' transmite um bip contínuo de teste")
    ap.add_argument("--nao-mutar-pc", action="store_true",
                    help="não silenciar as caixas do PC enquanto houver alguém ouvindo")
    ap.add_argument("--sem-navegador", action="store_true",
                    help="não abrir a página com o QR code no navegador do PC")
    ap.add_argument("--log", action="store_true", help="salvar o log em logs/ (com as estatísticas dos ouvintes)")
    ap.add_argument("-v", "--detalhes", action="store_true",
                    help="mostrar no terminal as estatísticas de rede de cada ouvinte a cada 2 s")
    return ap.parse_args()


def ignorar_conexao_resetada(loop: asyncio.AbstractEventLoop, contexto: dict) -> None:
    # No Windows, celular que some da rede (tela bloqueada, Wi-Fi caiu) gera um traceback
    # inofensivo de ConnectionResetError no asyncio. A desconexão já é tratada.
    if isinstance(contexto.get("exception"), ConnectionResetError):
        return
    loop.default_exception_handler(contexto)


async def rodar(args: argparse.Namespace) -> None:
    loop = asyncio.get_running_loop()
    loop.set_exception_handler(ignorar_conexao_resetada)
    tx = Transmissor(loop)
    do_windows = args.fonte == "windows"
    fonte = Captura(tx.bloco_da_thread) if do_windows else FonteTom(tx.bloco_da_thread)
    try:
        fonte.iniciar()
    except Exception as e:
        log.error("Não consegui capturar o som do Windows: %s", e)
        log.error("Confira se há uma saída de áudio padrão ativa (caixas ou fone) e tente de novo.")
        return
    mudo = MudoDoPC(ativo=do_windows and not args.nao_mutar_pc)

    urls = [f"http://{ip}:{args.porta}" for ip in ips_locais()]
    app = criar_app(tx, fonte, urls=urls, bloquear_local=do_windows, mudo=mudo)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, "0.0.0.0", args.porta).start()
    except OSError:
        log.error("A porta %d já está em uso. Feche o outro Ecoa ou use --porta.", args.porta)
        fonte.parar()
        await runner.cleanup()
        return

    log.info("Transmitindo: %s (%d Hz)", fonte.nome_saida, fonte.taxa)
    if urls:
        log.info("No celular (mesmo Wi-Fi), abra:  %s", urls[0])
        for u in urls[1:]:
            log.info("               ou, em outra rede:  %s", u)
    else:
        log.warning("Nenhuma rede local encontrada: conecte o PC ao Wi-Fi ou ao cabo.")
    log.info("Para encerrar, aperte Ctrl+C.")
    if not args.sem_navegador:
        webbrowser.open(f"http://localhost:{args.porta}")

    try:
        await asyncio.Event().wait()
    finally:
        mudo.atualizar(0)
        fonte.parar()
        await runner.cleanup()


def main() -> None:
    for fluxo in (sys.stdout, sys.stderr):
        fluxo.reconfigure(encoding="utf-8")
    args = argumentos()
    tela = logging.StreamHandler()
    tela.setLevel(logging.DEBUG if args.detalhes else logging.INFO)
    saidas: list[logging.Handler] = [tela]
    if args.log:
        LOGS.mkdir(exist_ok=True)
        saidas.append(logging.FileHandler(LOGS / f"ecoa-{dt.datetime.now():%Y%m%d-%H%M%S}.log", encoding="utf-8"))
    logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(message)s", datefmt="%H:%M:%S",
                        handlers=saidas)
    for barulhento in ("aioice", "aiortc", "aiohttp", "asyncio"):
        logging.getLogger(barulhento).setLevel(logging.WARNING)
    try:
        asyncio.run(rodar(args))
    except KeyboardInterrupt:
        pass
