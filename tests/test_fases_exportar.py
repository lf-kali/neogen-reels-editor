from editor_reels import fases
from editor_reels.exportar import bitrate_alvo


def test_registrar_invalida_etapas_seguintes():
    e = fases.registrar({"etapas": {}}, "montagem", {"arquivo": "montado.mp4"})
    e = fases.registrar(e, "legenda", {"arquivo": "legendado.mp4"})
    assert fases.ultima(e) == "legenda"
    assert fases.ultima(e, ate="legenda") == "montagem"
    e = fases.registrar(e, "montagem", {"arquivo": "montado.mp4"})
    assert "legenda" not in e["etapas"]


def test_fase2_entra_entre_montagem_e_legenda():
    e = fases.registrar({"etapas": {}}, "montagem", {})
    e = fases.registrar(e, "cor", {})
    assert fases.ultima(e, ate="legenda") == "cor"


def test_bitrate_cabe_no_limite():
    for dur in (10, 30, 60, 90, 180):
        v = bitrate_alvo(dur, 50)
        total_mb = (v + 128) * dur / 8 / 1000
        assert total_mb < 50
    assert bitrate_alvo(10, 50) == 12000  # vídeo curto usa o teto de qualidade


def test_invalidadas_lista_as_etapas_que_precisam_ser_refeitas():
    from editor_reels import fases
    estado = {"etapas": {"montagem": {}, "cor": {}, "audio": {}, "legenda": {}}}
    assert fases.invalidadas(estado, "cor") == ["audio", "legenda"]
    assert fases.invalidadas(estado, "legenda") == []
    assert fases.invalidadas({"etapas": {"montagem": {}}}, "montagem") == []
    assert fases.ultima(estado, ate="legenda") == "audio"
    assert fases.ultima({"etapas": {"montagem": {}, "cor": {}}}, ate="audio") == "cor"
