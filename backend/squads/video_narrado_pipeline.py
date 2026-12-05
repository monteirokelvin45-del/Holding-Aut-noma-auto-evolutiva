"""Pipeline video_narrado - vídeo vertical 1080x1920 COM narração e áudio.

Este é o pipeline de vídeo completo da holding (ao lado do video_card, que é
apenas cartões com drawtext por cena). Diferenças concretas:

* **Fundo em gradiente** (lavfi `gradients`) em vez de cor chapada;
* **Tarja de topo** (drawbox) com o título da peça;
* **Texto multi-linha com acentos CORRETOS** - o corpo é passado ao drawtext
  via `textfile` UTF-8, o que elimina o problema clássico do drawtext de
  comer acentos (M-Pesa, três, Moçambique ficam corretos);
* **Narração com áudio**: usa `espeak-ng` quando existe no sistema; sem ele,
  um fallback tonal determinístico (WAV sintetizado em Python puro) garante
  que o pipeline NUNCA falha por falta de rede ou binários (offline-first).

Formato do payload (JSON):
{
  "title": "Automação Total",
  "lines": ["Receita em MZN e USD", "Saques via M-Pesa e PayPal"],
  "narration": "Texto falado da narração (opcional; padrão: título + linhas)",
  "voice": "pt-pt",
  "speed_wpm": 150,
  "fps": 30,
  "output": "narrado.mp4"
}
"""

from __future__ import annotations

import hashlib
import json
import math
import shutil
import struct
import subprocess
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

__all__ = [
    "NarratedVideoError",
    "NarrationResult",
    "estimate_speech_seconds",
    "synthesize_fallback_wav",
    "synthesize_narration",
    "render_narrated_video",
    "run_narrated_batch",
    "CANVAS_WIDTH",
    "CANVAS_HEIGHT",
]

CANVAS_WIDTH = 1080
CANVAS_HEIGHT = 1920
DEFAULT_FPS = 30
SAMPLE_RATE = 22050
FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "C:/Windows/Fonts/arial.ttf",
)
ESPEAK_CANDIDATES = ("espeak-ng", "espeak")


class NarratedVideoError(Exception):
    """Falha na produção do vídeo narrado (payload inválido ou render impossível)."""


@dataclass
class NarrationResult:
    """Resultado da síntese de narração (motor usado + duração real)."""

    wav_path: Path
    engine: str
    duration_seconds: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "wav_path": str(self.wav_path),
            "engine": self.engine,
            "duration_seconds": round(self.duration_seconds, 2),
        }


def find_system_font() -> str:
    """Localiza uma fonte TTF com cobertura UTF-8 (DejaVu tem acentos pt)."""
    for candidate in FONT_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    raise NarratedVideoError(
        "Nenhuma fonte TTF encontrada; instale fonts-dejavu-core. "
        f"Tentados: {FONT_CANDIDATES}"
    )


def estimate_speech_seconds(text: str) -> float:
    """Estima a duração da fala: ~2.5 palavras/s + 0.5 s de respiro final."""
    words = len(text.split())
    return max(1.5, words / 2.5 + 0.5)


def synthesize_fallback_wav(wav_path: Path, duration_seconds: float) -> NarrationResult:
    """Fallback tonal determinístico (Python puro): acorde suave com fade.

    Garante trilha de áudio mesmo sem espeak-ng - o manifesto marca o motor
    como 'fallback-sine' para total transparência.
    """
    total_samples = max(1, int(duration_seconds * SAMPLE_RATE))
    frames = bytearray()
    for index in range(total_samples):
        t = index / SAMPLE_RATE
        fade = 1.0
        fade_in = int(0.15 * SAMPLE_RATE)
        fade_out = int(0.35 * SAMPLE_RATE)
        if index < fade_in:
            fade = index / fade_in
        elif index > total_samples - fade_out:
            fade = max(0.0, (total_samples - index) / fade_out)
        envelope = 0.5 - 0.5 * math.cos(2.0 * math.pi * 1.2 * t / max(duration_seconds, 0.01))
        sample = 0.15 * fade * (0.6 * math.sin(2.0 * math.pi * 220.0 * t)
                                + 0.4 * math.sin(2.0 * math.pi * 330.0 * t)) * (0.6 + 0.4 * envelope)
        frames += struct.pack("<h", int(max(-1.0, min(1.0, sample)) * 32767))

    wav_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(wav_path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(bytes(frames))
    return NarrationResult(
        wav_path=wav_path,
        engine="fallback-sine",
        duration_seconds=round(duration_seconds, 2),
    )


def synthesize_narration(
    text: str,
    wav_path: Path,
    voice: str = "pt-pt",
    speed_wpm: int = 150,
) -> NarrationResult:
    """Sintetiza a narração: espeak-ng se existir, fallback tonal se não."""
    cleaned = " ".join(text.split())
    if not cleaned:
        raise NarratedVideoError("Texto de narração vazio.")

    espeak = next((shutil.which(binary) for binary in ESPEAK_CANDIDATES if shutil.which(binary)), None)
    if espeak is not None:
        wav_path.parent.mkdir(parents=True, exist_ok=True)
        completed = subprocess.run(
            [espeak, "-v", voice, "-s", str(speed_wpm), "-w", str(wav_path), cleaned],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if completed.returncode == 0 and wav_path.exists():
            with wave.open(str(wav_path), "rb") as handle:
                duration = handle.getnframes() / float(handle.getframerate())
            return NarrationResult(
                wav_path=wav_path,
                engine=f"espeak-ng:{voice}",
                duration_seconds=round(duration, 2),
            )

    return synthesize_fallback_wav(wav_path, estimate_speech_seconds(cleaned))


def _require_ffmpeg() -> str:
    binary = shutil.which("ffmpeg")
    if not binary:
        raise NarratedVideoError(
            "FFmpeg não encontrado no PATH. No runner GitHub Actions o workflow "
            "instala via apt-get (ffmpeg + espeak-ng + fonts-dejavu-core)."
        )
    return binary


def render_narrated_video(payload: Dict[str, Any], out_dir: str | Path) -> Dict[str, Any]:
    """Produz o vídeo narrado completo: gradiente + tarja + texto + áudio."""
    title = str(payload.get("title", "")).strip()
    if not title:
        raise NarratedVideoError("Payload sem 'title' (título da tarja de topo).")
    raw_lines = payload.get("lines")
    if not isinstance(raw_lines, list) or not raw_lines:
        raise NarratedVideoError("Payload sem 'lines' (lista de linhas multi-linha).")
    lines = [str(line) for line in raw_lines]
    narration_text = str(payload.get("narration") or f"{title}. {' '.join(lines)}")
    voice = str(payload.get("voice", "pt-pt"))
    speed_wpm = int(payload.get("speed_wpm", 150))
    fps = int(payload.get("fps", DEFAULT_FPS))
    output_name = str(payload.get("output", "narrado_1080x1920.mp4"))

    ffmpeg = _require_ffmpeg()
    font = find_system_font()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)

    # 1) Narração -> WAV (espeak-ng ou fallback tonal determinístico)
    narration = synthesize_narration(narration_text, out / "narration.wav", voice, speed_wpm)
    duration = max(narration.duration_seconds + 0.5, 2.0)

    # 2) Textos via textfile UTF-8 -> acentos CORRETOS no drawtext
    title_file = out / "title.txt"
    body_file = out / "body.txt"
    title_file.write_text(title, encoding="utf-8")
    body_file.write_text("\n".join(lines), encoding="utf-8")

    # 3) Composição FFmpeg: gradiente + tarja de topo + título + corpo multi-linha
    video_filter = (
        f"drawbox=y=0:h=170:color=black@0.55:t=fill,"
        f"drawtext=fontfile='{font}':textfile='{title_file}':expansion=none:"
        f"fontcolor=white:fontsize=68:x=(w-text_w)/2:y=52,"
        f"drawtext=fontfile='{font}':textfile='{body_file}':expansion=none:"
        f"fontcolor=white:fontsize=46:line_spacing=24:x=110:y=330"
    )
    output_path = out / output_name
    command = [
        ffmpeg,
        "-y",
        "-f", "lavfi",
        "-i",
        f"gradients=s={CANVAS_WIDTH}x{CANVAS_HEIGHT}:c0=0x0F2027:c1=0x2C5364:n=2"
        f":d={duration:.2f}:r={fps}",
        "-i", str(narration.wav_path),
        "-vf", video_filter,
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac",
        "-b:a", "128k",
        "-r", str(fps),
        "-shortest",
        str(output_path),
    ]
    completed = subprocess.run(command, capture_output=True, text=True, timeout=900)
    if completed.returncode != 0:
        raise NarratedVideoError(
            f"FFmpeg falhou no vídeo narrado: {completed.stderr.strip()[-500:]}"
        )

    # 4) Manifesto de artefato
    video_bytes = output_path.read_bytes()
    manifest = {
        "pipeline": "video_narrado_pipeline",
        "canvas": f"{CANVAS_WIDTH}x{CANVAS_HEIGHT}",
        "fps": fps,
        "title": title,
        "lines": lines,
        "accents_preserved": any(ch in f"{title} {' '.join(lines)}" for ch in "çãéíóúâêô"),
        "narration": narration.to_dict(),
        "output": str(output_path),
        "output_sha256": hashlib.sha256(video_bytes).hexdigest(),
        "size_bytes": len(video_bytes),
        "duration_seconds": round(duration, 2),
    }
    manifest_path = out / "artifact_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )
    manifest["manifest_path"] = str(manifest_path)
    return manifest


def run_narrated_batch(payload: Dict[str, Any], out_dir: str | Path) -> Dict[str, Any]:
    """Entrada do worker para o job_type video_narrado."""
    return render_narrated_video(payload, out_dir)
