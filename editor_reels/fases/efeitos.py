"""Fase 3: efeitos (zoom de ênfase e B-roll), numa passada só do FFmpeg.

Zoom: o vídeo é dividido por número de quadro (trim) e remontado com concat, só a
imagem. Os trechos sem zoom passam direto. No trecho com zoom, o quadro é ampliado
2x antes do zoompan: o zoompan arredonda x/y para pixel inteiro, e sem a folga o
zoom suave treme. Seco é o quadro aproximado o tempo todo; suave aproxima e volta
em RAMPA quadros (cerca de 0,3 s) com easing.

B-roll: cada arquivo de broll/ entra só com o pedaço usado e é posto por cima com
overlay no intervalo pedido. Tela cheia usa o mesmo enquadramento do cortar
(video.filtro_9x16, "preencher"); janela é um quadro menor no terço de cima, com
borda branca fina. Foto ganha um zoom lento. Se a cor rodou, o B-roll passa pela
mesma correção (cor.ganho, com o alvo na luma do vídeo já corrigido) e pelo mesmo
LUT na mesma intensidade.

A voz não muda: o áudio da origem é copiado sem recodificar.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .. import video
from . import cor

SUB_BROLL = "broll"
EXT_FOTO = (".png", ".jpg", ".jpeg")
EXT_VIDEO = (".mp4", ".mov", ".m4v", ".mkv", ".webm")
RAMPA = 9  # quadros do zoom suave para entrar e para sair (0,3 s a 30 fps)
SOBRA = 2  # o trecho com zoom é ampliado 2x antes do zoompan
ZOOM_FOTO = 0.08  # foto vai de 100% a 108% durante a cobertura
JANELA_LARGURA, JANELA_ALTURA = 900, 600  # caixa máxima da janela
JANELA_TOPO = 300  # abaixo dos 14% do topo que a interface cobre (269 px)
JANELA_BORDA = 6
FOLGA_FIM = 0.05  # tolerância para o fim do vídeo (arredondamento de quadro)


@dataclass(frozen=True)
class Zoom:
    inicio: float
    fim: float
    intensidade: float = 1.15
    tipo: str = "suave"  # "seco" ou "suave"
    centro_x: float = 0.5
    centro_y: float = 0.5


@dataclass(frozen=True)
class Cobertura:
    arquivo: str
    inicio_no_arquivo: float
    inicio: float
    duracao: float
    modo: str = "tela_cheia"  # "tela_cheia" ou "janela"

    @property
    def fim(self) -> float:
        return self.inicio + self.duracao

    @property
    def foto(self) -> bool:
        return self.arquivo.lower().endswith(EXT_FOTO)


# ------------------------------------------------------------------ validação


def validar(zooms: list[Zoom], coberturas: list[Cobertura], duracao: float, em_broll: list[str]) -> list[str]:
    """Recusa o que não dá para fazer (ValueError) e devolve avisos do que dá, mas talvez não seja o esperado."""
    if not zooms and not coberturas:
        raise ValueError("Mande pelo menos um zoom ou uma cobertura.")
    for z in zooms:
        if z.tipo not in ("seco", "suave"):
            raise ValueError(f"Tipo de zoom {z.tipo!r} não existe: use seco ou suave.")
        if not 1.05 <= z.intensidade <= 1.4:
            raise ValueError(f"Intensidade {z.intensidade} fora de 1.05 a 1.4.")
        if not (0 <= z.centro_x <= 1 and 0 <= z.centro_y <= 1):
            raise ValueError("centro_x e centro_y vão de 0 a 1.")
        _dentro(z.inicio, z.fim, duracao, f"O zoom de {z.inicio:.2f} a {z.fim:.2f} s")
    _sem_sobrepor([(z.inicio, z.fim) for z in zooms], "zooms")
    for c in coberturas:
        if c.modo not in ("tela_cheia", "janela"):
            raise ValueError(f"Modo {c.modo!r} não existe: use tela_cheia ou janela.")
        if c.arquivo not in em_broll:
            disponiveis = ", ".join(sorted(em_broll)) or "nenhum (a subpasta broll/ está vazia ou não existe)"
            raise ValueError(f"Não achei {c.arquivo!r} em broll/. Arquivos: {disponiveis}.")
        if not c.arquivo.lower().endswith(EXT_FOTO + EXT_VIDEO):
            raise ValueError(f"{c.arquivo}: use vídeo ({', '.join(EXT_VIDEO)}) ou foto PNG/JPG.")
        if c.inicio_no_arquivo < 0 or c.duracao <= 0:
            raise ValueError(f"{c.arquivo}: inicio_no_arquivo não pode ser negativo e a duração tem de ser positiva.")
        _dentro(c.inicio, c.fim, duracao, f"A cobertura com {c.arquivo} ({c.inicio:.2f} a {c.fim:.2f} s)")
    _sem_sobrepor([(c.inicio, c.fim) for c in coberturas], "coberturas")
    avisos = []
    for z in zooms:
        if any(c.modo == "tela_cheia" and z.inicio < c.fim and c.inicio < z.fim for c in coberturas):
            avisos.append(f"O zoom de {z.inicio:.2f} s fica embaixo de um B-roll em tela cheia e quase não aparece.")
    if any(c.modo == "janela" for c in coberturas):
        # PR D (0.4.3): a janela segue funcionando, mas a camada_midia faz o mesmo com posição, tamanho, cantos,
        # borda e entrada editáveis, e sem refazer os efeitos.
        avisos.append("O B-roll em janela vai sair do aplicar_efeitos: use a camada_midia (mesma cor, com posição, "
                      "tamanho, cantos, borda e entrada editáveis) e depois o compor.")
    return avisos


def _dentro(inicio: float, fim: float, duracao: float, o_que: str) -> None:
    if inicio < 0 or fim <= inicio:
        raise ValueError(f"{o_que}: o início tem de ser positivo e antes do fim.")
    if fim > duracao + FOLGA_FIM:
        raise ValueError(f"{o_que} passa do fim do vídeo ({duracao:.2f} s).")


def _sem_sobrepor(intervalos: list[tuple[float, float]], nome: str) -> None:
    ordem = sorted(intervalos)
    for (a0, a1), (b0, b1) in zip(ordem, ordem[1:]):
        if b0 < a1:
            raise ValueError(f"Há {nome} que se sobrepõem ({a0:.2f}–{a1:.2f} s e {b0:.2f}–{b1:.2f} s).")


def validar_trecho_do_arquivo(c: Cobertura, local: Path) -> None:
    """Para vídeo: o trecho pedido tem de existir no arquivo do B-roll."""
    if c.foto:
        return
    dur = video.sondar(local).duracao
    if c.inicio_no_arquivo + c.duracao > dur + FOLGA_FIM:
        raise ValueError(f"{c.arquivo} tem {dur:.2f} s: o trecho de {c.inicio_no_arquivo:.2f} s com "
                         f"{c.duracao:.2f} s passa do fim do arquivo.")


# ------------------------------------------------------------------ zoom


def pecas(zooms: list[Zoom], quadros: int) -> list[tuple[int, int | None, Zoom | None]]:
    """Divide o vídeo em (quadro inicial, quadro final ou None = até o fim, zoom ou None)."""
    saida, atual = [], 0
    for z in sorted(zooms, key=lambda z: z.inicio):
        a = min(round(z.inicio * video.FPS), quadros)
        b = min(round(z.fim * video.FPS), quadros)
        if b <= a:
            continue
        if a > atual:
            saida.append((atual, a, None))
        saida.append((a, b, z))
        atual = b
    if atual < quadros or not saida:
        saida.append((atual, None, None))
    else:
        inicio, _, z = saida[-1]
        saida[-1] = (inicio, None, z)  # a última peça vai até o fim, sem perder quadro no arredondamento
    return saida


def expressao_zoom(z: Zoom, n_quadros: int) -> str:
    """Expressão do zoompan para o fator de zoom (on = quadro dentro do trecho)."""
    if z.tipo == "seco":
        return f"{z.intensidade:.4f}"
    r = max(1, min(RAMPA, n_quadros // 2))
    # p sobe de 0 a 1 nos primeiros r quadros e desce nos últimos r; smoothstep p²(3-2p).
    return (f"st(0,clip(min(on/{r},({n_quadros - 1}-on)/{r}),0,1));"
            f"1+{z.intensidade - 1:.4f}*ld(0)*ld(0)*(3-2*ld(0))")


def _filtro_peca(k: int, a: int, b: int | None, z: Zoom | None, quadros: int) -> str:
    fim = f":end_frame={b}" if b is not None else ""
    base = f"[v{k}]trim=start_frame={a}{fim},setpts=PTS-STARTPTS"
    if z is None:
        return f"{base}[p{k}]"
    n = (b if b is not None else quadros) - a
    w, h = video.LARGURA * SOBRA, video.ALTURA * SOBRA
    zoom = expressao_zoom(z, n)
    x = f"clip({z.centro_x:.4f}*iw-iw/zoom/2,0,iw-iw/zoom)"
    y = f"clip({z.centro_y:.4f}*ih-ih/zoom/2,0,ih-ih/zoom)"
    return (f"{base},scale={w}:{h}:flags=bicubic,"
            f"zoompan=z='{zoom}':x='{x}':y='{y}':d=1:s={video.LARGURA}x{video.ALTURA}:fps={video.FPS},"
            f"setsar=1,format=yuv420p[p{k}]")


def filtro_zooms(zooms: list[Zoom], quadros: int, entrada: str = "0:v", saida: str = "base") -> str:
    if not zooms:
        return f"[{entrada}]null[{saida}]"
    lista = pecas(zooms, quadros)
    rotulos = "".join(f"[v{k}]" for k in range(len(lista)))
    partes = [f"[{entrada}]split={len(lista)}{rotulos}" if len(lista) > 1 else f"[{entrada}]null[v0]"]
    partes += [_filtro_peca(k, a, b, z, quadros) for k, (a, b, z) in enumerate(lista)]
    partes.append("".join(f"[p{k}]" for k in range(len(lista))) + f"concat=n={len(lista)}:v=1:a=0[{saida}]")
    return ";".join(partes)


# ------------------------------------------------------------------ B-roll


@dataclass(frozen=True)
class Correcao:
    """Como o B-roll entra na cor do vídeo: alvo de luma e LUT já misturado (ou None, sem cor)."""
    alvo_luma: float
    lut_misturado: Path


def entrada_ffmpeg(c: Cobertura, local: Path) -> list[str]:
    if c.foto:
        return ["-loop", "1", "-framerate", str(video.FPS), "-t", f"{c.duracao:.3f}", "-i", str(local)]
    return ["-ss", f"{c.inicio_no_arquivo:.3f}", "-t", f"{c.duracao:.3f}", "-i", str(local)]


def _caixa_janela(largura: int, altura: int) -> tuple[int, int]:
    """Tamanho (par) do B-roll em janela, cabendo em JANELA_LARGURA x JANELA_ALTURA."""
    escala = min(JANELA_LARGURA / max(largura, 1), JANELA_ALTURA / max(altura, 1))
    return max(2, int(largura * escala) // 2 * 2), max(2, int(altura * escala) // 2 * 2)


def _enquadrar(j: int, c: Cobertura, tamanho: tuple[int, int]) -> str:
    """Leva o B-roll ao tamanho final: [j:v] -> [e{j}]."""
    n = max(1, round(c.duracao * video.FPS))
    if c.modo == "tela_cheia" and not c.foto:
        return video.filtro_9x16(f"{j}:v", f"e{j}", "preencher")
    w, h = (video.LARGURA, video.ALTURA) if c.modo == "tela_cheia" else _caixa_janela(*tamanho)
    if c.foto:
        # Ampliada 2x, cortada no formato e com zoom lento do zoompan (100% a 108%).
        return (f"[{j}:v]scale={w * SOBRA}:{h * SOBRA}:force_original_aspect_ratio=increase,"
                f"crop={w * SOBRA}:{h * SOBRA},setsar=1,"
                f"zoompan=z='1+{ZOOM_FOTO}*on/{n}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s={w}x{h}"
                f":fps={video.FPS},setsar=1,format=yuv420p[e{j}]")
    return f"[{j}:v]fps={video.FPS},scale={w}:{h},setsar=1,format=yuv420p[e{j}]"


def _corrigir(j: int, ganhos: tuple[float, float, float] | None, correcao: Correcao | None) -> str:
    """[e{j}] -> [c{j}] com a mesma cor do vídeo (ou sem mexer, se a cor não rodou)."""
    if correcao is None or ganhos is None:
        return f"[e{j}]null[c{j}]"
    gr, gg, gb = ganhos
    return (f"[e{j}]format=rgb24,colorchannelmixer=rr={gr}:gg={gg}:bb={gb},"
            f"lut3d=file={correcao.lut_misturado.name}:interp=tetrahedral,format=yuv420p[c{j}]")


def filtro_cobertura(j: int, c: Cobertura, tamanho: tuple[int, int], ganhos, correcao: Correcao | None,
                     anterior: str, saida: str) -> str:
    """Enquadra, corrige a cor e põe o B-roll j por cima de [anterior] no intervalo pedido."""
    partes = [_enquadrar(j, c, tamanho), _corrigir(j, ganhos, correcao)]
    final = f"c{j}"
    if c.modo == "janela":
        partes.append(f"[c{j}]pad=iw+{2 * JANELA_BORDA}:ih+{2 * JANELA_BORDA}:{JANELA_BORDA}:{JANELA_BORDA}"
                      f":color=white[j{j}]")
        final = f"j{j}"
        x, y = "(W-w)/2", str(JANELA_TOPO)
    else:
        x, y = "0", "0"
    partes.append(f"[{final}]setpts=PTS-STARTPTS+{c.inicio:.3f}/TB[t{j}]")
    partes.append(f"[{anterior}][t{j}]overlay=x={x}:y={y}:eof_action=pass"
                  f":enable='between(t,{c.inicio:.3f},{c.fim:.3f})'[{saida}]")
    return ";".join(partes)


def medir_broll(c: Cobertura, local: Path) -> tuple[float, float, float] | None:
    """Média de R, G e B do trecho usado (foto: o quadro único, que o cor.medir com fps=2 não lê)."""
    if not c.foto:
        return cor.medir(local, [(c.arquivo, c.inicio_no_arquivo, c.fim - c.inicio + c.inicio_no_arquivo)]
                         ).get(c.arquivo)
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(local), "-frames:v", "1",
                        "-vf", "scale=32:56,format=rgb24", "-f", "rawvideo", "-"], capture_output=True)
    if r.returncode != 0 or not r.stdout:
        raise video.ErroVideo(f"Não consegui ler a foto {c.arquivo}: {r.stderr.decode(errors='ignore')[-200:]}")
    px = np.frombuffer(r.stdout, dtype=np.uint8).reshape(-1, 3)
    return tuple(float(x) for x in px.mean(axis=0))


# ------------------------------------------------------------------ passada única


def aplicar(origem: Path, destino: Path, zooms: list[Zoom], coberturas: list[Cobertura],
            locais: dict[str, Path], correcao: Correcao | None, tmp: Path) -> dict:
    """Grava `destino` com zooms e coberturas, numa passada só (áudio copiado)."""
    info = video.sondar(origem)
    quadros = max(1, round(info.duracao * video.FPS))
    grafo = [filtro_zooms(zooms, quadros)]
    entradas: list[str] = []
    ajustes = {}
    anterior = "base"
    for j, c in enumerate(sorted(coberturas, key=lambda c: c.inicio), 1):
        local = locais[c.arquivo]
        entradas += entrada_ffmpeg(c, local)
        sondado = video.sondar(local)
        ganhos = None
        if correcao is not None:
            rgb = medir_broll(c, local)
            ganhos = cor.ganho(rgb, correcao.alvo_luma) if rgb else None
            if ganhos:
                ajustes[c.arquivo] = {"vermelho": ganhos[0], "verde": ganhos[1], "azul": ganhos[2]}
        saida = f"o{j}"
        grafo.append(filtro_cobertura(j, c, (sondado.largura, sondado.altura), ganhos, correcao, anterior, saida))
        anterior = saida
    video.rodar(
        [
            "-i", str(Path(origem).resolve()), *entradas,
            "-filter_complex", ";".join(grafo),
            "-map", f"[{anterior}]", "-map", "0:a?",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(video.FPS),
            "-c:a", "copy",
            "-t", f"{info.duracao:.3f}",
            "-movflags", "+faststart",
            str(Path(destino).resolve()),
        ],
        cwd=tmp,
    )
    return {
        "zooms": len(zooms),
        "coberturas": len(coberturas),
        "cor_no_broll": ajustes if correcao is not None else None,
    }


def alvo_luma(origem: Path) -> float:
    """Luma média do vídeo (já corrigido): alvo de exposição do B-roll."""
    dur = video.sondar(origem).duracao
    rgb = cor.medir(origem, [("video", 0.0, dur)]).get("video")
    if rgb is None:
        return sum(cor.LUMA_FAIXA) / 2
    return sum(p * v for p, v in zip(cor.PESOS_LUMA, rgb))
