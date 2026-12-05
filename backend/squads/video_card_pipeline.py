"""Pipeline video_card - renderização de CARTÕES de vídeo (1080x1920) via FFmpeg.

Executa no GitHub Actions Runner (16 GB RAM / 4 vCPUs) quando despachado pelo
CloudComputeGrid, ou no nó local quando em modo offline-first. Nunca depende
de rede: todas as fontes são locais (texto/cor gerados ou clipes fornecidos).

Formato do payload (JSON):
{
  "scenes": [
    {"text": "Automação Total", "duration": 4.0, "background": "0x111827",
     "fontcolor": "white", "fontsize": 72},
    {"text": "Maputo, Moçambique", "duration": 3.0, "background": "0x1E3A5F"}
  ],
  "output": "render.mp4",          # opcional
  "fps": 30,                        # opcional
  "clips": ["clips/a.mp4", ...]    # opcional; se presente, concatena clipes
}
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

__all__ = [
    "VideoRenderError",
    "Scene",
    "find_system_font",
    "render_scene",
    "concat_clips",
    "render_batch",
]

CANVAS_WIDTH = 1080
CANVAS_HEIGHT = 1920
DEFAULT_FPS = 30
FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "C:/Windows/Fonts/arial.ttf",
)


class VideoRenderError(Exception):
    """Falha na renderização de vídeo (FFmpeg ausente ou comando inválido)."""


@dataclass
class Scene:
    """Cena de vídeo vertical 1080x1920 com texto sobre fundo sólido."""

    text: str
    duration: float = 4.0
    background: str = "0x111827"
    fontcolor: str = "white"
    fontsize: int = 72

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Scene":
        if not isinstance(data, dict):
            raise VideoRenderError(f"Cena inválida (esperado objeto JSON): {data!r}")
        text = str(data.get("text", "")).strip()
        if not text:
            raise VideoRenderError("Cena sem texto: cada cena precisa de 'text' não vazio.")
        duration = float(data.get("duration", 4.0))
        if duration <= 0:
            raise VideoRenderError(f"Duração de cena deve ser positiva: {duration}")
        return cls(
            text=text,
            duration=duration,
            background=str(data.get("background", "0x111827")),
            fontcolor=str(data.get("fontcolor", "white")),
            fontsize=int(data.get("fontsize", 72)),
        )


def find_system_font() -> str:
    """Localiza uma fonte TTF do sistema para o drawtext do FFmpeg."""
    for candidate in FONT_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    raise VideoRenderError(
        "Nenhuma fonte TTF encontrada nos caminhos padrão; "
        f"instale fonts-dejavu-core ou informe fontfile explicitamente. Tentados: {FONT_CANDIDATES}"
    )


def _require_ffmpeg() -> str:
    binary = shutil.which("ffmpeg")
    if not binary:
        raise VideoRenderError(
            "FFmpeg não encontrado no PATH. No runner GitHub Actions o workflow "
            "instala via apt-get; localmente: sudo apt-get install -y ffmpeg."
        )
    return binary


def render_scene(
    scene: Scene,
    output_path: str | Path,
    font_path: Optional[str] = None,
    fps: int = DEFAULT_FPS,
) -> Path:
    """Renderiza UMA cena 1080x1920 com fundo sólido e texto centralizado."""
    ffmpeg = _require_ffmpeg()
    font = font_path or find_system_font()
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)

    safe_text = scene.text.replace("\\", "\\\\").replace("'", "\u2019").replace(":", "\\:")
    drawtext = (
        f"drawtext=fontfile='{font}':text='{safe_text}':"
        f"fontcolor={scene.fontcolor}:fontsize={scene.fontsize}:"
        f"x=(w-text_w)/2:y=(h-text_h)/2:"
        f"box=1:boxcolor=black@0.35:boxborderw=28"
    )
    command = [
        ffmpeg,
        "-y",
        "-f", "lavfi",
        "-i", f"color=c={scene.background}:s={CANVAS_WIDTH}x{CANVAS_HEIGHT}:d={scene.duration}:r={fps}",
        "-vf", drawtext,
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-r", str(fps),
        str(output),
    ]
    completed = subprocess.run(command, capture_output=True, text=True, timeout=600)
    if completed.returncode != 0:
        raise VideoRenderError(
            f"FFmpeg falhou na cena '{scene.text[:40]}': {completed.stderr.strip()[-500:]}"
        )
    return output


def concat_clips(clip_paths: List[Path], output_path: str | Path, fps: int = DEFAULT_FPS) -> Path:
    """Concatena clipes MP4 já renderizados num único vídeo final."""
    ffmpeg = _require_ffmpeg()
    if not clip_paths:
        raise VideoRenderError("Nenhum clipe para concatenar.")
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="automaton-concat-") as tmp:
        list_file = Path(tmp) / "clips.txt"
        lines = []
        for clip in clip_paths:
            escaped = str(clip).replace("'", "'\\''")
            lines.append(f"file '{escaped}'")
        list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        command = [
            ffmpeg,
            "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", str(list_file),
            "-c:v", "libx264",
            "-pix_fmt", "yuv420p",
            "-r", str(fps),
            str(output),
        ]
        completed = subprocess.run(command, capture_output=True, text=True, timeout=900)
        if completed.returncode != 0:
            raise VideoRenderError(
                f"FFmpeg falhou na concatenação: {completed.stderr.strip()[-500:]}"
            )
    return output


def render_batch(payload: Dict[str, Any], out_dir: str | Path) -> Dict[str, Any]:
    """Pipeline completo: cenas -> clipes -> vídeo final + manifesto de artefato.

    Retorna o resultado determinístico com caminhos e hashes para upload de
    artefato no GitHub Actions (actions/upload-artifact) e para a MissionTimeline.
    """
    import hashlib

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    fps = int(payload.get("fps", DEFAULT_FPS))

    if payload.get("clips"):
        clip_paths = [Path(str(item)) for item in payload["clips"]]
        for clip in clip_paths:
            if not clip.exists():
                raise VideoRenderError(f"Clip informado não existe: {clip}")
        final = concat_clips(clip_paths, out / str(payload.get("output", "final_1080x1920.mp4")), fps=fps)
    else:
        raw_scenes = payload.get("scenes")
        if not raw_scenes or not isinstance(raw_scenes, list):
            raise VideoRenderError(
                "Payload sem 'scenes' (lista de cenas) nem 'clips' (lista de arquivos)."
            )
        scenes = [Scene.from_dict(item) for item in raw_scenes]
        scene_files: List[Path] = []
        for index, scene in enumerate(scenes):
            scene_file = out / f"scene_{index:03d}.mp4"
            render_scene(scene, scene_file, fps=fps)
            scene_files.append(scene_file)
        final = concat_clips(
            scene_files, out / str(payload.get("output", "final_1080x1920.mp4")), fps=fps
        )

    digest = hashlib.sha256(final.read_bytes()).hexdigest()
    manifest = {
        "pipeline": "video_card_pipeline",
        "canvas": f"{CANVAS_WIDTH}x{CANVAS_HEIGHT}",
        "fps": fps,
        "output": str(final),
        "output_sha256": digest,
        "size_bytes": final.stat().st_size,
    }
    manifest_path = out / "artifact_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )
    manifest["manifest_path"] = str(manifest_path)
    return manifest
