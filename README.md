# Editor de Reels da NeoGen (fase 1)

Servidor MCP remoto (Streamable HTTP) que edita os Reels da NeoGen a partir dos takes no Google Drive. Quem decide o que cortar é o Claude no app, lendo a transcrição. O servidor só executa.

```
bruto/ (takes) ─► transcrever ─► Claude escolhe os trechos ─► cortar ─► prévia ─► legendar ─► prévia ─► exportar ─► 01.mp4
```

## Ferramentas

| Ferramenta | O que faz |
|---|---|
| `transcrever(pasta_id)` | Transcreve os takes de `bruto/` com faster-whisper (pt-BR, tempo de cada palavra). Guarda em `_editor/transcricao.json` e não refaz take que não mudou. |
| `cortar(pasta_id, trechos)` | Monta os trechos (arquivo, início, fim) na ordem, em 9:16 1080x1920. Tira pausas e vícios de fala ("é", "tipo", "né", "ãh") dentro dos trechos. Grava `previa-cortes-vN.mp4` (N sobe a cada corte; a anterior vai para a lixeira). `respiro_fim` (padrão 0.25 s) é a folga depois da última palavra de cada pedaço. |
| `legendar(pasta_id)` | Legenda em frases curtas sincronizadas, queimada no vídeo dentro das áreas livres (250 px topo, 340 px base, 60 px lados). `correcoes` troca palavra mal transcrita sem recortar. Grava `previa-legenda-vN.mp4`. |
| `exportar(pasta_id)` | Gera `01.mp4` (H.264 high, 1080x1920, 30 fps, AAC 128k, abaixo de 50 MB) na pasta do Reels e manda prévias e intermediários para a lixeira. |
| `status(trabalho_id)` | Acompanha um trabalho. Toda ferramenta pesada espera até `esperar_segundos` e, se não terminar, devolve o id. |

`pasta_id` aceita o id ou o link da pasta `NeoGen Posts/1 - A revisar/AAAA-MM-DD-reels-<slug>/`.

Arquivos que o servidor cria na pasta do Reels:

```
_editor/transcricao.json   transcrição (fica)
_editor/montagem.json      cortes e palavras no tempo do vídeo montado (fica)
_editor/estado.json        etapas já feitas (fica)
_editor/legenda.ass, .srt  legenda (fica)
_editor/montado.mp4        intermediário (sai no exportar)
_editor/legendado.mp4      intermediário (sai no exportar)
previa-cortes-vN.mp4       revisão (sai no exportar)
previa-legenda-vN.mp4      revisão (sai no exportar)
01.mp4                     final, que o aprovar-neogen e o publicador usam
```

## Proteção

Login com a conta Google (`AUTH_MODO=google`, o padrão). O conector do Claude faz o login na primeira conexão, e só os e-mails de `EMAILS_PERMITIDOS` usam as ferramentas. `AUTH_MODO=nenhuma` serve só para testar no computador; o servidor se recusa a subir assim no Cloud Run.

## Cores da legenda

Os padrões vêm do resumo de marca da skill anuncio-whatsapp-neogen: texto cimento `#FCFAF6`, contorno ink `#1B1A18`, destaque primary `#1F4FC8` (só com `destacar_palavra`). Muda pelas variáveis `LEGENDA_COR_*`.

## Drive: por que não conta de serviço

Conta de serviço não tem cota de armazenamento no Drive pessoal: ela lê e move, mas não cria arquivo (dá `storageQuotaExceeded`). O guia do publicador já registra isso. Como o editor precisa criar `01.mp4`, prévias e a pasta `_editor/`, o padrão é `DRIVE_MODO=usuario`: o servidor usa um token OAuth da tua conta, guardado no Secret Manager. `DRIVE_MODO=conta_servico` continua no código para o caso de a pasta ir para um Drive compartilhado do Google Workspace.

## Rodar no computador

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest                      # testes com vídeo curto gerado pelo FFmpeg
```

Precisa do FFmpeg instalado. Para testar o servidor com uma pasta local no lugar do Drive:

```bash
mkdir -p pastas-locais/2026-12-12-reels-teste/bruto   # coloca uns takes .mp4 aqui
AUTH_MODO=nenhuma DRIVE_MODO=local WHISPER_MODELO=tiny python -m editor_reels.server
# MCP em http://localhost:8080/mcp, saúde em http://localhost:8080/saude
# pasta_id = 2026-12-12-reels-teste
```

O teste com o faster-whisper de verdade baixa o modelo, por isso só roda com `WHISPER_TESTE=1 pytest`.

## O que tu configuras no GCP

Tudo num projeto do Google Cloud da NeoGen que tu escolheres para o editor. O gerador de imagens roda no Prefect Horizon e não entra neste deploy.

1. **APIs**: ative Cloud Run, Cloud Build, Artifact Registry, Secret Manager e Google Drive API.
2. **Tela de consentimento OAuth**: tipo Externo, com teu e-mail como usuário. Depois de configurar, publique em **Produção**. Em modo Teste o Google expira o refresh token em 7 dias. Como é só para ti, o Google mostra o aviso de app não verificado e tu segue mesmo assim.
3. **Cliente OAuth para o Drive** (tipo App para computador): baixe o JSON e rode no teu computador:
   ```bash
   pip install google-auth-oauthlib
   python scripts/gerar_refresh_token.py client_secret.json
   ```
   Entre com a conta dona do Drive da NeoGen. O token aparece no terminal.
4. **Cliente OAuth para o login do conector** (tipo Aplicativo da Web). A URL do serviço já é conhecida antes do deploy: `https://editor-reels-<NÚMERO DO PROJETO>.southamerica-east1.run.app` (o número sai de `gcloud projects describe <PROJETO> --format='value(projectNumber)'`). URI de redirecionamento: essa URL + `/auth/callback`.
5. **Segredos no Secret Manager**:
   ```bash
   printf '%s' 'ID-do-cliente-desktop'   | gcloud secrets create editor-drive-client-id --data-file=-
   printf '%s' 'segredo-do-cliente'      | gcloud secrets create editor-drive-client-secret --data-file=-
   printf '%s' 'refresh-token'           | gcloud secrets create editor-drive-refresh-token --data-file=-
   printf '%s' 'segredo-do-cliente-web'  | gcloud secrets create editor-google-client-secret --data-file=-
   python3 -c "import secrets; print(secrets.token_urlsafe(48), end='')" | gcloud secrets create editor-jwt-chave --data-file=-
   ```
6. **Conta de serviço do serviço** (só para rodar e ler os segredos, sem acesso ao Drive):
   ```bash
   gcloud iam service-accounts create editor-reels --display-name "Editor de Reels"
   for s in editor-drive-client-id editor-drive-client-secret editor-drive-refresh-token editor-google-client-secret editor-jwt-chave; do
     gcloud secrets add-iam-policy-binding $s --member serviceAccount:editor-reels@<PROJETO>.iam.gserviceaccount.com --role roles/secretmanager.secretAccessor
   done
   ```

No Drive não há nada para compartilhar no modo `usuario`: o servidor entra como tu.

## Deploy no Cloud Run

7. Deploy, de dentro desta pasta. O jeito curto é `scripts/deploy.sh <PROJETO> <TEU_EMAIL> <CLIENT_ID_WEB>`, que faz o passo 6 e este. O comando por extenso (`<URL>` é a do passo 4):
   ```bash
   gcloud run deploy editor-reels \
     --source . --region southamerica-east1 \
     --service-account editor-reels@<PROJETO>.iam.gserviceaccount.com \
     --memory 4Gi --cpu 2 --concurrency 4 --max-instances 1 --min-instances 0 \
     --no-cpu-throttling --timeout 3600 --execution-environment gen2 \
     --allow-unauthenticated \
     --set-env-vars AUTH_MODO=google,DRIVE_MODO=usuario,WHISPER_MODELO=small,EMAILS_PERMITIDOS=<teu-email>,GOOGLE_CLIENT_ID=<id-do-cliente-web>,URL_PUBLICA=https://<URL> \
     --set-secrets DRIVE_CLIENT_ID=editor-drive-client-id:latest,DRIVE_CLIENT_SECRET=editor-drive-client-secret:latest,DRIVE_REFRESH_TOKEN=editor-drive-refresh-token:latest,GOOGLE_CLIENT_SECRET=editor-google-client-secret:latest,JWT_CHAVE=editor-jwt-chave:latest
   ```
   Confira se a URL que o comando mostra no fim é a mesma de `URL_PUBLICA`. Se for diferente, atualize com `gcloud run services update editor-reels --region southamerica-east1 --update-env-vars URL_PUBLICA=https://<URL nova>` e troque a URI no cliente web.
8. Teste: `curl https://<URL>/saude` deve responder `{"ok": true, ...}`.

Por que esses números:
- `--allow-unauthenticated`: o app do Claude precisa alcançar o servidor; quem barra é o login Google do próprio servidor.
- `--memory 4Gi --cpu 2`: o modelo small do whisper mais o FFmpeg cabem com folga. O disco do Cloud Run fica na memória, então takes brutos muito longos (mais de 1 GB somados) pedem `--memory 8Gi`.
- `--concurrency 4` em vez de 1: assim o `status` responde enquanto um vídeo processa. Os trabalhos em si rodam um de cada vez dentro do servidor.
- `--max-instances 1`: o estado dos trabalhos fica na memória da instância.
- `--no-cpu-throttling`: o trabalho continua depois que a ferramenta responde; sem isso a CPU para entre chamadas. Com `--min-instances 0` não há custo parado.
- `--timeout 3600`: margem para chamadas que esperam o trabalho.

## Conectar no app do Claude

Configurações > Conectores > Adicionar conector personalizado. URL: `https://<URL>/mcp`. Na primeira conexão abre o login do Google; entre com o e-mail de `EMAILS_PERMITIDOS`.

Se o serviço reiniciar, o cadastro do conector feito no login pode se perder; nesse caso, desconecte e conecte de novo no app.

## Fases seguintes

O código já tem o lugar delas (`editor_reels/fases/`). Cada etapa grava um MP4 em `_editor/` e se registra em `estado.json`; a legenda lê a última etapa anterior a ela, e o exportar pega a última de todas.

- Fase 2: `fases/cor.py` (exposição, balanço de branco, LUT neutro) e `fases/audio.py` (ruído, volume, trilha da pasta Trilhas com ducking, exportação só com a voz). Entram entre montagem e legenda.
- Fase 3: ênfase (zoom), sobreposição (B-roll, logo, textos animados) e capa a partir do melhor frame.

## Licenças

- faster-whisper: MIT. FastMCP: Apache 2.0. google-api-python-client e google-auth: Apache 2.0. uvicorn: BSD.
- FFmpeg do Debian (com libx264, GPL): usado como programa separado num servidor privado, sem distribuição.
- Space Grotesk (em `fontes/`): SIL Open Font License, texto em `fontes/OFL-SpaceGrotesk.txt`. Inter: OFL, instalada pelo pacote `fonts-inter`.
- Nenhum trecho do OpenShorts foi copiado; ele serviu só de referência de arquitetura. Fora do projeto: WhisperX (pede GPU) e YOLOv8 (AGPL).
