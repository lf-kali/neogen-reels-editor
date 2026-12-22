# Fase 4: edição em camadas — decisões e andamento

Situação em 16/12/2026. Este relatório resume como a fase 4 foi dividida, onde a implementação segue o código e não o pedido, as decisões do Kali e o andamento: o que foi feito, o que está em curso e o que falta.

## 1. Resumo

- **PR A (0.4.0): concluído.** Entregou `camadas.json`, o motor HTML e o `compor`. Está no ar na revisão `editor-reels-00017-xvc` e entrou na `main` pelo PR #10.
- **PR B (0.4.1): concluído.** Texto e logo pelo ffmpeg (decisão do Kali, seção 4), 11 modos de mesclagem, `camada_html` e a prévia composta. No ar na revisão `editor-reels-00018-sxs` e na `main` pelo PR #11.
- **PRs C e D: ainda não começaram.**

## 2. Divisão em 4 PRs

A fase segue a ordem de implementação da seção 11 do pedido. Ela foi partida em quatro entregas, cada uma com versão própria e deploy depois do ok do Kali. Assim, cada parte vai para o ar e é testada no app antes da seguinte.

| PR | Versão | Itens da seção 11 | Conteúdo | Estado |
|---|---|---|---|---|
| A | 0.4.0 | 1 a 3 | `camadas.json`, `listar_camadas`, `remover_camada`, motor HTML (contrato, transparência, cache, travas), `compor` com camadas normais, `grao` e prévia | No ar e na `main` |
| B | 0.4.1 | 4 a 7 | `camada_texto` e `camada_logo` pelo ffmpeg (libass e PNG oficial), modos de mesclagem com o teste de ouro, `camada_html` com `previa_quadro` | No ar e na `main` |
| C | 0.4.2 | 8 e 9 | `grafico_animado` (número, barras, lista) em HTML e `tratar_audio` com `modo_trilha="constante"` | Não começou |
| D | 0.4.3 | 10 | `camada_midia` e a migração da seção 13: gancho, CTA e logo saem do `legendar`, e o B-roll em janela sai do `aplicar_efeitos` | Não começou |

Por que separar assim:

- **PR A:** é a base, e nenhuma ferramenta de camada funciona sem ela.
- **PR B:** reúne as primeiras camadas de verdade (texto, logo e HTML) e a mesclagem, que só faz sentido com camadas reais para testar.
- **PR C:** junta os dois itens que têm referência externa para bater: o modelo de gráfico da skill e o `mixar.py`, com -14,6 LUFS.
- **PR D:** a migração muda o comportamento de ferramentas que já estão em uso (`legendar` e `aplicar_efeitos`). Por isso fica num PR separado, como o próprio pedido sugere, e só depois de as camadas estarem estáveis.

## 3. Onde a implementação segue o código, e não o pedido

O pedido diz para seguir o padrão do código quando os dois discordarem, e anotar a diferença. Estas são as diferenças.

### 3.1 Já implementadas no PR A

| Assunto | Pedido | Implementado | Motivo |
|---|---|---|---|
| Arquivo de render | `_editor/camadas/c3-<hash8>.webm` | `_editor/camada-c3-<hash8>.webm`, solto em `_editor/` | O acesso ao Drive do servidor só abre um nível de subpasta |
| Execução do corpo JS | `page.evaluate` e HTML na página | O corpo roda pelo CDP (`Runtime.evaluate`), com tempo máximo no CDP e no Playwright | Um loop infinito ou um timer em loop prendia o `page.evaluate` para sempre; com o CDP, vira erro claro |
| Fontes no disco | Inter 400/600/800 e Space Grotesk 700 | Inter 600 e 800 vêm de `fontes/` (TTF); Inter 400 e Space Grotesk 700 ficam em `editor_reels/motor/fontes/` (woff2) | Uma Inter 400 dentro de `fontes/`, que é a pasta de fontes da legenda (libass), poderia ganhar da Bold na legenda |
| `kit.js` | Trocar a fonte padrão dos textos para Inter | Título, fita e a linha pequena do selo em Inter 800; os números de destaque de selo e adesivo ficam em Space Grotesk 700 | Segue a exceção que o próprio pedido abre para o número de destaque |
| Chromium na imagem | `playwright install --with-deps chromium` | `--with-deps --only-shell chromium` (headless shell) | Imagem menor; o servidor não precisa do navegador completo |
| Codificação do WebM | Linha de ffmpeg da seção 4.2 | A mesma linha, mais `-auto-alt-ref 0` | Mantém a transparência no VP9 em modo realtime |
| Travas de rede | Bloquear com `page.route` | `route` mais bloqueio de WebSocket, de service worker, de WebRTC e WebTransport, Chromium sem UDP fora de proxy e sem resolver nomes | Na primeira revisão, o WebRTC mandava UDP por fora do `route` |
| Limites | HTML de 2 MB, 900 quadros, 30 s para abrir, 2 s por quadro | Os mesmos, mais 10 s por print, 300 s por camada, 600 s por `compor`, teto de 512 MB no heap do V8 e um vigia que derruba o Chromium acima de 1536 MB | A fila de trabalhos tem um worker só e o serviço tem uma instância com 4 GiB: um render preso ou guloso derrubaria tudo |
| Concorrência | 1 por instância nos trabalhos de render | O Cloud Run segue com `--concurrency 20` | O render já roda um de cada vez pela fila serial (decisão do Kali) |
| Falha numa camada | Não especificado | Os renders que deram certo ficam no cache e o próximo `compor` continua dali | Evita refazer camadas boas por causa de uma ruim |
| `compor` desatualizado | Não especificado | O `compor` guarda a assinatura das camadas; `legendar` e `exportar` avisam quando há camadas e o `compor` não rodou ou ficou velho | Sem isso, o vídeo podia sair sem as camadas sem ninguém perceber |
| `fazer_capa` | Item 13.4, junto com a migração (PR D) | Adiantado para o PR A: a capa parte do vídeo do `compor` quando ele existe | É pequeno e depende só do `compor` |

### 3.2 Implementadas no PR B

| Assunto | Pedido | Implementado | Motivo |
|---|---|---|---|
| Motor do texto e da logo | Chromium (motor HTML), como todas as camadas | **ffmpeg**: texto pelo libass (o mesmo da legenda e do gancho) e logo pelo PNG oficial de `marca/` sobreposto e escalado; o motor HTML fica só para `camada_html` e `grafico_animado` | Decisão do Kali: mais leve, sem Chromium, sem JavaScript rodando no servidor, e já testado em produção |
| Posição e tamanho | Grade ou `{x, y}`; tamanho por nome ou px | Os mesmos, e **valores explícitos são respeitados à risca**: `{x, y}`, tamanho e largura em px não são empurrados nem reduzidos, só avisam se saírem da área segura. A posição por grade continua encaixada na área segura. Editar por `id` aceita só os campos que mudam | Decisão do Kali: poder pedir os valores que quiser |
| Área segura da `camada_texto` | 250 px no topo, 340 px na base, 60 px nos lados | 269 px no topo, 65 px nos lados (guia da Meta) e a base terminando em y=1360, o mesmo limite da legenda | Decisão do Kali |
| Medida do texto | `getBBox` no Chromium | Medida no Python com o Pillow e os mesmos arquivos Inter, para encaixar a grade e desenhar a caixa | Sem Chromium; pode diferir do libass em poucos px |
| Caixa com raio de 12 px | CSS/SVG | Desenho vetorial do libass (`\p1`, cantos por curvas de Bézier), com o tamanho medido antes; a faixa é o mesmo desenho, sem raio, de borda a borda | O libass não tem caixa arredondada pronta; assim caixa e faixa entram nas mesmas passadas (cor e máscara) |
| Mesclagem em texto | Camada com transparência no `blend` | Mescla `normal` (o caso comum): o texto é queimado direto no `compor`. Outras mesclas: duas passadas do libass (cor e máscara) juntadas com `alphamerge`, e daí o mesmo `blend` das outras camadas | O libass desenha a cor mas não grava a transparência (testado em 16/12/2026: canal de transparência todo em zero) |
| Nomes dos modos no ffmpeg | `colordodge`, `colorburn` | `dodge` e `burn` (os nomes do ffmpeg) e, nesses dois, a camada entra como primeira entrada do `blend` | Os nomes da tabela do pedido não existem no ffmpeg. Na ordem dos outros modos, dodge e burn davam 18 dB contra o Chromium; com a camada primeiro, 51 e 59 dB |
| Mesclagem: conversão de cor | `blend` sobre a base | Base e camada em `gbrap` (RGB com transparência), não em `gbrp`; o `overlay` final da mescla mistura em RGB | O ffmpeg 8.0.1 estraga as últimas 8 colunas (pretas) na conversão de yuv420p para `gbrp` com largura 1080; `gbrap` sai certo. Em RGB, o quadro com uma camada mesclada muda até 2 níveis (invisível); em yuv420 o vídeo ficaria intocado, mas a cor borraria na borda das letras (até 12 níveis) |
| Resultado do teste de ouro | PSNR > 40 dB em 5 modos; registrar os outros | multiply 52,0; screen 53,6; overlay 48,4; darken 62,0; lighten 61,9; difference 58,9; exclusion 48,0; hard-light 48,1; color-dodge 51,1; color-burn 59,4; soft-light 33,8 dB (fórmula diferente da do CSS, acima de 30, só registrado) | O teste exige 40 dB nos 5 modos do pedido e também nos outros que já passam, para pegar regressão |
| Prévia e texto mesclado: faixa de cor | Não especificado | A prévia passa pelo mesmo yuv420p do vídeo e converte para RGB com a faixa explícita (tv para cheia); as duas passadas do texto mesclado são desenhadas em yuv444p | Achado na revisão: o filtro `ass` entrega YUV sem faixa marcada (a prévia mostrava o texto branco em 235 e o contorno em 37, contra 255 e 15 no vídeo) e, no ffmpeg 8, desenha o branco em 235 sobre RGB, o que deixava a máscara a 92% e o texto mesclado mais apagado que o normal |
| Tempo infinito | Não especificado | `inicio` e `fim` precisam ser finitos | Um `fim` infinito era gravado e quebrava todo `compor` depois |
| Mescla da logo | Qualquer modo | Só `normal` | A logo é a marca e não deve mudar de cor com o vídeo |
| Entrada `carimbo` da logo | Escala de 135% a 100% | `pad` para uma tela fixa e `zoompan` de 1,35x a 1x | No ffmpeg 7.1 da imagem, o `pad` recusa quadros que mudam de tamanho (`scale` com `eval=frame` quebrava o `compor`) |
| Camada estática (correção do PR A) | Segurar o último quadro | O `tpad` que segura o quadro vem antes do `setpts` que desloca a camada | No ffmpeg 7.1 da imagem, com o `tpad` depois, a camada estática sumia logo depois da entrada. O bug está no ar na 0.4.0 e passou porque os testes rodaram com o ffmpeg 8 do PC; achado ao rodar os testes dentro da imagem |
| Fontes do texto | Inter 400/600/800 e Space Grotesk 700 | Pasta de fontes própria das camadas (`fontes-camadas`, montada no temporário a cada `compor`), separada de `fontes/`: Inter 600 e 800 em TTF vêm de `fontes/`, Inter 400 e Space Grotesk 700 em woff2 vêm de `editor_reels/motor/fontes/` (o libass lê woff2). O peso vai pelo nome da família ("Inter SemiBold", "Inter ExtraBold"), porque o libass ignora o peso numérico | Uma Inter 400 em `fontes/` poderia ganhar da Bold na busca da legenda |
| Tamanho em px | px do CSS | O px é o "em" do CSS, como no Chromium: o tamanho no `.ass` é px × (usWinAscent + usWinDescent) / unitsPerEm de cada fonte | O libass mede o tamanho pela altura da linha, não pelo em; sem o fator, o texto sairia ~20% menor |
| `largura_max` padrão | 960 px | A largura útil da área segura (950 px); a faixa vai de borda a borda | 960 passa dos 65 px laterais da Meta |
| Redução automática | Não detalhado | Só com tamanho por nome: o texto que não cabe desce de 2 em 2 px até 48 px e o resultado volta em `ajustes`. Tamanho em px nunca é reduzido | Decisão do Kali: valor explícito é respeitado à risca |
| Amarelo-sol | `sol` só com `fundo` | O texto inteiro em `sol` pede fundo; um parâmetro novo, `destaque`, deixa uma palavra em `sol` sem fundo | Decisão do Kali |
| Pasta das logos | `assets/logos/` | `marca/`, com os mesmos nomes do design system (as 3 montagens x 3 variantes já existem, em SVG e em PNG de 1200 px) | Decisão do Kali; os arquivos já estão no repositório |
| Saída `fade` | Não detalhado | `\fad` do libass no texto e `fade` de transparência do ffmpeg na logo | Tudo dentro da passada do `compor` |
| Variante `auto` da logo | Medir a luminosidade no meio do intervalo | Medida no `compor`, sobre o vídeo base dele; a variante escolhida volta nos `ajustes` | Se a cor for refeita depois, a escolha acompanha o vídeo |
| Onde fica o código | Não especificado | Módulos novos: `area.py` (área segura e grade), `camada_texto.py`, `camada_logo.py`, `camada_html.py`, `ferramentas_camadas.py` (as ferramentas e a prévia) e `apoio.py` (funções de estado e prévia, tiradas do `pipeline.py` sem mudar o comportamento) | O `pipeline.py` tinha 713 linhas, e o limite do projeto é 800; agora tem 623 |
| Prévia composta | `previa_quadro` da camada | Um PNG do quadro naquele instante com todas as camadas, na mesma cadeia de filtros do `compor`, no meio do intervalo da camada. Se a prévia falhar, a camada continua gravada e o erro vira aviso | Decisão do Kali: ver a camada no contexto, por cima e por baixo das outras |

## 4. Decisões do Kali na fase 4

| Data | Decisão |
|---|---|
| 16/12/2026 | Aprovou a divisão em 4 PRs e o começo pelo PR A |
| 16/12/2026 | Área segura da `camada_texto`: a da Meta nos lados e no topo (65 e 269 px) e, na base, o mesmo limite da legenda (termina em y=1360) |
| 16/12/2026 | A palavra de destaque pode ser amarelo-sol sem fundo; o texto inteiro em `sol` pede fundo |
| 16/12/2026 | Logos das camadas vêm de `marca/`, não de `assets/logos/` |
| 16/12/2026 | Cloud Run segue com `--concurrency 20` |
| 16/12/2026 | Os arquivos do teste de áudio constante ("All Night Dance" e "Vamos até você") são buscados no Drive pelo conector |
| 16/12/2026 | Commit e PR só depois de a revisão adversarial aprovar |
| 16/12/2026 | Corrigir os dois achados médios da 3ª revisão (teto de memória do Chromium e aviso de `compor` desatualizado) antes do deploy |
| 16/12/2026 | Deploy da 0.4.0 com o mesmo client id de antes |
| 16/12/2026 | Registrar no CLAUDE.md os achados não tratados e as metas de desempenho, para resolver nas próximas etapas |
| 16/12/2026 | Merge do PR #10 e começo do PR B |
| 16/12/2026 | `camada_texto` e `camada_logo` pelo ffmpeg (libass e PNG oficial), não pelo motor HTML; o HTML fica para `camada_html` e `grafico_animado` |
| 16/12/2026 | Posições e tamanhos das camadas editáveis, com os valores que o Kali pedir: valor explícito é respeitado à risca e só avisa fora da área segura; a grade continua encaixada nela |
| 16/12/2026 | `previa_quadro` composta: o PNG mostra o quadro com todas as camadas naquele instante; na `camada_html` sempre, na `camada_texto` e na `camada_logo` como opção (desligada por padrão) |
| 16/12/2026 | `camada_html` com `modo="tela_cheia"`: o servidor põe um fundo sólido atrás da cena (`cor_fundo`, padrão grafite) |
| 16/12/2026 | Área de proteção da logo: fica dentro da área segura (pela grade); se encostar numa `camada_texto` no mesmo intervalo, avisa sem mover. Símbolo sozinho com mínimo de 24 px de altura |
| 16/12/2026 | Medida de desempenho no Cloud Run na pasta `2026-12-13-reels-teste` |
| 16/12/2026 | Deploy da 0.4.1 e merge do PR #11; antes do PR C, resolver os campos que não voltam ao padrão depois de editados |
| 16/12/2026 | Aceito o risco do Chromium com `--no-sandbox` (padrão do Playwright; o sandbox pede recursos que o Cloud Run não garante) |
| 20/12/2026 | PR D: gancho e CTA viram `grafico_animado` com um tipo novo, `frase` (`texto` até 90, `destaque`), com a estilização dos outros gráficos (painel a 80%, Inter 800, entrada de 0,4 s, estático em 70%, 2 a 6 s); no lugar de `camada_texto`, como o pedido previa |
| 20/12/2026 | PR D: a logo do `legendar` vira `camada_midia` com o PNG de `marca/`; arquivo de `marca/` não recebe cor, LUT nem zoom, e usa sempre mescla normal |
| 20/12/2026 | PR D: a legenda lê o `camadas.json` só para consultar e desvia das caixas de `camada_texto` e dos painéis de gráfico (base 560; se a base estiver ocupada, logo acima da caixa) |
| 20/12/2026 | PR D: a logo fica 30 px abaixo do painel do CTA, não em y=790 (no teste visual, o painel centrado em y=860 cobria a logo); a legenda desvia também dela |

## 5. O que foi feito, o que está em curso e o que falta

### 5.1 Feito (PR A, 0.4.0)

- **Esquema e gestão:** `camadas.json` com gravação atômica, edição por `id`, remoção, `listar_camadas` e `remover_camada`. Um `cortar` novo devolve `camadas_para_revisar` sem apagar nenhuma camada.
- **Motor HTML:** Chromium sem tela, fundo transparente, WebM VP9 com transparência, cache por hash e camada estática (renderiza só a entrada e segura o último quadro), mais as travas da seção 3.1.
- **`compor`:** camadas normais numa passada só de ffmpeg, `grao` de 0 a 15, prévia `previa-camadas-vN.mp4`. Rodar o `compor` de novo invalida a legenda e a capa.
- **Avisos:** `legendar` e `exportar` avisam quando o `compor` está faltando ou desatualizado.
- **Testes:** 237 passaram e 1 foi pulado. O teste do Whisper real também passou.
- **Imagem e medidas locais:** a imagem foi conferida localmente com o usuário `app`, sem rede e com 4 GB.
  - Render de 15 quadros de entrada em 2,0 a 2,35 s.
  - WebRTC ausente.
  - Uma camada de 3 GB é barrada em cerca de 1 s.
- **Revisão:** quatro rodadas de revisão adversarial, até a aprovação.
- **Deploy e entrega:** revisão `editor-reels-00017-xvc`, saúde `{"ok":true,"versao":"0.4.0"}`. PR #10 com merge na `main` em 16/12/2026.

### 5.2 Feito no PR B (0.4.1), em revisão

- **`camada_texto`** pelo libass: tamanho por nome ou px, peso, fonte, posição pela grade (encaixada na área segura) ou `{x, y}` livre, alinhamento, `largura_max`, cor, contorno, caixa e faixa, entradas `corte`, `sobe`, `carimbo` e `fade`, saída `fade`, `destaque` e `ajustes`. A medida do Pillow fica a ±2 px do desenho do libass (±4 na Space Grotesk).
- **`camada_logo`** pelo PNG de `marca/`: 3 montagens, variante `auto` (luminosidade do vídeo no meio do intervalo, medida no `compor`), largura livre com mínimo, as mesmas entradas e saídas, aviso quando encosta num texto.
- **`camada_html`**: cena `{dur, fn}` embrulhada no contrato do motor, `tela_cheia` com `cor_fundo`, camada estática.
- **Compositor**: texto, imagem e WebM na mesma passada; 11 modos de mesclagem; prévia composta de um quadro.
- **Edição por `id`** só com os campos que mudam, nas três ferramentas.
- **Testes:** a suíte inteira passa (1 pulado, o do Whisper real). 34 testes novos, entre eles o de ouro da mesclagem, o de transparência fora da caixa e a medida contra o libass.

### 5.3 Ainda vai ser feito

- **PR C (0.4.2), em revisão:** `grafico_animado` e `tratar_audio` com `modo_trilha="constante"`. Ver a seção 5.4.
- **PR D (0.4.3), no ar (revisão `editor-reels-00022-chg`, 21/12/2026):** `camada_midia` e a migração de gancho, CTA, logo e B-roll em janela. Ver a seção 5.5.
- **Metas que faltam medir:**
  - **Desempenho no Cloud Run:** `compor` de um Reels de 30 s com 4 camadas em menos de 60 s. A meta de texto de 3 s em menos de 5 s muda de sentido, porque o texto não passa mais pelo Chromium: vira o custo do texto dentro do `compor`. Precisa da `camada_texto` (PR B) e de uma pasta de teste no Drive.
  - **Áudio constante:** ±0,3 LUFS da referência. Medido no PC no PR C: -14,7 LUFS contra -14,6 do `mixar.py` (dentro da margem).
  - **Compor depois do PR #13:** ~49 s no serviço (antes ~75 s), medido pelo Kali em 17/12/2026.
- **Pendências do PR A, registradas no CLAUDE.md:**
  - **Vigia de memória:**
    - ele acha o Chromium pelo nome do processo, o que precisa ser conferido a cada atualização do Playwright;
    - uma exceção inesperada dentro dele o desliga em silêncio;
    - ele mata todos os Chromium do processo, o que é seguro enquanto a fila for serial.
  - **Mensagem de erro do render:** hoje é genérica.
  - **Prazo do `compor`:** não conta a abertura da página.
  - **Licenças das fontes:** faltam os textos de licença (OFL) da Inter 400 e da Space Grotesk.

### 5.4 PR C (0.4.2)

- **`grafico_animado`** (`grafico.py`, `criar_grafico` em `ferramentas_camadas.py`): segue o pedido `graficos-animados-claude-code.md`, com dois acréscimos aprovados no plano: `restaurar` (duracao, modo, posicao, fundo, titulo, transicao_fundo, z) e, na edição, `dados` trocando o conjunto inteiro (trocar o `tipo` pede `dados` novos). O desenho é medido em Python e guardado na camada (`desenho`); o motor só anima. Os textos dos dados entram escapados no SVG.
- **`tratar_audio` com `modo_trilha="constante"`** (`fases/audio.py`): porte do `mixar.py`, com três adaptações aprovadas: a voz passa pela limpeza (`highpass` + `afftdn`) antes do ganho, a trilha repete quando é mais curta que o vídeo, e o `so_voz` continua em -14 LUFS. A trilha é lida com `-stream_loop`, então a repetição recomeça do início da música, não de `inicio_trilha`.
- **Decisões do Kali (20/12/2026), sobre o que o pedido não definia ou onde eu tinha divergido:**
  - barras sem destaque em `#D2D1CD`, como no pedido (não o `K.cimento`, `#F5F3EF`): confirmado;
  - posição da unidade nas barras (`R$ 320`, `45%`, `30 min`): mantida;
  - casas decimais das barras (0 quando todos os valores são inteiros, senão 2): mantidas;
  - o número herói pode ficar abaixo de 170 px: um número longo (ex.: `R$ 1.250,50`, `1.000.000`) encolhe até caber, com piso de 96 px (o piso é escolha minha, quase o dobro do título de 56 px);
  - na `tela_cheia`, o Kali escolhe a entrada do fundo: `transicao_fundo` `seca` (padrão, o fundo aparece de uma vez) ou `gradual` (o fundo entra em 0,4 s junto com o conteúdo). Na sobreposição o parâmetro só avisa, porque o painel já entra com o conteúdo.
- **Render medido no PC (2 núcleos):** ~8 s para um gráfico de 3 s (64 quadros até o estático; ~80 ms por quadro, dos quais ~45 ms são o print do Chromium). Um gráfico de 6 s leva ~11 s no PC. Recortar o print ao painel economizou só ~10 ms por quadro no teste.

### 5.5 PR D (0.4.3)

- **`camada_midia`** (`camada_midia.py`, `criar_midia` em `ferramentas_camadas.py`, entrada `midia` no compositor): seção 13.3 do pedido, toda pelo ffmpeg. `arquivo` de `broll/` (vídeo ou foto) ou `marca/<arquivo>.png`; `inicio_no_arquivo`; `largura` (padrão 720, altura pela proporção); `posicao` pela grade (padrão topo) ou `{x, y}`; `raio` 24; `borda` `nenhuma` ou `{cor, espessura}`; `entrada` e `saida` fade; `mescla`, `opacidade`, `z` 15, `restaurar`, `previa`. Cantos por uma máscara PNG (segunda entrada do ffmpeg) multiplicada pela transparência da mídia, para não estragar o fundo transparente da logo. Mídia de `broll/` com a cor e o LUT do B-roll e zoom lento na foto; `marca/` sem nada disso. Áudio ignorado. As animações de entrada e saída são as da `camada_logo` (a parte comum virou `camada_logo.cauda`).
- **Achados da 1ª revisão, corrigidos:** foto com rotação EXIF saía esticada (agora medida como o ffmpeg a entrega); imagem muito alta e estreita gastava 8,6 GB no `compor` (altura limitada a 1920 px, escolha técnica minha); PNG recortado de `broll/` ganhava fundo preto quando a cor rodava.
- **Tipo `frase` no `grafico_animado`:** quebra gulosa pela largura útil do painel, de 96 a 56 px em passos de 2, até 3 linhas; erro claro quando não cabe. O destaque compara sem diferença de maiúscula, acento e pontuação.
- **`legendar`** (`textos_camadas.py`): gancho, CTA e logo viram camadas marcadas com a origem; chamar de novo edita a mesma camada (a origem passa pela edição pelo id) e chamar sem o parâmetro não apaga nada. Depois roda o `compor` (com o grão do último) e queima a legenda sobre ele. O resultado avisa que eles viraram camadas e traz `camadas_dos_textos`; `textos` continua com os tempos de gancho e CTA.
- **Desvio da legenda:** genérico, pela geometria. A altura de cada frase é estimada pelo número de caracteres (0,6 do tamanho por caractere em 870 px úteis, até 3 linhas). Quando a base também está ocupada, a frase sobe acima da caixa e das seguintes no caminho; sem lugar até a área segura do topo, fica na base, por cima. Com margem acima de 712, a regra antiga (voltar para 560 no tempo do gancho e do CTA) passa a sair da mesma geometria.
- **`aplicar_efeitos`:** o modo `janela` continua funcionando e avisa para usar a `camada_midia`.
- **Fora do pedido, para depois:** `textos.mesclar`, `textos.eventos`, `textos.filtro_logo` e o parâmetro `logo` de `legenda.queimar` não são mais usados pelo `legendar` (ficam com os testes deles até a remoção ser decidida).

### 5.6 Achados do teste da 0.4.3 (0.4.4)

- Diagnóstico pelos logs e métricas do Cloud Run (teste real entre 13h13 e 14h25): os 429 vêm do proxy do Cloud Run com a CPU saturada (87–89%), não do servidor; o compor de 18 camadas com grão morreu por falta de memória (a memória sobe sem parar durante o render); o Broken pipe não teve a causa raiz confirmada.
- Decisões do Kali (21/12/2026): migrar o editor para o PC (Tailscale Funnel, PR #16), com o Cloud Run de reserva; trilha do modo constante limitada a 10 dB abaixo da voz (a descrição prometia isso, o código seguia o `mixar.py`, que só dá 10 dB quando a música tem partes baixas); trava por pasta, para o Cloud Run e o PC não trabalharem na mesma pasta ao mesmo tempo.
- Feito: mensagem do ffmpeg com código de saída ou sinal; Drive com novas tentativas, cliente recriado na queda e um cliente por trabalho; troca da thread de trabalho numa queda de conexão; trava por pasta (`trava.py`).
- No ar: revisão `editor-reels-00023-cq2` (22/12/2026), PR #17. Os achados médio e baixos das revisões foram para o backlog no CLAUDE.md.
- Ficou para depois: limitar threads do ffmpeg ou 4 vCPU (só se o Cloud Run voltar a ser o principal), medir a memória do compor com muitas camadas na imagem com `--memory 4g`, os `POST /mcp` que ficam abertos 3600 s.

## 6. Decisões pendentes do Kali

Nenhuma. O render do gráfico passa dos 15 s da meta no Cloud Run (estimativa: ~17 s para 3 s de gráfico e ~27 s para 6 s); o Kali aceitou assim no PR C e pôs no backlog o render em 2 abas do Chromium (20/12/2026, registrado no CLAUDE.md). As outras perguntas do PR C foram respondidas na seção 5.4.
