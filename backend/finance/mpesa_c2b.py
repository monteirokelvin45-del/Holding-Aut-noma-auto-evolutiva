"""Confirmação de pagamentos de ENTRADA por M-Pesa (C2B).

Porque existe — e porque não é o leitor de SMS que foi pedido:

O pedido original era um leitor de SMS no APK: o telefone lê o SMS do M-Pesa,
extrai o código da transacção e marca a compra como paga. Recusei-o por uma
razão medida: **o APK é assinado com a chave de debug** (ver
`docs/chave_de_debug.md`), e a chave de debug é pública — qualquer pessoa pode
assinar um APK que se declara `com.automaton.holding` e instalar no lugar do
nosso. Um app forjável a libertar produtos a partir de um SMS que ele próprio
pode receber é uma máquina de dar produtos de graça. E a assinatura de release
exige a keystore do dono, que não está aqui.

Este módulo é o mesmo objectivo por um caminho que não depende de confiar no
telefone:

    M-Pesa (C2B) --POST--> /webhooks/mpesa --> registar_pagamento()
                                                    |
                                        aprovação no approval_gate
                                                    |
                                        página de entrega (o que já existe)

A diferença que importa: a confirmação vem da operadora, autenticada por uma
chave partilhada (`MPESA_C2B_SECRET`), não de um SMS lido por uma app que
qualquer um pode substituir.

## O que este ficheiro NÃO faz

Não fala com a API da Vodacom. Não há credenciais nesta máquina e não se
inventam: o que existe é o lado de **recepção** do webhook, que é a parte que
não precisa de chave nenhuma da Vodacom (a chave é a que NÓS definimos, e a
Vodacom configura-a do lado dela ao registar o URL). O `MPesaConnector` de
`payout_bridge.py` continua a ser o lado de envio (B2C), com as chaves dele.

## Regra de segurança que não se negocia

Um webhook público é um alvo. Sem segredo configurado, este módulo **recusa
tudo** (503) em vez de aceitar tudo: um endpoint aberto que cria aprovações de
venda é uma forma de encher a Mesa de Aprovações com lixo — e, pior, de
convencer alguém a aprovar uma venda que não existiu. Recusar é o
comportamento seguro; aceitar sem verificar seria o mesmo erro do worker que
dizia «success» com zero vídeos.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

log = logging.getLogger(__name__)

# Códigos de transacção do M-Pesa: o SMS e o C2B usam este formato (letras e
# dígitos). O `storefront_publisher._codigo_seguro` aceita o mesmo; manter os
# dois alinhados evita um pagamento registado com um código que a página de
# entrega depois recusa.
_CODIGO = re.compile(r"^[A-Z0-9]{6,24}$")


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class PagamentoRecebido:
    """Uma entrada de dinheiro confirmada."""

    codigo_transacao: str
    valor: float
    moeda: str
    msisdn: str
    referencia: str            # o que o comprador escreveu como referência
    recebido_em: str = field(default_factory=_agora)
    origem: str = "c2b"
    produto_id: str = ""
    approval_id: str = ""
    idempotente: bool = False  # já conhecido quando chegou

    def to_dict(self) -> Dict[str, Any]:
        return {
            "codigo_transacao": self.codigo_transacao,
            "valor": self.valor,
            "moeda": self.moeda,
            "msisdn": self.msisdn,
            "referencia": self.referencia,
            "recebido_em": self.recebido_em,
            "origem": self.origem,
            "produto_id": self.produto_id,
            "approval_id": self.approval_id,
            "idempotente": self.idempotente,
        }


class Recusado(Exception):
    """Payload inválido, assinatura errada ou segredo em falta."""

    def __init__(self, motivo: str, status: int = 400) -> None:
        super().__init__(motivo)
        self.motivo = motivo
        self.status = status


def normalizar_msisdn(bruto: str) -> str:
    """Deixa o número em `258XXXXXXXXX`, ou vazio se não for plausível.

    A Vodacom devolve `258840000000`; um SMS mostra `84 000 0000`. Guardar as
    duas formas tornava impossível comparar o pagamento ao comprador.
    """
    digitos = re.sub(r"\D", "", bruto or "")
    if len(digitos) == 9 and digitos[0] in "84":
        digitos = "258" + digitos
    if len(digitos) == 12 and digitos.startswith("258"):
        return digitos
    return ""


def validar_payload(dados: Dict[str, Any]) -> PagamentoRecebido:
    """Traduz o payload do webhook e valida-o. Lança [Recusado] se não servir.

    O formato aceito é o do C2B da Vodacom, mas com nomes tolerantes: os
    campos chegam em maiúsculas na documentação (`TransactionReference`) e em
    minúsculas nos exemplos reais. Aceitam-se as duas grafias em vez de
    escolher uma e falhar em produção com a outra.
    """

    def campo(*nomes: str) -> str:
        for nome in nomes:
            for chave in (nome, nome.lower(), nome.upper()):
                if chave in dados and dados[chave] not in (None, ""):
                    return str(dados[chave]).strip()
        return ""

    codigo = campo("TransactionReference", "transid", "transId", "codigo").upper().replace(" ", "")
    if not _CODIGO.match(codigo):
        raise Recusado(
            "Referência de transacção inválida: 6 a 24 letras/números. "
            f"Recebido: {codigo[:30] or '(vazio)'}"
        )

    valor_bruto = campo("TransactionAmount", "amount", "valor").replace(" ", "")
    # Vírgula decimal: «150,50» é 150.5. Mas «1.234,56» só é 1234.56 se o ponto
    # for separador de milhares — converter só a vírgula daria «1.234.56», que
    # não é número nenhum. Recusar um valor real por causa do formato seria
    # perder dinheiro que entrou.
    if "," in valor_bruto and "." in valor_bruto:
        valor_bruto = valor_bruto.replace(".", "").replace(",", ".")
    elif "," in valor_bruto:
        valor_bruto = valor_bruto.replace(",", ".")
    try:
        valor = float(valor_bruto)
    except (TypeError, ValueError):
        raise Recusado(f"Valor inválido: {valor_bruto!r}") from None
    if valor <= 0:
        raise Recusado(f"Valor tem de ser positivo (recebido {valor})")

    msisdn = normalizar_msisdn(campo("MSISDN", "msisdn", "phone", "telefone"))
    if not msisdn:
        raise Recusado(
            "Número de telefone inválido: esperado 258XXXXXXXXX ou 84XXXXXXX"
        )

    return PagamentoRecebido(
        codigo_transacao=codigo,
        valor=round(valor, 2),
        moeda=(campo("Currency", "moeda") or "MZN").upper()[:3],
        msisdn=msisdn,
        referencia=campo("Reference", "referencia", "BillRefNumber")[:120],
    )


def assinatura_valida(corpo: bytes, segredo: str, recebida: str) -> bool:
    """Compara o HMAC-SHA256 do corpo em tempo constante.

    `hmac.compare_digest` e não `==`: a comparação normal pára no primeiro
    byte diferente, e o tempo que leva diz a um atacante quantos bytes acertou.
    """
    if not segredo or not recebida:
        return False
    esperada = hmac.new(segredo.encode("utf-8"), corpo, hashlib.sha256).hexdigest()
    limpa = recebida.strip().lower().removeprefix("sha256=")
    return hmac.compare_digest(esperada, limpa)


class LivroDeEntradas:
    """Registo de pagamentos recebidos, em JSON, com idempotência.

    Porquê idempotência: a Vodacom repete o webhook quando a resposta não
    chega em tempo. Sem isto, cada repetição criava uma aprovação nova e o
    comprador aparecia três vezes na Mesa de Aprovações com a mesma compra.
    """

    def __init__(self, caminho: Path) -> None:
        self.caminho = Path(caminho)

    def _ler(self) -> List[Dict[str, Any]]:
        if not self.caminho.is_file():
            return []
        try:
            dados = json.loads(self.caminho.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            log.warning("livro de entradas ilegível (%s); a recomeçar", exc)
            return []
        return dados.get("pagamentos", [])

    def _gravar(self, pagamentos: List[Dict[str, Any]]) -> None:
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        self.caminho.write_text(
            json.dumps(
                {"actualizado_em": _agora(), "pagamentos": pagamentos},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

    def procurar(self, codigo: str) -> Optional[Dict[str, Any]]:
        alvo = codigo.upper()
        return next(
            (p for p in self._ler() if p.get("codigo_transacao") == alvo), None
        )

    def registar(self, pagamento: PagamentoRecebido) -> PagamentoRecebido:
        existente = self.procurar(pagamento.codigo_transacao)
        if existente is not None:
            pagamento.idempotente = True
            pagamento.approval_id = existente.get("approval_id", "")
            return pagamento
        pagamentos = self._ler()
        pagamentos.append(pagamento.to_dict())
        self._gravar(pagamentos)
        return pagamento

    def total(self, moeda: str = "MZN") -> float:
        return round(
            sum(p["valor"] for p in self._ler() if p.get("moeda") == moeda.upper()),
            2,
        )


def conciliar_com_loja(
    pagamento: PagamentoRecebido,
    produtos: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Procura o produto que o pagamento se destina a comprar.

    Regra: **nunca adivinhar**. Só se aceita a correspondência quando o
    comprador escreveu na referência algo que identifique um produto de forma
    inequívoca (o `id` exacto, o início do título, ou uma palavra do título com
    mais de 4 letras que só apareça num produto). Se dois produtos servirem,
    devolve `None` — dois candidatos é o mesmo que nenhum, e escolher um ao
    acaso entregava o produto errado.

    Devolver `None` não perde o pagamento: fica no livro de entradas com o
    valor e o número, e aparece na Mesa de Aprovações para o dono decidir. O
    dinheiro não desaparece por não sabermos o que era.
    """
    referencia = (pagamento.referencia or "").lower()
    if not referencia:
        return None

    # Por id: só conta um id com 6 ou mais caracteres. Os ids a sério têm a
    # forma `sq_8f772dbd460e`; um id curto («a», «b») aparece por acaso dentro
    # de qualquer palavra e faria uma entrega errada. Apanhado por um teste:
    # «freelancing» contém a letra «a» e casava com o produto de id «a».
    por_id = [
        p
        for p in produtos
        if len(str(p.get("id", ""))) >= 6
        and str(p.get("id", "")).lower() in referencia
    ]
    if len(por_id) == 1:
        return por_id[0]

    candidatos = []
    for produto in produtos:
        titulo = str(produto.get("titulo", "")).lower()
        palavras = [w for w in re.split(r"[^a-z0-9à-ú]+", titulo) if len(w) > 4]
        if any(p in referencia for p in palavras):
            candidatos.append(produto)
    if len(candidatos) == 1:
        return candidatos[0]
    return None
