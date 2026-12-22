"""Fase 2: áudio.

1. Voz: corte de grave abaixo de 80 Hz e redução de ruído leve (afftdn), depois
   loudnorm em duas passadas (mede, depois aplica linear) para -14 LUFS e pico de
   -1.5 dBTP, o volume de Reels, sem comprimir a voz.
2. Trilha (opcional): a música é nivelada, abaixada por volume_trilha_db e
   repetida até o fim do vídeo, com fade no final. Ela abaixa sozinha quando
   alguém fala (sidechaincompress com a voz no comando) e volta entre as falas.
   Com modo="constante" (porte do mixar.py da skill motion-neogen), a trilha não abaixa:
   a dinâmica dela é achatada (dynaudnorm) e ela fica no meio do caminho entre o pico e o
   mínimo de loudness momentânea do trecho usado; a voz limpa vai para voz_lufs (-15),
   cerca de 10 dB acima. Fade de 0,7 s e limitador em 0,85 (com sobreamostragem).
3. A voz tratada fica separada (voz.wav, em -14 LUFS) para a versão só com a voz.

O vídeo é copiado sem recodificar. Quem chama é o pipeline, que grava
_editor/audio.mp4 e registra a etapa "audio".
"""

from __future__ import annotations

import json
import math
import random
import re
import statistics
import subprocess
import unicodedata
from pathlib import Path

from .. import video

ALVO_LUFS = -14.0
PICO_DBTP = -1.5
LRA = 11
# Redução de ruído leve: 10 dB só abaixo de -50 dB, acompanhando o ruído do take.
# nf mais alto (ex.: -25) trata voz gravada baixa como ruído e apaga a fala.
LIMPEZA = "highpass=f=80,afftdn=nr=10:nf=-50:tn=1"
EXT_AUDIO = (".mp3", ".m4a", ".aac", ".wav", ".ogg", ".flac", ".opus")
FADE_FIM = 1.5
MODOS_TRILHA = ("abaixar", "constante")
VOZ_LUFS = -15.0
# Constantes do mixar.py (mixagem padrão dos vídeos de motion, aprovada em dez/2026).
ACHATAR = "dynaudnorm=f=100:g=7:p=0.95:m=40:r=0.3"
FADE_CONSTANTE = 0.7
# No modo constante a trilha fica no meio entre o pico e o mínimo dela, mas nunca a menos de 10 dB
# abaixo da voz: numa música alta do começo ao fim, o meio cai quase na altura da voz (21/12/2026).
DISTANCIA_VOZ_DB = 10.0
LIMITE_CONSTANTE = 0.85


def _loudnorm(extra: str = "") -> str:
    return f"loudnorm=I={ALVO_LUFS}:TP={PICO_DBTP}:LRA={LRA}{extra}"


def _ler_medicao(stderr: str) -> dict:
    blocos = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", stderr)
    if not blocos:
        raise video.ErroVideo("O loudnorm não devolveu a medição de volume.")
    return json.loads(blocos[-1])


def _medir(origem: Path, filtro: str) -> dict:
    r = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(origem), "-vn",
         "-af", f"{filtro},{_loudnorm(':print_format=json')}", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        raise video.ErroVideo(f"Não consegui medir o volume: {r.stderr.strip()[-400:]}")
    return _ler_medicao(r.stderr)


def _tratar_voz(origem: Path, destino: Path) -> float | None:
    """Limpa e normaliza a voz em `destino` (WAV 48 kHz). Devolve o volume medido antes (LUFS)."""
    m = _medir(origem, LIMPEZA)
    medido = float(m["input_i"])
    if not math.isfinite(medido) or medido < -70:  # vídeo sem som: "-inf" não vira número no resultado
        medido = None
    if medido is None:
        filtro = LIMPEZA
    else:
        filtro = LIMPEZA + "," + _loudnorm(
            f":measured_I={m['input_i']}:measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}"
            f":measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true"
        )
    video.rodar(["-i", str(origem), "-vn", "-af", f"{filtro},aresample=48000",
                 "-ac", "2", "-c:a", "pcm_s16le", str(destino)])
    return medido


def _filtro_mistura(duracao: float, volume_trilha_db: float) -> str:
    fade = max(0.0, duracao - FADE_FIM)
    return (
        f"[2:a]{_loudnorm()},aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
        f"volume={volume_trilha_db}dB,atrim=0:{duracao:.3f},afade=t=out:st={fade:.3f}:d={FADE_FIM}[trilha];"
        f"[1:a]aformat=sample_fmts=fltp:channel_layouts=stereo,asplit=2[voz][comando];"
        # A voz comanda: a trilha abaixa ~20 ms depois que a fala começa e volta ~400 ms depois que para.
        f"[trilha][comando]sidechaincompress=threshold=0.02:ratio=12:attack=20:release=400[abaixada];"
        f"[voz][abaixada]amix=inputs=2:duration=first:normalize=0,"
        f"alimiter=limit={10 ** (PICO_DBTP / 20):.3f}:level=false[a]"
    )


def _ffmpeg_stderr(args: list[str]) -> str:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-y", *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise video.ErroVideo(f"ffmpeg falhou: {r.stderr.strip()[-400:]}")
    return r.stderr


def momentaneo(arquivo: Path, tmp: Path) -> list[float]:
    """Loudness momentânea (LUFS, janelas de 400 ms a cada 100 ms), sem os 5 primeiros valores e o silêncio."""
    txt = tmp / f"momentaneo-{arquivo.stem}.txt"
    _ffmpeg_stderr(["-i", str(arquivo), "-af", f"ebur128=metadata=1,ametadata=print:key=lavfi.r128.M:file={txt}",
                    "-f", "null", "-"])
    valores = [float(linha.split("=")[1]) for linha in txt.read_text().splitlines() if "r128.M=" in linha]
    return [v for v in valores[5:] if v > -70]


def integrado(arquivo: Path) -> tuple[float, float | None]:
    """Loudness integrada (LUFS) e pico verdadeiro (dBFS, como o mixar.py) do arquivo."""
    s = _ffmpeg_stderr(["-i", str(arquivo), "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"])
    i = re.findall(r"I:\s+(-?[\d.]+|-inf) LUFS", s)
    pk = re.findall(r"Peak:\s+(-?[\d.]+|-inf) dBFS", s)
    if not i:
        raise video.ErroVideo("O ebur128 não devolveu a medição de volume.")
    return float(i[-1]), (float(pk[-1]) if pk else None)


def duracao_audio(arquivo: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(arquivo)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError as e:
        raise video.ErroVideo(f"Não consegui ler a duração de {arquivo.name}.") from e


def _trilha_plana(musica: Path, tmp: Path, duracao: float, inicio: float, teto: float) -> tuple[Path, dict]:
    """Recorta o trecho da trilha (repetindo, se for curta), acha o alvo e achata a dinâmica.
    O alvo é o meio entre o pico e o mínimo do trecho, limitado a `teto` (LUFS)."""
    dur_musica = duracao_audio(musica)
    if inicio >= dur_musica:
        raise ValueError(f"inicio_trilha ({inicio:g} s) passa do fim da música ({dur_musica:.1f} s).")
    trecho, plana = tmp / "trilha-trecho.wav", tmp / "trilha-plana.wav"
    # -stream_loop repete a música do começo quando ela acaba antes do vídeo.
    video.rodar(["-stream_loop", "-1", "-ss", f"{inicio:.3f}", "-i", str(musica), "-t", f"{duracao + 0.5:.3f}",
                 "-vn", "-ac", "2", "-ar", "48000", str(trecho)])
    m = momentaneo(trecho, tmp)
    if not m:
        raise ValueError("A trilha está muda nesse trecho: não dá para achar o volume dela.")
    pico, minimo = max(m), min(m)
    meio = (pico + minimo) / 2
    alvo = min(meio, teto)
    video.rodar(["-i", str(trecho), "-af", ACHATAR, str(plana)])
    depois = momentaneo(plana, tmp)
    if not depois:
        raise ValueError("A trilha ficou muda depois de achatada: não dá para achar o volume dela.")
    ganho = alvo - statistics.median(depois)
    return plana, {"pico": pico, "minimo": minimo, "meio": meio, "alvo": alvo, "ganho": ganho}


def _filtro_constante(duracao: float, ganho_voz: float, ganho_trilha: float) -> str:
    fade = max(0.0, duracao - FADE_CONSTANTE)
    return (
        f"[1:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume={ganho_voz:.2f}dB[v];"
        f"[2:a]aformat=sample_fmts=fltp:channel_layouts=stereo,volume={ganho_trilha:.2f}dB,"
        f"atrim=0:{duracao:.3f},afade=t=out:st={fade:.3f}:d={FADE_CONSTANTE}[m];"
        f"[m][v]amix=inputs=2:duration=first:normalize=0,aresample=192000,"
        f"alimiter=limit={LIMITE_CONSTANTE}:attack=1:release=60:level=false,aresample=48000[a]"
    )


def _mixar_constante(origem: Path, voz: Path, musica: Path, destino: Path, tmp: Path,
                     voz_lufs: float, inicio_trilha: float) -> dict:
    duracao = video.sondar(origem).duracao
    plana, trilha = _trilha_plana(musica, tmp, duracao, inicio_trilha, voz_lufs - DISTANCIA_VOZ_DB)
    voz_i, _ = integrado(voz)
    # Voz muda (ou quase): não amplifica o ruído, igual ao modo abaixar.
    ganho_voz = voz_lufs - voz_i if math.isfinite(voz_i) and voz_i >= -70 else 0.0
    video.rodar([
        "-i", str(origem), "-i", str(voz), "-i", str(plana),
        "-filter_complex", _filtro_constante(duracao, ganho_voz, trilha["ganho"]),
        "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
        "-t", f"{duracao:.3f}", "-movflags", "+faststart", str(destino),
    ])
    saida_i, saida_pico = integrado(destino)
    return {
        "voz_lufs": voz_lufs,
        "inicio_trilha": inicio_trilha,
        "trilha_pico_lufs": round(trilha["pico"], 1),
        "trilha_minimo_lufs": round(trilha["minimo"], 1),
        "trilha_meio_lufs": round(trilha["meio"], 1),
        "trilha_alvo_lufs": round(trilha["alvo"], 1),
        "trilha_limitada": trilha["alvo"] < trilha["meio"],
        "saida_integrado_lufs": round(saida_i, 1),
        "saida_pico_dbfs": round(saida_pico, 1) if saida_pico is not None else None,
    }


def tratar(origem: Path, destino: Path, tmp: Path, musica: Path | None = None,
           volume_trilha_db: float = -18.0, modo: str = "abaixar", voz_lufs: float = VOZ_LUFS,
           inicio_trilha: float = 0.0) -> dict:
    """Grava `destino` com a voz tratada (e a trilha, se houver) e deixa tmp/voz.wav."""
    if modo not in MODOS_TRILHA:
        raise ValueError(f"modo_trilha {modo!r} não existe. Use um destes: {', '.join(MODOS_TRILHA)}.")
    voz = tmp / "voz.wav"
    medido = _tratar_voz(origem, voz)
    saida_audio = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    extra = {}
    if musica is not None and modo == "constante":
        extra = _mixar_constante(origem, voz, musica, destino, tmp, voz_lufs, inicio_trilha)
    elif musica is None:
        video.rodar(["-i", str(origem), "-i", str(voz), "-map", "0:v", "-map", "1:a",
                     "-c:v", "copy", *saida_audio, "-shortest", "-movflags", "+faststart", str(destino)])
    else:
        duracao = video.sondar(origem).duracao
        video.rodar([
            "-i", str(origem), "-i", str(voz), "-stream_loop", "-1", "-i", str(musica),
            "-filter_complex", _filtro_mistura(duracao, volume_trilha_db),
            "-map", "0:v", "-map", "[a]", "-c:v", "copy", *saida_audio,
            "-t", f"{duracao:.3f}", "-movflags", "+faststart", str(destino),
        ])
    return {
        "trilha": musica.name if musica else None,
        "modo_trilha": modo if musica else None,
        "volume_trilha_db": volume_trilha_db if musica and modo == "abaixar" else None,
        "volume_voz_antes_lufs": round(medido, 1) if medido is not None else None,
        "volume_alvo_lufs": voz_lufs if musica and modo == "constante" else ALVO_LUFS,
        **extra,
    }


def _comparavel(texto: str) -> str:
    sem_ext = re.sub(r"\.[^.]+$", "", texto)
    return unicodedata.normalize("NFC", sem_ext).casefold().strip()


def escolher(nomes: list[str], pedido: str | None, sorteio=random.choice) -> str | None:
    """Escolhe a música: pelo nome pedido (sem extensão, sem diferença de maiúsculas), ou sorteada."""
    musicas = sorted(n for n in nomes if n.lower().endswith(EXT_AUDIO))
    if not musicas:
        return None
    if not pedido:
        return sorteio(musicas)
    alvo = _comparavel(pedido)
    exatas = [n for n in musicas if _comparavel(n) == alvo]
    parciais = [n for n in musicas if alvo in _comparavel(n)]
    if exatas or parciais:
        return (exatas or parciais)[0]
    raise ValueError(f"Não achei a música {pedido!r}. Músicas deste clima: {', '.join(musicas)}")


def so_voz(final: Path, voz: Path, destino: Path) -> None:
    """Mesmo vídeo (legenda incluída) com só a voz: troca a faixa de áudio, sem recodificar o vídeo."""
    video.rodar(["-i", str(final), "-i", str(voz), "-map", "0:v", "-map", "1:a",
                 "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-ar", "48000", "-ac", "2",
                 "-shortest", "-movflags", "+faststart", str(destino)])
