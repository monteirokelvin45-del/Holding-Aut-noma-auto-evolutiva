"""A agenda em .ics — o substituto do Google Calendar e do Notion.

O que estes testes protegem não é «o formato tem as linhas certas»: é que o
feed **não fica inválido em silêncio** por causa de um acento, de uma vírgula
num título ou de um UID que muda a cada pedido. Esses defeitos não dão erro em
parte nenhuma — o calendário do utilizador é que deixa de mostrar os eventos,
ou passa a mostrá-los duplicados, e ninguém liga o sintoma à causa.

O teste de autenticação é o mais importante: um URL de subscrição **não pode
enviar cabeçalhos**, por isso a rota aceita `?token=`. Se isso deixar de ser
validado, a agenda de quem tem o URL fica exposta sem ninguém notar.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from backend.cloud.agenda import (
    EventoAgenda,
    agenda_de_aprovacoes,
    agenda_do_ciclo,
    dobrar_linha,
    escapar_texto,
    montar_ics,
)


# --------------------------------------------------------------------- formato
def test_todas_as_linhas_terminam_em_crlf():
    """RFC 5545 §3.1: `\n` sozinho faz alguns clientes recusarem o ficheiro."""
    ics = montar_ics([agenda_do_ciclo(proximo_ciclo=datetime(2026, 1, 1, 9, tzinfo=UTC))])
    assert "\n" not in ics.replace("\r\n", "")
    assert ics.endswith("\r\n")


def test_nenhuma_linha_passa_de_75_octetos():
    titulo = "Aprovação de orçamento — esquadrão de infoprodutos " * 5
    ics = montar_ics(
        [EventoAgenda(uid="a@b", titulo=titulo, inicio=datetime(2026, 1, 1, tzinfo=UTC))]
    )
    for linha in ics.split("\r\n"):
        assert len(linha.encode("utf-8")) <= 75, linha


def test_dobragem_nao_parte_caracteres_acentuados():
    """Um corte a meio de um caracter UTF-8 dá um losango no telefone."""
    linha = "SUMMARY:" + "ç" * 120
    dobrada = dobrar_linha(linha)
    # Desdobrar segundo a RFC: CRLF + espaço é continuação.
    assert dobrada.replace("\r\n ", "") == linha
    for parte in dobrada.split("\r\n"):
        parte.encode("utf-8").decode("utf-8")  # não levanta


def test_escape_de_virgula_ponto_e_virgula_e_barra():
    assert escapar_texto("a,b") == "a\\,b"
    assert escapar_texto("a;b") == "a\\;b"
    assert escapar_texto("a\\b") == "a\\\\b"
    assert escapar_texto("a\nb") == "a\\nb"


def test_escape_nao_escapa_duas_vezes_a_barra():
    """Se a barra fosse escapada depois das vírgulas, ficava com barras a mais."""
    assert escapar_texto("a,b\\c") == "a\\,b\\\\c"


def test_feed_vazio_e_valido_e_nao_inventa_eventos():
    ics = montar_ics([])
    assert ics.startswith("BEGIN:VCALENDAR\r\n")
    assert "BEGIN:VEVENT" not in ics
    assert ics.rstrip().endswith("END:VCALENDAR")


def test_uid_estavel_entre_chamadas():
    """UID que muda a cada pedido duplica o evento em cada actualização."""
    a = agenda_do_ciclo(proximo_ciclo=datetime(2026, 5, 1, 10, tzinfo=UTC))
    b = agenda_do_ciclo(proximo_ciclo=datetime(2026, 5, 1, 10, tzinfo=UTC))
    assert a.uid == b.uid
    assert a.uid.endswith("@holding.autonoma")


def test_evento_sem_uid_e_recusado():
    with pytest.raises(ValueError):
        EventoAgenda(uid="  ", titulo="x", inicio=datetime.now(UTC))


def test_duracao_tem_de_ser_positiva():
    with pytest.raises(ValueError):
        EventoAgenda(uid="a@b", titulo="x", inicio=datetime.now(UTC), duracao_minutos=0)


# ------------------------------------------------------------ aprovações
def test_aprovacoes_criticas_vem_primeiro_e_nao_se_sobrepoem():
    aprovacoes = [
        {"id": "a1", "titulo": "Publicar post"},
        {"id": "a2", "titulo": "Gastar 40 USD", "critico": True},
    ]
    eventos = agenda_de_aprovacoes(
        aprovacoes, inicio_do_dia=datetime(2026, 3, 2, 9, tzinfo=UTC)
    )
    assert eventos[0].titulo.startswith("⚠")
    assert eventos[0].inicio.hour == 9
    # O segundo não começa antes de o primeiro acabar.
    assert eventos[1].inicio >= eventos[0].fim


def test_lista_vazia_de_aprovacoes_da_lista_vazia():
    assert agenda_de_aprovacoes([]) == []


# --------------------------------------------------------------- segurança
TOKEN = "token-de-agenda-123"


@pytest.fixture()
def com_token():
    """Token configurado, reposto no fim.

    `settings` é uma dataclass congelada: `monkeypatch.setattr` lança
    `FrozenInstanceError`. `object.__setattr__` contorna a protecção, por isso
    o restauro é explícito — o padrão já usado em
    `test_autenticacao_routers.py`. Sem ele, o token ficava posto para o resto
    da sessão e envenenava testes alheios.
    """
    from backend.config.settings import settings

    anterior = settings.api_access_token
    object.__setattr__(settings, "api_access_token", TOKEN)
    try:
        yield TOKEN
    finally:
        object.__setattr__(settings, "api_access_token", anterior)


def test_rota_exige_token_quando_configurado(com_token):
    """O URL de subscrição não pode ser público só porque é um .ics."""
    from backend.api import cloud_routes

    with pytest.raises(cloud_routes.HTTPException) as erro:
        cloud_routes.require_token_ou_na_query(x_automaton_token=None, token=None)
    assert erro.value.status_code == 401


def test_rota_aceita_token_no_url(com_token):
    """Clientes de calendário não enviam cabeçalhos: o token tem de ir no URL."""
    from backend.api import cloud_routes

    # Não levanta.
    cloud_routes.require_token_ou_na_query(x_automaton_token=None, token=com_token)


def test_rota_aceita_cabecalho_como_antes(com_token):
    from backend.api import cloud_routes

    cloud_routes.require_token_ou_na_query(x_automaton_token=com_token, token=None)


def test_token_errado_e_recusado_mesmo_no_url(com_token):
    from backend.api import cloud_routes

    with pytest.raises(cloud_routes.HTTPException):
        cloud_routes.require_token_ou_na_query(x_automaton_token=None, token="outro")


def test_sem_token_configurado_a_rota_abre(monkeypatch):
    """Sem `API_ACCESS_TOKEN` o produto corre aberto — é o comportamento
    documentado. A rota não pode inventar uma exigência que o resto não tem."""
    from backend.api import cloud_routes
    from backend.config.settings import settings

    anterior = settings.api_access_token
    object.__setattr__(settings, "api_access_token", "")
    try:
        cloud_routes.require_token_ou_na_query(x_automaton_token=None, token=None)
    finally:
        object.__setattr__(settings, "api_access_token", anterior)


# --------------------------------------------------------------- ponta a ponta
class _GovernancaFalsa:
    def to_dict(self):
        return {
            "pending_approvals": [
                {"id": "p1", "titulo": "Gastar 40 USD em anúncios", "critico": True},
                {"id": "p2", "titulo": "Publicar o guia", "critico": False},
            ]
        }


class _RuntimeFalso:
    governance = _GovernancaFalsa()


def _cliente():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api.cloud_routes import cloud_router

    app = FastAPI()
    app.include_router(cloud_router)
    app.state.runtime = _RuntimeFalso()
    return TestClient(app)


def test_endpoint_devolve_um_ics_com_as_aprovacoes(com_token):
    resposta = _cliente().get(f"/api/v1/cloud/agenda.ics?token={TOKEN}")
    assert resposta.status_code == 200
    assert resposta.headers["content-type"].startswith("text/calendar")
    assert "no-store" in resposta.headers["cache-control"]
    corpo = resposta.text
    assert corpo.startswith("BEGIN:VCALENDAR")
    # Duas aprovações + o próximo ciclo.
    assert corpo.count("BEGIN:VEVENT") == 3
    assert "Gastar 40 USD" in corpo.replace("\\,", ",")
    # O texto é dobrado; desdobrar antes de procurar.
    assert "⚠ Decidir" in corpo.replace("\r\n ", "")


def test_endpoint_sem_token_devolve_401(com_token):
    resposta = _cliente().get("/api/v1/cloud/agenda.ics")
    assert resposta.status_code == 401
