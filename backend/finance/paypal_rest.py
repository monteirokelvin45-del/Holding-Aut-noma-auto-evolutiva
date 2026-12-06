"""Cliente PayPal por REST puro — sem SDK de terceiros.

Porque isto existe
------------------
O projecto usava o ``paypal-server-sdk`` oficial. Dois problemas concretos:

1. **Licença.** O SDK da PayPal não é MIT — é uma licença própria da PayPal
   (``NOASSERTION`` na API do GitHub). A regra deste repositório é só MIT, e
   não se abre excepção para o caminho do dinheiro.
2. **Peso.** São ~40 MB de modelos gerados para fazer 4 chamadas HTTP.

O que se faz aqui são essas 4 chamadas, com ``urllib`` e ``json`` da biblioteca
padrão. Zero dependências novas, zero download no telemóvel.

O contrato com o resto do código
--------------------------------
Este módulo **imita a forma do SDK** (``cliente().orders.create_order(
options={"body": ...})``) para que ``paypal_cobranca.py`` não mude de lógica —
só de origem. A correspondência é directa:

    SDK                                  REST (aqui)
    ─────────────────────────────────    ────────────────────────────────
    POST /v1/oauth2/token                _token()          (cache até expirar)
    orders.create_order(options={...})   criar_pedido()
    orders.get_order(options={"id":..})  ler_pedido()
    orders.capture_order(options={...})  capturar_pedido()

O que **não** é imitado, de propósito: erros tipados do SDK. Levanta-se
``PayPalHTTPError`` com o código HTTP e o corpo, que é toda a informação que
``paypal_cobranca`` consome.

Aviso que fica escrito
----------------------
Isto foi provado contra o servidor falso de ``tests/fake_paypal.py``, que fala
o mesmo protocolo. **Não** foi provado contra a PayPal real — para isso é
precisa uma conta sandbox, e o §8 de ``docs/pagamentos.md`` explica os passos.
A diferença importa: um servidor falso concorda contigo por construção.
"""

from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

log = logging.getLogger(__name__)

URL_SANDBOX = "https://api-m.sandbox.paypal.com"
URL_PRODUCAO = "https://api-m.paypal.com"

# O token da PayPal dura ~9 h. Renova-se com margem: um token a expirar a meio
# de uma captura é a pior altura possível para descobrir que expirou.
MARGEM_TOKEN_S = 120
TIMEOUT_S = 30


class PayPalHTTPError(RuntimeError):
    """Recusa da PayPal com código HTTP — a única coisa que o chamador lê."""

    def __init__(self, codigo: int, corpo: str, operacao: str) -> None:
        self.codigo = codigo
        self.corpo = corpo
        self.operacao = operacao
        super().__init__(f"PayPal recusou {operacao} (HTTP {codigo}): {corpo[:300]}")

    def nome_do_erro(self) -> str:
        """O ``name`` do corpo de erro da PayPal, ex. ``ORDER_ALREADY_CAPTURED``.

        Vale o que vale: um corpo que não seja JSON devolve ``""``. É melhor
        devolver nada do que inventar um código de erro.
        """
        try:
            return str(json.loads(self.corpo).get("name") or "")
        except (ValueError, AttributeError):
            return ""


@dataclass
class _Resposta:
    """O que o SDK devolvia em ``.body``: um objecto com atributos."""

    body: Any


@dataclass
class _Ligacao:
    rel: str = ""
    href: str = ""


@dataclass
class _Captura:
    amount: Any = None


@dataclass
class _Pagamentos:
    captures: List[_Captura] = field(default_factory=list)


@dataclass
class _Unidade:
    payments: Optional[_Pagamentos] = None
    reference_id: str = ""


@dataclass
class _Pedido:
    """Pedido PayPal em forma de objecto, como o SDK o devolvia.

    ``paypal_cobranca._montante_capturado`` lê
    ``purchase_units[].payments.captures[].amount.value`` com ``getattr``.
    Manter esta forma é o que permite trocar a origem sem tocar nessa função.
    """

    id: str = ""
    status: str = ""
    links: List[_Ligacao] = field(default_factory=list)
    purchase_units: List[_Unidade] = field(default_factory=list)


@dataclass
class _Montante:
    currency_code: str = ""
    value: str = "0"


def _para_pedido(corpo: Dict[str, Any]) -> _Pedido:
    """Converte o JSON da PayPal no objecto que o resto do código espera."""
    unidades: List[_Unidade] = []
    for bruto in corpo.get("purchase_units") or []:
        pagamentos = bruto.get("payments")
        capturas: List[_Captura] = []
        if isinstance(pagamentos, dict):
            for captura in pagamentos.get("captures") or []:
                montante = captura.get("amount") or {}
                capturas.append(
                    _Captura(
                        amount=_Montante(
                            currency_code=str(montante.get("currency_code") or ""),
                            value=str(montante.get("value") or "0"),
                        )
                    )
                )
        unidades.append(
            _Unidade(
                payments=_Pagamentos(captures=capturas) if pagamentos else None,
                reference_id=str(bruto.get("reference_id") or ""),
            )
        )
    return _Pedido(
        id=str(corpo.get("id") or ""),
        status=str(corpo.get("status") or ""),
        links=[
            _Ligacao(rel=str(link.get("rel") or ""), href=str(link.get("href") or ""))
            for link in corpo.get("links") or []
        ],
        purchase_units=unidades,
    )


class _Orders:
    """O sub-objecto ``orders`` do SDK, com a mesma forma de chamada."""

    def __init__(self, cliente: "ClientePayPal") -> None:
        self._cliente = cliente

    def create_order(self, options: Optional[Dict[str, Any]] = None) -> _Resposta:
        corpo = (options or {}).get("body")
        if not isinstance(corpo, dict):
            raise ValueError("create_order exige options={'body': {...}}")
        return _Resposta(body=_para_pedido(self._cliente._pedir("POST", "/v2/checkout/orders", corpo)))

    def get_order(self, options: Optional[Dict[str, Any]] = None) -> _Resposta:
        order_id = (options or {}).get("id")
        if not order_id:
            raise ValueError("get_order exige options={'id': '...'}")
        caminho = f"/v2/checkout/orders/{urllib.parse.quote(str(order_id), safe='')}"
        return _Resposta(body=_para_pedido(self._cliente._pedir("GET", caminho)))

    def capture_order(self, options: Optional[Dict[str, Any]] = None) -> _Resposta:
        order_id = (options or {}).get("id")
        if not order_id:
            raise ValueError("capture_order exige options={'id': '...'}")
        caminho = (
            f"/v2/checkout/orders/"
            f"{urllib.parse.quote(str(order_id), safe='')}/capture"
        )
        return _Resposta(body=_para_pedido(self._cliente._pedir("POST", caminho, {})))


class ClientePayPal:
    """Cliente mínimo da API REST da PayPal.

    ``base_url`` existe para o servidor falso dos testes. Sem ele, o URL é o
    oficial do ambiente — e é isso que corre em produção.
    """

    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str,
        sandbox: bool = True,
        base_url: str = "",
        timeout_s: int = TIMEOUT_S,
    ) -> None:
        if not client_id or not client_secret:
            raise ValueError("ClientePayPal exige client_id e client_secret")
        self._client_id = client_id
        self._client_secret = client_secret
        self._base = (base_url or (URL_SANDBOX if sandbox else URL_PRODUCAO)).rstrip("/")
        self._timeout_s = timeout_s
        self._token = ""
        self._token_expira_em = 0.0
        self.orders = _Orders(self)

    # ------------------------------------------------------------------ HTTP
    def _abrir(self, pedido: urllib.request.Request) -> Dict[str, Any]:
        try:
            with urllib.request.urlopen(pedido, timeout=self._timeout_s) as resposta:
                texto = resposta.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            corpo = exc.read().decode("utf-8", "replace")
            raise PayPalHTTPError(exc.code, corpo, pedido.get_method() + " " + pedido.full_url) from exc
        except urllib.error.URLError as exc:
            raise PayPalHTTPError(0, f"rede: {exc.reason}", pedido.full_url) from exc
        if not texto.strip():
            return {}
        try:
            devolvido = json.loads(texto)
        except ValueError as exc:
            raise PayPalHTTPError(0, f"resposta não-JSON: {texto[:200]}", pedido.full_url) from exc
        return devolvido if isinstance(devolvido, dict) else {}

    def _token_valido(self) -> str:
        """Token em cache. Renova ``MARGEM_TOKEN_S`` antes de expirar."""
        if self._token and time.time() < self._token_expira_em - MARGEM_TOKEN_S:
            return self._token
        credenciais = f"{self._client_id}:{self._client_secret}".encode("utf-8")
        import base64

        pedido = urllib.request.Request(
            url=self._base + "/v1/oauth2/token",
            data=urllib.parse.urlencode({"grant_type": "client_credentials"}).encode("ascii"),
            method="POST",
            headers={
                "Authorization": "Basic " + base64.b64encode(credenciais).decode("ascii"),
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
        )
        corpo = self._abrir(pedido)
        token = str(corpo.get("access_token") or "")
        if not token:
            raise PayPalHTTPError(0, "resposta sem access_token", "POST /v1/oauth2/token")
        self._token = token
        self._token_expira_em = time.time() + float(corpo.get("expires_in") or 32400)
        return token

    def _pedir(
        self, metodo: str, caminho: str, corpo: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        dados = json.dumps(corpo).encode("utf-8") if corpo is not None else None
        pedido = urllib.request.Request(
            url=self._base + caminho,
            data=dados,
            method=metodo,
            headers={
                "Authorization": "Bearer " + self._token_valido(),
                "Content-Type": "application/json",
                "Accept": "application/json",
                # Sem isto, um proxy pode devolver a resposta de outro pedido.
                "Prefer": "return=representation",
            },
        )
        return self._abrir(pedido)

    # ------------------------------------------------------------ inspecção
    def ultimo_estado(self) -> Dict[str, Any]:
        """Resumo sem segredos, para ``diagnostico()``."""
        return {
            "base_url": self._base,
            "token_em_cache": bool(self._token),
            "timeout_s": self._timeout_s,
        }
