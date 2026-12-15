"""Fase 2: cor.

Duas camadas, nesta ordem:
1. Igualar os takes. Cada take do vídeo montado é medido (média de R, G e B) e
   recebe um ganho por canal: exposição puxada para a mediana dos takes (no
   máximo ±20%) e balanço de branco gray-world pela metade da força (no máximo
   ±8% por canal), para uma peça colorida na bancada não puxar a cor do take.
2. Um LUT fixo, neutro e discreto (FFmpeg lut3d): só uma curva S leve, igual nos
   três canais, para a peça e o defeito aparecerem como são. O arquivo fica em
   editor_reels/luts/ e troca pela variável COR_LUT. A intensidade (0 a 1)
   mistura o LUT com a identidade.

Grava _editor/cor.mp4 e registra a etapa "cor" (quem chama é o pipeline).
"""

from __future__ import annotations

import math
import statistics
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .. import video

LUT_PADRAO = Path(__file__).resolve().parent.parent / "luts" / "neutro-neogen.cube"

EXPOSICAO_MAX = 0.20  # ganho de exposição entre 0.8 e 1.2
BRANCO_MAX = 0.08  # ganho de balanço de branco entre 0.92 e 1.08 por canal
BRANCO_FORCA = 0.5  # metade do gray-world: corrige dominante sem apagar a cor da peça
LUMA_FAIXA = (0.35 * 255, 0.55 * 255)  # alvo de exposição quando todos os takes estão fora
PESOS_LUMA = (0.2126, 0.7152, 0.0722)


# ------------------------------------------------------------------ LUT .cube


@dataclass(frozen=True)
class Cube:
    tamanho: int
    dados: np.ndarray  # (N*N*N, 3), R variando mais rápido

    def valor(self, r: int, g: int, b: int) -> tuple[float, float, float]:
        n = self.tamanho
        return tuple(float(x) for x in self.dados[r + g * n + b * n * n])


def _identidade(n: int) -> np.ndarray:
    eixo = np.linspace(0.0, 1.0, n)
    b, g, r = np.meshgrid(eixo, eixo, eixo, indexing="ij")
    return np.stack([r.ravel(), g.ravel(), b.ravel()], axis=1)


def ler_cube(caminho: Path) -> Cube:
    tamanho, linhas = None, []
    for linha in Path(caminho).read_text("utf-8").splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#"):
            continue
        if linha.upper().startswith("LUT_3D_SIZE"):
            tamanho = int(linha.split()[1])
        elif linha[0].isdigit() or linha[0] in "-.":
            linhas.append([float(x) for x in linha.split()[:3]])
    if tamanho is None:
        raise ValueError(f"{Path(caminho).name} não é um LUT 3D: falta LUT_3D_SIZE.")
    if len(linhas) != tamanho ** 3:
        raise ValueError(f"{Path(caminho).name}: esperava {tamanho ** 3} linhas de cor, achei {len(linhas)}.")
    return Cube(tamanho, np.asarray(linhas, dtype=float))


def escrever_cube(destino: Path, dados: np.ndarray, titulo: str) -> None:
    n = round(len(dados) ** (1 / 3))
    corpo = "\n".join(f"{r:.6f} {g:.6f} {b:.6f}" for r, g, b in np.clip(dados, 0.0, 1.0))
    Path(destino).write_text(f'TITLE "{titulo}"\nLUT_3D_SIZE {n}\n{corpo}\n', "utf-8")


def gerar_cube_neutro(destino: Path, tamanho: int = 33, forca: float = 0.15) -> None:
    """Curva S leve aplicada igual em R, G e B: mais contraste, nenhuma cor puxada.

    f(x) = x - forca * sin(2πx) / 2π: fixa preto, cinza médio e branco, e a
    inclinação no meio é 1 + forca (15% mais contraste nos tons médios).
    """
    x = _identidade(tamanho)
    curva = x - forca * np.sin(2 * math.pi * x) / (2 * math.pi)
    escrever_cube(destino, curva, "NeoGen neutro (contraste leve, cor fiel)")


def misturar_cube(lut: Path, intensidade: float, destino: Path) -> None:
    """LUT com a intensidade pedida: 0 = identidade, 1 = o LUT inteiro."""
    if not 0.0 <= intensidade <= 1.0:
        raise ValueError("intensidade_lut vai de 0 a 1.")
    cube = ler_cube(lut)
    ident = _identidade(cube.tamanho)
    escrever_cube(destino, ident + intensidade * (cube.dados - ident), f"mistura {intensidade:.2f}")


# ------------------------------------------------------------------ igualar takes


def segmentos(clipes: list[dict]) -> list[tuple[str, float, float]]:
    """(arquivo, início, fim) de cada clipe no tempo do vídeo montado."""
    saida, t = [], 0.0
    for c in clipes:
        dur = float(c["fim"]) - float(c["inicio"])
        saida.append((c["arquivo"], t, t + dur))
        t += dur
    return saida


def medir(origem: Path, segs: list[tuple[str, float, float]]) -> dict[str, tuple[float, float, float]]:
    """Média de R, G e B (0 a 255) de cada take, com 2 quadros por segundo em baixa resolução."""
    somas: dict[str, np.ndarray] = {}
    contagem: dict[str, int] = {}
    for arquivo, ini, fim in segs:
        r = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{ini:.3f}", "-t", f"{max(fim - ini, 0.05):.3f}", "-i", str(origem),
             "-vf", "fps=2,scale=32:56,format=rgb24", "-f", "rawvideo", "-"],
            capture_output=True,
        )
        if r.returncode != 0:
            raise video.ErroVideo(f"Não consegui medir a cor: {r.stderr.decode(errors='ignore')[-300:]}")
        px = np.frombuffer(r.stdout, dtype=np.uint8).reshape(-1, 3)
        if len(px) == 0:
            continue
        somas[arquivo] = somas.get(arquivo, np.zeros(3)) + px.sum(axis=0)
        contagem[arquivo] = contagem.get(arquivo, 0) + len(px)
    return {a: tuple(float(x) for x in somas[a] / contagem[a]) for a in somas}


def _luma(rgb) -> float:
    return sum(p * c for p, c in zip(PESOS_LUMA, rgb))


def _limitar(x: float, centro: float, folga: float) -> float:
    return min(centro + folga, max(centro - folga, x))


def calcular_ganhos(medias: dict[str, tuple[float, float, float]]) -> dict[str, tuple[float, float, float]]:
    """Ganho por canal de cada take: balanço de branco suave e exposição para a mediana."""
    if not medias:
        return {}
    lumas = {a: max(_luma(rgb), 1.0) for a, rgb in medias.items()}
    alvo = min(LUMA_FAIXA[1], max(LUMA_FAIXA[0], statistics.median(lumas.values())))
    return {arquivo: ganho(rgb, alvo) for arquivo, rgb in medias.items()}


def ganho(rgb: tuple[float, float, float], alvo: float) -> tuple[float, float, float]:
    """Ganho por canal de um take: balanço de branco suave e exposição puxada para a luma `alvo`.
    Também usado no B-roll (fases/efeitos.py), com o alvo na luma do vídeo já corrigido."""
    y = max(_luma(rgb), 1.0)
    branco = [_limitar(1 + BRANCO_FORCA * (y / max(c, 1.0) - 1), 1.0, BRANCO_MAX) for c in rgb]
    # O balanço de branco não mexe na luma; quem mexe é a exposição.
    branco = [k * y / max(_luma([c * k for c, k in zip(rgb, branco)]), 1.0) for k in branco]
    exposicao = _limitar(alvo / y, 1.0, EXPOSICAO_MAX)
    teto = (1 + EXPOSICAO_MAX) * (1 + BRANCO_MAX)
    piso = (1 - EXPOSICAO_MAX) * (1 - BRANCO_MAX)
    return tuple(round(min(teto, max(piso, k * exposicao)), 4) for k in branco)


def _filtro_ganhos(segs, ganhos) -> list[str]:
    filtros = []
    ultimo_fim = max(fim for _, _, fim in segs)
    for arquivo, (gr, gg, gb) in ganhos.items():
        if abs(gr - 1) < 1e-3 and abs(gg - 1) < 1e-3 and abs(gb - 1) < 1e-3:
            continue
        # O último trecho vai até o fim do arquivo, mesmo que a duração real passe um pouco.
        janelas = "+".join(
            f"gte(t,{ini:.3f})*lt(t,{(1e9 if fim >= ultimo_fim else fim):.3f})"
            for a, ini, fim in segs if a == arquivo
        )
        filtros.append(f"colorchannelmixer=rr={gr}:gg={gg}:bb={gb}:enable='{janelas}'")
    return filtros


def aplicar(origem: Path, destino: Path, clipes: list[dict], lut: Path, intensidade: float, tmp: Path) -> dict:
    """Iguala os takes, aplica o LUT na intensidade pedida e grava `destino` (áudio copiado)."""
    if not Path(lut).is_file():
        raise ValueError(f"LUT não encontrado: {lut}")
    segs = segmentos(clipes)
    ganhos = calcular_ganhos(medir(origem, segs)) if segs else {}
    misturado = tmp / "lut-aplicado.cube"
    misturar_cube(lut, intensidade, misturado)
    filtros = ["format=rgb24", *_filtro_ganhos(segs, ganhos),
               f"lut3d=file={misturado.name}:interp=tetrahedral", "format=yuv420p"]
    video.rodar(
        [
            "-i", str(Path(origem).resolve()),
            "-vf", ",".join(filtros),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-c:a", "copy",
            "-movflags", "+faststart",
            str(Path(destino).resolve()),
        ],
        cwd=tmp,
    )
    return {
        "ajustes": {a: {"vermelho": g[0], "verde": g[1], "azul": g[2]} for a, g in ganhos.items()},
        "lut": Path(lut).name,
        "intensidade_lut": intensidade,
    }
