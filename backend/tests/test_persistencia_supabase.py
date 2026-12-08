"""Testes da persistência durável (Fase 2): PostgREST, cofre cloud, migração.

Sem rede e sem Postgres: o ``httpx.MockTransport`` faz de Supabase e um
``CofreFalso`` faz de espelho onde o teste quer ver a interacção, não o SQL.

O que se prova aqui — e o que não se prova:

* prova-se que o pedido HTTP tem a forma que o PostgREST exige (``apikey``,
  ``Authorization``, ``Prefer: resolution=merge-duplicates``, ``on_conflict``);
* prova-se que a chave nunca aparece em mensagens de erro;
* prova-se que o cofre local continua a funcionar sem cloud (os 740 testes
  anteriores são a prova viva) e que **restaura** do Postgres quando o disco
  está vazio — o cenário exacto do host gratuito a acordar;
* prova-se o SQL que a migração aplicaria, com aspas escapadas;
* **não** se prova a execução contra o Postgres real: não há servidor aqui.
  Isso é o smoke da Fase 2, no GitHub Actions, quando houver secrets.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import pytest

from backend.core.vault_store import LEDGER, VaultStore, default_ledger
from backend.persistence import migracao
from backend.persistence.cofre_cloud import CofreCloud
from backend.persistence.supabase_rest import ErroSupabase, SupabaseRest

CHAVE = "chave-de-teste-nao-e-real"


class SupabaseFalso:
    """Servidor PostgREST mínimo: grava pedidos, responde o que se programar."""

    def __init__(self) -> None:
        self.pedidos: List[Dict[str, Any]] = []
        self.respostas: List[Any] = []

    def programar(self, *respostas: Any) -> None:
        self.respostas.extend(respostas)

    def handler(self, request: httpx.Request) -> httpx.Response:
        corpo = json.loads(request.content) if request.content else None
        self.pedidos.append(
            {
                "metodo": request.method,
                "url": str(request.url),
                "params": dict(request.url.params),
                "headers": dict(request.headers),
                "corpo": corpo,
            }
        )
        if not self.respostas:
            return httpx.Response(200, json=[], request=request)
        resposta = self.respostas.pop(0)
        if isinstance(resposta, Exception):
            raise resposta
        if isinstance(resposta, httpx.Response):
            resposta.request = request
            return resposta
        return httpx.Response(200, json=resposta, request=request)

    def cliente(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def rest_falso(servidor: SupabaseFalso, *, chave: str = CHAVE) -> SupabaseRest:
    return SupabaseRest("https://xyzcompany.supabase.co", chave, client=servidor.cliente())


# ------------------------------------------------------------------ REST
def test_upsert_envia_cabecalhos_e_conflito() -> None:
    servidor = SupabaseFalso()
    servidor.programar([{"nome": "ledger.json"}])
    rest = rest_falso(servidor)

    linhas = rest.upsert("cofre_documentos", {"nome": "ledger.json"}, on_conflict=("nome",))

    pedido = servidor.pedidos[0]
    assert pedido["metodo"] == "POST"
    assert pedido["url"].split("?")[0] == (
        "https://xyzcompany.supabase.co/rest/v1/cofre_documentos"
    )
    assert pedido["params"]["on_conflict"] == "nome"
    assert pedido["headers"]["apikey"] == CHAVE
    assert pedido["headers"]["authorization"] == f"Bearer {CHAVE}"
    assert "merge-duplicates" in pedido["headers"]["prefer"]
    assert pedido["corpo"] == [{"nome": "ledger.json"}]
    assert linhas == [{"nome": "ledger.json"}]


def test_selecionar_usa_filtro_e_limite() -> None:
    servidor = SupabaseFalso()
    servidor.programar([{"nome": "ledger.json", "conteudo": {}}])
    rest = rest_falso(servidor)

    linhas = rest.selecionar("cofre_documentos", filtros={"nome": "eq.ledger.json"}, limite=1)

    params = servidor.pedidos[0]["params"]
    assert params["select"] == "*"
    assert params["nome"] == "eq.ledger.json"
    assert params["limit"] == "1"
    assert len(linhas) == 1


def test_erro_http_nao_expoe_a_chave() -> None:
    servidor = SupabaseFalso()
    servidor.programar(
        httpx.Response(401, text="invalid api key", request=httpx.Request("GET", "https://x"))
    )
    rest = rest_falso(servidor)

    with pytest.raises(ErroSupabase) as exc:
        rest.selecionar("cofre_documentos")

    assert exc.value.status == 401
    assert CHAVE not in str(exc.value)
    assert "invalid api key" in str(exc.value)


def test_rede_em_falha_vira_erro_supabase() -> None:
    servidor = SupabaseFalso()
    servidor.programar(httpx.ConnectError("sem rede"))
    rest = rest_falso(servidor)

    with pytest.raises(ErroSupabase) as exc:
        rest.selecionar("cofre_documentos")

    assert CHAVE not in str(exc.value)


def test_sem_configuracao_nao_faz_pedido() -> None:
    servidor = SupabaseFalso()
    rest = SupabaseRest("", "", client=servidor.cliente())

    assert rest.configurado is False
    with pytest.raises(ErroSupabase):
        rest.selecionar("cofre_documentos")
    assert servidor.pedidos == []


def test_atualizar_sem_filtro_e_recusado() -> None:
    servidor = SupabaseFalso()
    rest = rest_falso(servidor)

    with pytest.raises(ErroSupabase):
        rest.atualizar("cofre_documentos", filtros={}, valores={"versao": 2})
    assert servidor.pedidos == []


def test_tabela_com_barra_e_recusada() -> None:
    """Um nome de tabela com '/' reescreveria o caminho da URL."""
    servidor = SupabaseFalso()
    rest = rest_falso(servidor)

    with pytest.raises(ErroSupabase):
        rest.selecionar("cofre/../auth/users")
    assert servidor.pedidos == []


# --------------------------------------------------------------- cofre cloud
def test_cofre_espelha_e_conta() -> None:
    servidor = SupabaseFalso()
    servidor.programar([{"nome": LEDGER}])
    cloud = CofreCloud(rest_falso(servidor))

    assert cloud.ativo is True
    assert cloud.espelhar(LEDGER, default_ledger()) is True
    assert cloud.estado()["espelhados"] == 1
    assert servidor.pedidos[0]["corpo"][0]["nome"] == LEDGER


def test_cofre_falha_fica_visivel_sem_derrubar() -> None:
    servidor = SupabaseFalso()
    servidor.programar(httpx.Response(500, text="boom", request=httpx.Request("POST", "https://x")))
    cloud = CofreCloud(rest_falso(servidor))

    assert cloud.espelhar(LEDGER, default_ledger()) is False
    estado = cloud.estado()
    assert estado["falhas"] == 1
    assert "500" in (estado["ultimo_erro"] or "")
    assert CHAVE not in json.dumps(estado)


def test_cofre_restaura_documento() -> None:
    servidor = SupabaseFalso()
    servidor.programar([{"nome": LEDGER, "conteudo": {"gross_revenue_usd": 10.0}}])
    cloud = CofreCloud(rest_falso(servidor))

    dados = cloud.restaurar(LEDGER)

    assert dados == {"gross_revenue_usd": 10.0}
    assert cloud.estado()["restaurados"] == 1


def test_cofre_restaurar_inexistente_devolve_none() -> None:
    servidor = SupabaseFalso()
    servidor.programar([])
    cloud = CofreCloud(rest_falso(servidor))

    assert cloud.restaurar(LEDGER) is None


def test_cofre_inactivo_nao_faz_pedidos() -> None:
    servidor = SupabaseFalso()
    cloud = CofreCloud(rest_falso(servidor), enabled=False)

    assert cloud.ativo is False
    assert cloud.espelhar(LEDGER, default_ledger()) is False
    assert cloud.restaurar(LEDGER) is None
    assert servidor.pedidos == []


def test_cofre_sem_chave_nao_esta_ativo() -> None:
    servidor = SupabaseFalso()
    cloud = CofreCloud(SupabaseRest("https://x.supabase.co", "", client=servidor.cliente()))

    assert cloud.ativo is False
    assert servidor.pedidos == []


# ------------------------------------------------------------------ vault
class CofreFalso:
    """Espelho em memória para testar a integração com o cofre local."""

    def __init__(self, *, ativo: bool = True, falhar: bool = False) -> None:
        self.ativo = ativo
        self.falhar = falhar
        self.documentos: Dict[str, Dict[str, Any]] = {}
        self.espelhados: List[str] = []

    def espelhar(self, nome: str, dados: Dict[str, Any]) -> bool:
        if self.falhar:
            raise RuntimeError("cloud em baixo")
        self.documentos[nome] = dados
        self.espelhados.append(nome)
        return True

    def restaurar(self, nome: str) -> Optional[Dict[str, Any]]:
        return self.documentos.get(nome)

    def estado(self) -> Dict[str, Any]:
        return {"ativo": self.ativo, "espelhados": len(self.espelhados)}


def test_escrita_do_cofre_espelha_no_cloud(tmp_path: Path) -> None:
    cloud = CofreFalso()
    cofre = VaultStore(tmp_path, cloud=cloud)

    cofre.write(LEDGER, default_ledger())

    assert cloud.espelhados == [LEDGER]
    assert cloud.documentos[LEDGER]["gross_revenue_usd"] == 0.0


def test_falha_do_cloud_nao_parte_a_escrita(tmp_path: Path) -> None:
    cloud = CofreFalso(falhar=True)
    cofre = VaultStore(tmp_path, cloud=cloud)

    gravado = cofre.write(LEDGER, default_ledger())

    assert gravado["schema_version"] == 1
    assert (tmp_path / LEDGER).is_file()


def test_cofre_vazio_restaura_do_cloud(tmp_path: Path) -> None:
    """O cenário do host gratuito: disco limpo, Postgres com a contabilidade."""
    cloud = CofreFalso()
    cloud.documentos[LEDGER] = {**default_ledger(), "gross_revenue_usd": 250.0}
    cofre = VaultStore(tmp_path / "novo", cloud=cloud)

    dados = cofre.read(LEDGER)

    assert dados["gross_revenue_usd"] == 250.0
    # E ficou em cache local para as próximas leituras serem baratas.
    assert (tmp_path / "novo" / LEDGER).is_file()


def test_cofre_sem_cloud_usa_esquema_por_omissao(tmp_path: Path) -> None:
    cofre = VaultStore(tmp_path, cloud=CofreFalso(ativo=False))

    dados = cofre.read(LEDGER)

    assert dados["gross_revenue_usd"] == 0.0
    assert dados["phase"] == 1


def test_health_inclui_estado_do_cloud(tmp_path: Path) -> None:
    cofre = VaultStore(tmp_path, cloud=CofreFalso())

    health = cofre.health()

    assert health["cloud"]["ativo"] is True
    assert "root" in health and "files" in health


# --------------------------------------------------------------- migração
def test_documentos_locais_com_seed(tmp_path: Path) -> None:
    documentos, avisos = migracao.documentos_locais(tmp_path, seed=True)

    assert set(documentos) == {
        LEDGER,
        "pending_approvals.json",
        "post_mortem_memory.json",
        "squad_metrics.json",
    }
    assert any("semente" in aviso for aviso in avisos)
    assert documentos[LEDGER]["phase"] == 1


def test_documentos_locais_sem_seed_ignora_ausentes(tmp_path: Path) -> None:
    documentos, avisos = migracao.documentos_locais(tmp_path, seed=False)

    assert documentos == {}
    assert len(avisos) == 4


def test_documentos_locais_le_do_disco(tmp_path: Path) -> None:
    (tmp_path / LEDGER).write_text(json.dumps({"phase": 3, "schema_version": 1}))

    documentos, _ = migracao.documentos_locais(tmp_path)

    assert documentos[LEDGER]["phase"] == 3


def test_documentos_locais_avisa_de_json_corrompido(tmp_path: Path) -> None:
    (tmp_path / LEDGER).write_text("{isto não é json")

    documentos, avisos = migracao.documentos_locais(tmp_path)

    assert documentos[LEDGER]["phase"] == 1  # esquema por omissão
    assert any("ilegível" in aviso for aviso in avisos)


def test_sql_escapa_aspas() -> None:
    sql = migracao.sql_upsert_documentos({LEDGER: {"nota": "o Presidente disse 'sim'"}})

    assert "disse ''sim''" in sql
    assert "on conflict (nome) do update" in sql
    assert sql.startswith("-- Gerado por scripts/migrar_cofre.py")


def test_sql_brain_calls() -> None:
    sql = migracao.sql_upsert_brain_calls(
        [
            {
                "ts": "2026-12-08T10:00:00+00:00",
                "provider": "ovhcloud",
                "task": "fast",
                "latency_ms": 812,
                "tokens": 40,
                "outcome": "success",
                "detail": "",
            }
        ]
    )

    assert "insert into public.brain_calls" in sql
    assert "'ovhcloud'" in sql
    assert "812" in sql and "40" in sql


def test_ler_brain_calls_ignora_linhas_mas(tmp_path: Path) -> None:
    caminho = tmp_path / "brain_calls.jsonl"
    caminho.write_text(
        '{"provider": "ovhcloud", "outcome": "success"}\n'
        "isto não é json\n"
        "\n"
        '{"provider": "groq", "outcome": "failure"}\n'
    )

    registos = migracao.ler_brain_calls(caminho)

    assert [r["provider"] for r in registos] == ["ovhcloud", "groq"]


def test_aplicar_envia_tudo_e_reporta() -> None:
    servidor = SupabaseFalso()
    servidor.programar([{"nome": LEDGER}])
    cloud = CofreCloud(rest_falso(servidor))

    relatorio = migracao.aplicar({LEDGER: default_ledger()}, cloud=cloud)

    assert relatorio["aplicado"] is True
    assert relatorio["enviados"] == [LEDGER]
    assert relatorio["falhas"] == []


def test_aplicar_falha_parcial_e_diz_qual() -> None:
    servidor = SupabaseFalso()
    servidor.programar(
        [{"nome": LEDGER}],
        httpx.Response(409, text="conflito", request=httpx.Request("POST", "https://x")),
    )
    cloud = CofreCloud(rest_falso(servidor))

    relatorio = migracao.aplicar(
        {LEDGER: default_ledger(), "pending_approvals.json": {"items": []}},
        cloud=cloud,
    )

    assert relatorio["aplicado"] is False
    assert relatorio["enviados"] == [LEDGER]
    assert relatorio["falhas"][0]["nome"] == "pending_approvals.json"


def test_aplicar_sem_cloud_nao_finge_sucesso() -> None:
    cloud = CofreCloud(SupabaseRest("", ""))

    relatorio = migracao.aplicar({LEDGER: default_ledger()}, cloud=cloud)

    assert relatorio["aplicado"] is False
    assert "inactivo" in relatorio["motivo"]


# ------------------------------------------------------------------ health
def test_health_da_api_mostra_persistencia() -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from backend.main import app

    resposta = TestClient(app).get("/health")

    assert resposta.status_code == 200
    vault = resposta.json()["vault"]
    assert "cloud" in vault
    # Sem SUPABASE_URL no ambiente de teste, o espelho está desligado — e diz.
    assert vault["cloud"]["ativo"] is False
