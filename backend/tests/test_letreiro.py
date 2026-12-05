"""O letreiro UDP: o backend anuncia-se, o telefone encontra-o.

O que estes testes defendem:
  * o token que decide pagamentos NUNCA vai no anúncio;
  * um letreiro que falha não impede o backend de servir;
  * o que se anuncia é alcançável (não 127.0.0.1 nem 0.0.0.0).
"""

from __future__ import annotations

import json
import socket

import pytest

from backend.core.letreiro import (
    PORTA,
    SERVICO,
    VERSAO,
    Letreiro,
    item_do_letreiro,
    ler_token_publico,
)


# ==========================================================================
# O datagrama
# ==========================================================================
def test_datagrama_tem_o_formato_esperado():
    dados = json.loads(item_do_letreiro("http://192.168.1.42:8000"))
    assert dados["v"] == VERSAO
    assert dados["servico"] == SERVICO
    assert dados["url"] == "http://192.168.1.42:8000"
    assert isinstance(dados["ts"], int)


def test_datagrama_e_uma_linha():
    """O APK lê datagramas; JSON multi-linha obrigaria a juntar pedaços."""
    cru = item_do_letreiro("http://x:1")
    assert b"\n" not in cru
    json.loads(cru)  # não rebenta


def test_token_de_escrita_nao_vai_no_anuncio(monkeypatch):
    """A regra mais importante deste módulo.

    Se o token de escrita fosse no broadcast, qualquer telefone na mesma
    Wi-Fi poderia aprovar pagamentos. O letreiro leva um token PÚBLICO
    separado, e vazio por omissão.
    """
    monkeypatch.delenv("LETREIRO_TOKEN_PUBLICO", raising=False)
    dados = json.loads(item_do_letreiro("http://192.168.1.42:8000"))
    assert dados["token_publico"] == ""


def test_token_publico_e_lido_de_variavel_propria(monkeypatch):
    monkeypatch.setenv("LETREIRO_TOKEN_PUBLICO", "publico-123")
    assert ler_token_publico() == "publico-123"
    dados = json.loads(item_do_letreiro("http://x:1", ler_token_publico()))
    assert dados["token_publico"] == "publico-123"


def test_api_access_token_nunca_aparece_no_letreiro(monkeypatch):
    """Mesmo que API_ACCESS_TOKEN exista, não pode ir no broadcast."""
    monkeypatch.setenv("API_ACCESS_TOKEN", "segredo-de-escrita")
    cru = item_do_letreiro("http://192.168.1.42:8000", ler_token_publico())
    assert b"segredo-de-escrita" not in cru


# ==========================================================================
# Emissão real
# ==========================================================================
def test_emite_e_alguem_ouve():
    """Emissão e recepção no mesmo anfitrião, com socket real."""
    recv = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    recv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        recv.bind(("", PORTA))
    except OSError:
        pytest.skip("porta do letreiro ocupada neste ambiente")
    recv.settimeout(10)

    letreiro = Letreiro(porta=PORTA, intervalo=0.5, obter_url=lambda: "http://10.1.2.3:8000")
    try:
        assert letreiro.iniciar() is True
        dados, _ = recv.recvfrom(4096)
        corpo = json.loads(dados)
        assert corpo["url"] == "http://10.1.2.3:8000"
    finally:
        letreiro.parar()
        recv.close()
    assert letreiro.estado()["activo"] is False


def test_parar_e_idempotente():
    letreiro = Letreiro(porta=PORTA + 1, intervalo=0.5)
    letreiro.iniciar()
    letreiro.parar()
    letreiro.parar()  # não pode rebentar
    assert letreiro.estado()["activo"] is False


def test_iniciar_duas_vezes_nao_cria_duas_threads():
    letreiro = Letreiro(porta=PORTA + 2, intervalo=0.5)
    try:
        assert letreiro.iniciar() is True
        assert letreiro.iniciar() is True
        assert letreiro.estado()["activo"] is True
    finally:
        letreiro.parar()


# ==========================================================================
# Broadcast derivado
# ==========================================================================
@pytest.mark.parametrize(
    "url,esperado",
    [
        ("http://192.168.1.42:8000", ["192.168.1.255"]),
        ("http://10.0.0.7:8000", ["10.0.0.255"]),
        ("http://127.0.0.1:8000", []),
        ("http://localhost:8000", []),
    ],
)
def test_broadcast_derivado(url, esperado):
    assert Letreiro._broadcasts_da_rede(url) == esperado


def test_broadcast_derivado_nao_rebenta_com_lixo():
    assert Letreiro._broadcasts_da_rede("") == []
    assert Letreiro._broadcasts_da_rede("nem-um-url") == []


# ==========================================================================
# Integração com a API
# ==========================================================================
def test_rota_letreiro_responde():
    from fastapi.testclient import TestClient

    from backend.main import app

    corpo = TestClient(app).get("/letreiro").json()
    assert "activo" in corpo
    assert texto_alcançavel(corpo.get("url_detectada") or "")


def texto_alcançavel(url: str) -> bool:
    """Um endereço anunciado tem de ser alcançável; loopback não é."""
    return "://" in url and "127.0.0.1" not in url and "0.0.0.0" not in url
