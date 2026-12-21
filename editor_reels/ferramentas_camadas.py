"""Ferramentas de camada (fase 4, PR B) e o preparo das camadas para o compor e para a prévia de um quadro.

- camada_texto e camada_logo: gravam a camada no camadas.json (sem render: o ffmpeg desenha no compor).
- camada_html: renderiza a cena no motor HTML (cache no Drive) e devolve a prévia composta do quadro do meio.
- previa_quadro: PNG do quadro composto (todas as camadas daquele instante) sobre o vídeo base, para conferir
  posição e encaixe sem compor o vídeo inteiro (decisão do Kali, 16/12/2026).

Editar é passar o id de uma camada que existe com só os campos que mudam; o resto fica como estava.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Callable

from . import apoio, camada_html, camada_logo, camada_midia, camada_texto, camadas, fases, grafico, motor_html, video
from .config import Config
from .fases import compor as compositor
from .fases import cor, efeitos
from .pastas import SUB_EDITOR, Pasta

PREVIA_QUADRO = "previa-quadro"  # .png


# ------------------------------------------------------------------ preparo para o compor


def gravar_camadas(pasta: Pasta, doc: dict, antigos: list[str]) -> None:
    """Grava o camadas.json e só depois manda os renders antigos para a lixeira (o documento nunca aponta
    para arquivo apagado)."""
    camadas.gravar(pasta, doc)
    for nome in antigos:
        pasta.apagar(nome, sub=SUB_EDITOR)


def avisos_de_tempo(camada: dict, entrada: compositor.Entrada, duracao: float) -> list[str]:
    avisos = []
    fim = min(camada["fim"], duracao)
    if camada["fim"] > duracao + 1e-3:
        avisos.append(f"A camada {camada['id']} vai até {camada['fim']:.2f} s, mas o vídeo acaba em "
                      f"{duracao:.2f} s: foi cortada no fim.")
    if entrada.tipo == "webm" and not entrada.estatico and camada["inicio"] + entrada.duracao_arquivo < fim - 0.05:
        some = camada["inicio"] + entrada.duracao_arquivo
        avisos.append(f"A animação da camada {camada['id']} acaba em {some:.2f} s, antes do fim dela "
                      f"({fim:.2f} s): ela some nesse ponto. Use estaticoAPartir para segurar o último quadro.")
    return avisos


def _entrada_texto(cfg: Config, camada: dict, tmp: Path) -> compositor.Entrada:
    camada_texto.preparar_fontes(cfg.pasta_fontes, tmp)
    lay = camada_texto.medir(camada["params"], cfg.pasta_fontes)
    ass = tmp / f"camada-{camada['id']}.ass"
    ass.write_text(camada_texto.gerar_ass(camada, lay), "utf-8")
    mascara = None
    if camada.get("mescla", "normal") != "normal":
        mascara = tmp / f"camada-{camada['id']}-mascara.ass"
        mascara.write_text(camada_texto.gerar_ass(camada, lay, mascara=True), "utf-8")
    return compositor.Entrada(camada, ass, tipo="texto", mascara=mascara)


def _entrada_logo(cfg: Config, camada: dict, origem: Path, duracao: float) -> tuple[compositor.Entrada, list[str]]:
    p = camada["params"]
    geo = camada_logo.geometria(p, cfg.pasta_marca)
    variante, ajustes = p["variante"], []
    if variante == "auto":
        meio = min((camada["inicio"] + min(camada["fim"], duracao)) / 2, duracao - 1 / video.FPS)
        yavg = camada_logo.luminosidade(origem, meio, *geo)
        variante = camada_logo.variante_auto(yavg)
        ajustes.append(f"logo {camada['id']}: variante {variante} (luminosidade {yavg:.0f} na caixa da logo, "
                       f"limiar {camada_logo.LIMIAR_YAVG})")
    png = camada_logo.arquivo(cfg.pasta_marca, p["montagem"], variante)
    return compositor.Entrada(camada, png, tipo="imagem", geometria=geo), ajustes


def baixar_midia(cfg: Config, pasta: Pasta, p: dict, tmp: Path) -> Path:
    """Arquivo local da mídia: de marca/ (no servidor) ou baixado de broll/ (uma vez por pasta temporária)."""
    if camada_midia.eh_marca(p):
        local = Path(cfg.pasta_marca) / camada_midia.nome_marca(p)
        if not local.is_file():
            raise ValueError(f"{p['arquivo']} não está em marca/. Logos novas vêm do Kali (SVG convertido em PNG).")
        return local
    local = tmp / f"midia-{p['arquivo']}"
    if not local.exists() and not pasta.baixar_nome(p["arquivo"], local, sub=efeitos.SUB_BROLL):
        disponiveis = ", ".join(sorted(a.nome for a in pasta.listar(efeitos.SUB_BROLL))) or "nenhum"
        raise ValueError(f"Não achei {p['arquivo']!r} em broll/. Arquivos: {disponiveis}.")
    return local


def conferir_trecho(p: dict, local: Path, duracao: float) -> None:
    """Vídeo: o trecho pedido tem de existir no arquivo (foto e PNG de marca/ não têm tempo)."""
    if camada_midia.eh_foto(p) or camada_midia.eh_marca(p):
        return
    efeitos.validar_trecho_do_arquivo(efeitos.Cobertura(p["arquivo"], p["inicio_no_arquivo"], 0.0, duracao), local)


class _CorDaMidia:
    """Correção de cor da mídia (a do B-roll): só existe se a etapa cor rodou; montada uma vez por compor."""

    def __init__(self, cfg: Config, pasta: Pasta, origem: Path, tmp: Path):
        self.cfg, self.pasta, self.origem, self.tmp = cfg, pasta, origem, tmp
        self._correcao: efeitos.Correcao | None | bool = False

    def correcao(self) -> efeitos.Correcao | None:
        if self._correcao is False:
            etapa_cor = apoio.estado(self.pasta).get("etapas", {}).get("cor")
            if not etapa_cor:
                self._correcao = None
            else:
                lut = self.tmp / "lut-midia.cube"
                cor.misturar_cube(self.cfg.cor_lut, float(etapa_cor.get("intensidade_lut", 1.0)), lut)
                self._correcao = efeitos.Correcao(alvo_luma=efeitos.alvo_luma(self.origem), lut_misturado=lut)
        return self._correcao


def _entrada_midia(cfg: Config, pasta: Pasta, camada: dict, tmp: Path, cor_midia: _CorDaMidia
                   ) -> tuple[compositor.Entrada, list[str]]:
    p = camada["params"]
    local = baixar_midia(cfg, pasta, p, tmp)
    origem = camada_midia.tamanho_origem(local, camada_midia.eh_foto(p) or camada_midia.eh_marca(p))
    geo = camada_midia.geometria(p, origem)
    mascara = None
    if p["raio"] > 0:
        mascara = camada_midia.gerar_mascara(tmp / f"mascara-{camada['id']}.png", geo[2], geo[3], p["raio"])
    info, ajustes = {"origem": origem}, []
    correcao = None if camada_midia.eh_marca(p) else cor_midia.correcao()
    if correcao is not None:
        dur = camada["fim"] - camada["inicio"]
        rgb = efeitos.medir_broll(efeitos.Cobertura(p["arquivo"], p["inicio_no_arquivo"], 0.0, dur), local)
        ganhos = cor.ganho(rgb, correcao.alvo_luma) if rgb else None
        if ganhos:
            # O compositor roda o ffmpeg na pasta do LUT (o lut3d procura o arquivo pelo nome).
            info.update(ganhos=ganhos, lut=str(correcao.lut_misturado))
            ajustes.append(f"mídia {camada['id']}: cor do vídeo (vermelho {ganhos[0]}, verde {ganhos[1]}, "
                           f"azul {ganhos[2]})")
    return compositor.Entrada(camada, local, tipo="midia", mascara=mascara, geometria=geo, midia=info), ajustes


def entradas_do_compor(cfg: Config, pasta: Pasta, doc: dict, origem: Path, duracao: float, tmp: Path,
                       progresso: Callable[[str], None], instante: float | None = None
                       ) -> tuple[dict, list[compositor.Entrada], list[str], list[str], list[str]]:
    """Entradas do compositor para as camadas que caem dentro do vídeo (com instante: só as que estão na
    tela nesse segundo). Devolve o documento com os renders atualizados, as entradas, os avisos, os renders
    antigos a apagar e os ajustes (os gravados nas camadas e os escolhidos agora, como a variante da logo)."""
    base_html = None
    cor_midia = _CorDaMidia(cfg, pasta, origem, tmp)
    entradas, avisos, antigos, ajustes, por_id = [], [], [], [], {}
    limite = time.monotonic() + compositor.RENDER_TOTAL_S

    def doc_atual() -> dict:
        return {**doc, "camadas": [por_id.get(c["id"], c) for c in doc["camadas"]]}

    for camada in camadas.ordenadas(doc["camadas"]):
        if camada["inicio"] >= duracao - 1e-3:
            avisos.append(f"A camada {camada['id']} começa em {camada['inicio']:.2f} s, depois do fim do vídeo "
                          f"({duracao:.2f} s): ficou de fora.")
            continue
        if instante is not None and not camada["inicio"] <= instante < camada["fim"]:
            continue
        try:
            if camada["tipo"] == "texto":
                entrada, nova, antigo = _entrada_texto(cfg, camada, tmp), camada, None
            elif camada["tipo"] == "logo":
                (entrada, extra), nova, antigo = _entrada_logo(cfg, camada, origem, duracao), camada, None
                ajustes += extra
            elif camada["tipo"] == "midia":
                (entrada, extra), nova, antigo = _entrada_midia(cfg, pasta, camada, tmp, cor_midia), camada, None
                ajustes += extra
            else:
                restante = limite - time.monotonic()
                if restante <= 0:
                    raise motor_html.ErroCamada(f"os renders do compor passaram de {compositor.RENDER_TOTAL_S:.0f} "
                                                "s no total; as camadas já prontas ficaram em cache, rode de novo.")
                base_html = base_html or motor_html.pagina_base(cfg.pasta_fontes, cfg.pasta_marca)
                nova, entrada, antigo = compositor.garantir_render(pasta, base_html, camada, tmp, progresso, restante)
        except Exception as e:
            # Guarda o cache das camadas que já renderizaram antes de devolver o erro, seja qual for.
            gravar_camadas(pasta, doc_atual(), antigos)
            if isinstance(e, (motor_html.ErroCamada, video.ErroVideo)):
                raise ValueError(f"Camada {camada['id']}: {e}") from e
            raise
        por_id[camada["id"]] = nova
        entradas.append(entrada)
        antigos += [antigo] if antigo else []
        ajustes += [f"{camada['id']}: {a}" for a in camada.get("ajustes", [])]
        avisos += avisos_de_tempo(nova, entrada, duracao)
    return doc_atual(), entradas, avisos, antigos, ajustes


# ------------------------------------------------------------------ prévia de um quadro


def _baixar_base(pasta: Pasta, tmp: Path) -> tuple[Path, str]:
    estado = apoio.estado(pasta)
    etapa = fases.ultima(estado, ate="compor")
    if etapa is None:
        raise ValueError("Rode cortar antes: a prévia do quadro precisa do vídeo montado.")
    origem = tmp / "origem.mp4"
    if not pasta.baixar_nome(estado["etapas"][etapa]["arquivo"], origem, sub=SUB_EDITOR):
        raise ValueError(f"Não achei o vídeo da etapa {etapa} em _editor/. Rode a etapa de novo.")
    return origem, etapa


def previa_quadro(cfg: Config, pasta: Pasta, doc: dict, t: float, progresso: Callable[[str], None]) -> dict:
    """PNG 1080x1920 do quadro composto no segundo t (todas as camadas que estão na tela), sem legenda."""
    with apoio.temp(cfg) as tmp:
        progresso("baixando o vídeo base para a prévia do quadro")
        origem, etapa = _baixar_base(pasta, tmp)
        duracao = video.sondar(origem).duracao
        t = max(0.0, min(t, duracao - 1 / video.FPS))
        novo, entradas, avisos, antigos, ajustes = entradas_do_compor(cfg, pasta, doc, origem, duracao, tmp,
                                                                      progresso, instante=t)
        if novo != doc:
            gravar_camadas(pasta, novo, antigos)
        progresso(f"compondo o quadro de {t:.2f} s")
        png = tmp / f"{PREVIA_QUADRO}.png"
        compositor.quadro(origem, png, entradas, t)
        link = apoio.gravar_previa(pasta, png, PREVIA_QUADRO, "png", "image/png")
    return {"link": link, "segundo": round(t, 2), "base": etapa, "camadas": [e.camada["id"] for e in entradas],
            **({"ajustes": ajustes} if ajustes else {}), **({"avisos": avisos} if avisos else {})}


def _meio(camada: dict) -> float:
    return (camada["inicio"] + camada["fim"]) / 2


def _com_previa(cfg: Config, pasta: Pasta, doc: dict, camada: dict, progresso, resposta: dict) -> dict:
    try:
        return {**resposta, "previa_quadro": previa_quadro(cfg, pasta, doc, _meio(camada), progresso)}
    except (ValueError, video.ErroVideo) as e:  # a camada já está gravada: a falha da prévia vira aviso
        return {**resposta, "avisos": [*resposta.get("avisos", []), f"A prévia do quadro não saiu: {e}"]}


# ------------------------------------------------------------------ ferramentas


def _atual(doc: dict, cid: str | None, tipo: str) -> dict | None:
    if cid is None:
        return None
    atual = camadas.achar(doc, cid)
    if atual is None:
        existentes = ", ".join(c["id"] for c in doc["camadas"]) or "nenhuma"
        raise ValueError(f"Não existe camada {cid!r}. Camadas: {existentes}.")
    if atual["tipo"] != tipo:
        raise ValueError(f"A camada {cid} é do tipo {atual['tipo']}, não {tipo}. Remova e crie de novo.")
    return atual


def _tempos(atual: dict | None, inicio: float | None, fim: float | None) -> tuple[float, float]:
    ini = inicio if inicio is not None else (atual or {}).get("inicio")
    fi = fim if fim is not None else (atual or {}).get("fim")
    if ini is None or fi is None:
        raise ValueError("Camada nova precisa de inicio e fim (segundos no vídeo montado, os de falas_montadas).")
    return ini, fi


def _restaurar(tipo: str, restaurar, padroes: dict, params: dict, **comuns) -> frozenset:
    """Confere restaurar contra os campos que vieram com valor (params e os comuns informados)."""
    informados = set(params) | {k for k, v in comuns.items() if v is not None}
    return camadas.conferir_restaurar(tipo, restaurar, padroes, informados)


def _restaurados(pedidos: frozenset, camada: dict) -> dict:
    """Valor com que cada campo restaurado ficou (para a resposta)."""
    if not pedidos:
        return {}
    return {"restaurados": {k: camada["params"][k] if k in camada["params"] else camada[k] for k in sorted(pedidos)}}


def _resposta(camada: dict, editou: bool, avisos: list[str], extra: dict) -> dict:
    return {
        "id": camada["id"], "editada" if editou else "criada": True, "camada": camadas.resumo(camada),
        **extra,
        **({"ajustes": camada["ajustes"]} if camada.get("ajustes") else {}),
        **({"avisos": avisos} if avisos else {}),
        "proximo_passo": "Crie ou edite outras camadas (pelo id, só com o que muda) e rode compor para ver o vídeo.",
    }


def criar_texto(cfg: Config, pasta: Pasta, progresso, params: dict, cid: str | None = None,
                  inicio: float | None = None, fim: float | None = None, z: int | None = None,
                  mescla: str | None = None, opacidade: float | None = None, previa: bool = False,
                  restaurar=()) -> dict:
    pedidos = _restaurar("texto", restaurar, camada_texto.PADROES, params, z=z, mescla=mescla, opacidade=opacidade)
    doc = camadas.ler(pasta)
    atual = _atual(doc, cid, "texto")
    p = camada_texto.normalizar(params, atual["params"] if atual else None, pedidos)
    ini, fi = _tempos(atual, inicio, fim)
    camada = camadas.montar(doc, "texto", ini, fi, p, cid, z, mescla, opacidade, pedidos)
    lay = camada_texto.medir(p, cfg.pasta_fontes)
    camada = {**camada, "caixa": list(lay.caixa), "ajustes": list(lay.ajustes)}
    avisos = camada_texto.avisos(camada["id"], p, lay)
    doc = camadas.salvar(doc, camada)
    camadas.gravar(pasta, doc)
    resposta = _resposta(camada, atual is not None, avisos,
                         {**camada_texto.resumo_layout(lay), **_restaurados(pedidos, camada)})
    return _com_previa(cfg, pasta, doc, camada, progresso, resposta) if previa else resposta


def criar_logo(cfg: Config, pasta: Pasta, progresso, params: dict, cid: str | None = None,
                 inicio: float | None = None, fim: float | None = None, z: int | None = None,
                 opacidade: float | None = None, previa: bool = False, restaurar=()) -> dict:
    pedidos = _restaurar("logo", restaurar, camada_logo.PADROES, params, z=z, opacidade=opacidade)
    doc = camadas.ler(pasta)
    atual = _atual(doc, cid, "logo")
    p = camada_logo.normalizar(params, cfg.pasta_marca, atual["params"] if atual else None, pedidos)
    ini, fi = _tempos(atual, inicio, fim)
    camada = camadas.montar(doc, "logo", ini, fi, p, cid, z, "normal", opacidade, pedidos)
    x, y, w, h = camada_logo.geometria(p, cfg.pasta_marca)
    camada = {**camada, "caixa": [x, y, x + w, y + h]}
    outras = [c for c in doc["camadas"] if c["id"] != camada["id"]]
    avisos = camada_logo.avisos(camada["id"], camada, cfg.pasta_marca, outras)
    doc = camadas.salvar(doc, camada)
    camadas.gravar(pasta, doc)
    extra = {"caixa": camada["caixa"], "arquivo": camada_logo.nome_arquivo(p["montagem"], p["variante"])
             if p["variante"] != "auto" else "escolhido no compor (variante auto)",
             **_restaurados(pedidos, camada)}
    resposta = _resposta(camada, atual is not None, avisos, extra)
    return _com_previa(cfg, pasta, doc, camada, progresso, resposta) if previa else resposta


def criar_html(cfg: Config, pasta: Pasta, progresso, params: dict, cid: str | None = None,
                 inicio: float | None = None, z: int | None = None, mescla: str | None = None,
                 opacidade: float | None = None, restaurar=()) -> dict:
    pedidos = _restaurar("html", restaurar, camada_html.PADROES, params, z=z, mescla=mescla, opacidade=opacidade)
    doc = camadas.ler(pasta)
    atual = _atual(doc, cid, "html")
    p = camada_html.normalizar(params, atual["params"] if atual else None, pedidos)
    ini = inicio if inicio is not None else (atual or {}).get("inicio")
    if ini is None:
        raise ValueError("Camada nova precisa de inicio (segundo no vídeo montado); o fim é inicio + CENA.dur.")
    rascunho = {"id": cid or camadas.novo_id(doc), "tipo": "html", "params": p,
                **({"render": atual["render"]} if atual and atual.get("render") else {})}
    with apoio.temp(cfg) as tmp:
        base_html = motor_html.pagina_base(cfg.pasta_fontes, cfg.pasta_marca)
        try:
            renderizada, _, antigo = compositor.garantir_render(pasta, base_html, rascunho, tmp, progresso)
        except motor_html.ErroCamada as e:
            raise ValueError(f"Camada {rascunho['id']}: {e}") from e
    render = renderizada["render"]
    camada = camadas.montar(doc, "html", ini, ini + render["duracao"], p, cid, z, mescla, opacidade, pedidos)
    camada = {**camada, "render": render}
    doc = camadas.salvar(doc, camada)
    gravar_camadas(pasta, doc, [antigo] if antigo else [])
    extra = {"duracao": render["duracao"], "fim": camada["fim"], "fps": render["fps"],
             **({"estatico_a_partir": render["estatico_a_partir"]} if render["estatico_a_partir"] is not None else {}),
             **_restaurados(pedidos, camada)}
    return _com_previa(cfg, pasta, doc, camada, progresso, _resposta(camada, atual is not None, [], extra))


def criar_grafico(cfg: Config, pasta: Pasta, progresso, params: dict, cid: str | None = None,
                  inicio: float | None = None, z: int | None = None, previa: bool = True, restaurar=()) -> dict:
    """grafico_animado: número, barras ou lista. Desenha (medido em Python), renderiza na hora e grava a camada."""
    pedidos = _restaurar("grafico", restaurar, grafico.PADROES, params, z=z)
    doc = camadas.ler(pasta)
    atual = _atual(doc, cid, "grafico")
    p = grafico.normalizar(params, atual["params"] if atual else None, pedidos)
    ini = inicio if inicio is not None else (atual or {}).get("inicio")
    if ini is None:
        raise ValueError("Gráfico novo precisa de inicio (segundo no vídeo montado); o fim é inicio + duracao.")
    avisos = (["posicao só vale no modo sobreposicao: no tela_cheia o gráfico fica no centro."]
              if p["modo"] == "tela_cheia" and "posicao" in params else [])
    avisos += (["transicao_fundo só vale no modo tela_cheia: na sobreposicao o painel já entra com o conteúdo."]
               if p["modo"] == "sobreposicao" and "transicao_fundo" in params else [])
    desenho = grafico.desenhar(p, cfg.pasta_fontes)
    rascunho = {"id": cid or camadas.novo_id(doc), "tipo": "grafico", "params": p, "desenho": desenho,
                **({"render": atual["render"]} if atual and atual.get("render") else {})}
    with apoio.temp(cfg) as tmp:
        base_html = motor_html.pagina_base(cfg.pasta_fontes, cfg.pasta_marca)
        try:
            renderizada, _, antigo = compositor.garantir_render(pasta, base_html, rascunho, tmp, progresso)
        except motor_html.ErroCamada as e:
            raise ValueError(f"Camada {rascunho['id']}: {e}") from e
    render = renderizada["render"]
    camada = camadas.montar(doc, "grafico", ini, ini + float(p["duracao"]), p, cid, z, "normal", None, pedidos)
    camada = {**camada, "desenho": desenho, "render": render}
    doc = camadas.salvar(doc, camada)
    gravar_camadas(pasta, doc, [antigo] if antigo else [])
    extra = {"fim": camada["fim"], "painel": desenho["painel"], **_restaurados(pedidos, camada)}
    resposta = _resposta(camada, atual is not None, avisos, extra)
    return _com_previa(cfg, pasta, doc, camada, progresso, resposta) if previa else resposta


def criar_midia(cfg: Config, pasta: Pasta, progresso, params: dict, cid: str | None = None,
                inicio: float | None = None, fim: float | None = None, z: int | None = None,
                mescla: str | None = None, opacidade: float | None = None, previa: bool = False,
                restaurar=()) -> dict:
    """camada_midia: grava a camada (o ffmpeg desenha no compor). Baixa o arquivo para medir e conferir o trecho."""
    pedidos = _restaurar("midia", restaurar, camada_midia.PADROES, params, z=z, mescla=mescla, opacidade=opacidade)
    doc = camadas.ler(pasta)
    atual = _atual(doc, cid, "midia")
    p = camada_midia.normalizar(params, atual["params"] if atual else None, pedidos)
    ini, fi = _tempos(atual, inicio, fim)
    mescla_final = mescla if mescla is not None else (atual or {}).get("mescla", "normal")
    if camada_midia.eh_marca(p) and mescla_final != "normal":
        raise ValueError("Arquivo de marca/ usa sempre mescla normal (regra da marca).")
    with apoio.temp(cfg) as tmp:
        progresso(f"conferindo {p['arquivo']}")
        local = baixar_midia(cfg, pasta, p, tmp)
        conferir_trecho(p, local, fi - ini)
        origem = camada_midia.tamanho_origem(local, camada_midia.eh_foto(p) or camada_midia.eh_marca(p))
    camada = camadas.montar(doc, "midia", ini, fi, p, cid, z, mescla, opacidade, pedidos)
    x, y, w, h = camada_midia.geometria(p, origem)
    camada = {**camada, "caixa": [x, y, x + w, y + h]}
    avisos = camada_midia.avisos(camada["id"], p, origem)
    doc = camadas.salvar(doc, camada)
    camadas.gravar(pasta, doc)
    extra = {"fim": camada["fim"], "caixa": camada["caixa"], **_restaurados(pedidos, camada)}
    resposta = _resposta(camada, atual is not None, avisos, extra)
    return _com_previa(cfg, pasta, doc, camada, progresso, resposta) if previa else resposta
