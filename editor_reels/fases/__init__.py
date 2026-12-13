"""Ordem das etapas que produzem vídeo, para as fases 1, 2 e 3 se encaixarem.

Cada etapa grava um MP4 em _editor/ e se registra em _editor/estado.json.
Uma etapa lê o vídeo da última etapa anterior a ela que já rodou, e o
exportar pega a última de todas. Assim a fase 2 (cor, áudio) entra entre a
montagem e a legenda sem mudar as ferramentas que já existem.

Fase 1 (pronta): montagem, legenda.
Fase 2 (pronta): cor, audio. Também a exportação só com a voz.
Fase 3 (planejada): enfase (zoom), sobreposicao (B-roll, logo, textos), capa.
"""

from __future__ import annotations

ORDEM = ["montagem", "cor", "audio", "enfase", "sobreposicao", "legenda"]
IMPLEMENTADAS = {"montagem", "cor", "audio", "legenda"}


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


def invalidadas(estado: dict, etapa: str) -> list[str]:
    """Etapas já feitas depois de `etapa`: deixam de valer quando ela roda de novo."""
    feitas = estado.get("etapas", {})
    return [nome for nome in ORDEM[ORDEM.index(etapa) + 1:] if nome in feitas]


def registrar(estado: dict, etapa: str, dados: dict) -> dict:
    """Registra a etapa e invalida as que vêm depois dela (precisam rodar de novo)."""
    etapas = dict(estado.get("etapas", {}))
    for depois in ORDEM[ORDEM.index(etapa) + 1:]:
        etapas.pop(depois, None)
    etapas[etapa] = dados
    return {**estado, "etapas": etapas}
