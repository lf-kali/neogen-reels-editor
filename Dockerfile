FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

# FFmpeg (com libx264 e libass para a legenda). A Inter vem só de fontes/ (Inter 4.1: Bold,
# SemiBold, ExtraBold e Black), instalada no fontconfig mais abaixo: sem o pacote fonts-inter,
# que tem arquivos com os mesmos nomes e poderia ganhar na busca da libass.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fontconfig \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Modelo do faster-whisper embutido na imagem: o servidor não baixa nada ao subir.
ARG WHISPER_MODELO=small
ENV WHISPER_MODELO=${WHISPER_MODELO} WHISPER_PASTA=/modelos
RUN python -c "from faster_whisper import WhisperModel; WhisperModel('${WHISPER_MODELO}', device='cpu', compute_type='int8', download_root='/modelos')"
ENV HF_HUB_OFFLINE=1

# Chromium sem tela para o motor das camadas (fase 4), com as bibliotecas do sistema que ele pede.
# Só o headless shell (--only-shell), que é o que o launch() sem tela usa. Pasta fora do $HOME do
# usuário app, legível por ele.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN python -m playwright install --with-deps --only-shell chromium \
 && rm -rf /var/lib/apt/lists/* && chmod -R a+rX /ms-playwright

# As fontes de fontes/ vão para o fontconfig (libass da legenda). As do motor das camadas (Inter 400 e
# Space Grotesk 700, em editor_reels/motor/fontes) ficam de fora: o motor as embute na página em base64.
COPY fontes ./fontes
RUN mkdir -p /usr/local/share/fonts/neogen && cp fontes/*.ttf /usr/local/share/fonts/neogen/ && fc-cache -f

# Logos da marca (PNG transparente para o vídeo e a capa; SVG para as camadas).
COPY marca ./marca
COPY editor_reels ./editor_reels

RUN useradd --create-home app && mkdir -p /tmp/editor-reels && chown -R app /tmp/editor-reels
USER app

ENV PORT=8080 PASTA_TRABALHO=/tmp/editor-reels PASTA_FONTES=/app/fontes PASTA_MARCA=/app/marca
EXPOSE 8080
CMD ["python", "-m", "editor_reels.server"]
