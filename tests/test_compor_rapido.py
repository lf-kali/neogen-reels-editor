"""compor mais rápido (17/12/2026): preset veryfast, prévia na mesma passada e Drive em paralelo."""

import threading
import time

import pytest

from editor_reels import apoio, camadas, ferramentas_camadas, pastas, pipeline, video
from editor_reels.fases import compor as compositor
from tests.test_camadas_pr_b import montado  # noqa: F401 (fixture)

nada = lambda _: None  # noqa: E731


# ------------------------------------------------------------------ ffmpeg


def test_compor_grava_o_video_e_a_previa_numa_passada(tmp_path, monkeypatch):
    base = tmp_path / "base.mp4"
    video.rodar(["-f", "lavfi", "-i", "color=c=gray:s=1080x1920:r=30:d=2", "-f", "lavfi", "-i", "sine=d=2",
                 "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                 str(base)])
    chamadas = []
    rodar = video.rodar
    monkeypatch.setattr(video, "rodar", lambda args, **kw: (chamadas.append(args), rodar(args, **kw))[1])
    saida, previa = tmp_path / "compor.mp4", tmp_path / "previa.mp4"
    compositor.compor(base, saida, [], grao=4, previa=previa)
    assert len(chamadas) == 1  # uma passada só
    args = chamadas[0]
    assert args[args.index("-preset") + 1] == "veryfast" and args[args.index("-crf") + 1] == "18"
    v, p = video.sondar(saida), video.sondar(previa)
    assert (v.largura, v.altura, p.largura, p.altura) == (1080, 1920, 720, 1280)
    assert v.tem_audio and p.tem_audio and abs(v.duracao - p.duracao) < 0.1


# ------------------------------------------------------------------ threads do Drive


class _Pasta:
    def __init__(self, outra=None):
        self.outra = outra

    def paralela(self):
        return self.outra


def test_em_paralelo_usa_a_copia_noutra_thread_e_repassa_o_erro():
    copia = _Pasta()
    f = apoio.em_paralelo(_Pasta(copia), lambda p: (p, threading.current_thread().name))
    assert f.result(timeout=5) == (copia, "drive-paralelo")
    sem = _Pasta(None)
    assert apoio.em_paralelo(sem, lambda p: (p, threading.current_thread().name)).result() == (
        sem, threading.current_thread().name)  # sem cópia: roda aqui mesmo
    with pytest.raises(KeyError):
        apoio.em_paralelo(_Pasta(copia), lambda p: {}["x"]).result(timeout=5)


def test_ao_mesmo_tempo_espera_a_thread_mesmo_com_erro_no_bloco():
    terminou = threading.Event()

    def devagar(_):
        time.sleep(0.3)
        terminou.set()

    with pytest.raises(RuntimeError, match="bloco"):
        with apoio.ao_mesmo_tempo(_Pasta(_Pasta()), devagar):
            raise RuntimeError("bloco")
    assert terminou.is_set()  # a pasta temporária só some depois da thread
    with pytest.raises(ValueError, match="thread"):
        with apoio.ao_mesmo_tempo(_Pasta(_Pasta()), lambda _: (_ for _ in ()).throw(ValueError("thread"))):
            pass


class _ServicoFalso:
    def __init__(self):
        self.gets = 0

    def files(self):
        return self

    def get(self, **kw):
        self.gets += 1
        return self

    def execute(self, num_retries=0):
        return {"id": "p1", "mimeType": pastas.PASTA_MIME, "trashed": False}


def test_pasta_do_drive_paralela_tem_cliente_proprio():
    principal, criados = _ServicoFalso(), []

    def fabrica():
        criados.append(_ServicoFalso())
        return criados[-1]

    pasta = pastas.PastaDrive(principal, "p1", fabrica, subs={"_editor": "e1"})
    assert pastas.PastaDrive(_ServicoFalso(), "p1").paralela() is None  # sem fábrica, nada de thread
    copia = pasta.paralela()
    assert criados == [] and principal.gets == 1  # o cliente nasce no primeiro uso, sem conferir a pasta
    assert copia.svc is criados[0] and copia.svc is not principal and copia._id_sub("_editor") == "e1"


# ------------------------------------------------------------------ pipeline


def test_compor_so_regrava_as_camadas_quando_mudam(montado, monkeypatch):  # noqa: F811
    cfg, dir_pasta, pasta = montado
    ferramentas_camadas.criar_texto(cfg, pasta, nada, {"texto": "Bateria nova"}, None, 0.5, 2.0)
    monkeypatch.setattr(video, "gerar_previa", lambda *a: pytest.fail("a prévia sai da passada do compor"))
    gravacoes = []
    gravar = camadas.gravar
    monkeypatch.setattr(camadas, "gravar", lambda p, d: (gravacoes.append(d), gravar(p, d))[1])
    r = pipeline.compor(cfg, pasta, nada)
    assert gravacoes == []  # nada mudou nas camadas
    assert (dir_pasta / "_editor" / "compor.mp4").is_file() and r["previa"].endswith("previa-camadas-v1.mp4")
    assert video.sondar(dir_pasta / "previa-camadas-v1.mp4").largura == 720

    cena = "const CENA = {dur: 1.0, fn: t => `<rect x='0' y='0' width='10' height='10' fill='${K.sol}'/>`};"
    ferramentas_camadas.criar_html(cfg, pasta, nada, {"cena": cena}, None, 1.0)
    (dir_pasta / "_editor" / camadas.achar(camadas.ler(pasta), "c2")["render"]["arquivo"]).unlink()
    r = pipeline.compor(cfg, pasta, nada)  # o render sumiu: renderiza de novo e grava o camadas.json
    assert len(gravacoes) == 1 and r["previa"].endswith("previa-camadas-v2.mp4")
    assert not (dir_pasta / "previa-camadas-v1.mp4").exists()


def test_compor_sem_o_video_base_espera_a_leitura_e_avisa(montado):  # noqa: F811
    cfg, dir_pasta, pasta = montado
    ferramentas_camadas.criar_texto(cfg, pasta, nada, {"texto": "Oi"}, None, 0.5, 2.0)
    estado = apoio.estado(pasta)
    (dir_pasta / "_editor" / estado["etapas"]["montagem"]["arquivo"]).unlink()
    with pytest.raises(ValueError, match="Não achei o vídeo da etapa montagem"):
        pipeline.compor(cfg, pasta, nada)
