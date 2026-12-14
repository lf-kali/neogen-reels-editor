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


# Montagem real de 13/12/2026 (pasta 1xLWYfX-Jeh0BVnr20k9BAeuJQejQkPUQ, _editor/montagem.json),
# com a correção "Rios" → "Reels" usada no legendar.
MONTAGEM_13_12 = [
    ("Esse", 0.08, 0.7), ("é", 0.7, 0.8), ("um", 0.8, 0.86), ("teste", 0.86, 1.28), ("para", 1.28, 1.86),
    ("o", 1.86, 2.04), ("editor", 2.04, 2.04), ("de", 2.04, 2.28), ("reels", 2.28, 2.54), ("da", 2.54, 2.66),
    ("NeoGen.", 2.66, 3.08), ("Eu", 3.41, 3.63), ("vou", 3.63, 3.73), ("fazer", 3.73, 4.01), ("esse", 4.01, 4.25),
    ("take", 4.25, 4.61), ("e", 4.61, 5.03), ("mais", 5.03, 5.19), ("um.", 5.19, 5.39), ("Segundo", 5.72, 6.42),
    ("take", 6.42, 6.82), ("do", 6.82, 7.94), ("vídeo", 7.94, 8.1), ("experimental", 8.1, 8.64), ("de", 8.64, 9.06),
    ("Rios", 9.06, 9.28), ("da", 9.28, 9.4), ("NeoGen,", 9.4, 9.8), ("vamos", 10.13, 10.29), ("ver", 10.29, 10.63),
    ("o", 10.63, 11.11), ("que", 11.11, 11.21), ("o", 11.21, 11.79), ("conector", 11.79, 12.17),
    ("está", 12.17, 12.37), ("realmente", 12.37, 12.69), ("conseguindo", 12.69, 13.07), ("fazer.", 13.07, 13.29),
]


def test_caso_real_13_12_quebra_depois_da_virgula_e_mantem_as_outras_linhas():
    palavras = legenda.aplicar_correcoes([w(*x) for x in MONTAGEM_13_12], [{"de": "Rios", "para": "Reels"}])
    assert _textos(palavras) == [
        "Esse é um teste", "para o editor de reels", "da NeoGen.", "Eu vou fazer esse take", "e mais um.",
        "Segundo take", "do vídeo experimental",
        "de Reels da NeoGen,", "vamos ver",  # antes: "de Reels da NeoGen, vamos" / "ver o que o conector"
        "o que o conector", "está realmente", "conseguindo fazer.",
    ]


def _com_pausas(itens):
    """Palavras de 0,3 s coladas; um número no meio é uma pausa em segundos."""
    t, saida = 0.0, []
    for x in itens:
        if isinstance(x, float):
            t += x
            continue
        saida.append(w(x, round(t, 2), round(t + 0.3, 2)))
        t += 0.3
    return saida


def test_palavra_depois_da_virgula_nao_fica_no_fim_da_linha_antes_de_pausa_longa():
    palavras = _com_pausas(["Teste", "da", "NeoGen,", "vamos", 0.6, "ver", "o", "conector."])
    assert _textos(palavras) == ["Teste da NeoGen,", "vamos ver o conector."]


def test_palavra_de_ligacao_entre_pausas_longas_vai_para_a_frase_seguinte():
    palavras = _com_pausas(["Vou", "trocar", "a", "tela", 0.6, "e", 0.6, "depois", "testar."])
    assert _textos(palavras) == ["Vou trocar a tela", "e depois testar."]


def test_palavra_de_ligacao_sozinha_nao_puxa_a_anterior_para_terminar_nela():
    est = Legenda(max_caracteres=14, max_palavras=3, max_duracao=1.5)
    palavras = [w("ver", 0, 0.6), w("take", 0.6, 1.2), w("e", 1.2, 1.8), w("vamos", 2.6, 2.9),
                w("take", 2.9, 3.2), w("de", 3.2, 3.5), w("novo.", 3.5, 3.8)]
    # Antes saía "take e": a palavra sozinha puxava a última da frase anterior e a frase terminava em "e".
    # Aqui o "e" não cabe em nenhuma vizinha (passaria de 1,5 s), então fica sozinho.
    assert _textos(palavras, est) == ["ver take", "e", "vamos take", "de novo."]


def test_palavra_sozinha_nao_junta_com_a_seguinte_se_ela_termina_em_ligacao():
    palavras = [w("conector", 0, 1.0), w("tela;", 1.05, 1.65), w("NeoGen?", 1.65, 1.75),
                w("pela", 1.75, 2.75), w("vídeo", 3.25, 4.25)]
    for t in _textos(palavras)[:-1]:
        if len(t.split()) > 1:
            assert t.split()[-1] not in legenda.PALAVRAS_LIGACAO, _textos(palavras)
