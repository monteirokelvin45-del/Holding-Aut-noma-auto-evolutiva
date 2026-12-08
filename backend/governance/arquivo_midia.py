"""Levar uma peça aprovada do artefacto privado para o arquivo público.

## O problema que isto resolve

O ciclo corre num runner efémero. O vídeo é produzido às 07:00 e o ficheiro
morre com o runner. O Presidente aprova às 21:00, de Maputo, no telemóvel —
e nessa altura o MP4 já não existe em lado nenhum.

Guardar o vídeo publicamente **no momento em que é produzido** resolveria o
problema e criaria um pior: estaria publicado sem aprovação. A ordem é
inegociável — primeiro o Presidente decide, depois o ficheiro aparece.

## A solução, em duas metades

1. **Produzir** → o vídeo sobe como *artefacto* do run. Artefactos são
   privados, exigem autenticação, e ficam 90 dias. É arrumação, não publicação.
2. **Aprovar** → quando a aprovação é executada, o artefacto é descarregado,
   enviado para o ramo público `media/pecas` e o URL fica na aprovação.

Só a segunda metade põe o ficheiro onde alguém o possa ver, e só acontece
depois de `status == "approved"`. Quem lê o cofre sabe sempre a diferença.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

from ..core.logger import get_logger

log = get_logger("governance.arquivo_midia")

__all__ = [
    "publicar_video_aprovado",
    "url_do_arquivo",
    "nome_do_artefacto",
]

RAMO_MIDIA = "media/pecas"


def nome_do_artefacto(approval_id: str, run_id: str = "") -> str:
    """Nome estável do artefacto para uma peça.

    O workflow publica `peca-<run_id>`; o `approval_id` não entra no nome
    porque o artefacto é criado pelo passo do ciclo, que corre antes de saber
    se a aprovação virá a ser executada. Duas peças no mesmo run são
    improváveis (uma por ciclo), e o `.mp4` encontrado é o primeiro — o
    comportamento está dito aqui para não ser surpresa.
    """
    return f"peca-{run_id}" if run_id else f"peca-{approval_id}"


def url_do_arquivo(caminho: str, repo: Optional[str] = None) -> str:
    repo = repo or _repositorio()
    return f"https://github.com/{repo}/raw/{RAMO_MIDIA}/{caminho}"


def _repositorio() -> str:
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if repo:
        return repo
    try:
        remoto = subprocess.run(
            ["git", "config", "--get", "remote.origin.url"],
            capture_output=True, text=True, timeout=10,
        ).stdout.strip()
    except Exception:
        return ""
    if "github.com" in remoto:
        return remoto.split("github.com", 1)[1].lstrip(":/").removesuffix(".git")
    return ""


def _slug(texto: str, limite: int = 48) -> str:
    """Slug seguro para URL. Translitera acentos em vez de os deixar passar.

    `c.isalnum()` é verdadeiro para 'í', por isso a versão anterior metia
    acentos crus no caminho — e o URL «publicar-vídeo--guia…» saía com o
    acento percent-encoded em sítios e não noutros. Além disso, sobrava um
    hífen duplo do «Publicar: ».
    """
    import unicodedata

    base = unicodedata.normalize("NFKD", texto.lower())
    base = "".join(c for c in base if not unicodedata.combining(c))
    limpo = "".join(c if c.isascii() and c.isalnum() else "-" for c in base)
    while "--" in limpo:
        limpo = limpo.replace("--", "-")
    return limpo.strip("-")[:limite].strip("-") or "peca"


def publicar_video_aprovado(
    *,
    approval_id: str,
    titulo: str,
    video_local: str | Path | None = None,
    run_id: str = "",
) -> Optional[str]:
    """Põe o vídeo aprovado no arquivo público. Devolve o URL, ou ``None``.

    Nunca levanta: quem chama está a meio de uma publicação e precisa de um
    desfecho, não de uma excepção. ``None`` significa «não consegui» e o
    chamador não marca a aprovação como executada.
    """
    origem: Optional[Path] = None

    # 1. O caminho directo, quando o vídeo está neste runner (mesmo ciclo em
    #    que foi produzido — é o caso do turno manual e do teste).
    if video_local:
        candidato = Path(str(video_local))
        if candidato.is_file():
            origem = candidato

    # 2. O artefacto do run que produziu a peça. É o caminho normal.
    if origem is None and run_id:
        origem = _descarregar_artefacto(approval_id, run_id)

    if origem is None:
        log.warning(
            "Vídeo %s não está acessível (nem em disco nem como artefacto).", approval_id
        )
        return None

    # O ramo já é `media/pecas`; repetir `pecas/` no caminho dava
    # «…/raw/media/pecas/pecas/apr_…» — feio e confuso de depurar.
    caminho = f"{approval_id}/{_slug(titulo)}.mp4"
    if not _enviar_para_ramo(origem, caminho, approval_id):
        return None
    return url_do_arquivo(caminho)


def _descarregar_artefacto(approval_id: str, run_id: str) -> Optional[Path]:
    """Descarrega o artefacto privado do run. Devolve o MP4 ou ``None``."""
    repo = _repositorio()
    pasta = Path("/tmp/peca_artefacto")
    pasta.mkdir(parents=True, exist_ok=True)
    try:
        feito = subprocess.run(
            ["gh", "run", "download", run_id, "--repo", repo,
             "--name", nome_do_artefacto(approval_id, run_id), "--dir", str(pasta)],
            capture_output=True, text=True, timeout=300,
        )
    except Exception as exc:
        log.warning("Download do artefacto falhou: %s", exc)
        return None
    if feito.returncode != 0:
        log.warning(
            "Artefacto %s indisponível: %s",
            nome_do_artefacto(approval_id), (feito.stderr or "")[:200],
        )
        return None
    videos = sorted(pasta.rglob("*.mp4"))
    return videos[0] if videos else None


def _enviar_para_ramo(video: Path, caminho: str, approval_id: str) -> bool:
    """`PUT /contents/...` no ramo de mídia. É o mesmo mecanismo do APK."""
    import base64
    import tempfile

    repo = _repositorio()
    if not repo:
        log.warning("Sem repositório: não há onde publicar %s.", approval_id)
        return False

    corpo = {
        "message": f"media: peça aprovada {approval_id}",
        "content": base64.b64encode(video.read_bytes()).decode(),
        "branch": RAMO_MIDIA,
    }
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as tmp:
        json.dump(corpo, tmp)
        nome = tmp.name
    try:
        feito = subprocess.run(
            ["gh", "api", "--method", "PUT",
             f"repos/{repo}/contents/{caminho}", "--input", nome],
            capture_output=True, text=True, timeout=300,
        )
        if feito.returncode != 0:
            log.warning("Envio para %s falhou: %s", caminho, (feito.stderr or "")[:300])
            return False
        log.info("Peça %s publicada em %s", approval_id, caminho)
        return True
    finally:
        Path(nome).unlink(missing_ok=True)


def resumo_arquivo() -> Dict[str, Any]:
    """Estado do arquivo, para o painel: quantas peças estão publicadas."""
    try:
        feito = subprocess.run(
            ["gh", "api", f"repos/{_repositorio()}/contents/pecas?ref={RAMO_MIDIA}"],
            capture_output=True, text=True, timeout=60,
        )
        if feito.returncode != 0:
            return {"ok": False, "pecas": [], "motivo": "arquivo ainda vazio"}
        itens = json.loads(feito.stdout or "[]")
        return {"ok": True, "pecas": [i.get("name") for i in itens], "motivo": ""}
    except Exception as exc:
        return {"ok": False, "pecas": [], "motivo": str(exc)[:200]}
