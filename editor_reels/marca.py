"""Cores e fontes da marca NeoGen, num lugar só.

Legenda, textos animados e gráficos usam estas constantes. Valores do resumo de
marca das skills da NeoGen (anuncio-whatsapp-neogen), confirmados pelo Kali em 14/12/2026.
"""

AZUL = "#1F4FC8"  # azul da logo (primary)
AMARELO_SOL = "#FFC93C"  # destaque (accent); liberado para a palavra falada da legenda
GRAFITE = "#1B1A18"  # ink
CIMENTO = "#FCFAF6"  # fundo cimento
BRANCO = "#FFFFFF"
PRETO = "#000000"

# Tudo em Inter 4.1 (rsms/inter, OFL); a Space Grotesk saiu na 0.3.4 (decisão do Kali, 15/12/2026).
# Os nomes são os da família de cada arquivo estático, que é como a libass acha a fonte.
FONTE_TITULO = "Inter ExtraBold"  # fontes/Inter-ExtraBold.ttf: neogen, legenda simples, gancho, CTA, capa
FONTE_IMPACTO = "Inter Black"  # fontes/Inter-Black.ttf: estilo impacto
FONTE_TEXTO = "Inter"  # fontes/Inter-Bold.ttf
FONTE_TEXTO_SEMINEGRITO = "Inter SemiBold"  # fontes/Inter-SemiBold.ttf
ARQUIVO_FONTE_TITULO = "Inter-ExtraBold.ttf"  # para o Pillow (capa)

# Logos em marca/ (raiz do repositório): os SVGs que o Kali mandou e um PNG de cada, com fundo
# transparente (convertidos com o Inkscape, 1200 px de largura). Não desenhar nem gerar logo.
# No fechamento do vídeo e na capa vai a horizontal branca com a bolinha azul: a versão
# "branco-grafite" tem a bolinha grafite, que some sobre vídeo escuro.
LOGO_BRANCA_HORIZONTAL = "neogen-logo-horizontal-branco.png"
