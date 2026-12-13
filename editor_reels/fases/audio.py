"""Fase 2: áudio.

1. Voz: corte de grave abaixo de 80 Hz e redução de ruído leve (afftdn), depois
   loudnorm em duas passadas (mede, depois aplica linear) para -14 LUFS e pico de
   -1.5 dBTP, o volume de Reels, sem comprimir a voz.
2. Trilha (opcional): a música é nivelada, abaixada por volume_trilha_db e
   repetida até o fim do vídeo, com fade no final. Ela abaixa sozinha quando
   alguém fala (sidechaincompress com a voz no comando) e volta entre as falas.
3. A voz tratada fica separada (voz.wav) para a versão só com a voz.

O vídeo é copiado sem recodificar. Quem chama é o pipeline, que grava
_editor/audio.mp4 e registra a etapa "audio".
"""

from __future__ import annotations

import json
import math
import random
import re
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
CLIMAS = ("animada", "tranquila", "tensa")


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


def tratar(origem: Path, destino: Path, tmp: Path, musica: Path | None = None,
           volume_trilha_db: float = -18.0) -> dict:
    """Grava `destino` com a voz tratada (e a trilha, se houver) e deixa tmp/voz.wav."""
    voz = tmp / "voz.wav"
    medido = _tratar_voz(origem, voz)
    saida_audio = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    if musica is None:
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
        "volume_trilha_db": volume_trilha_db if musica else None,
        "volume_voz_antes_lufs": round(medido, 1) if medido is not None else None,
        "volume_alvo_lufs": ALVO_LUFS,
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
