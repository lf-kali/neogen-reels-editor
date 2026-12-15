"""O que cada ferramenta faz, do começo ao fim, sobre uma pasta de Reels.

Ordem: transcrever -> cortar -> aplicar_cor -> tratar_audio -> legendar -> exportar.
Cor e áudio são opcionais; cada etapa trabalha em cima da última anterior que já
rodou, e refazer uma etapa invalida as seguintes (o resultado avisa).

Cada etapa usa uma pasta temporária própria no container e apaga tudo no fim.
Os intermediários (montado.mp4, cor.mp4, audio.mp4, voz.m4a, legendado.mp4) ficam
em _editor/ no Drive, para a etapa seguinte poder rodar mesmo depois de o
servidor reiniciar, e saem de lá no exportar.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import time
from contextlib import contextmanager
from typing import Callable
from pathlib import Path

from . import cortes, exportar, fases, legenda, transcricao, video
from .config import CLIMAS, Config
from .fases import audio, cor
from .pastas import SUB_EDITOR, ErroPasta, Pasta, videos_brutos
from .trabalhos import Progresso

ARQ_TRANSCRICAO = "transcricao.json"
ARQ_MONTAGEM = "montagem.json"
ARQ_ESTADO = "estado.json"
# Cada prévia é gravada como <nome>-vN.mp4: nome novo a cada versão, para o Drive
# não mostrar a versão antiga enquanto processa o vídeo novo.
PREVIA_CORTES = "previa-cortes"
PREVIA_COR = "previa-cor"
PREVIA_LEGENDA = "previa-legenda"
PREVIA_DA_ETAPA = {"montagem": PREVIA_CORTES, "cor": PREVIA_COR, "legenda": PREVIA_LEGENDA}
FERRAMENTA_DA_ETAPA = {"montagem": "cortar", "cor": "aplicar_cor", "audio": "tratar_audio", "legenda": "legendar"}
INTERMEDIARIOS = ("montado.mp4", "cor.mp4", "audio.mp4", "voz.m4a", "legendado.mp4")
FINAL = "01.mp4"
FINAL_SO_VOZ = "01-so-voz.mp4"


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


def _registrar(pasta: Pasta, estado: dict, etapa: str, dados: dict) -> dict:
    """Registra a etapa, manda para a lixeira as prévias das etapas seguintes e
    devolve o aviso de quais etapas precisam ser refeitas (vazio se nenhuma)."""
    refazer = fases.invalidadas(estado, etapa)
    pasta.gravar_json(ARQ_ESTADO, fases.registrar(estado, etapa, dados))
    for depois in fases.ORDEM[fases.ORDEM.index(etapa) + 1:]:
        if depois in PREVIA_DA_ETAPA:
            _apagar_previas(pasta, PREVIA_DA_ETAPA[depois])
    if not refazer:
        return {}
    ferramentas = ", ".join(FERRAMENTA_DA_ETAPA[e] for e in refazer)
    return {"etapas_para_refazer": refazer,
            "avisos": [f"O que já tinha sido feito depois desta etapa não vale mais. Rode de novo: {ferramentas}."]}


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
        texto_falas = cortes.falas(palavras_saida)
        pasta.gravar_json(ARQ_MONTAGEM, {
            "duracao": round(duracao, 3),
            "clipes": [c.__dict__ for c in clipes],
            "palavras": palavras_saida,
            "falas": texto_falas,
            "trechos": [t.__dict__ for t in trechos],
            "opcoes": opcoes.__dict__,
            "enquadramento": enquadramento,
        })
        link = _gravar_previa(pasta, previa, PREVIA_CORTES)
    extra = _registrar(pasta, _estado(pasta), "montagem", {
        "arquivo": "montado.mp4", "duracao": round(duracao, 3), "em": time.time()})
    return {
        "previa": link,
        "duracao_s": round(duracao, 1),
        "cortes": len(clipes),
        "texto_montado": " ".join(w["p"] for w in palavras_saida),
        "falas_montadas": texto_falas,
        "como_ler_falas": "Tempos no vídeo montado: [início–fim] texto da fala; embaixo, cada palavra@segundo. "
                          "Use para marcar gancho, CTA e ênfases.",
        **extra,
        "proximo_passo": "Mostre a prévia ao Kali e espere o ok antes de aplicar_cor.",
    }


# ------------------------------------------------------------------ cor


def aplicar_cor(cfg: Config, pasta: Pasta, progresso: Progresso, intensidade_lut: float = 1.0) -> dict:
    estado = _estado(pasta)
    origem_etapa = fases.ultima(estado, ate="cor")
    montagem = pasta.ler_json(ARQ_MONTAGEM)
    if origem_etapa is None or montagem is None:
        raise ValueError("Rode cortar antes de aplicar_cor.")
    with _temp(cfg) as tmp:
        progresso("baixando o vídeo montado")
        origem = tmp / "origem.mp4"
        if not pasta.baixar_nome(estado["etapas"][origem_etapa]["arquivo"], origem, sub=SUB_EDITOR):
            raise ValueError("Não achei o vídeo montado em _editor/. Rode cortar de novo.")
        progresso("igualando os takes e aplicando o LUT")
        saida = tmp / "cor.mp4"
        info = cor.aplicar(origem, saida, montagem["clipes"], cfg.cor_lut, intensidade_lut, tmp)
        origem.unlink(missing_ok=True)
        progresso("gerando a prévia")
        previa = tmp / f"{PREVIA_COR}.mp4"
        video.gerar_previa(saida, previa)
        progresso("salvando no Drive")
        pasta.gravar(saida, "cor.mp4", "video/mp4", sub=SUB_EDITOR)
        link = _gravar_previa(pasta, previa, PREVIA_COR)
    extra = _registrar(pasta, estado, "cor", {
        "arquivo": "cor.mp4", "intensidade_lut": intensidade_lut, "ajustes": info["ajustes"], "em": time.time()})
    return {
        "previa": link,
        **info,
        **extra,
        "proximo_passo": "Mostre a prévia ao Kali e espere o ok antes de tratar_audio.",
    }


# ------------------------------------------------------------------ áudio


def _baixar_trilha(abrir_trilhas: Callable[[], Pasta] | None, clima: str, musica: str | None,
                   tmp: Path) -> tuple[Path | None, str | None, str | None]:
    """Baixa a música escolhida da pasta Trilhas/<clima>: (arquivo local, nome no Drive, aviso).
    Sem pasta ou sem música: (None, None, aviso)."""
    if abrir_trilhas is None:
        return None, None, "A pasta Trilhas não está configurada (TRILHAS_PASTA_ID). Segui só com a voz."
    try:
        trilhas = abrir_trilhas()
    except ErroPasta as e:
        return None, None, f"Não consegui abrir a pasta Trilhas ({e}). Segui só com a voz."
    arquivos = []
    for nome_sub in dict.fromkeys((clima, clima.capitalize(), clima.upper())):
        arquivos = trilhas.listar(nome_sub)
        if arquivos:
            break
    escolhida = audio.escolher([a.nome for a in arquivos], musica)
    if escolhida is None:
        return None, None, f"Não há música na subpasta {clima!r} da pasta Trilhas. Segui só com a voz."
    # Nome local fixo: o nome do Drive pode ter barra ou colidir com voz.wav; ele só aparece no resultado.
    local = tmp / f"trilha-escolhida{Path(escolhida).suffix.lower()}"
    trilhas.baixar(next(a for a in arquivos if a.nome == escolhida), local)
    return local, escolhida, None


def tratar_audio(cfg: Config, pasta: Pasta, progresso: Progresso, abrir_trilhas: Callable[[], Pasta] | None = None,
                 clima: str | None = None, musica: str | None = None, volume_trilha_db: float = -18.0,
                 so_voz: bool = False) -> dict:
    if clima and clima not in CLIMAS:
        raise ValueError(f"Clima {clima!r} não existe. Use um destes: {', '.join(CLIMAS)}.")
    estado = _estado(pasta)
    origem_etapa = fases.ultima(estado, ate="audio")
    if origem_etapa is None:
        raise ValueError("Rode cortar antes de tratar_audio.")
    if musica and not clima:
        raise ValueError(f"Informe o clima da música ({', '.join(CLIMAS)}).")
    avisos = []
    with _temp(cfg) as tmp:
        progresso(f"baixando o vídeo da etapa {origem_etapa}")
        origem = tmp / "origem.mp4"
        if not pasta.baixar_nome(estado["etapas"][origem_etapa]["arquivo"], origem, sub=SUB_EDITOR):
            raise ValueError(f"Não achei o vídeo da etapa {origem_etapa} em _editor/. Rode a etapa de novo.")
        trilha, nome_trilha = None, None
        if clima:
            progresso(f"buscando trilha {clima}")
            trilha, nome_trilha, aviso = _baixar_trilha(abrir_trilhas, clima, musica, tmp)
            avisos += [aviso] if aviso else []
        progresso("limpando a voz, nivelando o volume" + (" e mixando a trilha" if trilha else ""))
        saida = tmp / "audio.mp4"
        info = {**audio.tratar(origem, saida, tmp, trilha, volume_trilha_db), "trilha": nome_trilha}
        progresso("salvando no Drive")
        pasta.gravar(saida, "audio.mp4", "video/mp4", sub=SUB_EDITOR)
        if so_voz:
            voz = tmp / "voz.m4a"
            video.rodar(["-i", str(tmp / "voz.wav"), "-c:a", "aac", "-b:a", "192k", str(voz)])
            pasta.gravar(voz, "voz.m4a", "audio/mp4", sub=SUB_EDITOR)
    extra = _registrar(pasta, estado, "audio", {
        "arquivo": "audio.mp4", "clima": clima if trilha else None, "trilha": info["trilha"],
        "so_voz": so_voz, "voz": "voz.m4a" if so_voz else None, "em": time.time()})
    avisos += extra.pop("avisos", [])
    return {
        **info,
        "clima": clima if trilha else None,
        "so_voz": so_voz,
        **extra,
        **({"avisos": avisos} if avisos else {}),
        "proximo_passo": "Siga direto para legendar (o áudio não tem prévia).",
    }


# ------------------------------------------------------------------ legendar


def legendar(cfg: Config, pasta: Pasta, progresso: Progresso, correcoes: list[dict] | None = None,
             posicao: str = "base", maiusculas: bool | None = None, destacar_palavra: bool | None = None,
             estilo: str | None = None) -> dict:
    estado = _estado(pasta)
    origem_etapa = fases.ultima(estado, ate="legenda")
    montagem = pasta.ler_json(ARQ_MONTAGEM)
    if origem_etapa is None or montagem is None:
        raise ValueError("Rode cortar antes de legendar.")
    palavras = legenda.aplicar_correcoes(montagem["palavras"], correcoes or [])
    if not palavras:
        raise ValueError("O vídeo montado não tem fala para legendar.")
    lista = legenda.frases(palavras, legenda.limites(cfg.legenda, estilo))
    with _temp(cfg) as tmp:
        progresso("baixando o vídeo montado")
        origem = tmp / "origem.mp4"
        if not pasta.baixar_nome(estado["etapas"][origem_etapa]["arquivo"], origem, sub=SUB_EDITOR):
            raise ValueError("Não achei o vídeo montado em _editor/. Rode cortar de novo.")
        ass = tmp / "legenda.ass"
        ass.write_text(legenda.gerar_ass(lista, cfg.legenda, posicao, maiusculas, destacar_palavra, estilo), "utf-8")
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
    _registrar(pasta, estado, "legenda", {
        "arquivo": "legendado.mp4", "frases": len(lista), "correcoes": correcoes or [], "estilo": estilo,
        "em": time.time()})
    return {
        "previa": link,
        **({"estilo": estilo} if estilo else {}),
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
        so_voz = _exportar_so_voz(cfg, pasta, estado, final, tmp, progresso)
    limpos = []
    # Um 01-so-voz.mp4 de uma exportação anterior não corresponde mais ao 01.mp4 novo.
    if not so_voz and pasta.apagar(FINAL_SO_VOZ):
        limpos.append(FINAL_SO_VOZ)
    if limpar:
        progresso("limpando prévias e intermediários")
        for base in PREVIA_DA_ETAPA.values():
            limpos += _apagar_previas(pasta, base)
        for nome in INTERMEDIARIOS:
            if pasta.apagar(nome, sub=SUB_EDITOR):
                limpos.append(f"{SUB_EDITOR}/{nome}")
        pasta.gravar_json(ARQ_ESTADO, {**estado, "etapas": {}, "exportado": time.time()})
    aviso = None if etapa == "legenda" else "Exportado sem legenda, porque legendar não rodou."
    return {"arquivo": FINAL, "link": link, "etapa_usada": etapa, **info, **so_voz, "limpos": limpos, "aviso": aviso,
            "proximo_passo": "O 01.mp4 está na pasta do Reels. A aprovação segue pela skill aprovar-neogen."}


def _exportar_so_voz(cfg: Config, pasta: Pasta, estado: dict, final: Path, tmp: Path, progresso: Progresso) -> dict:
    """Se tratar_audio pediu so_voz, grava 01-so-voz.mp4: o mesmo vídeo final, só com a voz."""
    etapa_audio = estado.get("etapas", {}).get("audio") or {}
    if not etapa_audio.get("so_voz"):
        return {}
    progresso("gerando a versão só com a voz")
    voz = tmp / "voz.m4a"
    if not pasta.baixar_nome(etapa_audio.get("voz") or "voz.m4a", voz, sub=SUB_EDITOR):
        raise ValueError("Não achei a voz tratada em _editor/. Rode tratar_audio de novo com so_voz.")
    destino = tmp / FINAL_SO_VOZ
    audio.so_voz(final, voz, destino)
    tamanho = video.sondar(destino).tamanho
    if tamanho > cfg.limite_mb * 1024 * 1024:
        raise video.ErroVideo(f"A versão só com a voz ficou com {tamanho / 1048576:.1f} MB, acima do limite.")
    link = pasta.gravar(destino, FINAL_SO_VOZ, "video/mp4").link
    return {"arquivo_so_voz": FINAL_SO_VOZ, "link_so_voz": link}
