"""Compositor das camadas: junta as camadas sobre o vídeo base numa passada só de ffmpeg. O vídeo base é
decodificado e codificado uma vez; o áudio é copiado. As camadas entram em ordem de z (e de início):
cada uma é aplicada sobre o resultado das de baixo.

Três jeitos de entrar:
- webm (camada_html e as do motor HTML): WebM VP9 com transparência, lido com o decodificador
  libvpx-vp9 (o nativo descarta a transparência). Camada estática segura o último quadro com tpad.
- imagem (camada_logo): PNG em loop, com entrada e saída feitas no ffmpeg.
- midia (camada_midia, PR D): vídeo ou foto de broll/ (ou PNG de marca/) escalado, com a cor do vídeo, borda e
  cantos arredondados (a máscara é uma segunda entrada, um PNG em loop) e as entradas e saídas da logo.
- texto (camada_texto): .ass queimado pelo libass. Com mescla normal, direto no vídeo. Com as outras
  mesclas, o libass desenha duas vezes sobre preto (cor e máscara em branco) e as duas viram uma camada
  com transparência (alphamerge + unpremultiply), porque o libass não grava transparência.

Camada normal:
    [c]...[ck]; [base][ck]overlay=enable='between(t,<inicio>,<fim>)':eof_action=pass:format=auto[base]

Mesclagem (multiply, screen...): mistura em RGB (gbrap), recortada pela transparência da camada e
multiplicada pela opacidade, e só então sobreposta no vídeo de baixo (sem convertê-lo):
    [base]split[b1][b2]; [ck]split[cam][a]; [a]alphaextract,lut=c0=val*<op>[mask];
    [b1]format=gbrap[g]; [cam]format=gbrap[rgb]; [g][rgb]blend=all_mode=<modo>[mist];
    [mist][mask]alphamerge[mA]; [b2][mA]overlay=enable=...:format=auto[base]
A camada da mesclagem começa no segundo 0 (quadros transparentes até o início), para o blend nunca
esperar por ela.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .. import camada_logo, camada_midia, camadas, motor_html, video
from ..pastas import SUB_EDITOR, Pasta

GRAO_MAX = 15
# Prazo para os renders de um compor inteiro (cada camada já tem os 300 s do motor): o worker de
# trabalhos é um só. As camadas prontas ficam em cache e o próximo compor continua de onde parou.
RENDER_TOTAL_S = 600.0
TIPOS_ENTRADA = ("webm", "imagem", "texto", "midia")
INVERTIDOS = ("dodge", "burn")  # modos do blend que pedem a camada como primeira entrada


@dataclass(frozen=True)
class Entrada:
    camada: dict
    arquivo: Path  # webm, png da logo ou .ass do texto
    duracao_arquivo: float = 0.0  # segundos de vídeo no WebM
    estatico: bool = False
    tipo: str = "webm"
    mascara: Path | None = None  # .ass em branco do texto (mescla que não é normal); PNG dos cantos da mídia
    geometria: tuple[int, int, int, int] | None = None  # imagem e mídia: x, y, largura, altura
    midia: dict | None = None  # mídia: origem (largura e altura do arquivo), ganhos e lut da cor


def _num(x: float) -> str:
    return f"{x:.3f}".rstrip("0").rstrip(".") or "0"


def _mescla(c: dict) -> str:
    return c.get("mescla", "normal")


def validar_mesclas(lista: list[dict]) -> None:
    for c in lista:
        m = _mescla(c)
        if m not in camadas.MESCLAS:
            raise ValueError(f"Camada {c['id']}: o modo de mesclagem {m!r} não é suportado. "
                             f"Use um destes: {', '.join(camadas.MESCLAS)}.")
        if c["tipo"] == "logo" and m != "normal":
            raise ValueError(f"Camada {c['id']}: a logo usa sempre mescla normal (regra da marca).")
        if c["tipo"] == "midia" and camada_midia.eh_marca(c["params"]) and m != "normal":
            raise ValueError(f"Camada {c['id']}: arquivo de marca/ usa sempre mescla normal (regra da marca).")


def args_entrada(e: Entrada) -> list[str]:
    if e.tipo == "webm":
        return ["-c:v", "libvpx-vp9", "-i", str(e.arquivo.resolve())]
    if e.tipo == "imagem":
        return camada_logo.args_entrada(e.arquivo.resolve(), e.camada)
    if e.tipo == "midia":
        return camada_midia.args_entrada(e.arquivo.resolve(), e.camada, e.mascara.resolve() if e.mascara else None)
    return []


def entradas_usadas(e: Entrada) -> int:
    """Quantas entradas (-i) do ffmpeg a camada ocupa."""
    if e.tipo == "texto":
        return 0
    return 2 if e.tipo == "midia" and e.mascara is not None else 1


# ------------------------------------------------------------------ camada com transparência


def _cadeia_webm(k: int, e: Entrada, fim: float, do_zero: bool) -> str:
    c = e.camada
    partes = [f"[{k}:v]format=rgba"]
    segurar = (fim - c["inicio"]) - e.duracao_arquivo
    if e.estatico and segurar > 0:
        # Antes de deslocar o tempo: no ffmpeg 7.1 (o da imagem), o tpad depois do setpts não segura o último
        # quadro e a camada estática some depois da entrada (no ffmpeg 8 funcionava nas duas ordens).
        partes.append(f"tpad=stop_mode=clone:stop_duration={_num(segurar + 0.1)}")
    if do_zero:
        partes += [f"fps={video.FPS}", f"tpad=start_duration={_num(c['inicio'])}:color=black@0"]
    else:
        partes.append(f"setpts=PTS+{_num(c['inicio'])}/TB")
    if c.get("opacidade", 1) < 1 and not do_zero:
        partes.append(f"colorchannelmixer=aa={_num(c['opacidade'])}")
    return ",".join(partes) + f"[c{k}]"


def _cadeia_imagem(k: int, e: Entrada, do_zero: bool) -> str:
    x, y, w, h = e.geometria
    if e.tipo == "midia":
        m = e.midia
        cadeia = camada_midia.cadeia(k, e.camada, m["origem"], m.get("ganhos"), m.get("lut"),
                                     k + 1 if e.mascara is not None else None)
    else:
        cadeia = camada_logo.cadeia(k, e.camada, w, h)
    if do_zero:
        # Mesclagem: a imagem vira um quadro inteiro (transparente fora dela), a partir do segundo 0.
        cadeia = cadeia.replace(f"setpts=PTS-STARTPTS+{e.camada['inicio']:.3f}/TB", "setpts=PTS-STARTPTS")
        cadeia = cadeia.replace(f"[c{k}]", f",pad={video.LARGURA}:{video.ALTURA}:{x}:{y}:color=black@0,"
                                           f"tpad=start_duration={_num(e.camada['inicio'])}:color=black@0[c{k}]")
    return cadeia


def _cadeia_texto(k: int, e: Entrada, fontes: str) -> str:
    """Texto com mescla: cor e máscara desenhadas sobre preto, juntas numa camada com transparência.
    Começa no 0 (os tempos do .ass são os do vídeo montado)."""
    fim = _num(e.camada["fim"])
    fonte = f"color=c=black:s={video.LARGURA}x{video.ALTURA}:r={video.FPS}:d={fim}"
    # yuv444p, e não rgb24: no ffmpeg 8.0.1, o filtro ass sobre RGB desenha o branco em 235, e a máscara a 92%
    # deixava o texto mesclado mais apagado que o normal. Em yuv444p o branco sai 255 (no 7.1 também).
    return (f"{fonte},format=yuv444p,ass=filename={e.arquivo.name}:fontsdir={fontes},format=rgba[t{k}c];"
            f"{fonte},format=yuv444p,ass=filename={e.mascara.name}:fontsdir={fontes},format=gray[t{k}m];"
            f"[t{k}c][t{k}m]alphamerge,format=gbrap,unpremultiply=inplace=1,format=rgba[c{k}]")


# ------------------------------------------------------------------ grafo


def _passo_normal(atual: str, k: int, e: Entrada, fim: float, fontes: str, proximo: str) -> list[str]:
    c = e.camada
    janela = f"enable='between(t,{_num(c['inicio'])},{_num(fim)})'"
    if e.tipo == "texto":
        return [f"[{atual}]ass=filename={e.arquivo.name}:fontsdir={fontes}[{proximo}]"]
    if e.tipo in ("imagem", "midia"):
        x, y = camada_logo.posicao_overlay(c, *e.geometria)
        return [_cadeia_imagem(k, e, False),
                f"[{atual}][c{k}]overlay=x={x}:y={y}:{janela}:eof_action=pass:format=auto[{proximo}]"]
    return [_cadeia_webm(k, e, fim, False),
            f"[{atual}][c{k}]overlay={janela}:eof_action=pass:format=auto[{proximo}]"]


def _passo_mescla(atual: str, k: int, e: Entrada, fim: float, fontes: str, proximo: str) -> list[str]:
    c = e.camada
    if e.tipo == "texto":
        camada = _cadeia_texto(k, e, fontes)
    elif e.tipo in ("imagem", "midia"):
        camada = _cadeia_imagem(k, e, True)
    else:
        camada = _cadeia_webm(k, e, fim, True)
    # Na imagem (fade e colorchannelmixer) e no texto (\1a e \3a do .ass da máscara), a opacidade já está na
    # transparência: aplicar de novo daria opacidade ao quadrado. Só o WebM recebe a opacidade aqui.
    op = c.get("opacidade", 1) if e.tipo == "webm" else 1
    mascara = f"[a{k}]alphaextract" + (f",lut=c0=val*{_num(op)}" if op < 1 else "") + f"[m{k}]"
    modo = camadas.MESCLAS[_mescla(c)]
    janela = f"enable='between(t,{_num(c['inicio'])},{_num(fim)})'"
    # gbrap, e não gbrp: no ffmpeg 8.0.1, yuv420p -> gbrp com 1080 de largura estraga as últimas 8 colunas
    # (saem pretas); yuv420p -> gbrap sai certo. O blend também mistura o canal de transparência, mas ele
    # é trocado pela máscara da camada logo depois (alphamerge). O overlay final mistura em RGB (format=auto):
    # o quadro inteiro faz a volta YUV -> RGB -> YUV e pode mudar até 2 níveis (invisível); em yuv420 o vídeo
    # ficaria intocado, mas a cor borraria na borda das letras (até 12 níveis), por causa do croma pela metade.
    # No ffmpeg, dodge e burn usam a camada como primeira entrada (ao contrário dos outros modos) para bater
    # com o color-dodge e o color-burn do CSS.
    return [
        camada,
        f"[{atual}]split[b{k}a][b{k}b]",
        f"[c{k}]split[k{k}][a{k}]",
        mascara,
        f"[b{k}a]format=gbrap[g{k}]",
        f"[k{k}]format=gbrap[r{k}]",
        (f"[r{k}][g{k}]" if modo in INVERTIDOS else f"[g{k}][r{k}]") + f"blend=all_mode={modo}:eof_action=pass[x{k}]",
        f"[x{k}][m{k}]alphamerge[z{k}]",
        f"[b{k}b][z{k}]overlay={janela}:eof_action=pass:format=auto[{proximo}]",
    ]


def filtro(entradas: list[Entrada], duracao_base: float, grao: int = 0, fontes: str = "fontes-camadas",
           formato_final: str = "yuv420p", deslocar_base: float = 0.0) -> str:
    """Filtergraph completo; a saída se chama [vout]. Entrada 0 é o vídeo base; as webm e as imagens
    entram como 1, 2... na ordem da lista. deslocar_base põe o vídeo base no segundo dado (prévia de um
    quadro: o base é um quadro só, cortado no instante)."""
    validar_mesclas([e.camada for e in entradas])
    passos, atual, k = [], "0:v", 0
    if deslocar_base:
        passos.append(f"[0:v]setpts=PTS-STARTPTS+{_num(deslocar_base)}/TB[b0]")
        atual = "b0"
    for i, e in enumerate(entradas, 1):
        indice = k + 1 if e.tipo != "texto" else 1000 + i  # texto não tem entrada; o índice só nomeia os rótulos
        k += entradas_usadas(e)
        fim = min(e.camada["fim"], duracao_base)
        proximo = f"b{i}"
        passo = _passo_mescla if _mescla(e.camada) != "normal" else _passo_normal
        passos += passo(atual, indice, e, fim, fontes, proximo)
        atual = proximo
    final = [f"noise=alls={grao}:allf=t"] if grao else []
    if formato_final == "rgb24":
        # Prévia: o mesmo yuv420p do vídeo composto e a conversão para RGB com a faixa explícita (o filtro ass
        # entrega YUV sem faixa marcada, e o rgb24 direto o lia como faixa cheia: texto apagado na prévia).
        final += ["format=yuv420p", "scale=in_range=tv:out_range=pc"]
    passos.append(f"[{atual}]" + ",".join([*final, f"format={formato_final}"]) + "[vout]")
    return ";".join(passos)


def _pasta_de_trabalho(entradas: list[Entrada], padrao: Path) -> Path:
    # O libass (.ass do texto) e o lut3d (LUT da mídia) acham os arquivos pelo nome, na pasta do ffmpeg.
    textos = {e.arquivo.parent for e in entradas if e.tipo == "texto"}
    textos |= {Path(e.midia["lut"]).parent for e in entradas if e.tipo == "midia" and e.midia.get("lut")}
    if len(textos) > 1:
        raise ValueError("Os .ass das camadas de texto e o LUT da mídia precisam estar na mesma pasta.")
    return textos.pop() if textos else padrao


def compor(base: Path, saida: Path, entradas: list[Entrada], grao: int = 0, previa: Path | None = None) -> None:
    """Grava o vídeo composto em saida e, com previa, a prévia 720x1280 na mesma passada (sem decodificar
    e codificar o vídeo de novo)."""
    info = video.sondar(base)
    args = ["-i", str(base.resolve())]
    for e in entradas:
        args += args_entrada(e)
    grafo = filtro(entradas, info.duracao, grao)
    if previa is not None:
        grafo += ";[vout]split=2[vcomp][vprev];[vprev]scale=720:1280[vmini]"
    duracao = ["-t", f"{info.duracao:.3f}"]
    # Intermediário, como cortar, cor e efeitos (veryfast, CRF 18): a legenda e o exportar codificam de novo.
    # O preset medium do exportar aqui custava ~2,7x o tempo da passada (diagnóstico de 17/12/2026).
    args += ["-filter_complex", grafo, "-map", "[vcomp]" if previa is not None else "[vout]"]
    if info.tem_audio:
        args += ["-map", "0:a", "-c:a", "copy"]
    args += ["-c:v", "libx264", "-profile:v", "high", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
             "-r", str(video.FPS), *duracao, "-movflags", "+faststart", str(saida.resolve())]
    if previa is not None:
        # As mesmas opções do video.gerar_previa.
        args += ["-map", "[vmini]", *(["-map", "0:a", "-c:a", "aac", "-b:a", "96k"] if info.tem_audio else []),
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                 "-r", str(video.FPS), *duracao, "-movflags", "+faststart", str(previa.resolve())]
    video.rodar(args, cwd=_pasta_de_trabalho(entradas, saida.parent))


def quadro(base: Path, saida: Path, entradas: list[Entrada], t: float) -> None:
    """Um quadro (PNG 1080x1920) do vídeo composto no instante t, sem compor o vídeo inteiro."""
    info = video.sondar(base)
    t = max(0.0, min(t, info.duracao - 1 / video.FPS))
    args = ["-ss", f"{t:.3f}", "-i", str(base.resolve())]
    for e in entradas:
        args += args_entrada(e)
    args += ["-filter_complex", filtro(entradas, info.duracao, 0, formato_final="rgb24", deslocar_base=t),
             "-map", "[vout]", "-frames:v", "1", "-update", "1", str(saida.resolve())]
    video.rodar(args, cwd=_pasta_de_trabalho(entradas, saida.parent))


# ------------------------------------------------------------------ cache dos renders (motor HTML)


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
