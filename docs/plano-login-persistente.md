# Plano: login do conector que não cai a cada deploy

Status: implementado no `scripts/deploy.sh` e validado em 13/12/2026 (bucket `neogen-editor-reels-auth`, montado em `/dados-auth`). O login sobreviveu ao deploy da revisão `editor-reels-00007-s7t` sem reconectar. O código Python não mudou.

## Resumo

O login cai porque o servidor guarda o estado do login (cadastro do conector e tokens) num disco que some a cada revisão nova e a cada vez que a instância é desligada. A chave que assina os tokens (`JWT_CHAVE`) não muda e não é a causa. A correção proposta guarda esse estado num bucket do Cloud Storage montado como pasta no Cloud Run. São 2 linhas de configuração no deploy, e `editor_reels/auth.py` não muda.

## Causa

O `GoogleProvider` do FastMCP 4.2.9 funciona como um proxy OAuth. Depois do login com o Google, ele emite um token próprio para o Claude e guarda quatro coisas:

- o cadastro do conector do Claude (registro dinâmico de cliente);
- os tokens do Google de cada login;
- o mapa "id do token emitido (jti) → tokens do Google";
- os refresh tokens.

Sem um `client_storage` configurado, o FastMCP grava tudo isso em arquivos criptografados em `~/.local/share/fastmcp/oauth-proxy/<impressão da chave>/` (`fastmcp/server/auth/oauth_proxy/proxy.py`, linhas 637 a 660).

No Cloud Run esse diretório fica num disco em memória que pertence à instância. Ele é zerado em dois casos:

1. **Deploy novo:** a revisão nova sobe com o disco vazio.
2. **Instância desligada por falta de uso:** com `--min-instances 0`, o Cloud Run desliga a instância parada depois de alguns minutos, e a próxima chamada sobe uma instância limpa.

O token que o Claude guardou continua com a assinatura válida, porque `JWT_CHAVE` é o mesmo. Mas o servidor não acha mais o `jti` no mapa e recusa o token. É o que aparece no log logo depois do deploy:

```
... expired): jti=_BI4whXZlS9GbRsc...
Auth error returned: invalid_token (status=401)
```

O refresh também falha, porque os refresh tokens estavam no mesmo disco. Por isso o Claude precisa refazer o login do zero.

Descartei as outras hipóteses:

- **Chave mudando entre revisões:** não acontece, porque `JWT_CHAVE` vem do Secret Manager (`editor-jwt-chave:latest`) e é a mesma em todas as revisões.
- **Token sem refresh:** o FastMCP emite refresh token, mas ele mora no mesmo disco que some.
- **Tempo de vida curto:** o token de acesso dura 1 hora e é renovado pelo refresh. Isso só incomoda porque o refresh se perde.

## Correção proposta

Montar um bucket do Cloud Storage como pasta na instância (Cloud Storage FUSE, suportado no ambiente gen2 que o serviço já usa) e apontar o FastMCP para ela com `FASTMCP_HOME`. Os arquivos continuam criptografados pelo próprio FastMCP, com chave derivada de `JWT_CHAVE`, então o bucket guarda só dados ilegíveis sem o segredo.

### Uma vez, no projeto

```bash
PROJETO=neogen-editor-reels
BUCKET=neogen-editor-reels-auth
SA=editor-reels@${PROJETO}.iam.gserviceaccount.com

gcloud storage buckets create gs://${BUCKET} --project ${PROJETO} \
  --location southamerica-east1 --uniform-bucket-level-access --public-access-prevention

gcloud storage buckets add-iam-policy-binding gs://${BUCKET} \
  --member serviceAccount:${SA} --role roles/storage.objectUser
```

### No `scripts/deploy.sh`

Os dois comandos acima entram antes do `gcloud run deploy`, cada um protegido por um "se ainda não existe", como já é feito com a conta de serviço. No `gcloud run deploy`, acrescentar:

```bash
  --add-volume name=auth,type=cloud-storage,bucket=${BUCKET},mount-options="uid=1000;gid=1000;implicit-dirs" \
  --add-volume-mount volume=auth,mount-path=/dados-auth \
```

e `FASTMCP_HOME=/dados-auth` no `--set-env-vars`.

- `uid=1000;gid=1000`: o servidor roda como o usuário `app` (uid 1000, conferido na imagem `python:3.12-slim`), que precisa escrever na pasta.
- `implicit-dirs`: o FastMCP cria subpastas, e com isso o FUSE enxerga as pastas mesmo quando o bucket só tem os arquivos.

### Depois do primeiro deploy com o bucket

Desconecte e conecte o conector uma última vez no app do Claude, porque o login atual está no disco antigo. Daí em diante o login sobrevive a deploys e a instâncias desligadas.

## Custo e riscos

- **Custo:** praticamente zero. São poucos KB guardados, e o tráfego é de algumas leituras e gravações por chamada de ferramenta.
- **Latência:** cada chamada lê o mapa do token no bucket, o que soma algumas dezenas de ms. É pouco perto do tempo de processar vídeo.
- **Concorrência:** o FUSE não é um disco de verdade, e duas instâncias gravando o mesmo arquivo podem se atropelar. Hoje é `--max-instances 1`, então isso não acontece. Se um dia subir para mais de uma instância, o certo é trocar para um banco (abaixo).
- **Trocar a `JWT_CHAVE`:** o FastMCP separa a pasta pela impressão da chave. Com chave nova, os dados antigos ficam ilegíveis e são ignorados. Funciona, mas exige refazer o login.
- **Lixo antigo:** o FastMCP só limpa entradas vencidas no armazenamento padrão. Neste esquema ele continua sendo o padrão, só que numa pasta persistente, então a limpeza segue valendo.

## Alternativas avaliadas

| Opção | Prós | Contras |
|---|---|---|
| **Bucket + `FASTMCP_HOME` (proposta)** | Nenhuma mudança no código; custo zero; usa o que o FastMCP já faz | Depende do FUSE; serve para uma instância |
| Firestore (`client_storage` com `FirestoreStore` do py-key-value) | Banco de verdade; aguenta várias instâncias | Biblioteca nova (`google-cloud-firestore`), ativar a API e criar o banco, mudar `auth.py` |
| `--min-instances 1` | Uma linha | Cobra a instância parada 24 h (com `--no-cpu-throttling`, CPU sempre alocada) e não resolve o deploy |
| Não fazer nada | — | Refazer o login a cada deploy e depois de cada pausa longa |

## Como validar

1. Fazer o deploy com o bucket e conectar o conector.
2. Rodar `status` com um id qualquer pelo Claude: tem que responder, mesmo que com erro de trabalho.
3. Fazer outro deploy sem mudança nenhuma e repetir o passo 2 sem reconectar. Os logs não podem mostrar `invalid_token`.
4. Esperar uns 20 minutos sem uso (instância desligada) e repetir o passo 2.
5. Conferir `gcloud storage ls -r gs://neogen-editor-reels-auth`: tem que haver arquivos em `oauth-proxy/`.
