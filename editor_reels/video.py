"""Chamadas ao FFmpeg e ao ffprobe."""

from __future__ import annotations

import json
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path

LARGURA, ALTURA, FPS = 1080, 1920, 30


class ErroVideo(RuntimeError):
    pass


def rodar(args: list[str], cwd: Path | None = None) -> None:
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args]
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise ErroVideo(falha("FFmpeg", r.returncode, r.stderr))


def falha(programa: str, codigo: int, stderr: str | None) -> str:
    """Mensagem de um processo que terminou mal: código de saída ou sinal, e o fim do stderr.
    Um processo morto à força (SIGKILL, em geral por falta de memória) não escreve nada no stderr."""
    if codigo < 0:
        try:
            nome = signal.Signals(-codigo).name
        except ValueError:
            nome = f"sinal {-codigo}"
        causa = " (provável falta de memória: o sistema mata o processo que mais usa)" \
            if -codigo == signal.SIGKILL else ""
        msg = f"{programa} falhou: foi interrompido por {nome}{causa}."
    else:
        msg = f"{programa} falhou (código de saída {codigo})."
    fim = (stderr or "").strip()[-800:]
    return f"{msg} {fim}" if fim else f"{msg} Não escreveu nenhuma mensagem de erro."


@dataclass
class Info:
    duracao: float
    largura: int
    altura: int
    tem_audio: bool
    tamanho: int


def sondar(caminho: Path) -> Info:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(caminho)],
        capture_output=True,
        text=True,
    )
    if r.returncode != 0:
        raise ErroVideo(f"Não consegui ler {caminho.name}: {r.stderr.strip()[:200]}")
    dados = json.loads(r.stdout)
    video = next((s for s in dados["streams"] if s.get("codec_type") == "video"), None)
    if video is None:
        raise ErroVideo(f"{caminho.name} não tem faixa de vídeo")
    largura, altura = int(video.get("width", 0)), int(video.get("height", 0))
    rotacao = _rotacao(video)
    if rotacao in (90, 270):
        largura, altura = altura, largura
    return Info(
        duracao=float(dados["format"].get("duration") or video.get("duration") or 0),
        largura=largura,
        altura=altura,
        tem_audio=any(s.get("codec_type") == "audio" for s in dados["streams"]),
        tamanho=int(dados["format"].get("size") or caminho.stat().st_size),
    )


def _rotacao(stream: dict) -> int:
    rot = stream.get("tags", {}).get("rotate")
    if rot is None:
        for side in stream.get("side_data_list", []) or []:
            if "rotation" in side:
                rot = side["rotation"]
    try:
        return abs(int(float(rot))) % 360 if rot is not None else 0
    except (TypeError, ValueError):
        return 0


def filtro_9x16(entrada: str, saida: str, enquadramento: str) -> str:
    """Leva qualquer vídeo para 1080x1920 a 30 fps.

    preencher: amplia e corta o excesso (o normal para takes gravados em pé).
    ajustar: mostra o quadro inteiro sobre um fundo desfocado do próprio vídeo.
    """
    base = f"fps={FPS}"
    if enquadramento == "ajustar":
        return (
            f"[{entrada}]{base},split[{saida}f][{saida}p];"
            f"[{saida}f]scale={LARGURA}:{ALTURA}:force_original_aspect_ratio=increase,"
            f"crop={LARGURA}:{ALTURA},boxblur=30:3,setsar=1[{saida}fb];"
            f"[{saida}p]scale={LARGURA}:{ALTURA}:force_original_aspect_ratio=decrease,setsar=1[{saida}pp];"
            f"[{saida}fb][{saida}pp]overlay=(W-w)/2:(H-h)/2,setsar=1,format=yuv420p[{saida}]"
        )
    return (
        f"[{entrada}]{base},scale={LARGURA}:{ALTURA}:force_original_aspect_ratio=increase,"
        f"crop={LARGURA}:{ALTURA},setsar=1,format=yuv420p[{saida}]"
    )


def gerar_previa(origem: Path, destino: Path) -> None:
    """Prévia (720x1280) para revisar no celular, com qualidade para avaliar o corte."""
    rodar([
        "-i", str(origem),
        "-vf", "scale=720:1280",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
        "-c:a", "aac", "-b:a", "96k",
        "-movflags", "+faststart",
        str(destino),
    ])
