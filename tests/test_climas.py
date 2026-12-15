"""Moods de trilha do tratar_audio: uma lista só (config.CLIMAS) para o schema, a validação e a escolha da pasta."""

import asyncio
import subprocess

import pytest
from fastmcp import Client

from editor_reels import cortes, pastas, pipeline, server
from editor_reels.config import CLIMAS
from tests.conftest import TranscritorFalso

MOODS = ("animada", "tranquila", "tensa", "divertida", "urbana", "tecnologica", "inspiradora")


def _drive_trilhas(cfg, subpastas):
    """Pasta Trilhas falsa (Drive local), com uma música por subpasta, inclusive efeitos."""
    raiz = cfg.pasta_local_raiz / "Trilhas"
    for sub in subpastas:
        (raiz / sub).mkdir(parents=True)
        (raiz / sub / f"musica-{sub}.mp3").write_bytes(b"audio")
    return lambda: pastas.abrir(cfg, "Trilhas")


def test_lista_tem_os_7_moods_e_nao_tem_efeitos():
    assert tuple(CLIMAS) == MOODS
    assert "efeitos" not in CLIMAS
    assert all(CLIMAS[m] for m in MOODS)  # cada mood tem a linha de uso


@pytest.mark.parametrize("clima", MOODS)
def test_cada_mood_pega_a_musica_da_propria_subpasta(ambiente, tmp_path, clima):
    cfg, _ = ambiente
    abrir = _drive_trilhas(cfg, (*MOODS, "efeitos"))
    local, nome, aviso = pipeline._baixar_trilha(abrir, clima, None, tmp_path)
    assert nome == f"musica-{clima}.mp3" and aviso is None and local.is_file()


def test_subpasta_fora_da_lista_nunca_e_sorteada(ambiente, tmp_path):
    cfg, _ = ambiente
    abrir = _drive_trilhas(cfg, ("efeitos", "outra-coisa"))  # sem a subpasta do clima pedido
    for clima in MOODS:
        local, nome, aviso = pipeline._baixar_trilha(abrir, clima, None, tmp_path)
        assert local is None and nome is None and clima in aviso and "só com a voz" in aviso


def test_mood_novo_de_ponta_a_ponta_com_subpasta_vazia_segue_so_com_a_voz(ambiente):
    cfg, dir_pasta = ambiente
    pasta = pastas.abrir(cfg, dir_pasta.name)
    pipeline.transcrever(cfg, pasta, TranscritorFalso(), lambda _: None)
    pipeline.cortar(cfg, pasta, [cortes.Trecho("take1.mp4", 0.0, 5.8)], cortes.Opcoes(), "preencher",
                    lambda _: None)
    raiz = cfg.pasta_local_raiz / "Trilhas"
    (raiz / "urbana").mkdir(parents=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=220:duration=3",
                    str(raiz / "urbana" / "corre.wav")], check=True)
    (raiz / "divertida").mkdir()  # existe, mas vazia
    abrir = lambda: pastas.abrir(cfg, "Trilhas")  # noqa: E731
    r = pipeline.tratar_audio(cfg, pasta, lambda _: None, abrir, clima="urbana")
    assert r["trilha"] == "corre.wav" and r["clima"] == "urbana" and "avisos" not in r
    r = pipeline.tratar_audio(cfg, pasta, lambda _: None, abrir, clima="divertida")
    assert r["trilha"] is None and "divertida" in r["avisos"][0]


@pytest.mark.parametrize("clima", ["efeitos", "festa"])
def test_pipeline_recusa_clima_fora_da_lista(ambiente, clima):
    cfg, dir_pasta = ambiente
    pasta = pastas.abrir(cfg, dir_pasta.name)
    with pytest.raises(ValueError, match="não existe") as erro:
        pipeline.tratar_audio(cfg, pasta, lambda _: None, None, clima=clima)
    assert all(m in str(erro.value) for m in MOODS)  # a mensagem lista as opções


def test_schema_do_mcp_bate_com_a_lista_e_recusa_o_resto(ambiente):
    cfg, dir_pasta = ambiente
    mcp = server.criar_app(cfg, transcritor=TranscritorFalso())

    async def rodar():
        async with Client(mcp) as c:
            t = next(t for t in await c.list_tools() if t.name == "tratar_audio")
            assert tuple(t.input_schema["properties"]["clima"]["anyOf"][0]["enum"]) == tuple(CLIMAS)
            assert all(f"- {m}: {CLIMAS[m]}" in t.description for m in MOODS)
            for clima in ("efeitos", "festa"):
                res = await c.call_tool("tratar_audio", {"pasta_id": dir_pasta.name, "clima": clima},
                                        raise_on_error=False)
                assert res.is_error, clima
            for clima in MOODS:  # passam pelo schema; o trabalho falha só porque a pasta não foi cortada
                res = await c.call_tool("tratar_audio", {"pasta_id": dir_pasta.name, "clima": clima,
                                                         "esperar_segundos": 30})
                r = res.structured_content
                assert r["estado"] == "erro" and "cortar" in r["erro"], (clima, r)

    asyncio.run(rodar())
