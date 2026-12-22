#!/usr/bin/env bash
# Editor de Reels no PC (docker compose + Tailscale Funnel). Uso:
#   scripts/rodar-local.sh env       gera o .env.pc com os segredos do Secret Manager (nada aparece na tela)
#   scripts/rodar-local.sh ligar     sobe o container (volta sozinho depois de reiniciar o PC)
#   scripts/rodar-local.sh desligar  para o container (fica parado até o próximo "ligar")
#   scripts/rodar-local.sh reiniciar recria o container (depois de um "env" novo ou de uma imagem nova)
#   scripts/rodar-local.sh logs      acompanha os logs
#   scripts/rodar-local.sh estado    container, saúde local e Funnel
#   scripts/rodar-local.sh funnel    publica a porta 443 do Funnel só para o editor (persistente)
set -euo pipefail

RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
PROJETO="${PROJETO:-neogen-editor-reels}"
REGIAO="southamerica-east1"
SERVICO="editor-reels"
PORTA=8090
ENV_PC="$RAIZ/.env.pc"
export EDITOR_AUTH_DIR="${EDITOR_AUTH_DIR:-$HOME/.local/share/editor-reels/auth}"
TMP_ENV=""  # global: o trap de saída precisa enxergar o temporário mesmo depois que gerar_env sair
trap 'rm -f "${TMP_ENV:-}"' EXIT
COMPOSE=(docker compose -f "$RAIZ/docker-compose.local.yml" --project-directory "$RAIZ")

url_funnel() {
  tailscale status --json | python3 -c "import json,sys; print('https://' + json.load(sys.stdin)['Self']['DNSName'].rstrip('.'))"
}

gerar_env() {
  local url
  url="$(url_funnel)"
  umask 077
  TMP_ENV="$(mktemp "$RAIZ/.env.pc.XXXXXX")"
  {
    echo "# Gerado por scripts/rodar-local.sh env em $(date '+%d/%m/%Y %H:%M'). Não commitar."
    echo "AUTH_MODO=google"
    echo "DRIVE_MODO=usuario"
    echo "WHISPER_MODELO=small"
    echo "URL_PUBLICA=$url"
    # Variáveis comuns copiadas do serviço do Cloud Run (direto para o arquivo, sem passar pela tela).
    gcloud run services describe "$SERVICO" --region "$REGIAO" --project "$PROJETO" --format=json \
      | python3 -c '
import json, sys
env = {e["name"]: e.get("value", "") for e in json.load(sys.stdin)["spec"]["template"]["spec"]["containers"][0].get("env", []) if "value" in e}
for nome in ("EMAILS_PERMITIDOS", "GOOGLE_CLIENT_ID", "TRILHAS_PASTA_ID"):
    if not env.get(nome):
        sys.exit(f"faltou {nome} no Cloud Run")
    print(f"{nome}={env[nome]}")
'
    local par valor
    for par in DRIVE_CLIENT_ID=editor-drive-client-id DRIVE_CLIENT_SECRET=editor-drive-client-secret \
               DRIVE_REFRESH_TOKEN=editor-drive-refresh-token GOOGLE_CLIENT_SECRET=editor-google-client-secret \
               JWT_CHAVE=editor-jwt-chave; do
      valor="$(gcloud secrets versions access latest --secret "${par#*=}" --project "$PROJETO")"
      # O env_file do compose não aceita aspas nem quebra de linha; $ e " #" mudariam o valor.
      if [ -z "$valor" ] || [[ "$valor" == *$'\n'* || "$valor" =~ [\$\"\'\`\\] || "$valor" == *" #"* ]]; then
        echo "O segredo ${par#*=} está vazio ou tem um caractere que o .env não aceita; nada foi gravado." >&2
        exit 1
      fi
      printf '%s=%s\n' "${par%%=*}" "$valor"
    done
  } > "$TMP_ENV"
  chmod 600 "$TMP_ENV"
  mv "$TMP_ENV" "$ENV_PC"
  TMP_ENV=""
  echo "Gerado $ENV_PC (permissão 600, $(grep -c '=' "$ENV_PC") variáveis). URL_PUBLICA=$url"
}

preparar_auth() {
  mkdir -p "$EDITOR_AUTH_DIR"
  chmod 700 "$EDITOR_AUTH_DIR"
}

case "${1:-}" in
  env) gerar_env ;;
  ligar)
    [ -f "$ENV_PC" ] || { echo "Falta o .env.pc: rode primeiro scripts/rodar-local.sh env" >&2; exit 1; }
    preparar_auth
    "${COMPOSE[@]}" up -d
    ;;
  desligar) "${COMPOSE[@]}" stop ;;
  reiniciar)
    [ -f "$ENV_PC" ] || { echo "Falta o .env.pc: rode primeiro scripts/rodar-local.sh env" >&2; exit 1; }
    preparar_auth
    "${COMPOSE[@]}" up -d --force-recreate
    ;;
  logs) "${COMPOSE[@]}" logs -f --tail 100 ;;
  estado)
    "${COMPOSE[@]}" ps
    echo "Saúde local: $(curl -s --max-time 5 "http://127.0.0.1:$PORTA/saude" || echo 'sem resposta')"
    tailscale funnel status
    ;;
  funnel)
    tailscale funnel --bg --https=443 "http://127.0.0.1:$PORTA"
    echo "Endereço público: $(url_funnel)"
    ;;
  *) sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
