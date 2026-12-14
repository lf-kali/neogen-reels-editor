"""Planejamento e montagem dos cortes.

O Claude escolhe os trechos (arquivo, início, fim) lendo a transcrição. Aqui o
servidor só executa: dentro de cada trecho pode tirar silêncios e vícios de fala
usando o tempo das palavras, e depois monta tudo em 9:16.
"""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, field
from pathlib import Path

from . import video

# Sempre vício, onde aparecer.
VICIOS_SEMPRE = {"ã", "ãh", "ah", "ahn", "aham", "hã", "han", "éh", "eh", "hum", "hmm", "hm", "ééé", "éé"}  # "um" é artigo, nunca vício
# Só é vício quando está solto (entre pausas, no início ou no fim, ou com pontuação
# de hesitação), porque "é" também é verbo e "tipo" também é substantivo.
VICIOS_CONTEXTO = {"é", "tipo", "né"}


@dataclass
class Trecho:
    arquivo: str
    inicio: float
    fim: float


@dataclass
class Opcoes:
    remover_silencios: bool = True
    remover_vicios: bool = True
    silencio_min: float = 0.35  # pausa maior que isso entre palavras é cortada
    respiro_inicio: float = 0.08  # folga antes de cada fala, para não comer sílaba
    # Folga depois da última palavra de cada pedaço: o faster-whisper marca o fim da
    # palavra um pouco cedo, e 0.08 s comia a última sílaba.
    respiro_fim: float = 0.25
    pausa_vicio: float = 0.15
    vicios_extras: list[str] = field(default_factory=list)


@dataclass
class Clipe:
    arquivo: str
    inicio: float
    fim: float

    @property
    def duracao(self) -> float:
        return self.fim - self.inicio


def _fatias(clipes: list[Clipe]) -> list[tuple[int, int]]:
    """(quadros, amostras de áudio a 48 kHz) de cada clipe, contados pelo tempo acumulado.
    O áudio fica com a duração exata (é a base do tempo das palavras) e o vídeo de cada corte
    começa no quadro mais próximo do início dele: o desvio nunca passa de meio quadro e não soma."""
    fatias, t = [], 0.0
    for c in clipes:
        q0, a0 = round(t * video.FPS), round(t * 48000)
        t += c.duracao
        fatias.append((max(1, round(t * video.FPS) - q0), round(t * 48000) - a0))
    return fatias


def normalizar(palavra: str) -> str:
    p = unicodedata.normalize("NFC", palavra.lower().strip())
    return re.sub(r"[^\wà-ú]+", "", p)


def _hesitacao(palavra: str) -> bool:
    return bool(re.search(r"(\.\.\.|…|,|\?)$", palavra.strip()))


def eh_vicio(palavras: list[dict], idx: int, opc: Opcoes) -> bool:
    p = palavras[idx]
    n = normalizar(p["p"])
    if not n:
        return False
    extras = {normalizar(v) for v in opc.vicios_extras}
    if n in VICIOS_SEMPRE or n in extras:
        return True
    if n not in VICIOS_CONTEXTO:
        return False
    if n == "é" and _hesitacao(p["p"]):
        return True
    antes = p["i"] - palavras[idx - 1]["f"] if idx > 0 else 99.0
    depois = palavras[idx + 1]["i"] - p["f"] if idx + 1 < len(palavras) else 99.0
    solto = antes >= opc.pausa_vicio and depois >= opc.pausa_vicio
    if n == "né":
        # "né?" no fim de frase é muleta; "né" colado no meio também quase sempre é.
        return _hesitacao(p["p"]) or depois >= opc.pausa_vicio
    if n == "tipo":
        return solto or (_hesitacao(p["p"]) and antes >= opc.pausa_vicio)
    return solto


def planejar(
    trechos: list[Trecho], palavras_por_arquivo: dict[str, list[dict]], opc: Opcoes
) -> tuple[list[Clipe], list[dict]]:
    """Devolve os clipes finais e as palavras já no tempo do vídeo montado."""
    clipes: list[Clipe] = []
    palavras_saida: list[dict] = []
    t_saida = 0.0
    for tr in trechos:
        if tr.fim <= tr.inicio:
            raise ValueError(f"Trecho inválido em {tr.arquivo}: fim ({tr.fim}) antes do início ({tr.inicio}).")
        todas = palavras_por_arquivo.get(tr.arquivo, [])
        dentro = [w for w in todas if w["f"] > tr.inicio and w["i"] < tr.fim]
        if opc.remover_vicios and dentro:
            dentro = [w for k, w in enumerate(dentro) if not eh_vicio(dentro, k, opc)]

        if not opc.remover_silencios or not dentro:
            pedacos = [(tr.inicio, tr.fim)]
        else:
            pedacos = _pedacos_sem_silencio(tr, dentro, todas, opc)

        # Se tirou vícios mas não silêncios, ainda precisa pular o vício em si.
        if opc.remover_vicios and not opc.remover_silencios and todas:
            pedacos = _pular_vicios(tr, todas, opc)

        for ini, fim in pedacos:
            if fim - ini < 0.05:
                continue
            clipes.append(Clipe(tr.arquivo, round(ini, 3), round(fim, 3)))
            for w in dentro:
                if w["i"] >= ini - 0.01 and w["f"] <= fim + 0.01:
                    palavras_saida.append({
                        "p": w["p"],
                        "i": round(t_saida + max(0.0, w["i"] - ini), 3),
                        "f": round(t_saida + min(fim, w["f"]) - ini, 3),
                    })
            t_saida += fim - ini
    if not clipes:
        raise ValueError("Nenhum trecho sobrou para montar.")
    return clipes, palavras_saida


def falas(palavras: list[dict], pausa: float = 0.45) -> str:
    """Falas do vídeo montado no formato curto do transcrever: uma linha [início–fim] texto por
    fala (quebra em pausa maior que `pausa` ou em fim de frase) e embaixo cada palavra@segundo."""
    grupos: list[list[dict]] = []
    for w in palavras:
        ant = grupos[-1][-1] if grupos else None
        if ant is None or w["i"] - ant["f"] > pausa or re.search(r"[.!?…]$", ant["p"]):
            grupos.append([])
        grupos[-1].append(w)
    linhas = []
    for g in grupos:
        linhas.append(f"[{g[0]['i']:.2f}–{g[-1]['f']:.2f}] " + " ".join(w["p"] for w in g))
        linhas.append("    " + " ".join(f"{w['p']}@{w['i']:.2f}" for w in g))
    return "\n".join(linhas) if linhas else "(sem fala no vídeo montado)"


def _pedacos_sem_silencio(
    tr: Trecho, dentro: list[dict], todas: list[dict], opc: Opcoes
) -> list[tuple[float, float]]:
    """Junta as palavras em pedaços e corta as pausas longas entre eles.

    As folgas nunca passam do trecho nem encostam em outra palavra da transcrição:
    a do fim para no começo da próxima, a do início para no fim da anterior. Assim
    um vício tirado não volta pela folga. Um vício tirado entre duas palavras
    mantidas sempre gera corte, por menor que seja.
    """
    ordenadas = sorted(todas, key=lambda x: x["i"])
    inicios = [x["i"] for x in ordenadas]
    fim_ate: list[float] = []  # maior fim entre as palavras até a posição k
    for x in ordenadas:
        fim_ate.append(max(x["f"], fim_ate[-1]) if fim_ate else x["f"])
    mantidas = {id(x) for x in dentro}
    removidas = sorted(x["i"] for x in todas
                       if id(x) not in mantidas and x["f"] > tr.inicio and x["i"] < tr.fim)

    def fim_com_folga(w: dict) -> float:
        k = bisect_right(inicios, w["i"])
        proxima = inicios[k] if k < len(inicios) else float("inf")
        return min(tr.fim, w["f"] + opc.respiro_fim, max(w["f"], proxima))

    def ini_com_folga(w: dict) -> float:
        k = bisect_left(inicios, w["i"])
        anterior = fim_ate[k - 1] if k > 0 else float("-inf")
        return max(tr.inicio, w["i"] - opc.respiro_inicio, min(w["i"], anterior))

    def removida_entre(a: dict, b: dict) -> bool:
        k = bisect_right(removidas, a["i"])
        return k < len(removidas) and removidas[k] < b["i"]

    pedacos = []
    ini = ini_com_folga(dentro[0])
    fim = fim_com_folga(dentro[0])
    for anterior, w in zip(dentro, dentro[1:]):
        ini_w = ini_com_folga(w)
        silencio = ini_w - fim  # o que sairia, já com as duas folgas
        longo = silencio > opc.silencio_min - opc.respiro_inicio - opc.respiro_fim
        if silencio > 0 and (longo or removida_entre(anterior, w)):
            pedacos.append((ini, fim))
            ini = ini_w
        fim = max(fim, fim_com_folga(w))
    pedacos.append((ini, fim))
    return pedacos


def _pular_vicios(tr: Trecho, todas: list[dict], opc: Opcoes) -> list[tuple[float, float]]:
    dentro = [w for w in todas if w["f"] > tr.inicio and w["i"] < tr.fim]
    cortes = [(w["i"], w["f"]) for k, w in enumerate(dentro) if eh_vicio(dentro, k, opc)]
    pedacos, ini = [], tr.inicio
    for ci, cf in cortes:
        if ci > ini:
            pedacos.append((ini, ci))
        ini = max(ini, cf)
    if tr.fim > ini:
        pedacos.append((ini, tr.fim))
    return pedacos


def montar(clipes: list[Clipe], arquivos: dict[str, Path], destino: Path, enquadramento: str = "preencher") -> float:
    """Corta e junta os clipes num MP4 9:16 de alta qualidade (intermediário)."""
    infos = {nome: video.sondar(caminho) for nome, caminho in arquivos.items()}
    args: list[str] = []
    filtros: list[str] = []
    rotulos: list[str] = []
    rotulos_a: list[str] = []
    for k, (c, (n, amostras)) in enumerate(zip(clipes, _fatias(clipes))):
        if c.arquivo not in arquivos:
            raise ValueError(f"Arquivo {c.arquivo} não está em bruto/.")
        # Cada corte sai com n quadros e o número exato de amostras; vídeo e áudio são juntados
        # em separado, senão o concat completa o mais curto e o vídeo escorrega em relação às palavras.
        args += ["-ss", f"{c.inicio:.3f}", "-t", f"{c.duracao + 2 / video.FPS:.3f}", "-i", str(arquivos[c.arquivo])]
        filtros.append(f"[{k}:v]setpts=PTS-STARTPTS[e{k}]")
        filtros.append(video.filtro_9x16(f"e{k}", f"q{k}", enquadramento))
        filtros.append(f"[q{k}]tpad=stop=-1:stop_mode=clone,trim=end_frame={n},setpts=PTS-STARTPTS[v{k}]")
        if infos[c.arquivo].tem_audio:
            fade_out = max(0.0, amostras / 48000 - 0.012)
            filtros.append(
                f"[{k}:a]asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,"
                f"apad,atrim=end_sample={amostras},asetpts=PTS-STARTPTS,"
                f"afade=t=in:d=0.012,afade=t=out:st={fade_out:.3f}:d=0.012[a{k}]"
            )
        else:
            filtros.append(f"anullsrc=r=48000:cl=stereo,atrim=end_sample={amostras}[a{k}]")
        rotulos.append(f"[v{k}]")
        rotulos_a.append(f"[a{k}]")
    filtros.append("".join(rotulos) + f"concat=n={len(clipes)}:v=1:a=0[v]")
    filtros.append("".join(rotulos_a) + f"concat=n={len(clipes)}:v=0:a=1[a]")
    video.rodar([
        *args,
        "-filter_complex", ";".join(filtros),
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
        "-c:a", "aac", "-b:a", "192k",
        "-movflags", "+faststart",
        str(destino),
    ])
    return video.sondar(destino).duracao
