"""Gancho, CTA e logo do legendar como camadas (fase 4, PR D, decisões do Kali de 20/12/2026).

Antes, o legendar desenhava gancho e CTA no .ass da legenda e a logo num overlay da mesma passada.
Agora eles viram camadas, editáveis como as outras:
- gancho -> grafico_animado tipo frase no topo, do início do vídeo, por gancho.duracao (2 a 6 s);
- cta -> grafico_animado tipo frase no centro, do início da janela do CTA, por 2 a 6 s;
- logo -> camada_midia com o PNG branco de marca/ (largura 480, centrada, fade), 30 px abaixo do painel
  do CTA (decisão do Kali, 20/12/2026: em y=790 o painel cobria a logo), do início do CTA até o fim do
  vídeo. Arquivo de marca/ não recebe cor, LUT nem zoom.

Cada camada guarda a origem: chamar o legendar de novo edita a mesma camada, sem duplicar; chamar sem o
parâmetro não apaga nada.

A legenda desvia sozinha das caixas de camada_texto, dos painéis de gráfico e da logo do legendar
(lidos do camadas.json):
a frase que cruzaria uma delas no mesmo tempo vai para a base (MARGEM_BASE) e, se a base também estiver
ocupada, sobe para logo acima da caixa que a ocupa.
"""

from __future__ import annotations

import math
import re
from dataclasses import replace

from . import camadas, ferramentas_camadas, grafico, marca, video
from .legenda import MARGEM_BASE, TOPO_LIVRE
from .textos import LOGO_LARGURA, LOGO_Y, Cta, Gancho, janelas

ORIGENS = {"gancho": "legendar-gancho", "cta": "legendar-cta", "logo": "legendar-logo"}
LOGO_MIDIA = f"marca/{marca.LOGO_BRANCA_HORIZONTAL}"
FOLGA_DESVIO = 20  # px entre a legenda e a caixa de que ela desvia
FOLGA_LOGO = 30  # px entre o fim do painel do CTA e a logo


def _duracao_frase(segundos: float) -> float:
    return round(min(max(segundos, grafico.DURACAO[0]), grafico.DURACAO[1]), 3)


def _frase(texto: str, destaque: str | None, posicao: str, duracao: float) -> dict:
    dados = {"texto": texto, **({"destaque": destaque} if destaque else {})}
    return {"tipo": "frase", "dados": dados, "posicao": posicao, "duracao": duracao}


def _da_origem(doc: dict, nome: str, tipo: str) -> str | None:
    return next((c["id"] for c in doc["camadas"] if c.get("origem") == ORIGENS[nome] and c["tipo"] == tipo), None)


def _marcar(pasta, cid: str, nome: str) -> None:
    doc = camadas.ler(pasta)
    camada = camadas.achar(doc, cid)
    if camada.get("origem") != ORIGENS[nome]:
        camadas.gravar(pasta, camadas.salvar(doc, {**camada, "origem": ORIGENS[nome]}))


def gancho_ajustado(gancho: Gancho | None) -> Gancho | None:
    """O gancho com a duração que o gráfico aceita (2 a 6 s)."""
    return None if gancho is None else replace(gancho, duracao=_duracao_frase(gancho.duracao))


def para_camadas(cfg, pasta, progresso, gancho: Gancho | None, cta: Cta | None, logo: bool,
                 duracao: float) -> dict[str, dict]:
    """Cria ou atualiza as camadas do gancho, do CTA e da logo. Devolve {nome: {id, inicio, fim}}."""
    gancho = gancho_ajustado(gancho)
    jan = janelas(gancho, cta, duracao)
    if logo and "cta" not in jan:
        raise ValueError("A logo entra junto com o CTA: mande cta com logo=True.")
    # Os textos são conferidos antes do primeiro render: um CTA longo demais não deixa o gancho gravado sozinho.
    pedidos = {}
    if gancho is not None:
        pedidos["gancho"] = _frase(gancho.texto, gancho.destaque, "topo", gancho.duracao)
    if cta is not None:
        pedidos["cta"] = _frase(cta.texto, None, "centro", _duracao_frase(duracao - jan["cta"][0]))
    for nome, p in pedidos.items():
        try:
            grafico.desenhar(grafico.normalizar(p), cfg.pasta_fontes)
        except ValueError as e:
            raise ValueError(f"{nome}: {e}") from e
    feitas = {}
    if gancho is not None:
        progresso("gancho virando camada (grafico_animado frase)")
        cid = _da_origem(camadas.ler(pasta), "gancho", "grafico")
        feitas["gancho"] = ferramentas_camadas.criar_grafico(cfg, pasta, progresso, pedidos["gancho"], cid, 0.0,
                                                             previa=False)
    logo_y = LOGO_Y
    if cta is not None:
        progresso("CTA virando camada (grafico_animado frase)")
        cid = _da_origem(camadas.ler(pasta), "cta", "grafico")
        r = ferramentas_camadas.criar_grafico(cfg, pasta, progresso, pedidos["cta"], cid, jan["cta"][0],
                                              previa=False)
        feitas["cta"] = r
        logo_y = r["painel"]["y"] + r["painel"]["a"] + FOLGA_LOGO
    if logo:
        progresso("logo virando camada (camada_midia)")
        params = {"arquivo": LOGO_MIDIA, "largura": LOGO_LARGURA, "raio": 0, "borda": "nenhuma",
                  "posicao": {"x": (video.LARGURA - LOGO_LARGURA) // 2, "y": logo_y},
                  "entrada": "fade", "saida": "corte"}
        cid = _da_origem(camadas.ler(pasta), "logo", "midia")
        feitas["logo"] = ferramentas_camadas.criar_midia(cfg, pasta, progresso, params, cid, jan["cta"][0], duracao)
    for nome, r in feitas.items():
        _marcar(pasta, r["id"], nome)
    doc = camadas.ler(pasta)
    return {nome: {"id": r["id"], "inicio": camadas.achar(doc, r["id"])["inicio"],
                   "fim": camadas.achar(doc, r["id"])["fim"]} for nome, r in feitas.items()}


# ------------------------------------------------------------------ legenda fora do caminho


def caixas(doc: dict) -> list[tuple[float, float, float, float]]:
    """(início, fim, y0, y1) das caixas de camada_texto, dos painéis de gráfico e da logo do legendar."""
    saida = []
    for c in doc["camadas"]:
        if (c["tipo"] == "texto" or c.get("origem") == ORIGENS["logo"]) and c.get("caixa"):
            saida.append((c["inicio"], c["fim"], c["caixa"][1], c["caixa"][3]))
        elif c["tipo"] == "grafico" and c.get("desenho"):
            p = c["desenho"]["painel"]
            saida.append((c["inicio"], c["fim"], p["y"], p["y"] + p["a"]))
    return saida


_RE_TEMPO = re.compile(r"(\d+):(\d\d):(\d\d)\.(\d\d)")
_RE_TAGS = re.compile(r"\{[^}]*\}")


def _segundos(t: str) -> float:
    h, m, s, cs = (int(x) for x in _RE_TEMPO.fullmatch(t).groups())
    return h * 3600 + m * 60 + s + cs / 100


def _estilos(ass: str) -> dict[str, tuple[int, int, int, int]]:
    """{nome: (tamanho, contorno, alinhamento, margem_v)} dos estilos do .ass."""
    saida = {}
    for linha in ass.splitlines():
        if linha.startswith("Style: "):
            c = linha[len("Style: "):].split(",")
            saida[c[0]] = (int(float(c[2])), int(float(c[16])), int(c[18]), int(c[21]))
    return saida


def _altura(texto: str, tamanho: int, contorno: int) -> float:
    """Altura estimada da frase: linhas pela largura (~0,6 do tamanho por caractere em 870 px úteis)."""
    plano = _RE_TAGS.sub("", texto)
    linhas = sum(max(1, math.ceil(len(p) * 0.6 * tamanho / 870)) for p in plano.split("\\N"))
    return min(linhas, 3) * tamanho * 1.25 + 2 * contorno


def faixa(alinhamento: int, margem_v: int, altura: float) -> tuple[float, float]:
    """(y0, y1) da frase no quadro de 1920 px."""
    if alinhamento in (1, 2, 3):
        return video.ALTURA - margem_v - altura, video.ALTURA - margem_v
    if alinhamento in (7, 8, 9):
        return margem_v, margem_v + altura
    return (video.ALTURA - altura) / 2, (video.ALTURA + altura) / 2


def _cruzam(ini: float, fim: float, y: tuple[float, float], caixas_ativas) -> list[tuple]:
    return [c for c in caixas_ativas if ini < c[1] and c[0] < fim and y[0] < c[3] and c[2] < y[1]]


def _acima(ini: float, fim: float, altura: float, lista_caixas) -> float | None:
    """Base da frase (y) quando a base também está ocupada: logo acima da caixa que a ocupa e, se ali
    também cruzar outra caixa, acima dela, e assim por diante. None: fica na base (a base está livre, ou
    não há lugar livre até a área segura do topo; a legenda fica por cima, porque é a última camada)."""
    y = video.ALTURA - MARGEM_BASE
    cruzadas = _cruzam(ini, fim, (y - altura, y), lista_caixas)
    if not cruzadas:
        return None
    while cruzadas:
        y = min(c[2] for c in cruzadas) - FOLGA_DESVIO
        if y - altura < TOPO_LIVRE:
            return None
        cruzadas = _cruzam(ini, fim, (y - altura, y), lista_caixas)
    return y


def _estilo_na_base(linha: str) -> str:
    campos = linha[len("Style: "):].split(",")
    campos[0] += "Base"
    campos[18] = "2"
    campos[21] = str(MARGEM_BASE)
    return "Style: " + ",".join(campos)


def desviar(ass: str, lista_caixas: list[tuple[float, float, float, float]]) -> tuple[str, int]:
    """Move as frases da legenda que cruzariam uma caixa no mesmo tempo. Devolve o .ass e quantas mudaram."""
    if not lista_caixas:
        return ass, 0
    estilos = _estilos(ass)
    eventos, movidas = [], 0
    for linha in ass.splitlines():
        if not linha.startswith("Dialogue: "):
            eventos.append(linha)
            continue
        campos = linha.split(",", 9)
        nome = campos[3]
        if nome not in estilos:
            eventos.append(linha)
            continue
        tamanho, contorno, alinhamento, margem_v = estilos[nome]
        ini, fim = _segundos(campos[1]), _segundos(campos[2])
        altura = _altura(campos[9], tamanho, contorno)
        if not _cruzam(ini, fim, faixa(alinhamento, margem_v, altura), lista_caixas):
            eventos.append(linha)
            continue
        movidas += 1
        campos[3] = nome + "Base"
        y = _acima(ini, fim, altura, lista_caixas)
        if y is not None:
            campos[9] = f"{{\\pos({video.LARGURA // 2},{round(y)})}}" + campos[9]
        eventos.append(",".join(campos))
    if not movidas:
        return ass, 0
    saida = []
    for linha in eventos:
        saida.append(linha)
        if linha.startswith("Style: "):
            saida.append(_estilo_na_base(linha))
    return "\n".join(saida) + ("\n" if ass.endswith("\n") else ""), movidas
