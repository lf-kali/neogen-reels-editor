import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from editor_reels.config import Config  # noqa: E402


def gerar_take(destino: Path, largura: int, altura: int, segundos: float, freq: int = 440, audio: bool = True):
    """Vídeo curto de exemplo gerado pelo FFmpeg (padrão de teste + tom)."""
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=size={largura}x{altura}:rate=30:duration={segundos}"]
    if audio:
        args += ["-f", "lavfi", "-i", f"sine=frequency={freq}:duration={segundos}"]
    args += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    args += ["-c:a", "aac", "-shortest"] if audio else []
    args.append(str(destino))
    subprocess.run(args, check=True)


# Fala inventada para os takes de teste (tempos em segundos).
FALA_TAKE1 = [
    ("Ãh,", 0.2, 0.5), ("hoje", 0.9, 1.2), ("eu", 1.25, 1.35), ("vou", 1.4, 1.6), ("te", 1.65, 1.75),
    ("mostrar", 1.8, 2.2), ("três", 3.4, 3.7), ("sinais", 3.75, 4.1), ("que", 4.15, 4.25),
    ("a", 4.3, 4.35), ("bateria", 4.4, 4.9), ("tá", 4.95, 5.1), ("no", 5.15, 5.25), ("fim.", 5.3, 5.7),
]
FALA_TAKE2 = [
    ("Esquenta", 0.3, 0.8), ("muito,", 0.85, 1.2), ("né?", 1.5, 1.7), ("Chama", 2.4, 2.8), ("a", 2.85, 2.9),
    ("NeoJen", 2.95, 3.5), ("no", 3.55, 3.65), ("WhatsApp.", 3.7, 4.4),
]


class TranscritorFalso:
    nome_modelo = "falso"

    def __init__(self):
        self.chamadas = []

    def transcrever(self, caminho: Path) -> dict:
        self.chamadas.append(caminho.name)
        fala = FALA_TAKE1 if caminho.name.startswith("bruto-1") else FALA_TAKE2
        palavras = [{"p": p, "i": i, "f": f} for p, i, f in fala]
        return {"duracao": 6.0, "palavras": palavras,
                "segmentos": [{"i": fala[0][1], "f": fala[-1][2], "texto": " ".join(p for p, _, _ in fala)}]}


@pytest.fixture
def ambiente(tmp_path):
    raiz = tmp_path / "drive"
    pasta = raiz / "2026-12-12-reels-bateria"
    (pasta / "bruto").mkdir(parents=True)
    gerar_take(pasta / "bruto" / "take1.mp4", 720, 1280, 6, 440)      # gravado em pé
    gerar_take(pasta / "bruto" / "take2.mp4", 1280, 720, 6, 660)      # gravado deitado
    cfg = Config(auth_modo="nenhuma", drive_modo="local", pasta_local_raiz=raiz, pasta_trabalho=tmp_path / "trabalho",
                 pasta_fontes=RAIZ / "fontes", limite_mb=50.0)
    return cfg, pasta
