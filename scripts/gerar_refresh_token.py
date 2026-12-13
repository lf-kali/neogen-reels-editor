"""Gera o DRIVE_REFRESH_TOKEN da tua conta Google, para o DRIVE_MODO=usuario.

Roda no teu computador, uma vez:

    pip install google-auth-oauthlib
    python scripts/gerar_refresh_token.py caminho/para/client_secret.json

O navegador abre, tu entras com a conta dona do Drive da NeoGen e autoriza.
O token aparece no terminal: cola direto no Secret Manager e não salva em arquivo.
"""

import sys

from google_auth_oauthlib.flow import InstalledAppFlow

ESCOPOS = ["https://www.googleapis.com/auth/drive"]


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("uso: python scripts/gerar_refresh_token.py client_secret.json")
    fluxo = InstalledAppFlow.from_client_secrets_file(sys.argv[1], ESCOPOS)
    creds = fluxo.run_local_server(port=0, access_type="offline", prompt="consent")
    if not creds.refresh_token:
        sys.exit("O Google não devolveu refresh token. Remove o acesso do app na tua conta e tenta de novo.")
    print("\nDRIVE_REFRESH_TOKEN (guarda no Secret Manager):\n")
    print(creds.refresh_token)


if __name__ == "__main__":
    main()
