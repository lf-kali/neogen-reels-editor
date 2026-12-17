"""camada_html (fase 4): cena livre em SVG/JS, renderizada pelo motor HTML (Chromium sem tela).

A cena é um corpo JS que define `const CENA = {dur, fn: t => svg}`: fn devolve o SVG do quadro, com t
em segundos dentro da camada. O servidor embrulha a cena no contrato window.CAMADA (motor_html), com o
kit e as fontes. O fim da camada é início + dur (lido no render).

modo tela_cheia (decisão do Kali, 16/12/2026): um fundo sólido (cor_fundo, padrão grafite) atrás da
cena, para o vídeo não aparecer por baixo. A legenda continua por cima.
"""

from __future__ import annotations

import json

from . import motor_html, video

MODOS = ("sobreposicao", "tela_cheia")
FPS = motor_html.FPS_ACEITOS
CORES_FUNDO = ("grafite", "primary", "marca", "cimento", "papel", "branco", "sol")
PADROES = {"fps": 30, "modo": "sobreposicao", "estatico_a_partir": None, "cor_fundo": "grafite"}
CAMPOS = ("cena", *PADROES)


def validar(p: dict) -> None:
    if not isinstance(p.get("cena"), str) or not p["cena"].strip():
        raise ValueError("A camada html precisa de cena: um corpo JS com const CENA = {dur, fn: t => svg}.")
    if len(p["cena"].encode("utf-8")) > motor_html.MAX_CORPO:
        raise ValueError(f"A cena passou de {motor_html.MAX_CORPO // (1024 * 1024)} MB.")
    if p["fps"] not in FPS:
        raise ValueError("fps da camada html é 12 (visual feito à mão do motion) ou 30.")
    if p["modo"] not in MODOS:
        raise ValueError(f"modo {p['modo']!r} não existe. Use sobreposicao ou tela_cheia.")
    if p["cor_fundo"] not in CORES_FUNDO:
        raise ValueError(f"cor_fundo {p['cor_fundo']!r} não existe. Use um destes: {', '.join(CORES_FUNDO)}.")
    est = p["estatico_a_partir"]
    if est is not None and (isinstance(est, bool) or not isinstance(est, (int, float)) or est < 0):
        raise ValueError("estatico_a_partir é um segundo dentro da camada (0 ou mais).")


def _sem(atual: dict | None, restaurar) -> dict:
    """Os parâmetros atuais menos os que voltam ao padrão."""
    return {k: v for k, v in (atual or {}).items() if k not in restaurar}


def normalizar(parcial: dict, atual: dict | None = None, restaurar=()) -> dict:
    desconhecidos = set(parcial) - set(CAMPOS)
    if desconhecidos:
        raise ValueError(f"Parâmetro(s) que a camada html não conhece: {', '.join(sorted(desconhecidos))}.")
    p = {**PADROES, **_sem(atual, restaurar), **parcial}
    p = {k: p.get(k) for k in CAMPOS}
    validar(p)
    return p


def corpo(camada: dict) -> str:
    p = camada["params"]
    fundo = (f"<rect x='0' y='0' width='{video.LARGURA}' height='{video.ALTURA}' fill='${{K.{p['cor_fundo']}}}'/>"
             if p["modo"] == "tela_cheia" else "")
    est = "undefined" if p["estatico_a_partir"] is None else repr(float(p["estatico_a_partir"]))
    return (
        f"{p['cena']}\n;(() => {{\n"
        "  if (typeof CENA !== 'object' || CENA === null || typeof CENA.fn !== 'function' || !(CENA.dur > 0))\n"
        "    throw new Error('A cena precisa definir const CENA = {dur: segundos, fn: t => svg}.');\n"
        f"  const fps = {p['fps']}, total = Math.max(1, Math.round(CENA.dur * fps)), est = {est};\n"
        "  if (est !== undefined && Math.round(est * fps) >= total)\n"
        "    throw new Error('estatico_a_partir (' + est + ' s) passa da duração da cena (' + CENA.dur + ' s).');\n"
        f"  const fundo = `{fundo}`;\n"
        f"  window.CAMADA = {{fps, largura: {video.LARGURA}, altura: {video.ALTURA}, totalQuadros: total,\n"
        "    estaticoAPartir: est === undefined ? undefined : Math.round(est * fps),\n"
        "    render(q) { PALCO.innerHTML = fundo + CENA.fn(q / fps); }};\n"
        "})();"
    )


def resumo(p: dict) -> str:
    primeira = p["cena"].strip().splitlines()[0] if p["cena"].strip() else ""
    return json.dumps(primeira, ensure_ascii=False)[1:-1]


motor_html.GERADORES["html"] = corpo
