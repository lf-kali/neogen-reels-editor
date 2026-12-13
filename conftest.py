import datetime
import pathlib
import re

import pytest

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


class _Tee:
    """Escreve no terminal e, sem cores, no arquivo."""

    def __init__(self, terminal, arquivo):
        self.terminal = terminal
        self.arquivo = arquivo

    def write(self, texto):
        self.terminal.write(texto)
        self.arquivo.write(_ANSI.sub("", texto))
        return len(texto)

    def flush(self):
        self.terminal.flush()
        self.arquivo.flush()

    def isatty(self):
        return self.terminal.isatty()


@pytest.hookimpl(trylast=True)
def pytest_configure(config):
    reporter = config.pluginmanager.getplugin("terminalreporter")
    if reporter is None:
        return
    pasta = pathlib.Path(config.rootpath) / "resultados-testes"
    pasta.mkdir(exist_ok=True)
    nome = datetime.datetime.now().strftime("pytest_%Y-%m-%d_%H-%M-%S.txt")
    caminho = pasta / nome
    arquivo = open(caminho, "w", encoding="utf-8")
    config._resultado_arquivo = arquivo
    config._resultado_caminho = caminho
    reporter._tw._file = _Tee(reporter._tw._file, arquivo)


def pytest_unconfigure(config):
    arquivo = getattr(config, "_resultado_arquivo", None)
    if arquivo is None:
        return
    arquivo.close()
    caminho = config._resultado_caminho
    (caminho.parent / "ultimo.txt").write_text(
        caminho.read_text(encoding="utf-8"), encoding="utf-8"
    )
    print(f"\nResultado salvo em {caminho}")
