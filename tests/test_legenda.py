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
    assert margem_l >= 65 and margem_r >= 65  # lados da Meta
    assert margem_v == legenda.MARGEM_BASE == 560  # base: padrão do Kali (0.3.4), dentro da faixa dos botões
    anuncio = legenda.gerar_ass(legenda.frases([w("Oi", 0, 0.5)], est), est, margem_inferior=legenda.MARGEM_META)
    assert int(next(l for l in anuncio.splitlines() if l.startswith("Style: NeoGen")).split(",")[21]) >= 672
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


# ------------------------------------------------------------------ estilos (parâmetro estilo)

from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

from editor_reels import estilos_legenda, marca  # noqa: E402

SNAPSHOTS = Path(__file__).parent / "snapshots"
# Mesma fala usada para gravar os snapshots: tem chaves, artigo, pausa e duas frases.
FALA_SNAPSHOT = [w("Hoje", 0.5, 0.8), w("eu", 0.85, 0.95), w("troco", 1.0, 1.4), w("a", 1.45, 1.5),
                 w("tela", 1.55, 1.9), w("{do}", 1.95, 2.2), w("iPhone.", 2.25, 2.8),
                 w("Chama", 3.6, 3.9), w("a", 3.95, 4.0), w("NeoGen!", 4.05, 4.6)]


def _eventos(ass, estilo="NeoGen"):
    """Eventos de texto (a caixa do estilo caixa fica no estilo NeoGenCaixa, numa camada de baixo)."""
    return [l for l in ass.splitlines() if l.startswith("Dialogue:") and l.split(",")[3] == estilo]


def _cs(tempo):
    h, m, s = tempo.split(":")
    return round((int(h) * 3600 + int(m) * 60 + float(s)) * 100)


@pytest.mark.parametrize("posicao", ["base", "centro", "topo"])
@pytest.mark.parametrize("maiusculas", [False, True])
@pytest.mark.parametrize("destacar", [False, True])
def test_sem_estilo_sai_igual_ao_editor_antes_dos_estilos(posicao, maiusculas, destacar):
    est = Legenda()
    ass = legenda.gerar_ass(legenda.frases(FALA_SNAPSHOT, est), est, posicao, maiusculas, destacar)
    nome = f"atual-{posicao}-{'mai' if maiusculas else 'min'}-{'dest' if destacar else 'sem'}.ass"
    assert ass == (SNAPSHOTS / nome).read_text("utf-8")


@pytest.mark.parametrize("estilo", estilos_legenda.NOMES)
def test_snapshot_de_cada_estilo(estilo):
    est = legenda.limites(Legenda(), estilo)
    ass = legenda.gerar_ass(legenda.frases(FALA_SNAPSHOT, est), est, estilo=estilo)
    assert ass == (SNAPSHOTS / f"estilo-{estilo}.ass").read_text("utf-8")


def test_hex_para_ass_inverte_cor_e_alfa():
    assert legenda.hex_para_ass("#FFC800") == "&H0000C8FF"
    assert legenda.hex_para_ass("#1F4FC8") == "&H00C84F1F"
    assert legenda.hex_para_ass("#1F4FC8", 0.9) == "&H1AC84F1F"  # 10% transparente = 0x1A
    assert legenda.hex_para_ass("#000000", 0.0) == "&HFF000000"
    assert legenda.hex_para_ass("ffc93c", 0.5) == "&H803CC9FF"
    with pytest.raises(ValueError):
        legenda.hex_para_ass("#FFC800", 1.2)
    with pytest.raises(ValueError):
        legenda.hex_para_ass("amarelo")


def test_tempo_ass_arredonda_em_vez_de_truncar():
    assert legenda._tempo_ass(1.239) == "0:00:01.24"
    assert legenda._tempo_ass(1.234) == "0:00:01.23"
    assert legenda._tempo_ass(59.999) == "0:01:00.00"
    assert legenda._tempo_ass(3725.5) == "1:02:05.50"


def test_frases_seguidas_nao_tem_buraco_nem_se_sobrepoem():
    # Fala corrida: a segunda frase começa 20 ms depois do fim da primeira (o padrão de frases()).
    est = legenda.limites(Legenda(), "neogen")
    fr = legenda.frases(_fala("Esse é o primeiro sinal. Depois vem o segundo sinal da bateria."), est)
    for estilo in estilos_legenda.NOMES:
        eventos = _eventos(legenda.gerar_ass(fr, est, estilo=estilo))
        tempos = [(_cs(e.split(",")[1]), _cs(e.split(",")[2])) for e in eventos]
        for (_, fim), (ini, _) in zip(tempos, tempos[1:]):
            assert ini >= fim, estilo  # nunca duas linhas ao mesmo tempo
            assert ini == fim or ini - fim > 5, estilo  # buraco de até 50 ms fecha; pausa de verdade fica
    # "sinal" -> "da": as frases encostam (20 ms em frases()), então os eventos ficam contíguos.
    fins = {_cs(e.split(",")[2]) for e in _eventos(legenda.gerar_ass(fr, est, estilo="classico"))}
    inicios = {_cs(e.split(",")[1]) for e in _eventos(legenda.gerar_ass(fr, est, estilo="classico"))}
    assert round(fr[2]["i"] * 100) in fins & inicios


def test_frase_curta_nao_passa_por_cima_da_seguinte():
    fr = legenda.frases([w("Pronto.", 0.0, 0.1), w("Agora", 0.15, 0.5), w("vai.", 0.55, 0.9)], Legenda())
    eventos = _eventos(legenda.gerar_ass(fr, Legenda(), estilo="classico"))
    tempos = [(_cs(e.split(",")[1]), _cs(e.split(",")[2])) for e in eventos]
    assert all(a[1] <= b[0] for a, b in zip(tempos, tempos[1:]))


def test_escape_de_chaves_barra_e_quebra_de_linha():
    assert legenda.escapar_texto("{tag}") == "(tag)"
    assert legenda.escapar_texto("a\\Nb") == "a/Nb"
    assert legenda.escapar_texto("linha1\nlinha2") == "linha1\\Nlinha2"
    ass = legenda.gerar_ass([{"i": 0, "f": 1, "palavras": [w("{\\b1}oi", 0, 1)]}], Legenda(), estilo="classico")
    assert _eventos(ass)[0].endswith(",(/b1)oi")


def test_destaque_tres_palavras_gera_tres_eventos_com_uma_so_colorida():
    fr = [{"i": 0.0, "f": 1.2, "palavras": [w("Troca", 0.0, 0.4), w("de", 0.45, 0.6), w("tela", 0.65, 1.2)]}]
    eventos = _eventos(legenda.gerar_ass(fr, Legenda(), estilo="neogen"))
    assert len(eventos) == 3
    amarelo = legenda._cor_tag(marca.AMARELO_SOL)
    for k, e in enumerate(eventos):
        texto = e.split(",", 9)[9]
        assert texto.count(amarelo) == 1
        assert re.sub(r"\{[^}]*\}", "", texto) == "Troca de tela"
        assert ["Troca", "de", "tela"][k] in texto.split(amarelo + "}")[1].split("{")[0]
    tempos = [(_cs(e.split(",")[1]), _cs(e.split(",")[2])) for e in eventos]
    assert tempos == [(0, 45), (45, 65), (65, 120)]  # pausas curtas: o destaque passa direto, sem piscar


def test_silencio_entre_palavras_fica_sem_destaque():
    fr = [{"i": 0.0, "f": 1.6, "palavras": [w("Olha", 0.0, 0.4), w("isso", 0.9, 1.3)]}]
    eventos = _eventos(legenda.gerar_ass(fr, Legenda(), estilo="caixa"))
    amarelo = legenda._cor_tag(marca.AMARELO_SOL)
    assert [amarelo in e for e in eventos] == [True, False, True, False]
    assert [e.split(",")[1] for e in eventos] == ["0:00:00.00", "0:00:00.40", "0:00:00.90", "0:00:01.30"]


def test_animacao_so_no_primeiro_evento_da_frase():
    fr = [{"i": 0.0, "f": 1.2, "palavras": [w("Troca", 0.0, 0.4), w("de", 0.45, 0.6), w("tela", 0.65, 1.2)]}]
    pop = _eventos(legenda.gerar_ass(fr, Legenda(), estilo="neogen"))
    assert "\\t(0,90,\\fscx100\\fscy100)" in pop[0] and not any("\\fscx" in e for e in pop[1:])
    assert all("\\r" not in e for e in pop)  # \r desfaria o pop no meio da linha
    fade = _eventos(legenda.gerar_ass(fr, Legenda(), estilo="caixa"))
    assert "\\fad(80,0)" in fade[0] and not any("\\fad" in e for e in fade[1:])
    classico = _eventos(legenda.gerar_ass(fr, Legenda(), estilo="classico"))
    assert len(classico) == 1 and "{" not in classico[0]  # sem destaque e sem animação


def test_estilo_caixa_usa_borda_3_com_cor_no_outline():
    ass = legenda.gerar_ass(legenda.frases([w("Oi", 0, 0.5)], Legenda()), Legenda(), estilo="caixa")
    campos = next(l for l in ass.splitlines() if l.startswith("Style:")).split(",")
    assert campos[1] == "Inter" and campos[15] == "3"
    assert campos[5] == legenda.hex_para_ass(marca.AZUL, 0.9)


def test_impacto_maiusculas_e_duas_palavras_por_frase():
    est = legenda.limites(Legenda(), "impacto")
    fr = legenda.frases(_fala("Bateria estufada é perigo de verdade, então desliga agora."), est)
    assert all(len(f["palavras"]) <= 2 for f in fr)
    eventos = _eventos(legenda.gerar_ass(fr, est, estilo="impacto"))
    assert all(re.sub(r"\{[^}]*\}", "", e.split(",", 9)[9]).isupper() for e in eventos)
    # maiusculas passado explicitamente vale por cima do estilo
    eventos = _eventos(legenda.gerar_ass(fr, est, maiusculas=False, estilo="impacto"))
    assert "Bateria" in eventos[0]


def test_parametros_explicitos_valem_por_cima_do_estilo():
    fr = legenda.frases([w("Chame", 0, 0.4), w("agora", 0.45, 0.9)], Legenda())
    assert len(_eventos(legenda.gerar_ass(fr, Legenda(), destacar_palavra=False, estilo="neogen"))) == 1
    com = _eventos(legenda.gerar_ass(fr, Legenda(), destacar_palavra=True, estilo="classico"))
    assert len(com) == 3 and legenda._cor_tag(estilos_legenda.DESTAQUE_PADRAO) in com[0]
    topo = legenda.gerar_ass(fr, Legenda(), posicao="topo", estilo="neogen")
    campos = next(l for l in topo.splitlines() if l.startswith("Style:")).split(",")
    assert campos[18] == "8" and int(campos[21]) >= 269


def test_estilo_desconhecido_da_erro():
    with pytest.raises(ValueError, match="Estilo desconhecido"):
        legenda.gerar_ass([], Legenda(), estilo="neon")


def test_estilos_respeitam_areas_livres():
    for estilo in estilos_legenda.NOMES:
        for posicao, minimo in (("base", legenda.MARGEM_BASE), ("topo", 269)):
            ass = legenda.gerar_ass([], Legenda(), posicao=posicao, estilo=estilo)
            campos = next(l for l in ass.splitlines() if l.startswith("Style:")).split(",")
            assert int(campos[19]) >= 65 and int(campos[20]) >= 65 and int(campos[21]) >= minimo


def test_caixa_sai_inteira_numa_camada_de_baixo():
    # Uma caixa por frase, do início ao fim dela, sem destaque (senão a libass desenha uma caixa por trecho
    # de cor e as caixas semitransparentes se sobrepõem em faixas); o texto com destaque vai por cima.
    est = Legenda()
    fr = legenda.frases(FALA_SNAPSHOT, est)
    ass = legenda.gerar_ass(fr, est, estilo="caixa")
    caixas = _eventos(ass, "NeoGenCaixa")
    textos = _eventos(ass)
    assert len(caixas) == len(fr)
    assert all(c.startswith("Dialogue: 0,") and "\\1c" not in c and "\\fad(80,0)" in c for c in caixas)
    assert all(t.startswith("Dialogue: 1,") for t in textos)
    estilos = {l.split(",")[0]: l.split(",") for l in ass.splitlines() if l.startswith("Style:")}
    caixa, texto = estilos["Style: NeoGenCaixa"], estilos["Style: NeoGen"]
    assert caixa[3].startswith("&HFF") and caixa[15] == "3" and caixa[16] == "14"  # texto invisível, caixa com respiro
    assert texto[15] == "1" and texto[16] == "0"  # texto sem borda
    for campo in (1, 2, 7, 18, 19, 20, 21):  # mesma fonte, tamanho, negrito, alinhamento e margens: ficam alinhados
        assert caixa[campo] == texto[campo]


# ------------------------------------------------------------------ margem_inferior (0.3.3)


def _margem_v(ass: str, nome: str = "NeoGen") -> int:
    linha = next(l for l in ass.splitlines() if l.startswith(f"Style: {nome},"))
    campos = linha[len("Style: "):].split(",")
    return int(campos[21])


@pytest.mark.parametrize("estilo", [None, "neogen", "caixa", "classico", "impacto"])
def test_margem_inferior_vira_o_margin_v_da_base(estilo):
    fr = legenda.frases([w("Oi", 0, 0.5)], Legenda())
    padrao = legenda.gerar_ass(fr, Legenda(), estilo=estilo)
    assert _margem_v(padrao) == legenda.MARGEM_BASE == 560 and legenda.MARGEM_META == 712
    assert legenda.gerar_ass(fr, Legenda(), estilo=estilo, margem_inferior=None) == padrao
    for margem in (180, 400, 1300):
        ass = legenda.gerar_ass(fr, Legenda(), estilo=estilo, margem_inferior=margem)
        assert _margem_v(ass) == margem
        if estilo == "caixa":
            assert _margem_v(ass, "NeoGenCaixa") == margem  # as duas camadas no mesmo lugar


@pytest.mark.parametrize("margem", [179, 1301, 0, -10])
def test_margem_inferior_fora_dos_limites(margem):
    with pytest.raises(ValueError, match="de 180 a 1300"):
        legenda.gerar_ass([], Legenda(), estilo="neogen", margem_inferior=margem)


@pytest.mark.parametrize("posicao", ["topo", "centro"])
def test_margem_inferior_so_na_base(posicao):
    with pytest.raises(ValueError, match="só vale com posicao='base'"):
        legenda.gerar_ass([], Legenda(), posicao=posicao, margem_inferior=400)
    with pytest.raises(ValueError, match="só vale com posicao='base'"):
        legenda.validar_margem(posicao, 400)
    legenda.validar_margem(posicao, None)


# ------------------------------------------------------------------ fontes (0.3.4: só Inter)


def _familias_em_fontes() -> set[str]:
    from editor_reels.config import Config
    import shutil
    import subprocess
    if shutil.which("fc-scan") is None:
        pytest.skip("fc-scan (fontconfig) não instalado")
    familias = set()
    for ttf in Config().pasta_fontes.glob("*.ttf"):
        r = subprocess.run(["fc-scan", "--format", "%{family}\n", str(ttf)], capture_output=True, text=True,
                           check=True)
        familias |= {f.strip() for f in r.stdout.replace("\n", ",").split(",") if f.strip()}
    return familias


def test_toda_fonte_usada_esta_em_fontes_com_o_nome_da_familia():
    from editor_reels.config import Config
    usadas = {pre.fonte for pre in estilos_legenda.ESTILOS.values()} | {Legenda().fonte, marca.FONTE_TITULO}
    assert usadas == {"Inter ExtraBold", "Inter Black", "Inter", "Inter SemiBold"}
    assert usadas <= _familias_em_fontes()  # a libass acha pelo nome no fontsdir
    assert (Config().pasta_fontes / marca.ARQUIVO_FONTE_TITULO).is_file()  # capa (Pillow)
    assert not list(Config().pasta_fontes.glob("SpaceGrotesk*"))
