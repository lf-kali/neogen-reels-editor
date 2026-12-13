"""Proteção do servidor: login com a conta Google (decisão do Kali, 12/12/2026).

google  : o conector personalizado do Claude faz o login com a conta Google na
          primeira conexão, e só os e-mails de EMAILS_PERMITIDOS usam as
          ferramentas. É o padrão e o único modo aceito no Cloud Run.
nenhuma : sem proteção. Só para testar no computador; recusado no Cloud Run.
"""

from __future__ import annotations

import logging

from fastmcp.exceptions import ToolError
from fastmcp.server.dependencies import get_access_token
from fastmcp.server.middleware import Middleware

from .config import Config

log = logging.getLogger("editor_reels.auth")


class ErroConfig(RuntimeError):
    pass


class SoEmailsPermitidos(Middleware):
    """Recusa qualquer ferramenta para quem não está em EMAILS_PERMITIDOS."""

    def __init__(self, emails: list[str]):
        self.emails = {e.lower() for e in emails}

    async def on_call_tool(self, context, call_next):
        token = get_access_token()
        email = ((token.claims or {}).get("email") or "").lower() if token else ""
        verificado = bool(token and (token.claims or {}).get("email_verified") in (True, "true"))
        if not (email and verificado and email in self.emails):
            log.warning("acesso recusado para %r", email or "(sem e-mail)")
            raise ToolError("Acesso negado para esta conta Google.")
        return await call_next(context)


def montar(cfg: Config):
    """Devolve (auth_provider, middlewares, caminho_mcp)."""
    modo = cfg.auth_modo
    if modo == "google":
        faltando = [n for n, v in {
            "GOOGLE_CLIENT_ID": cfg.google_client_id,
            "GOOGLE_CLIENT_SECRET": cfg.google_client_secret,
            "URL_PUBLICA": cfg.url_publica,
            "JWT_CHAVE": cfg.jwt_chave,
            "EMAILS_PERMITIDOS": cfg.emails_permitidos,
        }.items() if not v]
        if faltando:
            raise ErroConfig(f"AUTH_MODO=google pede: {', '.join(faltando)}")
        from fastmcp.server.auth.providers.google import GoogleProvider

        provedor = GoogleProvider(
            client_id=cfg.google_client_id,
            client_secret=cfg.google_client_secret,
            base_url=cfg.url_publica,
            required_scopes=["openid", "https://www.googleapis.com/auth/userinfo.email"],
            jwt_signing_key=cfg.jwt_chave,
            allowed_client_redirect_uris=["https://claude.ai/*", "https://claude.com/*"],
        )
        return provedor, [SoEmailsPermitidos(cfg.emails_permitidos)], "/mcp"
    if modo == "nenhuma":
        if cfg.em_cloud_run:
            raise ErroConfig("AUTH_MODO=nenhuma não é aceito no Cloud Run. Use google.")
        return None, [], "/mcp"
    raise ErroConfig(f"AUTH_MODO desconhecido: {modo}")
