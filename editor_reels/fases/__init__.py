"""Ordem das etapas que produzem vídeo, para as fases 1, 2 e 3 se encaixarem.

Cada etapa grava um MP4 em _editor/ e se registra em _editor/estado.json.
Uma etapa lê o vídeo da última etapa anterior a ela que já rodou, e o
exportar pega a última de todas.

Fase 1: montagem, legenda. Fase 2: cor, audio. Fase 3, sessão 2: efeitos (zoom e
B-roll), entre a cor e o áudio; gancho, CTA e logo vão dentro da legenda.
Fase 4: compor (camadas de _editor/camadas.json sobre o vídeo base), entre o áudio e a
legenda; a legenda fica sempre por cima, queimada no vídeo do compor.

A capa não é etapa de vídeo: fica em estado["capa"], fora de ORDEM, para o
exportar não confundir a capa com o último vídeo. Ela usa o quadro das etapas de
IMAGEM_DA_CAPA, então só vale enquanto nenhuma delas rodar de novo.
"""

from __future__ import annotations

ORDEM = ["montagem", "cor", "efeitos", "audio", "compor", "legenda"]
IMPLEMENTADAS = set(ORDEM)
# Etapas que mudam a imagem antes da legenda: refazer uma delas invalida a capa.
IMAGEM_DA_CAPA = {"montagem", "cor", "efeitos", "compor"}


def anteriores(etapa: str) -> list[str]:
    return ORDEM[: ORDEM.index(etapa)]


def ultima(estado: dict, ate: str | None = None) -> str | None:
    """Última etapa já feita, opcionalmente só entre as anteriores a `ate`."""
    feitas = estado.get("etapas", {})
    candidatas = anteriores(ate) if ate else ORDEM
    for nome in reversed(candidatas):
        if nome in feitas:
            return nome
    return None


def capa_valida(estado: dict) -> bool:
    capa = estado.get("capa") or {}
    return bool(capa) and not capa.get("pendente")


def invalidadas(estado: dict, etapa: str) -> list[str]:
    """Etapas já feitas depois de `etapa`: deixam de valer quando ela roda de novo.
    Inclui "capa" quando a etapa muda a imagem e já havia uma capa valendo."""
    feitas = estado.get("etapas", {})
    lista = [nome for nome in ORDEM[ORDEM.index(etapa) + 1:] if nome in feitas]
    if capa_valida(estado) and _mexe_na_capa(estado, etapa):
        lista.append("capa")
    return lista


def _mexe_na_capa(estado: dict, etapa: str) -> bool:
    """A etapa muda a imagem, ou tira de cena a etapa de onde a capa saiu (ex.: tratar_audio de novo
    apaga o compor, e uma capa feita do compor não corresponde mais ao vídeo)."""
    origem = (estado.get("capa") or {}).get("origem")
    sai = origem in ORDEM and ORDEM.index(origem) > ORDEM.index(etapa)
    return etapa in IMAGEM_DA_CAPA or sai


def registrar(estado: dict, etapa: str, dados: dict) -> dict:
    """Registra a etapa e invalida as que vêm depois dela (precisam rodar de novo).
    Uma capa que dependia da imagem fica marcada como pendente (não é apagada)."""
    etapas = dict(estado.get("etapas", {}))
    for depois in ORDEM[ORDEM.index(etapa) + 1:]:
        etapas.pop(depois, None)
    etapas[etapa] = dados
    novo = {**estado, "etapas": etapas}
    if estado.get("capa") and _mexe_na_capa(estado, etapa):
        novo["capa"] = {**estado["capa"], "pendente": True}
    return novo
