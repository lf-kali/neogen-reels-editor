#!/usr/bin/env bash
# Editor de Reels no PC (docker compose + Tailscale Funnel). Uso:
#   scripts/rodar-local.sh env       gera o .env.pc com os segredos do Secret Manager (nada aparece na tela)
#   scripts/rodar-local.sh ligar     sobe o container (volta sozinho depois de reiniciar o PC)
#   scripts/rodar-local.sh desligar  para o container (fica parado até o próximo "ligar")
#   scripts/rodar-local.sh reiniciar recria o container (depois de um "env" novo ou de uma imagem nova)
#   scripts/rodar-local.sh logs      acompanha os logs
#   scripts/rodar-local.sh estado    container, saúde local e Funnel
#   scripts/rodar-local.sh funnel    publica a porta 443 do Funnel só para o editor (persistente)
#   scripts/rodar-local.sh isolar    instala o firewall que isola o container do PC e da rede local (pede sudo)
#   scripts/rodar-local.sh testar-rede confere de dentro do container o que ele alcança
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
CONTAINER="editor-reels-local"
SERVICO_REDE="editor-reels-isolado.service"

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

avisar_isolamento() {
  systemctl is-active --quiet "$SERVICO_REDE" \
    || echo "AVISO: o firewall do editor não está ativo; o container alcança o PC e a rede local. Rode scripts/rodar-local.sh isolar" >&2
}

isolar() {
  # Confere a sintaxe antes de instalar (num namespace de rede próprio, sem sudo): um .nft com erro
  # em /etc faria o Docker não subir no próximo boot.
  unshare -rn nft -c -f "$RAIZ/scripts/rede/editor-isolado.nft" \
    || { echo "O editor-isolado.nft tem erro; nada foi instalado." >&2; exit 1; }
  # O root carrega no boot uma cópia dele em /etc (o arquivo do repositório é editável pelo usuário).
  sudo install -D -m 644 -o root -g root "$RAIZ/scripts/rede/editor-isolado.nft" /etc/editor-reels/editor-isolado.nft
  sudo install -m 644 -o root -g root "$RAIZ/scripts/rede/$SERVICO_REDE" "/etc/systemd/system/$SERVICO_REDE"
  sudo systemctl daemon-reload
  sudo systemctl enable "$SERVICO_REDE"
  # reload troca a tabela numa transação só; restart a apagaria por um instante e reiniciaria o Docker.
  if systemctl is-active --quiet "$SERVICO_REDE"; then
    sudo systemctl reload "$SERVICO_REDE"
  else
    sudo systemctl start "$SERVICO_REDE"
  fi
  echo "Firewall do editor ativo (tabela inet editor_isolado)."
  if ! ip link show br-editor >/dev/null 2>&1; then
    echo "A rede br-editor ainda não existe: rode scripts/rodar-local.sh reiniciar para recriar o container nela."
  fi
}

# Tenta conectar de dentro do container; sai com erro se algo que devia estar bloqueado responder.
testar_rede() {
  ip link show br-editor >/dev/null 2>&1 \
    || { echo "A rede br-editor não existe: o container ainda está na rede antiga (rode reiniciar)." >&2; exit 1; }
  echo "Firewall do editor: $(systemctl is-active "$SERVICO_REDE" || true)"
  local gw lan roteador ts
  gw="$(docker network inspect editor-reels-local_default -f '{{range .IPAM.Config}}{{.Gateway}}{{end}}')"
  lan="$(ip -4 route get 1.1.1.1 | awk '{for (i = 1; i < NF; i++) if ($i == "src") print $(i + 1); exit}')"
  roteador="$(ip -4 route show default | awk '{print $3; exit}')"
  ts="$(tailscale ip -4 2>/dev/null | head -1 || true)"
  # Endereço vazio viraria um erro qualquer, contado como "bloqueado": melhor parar.
  [ -n "$gw" ] && [ -n "$lan" ] && [ -n "$roteador" ] && [ -n "$ts" ] \
    || { echo "Não achei o gateway do Docker, o IP de casa, o roteador ou o IP do Tailscale; teste não rodou." >&2; exit 1; }
  docker exec -i "$CONTAINER" python3 - "$gw" "$lan" "$roteador" "$ts" <<'PY'
import socket, sys
gw, lan, roteador, ts = sys.argv[1:5]
bloquear = [(gw, 80, "PC (nginx)"), (gw, 22, "PC (ssh)"), (gw, 111, "PC (rpcbind)"),
            (gw, 8090, "PC (porta do editor)"), (lan, 80, "PC pelo IP da rede de casa"),
            (roteador, 80, "roteador"), (roteador, 443, "roteador (https)"),
            ("172.17.0.1", 80, "PC pela rede padrão do Docker"),
            ("169.254.169.254", 80, "link-local"),
            (ts, 10000, "PC pelo Tailscale (code-server)"), (ts, 443, "PC pelo Tailscale")]
liberar = [("www.googleapis.com", 443, "Google Drive")]
falhas = 0
def tentar(host, porta):
    s = socket.socket()
    s.settimeout(3)
    try:
        s.connect((host, porta))
        return "conectou"
    except ConnectionRefusedError:
        return "recusou"  # chegou ao destino: também conta como alcançado
    except OSError as e:
        return type(e).__name__
    finally:
        s.close()
for host, porta, nome in bloquear:
    r = tentar(host, porta)
    ok = r not in ("conectou", "recusou")
    falhas += not ok
    print(f"{'ok ' if ok else 'FALHA'} bloqueado? {nome} {host}:{porta} -> {r}")
for host, porta, nome in liberar:
    r = tentar(host, porta)
    ok = r == "conectou"
    falhas += not ok
    print(f"{'ok ' if ok else 'FALHA'} liberado? {nome} {host}:{porta} -> {r}")
print("Tudo certo." if not falhas else f"{falhas} problema(s).")
sys.exit(1 if falhas else 0)
PY
}

case "${1:-}" in
  env) gerar_env ;;
  ligar)
    [ -f "$ENV_PC" ] || { echo "Falta o .env.pc: rode primeiro scripts/rodar-local.sh env" >&2; exit 1; }
    preparar_auth
    avisar_isolamento
    "${COMPOSE[@]}" up -d
    ;;
  desligar) "${COMPOSE[@]}" stop ;;
  reiniciar)
    [ -f "$ENV_PC" ] || { echo "Falta o .env.pc: rode primeiro scripts/rodar-local.sh env" >&2; exit 1; }
    preparar_auth
    avisar_isolamento
    # down + up (e não só --force-recreate): recria também a rede quando a configuração dela muda.
    "${COMPOSE[@]}" down
    "${COMPOSE[@]}" up -d
    ;;
  logs) "${COMPOSE[@]}" logs -f --tail 100 ;;
  estado)
    "${COMPOSE[@]}" ps
    echo "Saúde local: $(curl -s --max-time 5 "http://127.0.0.1:$PORTA/saude" || echo 'sem resposta')"
    tailscale funnel status
    echo "Firewall do editor: $(systemctl is-active "$SERVICO_REDE" || true)"
    ;;
  funnel)
    tailscale funnel --bg --https=443 "http://127.0.0.1:$PORTA"
    echo "Endereço público: $(url_funnel)"
    ;;
  isolar) isolar ;;
  testar-rede) testar_rede ;;
  *) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 1 ;;
esac
