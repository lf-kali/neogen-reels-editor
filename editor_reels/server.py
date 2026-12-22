"""Servidor MCP remoto (Streamable HTTP) do editor de Reels da NeoGen.

Quem decide o que cortar é o Claude no app, lendo a transcrição. O servidor
só executa. Toda ferramenta pesada inicia um trabalho em segundo plano e
espera até `esperar_segundos` por ele; se não terminar, devolve o id para
acompanhar com `status`.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Annotated, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware
from pydantic import BaseModel, Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import (__version__, area, auth, camada_html, camada_logo, camada_midia, camada_texto, camadas, cortes,
               ferramentas_camadas, grafico, legenda, pastas, pipeline, textos, trava)
from .config import CLIMAS, Config, carregar
from .fases import audio, efeitos
from .trabalhos import Gerente
from .transcricao import Transcritor

# O enum de clima no schema do MCP e a descrição de tratar_audio saem de config.CLIMAS.
Clima = Literal[tuple(CLIMAS)]

DESCRICAO_TRATAR_AUDIO = (
    "Limpa o ruído da voz e nivela o volume para Reels (-14 LUFS). Com clima, põe uma\n"
    "trilha da pasta Trilhas/<clima> do Drive (sorteada, ou a de nome musica), que abaixa\n"
    "sozinha quando alguém fala. Climas:\n"
    + "".join(f"- {nome}: {uso}\n" for nome, uso in CLIMAS.items())
    + "Se a subpasta do clima não existir ou estiver vazia, segue só com a voz e avisa no resultado.\n"
    "volume_trilha_db é o volume da trilha (padrão -18 dB), só no modo_trilha abaixar.\n"
    "modo_trilha='constante' (padrão dos vídeos de motion): a trilha não abaixa na fala; a dinâmica\n"
    "dela é achatada e ela fica no meio entre o pico e o mínimo do trecho usado, mas nunca a\n"
    "menos de 10 dB abaixo da voz, que vai para voz_lufs (padrão -15). Nesse modo\n"
    "volume_trilha_db é ignorado; inicio_trilha (s) escolhe de onde a música começa. O\n"
    "resultado traz trilha_meio_lufs, trilha_alvo_lufs, trilha_limitada (true quando o meio\n"
    "passava do limite), saida_integrado_lufs e saida_pico_dbfs.\n"
    "so_voz=True faz o exportar gravar também 01-so-voz.mp4, sem trilha. Sem prévia.\n"
    "Se a voz estiver abaixo de -70 LUFS (vídeo mudo ou quase), ela só passa pela limpeza e o\n"
    "volume não é nivelado, para não amplificar ruído; a trilha entra igual e o resultado vem\n"
    "com volume_voz_antes_lufs nulo."
)

log = logging.getLogger("editor_reels")

# Incidente de 14/12/2026: o abrir (Drive, síncrono) rodava no loop de eventos; com o Drive lento o
# uvicorn parou e o Cloud Run passou a responder 429 a tudo. Agora:
# - o abrir roda num pool próprio e pequeno; quando todas as vagas estão ocupadas (Drive travado),
#   o pedido é recusado na hora em vez de entrar numa fila sem fim;
# - a espera pelos trabalhos não usa thread: consulta o estado (em memória) algumas vezes por segundo,
#   então status e /saude nunca dependem de uma thread livre.
THREADS_ABRIR = 8
ESPERA_MAX = 240.0  # teto de esperar_segundos
LIMITE_ABRIR = 20.0  # tempo mínimo que um pedido dá ao Drive para abrir a pasta, mesmo com esperar_segundos menor
INTERVALO_ESPERA = 0.25  # de quanto em quanto tempo a espera olha o estado do trabalho

INSTRUCOES = """\
Editor de Reels da NeoGen. Fluxo:
1. transcrever -> (você escolhe os trechos lendo a transcrição) -> cortar -> o Kali
   aprova a prévia.
2. aplicar_cor -> o Kali aprova a prévia.
3. aplicar_efeitos (zoom de ênfase e B-roll de broll/; sem prévia, segue direto).
4. tratar_audio (sem prévia, segue direto).
5. Camadas (opcionais): elementos por cima do vídeo, guardados em _editor/camadas.json sem
   queimar nada: camada_texto, camada_logo, camada_midia (vídeo ou foto de broll/ em janela, ou
   PNG de marca/), camada_html (cena em SVG) e grafico_animado (número, barras, lista ou frase).
   Cada uma devolve o id;
   para editar, mande o id e só o que muda. Posição pela grade (encaixada na área segura) ou
   {x, y} em px, respeitado à risca. z decide quem fica por cima (o maior); a legenda fica acima
   de tudo. previa=True (sempre, na camada_html) devolve previa_quadro, o PNG do quadro com todas
   as camadas daquele instante, para conferir o encaixe antes de compor. listar_camadas mostra o
   que há; remover_camada tira uma. Mexer em camada não invalida nenhuma etapa: depois rode
   compor, que junta as camadas sobre o vídeo e grava previa-camadas-vN.mp4 (grao de 0 a 15 põe
   grão de filme). Mostre a prévia e espere o ok. No grafico_animado, os dados (números, preços,
   prazos, rótulos) vêm SEMPRE do Kali: nunca complete nem invente; se faltar, pergunte.
6. legendar, com gancho, cta e logo (opcionais) -> fazer_capa -> mostre a prévia da legenda e a
   capa juntas, numa parada só, e espere o ok. A legenda fica sempre por cima das camadas e
   desvia das caixas de camada_texto e dos painéis de gráfico. Gancho, cta e logo viram camadas
   (grafico_animado frase no topo e no centro, camada_midia com a logo) e o legendar roda o compor
   antes; para mudar depois, edite essas camadas pelo id (ou chame legendar de novo com o mesmo
   parâmetro, que edita a mesma camada). B-roll em janela: use camada_midia, não aplicar_efeitos.
7. exportar (grava 01.mp4 na pasta do Reels; a capa.png fica).
Sempre mostre o link da prévia e espere o ok antes de seguir. Cor, efeitos, áudio,
textos e capa são opcionais. Refazer uma etapa invalida as seguintes: se o
resultado trouxer etapas_para_refazer, rode essas etapas de novo, na ordem (a capa
entra na lista quando a imagem muda). Se uma ferramenta devolver estado "rodando"
ou "na_fila", chame status com o trabalho_id até ficar "concluido".
pasta_id é o id (ou o link) da pasta do Reels em NeoGen Posts/1 - A revisar, que
tem a subpasta bruto/ com os takes (e broll/ com imagens de cobertura, se houver).
O cortar devolve falas_montadas: as falas já no tempo do vídeo montado
(palavra@segundo); use esses tempos, não os da transcrição, para marcar gancho,
CTA, zooms, coberturas e camadas. Se um cortar novo devolver camadas_para_revisar, confira
essas camadas: os tempos mudaram e nenhuma foi apagada. Na legendar, prefira estilo="neogen" (padrão da marca);
caixa, classico e impacto são as outras opções. Sem estilo sai a legenda simples.
margem_inferior (só na base) sobe ou desce a legenda; o padrão é 560 px; anúncio da Meta usa 712.
A capa: fazer_capa devolve uma folha de contato com 4 candidatos; o frame limpo
(capa-frame.png) serve para montar outras versões no canvas de design.
"""


class TrechoIn(BaseModel):
    arquivo: str = Field(description="Nome do arquivo em bruto/, ex.: take1.mp4")
    inicio: float = Field(ge=0, description="Segundo de início no arquivo")
    fim: float = Field(gt=0, description="Segundo de fim no arquivo")


class CorrecaoIn(BaseModel):
    de: str = Field(description="Palavra como saiu na transcrição")
    para: str = Field(description="Como deve aparecer na legenda (vazio apaga a palavra)")


class ZoomIn(BaseModel):
    inicio: float = Field(ge=0, description="Segundo de início no vídeo montado")
    fim: float = Field(gt=0, description="Segundo de fim no vídeo montado")
    intensidade: float = Field(1.15, ge=1.05, le=1.4, description="Quanto aproxima (1.15 = 15%)")
    tipo: Literal["seco", "suave"] = Field("suave", description="seco: corte direto; suave: aproxima em ~0,3 s")
    centro_x: float = Field(0.5, ge=0, le=1, description="Centro do zoom na horizontal (0 = esquerda)")
    centro_y: float = Field(0.5, ge=0, le=1, description="Centro do zoom na vertical (0 = topo)")


class CoberturaIn(BaseModel):
    arquivo: str = Field(description="Nome do arquivo em broll/ (vídeo, ou foto PNG/JPG)")
    inicio_no_arquivo: float = Field(0, ge=0, description="De que segundo do arquivo começa (foto: ignorado)")
    inicio: float = Field(ge=0, description="Segundo do vídeo montado em que a cobertura entra")
    duracao: float = Field(gt=0, description="Quantos segundos fica")
    modo: Literal["tela_cheia", "janela"] = Field("tela_cheia", description="janela: quadro menor no terço de cima")


class GanchoIn(BaseModel):
    texto: str = Field(description="Texto do gancho, curto")
    destaque: str | None = Field(None, description="Uma palavra do texto, que sai em amarelo-sol")
    duracao: float = Field(3.0, gt=0, le=10, description="Segundos na tela, a partir do começo")


class CtaIn(BaseModel):
    texto: str = Field(description="Texto do CTA (só texto, sem cara de botão)")
    inicio: float | None = Field(None, ge=0, description="Segundo em que entra; padrão: os últimos 3 s")


class PontoIn(BaseModel):
    x: float = Field(description="px a partir da esquerda (canto de cima à esquerda da camada)")
    y: float = Field(description="px a partir do topo")


class NumeroDados(BaseModel):
    model_config = {"extra": "forbid"}
    valor: float = Field(description="O número (vem do Kali; nunca inventar)")
    prefixo: str | None = Field(None, max_length=8, description='Antes do número, ex.: "R$ "')
    sufixo: str | None = Field(None, max_length=16, description='Depois do número, ex.: " dias" ou "%"')
    casas_decimais: int = Field(0, ge=0, le=grafico.MAX_CASAS)
    legenda: str | None = Field(None, max_length=60, description='Embaixo do número, ex.: "de garantia"')


class BarraItem(BaseModel):
    model_config = {"extra": "forbid"}
    rotulo: str = Field(min_length=1, max_length=grafico.MAX_ROTULO)
    valor: float = Field(ge=0, description="Valor da barra (vem do Kali; a escala começa em zero)")


class BarrasDados(BaseModel):
    model_config = {"extra": "forbid"}
    itens: list[BarraItem] = Field(min_length=grafico.BARRAS_ITENS[0], max_length=grafico.BARRAS_ITENS[1])
    unidade: str | None = Field(None, max_length=8, description='"R$" vai antes do valor, "%" colado depois, o resto depois')
    destacar: str | None = Field(None, description="Rótulo de um dos itens, que sai em amarelo-sol")


class ListaDados(BaseModel):
    model_config = {"extra": "forbid"}
    itens: list[Annotated[str, Field(min_length=1, max_length=grafico.MAX_ITEM)]] = Field(
        min_length=grafico.LISTA_ITENS[0], max_length=grafico.LISTA_ITENS[1])


class FraseDados(BaseModel):
    model_config = {"extra": "forbid"}
    texto: str = Field(min_length=1, max_length=grafico.MAX_FRASE, description="A frase (gancho ou CTA), até 90 caracteres")
    destaque: str | None = Field(None, description="Uma palavra da frase, que sai em amarelo-sol")


class BordaIn(BaseModel):
    model_config = {"extra": "forbid"}
    cor: Literal[tuple(camada_texto.CORES)] = Field(description="Cor da borda (token da marca)")
    espessura: int = Field(ge=camada_midia.ESPESSURA[0], le=camada_midia.ESPESSURA[1], description="px")


Grade = Literal[area.GRADE]
Mescla = Literal[tuple(camadas.MESCLAS)]
Cor = Literal[tuple(camada_texto.CORES)]
Inicio = Annotated[float, Field(ge=0)]
Opacidade = Annotated[float, Field(ge=0, le=1)]
Z = Annotated[int, Field(ge=0, le=100)]
# Campos que cada camada deixa voltar ao padrão (restaurar).
RestauraTexto = Literal[(*camada_texto.PADROES, *camadas.COMUNS_RESTAURAVEIS["texto"])]
RestauraLogo = Literal[(*camada_logo.PADROES, *camadas.COMUNS_RESTAURAVEIS["logo"])]
RestauraHtml = Literal[(*camada_html.PADROES, *camadas.COMUNS_RESTAURAVEIS["html"])]
RestauraMidia = Literal[(*camada_midia.PADROES, *camadas.COMUNS_RESTAURAVEIS["midia"])]
RestauraGrafico = Literal[(*grafico.PADROES, *camadas.COMUNS_RESTAURAVEIS["grafico"])]


def _parcial(**valores) -> dict:
    """Só os campos informados (None = não mexer, na edição; padrão, na camada nova)."""
    saida = {}
    for k, v in valores.items():
        if v is None:
            continue
        saida[k] = v.model_dump() if isinstance(v, BaseModel) else v
    return saida


class RegistrarListaDeFerramentas(Middleware):
    """Registra no log o que cada tools/list devolve, para conferir o que o conector recebe."""

    async def on_list_tools(self, context, call_next):
        ferramentas = await call_next(context)
        log.info("tools/list: %d ferramentas (%s)", len(ferramentas), ", ".join(t.name for t in ferramentas))
        return ferramentas


def _id_da_pasta(valor: str) -> str:
    m = re.search(r"folders/([\w-]+)", valor or "")
    return m.group(1) if m else (valor or "").strip()


def criar_app(cfg: Config | None = None, transcritor: Transcritor | None = None, servico_drive=None):
    """Cria o servidor FastMCP. Os parâmetros extras servem aos testes."""
    cfg = cfg or carregar()
    provedor, middlewares, caminho = auth.montar(cfg)
    mcp = FastMCP("NeoGen Editor de Reels", instructions=INSTRUCOES, version=__version__,
                  auth=provedor, middleware=[*middlewares, RegistrarListaDeFerramentas()])
    transcritor = transcritor or Transcritor(cfg.whisper_modelo, cfg.whisper_pasta, cfg.whisper_threads)
    gerente = Gerente(cfg.pasta_trabalho / "trabalhos")
    pool_abrir = ThreadPoolExecutor(max_workers=THREADS_ABRIR, thread_name_prefix="abrir")
    # Aberturas em andamento, contando as que já desistiram mas seguem presas no Drive (até o timeout
    # de 60 s do cliente): é o que ocupa as vagas do pool.
    abrindo = {"n": 0}
    trava_abrir = threading.Lock()

    def abrir(pasta_id: str) -> pastas.Pasta:
        try:
            return pastas.abrir(cfg, _id_da_pasta(pasta_id), servico_drive)
        except pastas.ErroPasta as e:
            raise ToolError(str(e)) from e

    def liberar_vaga(_futuro) -> None:
        with trava_abrir:
            abrindo["n"] -= 1

    async def abrir_sem_bloquear(tipo: str, pasta_id: str, prazo: float, depois=None):
        """Abre a pasta no pool (e, com depois, roda depois(pasta) na mesma thread: leitura curta)."""
        with trava_abrir:
            if abrindo["n"] >= THREADS_ABRIR:
                log.warning("%s: %d aberturas presas no Drive; recusando %s", tipo, abrindo["n"], pasta_id)
                raise ToolError("O Drive está lento e já há várias pastas esperando para abrir. "
                                "Tente de novo em um minuto.")
            abrindo["n"] += 1
        try:
            tarefa = pool_abrir.submit(lambda: (depois or (lambda pasta: pasta))(abrir(pasta_id)))
        except BaseException:  # ex.: "can't start new thread" sem memória: a vaga reservada volta
            liberar_vaga(None)
            raise
        # A vaga volta quando a tarefa do pool termina de qualquer jeito: com resultado, com erro ou
        # cancelada antes de começar (pedido cancelado). O callback roda uma vez só em todos os casos.
        tarefa.add_done_callback(liberar_vaga)
        futuro = asyncio.wrap_future(tarefa)
        try:
            async with asyncio.timeout(prazo) as relogio:
                return await futuro
        except TimeoutError:
            if not relogio.expired():  # TimeoutError vindo de dentro do abrir, não do prazo
                raise ToolError("Não consegui abrir a pasta no Drive (tempo esgotado). Tente de novo.") from None
            log.warning("%s: o Drive não respondeu em %.0f s ao abrir %s", tipo, prazo, pasta_id)
            raise ToolError(f"O Drive não respondeu em {prazo:.0f} s ao abrir a pasta. "
                            "Tente de novo em instantes.") from None

    quem = cfg.url_publica or socket.gethostname()

    def _no_trabalho(pasta: pastas.Pasta, tipo: str, funcao, prog):
        """Roda na thread do trabalho: um cliente do Drive novo, criado nela (o do abrir nasceu no pool),
        e a trava da pasta (outro editor, Cloud Run ou PC, recusa a pasta enquanto este trabalha)."""
        propria = pasta.paralela() or pasta
        with trava.segurar(propria, quem, tipo):
            return funcao(propria, prog)

    async def aguardar(tid: str, segundos: float) -> dict | None:
        """Espera o trabalho terminar por até `segundos`, sem ocupar thread (o estado fica em memória)."""
        fim = time.monotonic() + segundos
        while True:
            t = gerente.status(tid)
            falta = fim - time.monotonic()
            if t is None or t["estado"] in ("concluido", "erro") or falta <= 0:
                return t
            await asyncio.sleep(min(INTERVALO_ESPERA, falta))

    async def iniciar_e_esperar(tipo: str, pasta_id: str, funcao, esperar: float) -> dict:
        """Abre a pasta, inicia o trabalho funcao(pasta, progresso) e espera por ele.
        O pedido inteiro dura no máximo max(esperar_segundos, LIMITE_ABRIR) segundos: o que o
        abrir gastou sai da espera pelo trabalho, e um Drive travado no abrir vira erro."""
        inicio = time.monotonic()
        limite = max(0.0, min(esperar, ESPERA_MAX))
        pasta = await abrir_sem_bloquear(tipo, pasta_id, max(limite, LIMITE_ABRIR))
        # iniciar só registra o trabalho (memória e um JSON pequeno no /tmp, que no Cloud Run é memória).
        t = gerente.iniciar(tipo, pasta_id, lambda prog: _no_trabalho(pasta, tipo, funcao, prog))
        return _resposta(await aguardar(t["id"], max(0.0, limite - (time.monotonic() - inicio))))

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def transcrever(pasta_id: str, forcar: bool = False, esperar_segundos: float = 50) -> dict:
        """Transcreve os takes de bruto/ (pt-BR, tempo de cada palavra) e guarda em
        _editor/transcricao.json. Takes que não mudaram não são refeitos (use forcar=True para refazer)."""
        return await iniciar_e_esperar(
            "transcrever", pasta_id,
            lambda pasta, prog: pipeline.transcrever(cfg, pasta, transcritor, prog, forcar), esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def cortar(
        pasta_id: str,
        trechos: list[TrechoIn],
        remover_silencios: bool = True,
        remover_vicios: bool = True,
        silencio_min: float = 0.35,
        respiro_fim: Annotated[float, Field(ge=0, le=1.0)] = 0.25,
        vicios_extras: list[str] | None = None,
        enquadramento: Literal["preencher", "ajustar"] = "preencher",
        esperar_segundos: float = 50,
    ) -> dict:
        """Corta e monta os trechos na ordem dada, em 9:16 (1080x1920), e grava
        a prévia previa-cortes-vN.mp4 na pasta (N sobe a cada corte). Dentro de cada trecho
        tira pausas maiores que silencio_min e vícios de fala ("é", "tipo", "né", "ãh"...)
        quando soltos. respiro_fim é a folga em segundos depois da última palavra de cada
        pedaço (padrão 0.25); aumente se a última sílaba ainda sair cortada.
        enquadramento: preencher (corta as bordas) ou ajustar (quadro inteiro com fundo desfocado).
        Devolve falas_montadas: as falas no tempo do vídeo montado, no formato do transcrever
        ([início–fim] texto e embaixo palavra@segundo), também gravadas em _editor/montagem.json."""
        lista = [cortes.Trecho(t.arquivo, t.inicio, t.fim) for t in trechos]
        opc = cortes.Opcoes(remover_silencios=remover_silencios, remover_vicios=remover_vicios,
                            silencio_min=silencio_min, respiro_fim=respiro_fim, vicios_extras=vicios_extras or [])
        return await iniciar_e_esperar(
            "cortar", pasta_id,
            lambda pasta, prog: pipeline.cortar(cfg, pasta, lista, opc, enquadramento, prog), esperar_segundos)

    def abrir_trilhas() -> pastas.Pasta:
        return pastas.abrir(cfg, _id_da_pasta(cfg.trilhas_pasta_id), servico_drive)

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def aplicar_cor(
        pasta_id: str,
        intensidade_lut: Annotated[float, Field(ge=0, le=1.0)] = 1.0,
        esperar_segundos: float = 50,
    ) -> dict:
        """Iguala exposição e balanço de branco entre os takes do vídeo montado e aplica
        um LUT neutro e discreto (cor fiel: a peça e o defeito aparecem como são).
        intensidade_lut vai de 0 (sem LUT, só a correção) a 1. Grava previa-cor-vN.mp4."""
        return await iniciar_e_esperar(
            "aplicar_cor", pasta_id,
            lambda pasta, prog: pipeline.aplicar_cor(cfg, pasta, prog, intensidade_lut), esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def aplicar_efeitos(
        pasta_id: str,
        zooms: Annotated[list[ZoomIn], Field(max_length=30)] | None = None,
        coberturas: Annotated[list[CoberturaIn], Field(max_length=15)] | None = None,
        esperar_segundos: float = 50,
    ) -> dict:
        """Zoom de ênfase e B-roll numa passada só, sobre o vídeo da cor (ou da montagem).
        Grava _editor/efeitos.mp4, sem prévia (os efeitos aparecem na prévia da legenda).
        Use os tempos de falas_montadas.
        zooms: {inicio, fim, intensidade 1.05 a 1.4 (padrão 1.15), tipo seco ou suave,
        centro_x e centro_y de 0 a 1 (padrão o centro)}. Zooms não podem se sobrepor.
        coberturas: {arquivo em broll/, inicio_no_arquivo, inicio, duracao, modo tela_cheia ou
        janela}. Só a imagem muda; a voz continua a da montagem. Foto ganha um zoom lento.
        O B-roll recebe a mesma correção de cor e o mesmo LUT do aplicar_cor."""
        zs = [efeitos.Zoom(**z.model_dump()) for z in (zooms or [])]
        cs = [efeitos.Cobertura(**c.model_dump()) for c in (coberturas or [])]
        return await iniciar_e_esperar(
            "aplicar_efeitos", pasta_id,
            lambda pasta, prog: pipeline.aplicar_efeitos(cfg, pasta, prog, zs, cs), esperar_segundos)

    @mcp.tool(description=DESCRICAO_TRATAR_AUDIO, annotations={"readOnlyHint": False, "openWorldHint": True})
    async def tratar_audio(
        pasta_id: str,
        clima: Clima | None = None,
        musica: str | None = None,
        volume_trilha_db: Annotated[float, Field(ge=-40, le=0)] = -18,
        so_voz: bool = False,
        modo_trilha: Literal[audio.MODOS_TRILHA] = "abaixar",
        voz_lufs: Annotated[float, Field(ge=-24, le=-10)] = audio.VOZ_LUFS,
        inicio_trilha: Annotated[float, Field(ge=0)] = 0,
        esperar_segundos: float = 50,
    ) -> dict:
        trilhas = abrir_trilhas if cfg.trilhas_pasta_id else None
        return await iniciar_e_esperar(
            "tratar_audio", pasta_id,
            lambda pasta, prog: pipeline.tratar_audio(cfg, pasta, prog, trilhas, clima, musica, volume_trilha_db,
                                                      so_voz, modo_trilha, voz_lufs, inicio_trilha),
            esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": True, "openWorldHint": True})
    async def listar_camadas(pasta_id: str) -> dict:
        """Lista as camadas da pasta (id, tipo, início e fim no vídeo montado, z, mescla e um
        resumo de uma linha), na ordem de empilhamento: a de cima por último."""
        def ler(pasta):
            try:
                return pipeline.listar_camadas(pasta)
            except ValueError as e:
                raise ToolError(str(e)) from e
        return await abrir_sem_bloquear("listar_camadas", pasta_id, LIMITE_ABRIR, ler)

    @mcp.tool(annotations={"readOnlyHint": False, "destructiveHint": True, "openWorldHint": True})
    async def remover_camada(pasta_id: str, id: str, esperar_segundos: float = 30) -> dict:
        """Remove a camada de id dado (o render dela vai para a lixeira). Não invalida nenhuma
        etapa: rode compor para atualizar a prévia."""
        return await iniciar_e_esperar(
            "remover_camada", pasta_id, lambda pasta, prog: pipeline.remover_camada(pasta, id), esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def camada_texto(
        pasta_id: str,
        texto: Annotated[str, Field(max_length=camada_texto.MAX_TEXTO)] | None = None,
        inicio: Inicio | None = None,
        fim: Inicio | None = None,
        id: str | None = None,
        tamanho: Literal[tuple(camada_texto.TAMANHOS)] | Annotated[
            float, Field(ge=camada_texto.TAMANHO_PX[0], le=camada_texto.TAMANHO_PX[1])] | None = None,
        peso: Literal[400, 600, 800] | None = None,
        fonte: Literal["inter", "space-grotesk"] | None = None,
        posicao: Grade | PontoIn | None = None,
        alinhamento: Literal["esquerda", "centro", "direita"] | None = None,
        largura_max: Annotated[int, Field(ge=100, le=1080)] | None = None,
        cor: Cor | None = None,
        contorno: Literal["nenhum", "grafite"] | None = None,
        fundo: Literal["nenhum", "caixa", "faixa"] | None = None,
        cor_fundo: Cor | None = None,
        entrada: Literal["corte", "sobe", "carimbo", "fade"] | None = None,
        saida: Literal["corte", "fade"] | None = None,
        destaque: str | None = None,
        mescla: Mescla | None = None,
        opacidade: Opacidade | None = None,
        z: Z | None = None,
        restaurar: list[RestauraTexto] | None = None,
        previa: bool = False,
        esperar_segundos: float = 50,
    ) -> dict:
        """Cria (sem id) ou edita (com id) uma camada de texto por cima do vídeo, desenhada no compor.
        Na edição, mande só o que muda; o resto fica como estava. Camada nova pede texto, inicio e fim
        (segundos do vídeo montado, os de falas_montadas).
        texto: até 120 caracteres; \\n quebra a linha (e quebra sozinho em largura_max).
        tamanho: pequeno 48, medio 72, grande 110 (padrão), gigante 170, ou px (16 a 400). Por nome, a
        fonte diminui sozinha (até 48) para caber na área segura e avisa em ajustes; em px, é respeitado.
        peso 400/600/800 (padrão 800); fonte inter (padrão) ou space-grotesk (só 700).
        posicao: grade (topo-esq, topo, topo-dir, meio-esq, meio, meio-dir, base-esq, base, base-dir;
        padrão meio), encaixada na área segura (65 px nos lados, 269 no topo, base até y=1360); ou
        {x, y} em px, o canto de cima à esquerda da camada, respeitado à risca (só avisa se passar da área).
        alinhamento das linhas: segue a grade. largura_max: px da linha (padrão: a área segura).
        cor (branco padrão, grafite, papel, primary, sol); texto inteiro em sol só com fundo.
        destaque: uma palavra do texto em amarelo-sol, sem precisar de fundo ("" tira o destaque).
        contorno grafite (padrão) ou nenhum. fundo: nenhum (padrão), caixa (cantos de 12 px, padding
        24) ou faixa (de borda a borda); cor_fundo (padrão grafite).
        entrada: sobe (padrão), carimbo, fade ou corte; saida: corte (padrão) ou fade.
        mescla (padrão normal; multiply, screen, overlay...), opacidade 0 a 1, z (padrão 30, maior fica por cima).
        restaurar: campos que voltam ao padrão na edição (ex.: ["largura_max", "alinhamento"]); não
        mande o mesmo campo com valor. previa=True devolve previa_quadro: PNG do quadro do meio com
        todas as camadas, sobre o vídeo base. Não invalida nenhuma etapa: depois rode compor."""
        parcial = _parcial(texto=texto, tamanho=tamanho, peso=peso, fonte=fonte, posicao=posicao,
                           alinhamento=alinhamento, largura_max=largura_max, cor=cor, contorno=contorno, fundo=fundo,
                           cor_fundo=cor_fundo, entrada=entrada, saida=saida, destaque=destaque)
        if destaque == "":
            parcial["destaque"] = None
        return await iniciar_e_esperar(
            "camada_texto", pasta_id,
            lambda pasta, prog: ferramentas_camadas.criar_texto(cfg, pasta, prog, parcial, id, inicio, fim, z,
                                                                mescla, opacidade, previa, restaurar),
            esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def camada_logo(
        pasta_id: str,
        inicio: Inicio | None = None,
        fim: Inicio | None = None,
        id: str | None = None,
        montagem: Literal["horizontal", "empilhada", "simbolo"] | None = None,
        variante: Literal["auto", "colorida", "branca", "branca-grafite"] | None = None,
        largura: Annotated[int, Field(ge=16, le=1080)] | None = None,
        posicao: Grade | PontoIn | None = None,
        entrada: Literal["corte", "sobe", "carimbo", "fade"] | None = None,
        saida: Literal["corte", "fade"] | None = None,
        opacidade: Opacidade | None = None,
        z: Z | None = None,
        restaurar: list[RestauraLogo] | None = None,
        previa: bool = False,
        esperar_segundos: float = 50,
    ) -> dict:
        """Cria (sem id) ou edita (com id) a logo oficial da NeoGen por cima do vídeo, desenhada no compor.
        Na edição, mande só o que muda. Camada nova pede inicio e fim.
        montagem: horizontal (padrão), empilhada ou simbolo. variante: auto (padrão: o compor mede a
        claridade do vídeo onde a logo fica e usa a colorida no claro e a branca no escuro), colorida,
        branca ou branca-grafite (para fundo azul-marca). Nunca é recolorida nem filtrada.
        largura em px (padrão 320); altura mínima do design system: horizontal 24, empilhada 48,
        símbolo 24 px. posicao: grade (padrão base) encaixada na área segura, ou {x, y} em px
        (canto de cima à esquerda), respeitado à risca. Avisa se encostar num texto no mesmo intervalo.
        entrada fade (padrão), sobe, carimbo ou corte; saida corte (padrão) ou fade. Mescla sempre normal.
        z padrão 40. restaurar: campos que voltam ao padrão na edição (ex.: ["posicao", "largura"]).
        previa=True devolve previa_quadro (PNG do quadro do meio com todas as camadas)."""
        parcial = _parcial(montagem=montagem, variante=variante, largura=largura, posicao=posicao,
                           entrada=entrada, saida=saida)
        return await iniciar_e_esperar(
            "camada_logo", pasta_id,
            lambda pasta, prog: ferramentas_camadas.criar_logo(cfg, pasta, prog, parcial, id, inicio, fim, z,
                                                               opacidade, previa, restaurar),
            esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def camada_html(
        pasta_id: str,
        cena: str | None = None,
        inicio: Inicio | None = None,
        id: str | None = None,
        fps: Literal[12, 30] | None = None,
        modo: Literal["sobreposicao", "tela_cheia"] | None = None,
        estatico_a_partir: Annotated[float, Field(ge=0)] | None = None,
        cor_fundo: Literal[camada_html.CORES_FUNDO] | None = None,
        mescla: Mescla | None = None,
        opacidade: Opacidade | None = None,
        z: Z | None = None,
        restaurar: list[RestauraHtml] | None = None,
        esperar_segundos: float = 50,
    ) -> dict:
        """Cria (sem id) ou edita (com id) uma cena livre em SVG por cima do vídeo (fundo de texto,
        selo, fita, moldura, textura, cenas de motion). cena é um corpo JS que define
        const CENA = {dur: segundos, fn: t => '<svg ...>'}: fn devolve o conteúdo SVG do quadro (palco
        1080x1920), com t em segundos dentro da camada, e depende só de t (nada de setTimeout, CSS
        animation ou Math.random sem semente). Sem rede. O kit está disponível: cores em K (grafite,
        primary, marca, rabisco, cimento, papel, branco, sol), pr, carimbo, sobe, traco, titulo, fita,
        pilula, selo, adesivo, apoio, fundo e logo; fontes Inter (400, 600, 800) e Space Grotesk 700.
        inicio é o segundo do vídeo montado; o fim é inicio + dur. fps 30 (padrão) ou 12 (visual
        feito à mão). estatico_a_partir (s dentro da cena): dali em diante nada muda e só a entrada é
        renderizada. modo tela_cheia põe um fundo sólido (cor_fundo, padrão grafite) atrás da cena.
        mescla, opacidade, z (padrão 10, por baixo de textos e logos). restaurar: campos que voltam ao
        padrão na edição (ex.: ["estatico_a_partir"]). Renderiza na hora e devolve
        previa_quadro: PNG do quadro do meio com todas as camadas sobre o vídeo base."""
        parcial = _parcial(cena=cena, fps=fps, modo=modo, estatico_a_partir=estatico_a_partir, cor_fundo=cor_fundo)
        return await iniciar_e_esperar(
            "camada_html", pasta_id,
            lambda pasta, prog: ferramentas_camadas.criar_html(cfg, pasta, prog, parcial, id, inicio, z, mescla,
                                                               opacidade, restaurar),
            esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def grafico_animado(
        pasta_id: str,
        tipo: Literal[grafico.TIPOS] | None = None,
        dados: NumeroDados | BarrasDados | ListaDados | FraseDados | None = None,
        inicio: Inicio | None = None,
        duracao: Annotated[float, Field(ge=grafico.DURACAO[0], le=grafico.DURACAO[1])] | None = None,
        modo: Literal[grafico.MODOS] | None = None,
        posicao: Literal[grafico.POSICOES] | None = None,
        fundo: Literal[tuple(grafico.FUNDOS)] | None = None,
        titulo: Annotated[str, Field(max_length=grafico.MAX_TITULO)] | None = None,
        transicao_fundo: Literal[grafico.TRANSICOES] | None = None,
        id: str | None = None,
        z: Z | None = None,
        restaurar: list[RestauraGrafico] | None = None,
        previa: bool = True,
        esperar_segundos: float = 50,
    ) -> dict:
        """Cria (sem id) ou edita (com id) um gráfico animado por cima do vídeo: numero, barras, lista ou frase.
        OS DADOS VÊM SEMPRE DO KALI: nunca complete nem invente número, preço, prazo ou rótulo; se
        faltar, pergunte. Gráfico novo pede tipo, dados e inicio (segundo do vídeo montado); o fim é
        inicio + duracao (2 a 6 s, padrão 3).
        dados por tipo:
        - numero: {valor, prefixo?, sufixo?, casas_decimais? (0 a 2), legenda?}, ex.: {valor: 90,
          sufixo: " dias", legenda: "de garantia"}. Conta de 0 até o valor, em formato brasileiro.
        - barras: {itens: 2 a 4 de {rotulo (até 24), valor (0 ou mais)}, unidade?, destacar?}: barras
          horizontais crescendo em sequência, escala a partir de zero; destacar (um dos rótulos) sai
          em amarelo-sol, as outras em cimento; o valor vai na ponta, com a unidade.
        - lista: {itens: 2 a 5 textos de até 28 caracteres}, entrando um a um com marcador azul.
        - frase: {texto (até 90), destaque? (uma palavra, em amarelo-sol)}: gancho ou CTA em Inter 800,
          de 96 a 56 px, até 3 linhas, entrando linha a linha. Gancho: posicao topo, inicio 0; CTA:
          posicao centro, no fim do vídeo.
        modo sobreposicao (padrão): painel na cor de fundo (grafite ou primary), 80% de opacidade,
        posicao topo (começa em y=260, padrão) ou centro; tela_cheia: cobre o quadro inteiro na cor
        de fundo durante o gráfico (o vídeo e o áudio seguem por baixo); transicao_fundo seca (padrão:
        o fundo aparece de uma vez) ou gradual (o fundo entra em 0,4 s junto com o conteúdo).
        titulo: até 40 caracteres, em cima. O número herói tem de 220 a 170 px e encolhe até 96 px se
        for longo (ex.: "R$ 1.250,50"). O gráfico ocupa no máximo 40% da altura: se não couber (ex.: 4
        barras com título em duas linhas), o erro diz o que encurtar.
        Na edição, dados troca o conjunto inteiro; trocar o tipo pede dados novos.
        restaurar: campos que voltam ao padrão (ex.: ["titulo"]). z padrão 20. Renderiza na hora;
        previa=True (padrão) devolve previa_quadro. Não invalida nenhuma etapa: depois rode compor."""
        parcial = _parcial(tipo=tipo, duracao=duracao, modo=modo, posicao=posicao, fundo=fundo, titulo=titulo,
                           transicao_fundo=transicao_fundo)
        if dados is not None:
            parcial["dados"] = dados.model_dump(exclude_none=True)
        return await iniciar_e_esperar(
            "grafico_animado", pasta_id,
            lambda pasta, prog: ferramentas_camadas.criar_grafico(cfg, pasta, prog, parcial, id, inicio, z, previa,
                                                                  restaurar),
            esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def camada_midia(
        pasta_id: str,
        arquivo: str | None = None,
        inicio: Inicio | None = None,
        fim: Inicio | None = None,
        id: str | None = None,
        inicio_no_arquivo: Annotated[float, Field(ge=0)] | None = None,
        largura: Annotated[int, Field(ge=camada_midia.LARGURA[0], le=camada_midia.LARGURA[1])] | None = None,
        posicao: Grade | PontoIn | None = None,
        raio: Annotated[int, Field(ge=0, le=camada_midia.RAIO_MAX)] | None = None,
        borda: Literal["nenhuma"] | BordaIn | None = None,
        entrada: Literal["corte", "sobe", "carimbo", "fade"] | None = None,
        saida: Literal["corte", "fade"] | None = None,
        mescla: Mescla | None = None,
        opacidade: Opacidade | None = None,
        z: Z | None = None,
        restaurar: list[RestauraMidia] | None = None,
        previa: bool = False,
        esperar_segundos: float = 50,
    ) -> dict:
        """Cria (sem id) ou edita (com id) um vídeo ou foto em janela por cima do vídeo (substitui o
        B-roll em janela do aplicar_efeitos), desenhado no compor. Camada nova pede arquivo, inicio e fim.
        arquivo: nome em broll/ (vídeo, ou foto PNG/JPG) ou "marca/<arquivo>.png" (ex.:
        "marca/neogen-logo-horizontal-branco.png"). Mídia de broll/ recebe a mesma cor e o mesmo LUT do
        vídeo (se a cor rodou) e a foto ganha um zoom lento; PNG de marca/ nunca é alterado (sem cor,
        sem zoom, mescla sempre normal). O áudio da mídia é ignorado. inicio_no_arquivo (vídeo): de que
        segundo do arquivo começa. largura em px (padrão 720; a altura segue a proporção do arquivo, até 1920).
        posicao: grade (padrão topo) encaixada na área segura, ou {x, y} em px, respeitado à risca.
        raio dos cantos em px (padrão 24; 0 = reto). borda: "nenhuma" (padrão) ou {cor, espessura}.
        entrada fade (padrão), sobe, carimbo ou corte; saida fade (padrão) ou corte. mescla, opacidade, z (padrão 15).
        restaurar: campos que voltam ao padrão na edição. previa=True devolve previa_quadro.
        Não invalida nenhuma etapa: depois rode compor."""
        parcial = _parcial(arquivo=arquivo, inicio_no_arquivo=inicio_no_arquivo, largura=largura, posicao=posicao,
                           raio=raio, borda=borda, entrada=entrada, saida=saida)
        return await iniciar_e_esperar(
            "camada_midia", pasta_id,
            lambda pasta, prog: ferramentas_camadas.criar_midia(cfg, pasta, prog, parcial, id, inicio, fim, z,
                                                                mescla, opacidade, previa, restaurar),
            esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def compor(
        pasta_id: str,
        grao: Annotated[int, Field(ge=0, le=15)] = 0,
        esperar_segundos: float = 50,
    ) -> dict:
        """Junta todas as camadas sobre o vídeo base mais recente (áudio, efeitos, cor ou montagem)
        numa passada só e grava previa-camadas-vN.mp4. Camadas já renderizadas e sem mudança não
        são refeitas. grao (0 a 15) põe grão de filme no vídeo inteiro. Rodar de novo invalida a
        legenda e a capa (etapas_para_refazer). A legenda vem depois e fica por cima de tudo."""
        return await iniciar_e_esperar(
            "compor", pasta_id, lambda pasta, prog: pipeline.compor(cfg, pasta, prog, grao), esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def legendar(
        pasta_id: str,
        correcoes: list[CorrecaoIn] | None = None,
        posicao: Literal["base", "centro", "topo"] = "base",
        maiusculas: bool | None = None,
        destacar_palavra: bool | None = None,
        estilo: Literal["neogen", "caixa", "classico", "impacto"] | None = None,
        gancho: GanchoIn | None = None,
        cta: CtaIn | None = None,
        logo: bool = False,
        margem_inferior: Annotated[int, Field(ge=legenda.MARGEM_INFERIOR_MIN,
                                              le=legenda.MARGEM_INFERIOR_MAX)] | None = None,
        esperar_segundos: float = 50,
    ) -> dict:
        """Gera a legenda do vídeo montado em frases curtas sincronizadas e queima no
        vídeo, dentro das áreas livres do 9:16. Grava previa-legenda-vN.mp4.
        correcoes troca palavras mal transcritas sem refazer os cortes.
        estilo (recomendado: neogen; sem estilo sai a legenda simples de antes):
        - neogen: Inter ExtraBold 76, branco, contorno grafite, palavra falada em amarelo, entrada pop.
        - caixa: Inter 64, branco sobre caixa azul da marca, palavra falada em amarelo, entrada fade.
        - classico: Inter SemiBold 62, branco, contorno preto e sombra, sem destaque nem animação.
        - impacto: Inter Black 88 em maiúsculas, até 2 palavras por vez, palavra falada em amarelo, pop.
        maiusculas e destacar_palavra, quando passados, valem por cima do estilo.
        gancho, cta e logo viram camadas, criadas ou atualizadas aqui, e o compor roda antes da
        legenda: gancho {texto (até 90), destaque (uma palavra, em amarelo-sol), duracao (padrão
        3 s; 2 a 6)} vira grafico_animado frase no topo, a partir do início; cta {texto, inicio
        (padrão: os últimos 3 s)} vira grafico_animado frase no centro, por até 6 s; logo=True vira
        camada_midia com a logo branca de marca/ embaixo do CTA, com fade, até o fim (pede cta).
        Chamar de novo com o mesmo parâmetro edita a mesma camada; sem o parâmetro, nada é apagado
        (para tirar, remover_camada). A legenda desvia das caixas de camada_texto e dos painéis de
        gráfico: a frase que cairia em cima de um vai para a base (560) e, se a base estiver
        ocupada, logo acima dele.
        margem_inferior (px, de 180 a 1300; só com posicao="base"): distância da legenda até a
        base do quadro (MarginV). O padrão é 560 px; anúncio da Meta usa 712 (acima dos botões
        do Instagram); abaixo disso a legenda entra na faixa dos botões. Sem CTA, vale no vídeo
        todo; com margem alta, as frases que cruzam um texto ou gráfico voltam para 560.
        Depois rode fazer_capa e mostre a prévia e a capa juntas."""
        corr = [c.model_dump() for c in (correcoes or [])]
        g = textos.Gancho(**gancho.model_dump()) if gancho else None
        c = textos.Cta(**cta.model_dump()) if cta else None
        return await iniciar_e_esperar(
            "legendar", pasta_id,
            lambda pasta, prog: pipeline.legendar(cfg, pasta, prog, corr, posicao, maiusculas, destacar_palavra,
                                                  estilo, g, c, logo, margem_inferior),
            esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def fazer_capa(
        pasta_id: str,
        momento: Annotated[float, Field(ge=0)] | None = None,
        titulo: str | None = None,
        destaque: str | None = None,
        logo: bool = True,
        esperar_segundos: float = 50,
    ) -> dict:
        """Capa do Reels a partir do vídeo antes da legenda (compor, com as camadas; ou efeitos, cor ou
        montagem).
        Acha os frames nítidos e grava a folha de contato previa-capa-candidatos-vN.jpg com 4
        candidatos e o segundo de cada um. momento escolhe o segundo (sem ele, o mais nítido).
        Grava sempre capa-frame.png (1080x1920, frame limpo, para o canvas de design) e, com
        titulo (até 5 palavras; destaque = uma palavra dele, em amarelo-sol), capa.png com o
        título e a logo pequena (logo=True) dentro da área 3:4 do centro, que o grid do perfil
        mostra. Mostre a capa junto com a prévia da legenda, numa parada só."""
        return await iniciar_e_esperar(
            "fazer_capa", pasta_id,
            lambda pasta, prog: pipeline.fazer_capa(cfg, pasta, prog, momento, titulo, destaque, logo),
            esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def exportar(pasta_id: str, limpar: bool = True, esperar_segundos: float = 50) -> dict:
        """Gera o 01.mp4 final (H.264 1080x1920, 30 fps, AAC, abaixo de 50 MB) na pasta
        do Reels, a partir da etapa mais recente (legenda, compor, áudio, efeitos, cor ou montagem). Se
        tratar_audio rodou com so_voz, grava também 01-so-voz.mp4. A capa.png fica. Com
        limpar=True, manda as prévias e os vídeos intermediários para a lixeira, menos quando
        a capa ficou para refazer (aí avisa: rode fazer_capa e exporte de novo)."""
        return await iniciar_e_esperar(
            "exportar", pasta_id,
            lambda pasta, prog: pipeline.exportar_final(cfg, pasta, prog, limpar), esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": True})
    async def status(trabalho_id: str, esperar_segundos: float = 30) -> dict:
        """Mostra como está um trabalho (na_fila, rodando, concluido ou erro) e o
        resultado quando terminar. Espera até esperar_segundos por uma mudança."""
        t = await aguardar(trabalho_id, max(0.0, min(esperar_segundos, ESPERA_MAX)))
        if t is None:
            raise ToolError("Não conheço esse trabalho. O servidor pode ter reiniciado: rode a ferramenta de novo.")
        return _resposta(t)

    @mcp.custom_route("/saude", methods=["GET"])
    async def saude(_req: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "versao": __version__, "ocupado": gerente.ocupado()})

    mcp._editor = {"cfg": cfg, "gerente": gerente, "caminho": caminho, "abrindo": abrindo,
                   "abrir_sem_bloquear": abrir_sem_bloquear}  # usado nos testes
    return mcp


def _resposta(t: dict) -> dict:
    saida = {"trabalho_id": t["id"], "estado": t["estado"], "etapa": t["etapa"]}
    if t["estado"] == "concluido":
        saida["resultado"] = t["resultado"]
    elif t["estado"] == "erro":
        saida["erro"] = t["erro"]
    else:
        saida["dica"] = "Ainda rodando. Chame status com este trabalho_id."
    return saida


def app():
    """App ASGI para o uvicorn (fábrica)."""
    mcp = criar_app()
    return mcp.http_app(path=mcp._editor["caminho"], stateless_http=True)


def main() -> None:
    import uvicorn

    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    uvicorn.run(
        "editor_reels.server:app",
        factory=True,
        host="0.0.0.0",
        port=int(os.environ.get("PORT", "8080")),
        timeout_keep_alive=75,
    )


if __name__ == "__main__":
    main()
