"""Exportação final: H.264 1080x1920, 30 fps, AAC, abaixo do limite do bucket."""

from __future__ import annotations

from pathlib import Path

from . import video

AUDIO_KBPS = 128
TETO_KBPS = 12000  # qualidade de sobra para Reels; o Instagram recomprime


def bitrate_alvo(duracao: float, limite_mb: float) -> int:
    """Bitrate de vídeo (kbps) que cabe no limite com 6% de margem."""
    if duracao <= 0:
        raise ValueError("Duração inválida")
    total_kbits = limite_mb * 0.94 * 8 * 1000
    return max(300, min(TETO_KBPS, int(total_kbits / duracao - AUDIO_KBPS)))


def _comum(origem: Path) -> list[str]:
    return [
        "-i", str(origem),
        "-vf", f"scale={video.LARGURA}:{video.ALTURA}:force_original_aspect_ratio=increase,"
               f"crop={video.LARGURA}:{video.ALTURA},fps={video.FPS},setsar=1,format=yuv420p",
        "-c:v", "libx264", "-profile:v", "high", "-preset", "medium",
    ]


def _audio() -> list[str]:
    return ["-c:a", "aac", "-b:a", f"{AUDIO_KBPS}k", "-ar", "48000", "-ac", "2"]


def exportar(origem: Path, destino: Path, limite_mb: float) -> dict:
    info = video.sondar(origem)
    alvo = bitrate_alvo(info.duracao, limite_mb)
    # 1ª tentativa: qualidade constante com teto de bitrate.
    video.rodar([
        *_comum(origem),
        "-crf", "20", "-maxrate", f"{alvo}k", "-bufsize", f"{alvo * 2}k",
        *_audio(), "-movflags", "+faststart", str(destino),
    ])
    limite = limite_mb * 1024 * 1024
    passadas = 1
    if destino.stat().st_size > limite:
        # 2ª tentativa: duas passadas com bitrate exato.
        alvo = int(alvo * 0.9)
        log = destino.with_suffix(".passlog")
        video.rodar([*_comum(origem), "-b:v", f"{alvo}k", "-pass", "1", "-passlogfile", str(log),
                     "-an", "-f", "mp4", "/dev/null"])
        video.rodar([*_comum(origem), "-b:v", f"{alvo}k", "-pass", "2", "-passlogfile", str(log),
                     *_audio(), "-movflags", "+faststart", str(destino)])
        passadas = 2
        for p in destino.parent.glob(log.name + "*"):
            p.unlink(missing_ok=True)
    final = video.sondar(destino)
    if final.tamanho > limite:
        raise video.ErroVideo(
            f"O vídeo ficou com {final.tamanho / 1048576:.1f} MB, acima de {limite_mb:.0f} MB. Encurte os cortes."
        )
    return {
        "duracao": round(final.duracao, 2),
        "tamanho_mb": round(final.tamanho / 1048576, 2),
        "bitrate_kbps": alvo,
        "passadas": passadas,
    }
