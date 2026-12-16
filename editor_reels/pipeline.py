"""O que cada ferramenta faz, do começo ao fim, sobre uma pasta de Reels.

Ordem: transcrever -> cortar -> aplicar_cor -> aplicar_efeitos -> tratar_audio ->
camadas (em _editor/camadas.json) -> compor -> legendar (com gancho, CTA e logo) -> fazer_capa -> exportar.
Cor, efeitos, áudio, camadas e capa são opcionais; cada etapa trabalha em cima da última
anterior que já rodou, e refazer uma etapa invalida as seguintes (o resultado avisa).

Cada etapa usa uma pasta temporária própria no container e apaga tudo no fim.
Os intermediários (montado.mp4, cor.mp4, efeitos.mp4, audio.mp4, compor.mp4, voz.m4a, legendado.mp4
e os renders camada-*.webm) ficam
em _editor/ no Drive, para a etapa seguinte poder rodar mesmo depois de o
servidor reiniciar, e saem de lá no exportar.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import time
from contextlib import contextmanager
from typing import Callable
from pathlib import Path

from . import camadas, cortes, exportar, fases, legenda, motor_html, textos, transcricao, video
from .config import CLIMAS, Config
from .fases import audio, capa, compor as compositor, cor, efeitos
from .pastas import SUB_EDITOR, ErroPasta, Pasta, videos_brutos
from .trabalhos import Progresso

ARQ_TRANSCRICAO = "transcricao.json"
ARQ_MONTAGEM = "montagem.json"
ARQ_ESTADO = "estado.json"
# Cada prévia é gravada como <nome>-vN.mp4: nome novo a cada versão, para o Drive
# não mostrar a versão antiga enquanto processa o vídeo novo.
PREVIA_CORTES = "previa-cortes"
PREVIA_COR = "previa-cor"
PREVIA_CAMADAS = "previa-camadas"
PREVIA_LEGENDA = "previa-legenda"
PREVIA_CAPA = "previa-capa-candidatos"  # folha de contato (.jpg)
PREVIA_DA_ETAPA = {"montagem": PREVIA_CORTES, "cor": PREVIA_COR, "compor": PREVIA_CAMADAS,
                   "legenda": PREVIA_LEGENDA}
FERRAMENTA_DA_ETAPA = {"montagem": "cortar", "cor": "aplicar_cor", "efeitos": "aplicar_efeitos",
                       "audio": "tratar_audio", "compor": "compor", "legenda": "legendar", "capa": "fazer_capa"}
INTERMEDIARIOS = ("montado.mp4", "cor.mp4", "efeitos.mp4", "audio.mp4", "compor.mp4", "voz.m4a",
                  "legendado.mp4")
CAPA = "capa.png"
CAPA_FRAME = "capa-frame.png"
FINAL = "01.mp4"
FINAL_SO_VOZ = "01-so-voz.mp4"


@contextmanager
def _temp(cfg: Config):
    cfg.pasta_trabalho.mkdir(parents=True, exist_ok=True)
    d = Path(tempfile.mkdtemp(dir=cfg.pasta_trabalho))
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _estado(pasta: Pasta) -> dict:
    return pasta.ler_json(ARQ_ESTADO) or {"etapas": {}}


def _previas(pasta: Pasta, base: str, ext: str = "mp4") -> list[tuple[str, int]]:
    """Prévias de um tipo na pasta, com o número da versão (0 = nome antigo, sem número)."""
    padrao = re.compile(rf"^{re.escape(base)}(?:-v(\d+))?\.{ext}$")
    achadas = ((a.nome, padrao.match(a.nome)) for a in pasta.listar())
    return [(nome, int(m.group(1) or 0)) for nome, m in achadas if m]


def _gravar_previa(pasta: Pasta, local: Path, base: str, ext: str = "mp4", mime: str = "video/mp4") -> str:
    """Grava a prévia com o próximo número de versão e manda as anteriores para a lixeira."""
    antigas = _previas(pasta, base, ext)
    versao = max((v for _, v in antigas), default=0) + 1
    link = pasta.gravar(local, f"{base}-v{versao}.{ext}", mime).link
    for nome, _ in antigas:
        pasta.apagar(nome)
    return link


def _apagar_previas(pasta: Pasta, base: str, ext: str = "mp4") -> list[str]:
    return [nome for nome, _ in _previas(pasta, base, ext) if pasta.apagar(nome)]


def _apagar_capa(pasta: Pasta) -> list[str]:
    """Capa, frame e folha de contato de um quadro que não vale mais vão para a lixeira."""
    apagados = [nome for nome in (CAPA, CAPA_FRAME) if pasta.apagar(nome)]
    return apagados + _apagar_previas(pasta, PREVIA_CAPA, "jpg")


def _registrar(pasta: Pasta, estado: dict, etapa: str, dados: dict) -> dict:
    """Registra a etapa, manda para a lixeira as prévias das etapas seguintes e
    devolve o aviso de quais etapas precisam ser refeitas (vazio se nenhuma)."""
    refazer = fases.invalidadas(estado, etapa)
    pasta.gravar_json(ARQ_ESTADO, fases.registrar(estado, etapa, dados))
    for depois in fases.ORDEM[fases.ORDEM.index(etapa) + 1:]:
        if depois in PREVIA_DA_ETAPA:
            _apagar_previas(pasta, PREVIA_DA_ETAPA[depois])
    if "capa" in refazer:
        _apagar_capa(pasta)
    if not refazer:
        return {}
    ferramentas = ", ".join(FERRAMENTA_DA_ETAPA[e] for e in refazer)
    return {"etapas_para_refazer": refazer,
            "avisos": [f"O que já tinha sido feito depois desta etapa não vale mais. Rode de novo: {ferramentas}."]}


# ------------------------------------------------------------------ transcrever


def transcrever(cfg: Config, pasta: Pasta, transcritor: transcricao.Transcritor, progresso: Progresso,
                forcar: bool = False) -> dict:
    brutos = videos_brutos(pasta)
    salvo = pasta.ler_json(ARQ_TRANSCRICAO) or {}
    if salvo.get("modelo") != transcritor.nome_modelo:
        salvo = {}
    arquivos = salvo.get("arquivos", {})
    feitos, reaproveitados = [], []
    with _temp(cfg) as tmp:
        for n, arq in enumerate(brutos, 1):
            atual = arquivos.get(arq.nome)
            if atual and atual.get("versao") == arq.versao and not forcar:
                reaproveitados.append(arq.nome)
                continue
            progresso(f"baixando {arq.nome} ({n}/{len(brutos)})")
            local = tmp / f"bruto-{n}{Path(arq.nome).suffix}"
            pasta.baixar(arq, local)
            progresso(f"transcrevendo {arq.nome} ({n}/{len(brutos)})")
            arquivos[arq.nome] = {"versao": arq.versao, **transcritor.transcrever(local)}
            local.unlink(missing_ok=True)
            feitos.append(arq.nome)
            # Grava a cada arquivo, para não perder o que já foi feito se cair.
            pasta.gravar_json(ARQ_TRANSCRICAO, {"modelo": transcritor.nome_modelo, "arquivos": arquivos})
    nomes = {a.nome for a in brutos}
    arquivos = {k: v for k, v in arquivos.items() if k in nomes}
    pasta.gravar_json(ARQ_TRANSCRICAO, {"modelo": transcritor.nome_modelo, "arquivos": arquivos})
    texto = "\n\n".join(transcricao.resumo_para_claude(a.nome, arquivos[a.nome]) for a in brutos)
    return {
        "arquivos": [a.nome for a in brutos],
        "transcritos_agora": feitos,
        "reaproveitados": reaproveitados,
        "transcricao": texto,
        "como_ler": "[início–fim] texto do trecho; embaixo, cada palavra@segundo. Use esses tempos em cortar.",
    }


# ------------------------------------------------------------------ cortar


def cortar(cfg: Config, pasta: Pasta, trechos: list[cortes.Trecho], opcoes: cortes.Opcoes,
           enquadramento: str, progresso: Progresso) -> dict:
    if not trechos:
        raise ValueError("Mande pelo menos um trecho.")
    brutos = {a.nome: a for a in videos_brutos(pasta)}
    faltando = sorted({t.arquivo for t in trechos} - brutos.keys())
    if faltando:
        raise ValueError(f"Não achei em bruto/: {', '.join(faltando)}. Arquivos: {', '.join(sorted(brutos))}")
    trans = (pasta.ler_json(ARQ_TRANSCRICAO) or {}).get("arquivos", {})
    if (opcoes.remover_silencios or opcoes.remover_vicios) and not all(t.arquivo in trans for t in trechos):
        raise ValueError("Rode transcrever antes: tirar silêncio e vícios depende do tempo das palavras.")
    palavras = {nome: d.get("palavras", []) for nome, d in trans.items()}

    clipes, palavras_saida = cortes.planejar(trechos, palavras, opcoes)
    clipes_antes = (pasta.ler_json(ARQ_MONTAGEM) or {}).get("clipes")
    with _temp(cfg) as tmp:
        locais: dict[str, Path] = {}
        usados = sorted({c.arquivo for c in clipes})
        for n, nome in enumerate(usados, 1):
            progresso(f"baixando {nome} ({n}/{len(usados)})")
            locais[nome] = tmp / f"bruto-{n}{Path(nome).suffix}"
            pasta.baixar(brutos[nome], locais[nome])
        progresso(f"montando {len(clipes)} cortes em 9:16")
        montado = tmp / "montado.mp4"
        duracao = cortes.montar(clipes, locais, montado, enquadramento)
        for p in locais.values():
            p.unlink(missing_ok=True)
        progresso("gerando a prévia")
        previa = tmp / f"{PREVIA_CORTES}.mp4"
        video.gerar_previa(montado, previa)
        progresso("salvando no Drive")
        pasta.gravar(montado, "montado.mp4", "video/mp4", sub=SUB_EDITOR)
        texto_falas = cortes.falas(palavras_saida)
        pasta.gravar_json(ARQ_MONTAGEM, {
            "duracao": round(duracao, 3),
            "clipes": [c.__dict__ for c in clipes],
            "palavras": palavras_saida,
            "falas": texto_falas,
            "trechos": [t.__dict__ for t in trechos],
            "opcoes": opcoes.__dict__,
            "enquadramento": enquadramento,
        })
        link = _gravar_previa(pasta, previa, PREVIA_CORTES)
    extra = _registrar(pasta, _estado(pasta), "montagem", {
        "arquivo": "montado.mp4", "duracao": round(duracao, 3), "em": time.time()})
    extra = {**extra, **_camadas_para_revisar(pasta, clipes_antes, [c.__dict__ for c in clipes], duracao,
                                              extra.pop("avisos", []))}
    return {
        "previa": link,
        "duracao_s": round(duracao, 1),
        "cortes": len(clipes),
        "texto_montado": " ".join(w["p"] for w in palavras_saida),
        "falas_montadas": texto_falas,
        "como_ler_falas": "Tempos no vídeo montado: [início–fim] texto da fala; embaixo, cada palavra@segundo. "
                          "Use para marcar gancho, CTA e ênfases.",
        **extra,
        "proximo_passo": "Mostre a prévia ao Kali e espere o ok antes de aplicar_cor.",
    }


def _camadas_para_revisar(pasta: Pasta, antes: list[dict] | None, depois: list[dict], duracao: float,
                          avisos: list[str]) -> dict:
    """Depois de um cortar novo, as camadas que podem ter saído do lugar (nenhuma é apagada)."""
    ids = camadas.para_revisar(camadas.ler(pasta)["camadas"], antes, depois, duracao)
    if ids:
        avisos = [*avisos, f"Os tempos mudaram: confira as camadas {', '.join(ids)} (listar_camadas) e edite "
                           "pelo id as que saíram do lugar. Nenhuma foi apagada."]
    return {**({"camadas_para_revisar": ids} if ids else {}), **({"avisos": avisos} if avisos else {})}


# ------------------------------------------------------------------ cor


def aplicar_cor(cfg: Config, pasta: Pasta, progresso: Progresso, intensidade_lut: float = 1.0) -> dict:
    estado = _estado(pasta)
    origem_etapa = fases.ultima(estado, ate="cor")
    montagem = pasta.ler_json(ARQ_MONTAGEM)
    if origem_etapa is None or montagem is None:
        raise ValueError("Rode cortar antes de aplicar_cor.")
    with _temp(cfg) as tmp:
        progresso("baixando o vídeo montado")
        origem = tmp / "origem.mp4"
        if not pasta.baixar_nome(estado["etapas"][origem_etapa]["arquivo"], origem, sub=SUB_EDITOR):
            raise ValueError("Não achei o vídeo montado em _editor/. Rode cortar de novo.")
        progresso("igualando os takes e aplicando o LUT")
        saida = tmp / "cor.mp4"
        info = cor.aplicar(origem, saida, montagem["clipes"], cfg.cor_lut, intensidade_lut, tmp)
        origem.unlink(missing_ok=True)
        progresso("gerando a prévia")
        previa = tmp / f"{PREVIA_COR}.mp4"
        video.gerar_previa(saida, previa)
        progresso("salvando no Drive")
        pasta.gravar(saida, "cor.mp4", "video/mp4", sub=SUB_EDITOR)
        link = _gravar_previa(pasta, previa, PREVIA_COR)
    extra = _registrar(pasta, estado, "cor", {
        "arquivo": "cor.mp4", "intensidade_lut": intensidade_lut, "ajustes": info["ajustes"], "em": time.time()})
    return {
        "previa": link,
        **info,
        **extra,
        "proximo_passo": "Mostre a prévia ao Kali e espere o ok. Depois: aplicar_efeitos (zoom e B-roll, "
                          "opcional, sem prévia) ou direto tratar_audio.",
    }


# ------------------------------------------------------------------ efeitos (zoom e B-roll)


def _correcao_broll(cfg: Config, estado: dict, origem: Path, tmp: Path) -> efeitos.Correcao | None:
    """Se a cor rodou, o B-roll usa o mesmo LUT na mesma intensidade e o alvo de luma do vídeo corrigido."""
    etapa_cor = estado.get("etapas", {}).get("cor")
    if not etapa_cor:
        return None
    lut = tmp / "lut-broll.cube"
    cor.misturar_cube(cfg.cor_lut, float(etapa_cor.get("intensidade_lut", 1.0)), lut)
    return efeitos.Correcao(alvo_luma=efeitos.alvo_luma(origem), lut_misturado=lut)


def aplicar_efeitos(cfg: Config, pasta: Pasta, progresso: Progresso, zooms: list[efeitos.Zoom],
                    coberturas: list[efeitos.Cobertura]) -> dict:
    estado = _estado(pasta)
    origem_etapa = fases.ultima(estado, ate="efeitos")
    if origem_etapa is None:
        raise ValueError("Rode cortar antes de aplicar_efeitos.")
    em_broll = {a.nome: a for a in pasta.listar(efeitos.SUB_BROLL)} if coberturas else {}
    with _temp(cfg) as tmp:
        progresso(f"baixando o vídeo da etapa {origem_etapa}")
        origem = tmp / "origem.mp4"
        if not pasta.baixar_nome(estado["etapas"][origem_etapa]["arquivo"], origem, sub=SUB_EDITOR):
            raise ValueError(f"Não achei o vídeo da etapa {origem_etapa} em _editor/. Rode a etapa de novo.")
        avisos = efeitos.validar(zooms, coberturas, video.sondar(origem).duracao, list(em_broll))
        locais: dict[str, Path] = {}
        for n, nome in enumerate(sorted({c.arquivo for c in coberturas}), 1):
            progresso(f"baixando {nome} de broll/")
            locais[nome] = tmp / f"broll-{n}{Path(nome).suffix.lower()}"
            pasta.baixar(em_broll[nome], locais[nome])
        for c in coberturas:
            efeitos.validar_trecho_do_arquivo(c, locais[c.arquivo])
        correcao = _correcao_broll(cfg, estado, origem, tmp) if coberturas else None
        progresso(f"aplicando {len(zooms)} zoom(s) e {len(coberturas)} cobertura(s)")
        saida = tmp / "efeitos.mp4"
        info = efeitos.aplicar(origem, saida, zooms, coberturas, locais, correcao, tmp)
        progresso("salvando no Drive")
        pasta.gravar(saida, "efeitos.mp4", "video/mp4", sub=SUB_EDITOR)
    extra = _registrar(pasta, estado, "efeitos", {
        "arquivo": "efeitos.mp4", "zooms": [z.__dict__ for z in zooms],
        "coberturas": [c.__dict__ for c in coberturas], "em": time.time()})
    avisos += extra.pop("avisos", [])
    return {
        **info,
        **extra,
        **({"avisos": avisos} if avisos else {}),
        "proximo_passo": "Siga para tratar_audio (ou legendar). Os efeitos aparecem na prévia da legenda.",
    }


# ------------------------------------------------------------------ áudio


def _baixar_trilha(abrir_trilhas: Callable[[], Pasta] | None, clima: str, musica: str | None,
                   tmp: Path) -> tuple[Path | None, str | None, str | None]:
    """Baixa a música escolhida da pasta Trilhas/<clima>: (arquivo local, nome no Drive, aviso).
    Sem pasta ou sem música: (None, None, aviso)."""
    if abrir_trilhas is None:
        return None, None, "A pasta Trilhas não está configurada (TRILHAS_PASTA_ID). Segui só com a voz."
    try:
        trilhas = abrir_trilhas()
    except ErroPasta as e:
        return None, None, f"Não consegui abrir a pasta Trilhas ({e}). Segui só com a voz."
    arquivos = []
    for nome_sub in dict.fromkeys((clima, clima.capitalize(), clima.upper())):
        arquivos = trilhas.listar(nome_sub)
        if arquivos:
            break
    escolhida = audio.escolher([a.nome for a in arquivos], musica)
    if escolhida is None:
        return None, None, f"Não há música na subpasta {clima!r} da pasta Trilhas. Segui só com a voz."
    # Nome local fixo: o nome do Drive pode ter barra ou colidir com voz.wav; ele só aparece no resultado.
    local = tmp / f"trilha-escolhida{Path(escolhida).suffix.lower()}"
    trilhas.baixar(next(a for a in arquivos if a.nome == escolhida), local)
    return local, escolhida, None


def tratar_audio(cfg: Config, pasta: Pasta, progresso: Progresso, abrir_trilhas: Callable[[], Pasta] | None = None,
                 clima: str | None = None, musica: str | None = None, volume_trilha_db: float = -18.0,
                 so_voz: bool = False) -> dict:
    if clima and clima not in CLIMAS:
        raise ValueError(f"Clima {clima!r} não existe. Use um destes: {', '.join(CLIMAS)}.")
    estado = _estado(pasta)
    origem_etapa = fases.ultima(estado, ate="audio")
    if origem_etapa is None:
        raise ValueError("Rode cortar antes de tratar_audio.")
    if musica and not clima:
        raise ValueError(f"Informe o clima da música ({', '.join(CLIMAS)}).")
    avisos = []
    with _temp(cfg) as tmp:
        progresso(f"baixando o vídeo da etapa {origem_etapa}")
        origem = tmp / "origem.mp4"
        if not pasta.baixar_nome(estado["etapas"][origem_etapa]["arquivo"], origem, sub=SUB_EDITOR):
            raise ValueError(f"Não achei o vídeo da etapa {origem_etapa} em _editor/. Rode a etapa de novo.")
        trilha, nome_trilha = None, None
        if clima:
            progresso(f"buscando trilha {clima}")
            trilha, nome_trilha, aviso = _baixar_trilha(abrir_trilhas, clima, musica, tmp)
            avisos += [aviso] if aviso else []
        progresso("limpando a voz, nivelando o volume" + (" e mixando a trilha" if trilha else ""))
        saida = tmp / "audio.mp4"
        info = {**audio.tratar(origem, saida, tmp, trilha, volume_trilha_db), "trilha": nome_trilha}
        progresso("salvando no Drive")
        pasta.gravar(saida, "audio.mp4", "video/mp4", sub=SUB_EDITOR)
        if so_voz:
            voz = tmp / "voz.m4a"
            video.rodar(["-i", str(tmp / "voz.wav"), "-c:a", "aac", "-b:a", "192k", str(voz)])
            pasta.gravar(voz, "voz.m4a", "audio/mp4", sub=SUB_EDITOR)
    extra = _registrar(pasta, estado, "audio", {
        "arquivo": "audio.mp4", "clima": clima if trilha else None, "trilha": info["trilha"],
        "so_voz": so_voz, "voz": "voz.m4a" if so_voz else None, "em": time.time()})
    avisos += extra.pop("avisos", [])
    return {
        **info,
        "clima": clima if trilha else None,
        "so_voz": so_voz,
        **extra,
        **({"avisos": avisos} if avisos else {}),
        "proximo_passo": "Siga direto para legendar (o áudio não tem prévia).",
    }


# ------------------------------------------------------------------ camadas e compor


def listar_camadas(pasta: Pasta) -> dict:
    lista = camadas.listar(camadas.ler(pasta))
    return {"camadas": lista,
            "proximo_passo": "Crie ou edite camadas pelo id; depois rode compor para ver a prévia." if lista else
                             "Ainda não há camadas nesta pasta."}


def remover_camada(pasta: Pasta, cid: str) -> dict:
    doc, removida = camadas.remover(camadas.ler(pasta), cid)
    camadas.gravar(pasta, doc)
    arquivo = (removida.get("render") or {}).get("arquivo")
    if arquivo:
        pasta.apagar(arquivo, sub=SUB_EDITOR)
    return {"removida": cid, "camadas": camadas.listar(doc),
            "proximo_passo": "Rode compor para atualizar a prévia (a camada removida sai só quando o compor rodar)."}


def _renders_das_camadas(cfg: Config, pasta: Pasta, doc: dict, duracao: float, tmp: Path,
                         progresso: Progresso) -> tuple[dict, list[compositor.Entrada], list[str], list[str]]:
    """Renders de todas as camadas que caem dentro do vídeo (com cache). Devolve o documento com os
    renders atualizados, as entradas do compositor, os avisos e os renders antigos a apagar."""
    base_html = motor_html.pagina_base(cfg.pasta_fontes, cfg.pasta_marca)
    entradas, avisos, antigos, por_id = [], [], [], {}
    limite = time.monotonic() + compositor.RENDER_TOTAL_S

    def doc_atual() -> dict:
        return {**doc, "camadas": [por_id.get(c["id"], c) for c in doc["camadas"]]}

    for camada in camadas.ordenadas(doc["camadas"]):
        if camada["inicio"] >= duracao - 1e-3:
            avisos.append(f"A camada {camada['id']} começa em {camada['inicio']:.2f} s, depois do fim do vídeo "
                          f"({duracao:.2f} s): ficou de fora.")
            continue
        try:
            restante = limite - time.monotonic()
            if restante <= 0:
                raise motor_html.ErroCamada(f"os renders do compor passaram de {compositor.RENDER_TOTAL_S:.0f} s "
                                            "no total; as camadas já prontas ficaram em cache, rode compor de novo.")
            camada_nova, entrada, antigo = compositor.garantir_render(pasta, base_html, camada, tmp, progresso,
                                                                      restante)
        except Exception as e:
            # Guarda o cache das camadas que já renderizaram antes de devolver o erro, seja qual for.
            _gravar_camadas(pasta, doc_atual(), antigos)
            if isinstance(e, motor_html.ErroCamada):
                raise ValueError(f"Camada {camada['id']}: {e}") from e
            raise
        por_id[camada["id"]] = camada_nova
        entradas.append(entrada)
        antigos += [antigo] if antigo else []
        avisos += _avisos_de_tempo(camada_nova, entrada, duracao)
    return doc_atual(), entradas, avisos, antigos


def _gravar_camadas(pasta: Pasta, doc: dict, antigos: list[str]) -> None:
    """Grava o camadas.json e só depois manda os renders antigos para a lixeira (o documento nunca aponta
    para arquivo apagado)."""
    camadas.gravar(pasta, doc)
    for nome in antigos:
        pasta.apagar(nome, sub=SUB_EDITOR)


def _avisos_de_tempo(camada: dict, entrada: compositor.Entrada, duracao: float) -> list[str]:
    avisos = []
    fim = min(camada["fim"], duracao)
    if camada["fim"] > duracao + 1e-3:
        avisos.append(f"A camada {camada['id']} vai até {camada['fim']:.2f} s, mas o vídeo acaba em "
                      f"{duracao:.2f} s: foi cortada no fim.")
    if not entrada.estatico and camada["inicio"] + entrada.duracao_arquivo < fim - 0.05:
        some = camada["inicio"] + entrada.duracao_arquivo
        avisos.append(f"A animação da camada {camada['id']} acaba em {some:.2f} s, antes do fim dela "
                      f"({fim:.2f} s): ela some nesse ponto. Use estaticoAPartir para segurar o último quadro.")
    return avisos


def compor(cfg: Config, pasta: Pasta, progresso: Progresso, grao: int = 0) -> dict:
    if not 0 <= grao <= compositor.GRAO_MAX:
        raise ValueError(f"grao vai de 0 a {compositor.GRAO_MAX}.")
    estado = _estado(pasta)
    origem_etapa = fases.ultima(estado, ate="compor")
    if origem_etapa is None:
        raise ValueError("Rode cortar antes de compor.")
    doc = camadas.ler(pasta)
    if not doc["camadas"] and not grao:
        raise ValueError("Não há camadas nesta pasta. Crie uma camada (ou use grao) antes de compor.")
    compositor.validar_mesclas(doc["camadas"])  # antes de renderizar qualquer coisa
    with _temp(cfg) as tmp:
        progresso(f"baixando o vídeo da etapa {origem_etapa}")
        origem = tmp / "origem.mp4"
        if not pasta.baixar_nome(estado["etapas"][origem_etapa]["arquivo"], origem, sub=SUB_EDITOR):
            raise ValueError(f"Não achei o vídeo da etapa {origem_etapa} em _editor/. Rode a etapa de novo.")
        doc, entradas, avisos, antigos = _renders_das_camadas(cfg, pasta, doc, video.sondar(origem).duracao, tmp,
                                                              progresso)
        _gravar_camadas(pasta, doc, antigos)  # o cache vale mesmo se a composição falhar depois
        progresso(f"compondo {len(entradas)} camada(s)" + (f" com grão {grao}" if grao else ""))
        saida = tmp / "compor.mp4"
        compositor.compor(origem, saida, entradas, grao)
        progresso("gerando a prévia")
        previa = tmp / f"{PREVIA_CAMADAS}.mp4"
        video.gerar_previa(saida, previa)
        progresso("salvando no Drive")
        pasta.gravar(saida, "compor.mp4", "video/mp4", sub=SUB_EDITOR)
        link = _gravar_previa(pasta, previa, PREVIA_CAMADAS)
    aplicadas = [e.camada["id"] for e in entradas]
    extra = _registrar(pasta, estado, "compor", {
        "arquivo": "compor.mp4", "origem": origem_etapa, "camadas": aplicadas, "grao": grao,
        "assinatura": camadas.assinatura(doc), "em": time.time()})
    avisos += extra.pop("avisos", [])
    return {
        "previa": link,
        "base": origem_etapa,
        "camadas_aplicadas": [camadas.resumo(e.camada) for e in entradas],
        "ajustes": [a for e in entradas for a in e.camada.get("params", {}).get("ajustes", [])],
        **({"grao": grao} if grao else {}),
        **extra,
        **({"avisos": avisos} if avisos else {}),
        "proximo_passo": "Mostre a prévia ao Kali. Depois, legendar (a legenda vai por cima das camadas).",
    }


def _avisos_camadas(pasta: Pasta, estado: dict) -> list[str]:
    """Camadas que não vão estar no vídeo: o compor não rodou, ou rodou antes da última mudança nelas."""
    doc = camadas.ler(pasta)
    etapa = estado.get("etapas", {}).get("compor")
    if etapa is None:
        return ["Há camadas em _editor/camadas.json, mas o compor não rodou: o vídeo sai sem elas. "
                "Rode compor antes."] if doc["camadas"] else []
    if etapa.get("assinatura") != camadas.assinatura(doc):
        return ["As camadas mudaram depois do último compor (camada criada, editada ou removida): o vídeo sai "
                "com as camadas antigas. Rode compor de novo antes."]
    return []


# ------------------------------------------------------------------ legendar


def legendar(cfg: Config, pasta: Pasta, progresso: Progresso, correcoes: list[dict] | None = None,
             posicao: str = "base", maiusculas: bool | None = None, destacar_palavra: bool | None = None,
             estilo: str | None = None, gancho: textos.Gancho | None = None, cta: textos.Cta | None = None,
             logo: bool = False, margem_inferior: int | None = None) -> dict:
    legenda.validar_margem(posicao, margem_inferior)
    estado = _estado(pasta)
    origem_etapa = fases.ultima(estado, ate="legenda")
    montagem = pasta.ler_json(ARQ_MONTAGEM)
    if origem_etapa is None or montagem is None:
        raise ValueError("Rode cortar antes de legendar.")
    palavras = legenda.aplicar_correcoes(montagem["palavras"], correcoes or [])
    if not palavras:
        raise ValueError("O vídeo montado não tem fala para legendar.")
    lista = legenda.frases(palavras, legenda.limites(cfg.legenda, estilo))
    with _temp(cfg) as tmp:
        progresso("baixando o vídeo montado")
        origem = tmp / "origem.mp4"
        if not pasta.baixar_nome(estado["etapas"][origem_etapa]["arquivo"], origem, sub=SUB_EDITOR):
            raise ValueError("Não achei o vídeo montado em _editor/. Rode cortar de novo.")
        duracao = video.sondar(origem).duracao
        jan = textos.janelas(gancho, cta, duracao)
        if logo and "cta" not in jan:
            raise ValueError("A logo entra junto com o CTA: mande cta com logo=True.")
        arq_logo = textos.arquivo_logo(cfg.pasta_marca) if logo else None
        texto_ass = legenda.gerar_ass(lista, cfg.legenda, posicao, maiusculas, destacar_palavra, estilo,
                                      margem_inferior)
        ass = tmp / "legenda.ass"
        ass.write_text(textos.mesclar(texto_ass, posicao, gancho, cta, duracao, margem_inferior), "utf-8")
        srt = tmp / "legenda.srt"
        srt.write_text(legenda.gerar_srt(lista), "utf-8")
        progresso(f"queimando {len(lista)} frases de legenda")
        saida = tmp / "legendado.mp4"
        filtro_logo = None
        if arq_logo is not None:
            inicio = jan["cta"][0]
            filtro_logo = (textos.entrada_logo(arq_logo, inicio, duracao), textos.filtro_logo("sub", "1:v", inicio, "v"))
        legenda.queimar(origem, ass, saida, cfg.pasta_fontes, filtro_logo)
        progresso("gerando a prévia")
        previa = tmp / f"{PREVIA_LEGENDA}.mp4"
        video.gerar_previa(saida, previa)
        progresso("salvando no Drive")
        pasta.gravar(saida, "legendado.mp4", "video/mp4", sub=SUB_EDITOR)
        pasta.gravar(ass, "legenda.ass", "text/plain", sub=SUB_EDITOR)
        pasta.gravar(srt, "legenda.srt", "application/x-subrip", sub=SUB_EDITOR)
        link = _gravar_previa(pasta, previa, PREVIA_LEGENDA)
    _registrar(pasta, estado, "legenda", {
        "arquivo": "legendado.mp4", "frases": len(lista), "correcoes": correcoes or [], "estilo": estilo,
        "gancho": gancho.__dict__ if gancho else None, "cta": cta.__dict__ if cta else None, "logo": logo,
        "margem_inferior": margem_inferior, "em": time.time()})
    textos_no_video = {nome: {"inicio": round(a, 2), "fim": round(b, 2)} for nome, (a, b) in jan.items()}
    avisos_camadas = _avisos_camadas(pasta, estado)
    return {
        "previa": link,
        **({"avisos": avisos_camadas} if avisos_camadas else {}),
        **({"estilo": estilo} if estilo else {}),
        **({"textos": textos_no_video} if textos_no_video else {}),
        "frases": [f"[{f['i']:.1f}] " + " ".join(w["p"] for w in f["palavras"]) for f in lista],
        "proximo_passo": "Rode fazer_capa e mostre ao Kali a prévia da legenda e a capa juntas (uma parada só). "
                         "Erro de palavra se corrige com correcoes, sem recortar.",
    }


# ------------------------------------------------------------------ capa


def _logo_da_capa(cfg: Config, logo: bool) -> tuple[Path | None, str | None]:
    if not logo:
        return None, None
    try:
        return textos.arquivo_logo(cfg.pasta_marca), None
    except ValueError as e:
        return None, f"{e} A capa saiu sem logo."


def fazer_capa(cfg: Config, pasta: Pasta, progresso: Progresso, momento: float | None = None,
               titulo: str | None = None, destaque: str | None = None, logo: bool = True) -> dict:
    estado = _estado(pasta)
    # A imagem sem legenda: a do compor (com as camadas), se ele rodou; senão efeitos, cor ou montagem.
    origem_etapa = "compor" if "compor" in estado.get("etapas", {}) else fases.ultima(estado, ate="audio")
    if origem_etapa is None:
        raise ValueError("Rode cortar antes de fazer_capa.")
    if titulo is not None:
        capa.validar_titulo(titulo, destaque)
    elif destaque:
        raise ValueError("destaque é uma palavra do titulo: mande o titulo junto.")
    arq_logo, aviso = _logo_da_capa(cfg, logo and titulo is not None)
    with _temp(cfg) as tmp:
        progresso(f"baixando o vídeo da etapa {origem_etapa}")
        origem = tmp / "origem.mp4"
        if not pasta.baixar_nome(estado["etapas"][origem_etapa]["arquivo"], origem, sub=SUB_EDITOR):
            raise ValueError(f"Não achei o vídeo da etapa {origem_etapa} em _editor/. Rode a etapa de novo.")
        duracao = video.sondar(origem).duracao
        # Depois do último quadro não há imagem. Tolerância de 1 ms: a duração do ffprobe vem arredondada
        # (100 quadros = 3.333333 s) e o último quadro real (3.3 s) não pode ser recusado.
        ultimo = max(0.0, duracao - 1 / video.FPS)
        if momento is not None and not 0 <= momento <= ultimo + 1e-3:
            limite = int((ultimo + 1e-3) * 100) / 100  # para baixo: a mensagem nunca propõe valor recusado
            raise ValueError(f"momento {momento:.2f} s fora do vídeo: use de 0 a {limite:.2f} s.")
        progresso("procurando os frames mais nítidos")
        lista = capa.candidatos(origem, duracao)
        if not lista and momento is None:
            raise ValueError("Não consegui ler frames do vídeo para a capa.")
        escolhido = momento if momento is not None else max(lista, key=lambda c: c.nitidez).segundo
        folha = tmp / "folha.jpg"
        capa.folha_de_contato(origem, lista, folha, cfg.pasta_fontes, tmp)
        quadro = capa.extrair_quadro(origem, escolhido, tmp / CAPA_FRAME)
        info = {}
        if titulo is not None:
            progresso("desenhando a capa")
            info = capa.desenhar(quadro, titulo, destaque, arq_logo, cfg.pasta_fontes, tmp / CAPA)
        progresso("salvando no Drive")
        link_folha = _gravar_previa(pasta, folha, PREVIA_CAPA, "jpg", "image/jpeg")
        link_frame = pasta.gravar(quadro, CAPA_FRAME, "image/png").link
        link_capa = pasta.gravar(tmp / CAPA, CAPA, "image/png").link if titulo is not None else None
    if titulo is None:
        pasta.apagar(CAPA)  # uma capa com título de outro frame não vale mais
    estado = _estado(pasta)
    pasta.gravar_json(ARQ_ESTADO, {**estado, "capa": {
        "momento": round(escolhido, 2), "origem": origem_etapa, "titulo": titulo, "destaque": destaque,
        "logo": arq_logo is not None, "em": time.time()}})
    return {
        "candidatos": [{"n": k + 1, "segundo": c.segundo, "nitidez": c.nitidez} for k, c in enumerate(lista)],
        "folha_de_contato": link_folha,
        "momento": round(escolhido, 2),
        "frame": link_frame,
        **({"capa": link_capa, **info} if link_capa else {}),
        **({"avisos": [aviso]} if aviso else {}),
        "proximo_passo": "Mostre ao Kali a prévia da legenda e a capa juntas (uma parada só). Para outro frame, "
                         "rode de novo com momento (veja a folha de contato). capa-frame.png é o frame limpo, "
                         "para montar outras versões no canvas de design. Com o ok, exportar.",
    }


# ------------------------------------------------------------------ exportar


def exportar_final(cfg: Config, pasta: Pasta, progresso: Progresso, limpar: bool = True) -> dict:
    estado = _estado(pasta)
    etapa = fases.ultima(estado)
    if etapa is None:
        raise ValueError("Rode cortar antes de exportar.")
    with _temp(cfg) as tmp:
        progresso(f"baixando o vídeo da etapa {etapa}")
        origem = tmp / "origem.mp4"
        if not pasta.baixar_nome(estado["etapas"][etapa]["arquivo"], origem, sub=SUB_EDITOR):
            raise ValueError("Não achei o vídeo da última etapa em _editor/.")
        progresso("exportando em H.264 1080x1920")
        final = tmp / FINAL
        info = exportar.exportar(origem, final, cfg.limite_mb)
        progresso("salvando 01.mp4 no Drive")
        link = pasta.gravar(final, FINAL, "video/mp4").link
        so_voz = _exportar_so_voz(cfg, pasta, estado, final, tmp, progresso)
    limpos = []
    # Um 01-so-voz.mp4 de uma exportação anterior não corresponde mais ao 01.mp4 novo.
    if not so_voz and pasta.apagar(FINAL_SO_VOZ):
        limpos.append(FINAL_SO_VOZ)
    avisos = [] if etapa == "legenda" else ["Exportado sem legenda, porque legendar não rodou."]
    avisos += [f"{a} Depois legendar e exportar de novo." for a in _avisos_camadas(pasta, estado)]
    # A capa usa os intermediários: com ela pedida e ainda por refazer, a limpeza espera.
    capa_pendente = bool(estado.get("capa")) and not fases.capa_valida(estado)
    if limpar and capa_pendente:
        avisos.append("Não limpei as prévias e os intermediários: a capa ficou para refazer depois de uma etapa "
                      "refeita. Rode fazer_capa e depois exportar de novo.")
    elif limpar:
        progresso("limpando prévias e intermediários")
        for base in PREVIA_DA_ETAPA.values():
            limpos += _apagar_previas(pasta, base)
        limpos += _apagar_previas(pasta, PREVIA_CAPA, "jpg")
        for nome in (*INTERMEDIARIOS, *camadas.arquivos_de_render(pasta)):
            if pasta.apagar(nome, sub=SUB_EDITOR):
                limpos.append(f"{SUB_EDITOR}/{nome}")
        pasta.gravar_json(ARQ_ESTADO, {**estado, "etapas": {}, "exportado": time.time()})
    aviso = " ".join(avisos) or None
    capa_ok = fases.capa_valida(estado) and any(a.nome == CAPA for a in pasta.listar())
    return {"arquivo": FINAL, "link": link, "etapa_usada": etapa, **info, **so_voz,
            **({"capa": CAPA} if capa_ok else {}), "limpos": limpos, "aviso": aviso,
            "proximo_passo": "O 01.mp4 está na pasta do Reels. A aprovação segue pela skill aprovar-neogen."}


def _exportar_so_voz(cfg: Config, pasta: Pasta, estado: dict, final: Path, tmp: Path, progresso: Progresso) -> dict:
    """Se tratar_audio pediu so_voz, grava 01-so-voz.mp4: o mesmo vídeo final, só com a voz."""
    etapa_audio = estado.get("etapas", {}).get("audio") or {}
    if not etapa_audio.get("so_voz"):
        return {}
    progresso("gerando a versão só com a voz")
    voz = tmp / "voz.m4a"
    if not pasta.baixar_nome(etapa_audio.get("voz") or "voz.m4a", voz, sub=SUB_EDITOR):
        raise ValueError("Não achei a voz tratada em _editor/. Rode tratar_audio de novo com so_voz.")
    destino = tmp / FINAL_SO_VOZ
    audio.so_voz(final, voz, destino)
    tamanho = video.sondar(destino).tamanho
    if tamanho > cfg.limite_mb * 1024 * 1024:
        raise video.ErroVideo(f"A versão só com a voz ficou com {tamanho / 1048576:.1f} MB, acima do limite.")
    link = pasta.gravar(destino, FINAL_SO_VOZ, "video/mp4").link
    return {"arquivo_so_voz": FINAL_SO_VOZ, "link_so_voz": link}
