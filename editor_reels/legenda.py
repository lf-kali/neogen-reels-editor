"""Legenda em frases curtas, sincronizada pelas palavras, queimada com libass.

Respeita as áreas que a interface do Instagram cobre no Reels, pelo guia de anúncios da
Meta (14% do topo, 35% da base e 6% de cada lado): 269 px do topo, 672 px da base e 65 px
de cada lado, mais FOLGA. Na base, o padrão é MarginV 560 (a legenda termina em y=1360, um pouco
dentro da faixa dos botões, decisão do Kali na 0.3.4); anúncio da Meta usa 712 (termina em y=1208).
"""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

from . import video
from .config import Legenda
from .estilos_legenda import DESTAQUE_PADRAO, ESTILOS, NOMES, EstiloLegenda

TOPO_LIVRE, BASE_LIVRE, LADO_LIVRE = 269, 672, 65  # Meta, em 1080x1920 (antes 250, 340, 60)
FOLGA = 40  # distância extra da área livre
MARGEM_BASE = 560  # MarginV padrão da posição base (a legenda termina em y=1360)
# Margem do anúncio da Meta (a legenda termina em y=1208). Até ela, a legenda de base fica
# embaixo do CTA e da logo; acima, as frases no tempo do gancho ou do CTA voltam para MARGEM_BASE.
MARGEM_META = BASE_LIVRE + FOLGA
# Limites do margem_inferior do legendar. Abaixo de MARGEM_META a legenda entra na faixa dos
# botões do Instagram (de propósito, decisão do Kali); 1300 põe o fim da legenda em y=620.
MARGEM_INFERIOR_MIN, MARGEM_INFERIOR_MAX = 180, 1300
# Artigos, preposições, contrações e conjunções: a frase não termina nelas.
PALAVRAS_LIGACAO = {
    "a", "o", "as", "os", "um", "uma", "uns", "umas",
    "de", "da", "do", "das", "dos", "em", "no", "na", "nos", "nas", "num", "numa",
    "ao", "à", "aos", "às", "pra", "pro", "pras", "pros", "para", "por", "pelo", "pela",
    "com", "sem", "e", "ou", "mas", "que", "se",
}


def _ass_cor(hex_cor: str, alfa: int = 0) -> str:
    h = hex_cor.lstrip("#")
    if not re.fullmatch(r"[0-9a-fA-F]{6}", h):
        raise ValueError(f"Cor inválida: {hex_cor} (use #RRGGBB)")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{alfa:02X}{b}{g}{r}".upper()


def aplicar_correcoes(palavras: list[dict], correcoes: list[dict]) -> list[dict]:
    """Troca palavras mal transcritas. Cada correção: {"de": "neojen", "para": "NeoGen"}."""
    if not correcoes:
        return palavras
    mapa = {c["de"].strip().lower(): c["para"] for c in correcoes if c.get("de")}
    saida = []
    for w in palavras:
        nucleo = re.sub(r"[.,!?…:;]+$", "", w["p"])
        pontuacao = w["p"][len(nucleo):]
        troca = mapa.get(nucleo.lower())
        if troca is None:
            saida.append(w)
        elif troca.strip():
            saida.append({**w, "p": troca.strip() + pontuacao})
    return saida


def _ligacao(w: dict) -> bool:
    """Palavra curta que pede a seguinte (artigo, preposição, conjunção), sem pontuação depois."""
    if re.search(r"[.,!?…:;]$", w["p"]):
        return False
    return re.sub(r"[^\wà-ú]", "", w["p"].lower()) in PALAVRAS_LIGACAO


def _pontuada(w: dict) -> bool:
    return bool(re.search(r"[.,!?…:;]$", w["p"]))


def _fim_de_frase(w: dict) -> bool:
    return bool(re.search(r"[.!?…]$", w["p"]))


def _cabe(grupo: list[dict], est: Legenda) -> bool:
    return (
        len(" ".join(x["p"] for x in grupo)) <= est.max_caracteres
        and len(grupo) <= est.max_palavras
        and grupo[-1]["f"] - grupo[0]["i"] <= est.max_duracao
    )


def _depois_da_pontuacao(atual: list[dict], levar: list[dict], w: dict, est: Legenda, por_tamanho: bool) -> list[dict]:
    """Leva para a frase nova o que vem depois da última pontuação de `atual` (que perde essas palavras).
    Na quebra por tamanho leva tudo o que couber; nas outras, só a palavra que ficaria sozinha no fim."""
    j = max((k for k, x in enumerate(atual[:-1]) if _pontuada(x)), default=None)
    if j is None or j < 1:  # sem pontuação, ou ela é a primeira palavra (a linha ficaria com uma só)
        return levar
    resto = atual[j + 1:]
    if _pontuada(resto[-1]):  # o resto fecha a frase atual ("tela; NeoGen?"), não abre a seguinte
        return levar
    if (not por_tamanho and len(resto) > 1) or not _cabe(resto + levar + [w], est):
        return levar
    del atual[j + 1:]
    return resto + levar


def _agrupar(palavras: list[dict], est: Legenda) -> list[list[dict]]:
    """Quebra em pontuação, pausa ou tamanho. Palavra de ligação no fim passa para a frase seguinte;
    na quebra por tamanho, prefere quebrar logo depois da vírgula ou do ponto."""
    grupos: list[list[dict]] = []
    atual: list[dict] = []
    for w in palavras:
        if atual:
            pausa = w["i"] - atual[-1]["f"]
            por_tamanho = not _cabe(atual + [w], est)
            if por_tamanho or pausa > 0.45 or _fim_de_frase(atual[-1]):
                levar = []
                while len(atual) > 1 and _ligacao(atual[-1]):
                    levar.insert(0, atual.pop())
                levar = _depois_da_pontuacao(atual, levar, w, est, por_tamanho)
                while levar and not _cabe(levar + [w], est):  # o que não cabe na frase nova fica
                    atual.append(levar.pop(0))
                grupos.append(atual)
                atual = levar
        atual.append(w)
    if atual:
        grupos.append(atual)
    return grupos


def _sem_palavra_sozinha(grupos: list[list[dict]], est: Legenda) -> list[list[dict]]:
    """Junta a palavra sozinha à frase vizinha se couber; senão pega a última da frase anterior.
    Não junta de volta palavra de ligação nem palavra que vem depois de pontuação: elas abrem a frase seguinte."""
    grupos = [list(g) for g in grupos]
    k, voltas, limite = 0, 0, sum(len(g) for g in grupos)
    while k < len(grupos):
        g = grupos[k]
        ant = grupos[k - 1] if k > 0 else None
        prox = grupos[k + 1] if k + 1 < len(grupos) else None
        if len(g) == 1:
            if ant and not _pontuada(ant[-1]) and not _ligacao(g[0]) and _cabe(ant + g, est):
                grupos[k - 1:k + 1] = [ant + g]
                continue
            if prox and not _fim_de_frase(g[0]) and _cabe(g + prox, est):
                grupos[k:k + 2] = [g + prox]
                continue
            if (ant and len(ant) >= 2 and not _pontuada(ant[-1]) and not _ligacao(ant[-2]) and not _ligacao(g[0])
                    and _cabe([ant[-1]] + g, est) and voltas < limite):
                grupos[k - 1:k + 1] = [ant[:-1], [ant[-1]] + g]
                voltas += 1
                if len(ant) == 2:  # a anterior ficou com uma palavra só: resolve ela antes de seguir
                    k -= 1
                    continue
        k += 1
    return grupos


def frases(palavras: list[dict], est: Legenda) -> list[dict]:
    """Agrupa palavras em frases curtas: quebra em pontuação, pausa ou tamanho,
    sem terminar frase em palavra de ligação e sem deixar palavra sozinha."""
    grupos = _sem_palavra_sozinha(_agrupar(palavras, est), est)

    saida = []
    for k, g in enumerate(grupos):
        inicio = g[0]["i"]
        fim = g[-1]["f"]
        prox = grupos[k + 1][0]["i"] if k + 1 < len(grupos) else None
        # Segura a frase na tela um pouco mais, sem encostar na próxima.
        fim = min(fim + 0.25, prox - 0.02) if prox is not None else fim + 0.25
        saida.append({"i": round(inicio, 3), "f": round(max(fim, inicio + 0.3), 3), "palavras": g})
    return saida


def _tempo_ass(t: float) -> str:
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _tempo_srt(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _escapar(texto: str) -> str:
    return texto.replace("\\", "\\\\").replace("{", "(").replace("}", ")").replace("\n", " ")


def validar_margem(posicao: str, margem_inferior: int | None) -> None:
    if margem_inferior is None:
        return
    if posicao != "base":
        raise ValueError(f"margem_inferior só vale com posicao='base' (veio posicao='{posicao}').")
    if not MARGEM_INFERIOR_MIN <= margem_inferior <= MARGEM_INFERIOR_MAX:
        raise ValueError(f"margem_inferior vai de {MARGEM_INFERIOR_MIN} a {MARGEM_INFERIOR_MAX} px "
                         f"(veio {margem_inferior}).")


def _alinhamento(posicao: str, margem_inferior: int | None = None) -> tuple[int, int]:
    """Alinhamento ASS (teclado numérico) e MarginV, respeitando as áreas livres do 9:16.
    Na base, margem_inferior (se vier) troca o MarginV padrão."""
    if posicao == "centro":
        return 5, 0
    if posicao == "topo":
        return 8, TOPO_LIVRE + FOLGA
    return 2, MARGEM_BASE if margem_inferior is None else margem_inferior


def _cabecalho(linha_estilo: str) -> str:
    return "\n".join([
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {video.LARGURA}",
        f"PlayResY: {video.ALTURA}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding",
        linha_estilo,
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ])


def gerar_ass(
    lista: list[dict], est: Legenda, posicao: str = "base", maiusculas: bool | None = None,
    destacar_palavra: bool | None = None, estilo: str | None = None, margem_inferior: int | None = None,
) -> str:
    """Monta o texto do .ass (função pura). Sem `estilo`, sai igual ao editor antes dos estilos.
    Com `estilo`, usa a predefinição; maiusculas e destacar_palavra passados valem por cima dela.
    margem_inferior (só na base) é o MarginV em px; sem ela, MARGEM_BASE."""
    validar_margem(posicao, margem_inferior)
    if estilo is not None:
        return _gerar_ass_estilo(lista, posicao, maiusculas, destacar_palavra, estilo, margem_inferior)
    return _gerar_ass_classico(lista, est, posicao, bool(maiusculas), bool(destacar_palavra), margem_inferior)


def _gerar_ass_classico(lista: list[dict], est: Legenda, posicao: str, maiusculas: bool, destacar_palavra: bool,
                        margem_inferior: int | None = None) -> str:
    alinhamento, margem_v = _alinhamento(posicao, margem_inferior)
    margem_lado = LADO_LIVRE + FOLGA
    linha_estilo = (
        f"Style: NeoGen,{est.fonte},{est.tamanho},{_ass_cor(est.cor_texto)},{_ass_cor(est.cor_destaque)},"
        f"{_ass_cor(est.cor_contorno)},{_ass_cor(est.cor_contorno, 0x60)},-1,0,0,0,100,100,0,0,1,"
        f"{est.contorno},0,{alinhamento},{margem_lado},{margem_lado},{margem_v},1"
    )
    cab = _cabecalho(linha_estilo)
    eventos = []
    cor_dest = _ass_cor(est.cor_destaque)
    for fr in lista:
        palavras = [w["p"].upper() if maiusculas else w["p"] for w in fr["palavras"]]
        if destacar_palavra:
            # Uma linha por palavra falada, com ela na cor de destaque (karaokê simples).
            for k, w in enumerate(fr["palavras"]):
                ini = w["i"] if k else fr["i"]
                fim = fr["palavras"][k + 1]["i"] if k + 1 < len(fr["palavras"]) else fr["f"]
                texto = " ".join(
                    f"{{\\1c{cor_dest}}}{_escapar(p)}{{\\r}}" if j == k else _escapar(p) for j, p in enumerate(palavras)
                )
                eventos.append(f"Dialogue: 0,{_tempo_ass(ini)},{_tempo_ass(fim)},NeoGen,,0,0,0,,{texto}")
        else:
            texto = _escapar(" ".join(palavras))
            eventos.append(f"Dialogue: 0,{_tempo_ass(fr['i'])},{_tempo_ass(fr['f'])},NeoGen,,0,0,0,,{texto}")
    return cab + "\n" + "\n".join(eventos) + "\n"


# ------------------------------------------------------------------ estilos (parâmetro estilo)

# Pausa entre duas palavras menor que isso não apaga o destaque: a cor segue na palavra
# anterior até a próxima começar, para a legenda não piscar por um quadro.
PAUSA_SEM_DESTAQUE = 0.12
# Buraco entre duas frases menor que isso é fechado: a frase fica até a seguinte entrar.
BURACO_MAX = 0.05
ANIMACOES = {
    "pop": r"{\fscx85\fscy85\t(0,90,\fscx100\fscy100)}",
    "fade": r"{\fad(80,0)}",
    "nenhuma": "",
}


def hex_para_ass(hex_cor: str, opacidade: float = 1.0) -> str:
    """#RRGGBB -> &HAABBGGRR do ASS. opacidade 1 = opaco (alfa 00), 0 = transparente (alfa FF)."""
    if not 0.0 <= opacidade <= 1.0:
        raise ValueError(f"Opacidade fora de 0 a 1: {opacidade}")
    # round(x, 6) tira o erro do ponto flutuante ((1 - 0.9) * 255 = 25.4999...) e +0.5 arredonda .5 para cima.
    return _ass_cor(hex_cor, int(round((1.0 - opacidade) * 255, 6) + 0.5))


def _cor_tag(hex_cor: str) -> str:
    """Cor para tag inline (\\1c): &HBBGGRR&."""
    return f"&H{_ass_cor(hex_cor)[4:]}&"


def escapar_texto(texto: str) -> str:
    """Texto transcrito seguro para o ASS: chaves viram parênteses (senão abrem tag), barra
    invertida vira barra (senão \\N, \\n e \\h viram comandos) e quebra de linha vira \\N."""
    return texto.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", "\\N")


def limites(est: Legenda, estilo: str | None) -> Legenda:
    """Limites de agrupamento das frases para o estilo (impacto: no máximo 2 palavras)."""
    if estilo is None or ESTILOS[estilo].max_palavras is None:
        return est
    return replace(est, max_palavras=ESTILOS[estilo].max_palavras)


def _linha_estilo(pre: EstiloLegenda, posicao: str, nome: str, texto: str, borda: int, contorno: int,
                  sombra: int, margem_inferior: int | None = None) -> str:
    alinhamento, margem_v = _alinhamento(posicao, margem_inferior)
    margem_lado = LADO_LIVRE + FOLGA
    return (
        f"Style: {nome},{pre.fonte},{pre.tamanho},{texto},{texto},"
        f"{hex_para_ass(pre.cor_borda, pre.opacidade_borda)},{hex_para_ass(pre.cor_sombra, pre.opacidade_sombra)},"
        f"{-1 if pre.negrito else 0},0,0,0,100,100,0,0,{borda},{contorno},{sombra},"
        f"{alinhamento},{margem_lado},{margem_lado},{margem_v},1"
    )


def _linhas_estilo(pre: EstiloLegenda, posicao: str, margem_inferior: int | None = None) -> str:
    texto = hex_para_ass(pre.cor_texto)
    if pre.borda == "contorno":
        return _linha_estilo(pre, posicao, "NeoGen", texto, 1, pre.contorno, pre.sombra, margem_inferior)
    # Caixa em duas camadas: a libass desenha uma caixa por trecho de cor, e com o destaque as caixas
    # semitransparentes se sobrepõem em faixas. Por isso a caixa (BorderStyle 3, cor no OutlineColour,
    # texto invisível) sai inteira na camada 0, e o texto com o destaque, sem borda, na camada 1.
    return "\n".join([
        _linha_estilo(pre, posicao, "NeoGenCaixa", hex_para_ass(pre.cor_texto, 0.0), 3, pre.contorno, 0,
                      margem_inferior),
        _linha_estilo(pre, posicao, "NeoGen", texto, 1, 0, 0, margem_inferior),
    ])


def _sem_buracos(lista: list[dict]) -> list[dict]:
    """Fecha buracos curtos entre frases e impede que uma frase passe por cima da seguinte."""
    saida = []
    for k, fr in enumerate(lista):
        fim = fr["f"]
        if k + 1 < len(lista):
            prox = lista[k + 1]["i"]
            fim = prox if fim > prox or prox - fim <= BURACO_MAX else fim
        saida.append({**fr, "f": fim})
    return saida


def janelas_de_destaque(fr: dict) -> list[tuple[float, float, int | None]]:
    """Divide a frase em janelas contíguas (início, fim, índice da palavra destacada ou None).
    A palavra fica destacada do início ao fim dela; nos silêncios a frase fica sem destaque."""
    ws, janelas, t = fr["palavras"], [], fr["i"]
    for k, w in enumerate(ws):
        ini = min(max(t, w["i"]), fr["f"])
        if ini > t:
            janelas.append((t, ini, None))
        prox = ws[k + 1]["i"] if k + 1 < len(ws) else None
        fim = prox if prox is not None and prox - w["f"] < PAUSA_SEM_DESTAQUE else w["f"]
        fim = min(max(fim, ini), fr["f"])
        janelas.append((ini, fim, k))
        t = fim
    if t < fr["f"]:
        janelas.append((t, fr["f"], None))
    # Janela que some no arredondamento para centésimos não vira evento (as vizinhas continuam contíguas).
    return [j for j in janelas if round(j[1] * 100) > round(j[0] * 100)]


def _texto_janela(palavras: list[str], ativa: int | None, cor_texto: str, cor_destaque: str) -> str:
    if ativa is None:
        return " ".join(palavras)
    # Volta à cor do texto com \1c, não com \r: o \r desfaria o pop do começo da linha.
    return " ".join(
        f"{{\\1c{cor_destaque}}}{p}{{\\1c{cor_texto}}}" if j == ativa else p for j, p in enumerate(palavras)
    )


def _gerar_ass_estilo(lista: list[dict], posicao: str, maiusculas: bool | None,
                      destacar_palavra: bool | None, estilo: str, margem_inferior: int | None = None) -> str:
    if estilo not in ESTILOS:
        raise ValueError(f"Estilo desconhecido: {estilo} (use {', '.join(NOMES)})")
    pre = ESTILOS[estilo]
    mai = pre.maiusculas if maiusculas is None else maiusculas
    destacar = (pre.cor_destaque is not None) if destacar_palavra is None else destacar_palavra
    cor_texto, cor_dest = _cor_tag(pre.cor_texto), _cor_tag(pre.cor_destaque or DESTAQUE_PADRAO)
    entrada = ANIMACOES[pre.animacao]
    camada = 1 if pre.borda == "caixa" else 0
    eventos = []
    for fr in _sem_buracos(lista):
        palavras = [escapar_texto(w["p"].upper() if mai else w["p"]) for w in fr["palavras"]]
        if pre.borda == "caixa":
            eventos.append(f"Dialogue: 0,{_tempo_ass(fr['i'])},{_tempo_ass(fr['f'])},NeoGenCaixa,,0,0,0,,"
                           f"{entrada}{' '.join(palavras)}")
        janelas = janelas_de_destaque(fr) if destacar else [(fr["i"], fr["f"], None)]
        for n, (ini, fim, ativa) in enumerate(janelas):
            texto = (entrada if n == 0 else "") + _texto_janela(palavras, ativa, cor_texto, cor_dest)
            eventos.append(f"Dialogue: {camada},{_tempo_ass(ini)},{_tempo_ass(fim)},NeoGen,,0,0,0,,{texto}")
    return _cabecalho(_linhas_estilo(pre, posicao, margem_inferior)) + "\n" + "\n".join(eventos) + "\n"


def gerar_srt(lista: list[dict]) -> str:
    blocos = []
    for k, fr in enumerate(lista, 1):
        texto = " ".join(w["p"] for w in fr["palavras"])
        blocos.append(f"{k}\n{_tempo_srt(fr['i'])} --> {_tempo_srt(fr['f'])}\n{texto}\n")
    return "\n".join(blocos)


def queimar(origem: Path, ass: Path, destino: Path, pasta_fontes: Path,
            logo: tuple[list[str], str] | None = None) -> None:
    """Queima a legenda. Roda na pasta do .ass para não precisar escapar caminhos.
    `logo` = (argumentos de entrada da logo, filtro que leva [sub] + [1:v] a [v]), na mesma passada."""
    filtro = f"subtitles=filename={ass.name}"
    if pasta_fontes.is_dir():
        filtro += f":fontsdir={pasta_fontes.resolve()}"
    if logo is None:
        entradas, grafo = [], ["-vf", filtro]
    else:
        entradas = logo[0]
        grafo = ["-filter_complex", f"[0:v]{filtro}[sub];{logo[1]}", "-map", "[v]", "-map", "0:a?"]
    video.rodar(
        [
            "-i", str(origem.resolve()), *entradas,
            *grafo,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
            "-c:a", "copy",
            "-movflags", "+faststart",
            str(destino.resolve()),
        ],
        cwd=ass.parent,
    )
