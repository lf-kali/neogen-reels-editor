"""Motor gráfico das camadas: HTML num Chromium sem tela (Playwright), com fundo transparente.

Contrato da página (o corpo JS de cada camada define):

    window.CAMADA = {fps: 30, largura: 1080, altura: 1920, totalQuadros: N,
                     render(q) { ... desenha o quadro q no <svg id="palco"> ... },
                     estaticoAPartir: q0}   // opcional: do quadro q0 em diante nada muda

O servidor monta a página com as fontes (base64), o kit.js e a logo, abre num contexto novo
sem rede e sem disco, e manda os quadros em PNG para o ffmpeg (WebM VP9 com transparência).

Travas (o corpo é escrito pelo Claude e roda no servidor):
- rede: tudo que não for data: ou about: é abortado; WebSocket não conecta; service worker bloqueado;
  WebRTC e WebTransport (UDP, fora do alcance do route) saem da página antes do corpo rodar, o Chromium
  sobe sem UDP fora de proxy e sem resolver nome nenhum (host-resolver-rules);
- o Chromium roda com --no-sandbox (padrão do Playwright; o sandbox pede namespaces que o Cloud Run
  não garante). Risco aceito: o corpo é escrito pelo Claude, sem rede, e uma fuga do renderer precisaria
  de uma falha do próprio Chromium;
- corpo até 2 MB, até 900 quadros, 30 s para abrir a página, 2 s por render(q) (10 s por print do quadro)
  e 300 s no render inteiro (o worker de trabalhos é um só: um render lento não pode prender a fila);
- memória: o heap do V8 tem teto (--max-old-space-size) e um vigia soma a memória privada (RssAnon) dos
  processos do Chromium a cada 0,2 s; passou de MEMORIA_MB, mata o navegador e devolve erro. Sem isso,
  um corpo com bug (array crescendo, ArrayBuffer gigante) derrubaria a única instância do Cloud Run;
- o corpo não vai num <script> da página: roda pelo CDP (Runtime.evaluate) com tempo máximo,
  então um loop infinito, no corpo ou no render, é interrompido e vira erro claro;
- erro de página (pageerror) vira erro da ferramenta, com a primeira mensagem.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable

from . import video

MAX_CORPO = 2 * 1024 * 1024
MAX_QUADROS = 900
ABRIR_S = 30.0
QUADRO_S = 2.0
RENDER_S = 300.0
# Entra no hash: mudar a codificação do WebM (ou o motor) refaz os renders em cache.
VERSAO_RENDER = "vp9-crf30-realtime-1"
MEMORIA_MB = 1536  # memória privada somada dos processos do Chromium (o serviço tem 4 GiB)
HEAP_MB = 512
ARGS_CHROMIUM = (
    f"--js-flags=--max-old-space-size={HEAP_MB}",
    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--webrtc-ip-handling-policy=disable_non_proxied_udp",
    "--host-resolver-rules=MAP * ~NOTFOUND",
)
# Roda antes de qualquer script da página: tira as APIs que mandam UDP sem passar pelo route.
SEM_UDP_JS = (
    "for (const n of ['RTCPeerConnection', 'webkitRTCPeerConnection', 'RTCDataChannel', 'RTCSessionDescription',"
    " 'RTCIceCandidate', 'WebTransport']) { try { delete window[n]; } catch (e) {}"
    " try { Object.defineProperty(window, n, {value: undefined, configurable: false, writable: false}); }"
    " catch (e) {} }"
)
FPS_ACEITOS = (12, 30)
KIT = Path(__file__).resolve().parent / "motor" / "kit.js"
# Fontes só do motor (Inter 400 e Space Grotesk 700, da skill motion-neogen). Ficam fora de fontes/,
# que é o fontsdir da libass: lá uma Inter 400 poderia ganhar da Bold na busca da legenda.
FONTES_MOTOR = Path(__file__).resolve().parent / "motor" / "fontes"
# Família, peso, arquivo, formato do @font-face e se vem de fontes/ (True) ou de FONTES_MOTOR.
FONTES = (
    ("Inter", 400, "Inter-Regular.woff2", "woff2", False),
    ("Inter", 600, "Inter-SemiBold.ttf", "truetype", True),
    ("Inter", 800, "Inter-ExtraBold.ttf", "truetype", True),
    ("Space Grotesk", 700, "SpaceGrotesk-Bold.woff2", "woff2", False),
)
# Logo que o helper logo() do kit desenha: a empilhada colorida do fechamento.
LOGO_KIT = "neogen-logo-empilhada.svg"
_MIME = {"woff2": "font/woff2", "truetype": "font/ttf"}


class ErroCamada(RuntimeError):
    pass


@dataclass(frozen=True)
class Render:
    fps: int
    total_quadros: int
    quadros_renderizados: int
    estatico_a_partir: float | None  # segundos dentro da camada

    @property
    def duracao(self) -> float:
        return self.total_quadros / self.fps

    @property
    def duracao_arquivo(self) -> float:
        return self.quadros_renderizados / self.fps


# Cada tipo de camada transforma os params no corpo JS da página. As ferramentas de cada tipo
# (camada_texto, camada_logo, camada_html, grafico_animado) se registram aqui.
GERADORES: dict[str, Callable[[dict], str]] = {}


def corpo_da_camada(camada: dict) -> str:
    gerador = GERADORES.get(camada["tipo"])
    if gerador is None:
        raise ErroCamada(f"Camada {camada['id']}: o tipo {camada['tipo']!r} ainda não tem render neste servidor.")
    return gerador(camada)


# ------------------------------------------------------------------ página


def _svg_logo(caminho: Path) -> tuple[str, str]:
    """(viewBox, conteúdo interno) do SVG oficial, sem mexer no desenho."""
    texto = caminho.read_text("utf-8")
    m = re.search(r"<svg\b([^>]*)>(.*)</svg>", texto, re.S)
    vb = re.search(r'viewBox="([^"]+)"', m.group(1)) if m else None
    if not m or not vb:
        raise ErroCamada(f"Não consegui ler o viewBox da logo {caminho.name}.")
    return vb.group(1), m.group(2).strip()


def _font_face(pasta_fontes: Path, familia: str, peso: int, arquivo: str, formato: str, de_fontes: bool) -> str:
    caminho = (pasta_fontes if de_fontes else FONTES_MOTOR) / arquivo
    if not caminho.is_file():
        raise ErroCamada(f"Fonte {arquivo} não encontrada em {caminho.parent}.")
    dados = base64.b64encode(caminho.read_bytes()).decode("ascii")
    return (f"@font-face{{font-family:'{familia}';font-weight:{peso};font-style:normal;"
            f"src:url(data:{_MIME[formato]};base64,{dados}) format('{formato}');}}")


@lru_cache(maxsize=4)
def pagina_base(pasta_fontes: Path, pasta_marca: Path) -> str:
    """HTML fixo da página: fontes, kit e logo. Entra no hash de toda camada."""
    faces = "".join(_font_face(pasta_fontes, *f) for f in FONTES)
    vb, logo = _svg_logo(pasta_marca / LOGO_KIT)
    kit = KIT.read_text("utf-8")
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'><style>"
        f"{faces}html,body{{margin:0;padding:0;background:transparent;overflow:hidden}}"
        "svg#palco{display:block}</style></head><body>"
        f"<svg id='palco' xmlns='http://www.w3.org/2000/svg' width='{video.LARGURA}' height='{video.ALTURA}' "
        f"viewBox='0 0 {video.LARGURA} {video.ALTURA}'></svg>"
        f"<script>const LOGO_VB = {json.dumps(vb)};\nconst LOGO = {json.dumps(logo)};\n{kit}\n"
        "window.PALCO = document.getElementById('palco');</script></body></html>"
    )


def hash_render(base: str, corpo: str) -> str:
    return hashlib.sha256(f"{VERSAO_RENDER}\0{SEM_UDP_JS}\0{base}\0{corpo}".encode("utf-8")).hexdigest()


# ------------------------------------------------------------------ render


_FONTES_JS = (
    "Promise.all([" + ",".join(f"document.fonts.load('{p} 72px \"{f}\"')" for f, p, *_ in FONTES) + "])"
    ".then(() => document.fonts.ready)"
    ".then(() => [" + ",".join(f"document.fonts.check('{p} 72px \"{f}\"')" for f, p, *_ in FONTES) + "])"
)
_META_JS = (
    "(() => { const c = window.CAMADA; if (!c || typeof c !== 'object') return null;"
    " return {fps: c.fps, largura: c.largura, altura: c.altura, total: c.totalQuadros,"
    " estatico: (c.estaticoAPartir === undefined ? null : c.estaticoAPartir),"
    " render: typeof c.render === 'function'}; })()"
)


def _avaliar(cdp, expressao: str, segundos: float, oque: str, aguardar: bool = False):
    from playwright.sync_api import Error as ErroPlaywright

    try:
        # Dois prazos: o do CDP derruba o script que está rodando; o do Playwright (com 1 s de folga) cobre o
        # caso em que o script nem começa, porque a página está presa num timer em loop.
        r = cdp.send("Runtime.evaluate", {"expression": expressao, "timeout": int(segundos * 1000),
                                          "returnByValue": True, "awaitPromise": aguardar},
                     timeout=segundos * 1000 + 1000)
    except ErroPlaywright as e:
        if "terminated" in str(e).lower() or "timeout" in str(e).lower():
            raise ErroCamada(f"{oque}: passou de {segundos:.0f} s (loop infinito?).") from None
        raise ErroCamada(f"{oque}: {e}") from None
    if "exceptionDetails" in r:
        det = r["exceptionDetails"]
        msg = (det.get("exception") or {}).get("description") or det.get("text") or "erro de JavaScript"
        raise ErroCamada(f"{oque}: {msg.splitlines()[0]}")
    return (r.get("result") or {}).get("value")


def _validar_meta(meta: dict | None) -> tuple[int, int, int | None]:
    if not meta:
        raise ErroCamada("O corpo da camada não definiu window.CAMADA.")
    if not meta["render"]:
        raise ErroCamada("window.CAMADA.render precisa ser uma função render(q).")
    if meta["fps"] not in FPS_ACEITOS:
        raise ErroCamada(f"CAMADA.fps deve ser 12 ou 30 (veio {meta['fps']!r}).")
    if (meta["largura"], meta["altura"]) != (video.LARGURA, video.ALTURA):
        raise ErroCamada(f"CAMADA.largura e altura devem ser {video.LARGURA}x{video.ALTURA}.")
    total = meta["total"]
    if not isinstance(total, int) or isinstance(total, bool) or not 1 <= total <= MAX_QUADROS:
        raise ErroCamada(f"CAMADA.totalQuadros deve ser um inteiro de 1 a {MAX_QUADROS} (veio {total!r}).")
    est = meta["estatico"]
    if est is not None and (not isinstance(est, int) or isinstance(est, bool) or not 0 <= est < total):
        raise ErroCamada(f"CAMADA.estaticoAPartir deve ser um quadro de 0 a {total - 1} (veio {est!r}).")
    return meta["fps"], total, est


def _bloquear_rede(contexto) -> None:
    def rota(route):
        url = route.request.url
        if url.startswith(("data:", "about:")):
            route.continue_()
        else:
            route.abort("blockedbyclient")

    contexto.route("**/*", rota)
    contexto.route_web_socket("**/*", lambda ws: ws.close())  # nunca conecta no servidor de verdade


def _ffmpeg_webm(fps: int, saida: Path, log) -> subprocess.Popen:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "image2pipe", "-framerate", str(fps),
           "-c:v", "png", "-i", "-", "-c:v", "libvpx-vp9", "-pix_fmt", "yuva420p", "-b:v", "0", "-crf", "30",
           "-row-mt", "1", "-deadline", "realtime", "-auto-alt-ref", "0", str(saida)]
    return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=log)


def _checar_erros(erros: list[str]) -> None:
    if erros:
        raise ErroCamada(f"Erro na página da camada: {erros[0]}")


def _quadros(pagina, cdp, n: int, erros: list[str], ffmpeg: subprocess.Popen, prazo: float) -> None:
    from playwright.sync_api import Error as ErroPlaywright

    clip = {"x": 0, "y": 0, "width": video.LARGURA, "height": video.ALTURA}
    limite = time.monotonic() + prazo
    for q in range(n):
        if time.monotonic() > limite:
            raise ErroCamada(f"O render passou de {prazo:.0f} s no quadro {q} de {n}: simplifique a camada "
                             "ou use estaticoAPartir.")
        _avaliar(cdp, f"CAMADA.render({q})", QUADRO_S, f"Quadro {q}")
        _checar_erros(erros)
        try:
            png = pagina.screenshot(type="png", omit_background=True, clip=clip, timeout=QUADRO_S * 5000)
        except ErroPlaywright:
            raise ErroCamada(f"Quadro {q}: a página não respondeu ao print em {QUADRO_S * 5:.0f} s "
                             "(um timer ou animação em loop?).") from None
        try:
            ffmpeg.stdin.write(png)
        except BrokenPipeError:
            raise ErroCamada("O ffmpeg parou de receber os quadros da camada.") from None


# ------------------------------------------------------------------ memória


def _filhos(raiz: int) -> list[int]:
    """Todos os descendentes de um processo, pelo /proc (Linux)."""
    pais: dict[int, list[int]] = {}
    for nome in os.listdir("/proc"):
        if not nome.isdigit():
            continue
        try:
            stat = Path(f"/proc/{nome}/stat").read_text()
        except OSError:
            continue
        ppid = int(stat.rsplit(")", 1)[1].split()[1])
        pais.setdefault(ppid, []).append(int(nome))
    achados, fila = [], [raiz]
    while fila:
        for filho in pais.get(fila.pop(), []):
            achados.append(filho)
            fila.append(filho)
    return achados


def _chromium(pids: list[int]) -> list[int]:
    saida = []
    for pid in pids:
        try:
            if "chrom" in Path(f"/proc/{pid}/comm").read_text():
                saida.append(pid)
        except OSError:
            pass
    return saida


def _rss_anon_mb(pid: int) -> float:
    try:
        for linha in Path(f"/proc/{pid}/status").read_text().splitlines():
            if linha.startswith("RssAnon:"):
                return int(linha.split()[1]) / 1024
    except OSError:
        pass
    return 0.0


class VigiaMemoria(threading.Thread):
    """Soma a memória privada dos processos do Chromium que este processo abriu e mata todos quando ela
    passa do teto. RssAnon não conta memória compartilhada duas vezes (o RSS somado contaria)."""

    def __init__(self, teto_mb: float, intervalo: float = 0.2):
        super().__init__(daemon=True, name="vigia-memoria")
        self.teto_mb, self.intervalo = teto_mb, intervalo
        self.estourou = False
        self.pico_mb = 0.0
        self._parar = threading.Event()

    def run(self) -> None:
        while not self._parar.wait(self.intervalo):
            pids = _chromium(_filhos(os.getpid()))
            total = sum(_rss_anon_mb(p) for p in pids)
            self.pico_mb = max(self.pico_mb, total)
            if total > self.teto_mb:
                self.estourou = True
                for p in pids:
                    try:
                        os.kill(p, signal.SIGKILL)
                    except OSError:
                        pass
                return

    def parar(self) -> None:
        self._parar.set()


def _encerrar(ffmpeg: subprocess.Popen) -> None:
    """Fecha o ffmpeg de um render que falhou no meio (sem deixar o pipe aberto para trás)."""
    if ffmpeg.poll() is None:
        ffmpeg.kill()
        ffmpeg.wait()
    try:
        ffmpeg.stdin.close()
    except (BrokenPipeError, OSError):
        pass


def renderizar(base: str, corpo: str, saida: Path, progresso: Callable[[str], None] | None = None,
               prazo: float | None = None) -> Render:
    """Renderiza o corpo da camada em WebM VP9 com transparência. Com estaticoAPartir, só até esse quadro.
    prazo (s) encurta os RENDER_S do render inteiro (o compor passa o que sobra do prazo dele)."""
    vigia = VigiaMemoria(MEMORIA_MB)
    vigia.start()
    try:
        return _renderizar(base, corpo, saida, progresso, RENDER_S if prazo is None else min(RENDER_S, prazo))
    except Exception as e:
        if vigia.estourou:
            raise ErroCamada(f"A camada passou de {MEMORIA_MB} MB de memória e o render foi interrompido "
                             "(um array ou buffer crescendo sem parar?).") from None
        if isinstance(e, ErroCamada):
            raise
        raise ErroCamada(f"O navegador da camada falhou: {str(e).splitlines()[0] if str(e) else e!r}") from None
    finally:
        vigia.parar()


def _renderizar(base: str, corpo: str, saida: Path, progresso: Callable[[str], None] | None,
                prazo: float) -> Render:
    from playwright.sync_api import Error as ErroPlaywright
    from playwright.sync_api import sync_playwright

    if len(corpo.encode("utf-8")) > MAX_CORPO:
        raise ErroCamada(f"O HTML da camada passou de {MAX_CORPO // (1024 * 1024)} MB.")
    erros: list[str] = []
    log = saida.with_suffix(".ffmpeg.log")
    ffmpeg = arq_log = None
    with sync_playwright() as p:
        navegador = p.chromium.launch(args=list(ARGS_CHROMIUM))
        try:
            contexto = navegador.new_context(viewport={"width": video.LARGURA, "height": video.ALTURA},
                                             device_scale_factor=1, service_workers="block",
                                             java_script_enabled=True)
            _bloquear_rede(contexto)
            contexto.add_init_script(SEM_UDP_JS)
            pagina = contexto.new_page()
            pagina.on("pageerror", lambda e: erros.append(str(e).splitlines()[0] if str(e) else "erro"))
            try:
                pagina.set_content(base, wait_until="load", timeout=ABRIR_S * 1000)
            except ErroPlaywright as e:
                raise ErroCamada(f"A página da camada não abriu em {ABRIR_S:.0f} s: {e}") from None
            cdp = contexto.new_cdp_session(pagina)
            if not all(_avaliar(cdp, _FONTES_JS, ABRIR_S, "Carregando as fontes", aguardar=True) or [False]):
                raise ErroCamada("As fontes da camada não carregaram (Inter e Space Grotesk).")
            _avaliar(cdp, corpo, ABRIR_S, "Corpo da camada")
            _checar_erros(erros)
            fps, total, est = _validar_meta(_avaliar(cdp, _META_JS, QUADRO_S, "Lendo window.CAMADA"))
            n = total if est is None else est + 1
            if progresso:
                progresso(f"renderizando {n} quadro(s) a {fps} fps")
            arq_log = log.open("wb")
            ffmpeg = _ffmpeg_webm(fps, saida, arq_log)
            _quadros(pagina, cdp, n, erros, ffmpeg, prazo)
            ffmpeg.stdin.close()
            if ffmpeg.wait(timeout=120) != 0:
                raise ErroCamada(f"O ffmpeg falhou no render da camada: {log.read_text('utf-8', 'replace')[-500:]}")
        finally:
            if ffmpeg is not None:
                _encerrar(ffmpeg)
            navegador.close()
            if arq_log is not None:
                arq_log.close()
            log.unlink(missing_ok=True)
    return Render(fps=fps, total_quadros=total, quadros_renderizados=n,
                  estatico_a_partir=None if est is None else est / fps)
