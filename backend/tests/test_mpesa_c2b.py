"""Testes da confirmação de pagamentos de entrada (M-Pesa C2B).

O que está a ser protegido, por ordem de gravidade:

1. **Sem segredo, nada entra.** Um webhook aberto cria aprovações de venda; a
   Mesa de Aprovações passaria a ter vendas que ninguém pagou.
2. **Assinatura errada, 401.** Sem isto o HMAC não serve para nada.
3. **Sem repetir aprovações.** A Vodacom repete o webhook; o comprador não
   pode aparecer três vezes na Mesa com a mesma compra.
4. **Não adivinhar o produto.** Dois candidatos = nenhum. Entregar o produto
   errado a quem pagou é pior que pedir confirmação.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.finance.mpesa_c2b import (
    LivroDeEntradas,
    PagamentoRecebido,
    Recusado,
    assinatura_valida,
    conciliar_com_loja,
    normalizar_msisdn,
    validar_payload,
)

SEGREDO = "segredo-de-teste-nao-e-real"


def _assinar(corpo: bytes, segredo: str = SEGREDO) -> str:
    return hmac.new(segredo.encode(), corpo, hashlib.sha256).hexdigest()


# ------------------------------------------------------------------ msisdn
@pytest.mark.parametrize(
    "entrada,esperado",
    [
        ("258840000000", "258840000000"),
        ("+258 84 000 0000", "258840000000"),
        ("840000000", "258840000000"),
        ("84 000 0000", "258840000000"),
        ("12345", ""),
        ("", ""),
        ("abc", ""),
        # 258 + 86 é e-Mola, não M-Pesa: aceita-se o formato e a distinção
        # faz-se na conciliação, não aqui (o mesmo livro serve os dois).
        ("258860000000", "258860000000"),
    ],
)
def test_normalizar_msisdn(entrada: str, esperado: str):
    assert normalizar_msisdn(entrada) == esperado


# ------------------------------------------------------------------ payload
def test_payload_aceita_maiusculas_e_minusculas():
    alto = validar_payload(
        {"TransactionReference": "MP2406AB12CD", "TransactionAmount": "150.5",
         "MSISDN": "258840000000", "Currency": "MZN"}
    )
    baixo = validar_payload(
        {"transid": "MP2406AB12CD", "amount": "150.5",
         "msisdn": "258840000000", "currency": "MZN"}
    )
    assert alto.codigo_transacao == baixo.codigo_transacao == "MP2406AB12CD"
    assert alto.valor == baixo.valor == 150.5
    assert alto.msisdn == "258840000000"


def test_payload_com_virgula_decimal():
    # A Vodacom usa ponto, mas um proxy ou uma folha de cálculo podem ter
    # convertido para vírgula. Recusar por isso seria perder dinheiro real.
    p = validar_payload(
        {"TransactionReference": "MP1ABCDE", "TransactionAmount": "150,50",
         "MSISDN": "258840000000"}
    )
    assert p.valor == 150.5


def test_codigo_invalido_e_recusado():
    with pytest.raises(Recusado, match="Referência"):
        validar_payload(
            {"TransactionReference": "AB C!", "TransactionAmount": "10",
             "MSISDN": "258840000000"}
        )


def test_codigo_em_branco_e_recusado():
    with pytest.raises(Recusado):
        validar_payload({"TransactionAmount": "10", "MSISDN": "258840000000"})


def test_valor_zero_ou_negativo_e_recusado():
    for valor in ("0", "-5", "-0.01"):
        with pytest.raises(Recusado, match="positivo"):
            validar_payload(
                {"TransactionReference": "MP2406AB12CD", "TransactionAmount": valor,
                 "MSISDN": "258840000000"}
            )


def test_valor_nao_numerico_e_recusado():
    with pytest.raises(Recusado, match="Valor inválido"):
        validar_payload(
            {"TransactionReference": "MP2406AB12CD", "TransactionAmount": "bastante",
             "MSISDN": "258840000000"}
        )


def test_telefone_invalido_e_recusado():
    with pytest.raises(Recusado, match="Número"):
        validar_payload(
            {"TransactionReference": "MP2406AB12CD", "TransactionAmount": "10",
             "MSISDN": "não-tenho"}
        )


def test_moeda_por_omissao_e_mzn():
    p = validar_payload(
        {"TransactionReference": "MP2406AB12CD", "TransactionAmount": "10",
         "MSISDN": "258840000000"}
    )
    assert p.moeda == "MZN"


# -------------------------------------------------------------- assinatura
def test_assinatura_correcta_passa():
    corpo = b'{"a":1}'
    assert assinatura_valida(corpo, SEGREDO, _assinar(corpo))
    assert assinatura_valida(corpo, SEGREDO, "sha256=" + _assinar(corpo))


def test_assinatura_errada_falha():
    corpo = b'{"a":1}'
    assert not assinatura_valida(corpo, SEGREDO, _assinar(b'{"a":2}'))
    assert not assinatura_valida(corpo, SEGREDO, _assinar(corpo, "outro-segredo"))


def test_assinatura_em_falta_falha():
    assert not assinatura_valida(b"{}", SEGREDO, "")
    assert not assinatura_valida(b"{}", "", "abc")


# ------------------------------------------------------------ livro/idempotência
def test_livro_regista_e_soma(tmp_path: Path):
    livro = LivroDeEntradas(tmp_path / "e.json")
    p1 = PagamentoRecebido("MP1", 100.0, "MZN", "258840000000", "x")
    p2 = PagamentoRecebido("MP2", 50.5, "MZN", "258840000000", "y")
    livro.registar(p1)
    livro.registar(p2)
    assert livro.total("MZN") == 150.5
    assert livro.procurar("MP1") is not None


def test_livro_nao_duplica_codigo(tmp_path: Path):
    livro = LivroDeEntradas(tmp_path / "e.json")
    livro.registar(PagamentoRecebido("MP1", 100.0, "MZN", "258840000000", "x"))
    segundo = livro.registar(PagamentoRecebido("MP1", 999.0, "MZN", "258840000000", "x"))
    assert segundo.idempotente is True
    # O valor original não é reescrito pelo repetido: o segundo webhook pode
    # vir corrompido e não pode apagar o que entrou.
    assert livro.total("MZN") == 100.0


def test_livro_por_codigo_e_case_insensitive(tmp_path: Path):
    livro = LivroDeEntradas(tmp_path / "e.json")
    livro.registar(PagamentoRecebido("MP1ABC", 10.0, "MZN", "258840000000", "x"))
    assert livro.procurar("mp1abc") is not None


def test_livro_corrompido_nao_rebenta(tmp_path: Path):
    caminho = tmp_path / "e.json"
    caminho.write_text("{isto não é json", encoding="utf-8")
    livro = LivroDeEntradas(caminho)
    assert livro.total("MZN") == 0.0


# --------------------------------------------------------------- conciliação
PRODUTOS = [
    {"id": "sq_abc123", "titulo": "Guia de Freelancing para Jovens", "preco_usd": 9.0},
    {"id": "sq_def456", "titulo": "Curso de Excel Avançado", "preco_usd": 15.0},
]


def _pag(referencia: str) -> PagamentoRecebido:
    return PagamentoRecebido("MP1", 10.0, "MZN", "258840000000", referencia)


def test_concilia_pelo_id_exacto():
    assert conciliar_com_loja(_pag("compra sq_def456"), PRODUTOS)["id"] == "sq_def456"


def test_concilia_por_palavra_do_titulo():
    assert conciliar_com_loja(_pag("freelancing"), PRODUTOS)["id"] == "sq_abc123"


def test_sem_referencia_nao_adivinha():
    assert conciliar_com_loja(_pag(""), PRODUTOS) is None
    assert conciliar_com_loja(_pag("obrigado"), PRODUTOS) is None


def test_dois_candidatos_devolve_nada():
    produtos = [
        {"id": "a", "titulo": "Guia de Freelancing para Jovens"},
        {"id": "b", "titulo": "Freelancing Avançado"},
    ]
    # «freelancing» aparece nos dois: escolher um ao acaso entregava o produto
    # errado a quem pagou.
    assert conciliar_com_loja(_pag("freelancing"), produtos) is None


def test_palavra_curta_nao_conta():
    # «para» tem 4 letras e aparece em títulos por acaso; não pode decidir uma
    # entrega.
    assert conciliar_com_loja(_pag("para"), PRODUTOS) is None


# ------------------------------------------------------------------- rotas
# Como o segredo é injectado: `Settings` é um dataclass **frozen**, por isso
# `monkeypatch.setattr(settings, "mpesa_c2b_secret", ...)` dá
# `FrozenInstanceError` (erro real destes testes). E `backend.config.__init__`
# reexporta o objecto `settings`, o que ESCONDE o módulo com o mesmo nome: um
# `from backend.config import settings` devolve o objecto, não o módulo.
#
# A solução é a mesma que o `conftest.py` já usa para os campos de LLM:
# `object.__setattr__` no singleton, com o valor anterior reposto no teardown.
# Trocá-lo na fixture não servia: a app já tem métodos que leram o objecto.
def _singleton():
    """O objecto `settings` partilhado por toda a app.

    `from backend.config import settings` NÃO serve: o `__init__` do pacote
    reexporta o objecto com esse nome e esconde o módulo — dá
    «'Settings' object has no attribute 'settings'». Vai-se pelo módulo.
    """
    return sys.modules["backend.config.settings"].settings


@pytest.fixture()
def cliente(monkeypatch):
    configuracao = sys.modules["backend.config.settings"]

    anterior = configuracao.settings.mpesa_c2b_secret
    object.__setattr__(configuracao.settings, "mpesa_c2b_secret", SEGREDO)
    from backend.main import app

    try:
        yield TestClient(app)
    finally:
        object.__setattr__(configuracao.settings, "mpesa_c2b_secret", anterior)


def _post(cliente: TestClient, dados: dict, assinatura: str | None = None):
    """POST ao webhook com a assinatura certa, salvo se se passar outra."""
    corpo = json.dumps(dados).encode()
    headers = {"X-Mpesa-Signature": assinatura if assinatura is not None else _assinar(corpo)}
    return cliente.post("/webhooks/mpesa", content=corpo, headers=headers)


def test_webhook_sem_segredo_recusa_com_503(monkeypatch):
    configuracao = sys.modules["backend.config.settings"]

    anterior = configuracao.settings.mpesa_c2b_secret
    object.__setattr__(configuracao.settings, "mpesa_c2b_secret", "")
    from backend.main import app

    r = TestClient(app).post(
        "/webhooks/mpesa",
        content=b'{"TransactionReference":"MP1","TransactionAmount":"10","MSISDN":"258840000000"}',
        headers={"X-Mpesa-Signature": "seja-o-que-for"},
    )
    assert r.status_code == 503
    assert "MPESA_C2B_SECRET" in r.json()["detail"]


def test_webhook_com_assinatura_errada_recusa_com_401(cliente):
    r = _post(
        cliente,
        {"TransactionReference": "MPX1", "TransactionAmount": "10", "MSISDN": "258840000000"},
        assinatura="0" * 64,
    )
    assert r.status_code == 401


def test_webhook_nao_exige_token_do_apk(cliente):
    """O webhook é autenticado pelo HMAC, não pelo token do APK.

    A Vodacom não sabe (nem deve saber) o `X-Automaton-Token`. Se a rota
    herdasse o `require_token`, a operadora recebia 401 e os pagamentos reais
    nunca entravam — com o agravante de que o teste passaria se só se
    experimentasse com o header certo.
    """
    corpo = json.dumps(
        {"TransactionReference": "MPSEMTOKEN1", "TransactionAmount": "5",
         "MSISDN": "258840000000"}
    ).encode()
    r = cliente.post(
        "/webhooks/mpesa",
        content=corpo,
        headers={"X-Mpesa-Signature": _assinar(corpo)},
    )
    assert r.status_code == 200, r.text


def test_webhook_valido_regista_e_abre_aprovacao(cliente):
    codigo = "MPTESTE01"
    r = _post(
        cliente,
        {
            "TransactionReference": codigo,
            "TransactionAmount": "150.00",
            "MSISDN": "258840000000",
            "Reference": "compra",
        },
    )
    assert r.status_code == 200, r.text
    corpo = r.json()
    assert corpo["ok"] is True
    assert corpo["idempotente"] is False
    assert corpo["codigo_transacao"] == codigo
    assert corpo["approval_id"], "tem de criar aprovação: é o dono que decide entregar"

    from backend.config.settings import settings

    livro = LivroDeEntradas(settings.vault_path / "mpesa_entradas.json")
    assert livro.procurar(codigo) is not None
    assert livro.total("MZN") >= 150.0


def test_webhook_repetido_nao_cria_segunda_aprovacao(cliente):
    dados = {
        "TransactionReference": "MPTESTE02",
        "TransactionAmount": "20.00",
        "MSISDN": "258840000000",
    }
    primeiro = _post(cliente, dados)
    segundo = _post(cliente, dados)
    assert primeiro.status_code == segundo.status_code == 200
    assert primeiro.json()["idempotente"] is False
    assert segundo.json()["idempotente"] is True
    # O servidor responde 200 ao repetido (e não 4xx): um erro faria a
    # Vodacom repetir para sempre o mesmo webhook.
    assert segundo.json()["approval_id"] == primeiro.json()["approval_id"]


def test_webhook_payload_invalido_da_400(cliente):
    r = _post(
        cliente,
        {"TransactionReference": "AB", "TransactionAmount": "10", "MSISDN": "258840000000"},
    )
    assert r.status_code == 400


def test_webhook_corpo_nao_json_da_400(cliente):
    corpo = b"isto nao e json"
    r = cliente.post(
        "/webhooks/mpesa", content=corpo, headers={"X-Mpesa-Signature": _assinar(corpo)}
    )
    assert r.status_code == 400


def test_entradas_devolve_o_formato(cliente):
    # O `conftest` define API_ACCESS_TOKEN=test-token e o `require_token`
    # deixa de ser fail-open: o pedido tem de levar o header. (O primeiro
    # destes testes dava 401 sem ele.)
    r = cliente.get(
        "/pagamentos/entradas",
        headers={"X-Automaton-Token": os.environ["API_ACCESS_TOKEN"]},
    )
    assert r.status_code == 200
    corpo = r.json()
    assert "configurado" in corpo and "total_mzn" in corpo
    assert corpo["configurado"] is True
