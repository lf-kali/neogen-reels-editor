"""O servidor MCP de ponta a ponta, com cliente em memória, e os modos de proteção."""

import asyncio
import json
from dataclasses import replace

import pytest
from fastmcp import Client

from editor_reels import __version__, auth, estilos_legenda, server
from tests.conftest import TranscritorFalso


def _dados(res):
    return res.structured_content or json.loads(res.content[0].text)


def test_ferramentas_e_fluxo_pelo_mcp(ambiente):
    cfg, dir_pasta = ambiente
    mcp = server.criar_app(cfg, transcritor=TranscritorFalso())

    async def rodar():
        async with Client(mcp) as c:
            assert c.server_info.version == __version__ == "0.4.3"  # 0.4.3: camada_midia e frase no grafico_animado
            nomes = sorted(t.name for t in await c.list_tools())
            assert nomes == ["aplicar_cor", "aplicar_efeitos", "camada_html", "camada_logo", "camada_midia",
                             "camada_texto",
                             "compor", "cortar", "exportar", "fazer_capa", "grafico_animado", "legendar",
                             "listar_camadas", "remover_camada", "status", "transcrever", "tratar_audio"]
            assert "vêm SEMPRE do Kali" in mcp.instructions
            assert "fazer_capa" in mcp.instructions and "uma parada só" in mcp.instructions
            assert "compor" in mcp.instructions and "camadas_para_revisar" in mcp.instructions
            r = _dados(await c.call_tool("listar_camadas", {"pasta_id": dir_pasta.name}))
            assert r["camadas"] == []
            res = await c.call_tool("remover_camada", {"pasta_id": dir_pasta.name, "id": "c9",
                                                       "esperar_segundos": 30}, raise_on_error=False)
            assert _dados(res)["estado"] == "erro" and "c9" in _dados(res)["erro"]
            ferramentas = {t.name: t for t in await c.list_tools()}
            restaura = {n: set(ferramentas[n].input_schema["properties"]["restaurar"]["anyOf"][0]["items"]["enum"])
                        for n in ("camada_texto", "camada_logo", "camada_html", "camada_midia")}
            assert {"largura_max", "alinhamento", "z", "mescla", "opacidade"} <= restaura["camada_texto"]
            assert "texto" not in restaura["camada_texto"] and "cena" not in restaura["camada_html"]
            assert "mescla" not in restaura["camada_logo"] and "estatico_a_partir" in restaura["camada_html"]
            assert {"raio", "borda", "largura", "mescla"} <= restaura["camada_midia"]
            assert "arquivo" not in restaura["camada_midia"]
            esquema = json.dumps(ferramentas["grafico_animado"].input_schema)
            assert "A frase (gancho ou CTA)" in esquema and '"maxLength": 90' in esquema  # o tipo frase está no schema
            res = await c.call_tool("camada_texto", {"pasta_id": dir_pasta.name, "restaurar": ["texto"]},
                                    raise_on_error=False)
            assert res.is_error  # fora do enum: o próprio schema recusa
            legendar = ferramentas["legendar"]
            opcoes = legendar.input_schema["properties"]["estilo"]["anyOf"][0]["enum"]
            assert tuple(opcoes) == estilos_legenda.NOMES  # o app vê as opções no schema
            assert "neogen" in legendar.description and "impacto" in legendar.description
            margem = legendar.input_schema["properties"]["margem_inferior"]["anyOf"][0]
            assert (margem["minimum"], margem["maximum"]) == (180, 1300)
            assert "margem_inferior" in legendar.description and "560" in legendar.description and "712" in legendar.description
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
            assert "hoje@" in r["resultado"]["falas_montadas"]
            r = _dados(await c.call_tool("cortar", {
                "pasta_id": dir_pasta.name, "esperar_segundos": 120, "respiro_fim": 0.4,
                "trechos": [{"arquivo": "take1.mp4", "inicio": 0, "fim": 5.8}]}))
            assert r["estado"] == "concluido", r
            assert r["resultado"]["previa"].endswith("previa-cortes-v2.mp4")
            montagem = json.loads((dir_pasta / "_editor" / "montagem.json").read_text("utf-8"))
            assert montagem["opcoes"]["respiro_fim"] == 0.4
            r = _dados(await c.call_tool("aplicar_cor", {"pasta_id": dir_pasta.name, "esperar_segundos": 120,
                                                         "intensidade_lut": 0.5}))
            assert r["estado"] == "concluido", r
            assert r["resultado"]["previa"].endswith("previa-cor-v1.mp4")
            res = await c.call_tool("aplicar_cor", {"pasta_id": dir_pasta.name, "intensidade_lut": 2},
                                    raise_on_error=False)
            assert res.is_error  # fora de 0 a 1
            r = _dados(await c.call_tool("aplicar_efeitos", {
                "pasta_id": dir_pasta.name, "esperar_segundos": 120,
                "zooms": [{"inicio": 1.0, "fim": 2.0, "tipo": "seco"}]}))
            assert r["estado"] == "concluido", r
            assert r["resultado"]["zooms"] == 1
            res = await c.call_tool("aplicar_efeitos", {"pasta_id": dir_pasta.name,
                                                        "zooms": [{"inicio": 1, "fim": 2, "intensidade": 2}]},
                                    raise_on_error=False)
            assert res.is_error  # intensidade fora de 1.05 a 1.4
            r = _dados(await c.call_tool("tratar_audio", {"pasta_id": dir_pasta.name, "esperar_segundos": 120,
                                                          "clima": "animada", "so_voz": True}))
            assert r["estado"] == "concluido", r
            assert r["resultado"]["trilha"] is None and "TRILHAS_PASTA_ID" in r["resultado"]["avisos"][0]
            r = _dados(await c.call_tool("legendar", {"pasta_id": dir_pasta.name, "esperar_segundos": 120}))
            assert r["estado"] == "concluido", r
            r = _dados(await c.call_tool("legendar", {"pasta_id": dir_pasta.name, "esperar_segundos": 120,
                                                      "estilo": "caixa", "maiusculas": True}))
            assert r["estado"] == "concluido", r
            assert r["resultado"]["estilo"] == "caixa"
            assert "BorderStyle" in (dir_pasta / "_editor" / "legenda.ass").read_text("utf-8")
            assert ",3,14,0,2," in (dir_pasta / "_editor" / "legenda.ass").read_text("utf-8")
            res = await c.call_tool("legendar", {"pasta_id": dir_pasta.name, "estilo": "neon"}, raise_on_error=False)
            assert res.is_error  # fora do enum
            res = await c.call_tool("legendar", {"pasta_id": dir_pasta.name, "margem_inferior": 100},
                                    raise_on_error=False)
            assert res.is_error  # abaixo do mínimo
            r = _dados(await c.call_tool("legendar", {"pasta_id": dir_pasta.name, "esperar_segundos": 120,
                                                      "estilo": "neogen", "margem_inferior": 300}))
            assert r["estado"] == "concluido", r
            assert ",2,105,105,300,1" in (dir_pasta / "_editor" / "legenda.ass").read_text("utf-8")
            r = _dados(await c.call_tool("legendar", {"pasta_id": dir_pasta.name, "esperar_segundos": 30,
                                                      "posicao": "topo", "margem_inferior": 300}))
            assert r["estado"] == "erro" and "posicao='base'" in r["erro"]
            r = _dados(await c.call_tool("legendar", {
                "pasta_id": dir_pasta.name, "esperar_segundos": 120, "estilo": "neogen",
                "gancho": {"texto": "Bateria no fim?", "destaque": "fim", "duracao": 2},
                "cta": {"texto": "Chama no WhatsApp"}, "logo": True}))
            assert r["estado"] == "concluido", r
            assert set(r["resultado"]["textos"]) == {"gancho", "cta"}
            r = _dados(await c.call_tool("fazer_capa", {"pasta_id": dir_pasta.name, "esperar_segundos": 120,
                                                        "titulo": "Bateria no fim", "destaque": "fim"}))
            assert r["estado"] == "concluido", r
            assert r["resultado"]["folha_de_contato"].endswith("previa-capa-candidatos-v1.jpg")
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
    assert (dir_pasta / "capa.png").is_file() and (dir_pasta / "capa-frame.png").is_file()
    assert not list(dir_pasta.glob("previa-*"))  # a folha de contato saiu na limpeza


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


def test_tools_list_vai_para_o_log(ambiente, caplog):
    import logging
    cfg, _ = ambiente
    mcp = server.criar_app(cfg, transcritor=TranscritorFalso())

    async def listar():
        async with Client(mcp) as c:
            return await c.list_tools()

    with caplog.at_level(logging.INFO, logger="editor_reels"):
        asyncio.run(listar())
    assert any("tools/list: 17 ferramentas" in r.getMessage() and "aplicar_cor" in r.getMessage()
               for r in caplog.records)
