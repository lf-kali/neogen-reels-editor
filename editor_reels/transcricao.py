"""Transcrição com faster-whisper (MIT, roda em CPU) com tempo de cada palavra.

Formato guardado em _editor/transcricao.json:

    {"modelo": "small", "arquivos": {
        "take1.mp4": {"versao": "...", "duracao": 41.2,
                      "segmentos": [{"i": 0.0, "f": 3.1, "texto": "..."}],
                      "palavras":  [{"p": "Bateria", "i": 0.12, "f": 0.55}]}}}
"""

from __future__ import annotations

import threading
from pathlib import Path

PROMPT_INICIAL = (
    "NeoGen, assistência técnica de celular em Porto Alegre. Bateria, tela, conector, "
    "iPhone, Samsung, Motorola, Xiaomi, busca e entrega, garantia, bancada."
)


class Transcritor:
    """Carrega o modelo uma vez e transcreve arquivos de vídeo ou áudio."""

    def __init__(self, modelo: str = "small", pasta_modelo: str = "", threads: int = 2):
        self.nome_modelo = modelo
        self._pasta = pasta_modelo or None
        self._threads = threads
        self._modelo = None
        self._trava = threading.Lock()

    def _carregar(self):
        with self._trava:
            if self._modelo is None:
                from faster_whisper import WhisperModel

                self._modelo = WhisperModel(
                    self.nome_modelo,
                    device="cpu",
                    compute_type="int8",
                    cpu_threads=self._threads,
                    download_root=self._pasta,
                )
        return self._modelo

    def transcrever(self, caminho: Path) -> dict:
        modelo = self._carregar()
        segmentos, info = modelo.transcribe(
            str(caminho),
            language="pt",
            word_timestamps=True,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 300},
            initial_prompt=PROMPT_INICIAL,
            condition_on_previous_text=False,
        )
        segs, palavras = [], []
        for s in segmentos:
            segs.append({"i": round(s.start, 2), "f": round(s.end, 2), "texto": s.text.strip()})
            for w in s.words or []:
                texto = w.word.strip()
                if texto:
                    palavras.append({"p": texto, "i": round(w.start, 2), "f": round(w.end, 2)})
        return {"duracao": round(info.duration, 2), "segmentos": segs, "palavras": palavras}


def resumo_para_claude(nome: str, dados: dict, com_palavras: bool = True) -> str:
    """Texto compacto que o Claude lê para escolher os cortes."""
    linhas = [f"## {nome} ({dados['duracao']:.1f} s)"]
    palavras = dados.get("palavras", [])
    for s in dados.get("segmentos", []):
        linhas.append(f"[{s['i']:.2f}–{s['f']:.2f}] {s['texto']}")
        if com_palavras:
            dentro = [p for p in palavras if p["i"] >= s["i"] - 0.05 and p["f"] <= s["f"] + 0.05]
            if dentro:
                linhas.append("    " + " ".join(f"{p['p']}@{p['i']:.2f}" for p in dentro))
    if not dados.get("segmentos"):
        linhas.append("(sem fala detectada)")
    return "\n".join(linhas)
