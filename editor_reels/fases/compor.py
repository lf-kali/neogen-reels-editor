"""Compositor das camadas: junta os renders (WebM com transparência) sobre o vídeo base numa
passada só de ffmpeg. O vídeo base é decodificado e codificado uma vez; o áudio é copiado.

Camada normal, para cada camada em ordem de z e início:

    [k:v]format=rgba,setpts=PTS+<inicio>/TB[,tpad=stop_mode=clone:stop_duration=<segurar>]
         [,colorchannelmixer=aa=<opacidade>][ck];
    [base][ck]overlay=enable='between(t,<inicio>,<fim>)':eof_action=pass:format=auto[base]

O tpad só entra em camada estática (estatico_a_partir): o render tem só os quadros da entrada e o
último quadro fica parado até o fim. O WebM é lido com o decodificador libvpx-vp9 (o nativo do
ffmpeg descarta a transparência).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .. import camadas, motor_html, video
from ..pastas import SUB_EDITOR, Pasta

GRAO_MAX = 15
# Prazo para os renders de um compor inteiro (cada camada já tem os 300 s do motor): o worker de
# trabalhos é um só. As camadas prontas ficam em cache e o próximo compor continua de onde parou.
RENDER_TOTAL_S = 600.0


@dataclass(frozen=True)
class Entrada:
    camada: dict
    arquivo: Path
    duracao_arquivo: float  # segundos de vídeo no WebM
    estatico: bool


def _num(x: float) -> str:
    return f"{x:.3f}".rstrip("0").rstrip(".") or "0"


def _cadeia_camada(k: int, e: Entrada, fim: float) -> str:
    c = e.camada
    partes = [f"[{k}:v]format=rgba", f"setpts=PTS+{_num(c['inicio'])}/TB"]
    segurar = (fim - c["inicio"]) - e.duracao_arquivo
    if e.estatico and segurar > 0:
        partes.append(f"tpad=stop_mode=clone:stop_duration={_num(segurar + 0.1)}")
    if c.get("opacidade", 1) < 1:
        partes.append(f"colorchannelmixer=aa={_num(c['opacidade'])}")
    return ",".join(partes) + f"[c{k}]"


def validar_mesclas(lista: list[dict]) -> None:
    for c in lista:
        if c.get("mescla", "normal") != "normal":
            raise ValueError(f"Camada {c['id']}: o modo de mesclagem {c['mescla']!r} ainda não está disponível "
                             "neste servidor; use mescla normal por enquanto.")


def filtro(entradas: list[Entrada], duracao_base: float, grao: int = 0) -> str:
    """Filtergraph completo; a saída se chama [vout]. Entrada 0 é o vídeo base."""
    validar_mesclas([e.camada for e in entradas])
    passos, atual = [], "0:v"
    for k, e in enumerate(entradas, 1):
        c = e.camada
        fim = min(c["fim"], duracao_base)
        passos.append(_cadeia_camada(k, e, fim))
        proximo = f"b{k}"
        passos.append(f"[{atual}][c{k}]overlay=enable='between(t,{_num(c['inicio'])},{_num(fim)})'"
                      f":eof_action=pass:format=auto[{proximo}]")
        atual = proximo
    final = [f"noise=alls={grao}:allf=t"] if grao else []
    passos.append(f"[{atual}]" + ",".join([*final, "format=yuv420p"]) + "[vout]")
    return ";".join(passos)


def compor(base: Path, saida: Path, entradas: list[Entrada], grao: int = 0) -> None:
    info = video.sondar(base)
    args = ["-i", str(base)]
    for e in entradas:
        args += ["-c:v", "libvpx-vp9", "-i", str(e.arquivo)]
    args += ["-filter_complex", filtro(entradas, info.duracao, grao), "-map", "[vout]"]
    if info.tem_audio:
        args += ["-map", "0:a", "-c:a", "copy"]
    # Mesmas opções de vídeo do exportar (H.264 high, preset medium, CRF 20, 30 fps).
    args += ["-c:v", "libx264", "-profile:v", "high", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
             "-r", str(video.FPS), "-t", f"{info.duracao:.3f}", "-movflags", "+faststart", str(saida)]
    video.rodar(args)


# ------------------------------------------------------------------ cache dos renders


def nome_render(camada: dict, hash_: str) -> str:
    return f"{camadas.PREFIXO_RENDER}{camada['id']}-{hash_[:8]}.webm"


def garantir_render(pasta: Pasta, base_html: str, camada: dict, tmp: Path,
                    progresso: Callable[[str], None], prazo: float | None = None) -> tuple[dict, Entrada, str | None]:
    """(camada com o render atualizado, entrada para o compositor, render antigo a apagar). Só renderiza
    quando o hash mudou ou o arquivo sumiu de _editor/. O render antigo não é apagado aqui: quem chama
    apaga depois de gravar o camadas.json novo, para o documento nunca apontar para arquivo apagado."""
    corpo = motor_html.corpo_da_camada(camada)
    hash_ = motor_html.hash_render(base_html, corpo)
    nome = nome_render(camada, hash_)
    local = tmp / nome
    atual = camada.get("render") or {}
    if atual.get("hash") == hash_ and pasta.baixar_nome(nome, local, sub=SUB_EDITOR):
        progresso(f"camada {camada['id']}: render em cache")
        estatico = atual.get("estatico_a_partir") is not None
        return camada, Entrada(camada, local, float(atual["duracao_arquivo"]), estatico), None
    progresso(f"camada {camada['id']}: renderizando")
    r = motor_html.renderizar(base_html, corpo, local, progresso, prazo)
    pasta.gravar(local, nome, "video/webm", sub=SUB_EDITOR)
    antigo = atual["arquivo"] if atual.get("arquivo") and atual["arquivo"] != nome else None
    render = {"hash": hash_, "arquivo": nome, "estatico_a_partir": r.estatico_a_partir, "fps": r.fps,
              "duracao": round(r.duracao, 3), "duracao_arquivo": round(r.duracao_arquivo, 3)}
    nova = {**camada, "render": render}
    return nova, Entrada(nova, local, r.duracao_arquivo, r.estatico_a_partir is not None), antigo
