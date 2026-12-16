# Editor de Reels da NeoGen

Servidor MCP em Python que edita Reels da NeoGen a partir de takes brutos no Google Drive. Quem decide os cortes é o Claude no app (lendo a transcrição); o servidor só executa. Responda sempre em português.

## Quem e onde

- Dono: Kali, desenvolvedor fullstack em Porto Alegre (RS). Stack de origem: NestJS, React, TypeScript e scripts em Python.
- Máquina: Ubuntu 26.04 (Resolute), i7 11ª geração, 32 GB de RAM, sem GPU. Comandos, instalações e guias são só para Ubuntu. Nada de alternativas para Mac ou Windows.
- Segredos ficam em `.env` por projeto ou no Secret Manager. Não colocar chaves em variáveis de ambiente do sistema.
- A NeoGen é uma assistência técnica de celulares com busca e entrega até 7 km. Os Reels mostram a bancada (às vezes só as mãos), o Kali e a esposa na câmera, e dão atenção especial a motoboys e motoristas de app. Tom: descolado, confiável, com pegada técnica. Nunca prometer conserto em 2 horas (ainda não está em vigor).

## Como o trabalho se divide

- O planejamento acontece no Claude Duet (app), canal de social media da NeoGen. Lá o Claude escreve os pedidos; aqui o Claude Code faz o código, os testes e o deploy.
- Os pedidos de cada fase chegam como texto colado. Antes de codar, mostre um plano curto e espere o ok do Kali.
- Não mude o que o pedido não cobre. Achados fora do escopo vão para um relatório no fim, não para o código.
- Deploy só com o ok do Kali e sempre pelo `scripts/deploy.sh`. Nenhuma mudança no GCP (permissões, segredos, serviços) sem pedir antes.

## Infraestrutura

- Cloud Run: projeto `neogen-editor-reels` (número 165378485831), região `southamerica-east1`, serviço `editor-reels`. O endpoint MCP é `/mcp`, e a checagem de saúde responde `{"ok":true,...}`.
- O MCP de imagens da NeoGen (`neogen-imagens`) é outro serviço e roda no Prefect Horizon, não no Cloud Run. O editor fica no Cloud Run.
- Deploy: `scripts/deploy.sh <PROJETO> <EMAIL> <CLIENT_ID_WEB>`, com argumentos posicionais. O script pede confirmação de conta e projeto (`[s/N]`); fora de um terminal, passe `echo s |` na frente, senão ele sai sem fazer nada. Se `$PROJETO` estiver vazio, use `neogen-editor-reels`. Peça o client id web ao Kali. O script concede `roles/run.builder` à conta de serviço padrão de computação (sem isso o build dá 403 no storage).
- Logs: `gcloud run services logs read editor-reels --region southamerica-east1 --limit 50`. Os avisos de `ld.so.preload` no terminal são do PC local e não têm a ver com o serviço.
- Proteção: login Google (`AUTH_MODO=google`, `EMAILS_PERMITIDOS` com o e-mail do Kali). O conector no app usa esse login.
- O estado do login fica no bucket `neogen-editor-reels-auth` (privado), montado com Cloud Storage FUSE em `/dados-auth` (`FASTMCP_HOME`) e criptografado com a `JWT_CHAVE`. Por isso o login sobrevive a deploys e a instâncias desligadas. O `deploy.sh` cria o bucket e dá `roles/storage.objectUser` à conta de serviço. Isso só é seguro com `--max-instances 1`. Se trocar a `JWT_CHAVE`, o Kali precisa reconectar.
- Concorrência: `--concurrency 20` e `--max-instances 1` no `deploy.sh`. A instância é uma só porque o estado dos trabalhos fica na memória dela (com mais de uma, o `status` pode cair numa instância que não conhece o trabalho). Incidente de 14/12/2026: o `abrir` (Drive, síncrono) rodava no loop de eventos, o Drive lento travou o uvicorn e o Cloud Run respondeu 429 a tudo. Agora o `abrir` roda num pool próprio de 8 threads (recusa na hora quando todas estão presas), o pedido dura no máximo `max(esperar_segundos, 20 s)` e a espera e o `status` não ocupam thread. Chamada nova ao Drive em ferramenta async nunca roda direto no loop.
- Ao mudar a lista de ferramentas, suba `__version__` em `editor_reels/__init__.py`: com o mesmo nome e a mesma versão do servidor, o app pode continuar mostrando a lista antiga.
- Código no GitHub: `lf-kali/neogen-reels-editor` (branch `main`).
- Drive: `DRIVE_MODO=usuario`, com o refresh token OAuth do próprio Kali, porque conta de serviço não cria arquivos no Drive pessoal.
- Segredos no Secret Manager, lidos como `:latest`: `editor-drive-client-id`, `editor-drive-client-secret`, `editor-drive-refresh-token`, `editor-google-client-secret`, `editor-jwt-chave`.
- O app OAuth do Google está publicado em Produção (13/12/2026), então o refresh token do Drive não vence em 7 dias; ele só cai se ficar ~6 meses sem uso, se a senha da conta mudar ou se o acesso do app for removido. Token atual: versão 3 de `editor-drive-refresh-token` (13/12/2026; versões 1 e 2 desativadas). Para regerar: rode `gerar_refresh_token.py` com o JSON do cliente desktop do Drive (`~/Documentos/neogen-auto-post/segredos/desktop/client_secret_…jblg….json`, o mesmo de `editor-drive-client-id`), mande a última linha direto para `gcloud secrets versions add editor-drive-refresh-token --data-file=-` sem mostrar nem salvar, faça um deploy (o segredo `:latest` só é lido quando a instância sobe) e desative a versão antiga.

## Fluxo do editor

Pasta de cada Reels no Drive: `NeoGen Posts/1 - A revisar/<data>-<nome>/`, com os takes em `bruto/`. O servidor guarda arquivos de trabalho em `_editor/` e grava o resultado `01.mp4` na própria pasta, pronto para a skill `aprovar-neogen` mover para `2 - Aprovados`, de onde o publicador posta.

Ferramentas (fases 1 e 2, sessões 1 e 2 da fase 3 e PR A da fase 4), na ordem do fluxo:
1. `transcrever`: faster-whisper (modelo small embutido na imagem, CPU int8), pt-BR, tempo de cada palavra, grava `_editor/transcricao.json`. Não refaz takes que não mudaram.
2. `cortar`: recebe os trechos (arquivo, início, fim), monta em 9:16 (1080x1920, 30 fps), tira silêncios maiores que `silencio_min` e vícios de fala soltos. Folga de `respiro_inicio` 0,08 s e `respiro_fim` 0,25 s (o Whisper marca o fim da palavra cedo, e sem essa folga a última sílaba é cortada). Devolve `falas_montadas` (palavra@segundo no tempo do vídeo montado, para a fase 3 marcar gancho, CTA e ênfases), gravadas também em `_editor/montagem.json`. O `montar` junta vídeo e áudio em `concat` separados, com amostras exatas e quadros contados pelo tempo acumulado: o tempo das palavras bate com o vídeo (antes escorregava ~26 ms por corte).
3. `aplicar_cor`: correção automática por take (exposição até ±20% em direção à mediana dos takes, balanço de branco suave até ±8%) e LUT neutro `editor_reels/luts/neutro-neogen.cube` (gerado por `scripts/gerar_lut_neutro.py`; outro LUT pela env `COR_LUT`). `intensidade_lut` de 0 a 1. Grava `previa-cor-vN.mp4`.
4. `aplicar_efeitos` (`fases/efeitos.py`): zoom de ênfase (`zooms`: início, fim, intensidade 1.05–1.4, seco ou suave, centro) e B-roll (`coberturas` de `broll/`: vídeo ou foto, tela cheia ou janela) numa passada só, sobre a cor (ou a montagem). Grava `_editor/efeitos.mp4`, sem prévia. Zoom: `trim` por quadro + `concat`, só imagem, com ampliação 2x antes do `zoompan` (sem ela o zoom suave treme). B-roll com a mesma correção (`cor.ganho`) e o mesmo LUT da cor, quando ela rodou. Áudio copiado: a voz é a da montagem.
5. `tratar_audio`: limpeza de ruído (`highpass` 80 Hz + `afftdn`), volume em -14 LUFS (loudnorm em duas passadas, pico -1,5 dBTP), trilha da pasta Trilhas do Drive (`TRILHAS_PASTA_ID`) com ducking na fala. `clima` escolhe a subpasta entre os 7 moods de `CLIMAS` em `editor_reels/config.py` (animada, tranquila, tensa, divertida, urbana, tecnologica, inspiradora); mood novo é uma linha lá, que já atualiza o enum do schema, a validação e a descrição da ferramenta. A subpasta `efeitos` (efeitos sonoros, outro projeto alimenta) e qualquer outra fora da lista nunca viram trilha; subpasta vazia ou ausente segue só com a voz e avisa. `musica` escolhe a faixa pelo nome; sem `musica`, sorteia. `volume_trilha_db` padrão -18. `so_voz=True` faz o exportar gravar também `01-so-voz.mp4`. Sem prévia. Abaixo de -70 LUFS (vídeo mudo ou quase) a voz só passa pela limpeza, sem nivelar o volume. `abrir_trilhas` mostra a pasta Trilhas.
6. Camadas (fase 4, `camadas.py`, `motor_html.py`, `fases/compor.py`): elementos por cima do vídeo em `_editor/camadas.json`, sem queimar nada. Cada camada é um corpo JS no contrato `window.CAMADA` (fps 12 ou 30, 1080x1920, `totalQuadros`, `render(q)`, `estaticoAPartir` opcional), renderizado num Chromium sem tela (Playwright) em WebM VP9 com transparência; render em cache por hash (página com kit e fontes + corpo), solto em `_editor/camada-<id>-<hash8>.webm` (o Drive só abre um nível de subpasta). O corpo roda pelo CDP com tempo máximo (30 s para abrir, 2 s por quadro, 300 s no render inteiro), com a rede bloqueada (route para HTTP; WebRTC e WebTransport apagados por init script e Chromium sem UDP fora de proxy e sem resolver nomes). Um compor tem 600 s de render no total; camada que falha não perde o cache das que já renderizaram. O Chromium roda com `--no-sandbox` (padrão do Playwright): risco aceito, porque o corpo é do Claude e não tem rede. `listar_camadas` (só leitura, roda no pool do abrir), `remover_camada` e `compor` (`grao` 0–15; etapa entre `audio` e `legenda`, grava `previa-camadas-vN.mp4`; rodar de novo invalida legenda e capa). Mexer em camada não invalida etapa. Um `cortar` novo devolve `camadas_para_revisar` sem apagar nada. As fontes só do motor (Inter 400 e Space Grotesk 700, woff2) ficam em `editor_reels/motor/fontes/`, fora do `fontsdir` da libass. No PR A ainda não há ferramenta que crie camada (vêm no PR B) e só a mescla `normal` funciona.
7. `legendar`: frases curtas sincronizadas, queimadas com libass nas áreas livres do 9:16, fonte Inter. Quebra de preferência logo depois da pontuação; a palavra que abre a frase seguinte vai com ela. Não termina frase em palavra de ligação nem deixa palavra sozinha. `correcoes` troca palavras mal transcritas sem refazer os cortes (ex.: "Rios" → "Reels"). `estilo` (neogen, caixa, classico, impacto; predefinições em `editor_reels/estilos_legenda.py`) põe contorno, caixa, palavra falada em cor (um evento por palavra, sem `\k`) e entrada pop ou fade; sem `estilo`, sai a legenda simples de antes. Cores da marca em `editor_reels/marca.py`; fontes em `fontes/` (só Inter desde a 0.3.4: ExtraBold no neogen, na legenda simples, no gancho, no CTA e na capa; Black no impacto; Bold no caixa; SemiBold no classico), passadas por `fontsdir`; a imagem não instala o `fonts-inter` do Debian (mesmos nomes, poderia ganhar na busca da libass). `gancho` (no alto, pop + fade, destaque em amarelo-sol), `cta` (no meio, últimos 3 s por padrão, só texto) e `logo` (branca, embaixo do CTA, com fade) entram no mesmo `.ass` e na mesma passada (`textos.py`); frases da legenda que cairiam em cima deles descem para a base. `margem_inferior` (0.3.3; 180–1300 px, só com `posicao="base"`) troca o MarginV da base (padrão 560 desde a 0.3.4, `legenda.MARGEM_BASE`; anúncio da Meta usa 712, `legenda.MARGEM_META`); abaixo de 712 a legenda fica na faixa dos botões, de propósito (decisão do Kali, 15/12/2026). Acima de 712, as frases no tempo do gancho ou do CTA voltam para 560; sem CTA, a margem vale no vídeo todo.
8. `fazer_capa` (`fases/capa.py`): frames nítidos pela variância do Laplaciano (numpy), folha de contato `previa-capa-candidatos-vN.jpg` com 4 candidatos, `capa-frame.png` (frame limpo, para o canvas de design) e, com `titulo` (até 5 palavras), `capa.png` desenhada com o Pillow, título e logo dentro da área 3:4 (y 240–1680). Parte do vídeo do `compor` quando ele rodou (item 13.4 da fase 4, adiantado no PR A). Fica em `estado["capa"]`, fora de `ORDEM`; refazer cortar, cor, efeitos ou compor a invalida (e manda capa e frame para a lixeira), refazer áudio ou legenda não.
9. `exportar`: H.264 1080x1920, 30 fps, AAC, abaixo de 50 MB; com `limpar=True` manda prévias e intermediários para a lixeira. A `capa.png` fica; com a capa pedida e pendente, não limpa e avisa.
10. `status`: trabalhos rodam em segundo plano (`na_fila`, `rodando`, `concluido`, `erro`).

Refazer uma etapa invalida as seguintes (o resultado avisa em `etapas_para_refazer` e as prévias delas vão para a lixeira). Cor, efeitos, áudio, textos e capa são opcionais: a legenda usa a última etapa concluída, e sem os parâmetros novos tudo sai como antes.

Paradas obrigatórias para o Kali aprovar: depois dos cortes, depois da cor e, numa parada só, a prévia da legenda junto com a capa. As prévias são 720x1280, CRF 23, com nome numerado (`previa-cortes-v1.mp4`...), porque o Drive mostra a versão antiga enquanto processa um arquivo sobrescrito.

## Fases

- Fase 1 (concluída em 13/12/2026, revisão `editor-reels-00003-dvz`): transcrever, cortar, legendar, exportar. Primeiro teste completo na pasta `2026-12-13-reels-teste`.
- Fase 2 (concluída em 13/12/2026, versão 0.2.0; ajuste de quebra da legenda na `editor-reels-00008-7wk`; revisão `editor-reels-00009-kk4`, com o token do Drive novo): cor (correção automática de exposição e balanço de branco + LUT fixo, neutro e discreto, com cor fiel, porque o cliente precisa ver a peça e o defeito como são), áudio (ruído, volume padrão, trilha da pasta "Trilhas" do Drive com subpastas animada/tranquila/tensa, ducking na fala, opção só com a voz para quando o Kali postar com um áudio em alta pelo app). Ordem: cortar → cor → áudio → legendar → exportar. Junto vieram as correções dos débitos da fase 1 (legenda, cortes e login).
- Fase 3 (extras), em três sessões:
  - Sessão 1 (concluída em 14/12/2026, versão 0.3.0, revisão `editor-reels-00010-r7x`): estilos de legenda (neogen, caixa, classico, impacto; o impacto destaca em amarelo, porque o azul tinha pouco contraste no grafite) e tempo das palavras no vídeo montado (`falas_montadas`, com a correção do desvio de ~26 ms por corte no `montar`).
  - Entre as sessões 1 e 2 (15/12/2026, versão 0.3.1, revisão `editor-reels-00013-8lq`): correção do travamento 429 (PR #2) e 7 moods de trilha no `tratar_audio` (PR #3).
  - Sessão 2 (concluída em 15/12/2026, versão 0.3.2, revisão `editor-reels-00014-mg2`, PR #5): `aplicar_efeitos` (zoom e B-roll), gancho, CTA e logo no `legendar`, `fazer_capa`. Logos em `marca/` (SVGs do Kali + PNG de cada).
  - Depois da sessão 2 (15/12/2026, versão 0.3.3, revisão `editor-reels-00015-wlp`, PR #6): `margem_inferior` no `legendar`.
  - Versão 0.3.4 (15/12/2026, revisão `editor-reels-00016-glz`, PR #8): tudo em Inter (a Space Grotesk saiu) e margem padrão da legenda 560.
  - Sessão 3: gráficos animados. Virou parte da fase 4 (em HTML, sem Manim).
- Fase 4 (edição em camadas), em 4 PRs, cada um com versão e deploy depois do ok do Kali:
  - PR A (versão 0.4.0, branch `feat/fase4-camadas`): `camadas.json`, motor HTML, `compor`. Em andamento.
  - PR B (0.4.1): `camada_texto`, `camada_logo`, modos de mesclagem e `camada_html`.
  - PR C (0.4.2): `grafico_animado` e `tratar_audio` com `modo_trilha="constante"`.
  - PR D (0.4.3): `camada_midia` e a migração de gancho, CTA, logo e B-roll em janela para camadas.

## Decisões técnicas que não mudam sem o Kali

- Tudo em CPU, sem GPU, com ferramentas abertas: faster-whisper (MIT) e FFmpeg. Nada de WhisperX (pede GPU) nem YOLOv8 (licença obrigaria abrir o código). O OpenShorts (MIT) serve de referência de código.
- O servidor não tem modelo de IA próprio: o Claude no app escolhe os cortes e o gancho.
- A marca entra pelos textos, pela legenda e pela logo, não pela cor do vídeo.
- Áreas da interface do Instagram para os elementos novos: guia de anúncios da Meta (14% topo, 35% base, 6% lados = 269, 672 e 65 px), a mais rígida (decisão do Kali, 15/12/2026). Vale para a legenda nos lados e no topo; na base, a 0.3.2 pôs a legenda em MarginV 712 (termina em y=1208) e a 0.3.4 baixou o padrão para 560 (termina em y=1360, um pouco dentro da faixa dos botões, decisão do Kali, 15/12/2026; anúncio da Meta continua com 712). CTA em y=740 e logo em y=790 ficam acima dela.
- Logo no vídeo e na capa: `marca/neogen-logo-horizontal-branco.png` (branca com bolinha azul). Não desenhar nem gerar logo; logo nova vem do Kali em SVG e é convertida com o Inkscape.
- Capa: Pillow (MIT-CMU) e nitidez em numpy, sem OpenCV. O frame limpo (`capa-frame.png`) vai sempre junto, para outras versões no canvas de design.
- Fase 4 (decisões do Kali, 16/12/2026): área segura da `camada_texto` é a da Meta nos lados e no topo (65 e 269 px) e, na base, o mesmo limite da legenda (termina em y=1360); a palavra de destaque de um texto pode ser amarelo-sol sem fundo, mas o texto inteiro em `sol` pede fundo. Logos das camadas vêm de `marca/` (mesmos nomes do design system), não de `assets/logos/`. Cloud Run segue com `--concurrency 20`: o render já roda um de cada vez pela fila de trabalhos.
- Versões travadas: `faster-whisper==1.2.1` com `av==18.1.1` (o PyAV 19 tirou o parâmetro `metadata_errors` que o faster-whisper usa e quebra a transcrição).

## Testes

- `pytest` grava a saída em `resultados-testes/` (o `conftest.py` cria um arquivo com data e hora e o `ultimo.txt`).
- O teste do Whisper real (`tests/test_whisper_real.py`) só roda com `WHISPER_TESTE=1`. Rode antes de qualquer deploy que mexa em transcrição ou dependências.
- O FFmpeg precisa estar instalado no sistema (`sudo apt install -y ffmpeg`).

## Débitos conhecidos

- Legenda (casos raros, baixa prioridade): texto que termina numa palavra de ligação sozinha depois de pausa, com a linha anterior também terminando em ligação, sai "numa dos" | "as"; uma palavra que abre frase fica sozinha quando a frase seguinte já tem 5 palavras ("Pronto." | "E" | "agora vamos trocar a tela."); frase de uma palavra com menos de 0,3 s pode encostar no início da seguinte. No impacto (Inter Black 88, maiúsculas), uma palavra única muito longa passa da largura útil de ~870 px ("ELETRODOMÉSTICOS" ~951 px, já invade os 65 px laterais da Meta); a legenda não reduz o tamanho sozinha (a Space Grotesk 96 tinha o mesmo problema).
