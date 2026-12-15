#!/usr/bin/env bash
# Deploy do editor de Reels no Cloud Run, num serviço novo no projeto GCP da NeoGen escolhido para o editor.
# Uso: scripts/deploy.sh <PROJETO> <TEU_EMAIL> <GOOGLE_CLIENT_ID_DO_CLIENTE_WEB>
# Antes: os 5 segredos do README (passo 5) já criados no Secret Manager.
set -euo pipefail

PROJETO="${1:?informe o id do projeto GCP}"
EMAIL="${2:?informe o e-mail que vai usar o conector}"
CLIENT_ID="${3:?informe o client id do cliente OAuth web}"
REGIAO=southamerica-east1
SERVICO=editor-reels
SA="editor-reels@${PROJETO}.iam.gserviceaccount.com"
# Pasta "Trilhas" do Drive (uma subpasta por mood, os nomes de CLIMAS em editor_reels/config.py). Troca com TRILHAS_PASTA_ID=... antes do comando.
TRILHAS="${TRILHAS_PASTA_ID:-1OrAkqzaAu1cn3GugO5Wu5nOXJOFVjnJ7}"
# Bucket onde o FastMCP guarda o estado do login do conector (cadastro do cliente e tokens,
# criptografados com JWT_CHAVE). Sem ele, esse estado fica no disco em memória da instância
# e some a cada deploy ou quando a instância desliga. Veja docs/plano-login-persistente.md.
BUCKET_AUTH="${PROJETO}-auth"
PASTA_AUTH=/dados-auth
SEGREDOS=(editor-drive-client-id editor-drive-client-secret editor-drive-refresh-token editor-google-client-secret editor-jwt-chave)

echo "Conta: $(gcloud config get-value account 2>/dev/null)  Projeto: ${PROJETO}"
read -r -p "Confere conta e projeto. Seguir? [s/N] " ok
[[ "$ok" == "s" ]] || exit 1

NUMERO=$(gcloud projects describe "$PROJETO" --format='value(projectNumber)')
URL="https://${SERVICO}-${NUMERO}.${REGIAO}.run.app"

gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com drive.googleapis.com storage.googleapis.com --project "$PROJETO"

if ! gcloud iam service-accounts describe "$SA" --project "$PROJETO" >/dev/null 2>&1; then
  gcloud iam service-accounts create editor-reels --display-name "Editor de Reels" --project "$PROJETO"
fi
for s in "${SEGREDOS[@]}"; do
  gcloud secrets add-iam-policy-binding "$s" --project "$PROJETO" \
    --member "serviceAccount:${SA}" --role roles/secretmanager.secretAccessor >/dev/null
done

if ! gcloud storage buckets describe "gs://${BUCKET_AUTH}" --project "$PROJETO" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://${BUCKET_AUTH}" --project "$PROJETO" --location "$REGIAO" \
    --uniform-bucket-level-access --public-access-prevention
fi
gcloud storage buckets add-iam-policy-binding "gs://${BUCKET_AUTH}" --project "$PROJETO" \
  --member "serviceAccount:${SA}" --role roles/storage.objectUser >/dev/null

gcloud run deploy "$SERVICO" --project "$PROJETO" \
  --source . --region "$REGIAO" --service-account "$SA" \
  --memory 4Gi --cpu 2 --concurrency 20 --max-instances 1 --min-instances 0 \
  --no-cpu-throttling --timeout 3600 --execution-environment gen2 \
  --allow-unauthenticated \
  --add-volume "name=auth,type=cloud-storage,bucket=${BUCKET_AUTH},mount-options=uid=1000;gid=1000;implicit-dirs" \
  --add-volume-mount "volume=auth,mount-path=${PASTA_AUTH}" \
  --set-env-vars "AUTH_MODO=google,DRIVE_MODO=usuario,WHISPER_MODELO=small,EMAILS_PERMITIDOS=${EMAIL},GOOGLE_CLIENT_ID=${CLIENT_ID},URL_PUBLICA=${URL},TRILHAS_PASTA_ID=${TRILHAS},FASTMCP_HOME=${PASTA_AUTH}" \
  --set-secrets "DRIVE_CLIENT_ID=editor-drive-client-id:latest,DRIVE_CLIENT_SECRET=editor-drive-client-secret:latest,DRIVE_REFRESH_TOKEN=editor-drive-refresh-token:latest,GOOGLE_CLIENT_SECRET=editor-google-client-secret:latest,JWT_CHAVE=editor-jwt-chave:latest"

echo
echo "Saúde: $(curl -s "${URL}/saude")"
echo "Conector no app do Claude: ${URL}/mcp"
