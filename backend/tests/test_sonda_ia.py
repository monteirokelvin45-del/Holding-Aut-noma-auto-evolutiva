"""A sonda de IA diz a verdade sobre o que falhou, e porquê.

Estes testes existem por causa de um relatório real: a sonda publicou

    ❌ o backend não respondeu: URLError: <urlopen error [Errno -2]
       Name or service not known>

e essa mensagem mandou-me procurar DNS, rede e firewall. A causa era outra: o
`ligacao.json` que a sonda acabara de ler tinha `valido_ate` de ONTEM, e o
túnel Cloudflare correspondente já não existia. A sonda lia a data e deitava-a
fora.

Um relatório de diagnóstico que aponta para o sítio errado é pior do que
nenhum: gasta-se uma tarde a investigar a coisa que não está partida.

O que se fixa aqui:

  1. `valido_ate` no passado dá «EXPIRADO», não «Name or service not known».
  2. Um endereço que não é http(s) é recusado antes de ser tentado.
  3. Um `ligacao.json` ilegível diz isso, sem inventar uma URL.
  4. Um endereço válido é devolvido intacto — a validação não pode estragar o
     caso que funciona.
  5. A data é comparada em UTC, não em hora local (um +02:00 mal lido faz um
     endereço vivo parecer morto, ou o contrário).
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.sonda_ia_gratis import _validar_endereco, ler_ligacao  # noqa: E402


class RespostaFalsa:
    """Substitui `urlopen` sem tocar na rede."""

    def __init__(self, corpo: bytes) -> None:
        self._corpo = corpo

    def read(self) -> bytes:
        return self._corpo

    def __enter__(self) -> RespostaFalsa:
        return self

    def __exit__(self, *_) -> None:
        return None


def _com_ligacao(monkeypatch: pytest.MonkeyPatch, dados: dict) -> None:
    import urllib.request

    def urlopen_falso(*_args, **_kwargs):
        return RespostaFalsa(json.dumps(dados).encode())

    monkeypatch.setattr(urllib.request, "urlopen", urlopen_falso)


def test_endereco_de_ontem_diz_expirou_nao_diz_dns(monkeypatch):
    """O caso real. A mensagem TEM de apontar para o túnel morto.

    «Name or service not known» é tecnicamente verdade quando o túnel morreu —
    o DNS deixa de resolver. Mas não é a informação útil: o que o leitor precisa
    de saber é que tem de correr o job do servidor antes da sonda.
    """
    ontem = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat().replace("+00:00", "Z")
    _com_ligacao(monkeypatch, {
        "url": "https://fonte-velha-que-ja-morreu.trycloudflare.com",
        "valido_ate": ontem,
    })

    resultado = ler_ligacao("dono/repo", "token")

    assert resultado["valida"] is False
    motivo = resultado["motivo"].lower()
    assert "expir" in motivo
    assert "servir backend" in motivo, "tem de dizer QUAL job correr"
    assert "name or service" not in motivo


def test_endereco_vivo_passa_intacto(monkeypatch):
    """A validação não pode recusar o caso que funciona."""
    amanha = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat().replace("+00:00", "Z")
    url = "https://algo-vivo.exemplo.pt"
    _com_ligacao(monkeypatch, {"url": url, "valido_ate": amanha})

    resultado = ler_ligacao("dono/repo", "token")

    assert resultado["valida"] is True
    assert resultado["url"] == url


def test_validade_em_utc_e_nao_em_hora_local(monkeypatch):
    """Moçambique é UTC+2: comparar com hora local dava 2 h de erro.

    Com validade a 30 minutos de distância, ler a hora em local (UTC+2) faz o
    endereço parecer expirado há 90 minutos e a sonda deixa de medir o backend
    — silenciosamente, todos os dias.
    """
    daqui_a_pouco = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat()
    _com_ligacao(monkeypatch, {
        "url": "https://vivo.exemplo.pt",
        "valido_ate": daqui_a_pouco,
    })

    resultado = ler_ligacao("dono/repo", "token")

    assert resultado["valida"] is True, f"recusou um endereço válido: {resultado['motivo']}"


def test_url_malformada_e_recusada_antes_de_tentar():
    """Não vale a pena gastar 25 s de timeout contra um endereço que se vê partido."""
    assert _validar_endereco("nao-e-uma-url") is not None
    assert _validar_endereco("ftp://fonte.exemplo.pt") is not None
    assert _validar_endereco("https://ok.exemplo.pt") is None


def test_ligacao_ilegivel_nao_inventa_url(monkeypatch):
    """Se não conseguiu ler, diz que não conseguiu. Não devolve uma URL vazia
    com aspecto de sucesso."""
    import urllib.request

    def rebenta(*_args, **_kwargs):
        raise OSError("sem rede")

    monkeypatch.setattr(urllib.request, "urlopen", rebenta)

    resultado = ler_ligacao("dono/repo", "token")

    assert resultado["valida"] is False
    assert resultado["url"] == ""
    assert "ligacao.json" in resultado["motivo"]


def test_ligacao_sem_url_e_recusada(monkeypatch):
    """Um `ligacao.json` vazio não é um endereço."""
    _com_ligacao(monkeypatch, {"token_publico": "apk-token-publico"})

    resultado = ler_ligacao("dono/repo", "token")

    assert resultado["valida"] is False
    assert "sem url" in resultado["motivo"].lower()
