# Editor de Reels da NeoGen (fases 1 a 4)

Servidor MCP remoto (Streamable HTTP) que edita os Reels da NeoGen a partir dos takes no Google Drive. Quem decide o que cortar é o Claude no app, lendo a transcrição. O servidor só executa.

```
bruto/ (takes) ─► transcrever ─► Claude escolhe os trechos ─► cortar ─► prévia (ok do Kali)
   ─► aplicar_cor ─► prévia (ok do Kali)
   ─► aplicar_efeitos (zoom e B-roll, segue direto) ─► tratar_audio (segue direto)
   ─► camadas (opcionais, em _editor/camadas.json) ─► compor ─► prévia das camadas (ok do Kali)
   ─► legendar (com gancho, CTA e logo) ─► fazer_capa ─► prévia da legenda + capa (um ok só do Kali)
   ─► exportar ─► 01.mp4 (+ 01-so-voz.mp4) e capa.png
```

Cor, efeitos, áudio, camadas, textos e capa são opcionais: sem eles o fluxo é o da fase 1 (cortar → legendar → exportar), e sem os parâmetros novos cada ferramenta faz o mesmo de antes. Cada etapa trabalha em cima da última anterior que já rodou. Refazer uma etapa invalida as seguintes: o resultado traz `etapas_para_refazer` e um aviso, e as prévias dessas etapas vão para a lixeira. A capa entra na lista quando a imagem muda (`cortar`, `aplicar_cor`, `aplicar_efeitos` ou `compor`); refazer o áudio ou a legenda não mexe nela. Criar, editar ou remover uma camada não invalida nada: só o `compor` precisa rodar de novo.

## Ferramentas

| Ferramenta | O que faz |
|---|---|
| `transcrever(pasta_id)` | Transcreve os takes de `bruto/` com faster-whisper (pt-BR, tempo de cada palavra). Guarda em `_editor/transcricao.json` e não refaz take que não mudou. |
| `cortar(pasta_id, trechos)` | Monta os trechos (arquivo, início, fim) na ordem, em 9:16 1080x1920. Tira pausas e vícios de fala ("é", "tipo", "né", "ãh") dentro dos trechos. Grava `previa-cortes-vN.mp4` (N sobe a cada corte; a anterior vai para a lixeira). `respiro_fim` (padrão 0.25 s) é a folga depois da última palavra de cada pedaço. Devolve `falas_montadas`: as falas no tempo do vídeo montado, no formato do `transcrever` (`[início–fim] texto` e embaixo `palavra@segundo`), também gravadas no campo `falas` de `_editor/montagem.json`. |
| `aplicar_cor(pasta_id)` | Iguala os takes (exposição puxada para a mediana dos takes, no máximo ±20%; balanço de branco gray-world pela metade, no máximo ±8% por canal) e aplica o LUT neutro. `intensidade_lut` vai de 0 (só a correção) a 1. Grava `_editor/cor.mp4` e `previa-cor-vN.mp4` (720x1280). |
| `aplicar_efeitos(pasta_id)` | Zoom de ênfase e B-roll numa passada só do FFmpeg, sobre o vídeo da cor (ou da montagem). `zooms`: `{inicio, fim, intensidade (1.05 a 1.4, padrão 1.15), tipo (seco ou suave), centro_x, centro_y (0 a 1, padrão o centro)}`; zooms sobrepostos são recusados. `coberturas`: `{arquivo, inicio_no_arquivo, inicio, duracao, modo (tela_cheia ou janela)}`, com arquivos da subpasta `broll/` da pasta do Reels (vídeo, ou foto PNG/JPG). O modo `janela` ainda funciona, mas avisa para usar a `camada_midia` (0.4.3). Só a imagem muda; a voz é a da montagem. Grava `_editor/efeitos.mp4`, sem prévia. Detalhes em "Efeitos". |
| `tratar_audio(pasta_id)` | Corta grave abaixo de 80 Hz, reduz ruído leve (`afftdn`) e nivela a voz em -14 LUFS e pico de -1.5 dBTP (`loudnorm` em duas passadas). Com `clima` (um dos 7 moods da seção Pasta Trilhas), põe uma trilha de `Trilhas/<clima>`: sorteada, ou a de nome `musica`. A trilha abaixa sozinha quando alguém fala (`sidechaincompress`) e volta entre as falas; `volume_trilha_db` (padrão -18) é o volume dela. Com `modo_trilha="constante"` (0.4.2, a mixagem dos vídeos de motion, porte do `mixar.py` da skill `motion-neogen`), a trilha não abaixa: a dinâmica dela é achatada (`dynaudnorm`) e ela fica no meio entre o pico e o mínimo de loudness momentânea do trecho usado, mas nunca a menos de 10 dB abaixo da voz (0.4.4); a voz limpa vai para `voz_lufs` (padrão -15), a música começa em `inicio_trilha` e repete se for curta, e `volume_trilha_db` é ignorado. O resultado traz `trilha_pico_lufs`, `trilha_minimo_lufs`, `trilha_meio_lufs`, `trilha_alvo_lufs`, `trilha_limitada`, `saida_integrado_lufs` e `saida_pico_dbfs`. Sem a pasta ou sem música, segue só com a voz e avisa. Se a voz medir abaixo de -70 LUFS (vídeo mudo ou quase), ela só passa pela limpeza e o volume não é nivelado, para não amplificar ruído; a trilha entra igual e o resultado traz `volume_voz_antes_lufs: null`. `so_voz=True` faz o exportar gravar também `01-so-voz.mp4`. Sem prévia. |
| `camada_texto(pasta_id)` | Cria (sem `id`) ou edita (com `id`, mandando só o que muda) uma camada de texto, desenhada pelo libass no `compor`. Camada nova pede `texto` (até 120 caracteres; `\n` quebra a linha), `inicio` e `fim`. `tamanho`: pequeno 48, medio 72, grande 110, gigante 170 ou px de 16 a 400 (o px é o do CSS). `peso` 400/600/800, `fonte` inter ou space-grotesk (só 700), `posicao` pela grade (topo-esq, topo, topo-dir, meio-esq, meio, meio-dir, base-esq, base, base-dir) ou `{x, y}` (canto de cima à esquerda da caixa), `alinhamento`, `largura_max`, `cor`, `contorno` (nenhum ou grafite), `fundo` (nenhum, caixa com cantos de 12 px, faixa de borda a borda) e `cor_fundo`, `entrada` (corte, sobe, carimbo, fade), `saida` (corte, fade), `destaque` (uma palavra do texto em amarelo-sol), `mescla`, `opacidade`, `z`. `previa=True` devolve a prévia composta do quadro. Detalhes em "Camadas". |
| `camada_logo(pasta_id)` | Cria ou edita a logo oficial de `marca/` como camada: `montagem` (horizontal, empilhada, simbolo), `variante` (auto, colorida, branca, branca-grafite), `largura` em px, `posicao` (grade ou `{x, y}`), `entrada`, `saida`, `opacidade`, `z`, `previa`. Mescla sempre normal. |
| `camada_midia(pasta_id)` | Cria ou edita um vídeo ou foto por cima do vídeo (0.4.3; substitui o B-roll em janela): `arquivo` de `broll/` ou `marca/<arquivo>.png`, `inicio_no_arquivo`, `inicio`, `fim`, `largura` (padrão 720; a altura segue a proporção), `posicao` (grade, padrão topo, ou `{x, y}`), `raio` dos cantos (padrão 24), `borda` (`nenhuma` ou `{cor, espessura}`), `entrada` e `saida` (padrão fade), `mescla`, `opacidade`, `z` (15), `restaurar`, `previa`. Detalhes em "Camadas". |
| `camada_html(pasta_id)` | Cria ou edita uma camada de arte livre em HTML/SVG, renderizada no motor HTML: `cena` é `const CENA = {dur: segundos, fn: t => '<svg ...>'}` (o kit da `motion-neogen` está em `K`), `inicio`, `fps` (12 ou 30), `modo` (sobreposicao ou tela_cheia, com `cor_fundo`), `estatico_a_partir`, `mescla`, `opacidade`, `z`. O fim é o início mais a duração da cena. Devolve sempre a prévia composta do quadro do meio. |
| `grafico_animado(pasta_id)` | Cria ou edita um gráfico animado (0.4.2): `tipo` numero (contagem até `valor`, com `prefixo`, `sufixo`, `casas_decimais` e `legenda`), barras (2 a 4 `{rotulo, valor}`, `unidade`, `destacar`) lista (2 a 5 itens) ou frase (0.4.3: `texto` até 90 e `destaque`, uma palavra em amarelo-sol; é o gancho e o CTA). Os dados vêm sempre do Kali. `inicio`, `duracao` (2 a 6 s, padrão 3), `modo` (sobreposicao, painel a 80% em `posicao` topo ou centro; tela_cheia), `fundo` (grafite ou primary), `transicao_fundo` (seca ou gradual, só na tela cheia), `titulo` (até 40), `z` (20), `restaurar`, `previa` (padrão True). Na edição, `dados` troca o conjunto inteiro. |
| `listar_camadas(pasta_id)` | Lista as camadas de `_editor/camadas.json` (id, tipo, tempos, z, mescla e um resumo de uma linha), na ordem de empilhamento. Só leitura. |
| `remover_camada(pasta_id, id)` | Remove a camada e manda o render dela para a lixeira. Não invalida nenhuma etapa. |
| `compor(pasta_id)` | Junta as camadas sobre o vídeo base mais recente (áudio, efeitos, cor ou montagem) numa passada só do FFmpeg e grava `_editor/compor.mp4` e `previa-camadas-vN.mp4`. Camada sem mudança não renderiza de novo (cache por hash). `grao` (0 a 15) põe grão de filme no vídeo todo. Rodar de novo invalida a legenda e a capa. Detalhes em "Camadas". |
| `legendar(pasta_id)` | Legenda em frases curtas sincronizadas (sem terminar frase em artigo ou preposição e sem palavra sozinha), queimada no vídeo fora das áreas que a interface do Instagram cobre (269 px topo, 672 px base, 65 px lados; na base, termina em y=1360 com o padrão 560, ou em y=1208 com 712, a margem do anúncio da Meta). `correcoes` troca palavra mal transcrita sem recortar. `estilo` escolhe uma predefinição (veja "Estilos de legenda"); sem `estilo`, sai a legenda simples de antes. `gancho`, `cta` e `logo` (opcionais) viram camadas e o `compor` roda antes da legenda (veja "Gancho, CTA e logo"). A legenda desvia das caixas de texto, dos painéis de gráfico e da logo do legendar. `margem_inferior` (px, 180 a 1300, só com `posicao="base"`) sobe ou desce a legenda (veja "Zona segura"). Grava `previa-legenda-vN.mp4`. |
| `fazer_capa(pasta_id)` | Acha os frames nítidos do vídeo antes da legenda (o do `compor`, com as camadas, quando ele rodou) e grava a folha de contato `previa-capa-candidatos-vN.jpg` com 4 candidatos. Grava sempre `capa-frame.png` (o frame limpo, para o canvas de design) e, com `titulo`, `capa.png` com título e logo dentro da área 3:4. Mostrada junto com a prévia da legenda, numa parada só. Detalhes em "Capa". |
| `exportar(pasta_id)` | Gera `01.mp4` (H.264 high, 1080x1920, 30 fps, AAC 128k, abaixo de 50 MB) na pasta do Reels a partir da etapa mais recente (legenda, compor, áudio, efeitos, cor ou montagem) e manda prévias e intermediários para a lixeira. A `capa.png` fica. Se a capa foi pedida e ficou para refazer (uma etapa de imagem rodou de novo depois dela), o exportar grava o `01.mp4` mas não limpa, e avisa: rode `fazer_capa` e exporte de novo. Se `tratar_audio` rodou com `so_voz`, grava também `01-so-voz.mp4`: o mesmo vídeo, legenda incluída, só com a voz, para postar com um áudio em alta do app. |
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
_editor/efeitos.mp4        intermediário (sai no exportar)
_editor/audio.mp4          intermediário (sai no exportar)
_editor/camadas.json       camadas da edição (fica)
_editor/camada-<id>-<hash>.webm  render de cada camada, cache (sai no exportar; volta no próximo compor)
_editor/compor.mp4         intermediário (sai no exportar)
_editor/voz.m4a            voz tratada, só com so_voz (sai no exportar)
_editor/legendado.mp4      intermediário (sai no exportar)
previa-cortes-vN.mp4       revisão (sai no exportar)
previa-cor-vN.mp4          revisão (sai no exportar)
previa-camadas-vN.mp4      revisão (sai no exportar)
previa-quadro-vN.png       prévia composta de uma camada (sai no exportar)
previa-legenda-vN.mp4      revisão (sai no exportar)
previa-capa-candidatos-vN.jpg  folha de contato da capa (sai no exportar)
capa-frame.png             frame escolhido, limpo, para o canvas de design (fica)
capa.png                   capa com título e logo (fica)
01.mp4                     final, que o aprovar-neogen e o publicador usam
01-so-voz.mp4              mesmo vídeo só com a voz (só com so_voz)
```

A pasta do Reels pode ter também `broll/`, com as imagens de cobertura que o Kali põe lá. O `transcrever` só lê `bruto/`.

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
| `neogen` (recomendado) | Inter ExtraBold 76 | branco | amarelo-sol | contorno grafite 6 | pop |
| `caixa` | Inter Bold 64 | branco | amarelo-sol | caixa azul da marca, 90% | fade |
| `classico` | Inter SemiBold 62 | branco | sem destaque | contorno preto 4, sombra 2 | nenhuma |
| `impacto` | Inter Black 88, maiúsculas, até 2 palavras por frase | branco | amarelo-sol | contorno grafite 8 | pop |

- A palavra falada vira um evento ASS por palavra, com só ela colorida (sem `\k`). Nas pausas entre palavras a frase fica sem destaque; pausa menor que 0,12 s mantém a cor na palavra anterior, para não piscar.
- `pop` (85% → 100% em 90 ms) e `fade` (80 ms) só na entrada da frase; nada de animação de saída.
- `posicao`, `maiusculas` e `destacar_palavra` passados explicitamente valem por cima do estilo.
- Buraco de até 50 ms entre duas frases é fechado, e uma frase nunca passa por cima da seguinte.
- O estilo `caixa` sai em duas camadas: a caixa inteira embaixo e o texto com o destaque por cima. Numa camada só, a libass desenha uma caixa por trecho de cor e as caixas semitransparentes se sobrepõem em faixas.

Sem `estilo`, a legenda é a de antes: texto cimento `#FCFAF6`, contorno ink `#1B1A18`, destaque primary `#1F4FC8` (só com `destacar_palavra`), que mudam pelas variáveis `LEGENDA_COR_*`.

## Áreas que a interface do Instagram cobre

A legenda e os elementos novos (gancho, CTA, logo, janela de B-roll) seguem o guia de anúncios da Meta, a medida mais rígida entre as fontes de 2026: 14% do topo, 35% da base e 6% de cada lado, ou seja 269, 672 e 65 px em 1080x1920. Os botões da direita sobem até a linha dos 35%. As medidas para Reels orgânicos (por exemplo topo 210, base 310, direita 84 px) são mais folgadas e variam de fonte para fonte. Até a versão 0.3.1 a legenda usava 250 px no topo, 340 na base e 60 nos lados, e na base ficava dentro da faixa dos botões; na 0.3.2 ela subiu para a zona segura (MarginV 712: termina em y=1208). Desde a 0.3.4 o padrão é MarginV 560 (termina em y=1360, um pouco dentro da faixa dos botões, decisão do Kali); anúncio da Meta usa 712.

Desde a 0.3.3, `margem_inferior` troca esse MarginV na posição base, de 180 a 1300 px (com `topo` ou `centro` dá erro); o padrão é 560 e o anúncio da Meta usa 712. Abaixo de 712 a legenda entra na faixa dos botões, de propósito (decisão do Kali). Acima de 712 ela sobe; desde a 0.4.3, as frases que cruzariam uma caixa de texto, um painel de gráfico (gancho e CTA inclusive) ou a logo do legendar voltam para a margem padrão (560). Com 712 ou menos nada se move.

## Efeitos

`aplicar_efeitos` roda depois da cor e antes do áudio, numa passada só do FFmpeg (`editor_reels/fases/efeitos.py`).

- **Zoom**: o vídeo é dividido por número de quadro (`trim`) e remontado com `concat`, só a imagem; os trechos sem zoom passam direto e o áudio é copiado, então o tempo das palavras não muda. No trecho com zoom, o quadro é ampliado 2x antes do `zoompan` (o `zoompan` arredonda a posição para pixel inteiro, e sem a folga o zoom suave treme). `seco` é o quadro aproximado do começo ao fim do trecho; `suave` aproxima e volta em 9 quadros (0,3 s) com easing. `centro_x`/`centro_y` escolhem o ponto, preso à borda do quadro.
- **B-roll**: cada arquivo de `broll/` entra só com o pedaço usado e vai por cima (`overlay`) no intervalo pedido. `tela_cheia` usa o mesmo enquadramento do `cortar` (preencher); `janela` é um quadro de até 900x600 com borda branca de 6 px, centralizado a partir do y=300. Foto vai de 100% a 108% durante a cobertura. Se a cor rodou, o B-roll recebe a mesma correção (exposição em direção à luma do vídeo já corrigido, no máximo ±20%, e balanço de branco suave) e o mesmo LUT na mesma intensidade; sem cor, entra como está.
- Erros claros: arquivo que não está em `broll/` (a mensagem lista o que tem lá), trecho que passa do fim do vídeo ou do arquivo, zooms ou coberturas sobrepostos. Zoom embaixo de um B-roll em tela cheia passa, com aviso.

## Gancho, CTA e logo

Parâmetros do `legendar`. Desde a 0.4.3 (PR D da fase 4, `editor_reels/textos_camadas.py`) viram camadas, editáveis como as outras, e o `legendar` roda o `compor` antes de queimar a legenda (com o grão do último `compor`). Até a 0.4.2 eles entravam no `.ass` da legenda (`textos.py`).

- `gancho`: `{texto (até 90), destaque, duracao (padrão 3 s, de 2 a 6)}` vira `grafico_animado` tipo frase no topo (painel a partir do y=260), do começo do vídeo: Inter 800 de 96 a 56 px, até 3 linhas entrando uma a uma, a palavra de `destaque` em amarelo-sol.
- `cta`: `{texto, inicio}` vira `grafico_animado` tipo frase no centro (painel centrado em y=860), de `inicio` por até 6 s (no mínimo 2). Sem `inicio`, entra nos últimos 3 s (nunca antes do fim do gancho).
- `logo=True` vira `camada_midia` com a logo branca horizontal (`marca/neogen-logo-horizontal-branco.png`), 480 px, centralizada 30 px abaixo do painel do CTA, entrando com fade, do início do CTA até o fim do vídeo. Pede `cta`. Arquivo de `marca/` não recebe cor nem zoom e usa sempre mescla normal.
- Cada camada guarda a origem (`legendar-gancho`, `legendar-cta`, `legendar-logo`): chamar o `legendar` de novo com o mesmo parâmetro edita a mesma camada, mantendo o que foi mudado nela pelo id (ex.: `fundo`); sem o parâmetro, nada é apagado (para tirar, `remover_camada`). O resultado traz `camadas_dos_textos` com os ids.
- A legenda desvia sozinha das caixas de `camada_texto`, dos painéis de gráfico (gancho e CTA inclusive) e da logo do legendar: a frase que cruzaria uma delas no mesmo tempo vai para a base (560) e, se a base também estiver ocupada, sobe para logo acima da caixa (e acima das seguintes, se ali também houver outra); sem lugar livre até a área segura do topo, fica na base, por cima. A altura da frase é estimada pelo número de caracteres. `frases_desviadas` conta os eventos movidos (no estilo neogen, um por palavra).
- Gancho e CTA sobrepostos (vídeo muito curto, ou `inicio` cedo demais) dão erro.

## Capa

`fazer_capa` (`editor_reels/fases/capa.py`) usa o vídeo antes da legenda (efeitos, cor ou montagem).

1. Frames a 4 por segundo, em 270x480 e cinza. Nitidez = variância do Laplaciano, em numpy (sem OpenCV). Frames abaixo de metade da mediana de nitidez são descartados como borrados. O vídeo, sem 0,3 s em cada ponta, é dividido em 4 faixas, e o frame mais nítido de cada uma vira candidato; faixa toda borrada é completada com o frame nítido mais distante dos já escolhidos.
2. A folha de contato `previa-capa-candidatos-vN.jpg` mostra os 4, com o número e o segundo de cada um.
3. `momento` escolhe o segundo; sem ele, vai o candidato mais nítido. `capa-frame.png` é esse frame limpo, 1080x1920, para o Claude montar outras versões no canvas de design.
4. Com `titulo` (até 5 palavras; `destaque` é uma palavra dele, em amarelo-sol), `capa.png` sai desenhada com o Pillow: título em Inter ExtraBold com contorno grafite e sombra, degradê escuro suave atrás, logo pequena (260 px, `logo=True`, o padrão). Tudo dentro da área 3:4 do centro (1080x1440, y de 240 a 1680), porque o grid do perfil corta o 9:16; fora dela a capa é igual ao frame. Sem a logo em `marca/`, a capa sai sem logo e avisa.

## Cores e fontes da marca

Num lugar só, `editor_reels/marca.py`, para a legenda, os textos, a capa e os gráficos: azul da logo `#1F4FC8`, amarelo-sol `#FFC93C`, grafite `#1B1A18`, cimento `#FCFAF6`. Tudo em Inter desde a 0.3.4 (a Space Grotesk saiu): ExtraBold na legenda neogen, na legenda simples sem `estilo`, no gancho, no CTA e no título da capa; Black no impacto; Bold no caixa; SemiBold no classico. As fontes ficam em `fontes/`, instaladas no fontconfig da imagem e passadas para a libass por `fontsdir` (ela acha cada peso pelo nome da família: "Inter ExtraBold", "Inter Black") e para o Pillow pelo caminho do arquivo. A imagem não instala o pacote `fonts-inter`, que tem arquivos com os mesmos nomes.

As logos ficam em `marca/`: os SVGs que o Kali mandou (horizontal, empilhada e símbolo, nas versões colorida, branco com bolinha azul, branco com bolinha grafite e mono) e um PNG de cada, com fundo transparente, convertido com `inkscape <arquivo>.svg --export-type=png --export-width=1200`. Vídeo e capa usam `neogen-logo-horizontal-branco.png` (a bolinha grafite some sobre vídeo escuro). O nome fica em `marca.LOGO_BRANCA_HORIZONTAL`.

## Tempo das palavras no vídeo montado

O `montar` corta cada trecho com o número exato de amostras de áudio e o número de quadros contado pelo tempo acumulado, e junta vídeo e áudio em `concat` separados. Assim o áudio do montado tem exatamente a duração da soma dos cortes (a base do tempo das palavras) e o vídeo nunca se afasta mais de meio quadro, sem acumular. Antes, cada corte crescia uns 26 ms (o primeiro quadro começava atrasado e o `concat` completava o áudio até o fim do quadro), e com 12 cortes a legenda chegava ao fim 0,3 s atrasada.

## Drive: por que não conta de serviço

Conta de serviço não tem cota de armazenamento no Drive pessoal: ela lê e move, mas não cria arquivo (dá `storageQuotaExceeded`). O guia do publicador já registra isso. Como o editor precisa criar `01.mp4`, prévias e a pasta `_editor/`, o padrão é `DRIVE_MODO=usuario`: o servidor usa um token OAuth da tua conta, guardado no Secret Manager. `DRIVE_MODO=conta_servico` continua no código para o caso de a pasta ir para um Drive compartilhado do Google Workspace.

## Camadas

Fase 4: o que vai por cima do vídeo (texto, logo, mídia, HTML livre, gráfico) vira camada em `_editor/camadas.json`, sem queimar nada; o `compor` junta tudo numa passada. A legenda não é camada: é queimada depois, sempre por cima.

- **Formato** (`editor_reels/camadas.py`): `{"versao": 1, "camadas": [{id, tipo, inicio, fim, z, mescla, opacidade, params, render}]}`. Tempos no vídeo montado (os de `falas_montadas`). `z` maior fica por cima (padrões: html 10, mídia 15, gráfico 20, texto 30, logo 40). Passar o `id` de uma camada que existe edita essa camada: campo não mandado fica como estava. Para voltar um campo ao padrão (`largura_max`, `alinhamento`, `posicao`, `estatico_a_partir`, `z`, `mescla`, `opacidade`...), mande o nome dele em `restaurar` (0.4.1.1); a resposta traz `restaurados` com o valor de cada um. `texto` e `cena` não têm padrão, a logo não tem `mescla`, e um campo não pode vir com valor e em `restaurar` na mesma chamada. Gravação atômica.
- **Motor** (`editor_reels/motor_html.py`): Chromium sem tela (Playwright). Cada camada é um corpo JS que define `window.CAMADA = {fps (12 ou 30), largura 1080, altura 1920, totalQuadros, render(q), estaticoAPartir?}` e desenha no `<svg id="palco">`; tudo depende só do número do quadro. A página já traz as fontes (Inter 400/600/800 e Space Grotesk 700, em base64), o `kit.js` da skill `motion-neogen` (em `editor_reels/motor/`, com os títulos em Inter) e a logo empilhada colorida. Os quadros vão em PNG transparente para o FFmpeg (WebM VP9 com transparência). Com `estaticoAPartir`, só renderiza até esse quadro e o compositor segura o último até o fim.
- **Travas**: rede bloqueada (só `data:` e `about:`; WebSocket e service worker também; WebRTC e WebTransport saem da página e o Chromium sobe sem UDP fora de proxy e sem resolver nomes), corpo até 2 MB, até 900 quadros, 30 s para abrir a página, 2 s por `render(q)` (10 s por print do quadro), 300 s no render inteiro e 600 s de render por `compor`. Memória: heap do V8 em 512 MB e um vigia que derruba o render quando os processos do Chromium passam de 1536 MB de memória privada. O corpo roda pelo CDP com tempo máximo, então loop infinito vira erro claro. Erro de JavaScript vira erro da ferramenta.
- **Cache**: o render só roda de novo quando o hash (página com kit e fontes + corpo) muda. Mudar o `kit.js` ou uma fonte refaz todas as camadas.
- **Compositor** (`editor_reels/fases/compor.py`): quatro tipos de entrada na mesma passada: WebM do motor, imagem (logo), mídia (com a máscara dos cantos como segunda entrada) e texto (`.ass`). Por camada, `setpts=PTS+<inicio>/TB` (sem isso toda camada começaria no 0), `tpad` na estática, `colorchannelmixer` na opacidade e `overlay` com `enable='between(t,inicio,fim)'`; o texto com mescla normal é queimado direto pelo filtro `ass`. Camada que começa depois do fim do vídeo fica de fora, com aviso; a que passa do fim é cortada.
- **Mesclagem**: `normal`, `multiply`, `screen`, `overlay`, `darken`, `lighten`, `difference`, `exclusion`, `soft-light`, `hard-light`, `color-dodge` e `color-burn` (no ffmpeg, `dodge` e `burn`, com a camada como primeira entrada do `blend`). Base e camada vão para `gbrap` (o `gbrp` do ffmpeg 8 estraga as últimas 8 colunas em 1080 de largura), o `blend` mistura e a transparência da camada recorta o resultado. Com uma camada mesclada, o quadro passa por RGB e pode mudar até 2 níveis (invisível). Texto com mescla sai em duas passadas do libass, cor e máscara, porque o libass não grava transparência. A logo é sempre normal. Teste de ouro contra o `mix-blend-mode` do Chromium: acima de 40 dB em todos, menos o `soft-light` (33,8 dB, fórmula diferente).
- **Texto** (`editor_reels/camada_texto.py`): medido com o Pillow nos mesmos arquivos de fonte (±2 px do desenho do libass), para encaixar a grade e desenhar a caixa. A grade encaixa a caixa na área segura (65 px nos lados, 269 no topo, base terminando em y=1360); com tamanho por nome, o texto que não cabe desce de 2 em 2 px até 48 e o ajuste volta em `ajustes`. Valores explícitos (`{x, y}`, tamanho em px, `largura_max`) são respeitados à risca e só avisam se saírem da área segura. Texto inteiro em `sol` pede fundo; `destaque` põe uma palavra em `sol` sem fundo. Fontes numa pasta só das camadas (`fontes-camadas`, no temporário), fora de `fontes/`, para a Inter 400 não ganhar da Bold na legenda.
- **Logo** (`editor_reels/camada_logo.py`): o PNG de 1200 px de `marca/` escalado para a `largura`. Altura mínima de 24 px na horizontal e no símbolo e de 48 px na empilhada. A variante `auto` mede a luminosidade do vídeo na caixa da logo, no meio do intervalo: acima de 140, colorida; abaixo, branca; a escolha volta em `ajustes` do `compor`. Encostar num texto no mesmo intervalo só avisa.
- **HTML** (`editor_reels/camada_html.py`): a cena vira o contrato `window.CAMADA` do motor. `tela_cheia` põe um fundo sólido (`cor_fundo`, padrão grafite) atrás dela.
- **Gráfico** (`editor_reels/grafico.py`): medido em Python (Pillow) e desenhado em SVG pelo motor, a 30 fps, com `estaticoAPartir` em 70% da duração. Painel de 950 px (x=65), raio 24, no máximo 40% da altura; em `topo` começa em y=260, em `centro` fica centrado em y=860, sempre acima da faixa da legenda. Números em formato brasileiro (`formatar_br`, sem `Intl`), arredondando meio para cima; número herói de 220 a 170 px, encolhendo até 96 px quando o número é longo (ex.: `R$ 1.250,50`); não cabendo nem assim, erro claro. Na `tela_cheia`, `transicao_fundo` escolhe se o fundo aparece de uma vez (`seca`, padrão) ou entra em 0,4 s com o conteúdo (`gradual`). Barras com escala a partir de zero, destaque em `#FFC93C` e as outras em `#D2D1CD`; unidade terminada em `$` vai antes do valor, `%` colado depois, o resto depois com espaço.
- **Mídia** (`editor_reels/camada_midia.py`, 0.4.3): vídeo ou foto de `broll/`, ou PNG de `marca/`, pelo ffmpeg (sem Chromium). A largura é a pedida e a altura segue a proporção do arquivo (pares), até 1920 px: acima disso a criação recusa e diz a largura que cabe. A foto é medida já girada pela marca EXIF, como o ffmpeg a entrega, e um PNG recortado continua transparente em volta da peça. Os cantos são recortados por uma máscara gerada com o Pillow (desenhada 4x maior e reduzida), multiplicada pela transparência que a mídia já tem; a borda é um `pad` na cor do token. Mídia de `broll/` recebe a mesma correção e o mesmo LUT do B-roll quando a cor rodou (a escolha volta em `ajustes`), e a foto ganha o zoom lento (100% a 108%); PNG de `marca/` nunca é alterado e usa sempre mescla normal. Entradas e saídas como as da logo. O áudio da mídia é ignorado. Vídeo com trecho além do fim do arquivo é recusado na criação.
- **Prévia composta**: `previa-quadro-vN.png`, o quadro do meio da camada com todas as camadas daquele instante, pela mesma cadeia de filtros do `compor`, sem compor o vídeo inteiro. Sempre na `camada_html`; na `camada_texto` e na `camada_logo` com `previa=True`. Se a prévia falhar, a camada fica gravada e o erro vira aviso. Sai no `exportar`.
- **Velocidade**: o `compor.mp4` é intermediário (`veryfast`, CRF 18, como cortar, cor e efeitos: a legenda e o exportar codificam de novo), a prévia sai na mesma passada do ffmpeg, e as idas ao Drive correm em paralelo (vídeo base com a leitura das camadas, `camadas.json` com o ffmpeg, `compor.mp4` com a prévia), cada thread com o seu cliente do Drive.
- **Compor desatualizado**: o `compor` guarda a assinatura das camadas. Se uma camada é criada, editada ou removida depois dele (ou se há camadas e ele nunca rodou), `legendar` e `exportar` avisam que o vídeo sai sem as mudanças.
- **Depois de um `cortar` novo**: o resultado traz `camadas_para_revisar` com as camadas que passam da nova duração ou que ainda estão na tela depois do ponto em que a montagem mudou. Nenhuma é apagada.

## Rodar no computador

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m playwright install chromium   # motor das camadas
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
- Fase 3, sessão 2 (pronta): `fases/efeitos.py` (zoom e B-roll, entre a cor e o áudio), `textos.py` (gancho, CTA e logo dentro da legenda) e `fases/capa.py` (capa, fora da ordem de vídeo, em `estado["capa"]`).
- Fase 3, sessão 3: gráficos animados (viraram parte da fase 4, em HTML, sem Manim).
- Fase 4, PR A (versão 0.4.0): `camadas.py`, `motor_html.py` e `fases/compor.py` (etapa `compor`, entre o áudio e a legenda).
- Fase 4, PR B (versão 0.4.1): `camada_texto` e `camada_logo` pelo ffmpeg, mesclagem, `camada_html` e prévia composta (`area.py`, `camada_texto.py`, `camada_logo.py`, `camada_html.py`, `ferramentas_camadas.py`). Versão 0.4.1.1: `restaurar` nas três ferramentas de camada, para voltar campos editados ao padrão. Próximos: gráficos; áudio constante; mídia e migração de gancho, CTA e logo para camadas.
- Fase 4, PR C (versão 0.4.2): `grafico_animado` (`grafico.py`) e `tratar_audio` com `modo_trilha="constante"`.
- Fase 4, PR D (versão 0.4.3): `camada_midia` (`camada_midia.py`), tipo frase no `grafico_animado`, gancho, CTA e logo do `legendar` como camadas e legenda desviando das caixas (`textos_camadas.py`); o B-roll em janela do `aplicar_efeitos` avisa para usar a `camada_midia`.

## Licenças

- faster-whisper: MIT. FastMCP: Apache 2.0. google-api-python-client e google-auth: Apache 2.0. uvicorn: BSD.
- Pillow (capa): MIT-CMU (HPND). numpy (cor, efeitos, capa): BSD.
- FFmpeg do Debian (com libx264, GPL): usado como programa separado num servidor privado, sem distribuição.
- Inter (em `fontes/`: Bold, SemiBold, ExtraBold e Black): SIL Open Font License, texto em `fontes/OFL-Inter.txt` (Inter 4.1, de github.com/rsms/inter).
- Motor das camadas: Playwright (Apache 2.0) com o Chromium headless shell (BSD). Inter 400 e Space Grotesk 700 em `editor_reels/motor/fontes/` (da skill `motion-neogen`), usadas também pela `camada_texto`: ambas SIL Open Font License.
- Nenhum trecho do OpenShorts foi copiado; ele serviu só de referência de arquitetura. Fora do projeto: WhisperX (pede GPU) e YOLOv8 (AGPL).
