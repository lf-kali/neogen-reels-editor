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
from typing import Annotated, Literal

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware
from pydantic import BaseModel, Field
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import __version__, auth, cortes, pastas, pipeline
from .config import Config, carregar
from .trabalhos import Gerente
from .transcricao import Transcritor

log = logging.getLogger("editor_reels")

INSTRUCOES = """\
Editor de Reels da NeoGen. Fluxo: transcrever -> (você escolhe os trechos lendo a
transcrição) -> cortar -> o Kali aprova a prévia -> aplicar_cor -> o Kali aprova a
prévia -> tratar_audio (sem prévia, segue direto) -> legendar -> o Kali aprova a
prévia -> exportar (grava 01.mp4 na pasta do Reels). Sempre mostre o link da
prévia e espere o ok antes de seguir. Cor e áudio são opcionais. Refazer uma
etapa invalida as seguintes: se o resultado trouxer etapas_para_refazer, rode
essas etapas de novo, na ordem. Se uma ferramenta devolver estado
"rodando" ou "na_fila", chame status com o trabalho_id até ficar "concluido".
pasta_id é o id (ou o link) da pasta do Reels em NeoGen Posts/1 - A revisar,
que tem a subpasta bruto/ com os takes.
O cortar devolve falas_montadas: as falas já no tempo do vídeo montado
(palavra@segundo); use esses tempos, não os da transcrição, para marcar gancho,
CTA e ênfases. Na legendar, prefira estilo="neogen" (padrão da marca); caixa,
classico e impacto são as outras opções. Sem estilo sai a legenda simples antiga.
"""


class TrechoIn(BaseModel):
    arquivo: str = Field(description="Nome do arquivo em bruto/, ex.: take1.mp4")
    inicio: float = Field(ge=0, description="Segundo de início no arquivo")
    fim: float = Field(gt=0, description="Segundo de fim no arquivo")


class CorrecaoIn(BaseModel):
    de: str = Field(description="Palavra como saiu na transcrição")
    para: str = Field(description="Como deve aparecer na legenda (vazio apaga a palavra)")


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

    def abrir(pasta_id: str) -> pastas.Pasta:
        try:
            return pastas.abrir(cfg, _id_da_pasta(pasta_id), servico_drive)
        except pastas.ErroPasta as e:
            raise ToolError(str(e)) from e

    async def iniciar_e_esperar(tipo: str, pasta_id: str, funcao, esperar: float) -> dict:
        t = gerente.iniciar(tipo, pasta_id, funcao)
        t = await asyncio.to_thread(gerente.aguardar, t["id"], max(0.0, min(esperar, 240.0)))
        return _resposta(t)

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def transcrever(pasta_id: str, forcar: bool = False, esperar_segundos: float = 50) -> dict:
        """Transcreve os takes de bruto/ (pt-BR, tempo de cada palavra) e guarda em
        _editor/transcricao.json. Takes que não mudaram não são refeitos (use forcar=True para refazer)."""
        pasta = abrir(pasta_id)
        return await iniciar_e_esperar(
            "transcrever", pasta_id,
            lambda prog: pipeline.transcrever(cfg, pasta, transcritor, prog, forcar), esperar_segundos)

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
        pasta = abrir(pasta_id)
        lista = [cortes.Trecho(t.arquivo, t.inicio, t.fim) for t in trechos]
        opc = cortes.Opcoes(remover_silencios=remover_silencios, remover_vicios=remover_vicios,
                            silencio_min=silencio_min, respiro_fim=respiro_fim, vicios_extras=vicios_extras or [])
        return await iniciar_e_esperar(
            "cortar", pasta_id,
            lambda prog: pipeline.cortar(cfg, pasta, lista, opc, enquadramento, prog), esperar_segundos)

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
        pasta = abrir(pasta_id)
        return await iniciar_e_esperar(
            "aplicar_cor", pasta_id,
            lambda prog: pipeline.aplicar_cor(cfg, pasta, prog, intensidade_lut), esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def tratar_audio(
        pasta_id: str,
        clima: Literal["animada", "tranquila", "tensa"] | None = None,
        musica: str | None = None,
        volume_trilha_db: Annotated[float, Field(ge=-40, le=0)] = -18,
        so_voz: bool = False,
        esperar_segundos: float = 50,
    ) -> dict:
        """Limpa o ruído da voz e nivela o volume para Reels (-14 LUFS). Com clima, põe uma
        trilha da pasta Trilhas/<clima> do Drive (sorteada, ou a de nome musica), que abaixa
        sozinha quando alguém fala. volume_trilha_db é o volume da trilha (padrão -18 dB).
        so_voz=True faz o exportar gravar também 01-so-voz.mp4, sem trilha. Sem prévia.
        Se a voz estiver abaixo de -70 LUFS (vídeo mudo ou quase), ela só passa pela limpeza e o
        volume não é nivelado, para não amplificar ruído; a trilha entra igual e o resultado vem
        com volume_voz_antes_lufs nulo."""
        pasta = abrir(pasta_id)
        trilhas = abrir_trilhas if cfg.trilhas_pasta_id else None
        return await iniciar_e_esperar(
            "tratar_audio", pasta_id,
            lambda prog: pipeline.tratar_audio(cfg, pasta, prog, trilhas, clima, musica, volume_trilha_db, so_voz),
            esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def legendar(
        pasta_id: str,
        correcoes: list[CorrecaoIn] | None = None,
        posicao: Literal["base", "centro", "topo"] = "base",
        maiusculas: bool | None = None,
        destacar_palavra: bool | None = None,
        estilo: Literal["neogen", "caixa", "classico", "impacto"] | None = None,
        esperar_segundos: float = 50,
    ) -> dict:
        """Gera a legenda do vídeo montado em frases curtas sincronizadas e queima no
        vídeo, dentro das áreas livres do 9:16. Grava previa-legenda-vN.mp4.
        correcoes troca palavras mal transcritas sem refazer os cortes.
        estilo (recomendado: neogen; sem estilo sai a legenda simples de antes):
        - neogen: Space Grotesk 78, branco, contorno grafite, palavra falada em amarelo, entrada pop.
        - caixa: Inter 64, branco sobre caixa azul da marca, palavra falada em amarelo, entrada fade.
        - classico: Inter SemiBold 62, branco, contorno preto e sombra, sem destaque nem animação.
        - impacto: Space Grotesk 96 em maiúsculas, até 2 palavras por vez, palavra falada em amarelo, pop.
        maiusculas e destacar_palavra, quando passados, valem por cima do estilo."""
        pasta = abrir(pasta_id)
        corr = [c.model_dump() for c in (correcoes or [])]
        return await iniciar_e_esperar(
            "legendar", pasta_id,
            lambda prog: pipeline.legendar(cfg, pasta, prog, corr, posicao, maiusculas, destacar_palavra, estilo),
            esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": False, "openWorldHint": True})
    async def exportar(pasta_id: str, limpar: bool = True, esperar_segundos: float = 50) -> dict:
        """Gera o 01.mp4 final (H.264 1080x1920, 30 fps, AAC, abaixo de 50 MB) na pasta
        do Reels, a partir da etapa mais recente (legenda, áudio, cor ou montagem). Se
        tratar_audio rodou com so_voz, grava também 01-so-voz.mp4. Com limpar=True, manda
        as prévias e os vídeos intermediários para a lixeira."""
        pasta = abrir(pasta_id)
        return await iniciar_e_esperar(
            "exportar", pasta_id,
            lambda prog: pipeline.exportar_final(cfg, pasta, prog, limpar), esperar_segundos)

    @mcp.tool(annotations={"readOnlyHint": True})
    async def status(trabalho_id: str, esperar_segundos: float = 30) -> dict:
        """Mostra como está um trabalho (na_fila, rodando, concluido ou erro) e o
        resultado quando terminar. Espera até esperar_segundos por uma mudança."""
        t = await asyncio.to_thread(gerente.aguardar, trabalho_id, max(0.0, min(esperar_segundos, 240.0)))
        if t is None:
            raise ToolError("Não conheço esse trabalho. O servidor pode ter reiniciado: rode a ferramenta de novo.")
        return _resposta(t)

    @mcp.custom_route("/saude", methods=["GET"])
    async def saude(_req: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "versao": __version__, "ocupado": gerente.ocupado()})

    mcp._editor = {"cfg": cfg, "gerente": gerente, "caminho": caminho}  # usado nos testes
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
