"""«Ninguém viu a página» não é «a oferta não presta».

O defeito que isto fixa, medido em produção
-------------------------------------------
Duas campanhas em `running` com 0/25 cliques. O prazo ia expirar e ambas
ficariam `expired` — nenhuma `passed`, logo nenhuma peça produzida, para
sempre. A causa a montante era pior: o `public_url` de cada campanha apontava
para `automaton-holding.github.io`, onde o Pages está desactivado (404). Zero
cliques era o único desfecho possível; culpar o produto por isso seria mentir.

A decisão: com zero cliques o resultado é `inconclusive`, desbloqueia
produção **com aviso escrito**, e o registo diz que a evidência é ausência de
dados. Não se inventa demanda; recusa-se a confundir duas coisas diferentes.
"""

from __future__ import annotations

import pytest

from backend.validation.demand_validator import SmokeTest, demand_validator


def _teste(**kwargs):
    base = dict(
        id="smk_teste",
        idea="Guia de tesouraria para lojas de Maputo",
        niche="lojas",
        squad_type="infoproduct",
        hypothesis="h",
        cta="Peça",
        price_anchor_usd=19.0,
        clicks=0,
        signups=0,
        min_clicks=25,
        min_conversion_rate=0.04,
        window_days=3,
        status="running",
        created_at="2026-01-01T00:00:00+00:00",
        deadline_at="2026-01-04T00:00:00+00:00",  # já passou
        page_path="/tmp/x.html",
        public_url="/validation/smk_teste/page",
    )
    base.update(kwargs)
    return SmokeTest.from_dict(base)


def test_zero_cliques_com_prazo_expirado_fica_inconclusivo(monkeypatch):
    teste = _teste()
    monkeypatch.setattr(demand_validator, "get", lambda tid: teste)

    resultado = demand_validator.evaluate("smk_teste")
    assert resultado["decision"] == "inconclusive"
    assert "não foi vista" in resultado["reason"]
    assert resultado["metrics"]["clicks"] == 0


def test_inconclusivo_desbloqueia_producao():
    """A decisão escrita sem efeito prático seria pior do que não existir."""
    from backend.core.runtime_bus import event_bus

    capturado = {}

    def _observar(evento):
        # `add_hook` recebe o evento já serializado; só interessam os deste tipo.
        if evento.get("type") == "smoke_test_decided":
            capturado.update(evento.get("payload") or {})

    teste = _teste(id="smk_2", deadline_at="2026-01-04T00:00:00+00:00")
    # `import ... as dv` daria a *instância*: `backend/validation/__init__.py`
    # exporta `demand_validator` (o singleton) com o mesmo nome do módulo, e
    # o `import ... as` resolve pelo atributo do pacote. Ir buscar o módulo
    # directamente evita essa armadilha.
    import sys

    modulo = sys.modules["backend.validation.demand_validator"]

    original = modulo.demand_validator.get
    modulo.demand_validator.get = lambda tid: teste  # type: ignore[assignment]
    event_bus.add_hook(_observar)
    try:
        modulo.demand_validator.evaluate("smk_2")
    finally:
        modulo.demand_validator.get = original  # type: ignore[assignment]
        event_bus._hooks.remove(_observar)  # type: ignore[attr-defined]

    assert capturado.get("production_unlocked") is True


def test_alguns_cliques_sem_meta_continua_a_reprovar(monkeypatch):
    """Quem viu e não quis não é o mesmo que quem nunca viu."""
    teste = _teste(clicks=40, signups=0)
    monkeypatch.setattr(demand_validator, "get", lambda tid: teste)

    resultado = demand_validator.evaluate("smk_teste")
    assert resultado["decision"] == "expired"
    assert "Prazo expirado sem meta" in resultado["reason"]


def test_a_pagina_publica_e_a_do_backend_e_nao_o_pages_desactivado():
    """O Pages devolve 404 neste repositório; o URL não pode apontar para lá."""
    teste = _teste()
    assert "github.io" not in teste.public_url
    assert teste.public_url.endswith("/page")


def test_peca_diaria_aceita_inconclusivo_e_diz_porque(monkeypatch):
    """Produz-se, mas a aprovação tem de mostrar a dúvida."""
    from backend.production import peca_diaria

    monkeypatch.setattr(
        peca_diaria.demand_validator, "list_tests",
        lambda status=None: (
            [] if status == "passed"
            else [{"id": "smk_x", "idea": "Guia de tesouraria", "niche": "lojas", "cta": "Peça"}]
        ),
    )

    class _Peca:
        ok = True

        def to_dict(self):
            return {"ok": True, "video": "/tmp/v.mp4", "tts_engine": "espeak_ng",
                    "duracao_s": 10.0, "notas": []}

    monkeypatch.setattr(
        "backend.squads.offline_video_pipeline.offline_pipeline.produzir",
        lambda **kw: _Peca(),
    )
    criadas = []
    monkeypatch.setattr(
        peca_diaria.approval_gate, "request",
        lambda **kw: criadas.append(kw) or "apr_x",
    )

    resultado = peca_diaria.produzir_peca_diaria(out_dir="/tmp/peca_inc")
    assert resultado["ok"] is True
    assert "sem cliques" in resultado["evidencia"]
    assert "sem cliques" in criadas[0]["reason"]
    assert criadas[0]["metadata"]["evidencia"] == resultado["evidencia"]
