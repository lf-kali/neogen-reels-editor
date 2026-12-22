"""Acesso à pasta de um Reels: Google Drive em produção, pasta local em testes.

Estrutura no Drive (a mesma que o aprovar-neogen e o publicador usam):

    NeoGen Posts/1 - A revisar/AAAA-MM-DD-reels-<slug>/
        bruto/              takes gravados (entrada)
        _editor/            transcrição, montagem e estado do editor
        previa-cortes-vN.mp4   revisão depois de cortar
        previa-cor-vN.mp4      revisão depois de aplicar_cor
        previa-legenda-vN.mp4  revisão depois de legendar
        01.mp4              vídeo final (saída)
        01-so-voz.mp4       mesmo vídeo só com a voz (se tratar_audio pediu so_voz)
"""

from __future__ import annotations

import io
import json
import logging
import os
import shutil
import ssl
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

SUB_BRUTO = "bruto"
SUB_EDITOR = "_editor"
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".mkv", ".webm")
PASTA_MIME = "application/vnd.google-apps.folder"
# Novas tentativas do próprio cliente da API (com espera crescente) em erro de conexão e 5xx.
TENTATIVAS_DRIVE = 3
# BrokenPipeError e ConnectionResetError são ConnectionError; TimeoutError cobre o socket.timeout.
ERROS_CONEXAO = (ConnectionError, ssl.SSLError, TimeoutError)

log = logging.getLogger("editor_reels.pastas")


class ErroPasta(RuntimeError):
    pass


class ErroConexaoDrive(ErroPasta):
    """A conexão com o Drive caiu de novo mesmo com um cliente novo."""


@dataclass(frozen=True)
class Arquivo:
    id: str
    nome: str
    versao: str  # muda quando o arquivo muda (md5 ou data de modificação)
    link: str = ""


class Pasta(Protocol):
    pasta_id: str

    def listar(self, sub: str | None = None) -> list[Arquivo]: ...
    def baixar(self, arquivo: Arquivo, destino: Path) -> None: ...
    def baixar_nome(self, nome: str, destino: Path, sub: str | None = None) -> bool: ...
    def gravar(self, local: Path, nome: str, mime: str, sub: str | None = None) -> Arquivo: ...
    def ler_json(self, nome: str, sub: str | None = SUB_EDITOR) -> dict | None: ...
    def gravar_json(self, nome: str, dados: dict, sub: str | None = SUB_EDITOR) -> None: ...
    def apagar(self, nome: str, sub: str | None = None) -> bool: ...
    def paralela(self) -> "Pasta | None": ...


def videos_brutos(pasta: Pasta) -> list[Arquivo]:
    itens = [a for a in pasta.listar(SUB_BRUTO) if a.nome.lower().endswith(VIDEO_EXT)]
    if not itens:
        raise ErroPasta("A subpasta bruto/ está vazia ou não existe nesta pasta do Reels.")
    return sorted(itens, key=lambda a: a.nome)


# ---------------------------------------------------------------- local


class PastaLocal:
    """Uma pasta no disco com a mesma estrutura do Drive (testes e uso local)."""

    def __init__(self, raiz: Path, pasta_id: str):
        self.pasta_id = pasta_id
        self.dir = (raiz / pasta_id).resolve()
        if raiz.resolve() not in self.dir.parents:
            raise ErroPasta("pasta_id inválido")
        if not self.dir.is_dir():
            raise ErroPasta(f"Pasta {pasta_id} não encontrada")

    def _sub(self, sub: str | None, criar: bool = False) -> Path:
        d = self.dir / sub if sub else self.dir
        if criar:
            d.mkdir(parents=True, exist_ok=True)
        return d

    def listar(self, sub=None):
        d = self._sub(sub)
        if not d.is_dir():
            return []
        return [
            Arquivo(id=str(p), nome=p.name, versao=f"{p.stat().st_size}-{p.stat().st_mtime_ns}", link=p.as_uri())
            for p in sorted(d.iterdir())
            if p.is_file()
        ]

    def baixar(self, arquivo, destino):
        shutil.copyfile(arquivo.id, destino)

    def baixar_nome(self, nome, destino, sub=None):
        origem = self._sub(sub) / nome
        if not origem.is_file():
            return False
        shutil.copyfile(origem, destino)
        return True

    def gravar(self, local, nome, mime, sub=None):
        destino = self._sub(sub, criar=True) / nome
        shutil.copyfile(local, destino)
        st = destino.stat()
        return Arquivo(id=str(destino), nome=nome, versao=str(st.st_mtime_ns), link=destino.as_uri())

    def ler_json(self, nome, sub=SUB_EDITOR):
        p = self._sub(sub) / nome
        return json.loads(p.read_text("utf-8")) if p.is_file() else None

    def gravar_json(self, nome, dados, sub=SUB_EDITOR):
        # Atômico: grava num temporário e renomeia (quem lê nunca pega o arquivo pela metade).
        p = self._sub(sub, criar=True) / nome
        tmp = p.with_name(f".{nome}.tmp")
        tmp.write_text(json.dumps(dados, ensure_ascii=False, indent=1), "utf-8")
        os.replace(tmp, p)

    def apagar(self, nome, sub=None):
        p = self._sub(sub) / nome
        if p.is_file():
            p.unlink()
            return True
        return False

    def paralela(self):
        return self  # arquivos no disco: duas threads mexendo em arquivos diferentes não se atrapalham


# ---------------------------------------------------------------- Drive


class PastaDrive:
    """Pasta do Reels no Google Drive (API v3)."""

    CAMPOS = "id, name, md5Checksum, modifiedTime, webViewLink, mimeType"

    def __init__(self, servico, pasta_id: str, fabrica=None, subs: dict[str, str] | None = None,
                 checar: bool = True):
        self._svc = servico
        self._fabrica = fabrica  # cria um cliente novo do Drive (para paralela)
        self.pasta_id = pasta_id
        self._subs: dict[str, str] = dict(subs or {})
        if not checar:
            return
        try:
            meta = self._exec(lambda svc: svc.files().get(fileId=pasta_id, fields="id, mimeType, trashed",
                                                          supportsAllDrives=True))
        except Exception as e:  # noqa: BLE001
            raise ErroPasta(f"Não consegui abrir a pasta {pasta_id} no Drive: {e}") from e
        if meta.get("mimeType") != PASTA_MIME or meta.get("trashed"):
            raise ErroPasta("O id informado não é uma pasta ativa do Drive.")

    @property
    def svc(self):
        if self._svc is None:  # o cliente da cópia paralela nasce na thread que vai usá-lo
            self._svc = self._fabrica()
        return self._svc

    def _reconectando(self, fazer):
        """Roda fazer(); se a conexão cair mesmo depois das novas tentativas do cliente (incidente de
        21/12/2026: Broken pipe em toda chamada nova até reiniciar a instância), joga o cliente fora,
        cria outro e tenta mais uma vez. Sem fábrica de clientes, o erro sobe como veio."""
        try:
            return fazer()
        except ERROS_CONEXAO as e:
            if self._fabrica is None:
                raise
            log.warning("Drive: a conexão caiu (%s: %s); recriando o cliente e tentando de novo",
                        type(e).__name__, e)
            self._svc = self._fabrica()
            try:
                return fazer()
            except ERROS_CONEXAO as e2:
                raise ErroConexaoDrive(
                    f"A conexão com o Drive caiu duas vezes seguidas ({type(e).__name__}, depois "
                    f"{type(e2).__name__}: {e2}), mesmo com um cliente novo. Tente de novo em instantes; "
                    "o próximo trabalho começa com outro cliente.") from e2

    def _exec(self, montar):
        """Monta o pedido com o cliente atual (montar(svc)) e executa com as novas tentativas."""
        return self._reconectando(lambda: montar(self.svc).execute(num_retries=TENTATIVAS_DRIVE))

    def paralela(self):
        """A mesma pasta com um cliente do Drive só dela, para usar noutra thread: o cliente da API
        (httplib2) não pode ser usado por duas threads ao mesmo tempo. None sem fábrica de clientes."""
        if self._fabrica is None:
            return None
        return PastaDrive(None, self.pasta_id, self._fabrica, self._subs, checar=False)

    def _filhos(self, pai: str, q_extra: str = "") -> list[dict]:
        q = f"'{pai}' in parents and trashed = false" + (f" and {q_extra}" if q_extra else "")
        itens, token = [], None
        while True:
            r = self._exec(lambda svc, token=token: svc.files().list(
                q=q,
                fields=f"nextPageToken, files({self.CAMPOS})",
                pageSize=200,
                pageToken=token,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
            ))
            itens += r.get("files", [])
            token = r.get("nextPageToken")
            if not token:
                return itens

    def _id_sub(self, sub: str | None, criar: bool = False) -> str | None:
        if not sub:
            return self.pasta_id
        if sub in self._subs:
            return self._subs[sub]
        nome = sub.replace("'", "\\'")
        achados = self._filhos(self.pasta_id, f"name = '{nome}' and mimeType = '{PASTA_MIME}'")
        if achados:
            self._subs[sub] = achados[0]["id"]
        elif criar:
            novo = self._exec(lambda svc: svc.files().create(
                body={"name": sub, "mimeType": PASTA_MIME, "parents": [self.pasta_id]},
                fields="id",
                supportsAllDrives=True,
            ))
            self._subs[sub] = novo["id"]
        else:
            return None
        return self._subs[sub]

    @staticmethod
    def _arquivo(f: dict) -> Arquivo:
        return Arquivo(
            id=f["id"],
            nome=f["name"],
            versao=f.get("md5Checksum") or f.get("modifiedTime", ""),
            link=f.get("webViewLink", ""),
        )

    def _achar(self, nome: str, sub: str | None) -> dict | None:
        pai = self._id_sub(sub)
        if pai is None:
            return None
        n = nome.replace("'", "\\'")
        achados = self._filhos(pai, f"name = '{n}' and mimeType != '{PASTA_MIME}'")
        return achados[0] if achados else None

    def listar(self, sub=None):
        pai = self._id_sub(sub)
        if pai is None:
            return []
        return [self._arquivo(f) for f in self._filhos(pai, f"mimeType != '{PASTA_MIME}'")]

    def baixar(self, arquivo, destino):
        from googleapiclient.http import MediaIoBaseDownload

        def fazer():  # recomeça do zero se a conexão cair (o arquivo é reaberto e truncado)
            pedido = self.svc.files().get_media(fileId=arquivo.id, supportsAllDrives=True)
            with open(destino, "wb") as fh:
                baixador = MediaIoBaseDownload(fh, pedido, chunksize=16 * 1024 * 1024)
                feito = False
                while not feito:
                    _, feito = baixador.next_chunk(num_retries=TENTATIVAS_DRIVE)

        self._reconectando(fazer)

    def baixar_nome(self, nome, destino, sub=None):
        f = self._achar(nome, sub)
        if f is None:
            return False
        self.baixar(self._arquivo(f), destino)
        return True

    def gravar(self, local, nome, mime, sub=None):
        from googleapiclient.http import MediaFileUpload

        def fazer():
            # Procura de novo a cada tentativa: se um create que caiu chegou ao Drive, a nova tentativa
            # atualiza esse arquivo em vez de criar um segundo com o mesmo nome. A mídia também nasce
            # a cada tentativa (um envio que caiu recomeça do zero).
            existente = self._achar(nome, sub)
            midia = MediaFileUpload(str(local), mimetype=mime, resumable=True, chunksize=16 * 1024 * 1024)
            if existente:
                # Atualizar o conteúdo mantém o link e o dono do arquivo.
                pedido = self.svc.files().update(
                    fileId=existente["id"], media_body=midia, fields=self.CAMPOS, supportsAllDrives=True)
            else:
                pedido = self.svc.files().create(
                    body={"name": nome, "parents": [self._id_sub(sub, criar=True)]}, media_body=midia,
                    fields=self.CAMPOS, supportsAllDrives=True)
            return pedido.execute(num_retries=TENTATIVAS_DRIVE)

        return self._arquivo(self._reconectando(fazer))

    def ler_json(self, nome, sub=SUB_EDITOR):
        f = self._achar(nome, sub)
        if f is None:
            return None
        dados = self._exec(lambda svc: svc.files().get_media(fileId=f["id"], supportsAllDrives=True))
        return json.loads(dados.decode("utf-8"))

    def gravar_json(self, nome, dados, sub=SUB_EDITOR):
        # O files.update troca o conteúdo inteiro de uma vez: quem lê pega o antigo ou o novo.
        from googleapiclient.http import MediaIoBaseUpload

        corpo = json.dumps(dados, ensure_ascii=False, indent=1).encode("utf-8")
        def fazer():  # procura de novo a cada tentativa, como no gravar (sem duplicar o arquivo)
            existente = self._achar(nome, sub)
            midia = MediaIoBaseUpload(io.BytesIO(corpo), mimetype="application/json", resumable=False)
            if existente:
                pedido = self.svc.files().update(fileId=existente["id"], media_body=midia, supportsAllDrives=True)
            else:
                pedido = self.svc.files().create(body={"name": nome, "parents": [self._id_sub(sub, criar=True)]},
                                                 media_body=midia, fields="id", supportsAllDrives=True)
            return pedido.execute(num_retries=TENTATIVAS_DRIVE)

        self._reconectando(fazer)

    def apagar(self, nome, sub=None):
        f = self._achar(nome, sub)
        if f is None:
            return False
        # Vai para a lixeira (recuperável por 30 dias), não apaga de vez.
        self._exec(lambda svc: svc.files().update(fileId=f["id"], body={"trashed": True}, supportsAllDrives=True))
        return True


def servico_drive(cfg):
    """Cria o cliente da API do Drive conforme DRIVE_MODO."""
    from googleapiclient.discovery import build

    escopos = ["https://www.googleapis.com/auth/drive"]
    if cfg.drive_modo == "usuario":
        from google.oauth2.credentials import Credentials

        if not (cfg.drive_client_id and cfg.drive_client_secret and cfg.drive_refresh_token):
            raise ErroPasta("DRIVE_MODO=usuario pede DRIVE_CLIENT_ID, DRIVE_CLIENT_SECRET e DRIVE_REFRESH_TOKEN.")
        creds = Credentials(
            token=None,
            refresh_token=cfg.drive_refresh_token,
            client_id=cfg.drive_client_id,
            client_secret=cfg.drive_client_secret,
            token_uri="https://oauth2.googleapis.com/token",
            scopes=escopos,
        )
    elif cfg.drive_modo == "conta_servico":
        if cfg.conta_servico_json:
            from google.oauth2 import service_account

            creds = service_account.Credentials.from_service_account_info(
                json.loads(cfg.conta_servico_json), scopes=escopos
            )
        else:
            import google.auth

            creds, _ = google.auth.default(scopes=escopos)
    else:
        raise ErroPasta(f"DRIVE_MODO desconhecido: {cfg.drive_modo}")
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def abrir(cfg, pasta_id: str, servico=None) -> Pasta:
    pasta_id = (pasta_id or "").strip()
    if not pasta_id:
        raise ErroPasta("Informe o id da pasta do Reels.")
    if cfg.drive_modo == "local":
        return PastaLocal(cfg.pasta_local_raiz, pasta_id)
    return PastaDrive(servico or servico_drive(cfg), pasta_id, fabrica=lambda: servico_drive(cfg))
