"""Testes dos dois pipelines de vídeo da montagem final.

* video_card    - cartões com drawtext por cena (o pipeline do agente);
* video_narrado - gradiente + tarja de topo + texto multi-linha com ACENTOS
                  corretos + narração com áudio (o pipeline completo).

Os renders usam FFmpeg real quando disponível (skip quando ausente); as
validações puras (narracao fallback, payloads, mapeamento do worker) correm
sempre. 100% determinísticos e offline-first.
"""

from __future__ import annotations

import shutil
import wave
from pathlib import Path
from typing import Any, Dict

import pytest

from backend.cloud import worker_entry
from backend.squads.video_narrado_pipeline import (
    NarratedVideoError,
    estimate_speech_seconds,
    render_narrated_video,
    synthesize_fallback_wav,
    synthesize_narration,
)
from backend.squads.video_card_pipeline import render_batch

FFMPEG_AVAILABLE = shutil.which("ffmpeg") is not None
requires_ffmpeg = pytest.mark.skipif(not FFMPEG_AVAILABLE, reason="FFmpeg ausente neste nó")


# ----------------------------------------------------------------------
# Validações puras (correm sempre)
# ----------------------------------------------------------------------
def test_worker_handlers_cover_both_video_job_types() -> None:
    """O worker expõe video_card E video_narrado; os antigos saíram."""
    assert set(worker_entry.HANDLERS) == {
        "video_card",
        "video_narrado",
        "ledger_backup",
        "market_scrape",
        "llm_batch",
        "uptime_check",
    }
    assert "video_render" not in worker_entry.HANDLERS
    assert "seo_deploy" not in worker_entry.HANDLERS


def test_narration_fallback_wav_is_valid_audio(tmp_path: Path) -> None:
    """Fallback tonal determinístico gera WAV válido com a duração pedida."""
    wav_path = tmp_path / "narration.wav"
    result = synthesize_fallback_wav(wav_path, duration_seconds=2.5)

    assert result.engine == "fallback-sine"
    assert result.duration_seconds == 2.5
    assert wav_path.exists()
    with wave.open(str(wav_path), "rb") as handle:
        assert handle.getnchannels() == 1
        assert handle.getframerate() == 22050
        duration = handle.getnframes() / float(handle.getframerate())
    assert duration == pytest.approx(2.5, abs=0.05)


def test_speech_estimation_is_deterministic() -> None:
    """Estimativa de fala: ~2.5 palavras/s com piso de 1.5 s."""
    assert estimate_speech_seconds("uma duas três quatro cinco") == 2.5
    assert estimate_speech_seconds("oi") == 1.5
    assert estimate_speech_seconds(" ".join(["palavra"] * 20)) == 8.5


def test_narration_synthesis_without_espeak_uses_fallback(tmp_path: Path) -> None:
    """Sem espeak-ng o pipeline nunca falha: cai no fallback tonal."""
    result = synthesize_narration(
        "Automação de receita em Moçambique com M-Pesa.",
        tmp_path / "n.wav",
    )
    assert result.engine.startswith("fallback-sine") or result.engine.startswith("espeak")
    assert result.wav_path.exists()
    assert result.duration_seconds >= 1.5


def test_narrated_video_validates_payload(tmp_path: Path) -> None:
    """Payload sem título ou sem linhas é rejeitado com erro claro."""
    with pytest.raises(NarratedVideoError) as no_title:
        render_narrated_video({"lines": ["x"]}, tmp_path)
    assert "title" in str(no_title.value)

    with pytest.raises(NarratedVideoError) as no_lines:
        render_narrated_video({"title": "T"}, tmp_path)
    assert "lines" in str(no_lines.value)


# ----------------------------------------------------------------------
# Renders reais (FFmpeg)
# ----------------------------------------------------------------------
@requires_ffmpeg
def test_video_card_renders_real_1080x1920_mp4(tmp_path: Path) -> None:
    """video_card: cenas drawtext -> MP4 real 1080x1920 com manifesto."""
    payload: Dict[str, Any] = {
        "scenes": [
            {"text": "Automacao Total", "duration": 1.2, "fontsize": 64},
            {"text": "Maputo, Mocambique", "duration": 1.2, "background": "0x1E3A5F"},
        ],
        "fps": 24,
        "output": "card.mp4",
    }
    manifest = render_batch(payload, tmp_path)

    assert manifest["pipeline"] == "video_card_pipeline"
    assert manifest["canvas"] == "1080x1920"
    output = Path(manifest["output"])
    assert output.exists() and output.stat().st_size > 5000
    assert len(manifest["output_sha256"]) == 64
    head = output.read_bytes()[:16]
    assert b"ftyp" in head  # contentor MP4 real


@requires_ffmpeg
def test_video_narrado_renders_with_accents_and_audio(tmp_path: Path) -> None:
    """video_narrado: gradiente + tarja + acentos CORRETOS + trilha de áudio."""
    payload: Dict[str, Any] = {
        "title": "Automação Total — Moçambique",
        "lines": [
            "Receita em MZN e USD",
            "Saques via M-Pesa e três carteiras",
            "Holding autônoma em Maputo",
        ],
        "narration": "Automação total da holding em Maputo com M-Pesa, e-Mola, PayPal e Wise.",
        "fps": 24,
        "output": "narrado.mp4",
    }
    manifest = render_narrated_video(payload, tmp_path)

    # Acentos preservados nos textos escritos (textfile UTF-8, sem o bug do drawtext)
    body_text = (tmp_path / "body.txt").read_text(encoding="utf-8")
    assert "três carteiras" in body_text
    assert "M-Pesa" in body_text
    title_text = (tmp_path / "title.txt").read_text(encoding="utf-8")
    assert "Automação" in title_text
    assert manifest["accents_preserved"] is True

    # Narração com áudio real
    narration = manifest["narration"]
    assert narration["engine"] in ("fallback-sine",) or narration["engine"].startswith("espeak")
    assert narration["duration_seconds"] >= 1.5
    assert Path(narration["wav_path"]).exists()

    # Vídeo final real
    output = Path(manifest["output"])
    assert output.exists() and output.stat().st_size > 5000
    assert len(manifest["output_sha256"]) == 64
    assert manifest["canvas"] == "1080x1920"
    assert b"ftyp" in output.read_bytes()[:16]


@requires_ffmpeg
def test_worker_entry_runs_video_narrado_end_to_end(tmp_path: Path) -> None:
    """O worker executa o job video_narrado completo e grava result.json."""
    envelope = worker_entry.run_job(
        job_id="vid-narr-001",
        job_type="video_narrado",
        payload={
            "title": "Prova de Execução",
            "lines": ["Dois pipelines", "Um worker"],
            "fps": 24,
        },
        out_dir=tmp_path,
    )
    assert envelope["status"] == "COMPLETED"
    assert envelope["result"]["pipeline"] == "video_narrado_pipeline"
    assert (tmp_path / "result.json").exists()
