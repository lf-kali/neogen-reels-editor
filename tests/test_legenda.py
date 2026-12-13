import re

from editor_reels import legenda
from editor_reels.config import Legenda


def w(p, i, f):
    return {"p": p, "i": i, "f": f}


def test_frases_curtas_quebram_em_pontuacao_e_tamanho():
    palavras = [w("Três", 0, 0.3), w("sinais", 0.35, 0.7), w("de", 0.75, 0.8), w("bateria", 0.85, 1.3),
                w("no", 1.35, 1.45), w("fim.", 1.5, 1.9), w("O", 2.0, 2.1), w("primeiro", 2.15, 2.6)]
    fr = legenda.frases(palavras, Legenda())
    textos = [" ".join(x["p"] for x in f["palavras"]) for f in fr]
    assert textos[0].endswith("fim.") or len(textos[0]) <= Legenda().max_caracteres
    assert all(len(t) <= Legenda().max_caracteres for t in textos)
    assert textos[-1] == "O primeiro"
    for a, b in zip(fr, fr[1:]):
        assert a["f"] <= b["i"]  # nunca duas frases ao mesmo tempo


def test_correcoes_trocam_e_apagam():
    palavras = [w("Chama", 0, 1), w("a", 1, 2), w("NeoJen.", 2, 3), w("tipo", 3, 4)]
    saida = legenda.aplicar_correcoes(palavras, [{"de": "neojen", "para": "NeoGen"}, {"de": "tipo", "para": ""}])
    assert [x["p"] for x in saida] == ["Chama", "a", "NeoGen."]


def test_ass_usa_cores_e_areas_livres():
    est = Legenda()
    ass = legenda.gerar_ass(legenda.frases([w("Oi", 0, 0.5)], est), est)
    estilo = next(l for l in ass.splitlines() if l.startswith("Style: NeoGen"))
    campos = estilo.split(",")
    assert campos[3] == "&H00F6FAFC"  # #FCFAF6 em BGR
    assert campos[5] == "&H00181A1B"  # #1B1A18
    margem_l, margem_r, margem_v = int(campos[19]), int(campos[20]), int(campos[21])
    assert margem_l >= 60 and margem_r >= 60 and margem_v >= 340
    assert "PlayResY: 1920" in ass


def test_cor_invalida_da_erro():
    import pytest
    with pytest.raises(ValueError):
        legenda._ass_cor("azul")


def test_destaque_de_palavra_gera_um_evento_por_palavra():
    est = Legenda()
    fr = legenda.frases([w("Chame", 0, 0.4), w("agora", 0.45, 0.9)], est)
    ass = legenda.gerar_ass(fr, est, destacar_palavra=True)
    assert len(re.findall(r"^Dialogue:", ass, re.M)) == 2


def test_srt():
    srt = legenda.gerar_srt(legenda.frases([w("Oi", 1.0, 1.5)], Legenda()))
    assert srt.startswith("1\n00:00:01,000 --> 00:00:01,750\nOi")
