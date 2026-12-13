from editor_reels import cortes
from editor_reels.cortes import Opcoes, Trecho


def w(p, i, f):
    return {"p": p, "i": i, "f": f}


def test_e_verbo_fica_e_vicio_solto_sai():
    opc = Opcoes()
    verbo = [w("isso", 0.0, 0.3), w("é", 0.32, 0.4), w("fácil", 0.42, 0.8)]
    assert not cortes.eh_vicio(verbo, 1, opc)
    solto = [w("então", 0.0, 0.3), w("é", 0.8, 1.0), w("a", 1.5, 1.6)]
    assert cortes.eh_vicio(solto, 1, opc)
    hesitando = [w("é...", 0.0, 0.4), w("bateria", 0.42, 0.8)]
    assert cortes.eh_vicio(hesitando, 0, opc)


def test_tipo_substantivo_fica():
    opc = Opcoes()
    frase = [w("esse", 0.0, 0.2), w("tipo", 0.22, 0.5), w("de", 0.52, 0.6), w("tela", 0.62, 0.9)]
    assert not cortes.eh_vicio(frase, 1, opc)
    muleta = [w("tava", 0.0, 0.3), w("tipo,", 0.6, 0.9), w("quente", 1.2, 1.5)]
    assert cortes.eh_vicio(muleta, 1, opc)


def test_vicio_sempre_e_extras():
    opc = Opcoes(vicios_extras=["assim"])
    assert cortes.eh_vicio([w("Ãh,", 0, 0.3)], 0, opc)
    assert cortes.eh_vicio([w("assim", 0, 0.3)], 0, opc)


def test_planejar_tira_silencio_e_remapeia_tempo():
    palavras = {"a.mp4": [w("um", 1.0, 1.3), w("dois", 1.35, 1.6), w("três", 3.0, 3.4)]}
    clipes, saida = cortes.planejar([Trecho("a.mp4", 0.0, 5.0)], palavras, Opcoes())
    assert len(clipes) == 2  # a pausa de 1.4 s entre "dois" e "três" saiu
    # 0.08 s antes da fala e 0.25 s depois da última palavra de cada pedaço.
    assert clipes[0].inicio == 0.92 and clipes[0].fim == 1.85
    assert clipes[1].inicio == 2.92 and clipes[1].fim == 3.65
    assert [p["p"] for p in saida] == ["um", "dois", "três"]
    assert saida[0]["i"] == 0.08
    assert abs(saida[2]["i"] - (0.93 + 0.08)) < 0.002  # "três" começa logo depois do 1º clipe


def test_respiro_fim_configuravel_e_padroes():
    opc = Opcoes()
    assert (opc.respiro_inicio, opc.respiro_fim) == (0.08, 0.25)
    palavras = {"a.mp4": [w("oi", 1.0, 1.3), w("tchau", 3.0, 3.4)]}
    clipes, _ = cortes.planejar([Trecho("a.mp4", 0.0, 5.0)], palavras, Opcoes(respiro_fim=0.4))
    assert [(c.inicio, c.fim) for c in clipes] == [(0.92, 1.7), (2.92, 3.8)]


def test_respiro_fim_nao_passa_do_fim_do_trecho():
    palavras = {"a.mp4": [w("oi", 1.0, 1.3), w("tchau", 1.4, 1.9)]}
    clipes, _ = cortes.planejar([Trecho("a.mp4", 0.5, 2.0)], palavras, Opcoes())
    assert clipes[-1].fim == 2.0


def test_respiro_fim_nao_invade_a_proxima_palavra():
    # Pausa de 0.4 s, maior que silencio_min, mas a folga de 0.5 s já cobre a pausa inteira:
    # não sobra silêncio para tirar e nenhum pedaço repete áudio do outro.
    palavras = {"a.mp4": [w("oi", 1.0, 1.3), w("tchau", 1.7, 2.0)]}
    clipes, saida = cortes.planejar([Trecho("a.mp4", 0.0, 3.0)], palavras, Opcoes(respiro_fim=0.5))
    for a, b in zip(clipes, clipes[1:]):
        assert a.fim <= b.inicio
    assert [p["p"] for p in saida] == ["oi", "tchau"]
    # Com folga normal, o pedaço de "oi" termina antes de "tchau" começar.
    clipes, _ = cortes.planejar([Trecho("a.mp4", 0.0, 3.0)], palavras, Opcoes())
    assert len(clipes) == 2 and clipes[0].fim <= 1.7 and clipes[0].fim <= clipes[1].inicio


def test_pausa_curta_nao_corta_mesmo_com_respiro_fim_maior():
    palavras = {"a.mp4": [w("oi", 1.0, 1.3), w("tudo", 1.5, 1.8), w("bem", 1.85, 2.1)]}
    clipes, _ = cortes.planejar([Trecho("a.mp4", 0.0, 3.0)], palavras, Opcoes())
    assert [(c.inicio, c.fim) for c in clipes] == [(0.92, 2.35)]


def test_respiro_fim_nao_entra_no_vicio_removido():
    # "ãh" logo depois de "oi": a folga de "oi" para no começo do vício.
    palavras = {"a.mp4": [w("oi", 1.0, 1.3), w("ãh", 1.4, 1.7), w("tchau", 2.5, 2.9)]}
    clipes, saida = cortes.planejar([Trecho("a.mp4", 0.0, 4.0)], palavras, Opcoes())
    assert clipes[0].fim == 1.4
    assert all(not (c.inicio < 1.55 < c.fim) for c in clipes)  # o meio do vício não aparece
    assert [p["p"] for p in saida] == ["oi", "tchau"]


def test_so_vicios_mantem_a_fala_inteira_antes_do_vicio():
    palavras = {"a.mp4": [w("oi", 0.2, 0.45), w("ãh", 0.5, 0.8), w("tchau", 2.0, 2.3)]}
    clipes, _ = cortes.planejar([Trecho("a.mp4", 0.0, 3.0)], palavras, Opcoes(remover_silencios=False))
    assert clipes[0].fim == 0.5  # corta no começo do vício, nunca antes do fim de "oi"


def test_sem_remover_silencio_mantem_trecho_inteiro():
    palavras = {"a.mp4": [w("um", 1.0, 1.3), w("três", 3.0, 3.4)]}
    clipes, _ = cortes.planejar([Trecho("a.mp4", 0.5, 4.0)], palavras,
                                Opcoes(remover_silencios=False, remover_vicios=False))
    assert [(c.inicio, c.fim) for c in clipes] == [(0.5, 4.0)]


def test_so_vicios_pula_o_vicio_sem_cortar_pausas():
    palavras = {"a.mp4": [w("ãh", 0.5, 0.8), w("oi", 2.0, 2.3)]}
    clipes, saida = cortes.planejar([Trecho("a.mp4", 0.0, 3.0)], palavras,
                                    Opcoes(remover_silencios=False))
    assert [(c.inicio, c.fim) for c in clipes] == [(0.0, 0.5), (0.8, 3.0)]
    assert [p["p"] for p in saida] == ["oi"]


def test_trecho_sem_fala_entra_inteiro():
    clipes, saida = cortes.planejar([Trecho("mãos.mp4", 2.0, 4.0)], {}, Opcoes())
    assert [(c.inicio, c.fim) for c in clipes] == [(2.0, 4.0)] and saida == []


def test_trecho_invertido_da_erro():
    import pytest
    with pytest.raises(ValueError):
        cortes.planejar([Trecho("a.mp4", 3.0, 1.0)], {}, Opcoes())


def test_um_e_artigo_nao_vicio():
    assert not cortes.eh_vicio([w("um", 0, 0.2)], 0, Opcoes())


def test_respiro_inicio_nao_traz_o_fim_do_vicio_colado():
    # "ãh" removido colado em "tchau": a folga antes de "tchau" para no fim do vício.
    palavras = {"a.mp4": [w("oi", 1.0, 1.3), w("ãh", 1.3, 1.5), w("tchau", 1.5, 1.8)]}
    clipes, saida = cortes.planejar([Trecho("a.mp4", 0.0, 3.0)], palavras, Opcoes())
    assert [(c.inicio, c.fim) for c in clipes] == [(0.92, 1.3), (1.5, 2.05)]
    assert [p["p"] for p in saida] == ["oi", "tchau"]


def test_vicio_no_comeco_nao_volta_pela_folga():
    palavras = {"a.mp4": [w("ãh", 0.5, 0.8), w("oi", 0.8, 1.1)]}
    clipes, _ = cortes.planejar([Trecho("a.mp4", 0.0, 2.0)], palavras, Opcoes())
    assert clipes[0].inicio == 0.8


def test_vicio_curtinho_colado_sai_do_audio():
    palavras = {"a.mp4": [w("oi", 1.0, 1.3), w("ãh", 1.3, 1.35), w("tchau", 1.35, 1.8)]}
    clipes, _ = cortes.planejar([Trecho("a.mp4", 0.0, 3.0)], palavras, Opcoes())
    assert [(c.inicio, c.fim) for c in clipes] == [(0.92, 1.3), (1.35, 2.05)]


def test_palavra_dentro_de_outra_nao_encurta_o_pedaco():
    palavras = {"a.mp4": [w("longa", 1.0, 3.0), w("x", 1.5, 1.8)]}
    clipes, saida = cortes.planejar([Trecho("a.mp4", 0.0, 4.0)], palavras, Opcoes(remover_vicios=False))
    assert len(clipes) == 1 and clipes[0].fim >= 3.0
    assert [p["p"] for p in saida] == ["longa", "x"]
