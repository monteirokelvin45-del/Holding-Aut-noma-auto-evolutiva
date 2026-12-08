"""A peça diária: da demanda validada ao vídeo na fila do Presidente.

Porque é que estes testes existem
---------------------------------
A Fase 4 pede «1 peça por ciclo». O perigo não é o caminho falhar com estrondo
— é ele falhar em silêncio: um ciclo verde, um `pending` que nunca aparece, e
ninguém produz nada durante uma semana sem que ninguém repare. Estes testes
fixam três coisas: que se produz a partir do que foi validado, que sem demanda
não se inventa nada, e que o resultado vai **sempre** para a fila de aprovação.
"""

from __future__ import annotations

import pytest

from backend.core.approvals import approval_gate
from backend.production.peca_diaria import (
    FRASES_POR_PECA,
    _escolher_ideia,
    _frases_da_peca,
    passo_no_ciclo,
    produzir_peca_diaria,
    resumo_para_apk,
)
from backend.squads.offline_video_pipeline import _ajustar_titulo


# ------------------------------------------------------------- o guião
def test_titulo_longo_e_cortado_na_palavra():
    """Cortar a meio de uma palavra foi o defeito real do primeiro vídeo."""
    ideia = {"idea": "Guia prático de tesouraria para pequenas lojas de Maputo"}
    titulo = _escolher_ideia(ideia)["titulo"]
    assert len(titulo) <= 47  # 46 + reticências
    assert titulo.endswith("…")
    # A palavra anterior ao corte está inteira (não acabou num fragmento).
    assert not titulo[:-1].endswith("loj")


def test_titulo_curto_fica_intacto():
    assert _escolher_ideia({"idea": "Curso de M-Pesa"})["titulo"] == "Curso de M-Pesa"


def test_titulo_vazio_nao_produz_tarja_vazia():
    assert _escolher_ideia({"idea": ""})["titulo"] == "Oportunidade validada"


def test_guiao_usa_a_campanha_e_nao_inventa():
    ideia = _escolher_ideia(
        {"idea": "Guia de tesouraria", "niche": "lojas de Maputo", "cta": "Peça no balcão"}
    )
    frases = _frases_da_peca(ideia)
    assert len(frases) == FRASES_POR_PECA
    assert "lojas de Maputo" in frases[1]
    assert "Peça no balcão" in frases[2]


def test_guiao_sem_cta_nao_fica_com_frase_vazia():
    ideia = _escolher_ideia({"idea": "Guia de tesouraria", "niche": "lojas", "cta": ""})
    frases = _frases_da_peca(ideia)
    assert all(f.strip() for f in frases)
    assert len(frases) == FRASES_POR_PECA


# ------------------------------------------------------- sem demanda, sem peça
def test_sem_demanda_validada_nao_produz_e_nao_levanta(monkeypatch):
    """«Não havia nada para produzir» é um desfecho, não um erro de CI."""
    monkeypatch.setattr(
        "backend.production.peca_diaria.demand_validator.list_tests",
        lambda status=None: [],
    )
    resultado = produzir_peca_diaria()
    assert resultado["ok"] is False
    assert "sem campanha validada" in resultado["motivo"]
    assert resultado["approval_id"] == ""


def test_passo_no_ciclo_desligado_nao_produz_nada(monkeypatch):
    chamado = []
    monkeypatch.setattr(
        "backend.production.peca_diaria.produzir_peca_diaria",
        lambda **kw: chamado.append(kw),
    )
    resultado = passo_no_ciclo(producao_ativa=False)
    assert resultado["skipped"] is True
    assert chamado == [], "o turno desligado não pode gastar minutos a renderizar"


# --------------------------------------------------- falha honesta
def test_sem_tts_diz_a_verdade(monkeypatch):
    """Um vídeo sem voz não é uma peça. O motivo tem de dizer isso."""
    monkeypatch.setattr(
        "backend.production.peca_diaria.demand_validator.list_tests",
        lambda status=None: [],
    )

    class _Peca:
        ok = False
        video = None

        def to_dict(self):
            return {"ok": False, "video": None, "notas": ["nenhuma fala foi sintetizada"]}

    monkeypatch.setattr(
        "backend.squads.offline_video_pipeline.offline_pipeline.produzir",
        lambda **kw: _Peca(),
    )
    resultado = produzir_peca_diaria(forcar=True, out_dir="/tmp/peca_teste_tts")
    assert resultado["ok"] is False
    assert resultado["approval_id"] == ""
    assert "nenhuma fala" in resultado["motivo"]


def test_pipeline_a_levantar_nao_derruba_o_ciclo(monkeypatch):
    monkeypatch.setattr(
        "backend.production.peca_diaria.demand_validator.list_tests",
        lambda status=None: [],
    )

    def _rebenta(**kw):
        raise RuntimeError("ffmpeg desapareceu")

    monkeypatch.setattr(
        "backend.squads.offline_video_pipeline.offline_pipeline.produzir", _rebenta
    )
    resultado = produzir_peca_diaria(forcar=True, out_dir="/tmp/peca_teste_boom")
    assert resultado["ok"] is False
    assert "produção falhou" in resultado["motivo"]


# --------------------------------------------------- o fim da cadeia: a fila
def test_peca_pronta_vai_para_a_fila_de_aprovacao(monkeypatch, tmp_path):
    monkeypatch.setattr(
        "backend.production.peca_diaria.demand_validator.list_tests",
        lambda status=None: [
            {"id": "smk_1", "idea": "Guia de tesouraria", "niche": "lojas", "cta": "Peça"}
        ],
    )
    video = tmp_path / "peca.mp4"
    video.write_bytes(b"\x00" * 1024)

    class _Peca:
        ok = True

        def to_dict(self):
            return {
                "ok": True,
                "video": str(video),
                "tts_engine": "espeak_ng",
                "duracao_s": 10.2,
                "notas": [],
            }

    monkeypatch.setattr(
        "backend.squads.offline_video_pipeline.offline_pipeline.produzir",
        lambda **kw: _Peca(),
    )

    resultado = produzir_peca_diaria(out_dir=str(tmp_path))
    assert resultado["ok"] is True
    assert resultado["approval_id"].startswith("apr_")

    item = approval_gate.get(resultado["approval_id"])
    assert item.kind == "publication"
    assert item.status == "pending", "produzir não é publicar"
    assert item.requested_by == "production:peca_diaria"
    assert item.metadata["video"] == str(video)
    assert item.metadata["test_id"] == "smk_1"


def test_peca_nao_produz_duas_vezes_o_mesmo_pedido(monkeypatch, tmp_path):
    """O turno seguinte encontra a anterior ainda pendente, não duplica."""
    monkeypatch.setattr(
        "backend.production.peca_diaria.demand_validator.list_tests",
        lambda status=None: [
            {"id": "smk_dup", "idea": "Guia de tesouraria", "niche": "lojas", "cta": "Peça"}
        ],
    )
    video = tmp_path / "peca.mp4"
    video.write_bytes(b"\x00" * 1024)

    class _Peca:
        ok = True

        def to_dict(self):
            return {"ok": True, "video": str(video), "tts_engine": "espeak_ng",
                    "duracao_s": 10.0, "notas": []}

    monkeypatch.setattr(
        "backend.squads.offline_video_pipeline.offline_pipeline.produzir",
        lambda **kw: _Peca(),
    )

    primeira = produzir_peca_diaria(out_dir=str(tmp_path))
    segunda = produzir_peca_diaria(out_dir=str(tmp_path))
    assert primeira["approval_id"] == segunda["approval_id"]


# ------------------------------------------------------------- o texto do APK
def test_resumo_para_apk_sem_jargao():
    texto = resumo_para_apk(
        {"titulo": "Guia", "approval_id": "apr_1", "tts_engine": "edge_tts", "duracao_s": 12.0}
    )
    assert "Guia" in texto and "aprovação" in texto
    assert "apr_1" not in texto, "o painel não mostra ids técnicos"


def test_resumo_para_apk_turno_desligado():
    assert "Sem produção" in resumo_para_apk({"skipped": True})


def test_resumo_para_apk_sem_peca_diz_o_motivo():
    assert "sem campanha" in resumo_para_apk({"motivo": "sem campanha validada"})


# ------------------------------------------------- o título tem de caber
def _desenho():
    """`ImageDraw`, ou skip: Pillow não está em requirements-deploy.txt.

    O job de qualidade corre sem Pillow de propósito (500 MB para uma imagem
    que quer ser leve). Sem isto o teste falhava lá por falta de um pacote —
    e um vermelho por falta de pacote ensina a ignorar o vermelho.
    """
    pytest.importorskip("PIL", reason="Pillow só existe no workflow do ciclo/APK")
    from PIL import Image, ImageDraw

    return ImageDraw.Draw(Image.new("RGB", (1080, 1920)))


def test_titulo_cabe_sempre_na_largura():
    desenho = _desenho()
    assert desenho is not None
    limite = int(1080 * 0.90)
    for texto in [
        "GUIA PRÁTICO DE TESOURARIA PARA PEQUENAS LOJAS DE MAPUTO E ARCHIVO",
        "M-PESA",
        "UM TÍTULO ABSURDAMENTE LONGO QUE NUNCA CABERIA NUMA TARJA DE VÍDEO VERTICAL",
    ]:
        fonte, ajustado = _ajustar_titulo(desenho, texto, limite, 1920)
        assert desenho.textlength(ajustado, font=fonte) <= limite, ajustado


def test_titulo_que_cabe_nao_e_alterado():
    desenho = _desenho()
    _fonte, texto = _ajustar_titulo(desenho, "M-PESA", int(1080 * 0.90), 1920)
    assert texto == "M-PESA"
