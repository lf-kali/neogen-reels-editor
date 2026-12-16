"""Configuração do servidor, lida só de variáveis de ambiente.

Nenhum segredo fica no código. No Cloud Run, os segredos vêm do Secret Manager
montados como variáveis de ambiente (veja o README).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from . import marca

# Moods de trilha: cada um é uma subpasta de mesmo nome na pasta Trilhas do Drive. Lista única:
# o enum do parâmetro clima no MCP, a validação, as mensagens de erro e a descrição de tratar_audio
# saem daqui. Mood novo = uma linha aqui. Subpastas fora da lista (ex.: efeitos) nunca são usadas.
CLIMAS: dict[str, str] = {
    "animada": "ritmo alto, energia",
    "tranquila": "calma, fundo leve",
    "tensa": 'suspense, "será que salva?"',
    "divertida": "humor, leve e brincalhona",
    "urbana": "rua, corre, motoboy, hip-hop/trap leve",
    "tecnologica": "eletrônica, bancada, peças e tela",
    "inspiradora": "virada, antes e depois, fechamento positivo",
}


def _env(nome: str, padrao: str = "") -> str:
    return os.environ.get(nome, padrao).strip()


def _env_int(nome: str, padrao: int) -> int:
    valor = _env(nome)
    return int(valor) if valor else padrao


def _env_float(nome: str, padrao: float) -> float:
    valor = _env(nome)
    return float(valor) if valor else padrao


def _env_lista(nome: str) -> list[str]:
    return [p.strip().lower() for p in _env(nome).split(",") if p.strip()]


@dataclass(frozen=True)
class Legenda:
    """Estilo da legenda queimada. Cores em #RRGGBB."""

    fonte: str = marca.FONTE_TITULO
    tamanho: int = 76  # Inter ExtraBold 76 ~ Space Grotesk Bold 78 de antes
    cor_texto: str = marca.CIMENTO
    cor_contorno: str = marca.GRAFITE
    cor_destaque: str = marca.AZUL  # só usada se destacar_palavra=True
    contorno: int = 7
    max_caracteres: int = 26
    max_palavras: int = 5
    max_duracao: float = 2.2


@dataclass(frozen=True)
class Config:
    # Proteção do servidor: "google" (padrão) ou "nenhuma" (só no computador).
    auth_modo: str = "google"
    emails_permitidos: list[str] = field(default_factory=list)
    google_client_id: str = ""
    google_client_secret: str = ""
    url_publica: str = ""
    jwt_chave: str = ""

    # Acesso ao Drive: "usuario" (token OAuth da conta do Kali),
    # "conta_servico" (só funciona com Drive compartilhado) ou "local" (testes).
    drive_modo: str = "local"
    drive_client_id: str = ""
    drive_client_secret: str = ""
    drive_refresh_token: str = ""
    conta_servico_json: str = ""
    pasta_local_raiz: Path = Path("./pastas-locais")
    # Pasta "Trilhas" do Drive, com uma subpasta por clima (os nomes de CLIMAS).
    trilhas_pasta_id: str = ""

    # Processamento
    pasta_trabalho: Path = Path("/tmp/editor-reels")
    pasta_fontes: Path = Path(__file__).resolve().parent.parent / "fontes"
    # Logos da marca (PNG transparente), usadas no fechamento do vídeo e na capa.
    pasta_marca: Path = Path(__file__).resolve().parent.parent / "marca"
    whisper_modelo: str = "small"
    whisper_pasta: str = ""
    whisper_threads: int = 2
    limite_mb: float = 50.0
    # LUT da etapa de cor. Para trocar, substitua o arquivo ou aponte COR_LUT para outro .cube.
    cor_lut: Path = Path(__file__).resolve().parent / "luts" / "neutro-neogen.cube"
    legenda: Legenda = field(default_factory=Legenda)

    @property
    def em_cloud_run(self) -> bool:
        return bool(os.environ.get("K_SERVICE"))


def carregar() -> Config:
    leg = Legenda(
        fonte=_env("LEGENDA_FONTE", Legenda.fonte),
        tamanho=_env_int("LEGENDA_TAMANHO", Legenda.tamanho),
        cor_texto=_env("LEGENDA_COR_TEXTO", Legenda.cor_texto),
        cor_contorno=_env("LEGENDA_COR_CONTORNO", Legenda.cor_contorno),
        cor_destaque=_env("LEGENDA_COR_DESTAQUE", Legenda.cor_destaque),
        contorno=_env_int("LEGENDA_CONTORNO", Legenda.contorno),
    )
    return Config(
        auth_modo=_env("AUTH_MODO", "google").lower(),
        emails_permitidos=_env_lista("EMAILS_PERMITIDOS"),
        google_client_id=_env("GOOGLE_CLIENT_ID"),
        google_client_secret=_env("GOOGLE_CLIENT_SECRET"),
        url_publica=_env("URL_PUBLICA").rstrip("/"),
        jwt_chave=_env("JWT_CHAVE"),
        drive_modo=_env("DRIVE_MODO", "local").lower(),
        drive_client_id=_env("DRIVE_CLIENT_ID"),
        drive_client_secret=_env("DRIVE_CLIENT_SECRET"),
        drive_refresh_token=_env("DRIVE_REFRESH_TOKEN"),
        conta_servico_json=_env("CONTA_SERVICO_JSON"),
        pasta_local_raiz=Path(_env("PASTA_LOCAL_RAIZ", "./pastas-locais")),
        trilhas_pasta_id=_env("TRILHAS_PASTA_ID"),
        pasta_trabalho=Path(_env("PASTA_TRABALHO", "/tmp/editor-reels")),
        pasta_fontes=Path(_env("PASTA_FONTES", str(Config.pasta_fontes))),
        pasta_marca=Path(_env("PASTA_MARCA", str(Config.pasta_marca))),
        whisper_modelo=_env("WHISPER_MODELO", "small"),
        whisper_pasta=_env("WHISPER_PASTA"),
        whisper_threads=_env_int("WHISPER_THREADS", 2),
        limite_mb=_env_float("LIMITE_MB", 50.0),
        cor_lut=Path(_env("COR_LUT", str(Config.cor_lut))),
        legenda=leg,
    )
