"""O lançador que dá endereço e token ao telemóvel.

O que estes testes defendem: um endereço errado impresso com confiança é
pior do que nenhum. O utilizador escreve-o no APK, a app diz «sem ligação»,
e não há nada que explique porquê.
"""

from __future__ import annotations

import socket
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RAIZ / "scripts"))

from servir_para_apk import ip_da_rede, ip_publico_util, qr_terminal  # noqa: E402


# ==========================================================================
# Endereços que o telefone consegue alcançar
# ==========================================================================
@pytest.mark.parametrize("ip", ["192.168.1.42", "10.0.0.5", "172.16.0.9"])
def test_ip_de_rede_local_e_util(ip):
    assert ip_publico_util(ip) is True


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",   # loopback: o telefone resolve para si próprio
        "0.0.0.0",     # «todas as interfaces» não é um destino
        "localhost",
        "",
        "169.254.0.21",  # link-local: interface sem DHCP (medido neste sandbox)
        "8.8.8",         # não é IPv4 completo
    ],
)
def test_enderecos_inuteis_sao_recusados(ip):
    assert ip_publico_util(ip) is False


def test_ip_da_rede_devolve_algo_plausivel():
    ip = ip_da_rede()
    assert isinstance(ip, str)
    assert ip.count(".") == 3


# ==========================================================================
# QR
# ==========================================================================
def test_qr_devolve_vazio_sem_dependencia_em_vez_de_lixo():
    """Sem o pacote `qrcode`, devolve "" — nunca um QR inventado.

    Um QR falso que não lê é pior do que a ausência de QR: o utilizador
    aponta a câmara e conclui que o servidor está mal.
    """
    resultado = qr_terminal("http://192.168.1.42:8000")
    assert isinstance(resultado, str)
    if resultado:
        assert "██" in resultado


# ==========================================================================
# O script arranca e diz o essencial (execução real, sem servidor)
# ==========================================================================
def test_sem_arrancar_imprime_endereco_e_token():
    """`--sem-arrancar` tem de mostrar o token; sem ele não se liga nada."""
    resultado = subprocess.run(
        [sys.executable, str(RAIZ / "scripts" / "servir_para_apk.py"), "--sem-arrancar",
         "--porta", "8099", "--token", "token-de-teste"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert resultado.returncode == 0
    assert "token-de-teste" in resultado.stdout
    assert "8099" in resultado.stdout
    # A linha do emulador tem de estar: é o 10.0.2.2 que o AVD usa.
    assert "10.0.2.2" in resultado.stdout


def test_avisa_quando_o_ip_nao_serve():
    """Num ambiente sem Wi-Fi (link-local), tem de AVISAR em vez de fingir."""
    resultado = subprocess.run(
        [sys.executable, str(RAIZ / "scripts" / "servir_para_apk.py"), "--sem-arrancar"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert resultado.returncode == 0
    ip = ip_da_rede()
    if not ip_publico_util(ip):
        assert "NÃO" in resultado.stdout or "ATENÇÃO" in resultado.stdout


# ==========================================================================
# O backend mínimo tem de servir o WebSocket
# ==========================================================================
def test_health_reporta_websocket():
    """`/health` diz se o /ws/live vai funcionar.

    Sem isto, um `uvicorn` sem `websockets` responde 404 ao stream e o APK
    mostra «em pausa» — um erro que parece de rede e não é.
    """
    from fastapi.testclient import TestClient

    from backend.main import app

    corpo = TestClient(app).get("/health").json()
    assert "websocket_disponivel" in corpo
    assert isinstance(corpo["websocket_disponivel"], bool)
