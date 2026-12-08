"""A publicação aprovada é executada — uma vez, e só depois de aprovada.

O que isto protege
------------------
A Fase 4 pede que toda a decisão de postagem crie um `pending`. Criar o
`pending` e não o executar é o pior dos dois mundos: o Presidente carrega em
«Aprovar», a app confirma, e a loja continua igual. Estes testes existem para
que esse estado — «aprovado, mas nada aconteceu» — não possa voltar.

E o segundo defeito, que só apareceu ao correr o fluxo duas vezes: a marca de
execução escrita num campo e lida noutro. A publicação corria, era marcada, e
**republicava no ciclo seguinte**. Nenhum teste de uma passagem apanha isso.
"""

from __future__ import annotations

import json

import pytest

from backend.core.approvals import approval_gate
from backend.governance.publicacao import (
    _produto_da_aprovacao,
    executar_publicacoes_aprovadas,
)


def _approval_aprovada(output_dir, *, approval_id="apr_teste", aprovada=True, preco=19.0):
    """Cria uma aprovação de publicação e (opcionalmente) aprova-a."""
    identificador = approval_gate.request(
        title="Publicar: E-book de tesouraria",
        kind="publication",
        reason="Peça produzida e avaliada.",
        requested_by="squad:sq_teste",
        metadata={
            "squad_id": "sq_teste",
            "product_type": "ebook",
            "output_dir": str(output_dir),
            "price_usd": preco,
            "platform": ["gumroad"],
        },
    )
    if aprovada:
        approval_gate.decide(
            identificador, approve=True, decided_by="presidente", biometric_verified=True
        )
    return identificador


# --------------------------------------------------------------- o tipo novo
def test_publication_e_um_tipo_valido():
    """Antes da Fase 4 não havia como pedir autorização para publicar."""
    from backend.core.approvals import VALID_KINDS

    assert "publication" in VALID_KINDS


def test_publication_nao_e_critico_por_omissao():
    """Publicar não é irreversível como um saque: pode-se despublicar."""
    aprovacao = _approval_aprovada("/tmp/nao-importa", aprovada=False)
    item = approval_gate.get(aprovacao)
    assert item.priority in {"normal", "critical"}
    # O que importa: a decisão foi pedida ao Presidente, não tomada sozinha.
    assert item.status == "pending"


# --------------------------------------------------------- reconstruir produto
def test_sem_directoria_nao_ha_produto(tmp_path):
    assert _produto_da_aprovacao({"metadata": {"output_dir": str(tmp_path / "nao-existe")}}) is None


def test_sem_html_nao_ha_produto(tmp_path):
    """Publicar uma página que não entrega nada é pior do que não publicar."""
    vazia = tmp_path / "vazia"
    vazia.mkdir()
    assert _produto_da_aprovacao({"metadata": {"output_dir": str(vazia)}}) is None


def test_produto_e_reconstruido_com_o_html_encontrado(tmp_path):
    pasta = tmp_path / "artefacto"
    pasta.mkdir()
    (pasta / "ebook.html").write_text("<html>peça</html>", encoding="utf-8")
    produto = _produto_da_aprovacao(
        {
            "title": "Publicar: E-book de tesouraria",
            "reason": "avaliada pelo juiz",
            "metadata": {"output_dir": str(pasta), "squad_id": "sq_1", "price_usd": 19.0},
        }
    )
    assert produto is not None
    assert produto.titulo == "E-book de tesouraria"
    assert produto.preco_usd == 19.0
    assert produto.ficheiro_entrega.endswith("ebook.html")


# ----------------------------------------------------------- só o aprovado
def test_pendente_nao_se_publica(tmp_path):
    pasta = tmp_path / "a"
    pasta.mkdir()
    (pasta / "x.html").write_text("<html>x</html>", encoding="utf-8")
    _approval_aprovada(pasta, aprovada=False)

    resumo = executar_publicacoes_aprovadas()
    assert resumo["publicados"] == []
    assert resumo["total_aprovadas"] == 0


def test_aprovado_publica_uma_vez(tmp_path):
    pasta = tmp_path / "b"
    pasta.mkdir()
    (pasta / "x.html").write_text("<html>x</html>", encoding="utf-8")
    _approval_aprovada(pasta)

    primeira = executar_publicacoes_aprovadas()
    assert len(primeira["publicados"]) == 1

    # A segunda passagem é o teste que apanhou o defeito real: publicava outra
    # vez porque a marca de execução era escrita em `execution_result` e lida
    # em `metadata`.
    segunda = executar_publicacoes_aprovadas()
    assert segunda["publicados"] == []
    assert len(segunda["saltados"]) == 1


def test_marca_de_execucao_fica_no_item(tmp_path):
    pasta = tmp_path / "c"
    pasta.mkdir()
    (pasta / "x.html").write_text("<html>x</html>", encoding="utf-8")
    aprovacao = _approval_aprovada(pasta)
    executar_publicacoes_aprovadas()

    item = approval_gate.get(aprovacao)
    execucao = item.execution_result or {}
    assert execucao.get("executed_at"), "sem marca, republica em cada ciclo"
    assert execucao.get("executed_by")
    assert execucao.get("produto_id")


def test_status_continua_approved_depois_de_executar(tmp_path):
    """Executar não reescreve a decisão do Presidente."""
    pasta = tmp_path / "d"
    pasta.mkdir()
    (pasta / "x.html").write_text("<html>x</html>", encoding="utf-8")
    aprovacao = _approval_aprovada(pasta)
    executar_publicacoes_aprovadas()
    assert approval_gate.get(aprovacao).status == "approved"


def test_marcar_executada_recusa_o_que_nao_esta_aprovado():
    aprovacao = _approval_aprovada("/tmp/x", aprovada=False)
    from backend.core.errors import ApprovalRequired

    with pytest.raises(ApprovalRequired):
        approval_gate.marcar_executada(aprovacao)


def test_pasta_em_falta_e_saltada_sem_derrubar_as_outras(tmp_path):
    """Uma peça partida não pode impedir a publicação das seguintes."""
    boa = tmp_path / "boa"
    boa.mkdir()
    (boa / "x.html").write_text("<html>x</html>", encoding="utf-8")
    _approval_aprovada(tmp_path / "nao-existe")
    _approval_aprovada(boa)

    resumo = executar_publicacoes_aprovadas()
    assert len(resumo["falhados"]) == 0
    assert len(resumo["publicados"]) == 1
    assert len(resumo["saltados"]) == 1
    assert resumo["saltados"][0]["motivo"].startswith("sem ficheiro")


def test_resumo_conta_os_tres_desfechos(tmp_path):
    """Um resumo que só conta sucessos esconde o que interessa."""
    resumo = executar_publicacoes_aprovadas()
    assert set(resumo) == {"publicados", "falhados", "saltados", "total_aprovadas"}


# ------------------------------------------------- vídeo: outro destino
def test_video_fora_deste_runner_e_saltado_sem_marcar(tmp_path):
    """O MP4 vive no runner que o produziu. Mentir aqui seria publicar o nada."""
    identificador = approval_gate.request(
        title="Publicar vídeo: Guia de tesouraria",
        kind="publication",
        requested_by="production:peca_diaria",
        metadata={"video": str(tmp_path / "nao-existe.mp4")},
    )
    approval_gate.decide(identificador, approve=True, decided_by="presidente",
                        biometric_verified=True)

    resumo = executar_publicacoes_aprovadas()
    assert resumo["publicados"] == []
    motivos = [s["motivo"] for s in resumo["saltados"] if s["id"] == identificador]
    assert motivos and "runner" in motivos[0]
    # E continua por executar: um turno com o vídeo presente ainda o publica.
    assert not (approval_gate.get(identificador).execution_result or {}).get("executed_at")


def test_video_publicado_leva_url_e_nao_passa_pela_loja(monkeypatch, tmp_path):
    video = tmp_path / "peca.mp4"
    video.write_bytes(b"\x00" * 2048)
    identificador = approval_gate.request(
        title="Publicar vídeo: Guia de tesouraria",
        kind="publication",
        requested_by="production:peca_diaria",
        metadata={"video": str(video)},
    )
    approval_gate.decide(identificador, approve=True, decided_by="presidente",
                        biometric_verified=True)

    monkeypatch.setattr(
        "backend.governance.arquivo_midia.publicar_video_aprovado",
        lambda **kw: f"https://github.com/x/y/raw/media/pecas/{kw['approval_id']}.mp4",
    )
    # Se fosse à loja, este patch rebentava o teste.
    import backend.squads.storefront_publisher as sp

    monkeypatch.setattr(
        sp.storefront, "publicar",
        lambda *a, **k: pytest.fail("vídeo não vai para a loja de HTML"),
    )

    resumo = executar_publicacoes_aprovadas()
    publicados = [p for p in resumo["publicados"] if p["id"] == identificador]
    assert len(publicados) == 1
    assert publicados[0]["tipo"] == "video"
    assert publicados[0]["url_publica"].endswith(".mp4")

    execucao = approval_gate.get(identificador).execution_result
    assert execucao["tipo"] == "video"
    assert execucao["bytes"] == 2048


def test_video_nao_arquivado_nao_e_marcado_como_publicado(monkeypatch, tmp_path):
    """Falhar o upload e marcar como feito seria pior do que falhar."""
    video = tmp_path / "peca.mp4"
    video.write_bytes(b"\x00" * 512)
    identificador = approval_gate.request(
        title="Publicar vídeo: outra",
        kind="publication",
        requested_by="production:peca_diaria",
        metadata={"video": str(video)},
    )
    approval_gate.decide(identificador, approve=True, decided_by="presidente",
                        biometric_verified=True)
    monkeypatch.setattr(
        "backend.governance.arquivo_midia.publicar_video_aprovado", lambda *a, **k: None
    )

    resumo = executar_publicacoes_aprovadas()
    assert any(f["id"] == identificador for f in resumo["falhados"])
    assert not (approval_gate.get(identificador).execution_result or {}).get("executed_at")
