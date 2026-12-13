"""Gera o LUT neutro padrão do editor (editor_reels/luts/neutro-neogen.cube).

Uso: python scripts/gerar_lut_neutro.py [destino] [forca]
forca é o quanto de contraste a curva S põe nos tons médios (padrão 0.15 = 15%).
Para usar outro LUT, troque o arquivo ou aponte COR_LUT para um .cube.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from editor_reels.fases.cor import LUT_PADRAO, gerar_cube_neutro  # noqa: E402

destino = Path(sys.argv[1]) if len(sys.argv) > 1 else LUT_PADRAO
forca = float(sys.argv[2]) if len(sys.argv) > 2 else 0.15
destino.parent.mkdir(parents=True, exist_ok=True)
gerar_cube_neutro(destino, forca=forca)
print(f"LUT gravado em {destino}")
