"""O vigia das AIs: distingue «vivo» de «não rebentou».

A tentação, ao testar isto, é simular um provedor que responde e declarar
vitória. Não chega. O que este módulo tem de provar é que **não se deixa
enganar** — porque o defeito que ele previne é precisamente um provedor a
devolver HTTP 200 com lixo, ou o motor local a fazer-se passar por modelo.

Os três casos que interessam:

1. um provedor que responde de facto        -> ``vivo``
2. um provedor que devolve lixo com 200     -> ``morto``
3. um provedor que não responde de todo     -> ``morto``

E, no fim, o veredicto agregado: sem nenhum vivo, o relatório tem de dizer
``sem_llm`` e explicar que o texto é heurística.
"""

from __future__ import annotations

from typing import Any, Dict

import pytest

from backend.core import llm_vigia
from backend.core.llm_router import LLMResponse, TokenUsage


def _resposta(texto: str, *, is_llm: bool = True, provider: str = "llm7") -> LLMResponse:
    return LLMResponse(
        text=texto,
        provider=provider,
        model="modelo-de-teste",
        usage=TokenUsage(prompt_tokens=8, completion_tokens=2, total_tokens=10),
        is_llm=is_llm,
    )


class _RouterFalso:
    """Router mínimo: devolve o que o teste mandar, ou levanta."""

    def __init__(self, comportamento: Dict[str, Any]) -> None:
        self._comportamento = comportamento
        self.chamadas: list[str] = []

    def _call_sem_chave(self, request, prompt, system, provider):  # noqa: ANN001
        self.chamadas.append(provider)
        acao = self._comportamento.get(provider)
        if isinstance(acao, Exception):
            raise acao
        if callable(acao):
            return acao()
        return acao


@pytest.fixture()
def instalar_router(monkeypatch):
    """Substitui o LLMRouter usado pelo vigia por um falso."""

    def _instalar(comportamento: Dict[str, Any]) -> _RouterFalso:
        falso = _RouterFalso(comportamento)

        class _Fabrica:
            def __call__(self):
                return falso

        # ``sondar_provedores`` faz ``from backend.core.llm_router import LLMRouter``
        # dentro da função; substituir o atributo no módulo é o que pega.
        monkeypatch.setattr("backend.core.llm_router.LLMRouter", _Fabrica())
        return falso

    return _instalar


def test_provedor_que_responde_fica_vivo(instalar_router):
    instalar_router({"llm7": _resposta("VIVO")})
    relatorio = llm_vigia.sondar_provedores(["llm7"])

    assert relatorio.veredicto == "llm_vivo"
    (sonda,) = relatorio.sondas
    assert sonda.estado == "vivo"
    assert sonda.vivo is True


def test_provedor_que_devolve_lixo_com_200_fica_morto(instalar_router):
    """O caso que já enganou este projecto.

    ``models.github.ai`` devolvia ``200 text/plain "OK"`` para um modelo
    inexistente e para um caminho que não existe. Um vigia que só olhasse para
    o código HTTP chamaria «vivo» a um endpoint que devolve a mesma coisa a
    tudo.
    """
    instalar_router({"llm7": _resposta("<html><body>Erro 200</body></html>")})
    relatorio = llm_vigia.sondar_provedores(["llm7"])

    assert relatorio.veredicto == "sem_llm"
    assert relatorio.sondas[0].estado == "morto"


def test_resposta_vazia_fica_morta(instalar_router):
    instalar_router({"llm7": _resposta("")})
    relatorio = llm_vigia.sondar_provedores(["llm7"])
    assert relatorio.sondas[0].estado == "morto"


def test_resposta_que_nao_e_de_um_modelo_fica_morta(instalar_router):
    """``is_llm=False`` é o motor heurístico — não conta como LLM vivo."""
    instalar_router({"llm7": _resposta("VIVO", is_llm=False)})
    relatorio = llm_vigia.sondar_provedores(["llm7"])
    assert relatorio.sondas[0].estado == "morto"


def test_provedor_que_levanta_fica_morto_sem_derrubar_a_sonda(instalar_router):
    instalar_router(
        {
            "llm7": RuntimeError("TLS cortado no ClientHello"),
            "pollinations": _resposta("VIVO"),
        }
    )
    relatorio = llm_vigia.sondar_provedores(["llm7", "pollinations"])

    por_nome = {s.nome: s for s in relatorio.sondas}
    assert por_nome["llm7"].estado == "morto"
    assert "TLS cortado" in por_nome["llm7"].erro
    assert por_nome["pollinations"].estado == "vivo"
    # Um provedor em baixo não impede de sondar o seguinte.
    assert relatorio.veredicto == "llm_vivo"


def test_sem_nenhum_vivo_o_relatorio_diz_sem_llm_e_explica(instalar_router):
    instalar_router(
        {
            "llm7": RuntimeError("sem rede"),
            "pollinations": RuntimeError("sem rede"),
        }
    )
    relatorio = llm_vigia.sondar_provedores(["llm7", "pollinations"])

    assert relatorio.veredicto == "sem_llm"
    # A nota tem de dizer ao dono o que está a ler. Um veredicto sem
    # consequência prática não serve de nada.
    assert "heurística" in relatorio.nota.lower()


def test_o_relatorio_e_serializavel_e_tem_os_campos_do_contrato(instalar_router):
    instalar_router({"llm7": _resposta("VIVO")})
    dados = llm_vigia.sondar_provedores(["llm7"]).to_dict()

    assert set(dados) == {"quando", "veredicto", "nota", "sondas"}
    sonda = dados["sondas"][0]
    assert set(sonda) == {"nome", "estado", "latencia_ms", "resposta", "erro"}


def test_historico_acrescenta_e_respeita_o_limite(tmp_path, instalar_router):
    instalar_router({"llm7": _resposta("VIVO")})
    caminho = tmp_path / "state" / "ia" / "historico.json"

    for _ in range(3):
        llm_vigia.gravar_historico(
            llm_vigia.sondar_provedores(["llm7"]), caminho, limite=2
        )

    historico = llm_vigia.carregar_historico(caminho)
    assert len(historico) == 2, "o limite não foi respeitado"


def test_historico_corrompido_nao_derruba_nada(tmp_path):
    caminho = tmp_path / "historico.json"
    caminho.write_text("{isto não é json", encoding="utf-8")
    assert llm_vigia.carregar_historico(caminho) == []


# ------------------------------------------------------------- o endpoint
def test_endpoint_sem_sonda_admite_que_nunca_sondou():
    """O contrato que interessa: não inventar um «pronto».

    Antes desta rota, o ``/system/status`` mostrava cinco provedores em
    «pronto» sem que nenhum tivesse sido testado. Dizer «nao_sondado» é menos
    confortável e mais verdadeiro.
    """
    from fastapi.testclient import TestClient

    import backend.main as m

    m._ultimo_relatorio_ia = None
    with TestClient(m.app) as c:
        r = c.get("/ia/vigia")
        assert r.status_code == 200
        dados = r.json()

    assert dados["veredicto"] == "nao_sondado"
    assert dados["quando"] is None
    assert dados["sondas"] == []
    assert "sondar=true" in dados["nota"]


def test_endpoint_com_sonda_usa_o_relatorio_e_guarda_em_memoria(monkeypatch):
    """Com ``?sondar=true`` sonda e lembra-se do resultado."""
    from fastapi.testclient import TestClient

    from backend.core.llm_vigia import RelatorioIA, SondaProvedor

    import backend.main as m

    falso = RelatorioIA(
        quando="2026-01-01T00:00:00+00:00",
        veredicto="llm_vivo",
        sondas=[SondaProvedor(nome="llm7", estado="vivo", latencia_ms=120.0)],
        nota="teste",
    )
    monkeypatch.setattr("backend.core.llm_vigia.sondar_provedores", lambda **_: falso)

    m._ultimo_relatorio_ia = None
    with TestClient(m.app) as c:
        primeira = c.get("/ia/vigia?sondar=true").json()
        segunda = c.get("/ia/vigia").json()

    assert primeira["veredicto"] == "llm_vivo"
    assert primeira["fonte"] == "sonda_agora"
    # A segunda chamada não volta a tocar na rede: usa o que já sabe.
    assert segunda["fonte"] == "memoria_do_processo"
    assert segunda["veredicto"] == "llm_vivo"
