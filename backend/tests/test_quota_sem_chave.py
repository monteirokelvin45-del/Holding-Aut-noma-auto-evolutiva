"""O único modelo real que a holding tem não pode ser abandonado após 1 chamada.

Medido no servidor publicado (`docs/mina_de_ouro.md`):

    POST /llm/chat «Qual é a moeda de Moçambique?»
    → provider=pollinations   is_llm=true    475 ms   ← 1.ª chamada
    → provider=local          is_llm=false    0 ms     ← 2.ª chamada, segundos depois

A pollinations responde 3/3 às perguntas de controlo. É o único provedor que
prova ser um modelo. E a segunda pergunta cai em heurística.

## A causa

`headroom()` devolve a fracção consumida do limite mais apertado, e
`llm_failover_threshold` (0,85) faz saltar o provedor nessa fracção. A
pollinations tem `rpm_limit=1`.

     1 pedido feito  →  requests_last_minute = 1
     headroom        =  1 / 1 = 1,00
     1,00 >= 0,85    →  `pollinations:skip(quota_100%)`

Ou seja: **usar o provedor uma vez faz o router concluir que ele está esgotado.**

## Porque é que o failover preventivo está errado aqui

O limiar existe para reservar quota de um provedor com chave para as tarefas
críticas — se a Groq permite 30 pedidos/minuto e já gastei 26, vale a pena
guardar os 4 restantes. Isso é uma decisão sobre *um recurso escasso com
alternativa paga*.

Um provedor sem chave com 1 pedido/minuto não é isso. Não há quota a reservar:
há uma janela de tempo a esperar. Saltar para o heurístico não «guarda» nada —
perde a única resposta real disponível e devolve texto inventado. O limitador
já sabe quanto falta (`60 - (now - window[0])`); o roteador é que não pergunta.
"""

from __future__ import annotations

import pytest

from backend.core.llm_router import LLMRouter, RateLimiter


def test_um_provedor_sem_chave_recusa_quando_a_janela_esta_cheia():
    """`can_call` já sabe dizer quando é que volta a poder. Isso não muda."""
    limiter = RateLimiter()
    limiter.record("pollinations", tokens=10)

    permitido, motivo = limiter.can_call(
        "pollinations",
        rpm_limit=1, rpd_limit=0, tpd_limit=0, estimated_tokens=50,
    )

    assert permitido is False
    assert "aguardar" in motivo.lower(), motivo


def test_o_pedido_que_cabe_na_janela_nao_e_recusado(monkeypatch):
    """O caso real do defeito: a chamada foi FEITA e o router desiste.

    Aqui a janela está vazia (ainda não se chamou nada), portanto `can_call`
    diz que sim. O problema é o passo seguinte — o `headroom` — e é isso que o
    teste a seguir isola.
    """
    limiter = RateLimiter()

    permitido, motivo = limiter.can_call(
        "pollinations",
        rpm_limit=1, rpd_limit=0, tpd_limit=0, estimated_tokens=50,
    )

    assert permitido is True, motivo


def test_headroom_da_pollinations_chega_a_100_por_cento_com_uma_chamada():
    """Prova aritmética da causa, sem rede e sem depender do router inteiro.

    Não é uma opinião sobre o desenho: é o que `headroom` devolve. Com
    `rpm_limit=1`, uma única chamada dá 1,00, e 1,00 passa o limiar de 0,85.
    """
    limiter = RateLimiter()
    limiter.record("pollinations", tokens=10)

    usado = limiter.headroom(
        "pollinations", rpm_limit=1, rpd_limit=0, tpd_limit=0,
    )

    assert usado == pytest.approx(1.0)
    assert usado >= 0.85, "o limiar de failover preventivo é 0,85"

def test_duas_chamadas_seguidas_usam_as_duas_o_modelo_real(monkeypatch):
    """O comportamento que o utilizador vê: duas perguntas, duas respostas reais.

    Este é o teste que importa. Os de cima provam a aritmética; este prova que
    o router, com a correcção, chama o modelo real duas vezes seguidas em vez
    de cair em heurística à segunda.

    Duplo no `_call_sem_chave` — sem rede, sem depender da pollinations estar
    viva, sem gastar o limite de 1/min de ninguém.
    """
    from backend.core.llm_router import LLMRequest, LLMResponse, TokenUsage

    router = LLMRouter()
    chamadas: list[str] = []

    def _fake_sem_chave(self, request, prompt, system, provider):
        chamadas.append(provider)
        return LLMResponse(
            text=f"resposta real {len(chamadas)}",
            provider=provider,
            model="openai",
            usage=TokenUsage(prompt_tokens=10, completion_tokens=5, total_tokens=15),
            cost_usd=0.0,
            latency_ms=10,
            is_llm=True,
        )

    monkeypatch.setattr(LLMRouter, "_call_sem_chave", _fake_sem_chave)
    # Só o provedor sem chave na cadeia: se ele for saltado, o teste vê
    # `provider=local` e falha — que é exactamente o sintoma a apanhar.
    # `settings` é um dataclass congelado: `monkeypatch.setattr` não serve.
    # Guarda-se o valor antigo para repor no fim (o `monkeypatch` não consegue
    # fazer undo de um `object.__setattr__`).
    from backend.core.llm_router import settings as cfg

    ordem_antiga = cfg.llm_provider_order
    ativo_antigo = cfg.llm_sem_chave_ativo
    object.__setattr__(cfg, "llm_provider_order", ["pollinations"])
    object.__setattr__(cfg, "llm_sem_chave_ativo", True)

    # O router vai ESPERAR a janela de 60 s. Nos testes isso não pode custar
    # 60 s reais: substitui-se `time.sleep` por um registo. O que se mede aqui
    # é a decisão («esperou, em vez de desistir»), não o relógio do sistema.
    dormido: list[float] = []
    # O relógio do limitador é `time.monotonic`. Para a janela de 60 s abrir
    # sem 60 s reais, avança-se o monotonic pelo tempo «dormido» — é o que o
    # tempo faria. Sem isto, a re-verificação é honesta e diz «a janela não
    # abriu», e o teste falha a pedir o impossível.
    agora = [1000.0]

    def _sleep(s: float) -> None:
        dormido.append(s)
        agora[0] += s

    monkeypatch.setattr("backend.core.llm_router.time.sleep", _sleep)
    monkeypatch.setattr(
        "backend.core.llm_router.time.monotonic", lambda: agora[0]
    )
    try:
        primeira = router.complete(LLMRequest(prompt="pergunta um"))
        segunda = router.complete(LLMRequest(prompt="pergunta dois"))
    finally:
        object.__setattr__(cfg, "llm_provider_order", ordem_antiga)
        object.__setattr__(cfg, "llm_sem_chave_ativo", ativo_antigo)

    # A espera foi PEDIDA (a decisão que o defeito impedia), e num valor real.
    assert dormido, "o router não esperou pela janela — caiu em heurística"
    assert 59 <= dormido[0] <= 61, f"espera inesperada: {dormido[0]}"

    assert primeira.provider == "pollinations"
    assert segunda.provider == "pollinations", (
        f"a segunda chamada caiu em {segunda.provider!r} — "
        f"cadeia: {segunda.fallback_chain}"
    )
    assert segunda.is_llm is True, "heurística não é resposta de modelo"
    assert chamadas == ["pollinations", "pollinations"]
