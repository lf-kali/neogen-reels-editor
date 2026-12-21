"""camada_midia (fase 4, PR D): vídeo ou foto de broll/ (ou um PNG de marca/) por cima do vídeo, pelo ffmpeg.

Substitui o B-roll em janela do aplicar_efeitos. Não passa pelo Chromium: o ffmpeg escala a mídia, recorta
os cantos com uma máscara gerada uma vez (Pillow) e sobrepõe como as outras camadas, com as entradas e
saídas da logo (camada_logo.cauda).

- Mídia de broll/: a mesma correção de cor (cor.ganho) e o mesmo LUT da etapa cor, como o B-roll; a foto
  ganha o zoom lento (100% a 108%).
- PNG de marca/ ("marca/<arquivo>.png", decisão do Kali, 20/12/2026): sem cor, sem LUT e sem zoom, e sempre
  com mescla normal (regra da marca: a logo nunca é alterada).
- O áudio da mídia é sempre ignorado: a voz continua a da montagem.
"""

from __future__ import annotations

import math
import subprocess
from functools import lru_cache
from pathlib import Path

from . import area, camada_logo, camada_texto, camadas, video
from .fases.efeitos import EXT_FOTO, EXT_VIDEO, SOBRA, ZOOM_FOTO

PREFIXO_MARCA = "marca/"
ENTRADAS, SAIDAS = camada_logo.ENTRADAS, camada_logo.SAIDAS
CORES = camada_texto.CORES
LARGURA = (16, video.LARGURA)
RAIO_MAX, ESPESSURA = 400, (1, 40)
PADROES = {"inicio_no_arquivo": 0.0, "largura": 720, "posicao": "topo", "raio": 24, "borda": "nenhuma",
           "entrada": "fade", "saida": "fade"}
CAMPOS = ("arquivo", *PADROES)
SUPERAMOSTRA = 4  # máscara desenhada 4x maior e reduzida: canto sem serrilhado


def eh_marca(p: dict) -> bool:
    return p["arquivo"].startswith(PREFIXO_MARCA)


def nome_marca(p: dict) -> str:
    return p["arquivo"][len(PREFIXO_MARCA):]


def eh_foto(p: dict) -> bool:
    return p["arquivo"].lower().endswith(EXT_FOTO)


def _escolha(nome: str, valor, opcoes) -> None:
    if valor not in opcoes:
        raise ValueError(f"{nome} {valor!r} não existe. Use um destes: {', '.join(map(str, opcoes))}.")


def _inteiro(valor, nome: str, minimo: int, maximo: int) -> None:
    if isinstance(valor, bool) or not isinstance(valor, int) or not minimo <= valor <= maximo:
        raise ValueError(f"{nome} é um inteiro em px, de {minimo} a {maximo} (veio {valor!r}).")


def validar(p: dict) -> None:
    arq = p["arquivo"]
    if not isinstance(arq, str) or not arq.strip():
        raise ValueError("A camada de mídia precisa de arquivo (nome em broll/ ou marca/<arquivo>.png).")
    if eh_marca(p):
        if not arq.lower().endswith(".png") or "/" in nome_marca(p):
            raise ValueError("De marca/ só entram os PNGs oficiais: use marca/<arquivo>.png.")
    elif "/" in arq or "\\" in arq:
        raise ValueError(f"{arq}: mande só o nome do arquivo em broll/, sem pasta (ou marca/<arquivo>.png).")
    elif not arq.lower().endswith(EXT_FOTO + EXT_VIDEO):
        raise ValueError(f"{arq}: use vídeo ({', '.join(EXT_VIDEO)}) ou foto PNG/JPG de broll/.")
    ini = p["inicio_no_arquivo"]
    if isinstance(ini, bool) or not isinstance(ini, (int, float)) or not math.isfinite(ini) or ini < 0:
        raise ValueError("inicio_no_arquivo é o segundo do arquivo em que a mídia começa (0 ou mais).")
    _inteiro(p["largura"], "largura", *LARGURA)
    _inteiro(p["raio"], "raio", 0, RAIO_MAX)
    area.validar_posicao(p["posicao"])
    _escolha("entrada", p["entrada"], ENTRADAS)
    _escolha("saida", p["saida"], SAIDAS)
    borda = p["borda"]
    if borda != "nenhuma":
        if not isinstance(borda, dict) or set(borda) != {"cor", "espessura"}:
            raise ValueError("borda é \"nenhuma\" ou {cor, espessura}.")
        _escolha("borda.cor", borda["cor"], CORES)
        _inteiro(borda["espessura"], "borda.espessura", *ESPESSURA)


def _sem(atual: dict | None, restaurar) -> dict:
    return {k: v for k, v in (atual or {}).items() if k not in restaurar}


def normalizar(parcial: dict, atual: dict | None = None, restaurar=()) -> dict:
    desconhecidos = set(parcial) - set(CAMPOS)
    if desconhecidos:
        raise ValueError(f"Parâmetro(s) que a camada de mídia não conhece: {', '.join(sorted(desconhecidos))}.")
    p = {**PADROES, **_sem(atual, restaurar), **parcial}
    p = {k: p.get(k) for k in CAMPOS}
    if p["arquivo"] is None:
        raise ValueError("Camada de mídia nova precisa de arquivo (nome em broll/ ou marca/<arquivo>.png).")
    if isinstance(p["inicio_no_arquivo"], int) and not isinstance(p["inicio_no_arquivo"], bool):
        p["inicio_no_arquivo"] = float(p["inicio_no_arquivo"])
    validar(p)
    return p


# ------------------------------------------------------------------ medida


@lru_cache(maxsize=32)
def _tamanho_imagem(caminho: str) -> tuple[int, int]:
    """Tamanho da imagem como o ffmpeg a entrega: ele gira a foto de celular pela marca EXIF, e o Pillow e o
    ffprobe dão o tamanho gravado, sem girar. Por isso mede um quadro decodificado (cabeçalho do PPM)."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", caminho, "-frames:v", "1", "-f", "image2pipe",
                        "-c:v", "ppm", "-"], capture_output=True)
    campos = r.stdout[:64].split(maxsplit=3)
    if r.returncode != 0 or len(campos) < 3 or campos[0] != b"P6":
        raise video.ErroVideo(f"Não consegui ler a imagem {Path(caminho).name}: "
                              f"{r.stderr.decode(errors='ignore')[-200:]}")
    return int(campos[1]), int(campos[2])


def tamanho_origem(local: Path, foto: bool) -> tuple[int, int]:
    if foto:
        return _tamanho_imagem(str(local))
    info = video.sondar(local)
    return info.largura, info.altura


def espessura(p: dict) -> int:
    return 0 if p["borda"] == "nenhuma" else p["borda"]["espessura"]


def tamanho(p: dict, origem: tuple[int, int]) -> tuple[int, int]:
    """Largura e altura (pares) da mídia, sem a borda: a altura segue a proporção do arquivo, até a do quadro
    (sem esse limite, uma imagem muito alta e estreita estoura a memória do serviço no compor)."""
    w0, h0 = origem
    w = max(2, p["largura"] // 2 * 2)
    h = max(2, round(w * h0 / max(w0, 1) / 2) * 2)
    if h > video.ALTURA:
        cabe = int(video.ALTURA * w0 / h0) // 2 * 2
        dica = (f"use largura até {cabe}" if cabe >= LARGURA[0]
                else "a imagem é estreita demais: recorte antes de usar")
        raise ValueError(f"{p['arquivo']} tem {w0}x{h0} px: com largura {p['largura']} ficaria com {h} px de altura, "
                         f"mais que o quadro ({video.ALTURA}); {dica}.")
    return w, h


def geometria(p: dict, origem: tuple[int, int]) -> tuple[int, int, int, int]:
    """(x, y, largura, altura) da caixa inteira (mídia mais a borda) no quadro."""
    w, h = tamanho(p, origem)
    e = espessura(p)
    x, y = area.posicionar(p["posicao"], w + 2 * e, h + 2 * e)
    return x, y, w + 2 * e, h + 2 * e


def avisos(cid: str, p: dict, origem: tuple[int, int]) -> list[str]:
    return [a for a in [area.aviso_fora(cid, *geometria(p, origem))] if a]


def gerar_mascara(destino: Path, w: int, h: int, raio: int) -> Path:
    """PNG em tons de cinza: branco dentro do retângulo de cantos arredondados, preto fora."""
    from PIL import Image, ImageDraw

    s = SUPERAMOSTRA
    im = Image.new("L", (w * s, h * s), 0)
    ImageDraw.Draw(im).rounded_rectangle((0, 0, w * s - 1, h * s - 1), radius=min(raio, w // 2, h // 2) * s, fill=255)
    im.resize((w, h), Image.LANCZOS).save(destino)
    return destino


# ------------------------------------------------------------------ ffmpeg


def duracao(camada: dict) -> float:
    return camada["fim"] - camada["inicio"]


def args_entrada(local: Path, camada: dict, mascara: Path | None) -> list[str]:
    p, dur = camada["params"], f"{duracao(camada):.3f}"
    if eh_foto(p) or eh_marca(p):
        args = ["-loop", "1", "-framerate", str(video.FPS), "-t", dur, "-i", str(local)]
    else:
        args = ["-ss", f"{p['inicio_no_arquivo']:.3f}", "-t", dur, "-i", str(local)]
    if mascara is not None:
        args += ["-loop", "1", "-framerate", str(video.FPS), "-t", dur, "-i", str(mascara)]
    return args


def _enquadrar(k: int, p: dict, w: int, h: int, dur: float) -> str:
    if eh_marca(p):
        return f"[{k}:v]scale={w}:{h}:flags=lanczos"
    if eh_foto(p):
        n = max(1, round(dur * video.FPS))
        return (f"[{k}:v]scale={w * SOBRA}:{h * SOBRA}:force_original_aspect_ratio=increase,"
                f"crop={w * SOBRA}:{h * SOBRA},setsar=1,"
                f"zoompan=z='1+{ZOOM_FOTO}*on/{n}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s={w}x{h}"
                f":fps={video.FPS}")
    return f"[{k}:v]fps={video.FPS},scale={w}:{h}:flags=lanczos,setsar=1"


def cadeia(k: int, camada: dict, origem: tuple[int, int], ganhos: tuple[float, float, float] | None,
           lut: str | None, mascara_k: int | None) -> str:
    """[k:v] (e a máscara em [mascara_k:v]) -> [c{k}]: mídia enquadrada, com a cor do vídeo, borda, cantos
    arredondados, entrada e saída, no tempo do vídeo montado."""
    p = camada["params"]
    w, h = tamanho(p, origem)
    e = espessura(p)
    partes = [_enquadrar(k, p, w, h, duracao(camada))]
    if ganhos is not None and lut is not None and not eh_marca(p):
        gr, gg, gb = ganhos
        # rgba, e não rgb24 como no B-roll: um PNG recortado continua transparente em volta da peça.
        partes += ["format=rgba", f"colorchannelmixer=rr={gr}:gg={gg}:bb={gb}",
                   f"lut3d=file={Path(lut).name}:interp=tetrahedral"]
    partes.append("format=rgba")
    if e:
        partes.append(f"pad={w + 2 * e}:{h + 2 * e}:{e}:{e}:color={CORES[p['borda']['cor']]}")
    total_w, total_h = w + 2 * e, h + 2 * e
    if mascara_k is None:
        return ",".join([*partes, *camada_logo.cauda(camada, total_w, total_h)]) + f"[c{k}]"
    # A máscara multiplica a transparência que a mídia já tem (o PNG de marca/ é transparente fora da logo).
    return (",".join(partes) + f",split[s{k}][a{k}];[a{k}]alphaextract[aa{k}];"
            f"[{mascara_k}:v]format=gray,scale={total_w}:{total_h}[mm{k}];"
            f"[aa{k}][mm{k}]blend=all_mode=multiply[am{k}];[s{k}][am{k}]alphamerge,"
            + ",".join(camada_logo.cauda(camada, total_w, total_h)) + f"[c{k}]")


def resumo(p: dict) -> str:
    return f"mídia {p['arquivo']}"


camadas.RESUMOS["midia"] = resumo
