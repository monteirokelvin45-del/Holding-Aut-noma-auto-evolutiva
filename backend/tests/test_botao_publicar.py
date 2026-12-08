"""O botão «Aprovar» do APK tem de publicar de verdade.

O defeito que isto fixa
-----------------------
`ceo.execute_approved()` tratava `kill_squad`, `payout`, `spend` e
`phase_change` — e mandava tudo o resto para um `else` que respondia «item
aprovado sem efeito automático». Uma aprovação de publicação caía aí: o
Presidente carregava em «Aprovar», a app dizia que sim, e a peça ficava por
publicar para sempre. Nenhum teste de unidade apanhava isto, porque cada peça
funcionava isolada; o que faltava era o **elo** entre elas.
"""

from __future__ import annotations

import pytest

from backend.core.approvals import approval_gate
from backend.governance.ceo_orchestrator import ceo


def _aprovacao_de_video(tmp_path, *, aprovada=True):
    video = tmp_path / "peca.mp4"
    video.write_bytes(b"\x00" * 4096)
    aid = approval_gate.request(
        title="Publicar vídeo: Guia de tesouraria",
        kind="publication",
        requested_by="production:peca_diaria",
        metadata={"video": str(video), "run_id": ""},
    )
    if aprovada:
        approval_gate.decide(
            aid, approve=True, decided_by="presidente", biometric_verified=True
        )
    return aid, video


@pytest.fixture
def arquivo_simulado(monkeypatch):
    """Simula o envio para o ramo: sem rede, mas exercitando o caminho real."""
    import backend.governance.arquivo_midia as am

    enviados = []

    def _enviar(video, caminho, aid):
        enviados.append((caminho, video.stat().st_size))
        return True

    monkeypatch.setattr(am, "_enviar_para_ramo", _enviar)
    monkeypatch.setattr(am, "_repositorio", lambda: "org/repo")
    return enviados


def test_execute_approved_publica_o_video(tmp_path, arquivo_simulado):
    aid, video = _aprovacao_de_video(tmp_path)
    resultado = ceo.execute_approved(aid)

    assert resultado["ok"] is True, resultado
    assert resultado["status"] == "executed"
    assert resultado["result"]["url_publica"].endswith(".mp4")
    assert arquivo_simulado[0][1] == 4096, "enviou o ficheiro errado"


def test_execute_approved_marca_a_execucao(tmp_path, arquivo_simulado):
    """Sem `executed_at`, o ciclo seguinte republica a mesma peça."""
    aid, _ = _aprovacao_de_video(tmp_path)
    ceo.execute_approved(aid)

    execucao = approval_gate.get(aid).execution_result or {}
    assert execucao.get("executed_at")
    assert execucao.get("url_publica")
    assert execucao.get("executed_by") == "apk"


def test_execute_approved_nao_republica(tmp_path, arquivo_simulado):
    aid, _ = _aprovacao_de_video(tmp_path)
    primeira = ceo.execute_approved(aid)
    segunda = ceo.execute_approved(aid)

    assert segunda["result"]["ja_publicado"] is True
    assert segunda["result"]["url_publica"] == primeira["result"]["url_publica"]
    assert len(arquivo_simulado) == 1, "publicou duas vezes"


def test_aprovacao_nao_aprovada_nao_publica(tmp_path, arquivo_simulado):
    aid, _ = _aprovacao_de_video(tmp_path, aprovada=False)
    resultado = ceo.execute_approved(aid)
    assert resultado["ok"] is False
    assert resultado["status"] == "pending"
    assert arquivo_simulado == []


def test_falha_de_arquivo_nao_marca_como_publicado(tmp_path, monkeypatch):
    import backend.governance.arquivo_midia as am

    monkeypatch.setattr(am, "_enviar_para_ramo", lambda *a: False)
    monkeypatch.setattr(am, "_repositorio", lambda: "org/repo")

    aid, _ = _aprovacao_de_video(tmp_path)
    resultado = ceo.execute_approved(aid)

    assert resultado["ok"] is False
    execucao = approval_gate.get(aid).execution_result or {}
    assert not execucao.get("executed_at"), "marcou como publicado o que falhou"


def test_o_url_nao_leva_acentos_nem_repete_a_pasta():
    from backend.governance.arquivo_midia import _slug, url_do_arquivo

    slug = _slug("Publicar vídeo: Guia de tesouraria para lojas")
    assert slug.isascii()
    assert "--" not in slug
    assert " " not in slug

    url = url_do_arquivo("apr_1/guia.mp4", "org/repo")
    assert url == "https://github.com/org/repo/raw/media/pecas/apr_1/guia.mp4"
    assert "/pecas/pecas/" not in url
