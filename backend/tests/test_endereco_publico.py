"""O servidor diz onde está — e não diz mais do que isso.

O caso que motivou isto: o Presidente recebeu um URL trycloudflare, escreveu-o
no APK, e o túnel morreu uma hora depois. A app mostrou «não encontro» e ele
ficou sem nada. O endereço não pode ser uma coisa que alguém copia à mão.
"""

from __future__ import annotations

import pytest

from backend.core.endereco_publico import (
    EnderecoPublico,
    escolher_origem,
    ip_e_privado,
)


@pytest.mark.parametrize(
    "ip,privado",
    [
        ("10.0.0.5", True),
        ("10.255.255.254", True),
        ("192.168.1.42", True),
        ("172.16.0.1", True),
        ("172.31.255.1", True),
        # O caso que quase todos erram: 172.32 já é público.
        ("172.32.0.1", False),
        ("169.254.0.21", True),  # interface sem DHCP
        ("127.0.0.1", True),
        ("8.8.8.8", False),
        ("", True),
    ],
)
def test_privateza(ip, privado):
    assert ip_e_privado(ip) is privado


def test_prefere_https_publico_ao_ip_de_casa():
    """Um telemóvel em 4G não alcança 192.168.x.x. Publicar o IP de LAN
    quando existe um túnel seria publicar o endereço errado."""
    escolhido = escolher_origem(
        {
            "192.168.1.5": "http://192.168.1.5:8000",
            "abc.trycloudflare.com": "https://abc.trycloudflare.com",
        }
    )
    assert escolhido == "https://abc.trycloudflare.com"


def test_sem_https_e_sem_ip_publico_nao_publica_nada():
    assert escolher_origem({"192.168.1.5": "http://192.168.1.5:8000"}) is None


def test_define_e_le():
    e = EnderecoPublico()
    e.definir("https://x.trycloudflare.com/", origem="teste")
    assert e.url() == "https://x.trycloudflare.com"
    estado = e.estado()
    assert estado["origem"] == "teste"
    assert "não é secreto" in estado["nota"]


def test_publicar_sem_configuracao_nao_lanca():
    """Um Gist mal configurado não pode impedir o backend de servir."""
    e = EnderecoPublico()
    e.definir("https://x.trycloudflare.com")
    assert e.publicar_no_gist("", "") is False
    assert e.estado()["erro"] == "gist_nao_configurado"


def test_publicar_sem_endereco_nao_lanca():
    e = EnderecoPublico()
    assert e.publicar_no_gist("abc123", "token") is False
    assert e.estado()["erro"] == "sem_endereco_para_publicar"


def test_rota_endereco_e_health_concordam(monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("LETREIRO_URL", "https://concordam.trycloudflare.com")
    import importlib

    import backend.main as m

    importlib.reload(m)
    with TestClient(m.app) as c:
        a = c.get("/endereco").json()
        b = c.get("/health").json()
    assert a["url"] == b["url"] == "https://concordam.trycloudflare.com"


def test_health_nunca_traz_token_de_escrita(monkeypatch):
    """O /health é público. O token de escrita não pode lá estar."""
    monkeypatch.setenv("API_ACCESS_TOKEN", "segredo-de-escrita-123")
    from fastapi.testclient import TestClient

    import importlib

    import backend.main as m

    importlib.reload(m)
    with TestClient(m.app) as c:
        corpo = c.get("/health").text
    assert "segredo-de-escrita-123" not in corpo
