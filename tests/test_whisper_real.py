"""Teste com o faster-whisper de verdade. Só roda com WHISPER_TESTE=1, porque
baixa o modelo (o Dockerfile já embute o modelo na imagem)."""

import os

import pytest

from editor_reels.transcricao import Transcritor

pytestmark = pytest.mark.skipif(os.environ.get("WHISPER_TESTE") != "1", reason="defina WHISPER_TESTE=1")


def test_transcreve_sem_quebrar(tmp_path):
    from tests.conftest import gerar_take
    take = tmp_path / "tom.mp4"
    gerar_take(take, 320, 568, 3)
    t = Transcritor(os.environ.get("WHISPER_MODELO", "tiny"), os.environ.get("WHISPER_PASTA", ""))
    r = t.transcrever(take)
    assert r["duracao"] > 2.5 and isinstance(r["palavras"], list)
