"""O servidor MCP de ponta a ponta, com cliente em memória, e os modos de proteção."""

import asyncio
import json
from dataclasses import replace

import pytest
from fastmcp import Client

from editor_reels import auth, server
from tests.conftest import TranscritorFalso


def _dados(res):
    return res.structured_content or json.loads(res.content[0].text)


def test_ferramentas_e_fluxo_pelo_mcp(ambiente):
    cfg, dir_pasta = ambiente
    mcp = server.criar_app(cfg, transcritor=TranscritorFalso())

    async def rodar():
        async with Client(mcp) as c:
            nomes = sorted(t.name for t in await c.list_tools())
            assert nomes == ["cortar", "exportar", "legendar", "status", "transcrever"]
            r = _dados(await c.call_tool("transcrever", {"pasta_id": dir_pasta.name, "esperar_segundos": 0}))
            tid = r["trabalho_id"]
            for _ in range(60):
                r = _dados(await c.call_tool("status", {"trabalho_id": tid, "esperar_segundos": 5}))
                if r["estado"] == "concluido":
                    break
            assert r["estado"] == "concluido"
            assert "hoje@0.90" in r["resultado"]["transcricao"]
            r = _dados(await c.call_tool("cortar", {
                "pasta_id": dir_pasta.name, "esperar_segundos": 120,
                "trechos": [{"arquivo": "take1.mp4", "inicio": 0, "fim": 5.8}]}))
            assert r["estado"] == "concluido", r
            assert r["resultado"]["previa"].endswith("previa-cortes-v1.mp4")
            r = _dados(await c.call_tool("cortar", {
                "pasta_id": dir_pasta.name, "esperar_segundos": 120, "respiro_fim": 0.4,
                "trechos": [{"arquivo": "take1.mp4", "inicio": 0, "fim": 5.8}]}))
            assert r["estado"] == "concluido", r
            assert r["resultado"]["previa"].endswith("previa-cortes-v2.mp4")
            montagem = json.loads((dir_pasta / "_editor" / "montagem.json").read_text("utf-8"))
            assert montagem["opcoes"]["respiro_fim"] == 0.4
            r = _dados(await c.call_tool("legendar", {"pasta_id": dir_pasta.name, "esperar_segundos": 120}))
            assert r["estado"] == "concluido", r
            r = _dados(await c.call_tool("exportar", {"pasta_id": dir_pasta.name, "esperar_segundos": 120}))
            assert r["estado"] == "concluido", r
            assert r["resultado"]["tamanho_mb"] < 50
            # Erro vira resposta legível, não derruba o servidor.
            r = _dados(await c.call_tool("legendar", {"pasta_id": dir_pasta.name, "esperar_segundos": 30}))
            assert r["estado"] == "erro" and "cortar" in r["erro"]
            res = await c.call_tool("status", {"trabalho_id": "nao-existe", "esperar_segundos": 0},
                                    raise_on_error=False)
            assert res.is_error

    asyncio.run(rodar())
    assert (dir_pasta / "01.mp4").is_file()


def test_link_do_drive_vira_id():
    assert server._id_da_pasta("https://drive.google.com/drive/folders/1AbC-xyz_9?usp=sharing") == "1AbC-xyz_9"
    assert server._id_da_pasta(" 1AbC ") == "1AbC"


def test_sem_protecao_recusado_no_cloud_run(ambiente, monkeypatch):
    cfg, _ = ambiente
    monkeypatch.setenv("K_SERVICE", "editor-reels")
    with pytest.raises(auth.ErroConfig):
        auth.montar(replace(cfg, auth_modo="nenhuma"))


def test_google_e_o_padrao_e_chave_nao_existe(ambiente, monkeypatch):
    from editor_reels.config import carregar
    monkeypatch.delenv("AUTH_MODO", raising=False)
    assert carregar().auth_modo == "google"
    cfg, _ = ambiente
    with pytest.raises(auth.ErroConfig, match="desconhecido"):
        auth.montar(replace(cfg, auth_modo="chave"))


def test_google_pede_configuracao(ambiente):
    cfg, _ = ambiente
    with pytest.raises(auth.ErroConfig, match="GOOGLE_CLIENT_ID"):
        auth.montar(replace(cfg, auth_modo="google"))


def test_google_configurado_monta_provedor(ambiente):
    cfg, _ = ambiente
    cfg = replace(cfg, auth_modo="google", google_client_id="x.apps.googleusercontent.com",
                  google_client_secret="s", url_publica="https://editor.example.run.app",
                  jwt_chave="k" * 40, emails_permitidos=["dono@example.com"])
    provedor, middlewares, caminho = auth.montar(cfg)
    assert provedor is not None and caminho == "/mcp"
    assert isinstance(middlewares[0], auth.SoEmailsPermitidos)


class _Token:
    def __init__(self, email, verificado=True):
        self.claims = {"email": email, "email_verified": verificado}


@pytest.mark.parametrize("token,passa", [
    (_Token("dono@example.com"), True),
    (_Token("DONO@example.com"), True),
    (_Token("outro@example.com"), False),
    (_Token("dono@example.com", verificado=False), False),
    (None, False),
])
def test_middleware_so_emails_permitidos(monkeypatch, token, passa):
    from fastmcp.exceptions import ToolError
    monkeypatch.setattr(auth, "get_access_token", lambda: token)
    mw = auth.SoEmailsPermitidos(["dono@example.com"])

    async def seguir(_ctx):
        return "ok"

    if passa:
        assert asyncio.run(mw.on_call_tool(None, seguir)) == "ok"
    else:
        with pytest.raises(ToolError):
            asyncio.run(mw.on_call_tool(None, seguir))
