"""O que cada ferramenta faz, do começo ao fim, sobre uma pasta de Reels.

Cada etapa usa uma pasta temporária própria no container e apaga tudo no fim.
Os intermediários (montado.mp4, legendado.mp4) ficam em _editor/ no Drive,
para a etapa seguinte poder rodar mesmo depois de o servidor reiniciar, e
saem de lá no exportar.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from . import cortes, exportar, fases, legenda, transcricao, video
from .config import Config
from .pastas import SUB_EDITOR, Pasta, videos_brutos
from .trabalhos import Progresso

ARQ_TRANSCRICAO = "transcricao.json"
ARQ_MONTAGEM = "montagem.json"
ARQ_ESTADO = "estado.json"
# Cada prévia é gravada como <nome>-vN.mp4: nome novo a cada versão, para o Drive
# não mostrar a versão antiga enquanto processa o vídeo novo.
PREVIA_CORTES = "previa-cortes"
PREVIA_LEGENDA = "previa-legenda"
FINAL = "01.mp4"


@contextmanager
def _temp(cfg: Config):
    cfg.pasta_trabalho.mkdir(parents=True, exist_ok=True)
    d = Path(tempfile.mkdtemp(dir=cfg.pasta_trabalho))
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _estado(pasta: Pasta) -> dict:
    return pasta.ler_json(ARQ_ESTADO) or {"etapas": {}}


def _previas(pasta: Pasta, base: str) -> list[tuple[str, int]]:
    """Prévias de um tipo na pasta, com o número da versão (0 = nome antigo, sem número)."""
    padrao = re.compile(rf"^{re.escape(base)}(?:-v(\d+))?\.mp4$")
    achadas = ((a.nome, padrao.match(a.nome)) for a in pasta.listar())
    return [(nome, int(m.group(1) or 0)) for nome, m in achadas if m]


def _gravar_previa(pasta: Pasta, local: Path, base: str) -> str:
    """Grava a prévia com o próximo número de versão e manda as anteriores para a lixeira."""
    antigas = _previas(pasta, base)
    versao = max((v for _, v in antigas), default=0) + 1
    link = pasta.gravar(local, f"{base}-v{versao}.mp4", "video/mp4").link
    for nome, _ in antigas:
        pasta.apagar(nome)
    return link


def _apagar_previas(pasta: Pasta, base: str) -> list[str]:
    return [nome for nome, _ in _previas(pasta, base) if pasta.apagar(nome)]


# ------------------------------------------------------------------ transcrever


def transcrever(cfg: Config, pasta: Pasta, transcritor: transcricao.Transcritor, progresso: Progresso,
                forcar: bool = False) -> dict:
    brutos = videos_brutos(pasta)
    salvo = pasta.ler_json(ARQ_TRANSCRICAO) or {}
    if salvo.get("modelo") != transcritor.nome_modelo:
        salvo = {}
    arquivos = salvo.get("arquivos", {})
    feitos, reaproveitados = [], []
    with _temp(cfg) as tmp:
        for n, arq in enumerate(brutos, 1):
            atual = arquivos.get(arq.nome)
            if atual and atual.get("versao") == arq.versao and not forcar:
                reaproveitados.append(arq.nome)
                continue
            progresso(f"baixando {arq.nome} ({n}/{len(brutos)})")
            local = tmp / f"bruto-{n}{Path(arq.nome).suffix}"
            pasta.baixar(arq, local)
            progresso(f"transcrevendo {arq.nome} ({n}/{len(brutos)})")
            arquivos[arq.nome] = {"versao": arq.versao, **transcritor.transcrever(local)}
            local.unlink(missing_ok=True)
            feitos.append(arq.nome)
            # Grava a cada arquivo, para não perder o que já foi feito se cair.
            pasta.gravar_json(ARQ_TRANSCRICAO, {"modelo": transcritor.nome_modelo, "arquivos": arquivos})
    nomes = {a.nome for a in brutos}
    arquivos = {k: v for k, v in arquivos.items() if k in nomes}
    pasta.gravar_json(ARQ_TRANSCRICAO, {"modelo": transcritor.nome_modelo, "arquivos": arquivos})
    texto = "\n\n".join(transcricao.resumo_para_claude(a.nome, arquivos[a.nome]) for a in brutos)
    return {
        "arquivos": [a.nome for a in brutos],
        "transcritos_agora": feitos,
        "reaproveitados": reaproveitados,
        "transcricao": texto,
        "como_ler": "[início–fim] texto do trecho; embaixo, cada palavra@segundo. Use esses tempos em cortar.",
    }


# ------------------------------------------------------------------ cortar


def cortar(cfg: Config, pasta: Pasta, trechos: list[cortes.Trecho], opcoes: cortes.Opcoes,
           enquadramento: str, progresso: Progresso) -> dict:
    if not trechos:
        raise ValueError("Mande pelo menos um trecho.")
    brutos = {a.nome: a for a in videos_brutos(pasta)}
    faltando = sorted({t.arquivo for t in trechos} - brutos.keys())
    if faltando:
        raise ValueError(f"Não achei em bruto/: {', '.join(faltando)}. Arquivos: {', '.join(sorted(brutos))}")
    trans = (pasta.ler_json(ARQ_TRANSCRICAO) or {}).get("arquivos", {})
    if (opcoes.remover_silencios or opcoes.remover_vicios) and not all(t.arquivo in trans for t in trechos):
        raise ValueError("Rode transcrever antes: tirar silêncio e vícios depende do tempo das palavras.")
    palavras = {nome: d.get("palavras", []) for nome, d in trans.items()}

    clipes, palavras_saida = cortes.planejar(trechos, palavras, opcoes)
    with _temp(cfg) as tmp:
        locais: dict[str, Path] = {}
        usados = sorted({c.arquivo for c in clipes})
        for n, nome in enumerate(usados, 1):
            progresso(f"baixando {nome} ({n}/{len(usados)})")
            locais[nome] = tmp / f"bruto-{n}{Path(nome).suffix}"
            pasta.baixar(brutos[nome], locais[nome])
        progresso(f"montando {len(clipes)} cortes em 9:16")
        montado = tmp / "montado.mp4"
        duracao = cortes.montar(clipes, locais, montado, enquadramento)
        for p in locais.values():
            p.unlink(missing_ok=True)
        progresso("gerando a prévia")
        previa = tmp / f"{PREVIA_CORTES}.mp4"
        video.gerar_previa(montado, previa)
        progresso("salvando no Drive")
        pasta.gravar(montado, "montado.mp4", "video/mp4", sub=SUB_EDITOR)
        pasta.gravar_json(ARQ_MONTAGEM, {
            "duracao": round(duracao, 3),
            "clipes": [c.__dict__ for c in clipes],
            "palavras": palavras_saida,
            "trechos": [t.__dict__ for t in trechos],
            "opcoes": opcoes.__dict__,
            "enquadramento": enquadramento,
        })
        link = _gravar_previa(pasta, previa, PREVIA_CORTES)
    pasta.gravar_json(ARQ_ESTADO, fases.registrar(_estado(pasta), "montagem", {
        "arquivo": "montado.mp4", "duracao": round(duracao, 3), "em": time.time()}))
    _apagar_previas(pasta, PREVIA_LEGENDA)  # a legenda antiga não vale mais
    return {
        "previa": link,
        "duracao_s": round(duracao, 1),
        "cortes": len(clipes),
        "texto_montado": " ".join(w["p"] for w in palavras_saida),
        "proximo_passo": "Mostre a prévia ao Kali e espere o ok antes de legendar.",
    }


# ------------------------------------------------------------------ legendar


def legendar(cfg: Config, pasta: Pasta, progresso: Progresso, correcoes: list[dict] | None = None,
             posicao: str = "base", maiusculas: bool = False, destacar_palavra: bool = False) -> dict:
    estado = _estado(pasta)
    origem_etapa = fases.ultima(estado, ate="legenda")
    montagem = pasta.ler_json(ARQ_MONTAGEM)
    if origem_etapa is None or montagem is None:
        raise ValueError("Rode cortar antes de legendar.")
    palavras = legenda.aplicar_correcoes(montagem["palavras"], correcoes or [])
    if not palavras:
        raise ValueError("O vídeo montado não tem fala para legendar.")
    lista = legenda.frases(palavras, cfg.legenda)
    with _temp(cfg) as tmp:
        progresso("baixando o vídeo montado")
        origem = tmp / "origem.mp4"
        if not pasta.baixar_nome(estado["etapas"][origem_etapa]["arquivo"], origem, sub=SUB_EDITOR):
            raise ValueError("Não achei o vídeo montado em _editor/. Rode cortar de novo.")
        ass = tmp / "legenda.ass"
        ass.write_text(legenda.gerar_ass(lista, cfg.legenda, posicao, maiusculas, destacar_palavra), "utf-8")
        srt = tmp / "legenda.srt"
        srt.write_text(legenda.gerar_srt(lista), "utf-8")
        progresso(f"queimando {len(lista)} frases de legenda")
        saida = tmp / "legendado.mp4"
        legenda.queimar(origem, ass, saida, cfg.pasta_fontes)
        progresso("gerando a prévia")
        previa = tmp / f"{PREVIA_LEGENDA}.mp4"
        video.gerar_previa(saida, previa)
        progresso("salvando no Drive")
        pasta.gravar(saida, "legendado.mp4", "video/mp4", sub=SUB_EDITOR)
        pasta.gravar(ass, "legenda.ass", "text/plain", sub=SUB_EDITOR)
        pasta.gravar(srt, "legenda.srt", "application/x-subrip", sub=SUB_EDITOR)
        link = _gravar_previa(pasta, previa, PREVIA_LEGENDA)
    pasta.gravar_json(ARQ_ESTADO, fases.registrar(estado, "legenda", {
        "arquivo": "legendado.mp4", "frases": len(lista), "correcoes": correcoes or [], "em": time.time()}))
    return {
        "previa": link,
        "frases": [f"[{f['i']:.1f}] " + " ".join(w["p"] for w in f["palavras"]) for f in lista],
        "proximo_passo": "Mostre a prévia ao Kali. Erro de palavra se corrige com correcoes, sem recortar.",
    }


# ------------------------------------------------------------------ exportar


def exportar_final(cfg: Config, pasta: Pasta, progresso: Progresso, limpar: bool = True) -> dict:
    estado = _estado(pasta)
    etapa = fases.ultima(estado)
    if etapa is None:
        raise ValueError("Rode cortar antes de exportar.")
    with _temp(cfg) as tmp:
        progresso(f"baixando o vídeo da etapa {etapa}")
        origem = tmp / "origem.mp4"
        if not pasta.baixar_nome(estado["etapas"][etapa]["arquivo"], origem, sub=SUB_EDITOR):
            raise ValueError("Não achei o vídeo da última etapa em _editor/.")
        progresso("exportando em H.264 1080x1920")
        final = tmp / FINAL
        info = exportar.exportar(origem, final, cfg.limite_mb)
        progresso("salvando 01.mp4 no Drive")
        link = pasta.gravar(final, FINAL, "video/mp4").link
    limpos = []
    if limpar:
        progresso("limpando prévias e intermediários")
        for base in (PREVIA_CORTES, PREVIA_LEGENDA):
            limpos += _apagar_previas(pasta, base)
        for nome in ("montado.mp4", "legendado.mp4"):
            if pasta.apagar(nome, sub=SUB_EDITOR):
                limpos.append(f"{SUB_EDITOR}/{nome}")
        pasta.gravar_json(ARQ_ESTADO, {**estado, "etapas": {}, "exportado": time.time()})
    aviso = None if etapa == "legenda" else "Exportado sem legenda, porque legendar não rodou."
    return {"arquivo": FINAL, "link": link, "etapa_usada": etapa, **info, "limpos": limpos, "aviso": aviso,
            "proximo_passo": "O 01.mp4 está na pasta do Reels. A aprovação segue pela skill aprovar-neogen."}
