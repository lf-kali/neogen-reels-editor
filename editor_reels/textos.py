"""Textos animados do gancho e do CTA, e a logo do fechamento (parâmetros do legendar).

Entram no mesmo .ass da legenda e na mesma passada do FFmpeg (libass + overlay da logo).

Áreas que a interface do Instagram cobre no Reels (Meta, guia de anúncios: 14% do topo,
35% da base e 6% de cada lado; em 1080x1920, 269, 672 e 65 px). Os botões da direita
sobem até a linha dos 35% da base. Por isso:
- gancho no alto da área segura (\\an8, a partir do y=300);
- CTA no centro da área segura, com a base do texto em y=740, e a logo logo abaixo
  (y=790), acima da legenda de base (que termina em y=1360 no padrão, ou y=1208 com a margem
  712 do anúncio, com ~190 px de altura);
- margem lateral de 100 px (65 + folga).

CTA é só texto: nada de caixa, pílula ou cara de botão (o vídeo não é clicável).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from . import marca
from .legenda import BASE_LIVRE, LADO_LIVRE, MARGEM_BASE, MARGEM_META, TOPO_LIVRE, _tempo_ass, escapar_texto, hex_para_ass

TOPO_SEGURO, BASE_SEGURA, LADO_SEGURO = TOPO_LIVRE, BASE_LIVRE, LADO_LIVRE  # px, guia da Meta em 1080x1920
GANCHO_Y = 300
CTA_BASE_Y = 740  # base do texto do CTA (\an2): cresce para cima se quebrar linha
LOGO_Y, LOGO_LARGURA = 790, 480
MARGEM_LADO = 100
TAMANHO = 97  # Inter ExtraBold; maior que a legenda neogen (76), para o gancho mandar na hierarquia
CONTORNO, SOMBRA = 5, 4
GANCHO_PADRAO_S, CTA_PADRAO_S = 3.0, 3.0
LOGO_FADE_S = 0.4
# Mesmo jeito de animar dos estilos de legenda (escala com \t e \fad), com a entrada do texto
# um pouco mais marcada: 80% -> 100% em 150 ms. Saída com fade de 250 ms.
POP_TEXTO = r"\fscx80\fscy80\t(0,150,\fscx100\fscy100)"
FADE_SAIDA_MS = 250
ESTILO_GANCHO, ESTILO_CTA = "Gancho", "CTA"


@dataclass(frozen=True)
class Gancho:
    texto: str
    destaque: str | None = None
    duracao: float = GANCHO_PADRAO_S


@dataclass(frozen=True)
class Cta:
    texto: str
    inicio: float | None = None  # None = os últimos CTA_PADRAO_S segundos


def _comparavel(palavra: str) -> str:
    sem_acento = unicodedata.normalize("NFD", palavra.casefold())
    sem_acento = "".join(c for c in sem_acento if unicodedata.category(c) != "Mn")
    return re.sub(r"[^\w]", "", sem_acento)


def indice_destaque(texto: str, destaque: str | None) -> int | None:
    """Índice da palavra de destaque em texto.split() (sem diferença de maiúscula, acento ou pontuação)."""
    if not destaque:
        return None
    if len(destaque.split()) != 1:
        raise ValueError(f"O destaque é uma palavra só (veio {destaque!r}).")
    alvo = _comparavel(destaque)
    for k, p in enumerate(texto.split()):
        if _comparavel(p) == alvo:
            return k
    raise ValueError(f"A palavra de destaque {destaque!r} não está no texto {texto!r}.")


def texto_ass(texto: str, destaque: str | None) -> str:
    """Texto escapado, com a palavra de destaque em amarelo-sol."""
    k = indice_destaque(texto, destaque)
    cor_texto = f"&H{hex_para_ass(marca.BRANCO)[4:]}&"
    cor_dest = f"&H{hex_para_ass(marca.AMARELO_SOL)[4:]}&"
    partes = []
    for j, p in enumerate(texto.split()):
        p = escapar_texto(p)
        partes.append(f"{{\\1c{cor_dest}}}{p}{{\\1c{cor_texto}}}" if j == k else p)
    return " ".join(partes)


def janelas(gancho: Gancho | None, cta: Cta | None, duracao: float) -> dict[str, tuple[float, float]]:
    """Intervalo (início, fim) de cada texto no vídeo. Recusa gancho e CTA sobrepostos."""
    saida = {}
    if gancho is not None:
        if not gancho.texto.strip():
            raise ValueError("O gancho precisa de texto.")
        if gancho.duracao <= 0:
            raise ValueError("A duração do gancho tem de ser positiva.")
        saida["gancho"] = (0.0, min(gancho.duracao, duracao))
    if cta is not None:
        if not cta.texto.strip():
            raise ValueError("O CTA precisa de texto.")
        # Padrão: os últimos 3 s, mas nunca antes do fim do gancho (vídeo curto).
        padrao = max(0.0, duracao - CTA_PADRAO_S, saida.get("gancho", (0.0, 0.0))[1])
        inicio = padrao if cta.inicio is None else cta.inicio
        if cta.inicio is None and inicio >= duracao and "gancho" in saida:
            raise ValueError(f"O gancho ({gancho.duracao:.1f} s) ocupa o vídeo inteiro ({duracao:.2f} s) e não sobra "
                             "tempo para o CTA. Encurte o gancho (duracao) ou passe o inicio do CTA.")
        if not 0 <= inicio < duracao:
            raise ValueError(f"O CTA começa em {inicio:.2f} s, fora do vídeo ({duracao:.2f} s).")
        saida["cta"] = (inicio, duracao)
    if "gancho" in saida and "cta" in saida and saida["cta"][0] < saida["gancho"][1]:
        raise ValueError(f"Gancho (até {saida['gancho'][1]:.2f} s) e CTA (de {saida['cta'][0]:.2f} s) se sobrepõem. "
                         "Encurte o gancho ou passe o inicio do CTA.")
    return saida


def _linha_estilo(nome: str, alinhamento: int, margem_v: int) -> str:
    return (
        f"Style: {nome},{marca.FONTE_TITULO},{TAMANHO},{hex_para_ass(marca.BRANCO)},{hex_para_ass(marca.BRANCO)},"
        f"{hex_para_ass(marca.GRAFITE)},{hex_para_ass(marca.PRETO, 0.5)},-1,0,0,0,100,100,0,0,1,"
        f"{CONTORNO},{SOMBRA},{alinhamento},{MARGEM_LADO},{MARGEM_LADO},{margem_v},1"
    )


def linhas_estilo() -> list[str]:
    return [_linha_estilo(ESTILO_GANCHO, 8, GANCHO_Y), _linha_estilo(ESTILO_CTA, 2, 0)]


def eventos(gancho: Gancho | None, cta: Cta | None, jan: dict[str, tuple[float, float]]) -> list[str]:
    """Dialogues do gancho (pop + fade de saída) e do CTA (pop; fica até o fim)."""
    saida = []
    # Camada 2: por cima da legenda (camadas 0 e 1). \blur deixa contorno e sombra suaves.
    if gancho is not None:
        ini, fim = jan["gancho"]
        tags = f"{{{POP_TEXTO}\\fad(0,{FADE_SAIDA_MS})\\blur1.5}}"
        saida.append(f"Dialogue: 2,{_tempo_ass(ini)},{_tempo_ass(fim)},{ESTILO_GANCHO},,0,0,0,,"
                     f"{tags}{texto_ass(gancho.texto, gancho.destaque)}")
    if cta is not None:
        ini, fim = jan["cta"]
        tags = f"{{\\pos(540,{CTA_BASE_Y}){POP_TEXTO}\\blur1.5}}"
        saida.append(f"Dialogue: 2,{_tempo_ass(ini)},{_tempo_ass(fim)},{ESTILO_CTA},,0,0,0,,"
                     f"{tags}{texto_ass(cta.texto, None)}")
    return saida


# ------------------------------------------------------------------ legenda fora do caminho


def _conflitos(posicao: str, jan: dict[str, tuple[float, float]],
               margem_inferior: int | None = None) -> list[tuple[float, float]]:
    """Janelas em que a legenda, na posição pedida, cairia em cima de um texto.
    No topo ela bate no gancho e também no CTA longo (com 3 ou mais linhas ele sobe até o topo);
    no centro, bate no CTA. Na base, com margem até MARGEM_META (712), não há conflito (o CTA e a
    logo ficam acima de y=900); acima dela a legenda sobe e pode bater no CTA, na logo e no gancho,
    e nessas janelas volta para a margem padrão (MARGEM_BASE)."""
    if posicao == "topo":
        return [jan[nome] for nome in ("gancho", "cta") if nome in jan]
    if posicao == "centro" and "cta" in jan:
        return [jan["cta"]]
    if posicao == "base" and margem_inferior is not None and margem_inferior > MARGEM_META:
        return [jan[nome] for nome in ("gancho", "cta") if nome in jan]
    return []


_RE_TEMPO = re.compile(r"(\d+):(\d\d):(\d\d)\.(\d\d)")


def _segundos(t: str) -> float:
    h, m, s, cs = (int(x) for x in _RE_TEMPO.fullmatch(t).groups())
    return h * 3600 + m * 60 + s + cs / 100


def _estilo_na_base(linha: str) -> str:
    """Cópia de um Style da legenda com sufixo Base, alinhado embaixo (mesma margem da posição base)."""
    campos = linha[len("Style: "):].split(",")
    campos[0] += "Base"
    campos[18] = "2"  # Alignment
    campos[21] = str(MARGEM_BASE)  # MarginV
    return "Style: " + ",".join(campos)


def mesclar(ass: str, posicao: str, gancho: Gancho | None, cta: Cta | None, duracao: float,
            margem_inferior: int | None = None) -> str:
    """Põe gancho e CTA no .ass da legenda. Frases que cairiam em cima deles vão para a base,
    com a margem padrão."""
    jan = janelas(gancho, cta, duracao)
    if not jan:
        return ass
    conflitos = _conflitos(posicao, jan, margem_inferior)
    estilos, eventos_ass, outras = [], [], []
    for linha in ass.splitlines():
        if linha.startswith("Style: "):
            estilos.append(linha)
        elif linha.startswith("Dialogue: "):
            eventos_ass.append(_mover(linha, conflitos))
        else:
            outras.append(linha)
    if conflitos:
        estilos += [_estilo_na_base(s) for s in list(estilos)]
    estilos += linhas_estilo()
    saida = []
    for linha in outras:
        saida.append(linha)
        if linha.startswith("Format: Name"):
            saida += estilos
    return "\n".join(saida + eventos_ass + eventos(gancho, cta, jan)) + "\n"


def _mover(linha: str, conflitos: list[tuple[float, float]]) -> str:
    if not conflitos:
        return linha
    campos = linha.split(",", 9)
    ini, fim = _segundos(campos[1]), _segundos(campos[2])
    if any(ini < b and a < fim for a, b in conflitos):
        campos[3] += "Base"
    return ",".join(campos)


# ------------------------------------------------------------------ logo


def arquivo_logo(pasta_marca: Path) -> Path:
    caminho = Path(pasta_marca) / marca.LOGO_BRANCA_HORIZONTAL
    if not caminho.is_file():
        raise ValueError(f"A logo branca horizontal ({marca.LOGO_BRANCA_HORIZONTAL}) não está em marca/. "
                         "Coloque o PNG lá e faça o deploy, ou legende sem logo.")
    return caminho


def entrada_logo(logo: Path, inicio: float, duracao: float) -> list[str]:
    return ["-loop", "1", "-framerate", "30", "-t", f"{max(duracao - inicio, 0.1):.3f}", "-i", str(logo)]


def filtro_logo(entrada: str, logo: str, inicio: float, saida: str) -> str:
    """Logo branca centralizada abaixo do CTA, entrando com fade (sem marca d'água no vídeo todo)."""
    return (f"[{logo}]scale={LOGO_LARGURA}:-1,format=rgba,fade=t=in:st=0:d={LOGO_FADE_S}:alpha=1,"
            f"setpts=PTS-STARTPTS+{inicio:.3f}/TB[logo];"
            f"[{entrada}][logo]overlay=x=(W-w)/2:y={LOGO_Y}:eof_action=pass"
            f":enable='gte(t,{inicio:.3f})',format=yuv420p[{saida}]")
