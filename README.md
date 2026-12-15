# Editor de Reels da NeoGen (fases 1 a 3)

Servidor MCP remoto (Streamable HTTP) que edita os Reels da NeoGen a partir dos takes no Google Drive. Quem decide o que cortar é o Claude no app, lendo a transcrição. O servidor só executa.

```
bruto/ (takes) ─► transcrever ─► Claude escolhe os trechos ─► cortar ─► prévia (ok do Kali)
   ─► aplicar_cor ─► prévia (ok do Kali) ─► tratar_audio (segue direto) ─► legendar ─► prévia (ok do Kali)
   ─► exportar ─► 01.mp4 (+ 01-so-voz.mp4)
```

Cor e áudio são opcionais: sem eles o fluxo é o da fase 1 (cortar → legendar → exportar). Cada etapa trabalha em cima da última anterior que já rodou. Refazer uma etapa invalida as seguintes: o resultado traz `etapas_para_refazer` e um aviso, e as prévias dessas etapas vão para a lixeira.

## Ferramentas

| Ferramenta | O que faz |
|---|---|
| `transcrever(pasta_id)` | Transcreve os takes de `bruto/` com faster-whisper (pt-BR, tempo de cada palavra). Guarda em `_editor/transcricao.json` e não refaz take que não mudou. |
| `cortar(pasta_id, trechos)` | Monta os trechos (arquivo, início, fim) na ordem, em 9:16 1080x1920. Tira pausas e vícios de fala ("é", "tipo", "né", "ãh") dentro dos trechos. Grava `previa-cortes-vN.mp4` (N sobe a cada corte; a anterior vai para a lixeira). `respiro_fim` (padrão 0.25 s) é a folga depois da última palavra de cada pedaço. Devolve `falas_montadas`: as falas no tempo do vídeo montado, no formato do `transcrever` (`[início–fim] texto` e embaixo `palavra@segundo`), também gravadas no campo `falas` de `_editor/montagem.json`. |
| `aplicar_cor(pasta_id)` | Iguala os takes (exposição puxada para a mediana dos takes, no máximo ±20%; balanço de branco gray-world pela metade, no máximo ±8% por canal) e aplica o LUT neutro. `intensidade_lut` vai de 0 (só a correção) a 1. Grava `_editor/cor.mp4` e `previa-cor-vN.mp4` (720x1280). |
| `tratar_audio(pasta_id)` | Corta grave abaixo de 80 Hz, reduz ruído leve (`afftdn`) e nivela a voz em -14 LUFS e pico de -1.5 dBTP (`loudnorm` em duas passadas). Com `clima` (um dos 7 moods da seção Pasta Trilhas), põe uma trilha de `Trilhas/<clima>`: sorteada, ou a de nome `musica`. A trilha abaixa sozinha quando alguém fala (`sidechaincompress`) e volta entre as falas; `volume_trilha_db` (padrão -18) é o volume dela. Sem a pasta ou sem música, segue só com a voz e avisa. Se a voz medir abaixo de -70 LUFS (vídeo mudo ou quase), ela só passa pela limpeza e o volume não é nivelado, para não amplificar ruído; a trilha entra igual e o resultado traz `volume_voz_antes_lufs: null`. `so_voz=True` faz o exportar gravar também `01-so-voz.mp4`. Sem prévia. |
| `legendar(pasta_id)` | Legenda em frases curtas sincronizadas (sem terminar frase em artigo ou preposição e sem palavra sozinha), queimada no vídeo dentro das áreas livres (250 px topo, 340 px base, 60 px lados). `correcoes` troca palavra mal transcrita sem recortar. `estilo` escolhe uma predefinição (veja "Estilos de legenda"); sem `estilo`, sai a legenda simples de antes. Grava `previa-legenda-vN.mp4`. |
| `exportar(pasta_id)` | Gera `01.mp4` (H.264 high, 1080x1920, 30 fps, AAC 128k, abaixo de 50 MB) na pasta do Reels a partir da etapa mais recente (legenda, áudio, cor ou montagem) e manda prévias e intermediários para a lixeira. Se `tratar_audio` rodou com `so_voz`, grava também `01-so-voz.mp4`: o mesmo vídeo, legenda incluída, só com a voz, para postar com um áudio em alta do app. |
| `status(trabalho_id)` | Acompanha um trabalho. Toda ferramenta pesada espera até `esperar_segundos` e, se não terminar, devolve o id. |

`pasta_id` aceita o id ou o link da pasta `NeoGen Posts/1 - A revisar/AAAA-MM-DD-reels-<slug>/`.

Arquivos que o servidor cria na pasta do Reels:

```
_editor/transcricao.json   transcrição (fica)
_editor/montagem.json      cortes, palavras e falas no tempo do vídeo montado (fica)
_editor/estado.json        etapas já feitas (fica)
_editor/legenda.ass, .srt  legenda (fica)
_editor/montado.mp4        intermediário (sai no exportar)
_editor/cor.mp4            intermediário (sai no exportar)
_editor/audio.mp4          intermediário (sai no exportar)
_editor/voz.m4a            voz tratada, só com so_voz (sai no exportar)
_editor/legendado.mp4      intermediário (sai no exportar)
previa-cortes-vN.mp4       revisão (sai no exportar)
previa-cor-vN.mp4          revisão (sai no exportar)
previa-legenda-vN.mp4      revisão (sai no exportar)
01.mp4                     final, que o aprovar-neogen e o publicador usam
01-so-voz.mp4              mesmo vídeo só com a voz (só com so_voz)
```

## Proteção

Login com a conta Google (`AUTH_MODO=google`, o padrão). O conector do Claude faz o login na primeira conexão, e só os e-mails de `EMAILS_PERMITIDOS` usam as ferramentas. `AUTH_MODO=nenhuma` serve só para testar no computador; o servidor se recusa a subir assim no Cloud Run.

## LUT da etapa de cor

O LUT padrão é `editor_reels/luts/neutro-neogen.cube` (33³): só uma curva S leve, igual em R, G e B, com 15% mais contraste nos tons médios. Cinza continua cinza e nenhum matiz é puxado; a saturação sobe um pouco, junto com o contraste. A correção dos takes vem antes e é limitada (±20% de exposição, ±8% por canal), mas um take dominado por uma peça de uma cor só pode perder um pouco dessa cor. Ele é gerado por `python scripts/gerar_lut_neutro.py [destino] [forca]`. Para trocar, substitua o arquivo (entra na imagem no próximo deploy) ou aponte `COR_LUT` para outro `.cube` dentro da imagem.

## Pasta Trilhas

`TRILHAS_PASTA_ID` é o id da pasta "Trilhas" no Drive, com uma subpasta por clima (mood). Os nomes são estes, minúsculos e sem acento (maiúscula na primeira letra também vale):

| clima | quando usar |
|---|---|
| `animada` | ritmo alto, energia |
| `tranquila` | calma, fundo leve |
| `tensa` | suspense, "será que salva?" |
| `divertida` | humor, leve e brincalhona |
| `urbana` | rua, corre, motoboy, hip-hop/trap leve |
| `tecnologica` | eletrônica, bancada, peças e tela |
| `inspiradora` | virada, antes e depois, fechamento positivo |

A lista fica em `CLIMAS`, em `editor_reels/config.py`: o enum do parâmetro, a validação e a descrição da ferramenta saem dela, então um mood novo é uma linha lá. Subpastas fora da lista, como `efeitos` (efeitos sonoros curtos), nunca são usadas como trilha. Se a subpasta de um clima válido não existir ou estiver vazia, o áudio segue só com a voz e o resultado avisa. Formatos aceitos: mp3, m4a, aac, wav, ogg, flac, opus. Música mais curta que o vídeo repete; no fim, fade de 1.5 s. O `scripts/deploy.sh` já põe o id da pasta da NeoGen.

## Estilos de legenda

`legendar(estilo=...)`. As predefinições ficam em `editor_reels/estilos_legenda.py` (só dados: tamanho, cor, contorno e animação se ajustam ali, sem mexer na lógica). Valores em pixels do vídeo final 1080x1920.

| estilo | fonte | texto | palavra falada | fundo | entrada |
|---|---|---|---|---|---|
| `neogen` (recomendado) | Space Grotesk Bold 78 | branco | amarelo-sol | contorno grafite 6 | pop |
| `caixa` | Inter Bold 64 | branco | amarelo-sol | caixa azul da marca, 90% | fade |
| `classico` | Inter SemiBold 62 | branco | sem destaque | contorno preto 4, sombra 2 | nenhuma |
| `impacto` | Space Grotesk Bold 96, maiúsculas, até 2 palavras por frase | branco | amarelo-sol | contorno grafite 8 | pop |

- A palavra falada vira um evento ASS por palavra, com só ela colorida (sem `\k`). Nas pausas entre palavras a frase fica sem destaque; pausa menor que 0,12 s mantém a cor na palavra anterior, para não piscar.
- `pop` (85% → 100% em 90 ms) e `fade` (80 ms) só na entrada da frase; nada de animação de saída.
- `posicao`, `maiusculas` e `destacar_palavra` passados explicitamente valem por cima do estilo.
- Buraco de até 50 ms entre duas frases é fechado, e uma frase nunca passa por cima da seguinte.
- O estilo `caixa` sai em duas camadas: a caixa inteira embaixo e o texto com o destaque por cima. Numa camada só, a libass desenha uma caixa por trecho de cor e as caixas semitransparentes se sobrepõem em faixas.

Sem `estilo`, a legenda é a de antes: texto cimento `#FCFAF6`, contorno ink `#1B1A18`, destaque primary `#1F4FC8` (só com `destacar_palavra`), que mudam pelas variáveis `LEGENDA_COR_*`.

## Cores e fontes da marca

Num lugar só, `editor_reels/marca.py`, para a legenda e os textos e gráficos das próximas sessões: azul da logo `#1F4FC8`, amarelo-sol `#FFC93C`, grafite `#1B1A18`, cimento `#FCFAF6`. As fontes ficam em `fontes/` (Space Grotesk Bold, Inter Bold e Inter SemiBold), passadas para a libass por `fontsdir`; a legenda não depende de fonte do sistema.

## Tempo das palavras no vídeo montado

O `montar` corta cada trecho com o número exato de amostras de áudio e o número de quadros contado pelo tempo acumulado, e junta vídeo e áudio em `concat` separados. Assim o áudio do montado tem exatamente a duração da soma dos cortes (a base do tempo das palavras) e o vídeo nunca se afasta mais de meio quadro, sem acumular. Antes, cada corte crescia uns 26 ms (o primeiro quadro começava atrasado e o `concat` completava o áudio até o fim do quadro), e com 12 cortes a legenda chegava ao fim 0,3 s atrasada.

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
     --memory 4Gi --cpu 2 --concurrency 20 --max-instances 1 --min-instances 0 \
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
- `--concurrency 20`: o `status` e os outros pedidos respondem enquanto um vídeo processa ou um pedido espera o Drive. Os trabalhos em si rodam um de cada vez dentro do servidor. Com 4, poucos pedidos esperando (até 240 s cada) enchiam a instância, e como ela é uma só o Cloud Run passava a responder 429 a tudo (incidente de 14/12/2026).
- O Drive não roda no loop de eventos. Abrir a pasta vai para um pool próprio de 8 threads (`THREADS_ABRIR` em `server.py`); com todas ocupadas (Drive travado), o pedido é recusado na hora em vez de entrar numa fila. A espera pelos trabalhos não usa thread: olha o estado, que fica em memória, 4 vezes por segundo. Assim `status` e `/saude` respondem mesmo com o Drive travado. Um pedido dura no máximo `max(esperar_segundos, 20 s)`: o tempo de abrir a pasta sai da espera, e um Drive travado no abrir vira erro. O cliente do Drive é o padrão do `googleapiclient`, que já tem timeout de 60 s por operação de rede e trata o 308 do upload em partes (um `httplib2.Http` próprio quebraria uploads acima de 16 MB).
- `--max-instances 1`: o estado dos trabalhos fica na memória da instância.
- `--no-cpu-throttling`: o trabalho continua depois que a ferramenta responde; sem isso a CPU para entre chamadas. Com `--min-instances 0` não há custo parado.
- `--timeout 3600`: margem para chamadas que esperam o trabalho.

## Conectar no app do Claude

Configurações > Conectores > Adicionar conector personalizado. URL: `https://<URL>/mcp`. Na primeira conexão abre o login do Google; entre com o e-mail de `EMAILS_PERMITIDOS`.

O login do conector sobrevive a deploys e a instâncias desligadas: o estado do login (criptografado com `JWT_CHAVE`) fica no bucket `<PROJETO>-auth`, montado em `/dados-auth` (`FASTMCP_HOME`). O `scripts/deploy.sh` cria o bucket e dá acesso à conta de serviço. Causa e detalhes em `docs/plano-login-persistente.md`. Se trocar a `JWT_CHAVE`, conecte de novo no app. Na primeira execução, a permissão do bucket recém-criado pode demorar a valer e o deploy pode falhar ao montar o volume; rode o script de novo (ele pode ser repetido sem problema).

## Fases seguintes

O código já tem o lugar delas (`editor_reels/fases/`). Cada etapa grava um MP4 em `_editor/` e se registra em `estado.json`; a legenda lê a última etapa anterior a ela, e o exportar pega a última de todas.

- Fase 2 (pronta): `fases/cor.py` e `fases/audio.py`, entre montagem e legenda.
- Fase 3, sessão 1 (pronta): estilos de legenda e tempo das palavras no vídeo montado.
- Fase 3, próximas sessões: textos e logo, zoom e B-roll, capa (sessão 2); gráficos animados (sessão 3).

## Licenças

- faster-whisper: MIT. FastMCP: Apache 2.0. google-api-python-client e google-auth: Apache 2.0. uvicorn: BSD.
- FFmpeg do Debian (com libx264, GPL): usado como programa separado num servidor privado, sem distribuição.
- Space Grotesk e Inter (em `fontes/`): SIL Open Font License, textos em `fontes/OFL-SpaceGrotesk.txt` e `fontes/OFL-Inter.txt` (Inter 4.1, de github.com/rsms/inter). O pacote `fonts-inter` continua no Dockerfile, mas a legenda usa os arquivos de `fontes/`.
- Nenhum trecho do OpenShorts foi copiado; ele serviu só de referência de arquitetura. Fora do projeto: WhisperX (pede GPU) e YOLOv8 (AGPL).
