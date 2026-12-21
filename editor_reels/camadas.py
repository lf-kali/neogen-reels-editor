"""Camadas da edição (fase 4): o que vai por cima do vídeo base sem ser queimado nele.

Cada camada fica em _editor/camadas.json. Criar, editar ou remover uma camada não
invalida nenhuma etapa: só o compor precisa rodar de novo. A legenda nunca é camada.
Os tempos são os do vídeo montado (os mesmos de falas_montadas).

Formato:
    {"versao": 1, "camadas": [{"id": "c3", "tipo": "texto", "inicio": 0.4, "fim": 2.8, "z": 20,
      "mescla": "normal", "opacidade": 1, "params": {...},
      "render": {"hash": "...", "arquivo": "camada-c3-<hash8>.webm", "estatico_a_partir": 0.5}}]}

O render é cache: só roda de novo quando o hash muda. Os arquivos de render ficam soltos em
_editor/ (camada-<id>-<hash8>.webm), porque a pasta do Drive só abre um nível de subpasta.
"""

from __future__ import annotations

import hashlib
import json
import math
import re

from .pastas import SUB_EDITOR, Pasta

ARQ_CAMADAS = "camadas.json"
VERSAO = 1
TIPOS = ("texto", "logo", "midia", "html", "grafico")
# z padrão de cada tipo: o maior fica por cima. A legenda fica acima de tudo (é queimada depois).
Z_PADRAO = {"html": 10, "midia": 15, "grafico": 20, "texto": 30, "logo": 40}
# Campos comuns que cada ferramenta deixa voltar ao padrão com restaurar (a logo é sempre mescla normal).
COMUNS_RESTAURAVEIS = {"texto": ("z", "mescla", "opacidade"), "logo": ("z", "opacidade"),
                       "html": ("z", "mescla", "opacidade"), "grafico": ("z",),
                       "midia": ("z", "mescla", "opacidade")}
# Resumo de uma linha dos params, para os tipos que não têm um campo de texto óbvio (o módulo do tipo registra).
RESUMOS: dict = {}
# Nomes do CSS (mix-blend-mode) -> all_mode do filtro blend do ffmpeg.
MESCLAS = {
    "normal": None, "multiply": "multiply", "screen": "screen", "overlay": "overlay",
    "darken": "darken", "lighten": "lighten", "difference": "difference", "exclusion": "exclusion",
    "soft-light": "softlight", "hard-light": "hardlight", "color-dodge": "dodge",
    "color-burn": "burn",
}
MESCLAS_FORA = ("hue", "saturation", "color", "luminosity")
PREFIXO_RENDER = "camada-"
_ID = re.compile(r"^c(\d+)$")


def vazio() -> dict:
    return {"versao": VERSAO, "camadas": []}


def ler(pasta: Pasta) -> dict:
    doc = pasta.ler_json(ARQ_CAMADAS) or vazio()
    if doc.get("versao") != VERSAO:
        raise ValueError(f"camadas.json na versão {doc.get('versao')!r}; este servidor lê a versão {VERSAO}.")
    return {"versao": VERSAO, "camadas": list(doc.get("camadas", []))}


def gravar(pasta: Pasta, doc: dict) -> None:
    pasta.gravar_json(ARQ_CAMADAS, doc)


def achar(doc: dict, cid: str) -> dict | None:
    return next((c for c in doc["camadas"] if c["id"] == cid), None)


def novo_id(doc: dict) -> str:
    numeros = [int(m.group(1)) for c in doc["camadas"] if (m := _ID.match(c["id"]))]
    return f"c{max(numeros, default=0) + 1}"


def validar(camada: dict) -> None:
    """Confere os campos comuns de uma camada (os params são conferidos pela ferramenta de cada tipo)."""
    if camada["tipo"] not in TIPOS:
        raise ValueError(f"Tipo de camada {camada['tipo']!r} não existe. Use um destes: {', '.join(TIPOS)}.")
    if not (math.isfinite(camada["inicio"]) and math.isfinite(camada["fim"])):
        raise ValueError("Os tempos da camada precisam ser números finitos (segundos do vídeo montado).")
    if not 0 <= camada["inicio"] < camada["fim"]:
        raise ValueError(f"Tempo da camada inválido: início {camada['inicio']} e fim {camada['fim']} "
                         "(o início vem antes do fim, a partir de 0).")
    mescla = camada.get("mescla", "normal")
    if mescla in MESCLAS_FORA:
        raise ValueError(f"O modo de mesclagem {mescla!r} não é suportado. Use um destes: {', '.join(MESCLAS)}.")
    if mescla not in MESCLAS:
        raise ValueError(f"Modo de mesclagem {mescla!r} não existe. Use um destes: {', '.join(MESCLAS)}.")
    if not 0 <= camada.get("opacidade", 1) <= 1:
        raise ValueError("A opacidade vai de 0 a 1.")


def conferir_restaurar(tipo: str, restaurar, padroes: dict, informados) -> frozenset:
    """Campos que voltam ao padrão na edição: só os que têm padrão (os params do tipo e os comuns que a
    ferramenta aceita) e nunca um campo que veio com valor na mesma chamada."""
    pedidos = frozenset(restaurar or ())
    validos = set(padroes) | set(COMUNS_RESTAURAVEIS[tipo])
    desconhecidos = pedidos - validos
    if desconhecidos:
        raise ValueError(f"Não dá para restaurar {', '.join(sorted(desconhecidos))} na camada {tipo}: "
                         f"só campos com padrão ({', '.join(sorted(validos))}).")
    conflito = pedidos & set(informados)
    if conflito:
        raise ValueError(f"{', '.join(sorted(conflito))} veio com valor e em restaurar na mesma chamada: "
                         "escolha um dos dois.")
    return pedidos


def montar(doc: dict, tipo: str, inicio: float, fim: float, params: dict, cid: str | None = None,
           z: int | None = None, mescla: str | None = None, opacidade: float | None = None,
           restaurar=()) -> dict:
    """Camada nova (sem id) ou edição de uma que existe (com id). Ainda sem render. Na edição, z, mescla
    e opacidade não informados ficam como estavam, menos os que estão em restaurar (voltam ao padrão)."""
    if tipo not in TIPOS:
        raise ValueError(f"Tipo de camada {tipo!r} não existe. Use um destes: {', '.join(TIPOS)}.")
    if cid is not None:
        atual = achar(doc, cid)
        if atual is None:
            raise ValueError(f"Não existe camada {cid!r}. Camadas: {', '.join(c['id'] for c in doc['camadas']) or 'nenhuma'}.")
        if atual["tipo"] != tipo:
            raise ValueError(f"A camada {cid} é do tipo {atual['tipo']}, não {tipo}. Remova e crie de novo.")
        if z is None and "z" not in restaurar:
            z = atual["z"]
        if mescla is None and "mescla" not in restaurar:
            mescla = atual.get("mescla", "normal")
        if opacidade is None and "opacidade" not in restaurar:
            opacidade = atual.get("opacidade", 1.0)
    camada = {
        "id": cid or novo_id(doc), "tipo": tipo, "inicio": round(float(inicio), 3), "fim": round(float(fim), 3),
        "z": Z_PADRAO[tipo] if z is None else int(z), "mescla": mescla or "normal",
        "opacidade": 1.0 if opacidade is None else float(opacidade),
        "params": params,
    }
    validar(camada)
    if cid is not None and atual.get("render"):
        camada["render"] = atual["render"]  # o hash decide se o render ainda vale
    if cid is not None and atual.get("origem"):
        camada["origem"] = atual["origem"]  # camada criada pelo legendar (gancho, cta, logo): continua dele
    return camada


def salvar(doc: dict, camada: dict) -> dict:
    """Documento novo com a camada incluída (ou trocada, se o id já existir)."""
    outras = [c for c in doc["camadas"] if c["id"] != camada["id"]]
    if len(outras) == len(doc["camadas"]):
        return {**doc, "camadas": [*doc["camadas"], camada]}
    return {**doc, "camadas": [camada if c["id"] == camada["id"] else c for c in doc["camadas"]]}


def remover(doc: dict, cid: str) -> tuple[dict, dict]:
    """(documento sem a camada, camada removida)."""
    camada = achar(doc, cid)
    if camada is None:
        existentes = ", ".join(c["id"] for c in doc["camadas"]) or "nenhuma"
        raise ValueError(f"Não existe camada {cid!r}. Camadas: {existentes}.")
    return {**doc, "camadas": [c for c in doc["camadas"] if c["id"] != cid]}, camada


def ordenadas(camadas: list[dict]) -> list[dict]:
    """Ordem de empilhamento: z, depois início (a de baixo primeiro)."""
    return sorted(camadas, key=lambda c: (c["z"], c["inicio"]))


def _texto_curto(params: dict) -> str:
    for chave in ("texto", "arquivo", "montagem", "tipo_grafico", "descricao", "cena"):
        if params.get(chave):
            valor = str(params[chave]).replace("\n", " / ")
            return valor if len(valor) <= 40 else valor[:39] + "…"
    return ""


def resumo(camada: dict) -> str:
    """Uma linha por camada, para o listar_camadas."""
    gerar = RESUMOS.get(camada["tipo"])
    extra = gerar(camada["params"]) if gerar else _texto_curto(camada.get("params", {}))
    extra = extra if len(extra) <= 40 else extra[:39] + "…"
    partes = [f"{camada['id']} {camada['tipo']}", f"{camada['inicio']:.2f}–{camada['fim']:.2f} s",
              f"z {camada['z']}"]
    if camada.get("mescla", "normal") != "normal":
        partes.append(camada["mescla"])
    if camada.get("opacidade", 1) < 1:
        partes.append(f"opacidade {camada['opacidade']:.2f}")
    return " · ".join(partes) + (f": {extra}" if extra else "")


def listar(doc: dict) -> list[dict]:
    return [{"id": c["id"], "tipo": c["tipo"], "inicio": c["inicio"], "fim": c["fim"], "z": c["z"],
             "mescla": c.get("mescla", "normal"), "resumo": resumo(c)} for c in ordenadas(doc["camadas"])]


# ------------------------------------------------------------------ depois de um cortar novo


def _duracao_clipe(c: dict) -> float:
    return float(c["fim"]) - float(c["inicio"])


def _mesmo_clipe(a: dict, b: dict) -> bool:
    return a["arquivo"] == b["arquivo"] and abs(a["inicio"] - b["inicio"]) < 1e-3 and abs(a["fim"] - b["fim"]) < 1e-3


def primeira_mudanca(antigos: list[dict], novos: list[dict]) -> float | None:
    """Segundo do vídeo montado em que a montagem nova deixa de ser igual à antiga (None: igual)."""
    t = 0.0
    for a, b in zip(antigos, novos):
        if not _mesmo_clipe(a, b):
            return round(t, 3)
        t += _duracao_clipe(b)
    if len(antigos) == len(novos):
        return None
    return round(t, 3)


def para_revisar(camadas: list[dict], antigos: list[dict] | None, novos: list[dict], nova_duracao: float) -> list[str]:
    """Ids das camadas que o cortar novo pode ter deslocado: as que passam da nova duração e as que
    ainda estão na tela depois do ponto em que a montagem mudou. Nenhuma é apagada."""
    if not camadas:
        return []
    mudanca = 0.0 if antigos is None else primeira_mudanca(antigos, novos)
    ids = []
    for c in ordenadas(camadas):
        fora = c["fim"] > nova_duracao + 1e-3
        depois = mudanca is not None and c["fim"] > mudanca + 1e-3
        if fora or depois:
            ids.append(c["id"])
    return ids


def assinatura(doc: dict) -> str:
    """Resumo do que as camadas pedem (sem o cache de render): muda quando uma camada é criada, editada
    ou removida. O compor guarda a assinatura; legendar e exportar avisam quando ela não bate mais."""
    sem_render = sorted(({k: v for k, v in c.items() if k != "render"} for c in doc["camadas"]),
                        key=lambda c: c["id"])
    return hashlib.sha256(json.dumps(sem_render, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def arquivos_de_render(pasta: Pasta) -> list[str]:
    return [a.nome for a in pasta.listar(SUB_EDITOR) if a.nome.startswith(PREFIXO_RENDER)]
