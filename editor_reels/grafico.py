"""grafico_animado (fase 4, PR C): número, barras e lista como modelos prontos do motor HTML.

Interface em docs/graficos-animados-claude-code.md (decisões do Kali). Os dados vêm sempre de quem
chama: nada é completado nem inventado. Cada gráfico é uma camada "tipo": "grafico" (z 20), desenhada
em SVG pelo mesmo motor da camada_html, a 30 fps.

- O desenho (posições, tamanhos, textos já formatados) é calculado aqui, em Python, e gravado na camada
  em "desenho"; o corpo JS só anima. Os textos entram na cena como JSON e são escapados antes de ir
  para o SVG: um rótulo com < ou aspas não quebra o desenho nem vira código.
- Formato brasileiro (ponto de milhar, vírgula decimal) numa função própria, sem o Intl do Chromium.
- Medida dos textos com o Pillow nos mesmos arquivos de fonte que o motor usa (Inter 600 e 800 de
  fontes/), para caber no painel.
- Movimento: entrada em 0,4 s, ação até 70% da duração, parado dali em diante (estaticoAPartir: o
  render para ali e o compositor segura o último quadro). Aceleração ease-out, sem quique nem giro.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path

from . import camadas, motor_html, video

# frase (PR D): o gancho e o CTA viram gráficos (decisão do Kali, 20/12/2026).
TIPOS = ("numero", "barras", "lista", "frase")
MODOS = ("sobreposicao", "tela_cheia")
POSICOES = ("topo", "centro")
TRANSICOES = ("seca", "gradual")  # entrada do fundo na tela_cheia (decisão do Kali, 20/12/2026)
FUNDOS = {"grafite": "#1B1A18", "primary": "#1F4FC8"}
FPS = 30
DURACAO = (2.0, 6.0)
MAX_TITULO = 40
BARRAS_ITENS, MAX_ROTULO = (2, 4), 24
LISTA_ITENS, MAX_ITEM = (2, 5), 28
MAX_FRASE, FRASE_LINHAS = 90, 3
MAX_CASAS = 2
VALOR_MAX = 10 ** 15  # acima disso o Decimal do formatar_br estoura e nada caberia no painel
PADROES = {"duracao": 3.0, "modo": "sobreposicao", "posicao": "topo", "fundo": "grafite", "titulo": None,
           "transicao_fundo": "seca"}
CAMPOS = ("tipo", "dados", *PADROES)

# Visual (docs/graficos-animados-claude-code.md)
SOL, CIMENTO, AZUL_400, BRANCO = "#FFC93C", "#D2D1CD", "#79A9FF", "#FFFFFF"
OPACIDADE_PAINEL, RAIO = 0.8, 24
PAINEL_X, PAINEL_L = 65, video.LARGURA - 2 * 65  # dentro dos 65 px laterais da área segura
PAD = 56
INTERNO_X, INTERNO_L = PAINEL_X + PAD, PAINEL_L - 2 * PAD
TOPO_Y, CENTRO_Y = 260, 860  # decisão do Kali: o painel do topo começa em y=260
ALTURA_MAX = round(0.4 * video.ALTURA)  # 768: no máximo 40% da altura
LIMITE_LEGENDA = video.ALTURA - 560  # a faixa da legenda começa 560 px acima da base
ENTRADA_S, ACAO, ATRASO_BARRA, ATRASO_ITEM, ITEM_S = 0.4, 0.7, 0.15, 0.2, 0.3
TITULO_PX, TITULO_MIN = 56, 40
# 220 a 170 px é o tamanho do pedido; um número longo (ex.: "R$ 1.250,50") desce até 96 px para caber
# (decisão do Kali, 20/12/2026), quase o dobro do título.
NUMERO_PX = (96, 220)
FRASE_PX = (56, 96)  # a frase começa em 96 px e desce até caber em 3 linhas
ATRASO_LINHA = 0.15
LEGENDA_PX, ROTULO_PX, VALOR_PX, BARRA_ALTURA = 48, 40, 40, 56
ITEM_PX, ITEM_MIN, MARCADOR_R = 52, 40, 12
FONTE_800, FONTE_600 = "Inter-ExtraBold.ttf", "Inter-SemiBold.ttf"


# ------------------------------------------------------------------ formato brasileiro


def formatar_br(valor: float, casas: int = 0) -> str:
    """1250.5 com 2 casas -> "1.250,50"; 1000000 -> "1.000.000"; -7 -> "-7". Arredonda meio para cima."""
    q = Decimal(str(valor)).quantize(Decimal(1).scaleb(-casas), rounding=ROUND_HALF_UP)
    negativo = q < 0
    inteiro, _, frac = f"{abs(q):f}".partition(".")
    grupos = []
    while len(inteiro) > 3:
        grupos.insert(0, inteiro[-3:])
        inteiro = inteiro[:-3]
    texto = ".".join([inteiro, *grupos]) + (f",{frac}" if casas else "")
    return f"-{texto}" if negativo and q != 0 else texto


def com_unidade(numero: str, unidade: str) -> str:
    """R$ (ou outra moeda com $) vai antes, com espaço; % vai colado depois; o resto depois, com espaço."""
    if not unidade:
        return numero
    if unidade.endswith("$"):
        return f"{unidade} {numero}"
    if unidade == "%":
        return f"{numero}%"
    return f"{numero} {unidade}"


# ------------------------------------------------------------------ validação


def _numero_finito(valor, nome: str) -> float:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor):
        raise ValueError(f"{nome} precisa ser um número (veio {valor!r}).")
    if abs(valor) >= VALOR_MAX:
        raise ValueError(f"{nome} é grande demais para o gráfico (até {formatar_br(VALOR_MAX - 1)}).")
    return float(valor)


def _texto(valor, nome: str, maximo: int | None = None, vazio: bool = False) -> str:
    if not isinstance(valor, str) or (not vazio and not valor.strip()):
        raise ValueError(f"{nome} precisa ser um texto{'' if vazio else ' não vazio'}.")
    if "\n" in valor:
        raise ValueError(f"{nome} é uma linha só (sem \\n).")
    if maximo is not None and len(valor) > maximo:
        raise ValueError(f"{nome} passa de {maximo} caracteres ({len(valor)}).")
    return valor


def _sem_extra(dados: dict, permitidos: set[str], tipo: str) -> None:
    extra = set(dados) - permitidos
    if extra:
        raise ValueError(f"dados de {tipo} não aceitam {', '.join(sorted(extra))}. Use: {', '.join(sorted(permitidos))}.")


def _validar_numero(d: dict) -> None:
    _sem_extra(d, {"valor", "prefixo", "sufixo", "casas_decimais", "legenda"}, "numero")
    if "valor" not in d:
        raise ValueError("O gráfico de número precisa de dados.valor (o número vem de quem pede; nada é inventado).")
    _numero_finito(d["valor"], "dados.valor")
    for k in ("prefixo", "sufixo", "legenda"):
        if d.get(k) is not None:
            _texto(d[k], f"dados.{k}", vazio=True)
    casas = d.get("casas_decimais", 0)
    if isinstance(casas, bool) or not isinstance(casas, int) or not 0 <= casas <= MAX_CASAS:
        raise ValueError(f"dados.casas_decimais vai de 0 a {MAX_CASAS}.")


def _validar_barras(d: dict) -> None:
    _sem_extra(d, {"itens", "unidade", "destacar"}, "barras")
    itens = d.get("itens")
    if not isinstance(itens, list) or not BARRAS_ITENS[0] <= len(itens) <= BARRAS_ITENS[1]:
        raise ValueError(f"O gráfico de barras precisa de {BARRAS_ITENS[0]} a {BARRAS_ITENS[1]} itens em dados.itens.")
    rotulos = []
    for n, item in enumerate(itens, 1):
        if not isinstance(item, dict) or set(item) != {"rotulo", "valor"}:
            raise ValueError(f"Item {n} das barras: use {{rotulo, valor}} (os dois vêm de quem pede).")
        rotulos.append(_texto(item["rotulo"], f"Rótulo do item {n}", MAX_ROTULO))
        if _numero_finito(item["valor"], f"Valor do item {n}") < 0:
            raise ValueError(f"Valor do item {n} é negativo: a escala das barras começa em zero.")
    if len(set(rotulos)) != len(rotulos):
        raise ValueError("Os rótulos das barras precisam ser diferentes entre si.")
    if d.get("unidade") is not None:
        _texto(d["unidade"], "dados.unidade", 8, vazio=True)
    if d.get("destacar") is not None and d["destacar"] not in rotulos:
        raise ValueError(f"dados.destacar ({d['destacar']!r}) precisa ser um dos rótulos: {', '.join(rotulos)}.")


def _validar_lista(d: dict) -> None:
    _sem_extra(d, {"itens"}, "lista")
    itens = d.get("itens")
    if not isinstance(itens, list) or not LISTA_ITENS[0] <= len(itens) <= LISTA_ITENS[1]:
        raise ValueError(f"A lista precisa de {LISTA_ITENS[0]} a {LISTA_ITENS[1]} itens em dados.itens.")
    for n, item in enumerate(itens, 1):
        _texto(item, f"Item {n} da lista", MAX_ITEM)


def _comparavel(palavra: str) -> str:
    sem_acento = unicodedata.normalize("NFD", palavra.casefold())
    return re.sub(r"[^\w]", "", "".join(c for c in sem_acento if unicodedata.category(c) != "Mn"))


def indice_destaque(texto: str, destaque: str | None) -> int | None:
    """Índice da palavra de destaque em texto.split() (sem diferença de maiúscula, acento ou pontuação)."""
    if not destaque:
        return None
    if len(destaque.split()) != 1:
        raise ValueError(f"dados.destaque é uma palavra só (veio {destaque!r}).")
    alvo = _comparavel(destaque)
    for k, palavra in enumerate(texto.split()):
        if _comparavel(palavra) == alvo:
            return k
    raise ValueError(f"A palavra de destaque {destaque!r} não está no texto {texto!r}.")


def _validar_frase(d: dict) -> None:
    _sem_extra(d, {"texto", "destaque"}, "frase")
    if "texto" not in d:
        raise ValueError("O gráfico de frase precisa de dados.texto.")
    _texto(d["texto"], "dados.texto", MAX_FRASE)
    if d.get("destaque") is not None:
        _texto(d["destaque"], "dados.destaque")
        indice_destaque(d["texto"], d["destaque"])


VALIDAR_DADOS = {"numero": _validar_numero, "barras": _validar_barras, "lista": _validar_lista,
                 "frase": _validar_frase}


def validar(p: dict) -> None:
    if p.get("tipo") not in TIPOS:
        raise ValueError(f"tipo do gráfico: {', '.join(TIPOS)}.")
    if not isinstance(p.get("dados"), dict):
        raise ValueError(f"O gráfico de {p['tipo']} precisa de dados (vêm sempre de quem pede; nada é inventado).")
    VALIDAR_DADOS[p["tipo"]](p["dados"])
    dur = _numero_finito(p["duracao"], "duracao")
    if not DURACAO[0] <= dur <= DURACAO[1]:
        raise ValueError(f"duracao vai de {DURACAO[0]:g} a {DURACAO[1]:g} s.")
    if p["modo"] not in MODOS:
        raise ValueError(f"modo: {', '.join(MODOS)}.")
    if p["posicao"] not in POSICOES:
        raise ValueError(f"posicao: {', '.join(POSICOES)} (só no modo sobreposicao).")
    if p["transicao_fundo"] not in TRANSICOES:
        raise ValueError(f"transicao_fundo: {', '.join(TRANSICOES)} (só no modo tela_cheia).")
    if p["fundo"] not in FUNDOS:
        raise ValueError(f"fundo: {', '.join(FUNDOS)}.")
    if p["titulo"] is not None:
        _texto(p["titulo"], "titulo", MAX_TITULO)


def _sem(atual: dict | None, restaurar) -> dict:
    return {k: v for k, v in (atual or {}).items() if k not in restaurar}


def normalizar(parcial: dict, atual: dict | None = None, restaurar=()) -> dict:
    """Parâmetros completos. Na edição, dados troca o conjunto inteiro, e mudar o tipo pede dados novos
    (os dados de um tipo não servem para o outro)."""
    desconhecidos = set(parcial) - set(CAMPOS)
    if desconhecidos:
        raise ValueError(f"Parâmetro(s) que o gráfico não conhece: {', '.join(sorted(desconhecidos))}.")
    if atual and "tipo" in parcial and parcial["tipo"] != atual["tipo"] and "dados" not in parcial:
        raise ValueError(f"Para trocar o gráfico de {atual['tipo']} para {parcial['tipo']}, mande os dados novos.")
    p = {**PADROES, **_sem(atual, restaurar), **parcial}
    p = {k: p.get(k) for k in CAMPOS}
    if p["tipo"] is None:
        raise ValueError(f"Gráfico novo precisa de tipo ({', '.join(TIPOS)}) e dados.")
    validar(p)
    return p


# ------------------------------------------------------------------ medida e desenho


@lru_cache(maxsize=32)
def _fonte(caminho: str, px: int):
    from PIL import ImageFont

    return ImageFont.truetype(caminho, size=px)


def largura(pasta_fontes: Path, arquivo: str, px: int, texto: str) -> float:
    return _fonte(str(pasta_fontes / arquivo), px).getlength(texto)


def _maior_que_cabe(pasta: Path, arquivo: str, textos: list[str], maximo: int, minimo: int, limite: float) -> int | None:
    for px in range(maximo, minimo - 1, -2):
        if max(largura(pasta, arquivo, px, t) for t in textos) <= limite:
            return px
    return None


def quadros(duracao: float) -> tuple[int, int]:
    """(total de quadros, quadro estático = fim da ação, em 70% da duração)."""
    total = max(1, round(duracao * FPS))
    return total, min(total - 1, round(ACAO * duracao * FPS))


def _ease(p: float) -> float:
    p = max(0.0, min(1.0, p))
    return 1 - (1 - p) ** 3


def _titulo(p: dict, pasta: Path) -> dict | None:
    """Título numa linha a 56 px; se não couber, em duas linhas equilibradas; se ainda não couber, menor."""
    if not p["titulo"]:
        return None
    t = p["titulo"].strip()
    if largura(pasta, FONTE_800, TITULO_PX, t) <= INTERNO_L:
        return {"linhas": [t], "px": TITULO_PX}
    palavras = t.split()
    if len(palavras) > 1:
        cortes = [(" ".join(palavras[:i]), " ".join(palavras[i:])) for i in range(1, len(palavras))]
        linhas = list(min(cortes, key=lambda c: max(largura(pasta, FONTE_800, TITULO_PX, x) for x in c)))
    else:
        linhas = [t]
    px = _maior_que_cabe(pasta, FONTE_800, linhas, TITULO_PX, TITULO_MIN, INTERNO_L)
    if px is None:
        raise ValueError(f"O título {t!r} não cabe no painel nem a {TITULO_MIN} px: encurte.")
    return {"linhas": linhas, "px": px}


def _altura_titulo(titulo: dict | None) -> int:
    return 0 if titulo is None else round(len(titulo["linhas"]) * titulo["px"] * 1.2) + 32


def _conteudo_numero(p: dict, pasta: Path, est: int, t_fim: float) -> tuple[dict, int]:
    d = p["dados"]
    casas, valor = d.get("casas_decimais", 0), float(d["valor"])
    pre, suf = d.get("prefixo") or "", d.get("sufixo") or ""
    textos = []
    for q in range(est + 1):
        frac = _ease((q / FPS - ENTRADA_S) / max(1e-6, t_fim - ENTRADA_S))
        textos.append(f"{pre}{formatar_br(valor * frac if q < est else valor, casas)}{suf}")
    px = _maior_que_cabe(pasta, FONTE_800, textos, NUMERO_PX[1], NUMERO_PX[0], INTERNO_L)
    if px is None:
        raise ValueError(f"O número {textos[-1]!r} não cabe no painel nem a {NUMERO_PX[0]} px: encurte o "
                         "prefixo, o sufixo ou as casas decimais.")
    legenda = (d.get("legenda") or "").strip()
    if legenda and largura(pasta, FONTE_600, LEGENDA_PX, legenda) > INTERNO_L:
        raise ValueError(f"A legenda {legenda!r} não cabe no painel: encurte.")
    altura = round(px * 0.82) + (24 + LEGENDA_PX if legenda else 0)
    return {"textos": textos, "px": px, "legenda": legenda}, altura


def _conteudo_barras(p: dict, pasta: Path) -> tuple[dict, int]:
    d = p["dados"]
    itens, unidade = d["itens"], d.get("unidade") or ""
    casas = 0 if all(float(i["valor"]).is_integer() for i in itens) else 2
    valores = [com_unidade(formatar_br(float(i["valor"]), casas), unidade) for i in itens]
    larg_valor = max(largura(pasta, FONTE_800, VALOR_PX, v) for v in valores)
    for i in itens:
        if largura(pasta, FONTE_600, ROTULO_PX, i["rotulo"]) > INTERNO_L:
            raise ValueError(f"O rótulo {i['rotulo']!r} não cabe no painel: encurte.")
    barra_max = INTERNO_L - larg_valor - 16
    if barra_max < 200:
        raise ValueError("Os valores das barras são longos demais para sobrar espaço para as barras.")
    maior = max(float(i["valor"]) for i in itens) or 1.0
    barras = [{"rotulo": i["rotulo"], "valor": v, "largura": round(barra_max * float(i["valor"]) / maior),
               "cor": SOL if i["rotulo"] == d.get("destacar") else CIMENTO} for i, v in zip(itens, valores)]
    linha = ROTULO_PX + 12 + BARRA_ALTURA
    return {"barras": barras, "linha": linha, "vao": 28}, len(itens) * linha + (len(itens) - 1) * 28


def _conteudo_lista(p: dict, pasta: Path) -> tuple[dict, int]:
    itens = [i.strip() for i in p["dados"]["itens"]]
    recuo = 2 * MARCADOR_R + 24
    px = _maior_que_cabe(pasta, FONTE_600, itens, ITEM_PX, ITEM_MIN, INTERNO_L - recuo)
    if px is None:
        raise ValueError(f"Um item da lista não cabe no painel nem a {ITEM_MIN} px: encurte.")
    linha = round(px * 1.25)
    return {"itens": itens, "px": px, "linha": linha, "vao": 24, "recuo": recuo}, len(itens) * linha + (len(itens) - 1) * 24


def _quebrar(pasta: Path, palavras: list[str], px: int) -> list[list[int]]:
    """Índices das palavras de cada linha, quebrando quando a linha passa da largura do painel."""
    linhas, atual = [], []
    for k in range(len(palavras)):
        tentativa = atual + [k]
        if atual and largura(pasta, FONTE_800, px, " ".join(palavras[i] for i in tentativa)) > INTERNO_L:
            linhas.append(atual)
            atual = [k]
        else:
            atual = tentativa
    return linhas + [atual]


def _conteudo_frase(p: dict, pasta: Path) -> tuple[dict, int]:
    d = p["dados"]
    palavras = d["texto"].split()
    k = indice_destaque(d["texto"], d.get("destaque"))
    for px in range(FRASE_PX[1], FRASE_PX[0] - 1, -2):
        linhas = _quebrar(pasta, palavras, px)
        cabe = all(largura(pasta, FONTE_800, px, " ".join(palavras[i] for i in ln)) <= INTERNO_L for ln in linhas)
        if len(linhas) <= FRASE_LINHAS and cabe:
            break
    else:
        raise ValueError(f"A frase não cabe em {FRASE_LINHAS} linhas nem a {FRASE_PX[0]} px: encurte.")
    linha = round(px * 1.2)
    conteudo = {"px": px, "linha": linha,
                "linhas": [[[palavras[i], i == k] for i in ln] for ln in linhas]}
    return conteudo, len(linhas) * linha


def desenhar(p: dict, pasta_fontes: Path) -> dict:
    """Tudo o que o corpo JS precisa, já medido e posicionado (vai em camada["desenho"])."""
    total, est = quadros(float(p["duracao"]))
    t_fim = est / FPS
    titulo = _titulo(p, pasta_fontes)
    if p["tipo"] == "numero":
        conteudo, altura = _conteudo_numero(p, pasta_fontes, est, t_fim)
    elif p["tipo"] == "barras":
        conteudo, altura = _conteudo_barras(p, pasta_fontes)
    elif p["tipo"] == "frase":
        conteudo, altura = _conteudo_frase(p, pasta_fontes)
    else:
        conteudo, altura = _conteudo_lista(p, pasta_fontes)
    h = 2 * PAD + _altura_titulo(titulo) + altura
    if h > ALTURA_MAX:
        raise ValueError(f"O gráfico ficou com {h} px de altura, mais que 40% do quadro ({ALTURA_MAX} px): "
                         "tire o título ou itens.")
    y = TOPO_Y if p["modo"] == "sobreposicao" and p["posicao"] == "topo" else round(CENTRO_Y - h / 2)
    if y + h > LIMITE_LEGENDA:  # não acontece com os limites de hoje; fica como trava
        raise ValueError("O gráfico invadiria a faixa da legenda.")
    return {"tipo": p["tipo"], "fps": FPS, "total": total, "est": est, "tFim": t_fim, "modo": p["modo"],
            "fundo": FUNDOS[p["fundo"]], "fundoGradual": p["transicao_fundo"] == "gradual", "painel": {"x": PAINEL_X, "y": y, "l": PAINEL_L, "a": h},
            "titulo": titulo, "conteudo": conteudo}


# ------------------------------------------------------------------ corpo JS

_JS = r"""
;(() => {
  const D = __DADOS__;
  const esc = s => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  const cl = p => Math.max(0, Math.min(1, p));
  const ease = p => 1 - Math.pow(1 - cl(p), 3);
  const P = D.painel, X = __IX__, L = __IL__, PAD = __PAD__;
  const txt = (x, y, s, px, peso, cor, anc = 'start', extra = '') =>
    `<text x="${x}" y="${y}" font-family="Inter" font-weight="${peso}" font-size="${px}" fill="${cor}" ` +
    `text-anchor="${anc}" ${extra}>${esc(s)}</text>`;
  function titulo(topo, centro) {
    if (!D.titulo) return ['', topo];
    const T = D.titulo, lh = Math.round(T.px * 1.2);
    const s = T.linhas.map((l, i) => centro ? txt(540, topo + Math.round(T.px * 0.92) + i * lh, l, T.px, 800, '#FFFFFF', 'middle')
                                            : txt(X, topo + Math.round(T.px * 0.92) + i * lh, l, T.px, 800, '#FFFFFF')).join('');
    return [s, topo + T.linhas.length * lh + 32];
  }
  function numero(q, topo) {
    const C = D.conteudo, s = C.textos[Math.min(q, C.textos.length - 1)];
    let out = txt(540, topo + Math.round(C.px * 0.76), s, C.px, 800, '#FFFFFF', 'middle');
    if (C.legenda) out += txt(540, topo + Math.round(C.px * 0.82) + 24 + Math.round(__LPX__ * 0.8), C.legenda, __LPX__, 600, '#FFFFFF', 'middle');
    return out;
  }
  function barras(t, topo) {
    const C = D.conteudo, n = C.barras.length, d = Math.max(0.05, (D.tFim - __ENT__) - __AB__ * (n - 1));
    return C.barras.map((b, i) => {
      const y = topo + i * (C.linha + C.vao), t0 = __ENT__ + __AB__ * i, e = ease((t - t0) / d);
      const w = Math.round(b.largura * e), by = y + __RPX__ + 12;
      return txt(X, y + Math.round(__RPX__ * 0.8), b.rotulo, __RPX__, 600, '#FFFFFF') +
        `<rect x="${X}" y="${by}" width="${w}" height="__BA__" rx="8" fill="${b.cor}"/>` +
        txt(X + w + 16, by + Math.round(__BA__ / 2 + __VPX__ * 0.36), b.valor, __VPX__, 800, '#FFFFFF', 'start',
            `opacity="${cl((t - t0) / 0.2).toFixed(3)}"`);
    }).join('');
  }
  function lista(t, topo) {
    const C = D.conteudo, n = C.itens.length;
    const d = Math.max(0.05, Math.min(__IS__, (D.tFim - __ENT__) - __AI__ * (n - 1)));
    return C.itens.map((s, i) => {
      const y = topo + i * (C.linha + C.vao), e = ease((t - (__ENT__ + __AI__ * i)) / d);
      if (e <= 0) return '';
      const meio = y + Math.round(C.linha / 2);
      return `<g transform="translate(0 ${Math.round(40 * (1 - e))})" opacity="${e.toFixed(3)}">` +
        `<circle cx="${X + __MR__}" cy="${meio}" r="__MR__" fill="__AZUL__"/>` +
        txt(X + C.recuo, meio + Math.round(C.px * 0.36), s, C.px, 600, '#FFFFFF') + '</g>';
    }).join('');
  }
  function frase(t, topo) {
    const C = D.conteudo, n = C.linhas.length;
    const d = Math.max(0.05, Math.min(__IS__, (D.tFim - __ENT__) - __AL__ * (n - 1)));
    return C.linhas.map((ln, i) => {
      const e = ease((t - (__ENT__ + __AL__ * i)) / d);
      if (e <= 0) return '';
      const base = topo + i * C.linha + Math.round(C.px * 0.95);
      const spans = ln.map(([w, sol], j) => `<tspan fill="${sol ? '__SOL__' : '#FFFFFF'}">${esc(w)}${j < ln.length - 1 ? ' ' : ''}</tspan>`).join('');
      return `<g transform="translate(0 ${Math.round(40 * (1 - e))})" opacity="${e.toFixed(3)}">` +
        `<text x="540" y="${base}" font-family="Inter" font-weight="800" font-size="${C.px}" text-anchor="middle" ` +
        `xml:space="preserve">${spans}</text></g>`;
    }).join('');
  }
  window.CAMADA = {fps: D.fps, largura: __W__, altura: __H__, totalQuadros: D.total, estaticoAPartir: D.est,
    render(q) {
      const t = q / D.fps, e = ease(t / __ENT__), dy = Math.round(40 * (1 - e));
      const tela = D.modo === 'tela_cheia';
      // Na tela cheia o fundo entra seco ou, com transicao_fundo gradual, junto com o conteúdo (0,4 s).
      const fundo = tela ? `<rect x="0" y="0" width="__W__" height="__H__" fill="${D.fundo}"` +
          (D.fundoGradual ? ` opacity="${e.toFixed(3)}"/>` : '/>')
        : `<rect x="${P.x}" y="${P.y}" width="${P.l}" height="${P.a}" rx="__RAIO__" fill="${D.fundo}" fill-opacity="__OP__"/>`;
      const [tt, topo] = titulo(P.y + PAD, D.tipo === 'numero' || D.tipo === 'frase');
      const corpo = D.tipo === 'numero' ? numero(q, topo) : D.tipo === 'barras' ? barras(t, topo)
        : D.tipo === 'frase' ? frase(t, topo) : lista(t, topo);
      PALCO.innerHTML = (tela ? fundo : '') +
        `<g transform="translate(0 ${dy})" opacity="${e.toFixed(3)}">${tela ? '' : fundo}${tt}${corpo}</g>`;
    }};
})();
"""


def corpo(camada: dict) -> str:
    desenho = camada.get("desenho")
    if not desenho:
        raise motor_html.ErroCamada(f"Camada {camada['id']}: o gráfico não tem desenho (crie de novo pelo grafico_animado).")
    dados = json.dumps(desenho, ensure_ascii=True).replace("</", "<\\/")
    trocas = {"__IX__": INTERNO_X, "__IL__": INTERNO_L, "__PAD__": PAD,
              "__LPX__": LEGENDA_PX, "__RPX__": ROTULO_PX, "__VPX__": VALOR_PX, "__BA__": BARRA_ALTURA,
              "__ENT__": ENTRADA_S, "__AB__": ATRASO_BARRA, "__AI__": ATRASO_ITEM, "__AL__": ATRASO_LINHA, "__SOL__": SOL, "__IS__": ITEM_S,
              "__MR__": MARCADOR_R, "__AZUL__": AZUL_400, "__W__": video.LARGURA, "__H__": video.ALTURA,
              "__RAIO__": RAIO, "__OP__": OPACIDADE_PAINEL}
    js = _JS
    for k in sorted(trocas, key=len, reverse=True):
        js = js.replace(k, str(trocas[k]))
    # Os dados entram por último: um rótulo com "__IX__" não pode ser trocado como se fosse marca do modelo.
    return js.replace("__DADOS__", dados)


def resumo(p: dict) -> str:
    d = p["dados"]
    if p["tipo"] == "numero":
        return f"número {d.get('prefixo') or ''}{formatar_br(float(d['valor']), d.get('casas_decimais', 0))}{d.get('sufixo') or ''}"
    if p["tipo"] == "barras":
        return f"barras: {', '.join(i['rotulo'] for i in d['itens'])}"
    if p["tipo"] == "frase":
        return f"frase: {d['texto']}"
    return f"lista: {', '.join(d['itens'])}"


motor_html.GERADORES["grafico"] = corpo
camadas.RESUMOS["grafico"] = resumo
