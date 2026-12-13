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


def _fala(texto, inicio=0.5):
    """Tempos parecidos com os do faster-whisper: palavra longa dura mais, pausa depois do ponto."""
    t, saida = inicio, []
    for p in texto.split():
        d = 0.12 + 0.04 * len(p)
        saida.append(w(p, round(t, 2), round(t + d, 2)))
        t += d + 0.06 + (0.3 if p.endswith(".") else 0)
    return saida


def _textos(palavras, est=Legenda()):
    return [" ".join(x["p"] for x in f["palavras"]) for f in legenda.frases(palavras, est)]


def test_caso_real_nao_separa_artigo_nem_nome():
    textos = _textos(_fala("Esse é um teste para o editor de Reels da NeoGen. Eu vou fazer esse take e mais um."))
    assert textos == ["Esse é um teste", "para o editor de Reels", "da NeoGen.", "Eu vou fazer esse take", "e mais um."]


def test_frase_nunca_termina_em_palavra_de_ligacao():
    ligacao = {"da", "de", "do", "o", "a", "e", "que", "pra", "para", "um", "uma", "no", "na", "em", "com"}
    for texto in ("Esse é um teste para o editor de Reels da NeoGen. Eu vou fazer esse take e mais um.",
                  "A tela do celular que caiu no chão quebrou e a bateria da Samsung que eu troquei"):
        for t in _textos(_fala(texto))[:-1]:
            assert re.sub(r"[^\wà-ú]", "", t.split()[-1].lower()) not in ligacao, t


def test_palavra_sozinha_pega_a_ultima_da_frase_anterior():
    assert _textos(_fala("Hoje eu trouxe três dicas rápidas.")) == ["Hoje eu trouxe três", "dicas rápidas."]


def test_palavra_sozinha_junta_com_a_vizinha_quando_cabe():
    palavras = [w("Olha", 0.0, 0.3), w("isso", 0.9, 1.2), w("aqui.", 1.25, 1.6)]  # pausa de 0.6 s depois de "Olha"
    assert _textos(palavras) == ["Olha isso aqui."]


def test_ajustes_respeitam_os_limites():
    est = Legenda()
    for f in legenda.frases(_fala("Esse é um teste para o editor de Reels da NeoGen. Eu vou fazer esse take e mais um."), est):
        texto = " ".join(x["p"] for x in f["palavras"])
        assert len(texto) <= est.max_caracteres and len(f["palavras"]) <= est.max_palavras
        assert f["palavras"][-1]["f"] - f["palavras"][0]["i"] <= est.max_duracao


def test_palavra_de_ligacao_levada_nao_estoura_o_limite():
    est = Legenda()
    for f in legenda.frases(_fala("pra a pra que desconfortavelmente sim"), est):
        assert len(" ".join(x["p"] for x in f["palavras"])) <= est.max_caracteres
