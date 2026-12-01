"""O botão «Ver» do APK abre o PDF/MP4 — e não abre mais nada.

O caminho do artefacto vem da timeline, que é escrita por agentes. Um
`path` que vem de fora nunca é servido às cegas: sem esta guarda,
`/api/artifact?path=../../etc/passwd` entregava o servidor a quem tem o
token.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.core.mission_timeline import EventoTimeline  # noqa: F401


@pytest.fixture()
def cliente(monkeypatch):
    from backend import main

    return TestClient(main.app)


@pytest.fixture()
def artefacto(tmp_path, monkeypatch):
    """Um PDF dentro de um directório autorizado."""
    from backend import main

    pasta = Path(main.__file__).resolve().parent.parent / "artifacts"
    pasta.mkdir(exist_ok=True)
    ficha = pasta / "_teste_endpoint.pdf"
    ficha.write_bytes(b"%PDF-1.4\n% teste\n")
    yield ficha
    ficha.unlink(missing_ok=True)


def test_serve_o_pdf_do_artefacto(cliente, artefacto):
    r = cliente.get("/api/artifact", params={"path": "artifacts/_teste_endpoint.pdf"})
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/pdf")
    assert r.content.startswith(b"%PDF")


def test_recusa_sair_dos_directorios(cliente):
    """`..` não escapa — o caminho que mais interessa bloquear."""
    for tentativa in (
        "../../../etc/passwd",
        "artifacts/../../../etc/passwd",
        "/etc/passwd",
        "backend/main.py",
        "requirements.txt",
    ):
        r = cliente.get("/api/artifact", params={"path": tentativa})
        assert r.status_code in (403, 404), f"{tentativa} foi servido: {r.status_code}"


def test_inexistente_da_404(cliente):
    r = cliente.get("/api/artifact", params={"path": "artifacts/nao_existe.pdf"})
    assert r.status_code == 404


def test_tipo_nao_servivel_da_415(cliente, tmp_path):
    from backend import main

    pasta = Path(main.__file__).resolve().parent.parent / "artifacts"
    pasta.mkdir(exist_ok=True)
    ficha = pasta / "_teste_endpoint.txt"
    ficha.write_text("não é pdf nem mp4")
    try:
        r = cliente.get("/api/artifact", params={"path": "artifacts/_teste_endpoint.txt"})
        assert r.status_code == 415
    finally:
        ficha.unlink(missing_ok=True)


def test_path_vazio_da_400(cliente):
    r = cliente.get("/api/artifact", params={"path": "   "})
    assert r.status_code == 400


def test_a_fase_expoe_o_artefacto_e_o_apk_sabe_o_tipo():
    """A fase leva `artifact_path` e `artifact_kind` — é o que o APK lê.

    A sub-aba Timeline só mostra «[Ver PDF/MP4]» quando estes campos vêm
    preenchidos: um botão que não abre é pior do que nenhum botão.
    """
    from backend.core.mission_timeline import MissionTimeline

    tl = MissionTimeline()
    tl.iniciar_missao("teste de artefacto")
    tl.registar_evento(
        tipo="video_ready",
        agente="video_factory_squad",
        mensagem="vídeo gerado",
        status="done",
        artifact_path="artifacts/missao.mp4",
    )
    fase = next(f for f in tl.fases() if f["id"] == "factory")
    assert fase["artifact_path"] == "artifacts/missao.mp4"
    assert fase["artifact_kind"] == "video"

    # E uma fase sem artefacto não inventa um.
    vazia = next(f for f in tl.fases() if f["id"] == "payout")
    assert vazia["artifact_path"] == ""
    assert vazia["artifact_kind"] == ""
