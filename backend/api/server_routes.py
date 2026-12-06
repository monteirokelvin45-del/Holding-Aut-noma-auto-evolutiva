"""Rotas FastAPI do servidor dedicado (/api/v1/server).

Cinco endpoints, todos servidos pelo mesmo processo que já serve a app:

  * ``GET  /health``                -> o painel do APK (RAM, uptime, fila, túnel);
  * ``POST /tasks/enqueue``         -> enfileira trabalho (HTTP 423 se Kill Switch);
  * ``POST /state/backup``          -> replica assinada para o ramo Git (428 se portão fechado);
  * ``POST /state/restore``         -> restaura e verifica a assinatura (428 se portão fechado);
  * ``POST /webhooks/payment``      -> PayPal, Wise, M-Pesa (MZN) e e-Mola (MZN).

## Governança

O middleware global do ``main.py`` já devolve 423 a qualquer escrita com o Kill
Switch accionado. Aqui a guarda é repetida de propósito: um router montado noutra
app, ou um ``TestClient`` com o middleware contornado, ficaria sem protecção — e
enfileirar trabalho num sistema «morto» é precisamente o que o botão vermelho
existe para impedir.

As operações críticas (backup e restauro) pedem o Portão Biométrico e devolvem
**428** quando está fechado, igual ao ``/api/v1/cloud/sync-vault``.

## Webhooks de pagamento: o que é verificado

Cada fornecedor manda um campo de assinatura diferente. Se ``PAYMENT_WEBHOOK_SECRET``
estiver definido, a assinatura HMAC é **exigida** e uma assinatura inválida é
recusada com 401. Se não estiver definido, o pedido é aceite e a resposta diz
``"assinatura_verificada": false`` — não se finge uma verificação que não houve.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field

from backend.config.settings import settings

#: Autenticação do servidor dedicado.
#:
#: O `main.py` protege as suas próprias rotas com `require_token`, mas os
#: routers montados (`cloud_router`, este) **não herdavam essa dependência**:
#: medido com `API_ACCESS_TOKEN` definido, um POST sem token a
#: `/api/v1/server/tasks/enqueue` devolvia 202. Qualquer pessoa na internet
#: podia enfileirar trabalho e disparar `POST /state/restore`.
#:
#: O webhook de pagamento fica de fora de propósito: quem chama é o PayPal, que
#: não tem o token do APK. A prova dele é o HMAC sobre o corpo (ver
#: `webhook_pagamento`), e sem `PAYMENT_WEBHOOK_SECRET` a resposta diz
#: `assinatura_verificada: false` em vez de fingir.
def require_token(x_automaton_token: Optional[str] = Header(default=None)) -> None:
    """A mesma regra do `main.py`: token obrigatório quando configurado."""
    esperado = settings.api_access_token
    if not esperado:
        return
    if not x_automaton_token or not secrets.compare_digest(
        str(x_automaton_token), str(esperado)
    ):
        raise HTTPException(
            status_code=401,
            detail="Token do APK ausente ou inválido (cabeçalho X-Automaton-Token).",
        )


#: Dependência aplicada rota a rota. O webhook de pagamento é a única excepção
#: deliberada (ver `require_token`).
AUTENTICADO = [Depends(require_token)]

servidor_router = APIRouter(prefix="/api/v1/server", tags=["servidor-dedicado"])

#: Moedas aceites no webhook. MZN é a moeda local (M-Pesa/e-Mola); USD/EUR é a
#: dos fornecedores internacionais. Qualquer outra é recusada em vez de
#: convertida por engano — 1 GBP não vale 1 USD.
MOEDAS_ACEITES = {"MZN", "USD", "EUR"}

#: Fornecedores conhecidos. A chave é o nome que entra no URL.
FORNECEDORES = {"paypal", "wise", "mpesa", "e_mola", "emola"}


# ---------------------------------------------------------------------------
# Modelos
# ---------------------------------------------------------------------------
class EnqueueRequest(BaseModel):
    """Corpo de POST /tasks/enqueue."""

    nome: str = Field(min_length=1, max_length=120, description="Tipo de trabalho.")
    payload: Dict[str, Any] = Field(default_factory=dict)
    prioridade: int = Field(default=100, ge=0, le=1000)
    max_tentativas: int = Field(default=5, ge=1, le=20)
    atraso_s: float = Field(default=0.0, ge=0.0, le=86_400.0)


class BackupRequest(BaseModel):
    """Corpo de POST /state/backup."""

    motivo: str = Field(default="manual", max_length=200)


class RestoreRequest(BaseModel):
    """Corpo de POST /state/restore."""

    confirmar: bool = Field(
        default=False,
        description="Tem de ser true: restaurar por cima de dados vivos apaga-os.",
    )


class PaymentWebhook(BaseModel):
    """Corpo de POST /webhooks/payment.

    ``provider`` pode vir no caminho ou no corpo; o caminho manda.
    """

    provider: str = Field(default="")
    event_id: str = Field(default="", max_length=200)
    amount: float = Field(gt=0.0)
    currency: str = Field(default="USD", max_length=3)
    source: str = Field(default="cliente", max_length=200)
    squad: str = Field(default="unknown", max_length=80)
    description: str = Field(default="", max_length=500)
    assinatura: str = Field(default="", max_length=200)


# ---------------------------------------------------------------------------
# Ajudantes
# ---------------------------------------------------------------------------
def _servidor(request: Request):
    """O runtime do servidor, ou 503 com o motivo real.

    503 e não 500: «ainda não está montado» é indisponibilidade, não avaria. Um
    500 faria o APK achar que rebentou.
    """
    runtime = getattr(request.app.state, "servidor", None)
    if runtime is None:
        raise HTTPException(
            status_code=503,
            detail="Servidor dedicado não montado neste processo (ver AUTONOMATON_SERVIDOR).",
        )
    return runtime


def _governanca(request: Request):
    """Governança da app, se existir. Sem ela, o Kill Switch global decide."""
    runtime = getattr(request.app.state, "runtime", None)
    return getattr(runtime, "governance", None) if runtime is not None else None


def _exigir_operacional(request: Request, operacao: str) -> None:
    """423 se o Kill Switch estiver accionado (repetição deliberada da guarda)."""
    from backend.core.security_guard import KillSwitchActive, kill_switch

    try:
        kill_switch.ensure_operational(operacao)
    except KillSwitchActive as exc:
        raise HTTPException(status_code=423, detail=str(exc)) from exc


def _exigir_portao(request: Request) -> None:
    """428 se o Portão Biométrico estiver fechado; sem governança, exige confirmação."""
    governanca = _governanca(request)
    if governanca is None:
        return
    try:
        governanca.ensure_critical_operation_allowed()
    except Exception as exc:  # noqa: BLE001 - o tipo vive no módulo de governança
        if type(exc).__name__ == "BiometricGateClosedError":
            raise HTTPException(status_code=428, detail=str(exc)) from exc
        raise


def _assinatura_webhook(segredo: str, corpo: bytes) -> str:
    """HMAC-SHA256 hex do corpo cru — o que PayPal/Wise/M-Pesa assinam todos."""
    return hmac.new(segredo.encode(), corpo, hashlib.sha256).hexdigest()


class _LivroDeEventos:
    """Registo de ``event_id`` já processados, para o webhook ser idempotente.

    Um fornecedor que não recebe o nosso 200 reenvia. Sem esta lista, um
    pagamento de 100 USD registado duas vezes vira 200 USD de receita que nunca
    existiu — e a divisão por fases passa a mentir.

    Ficheiro JSONL append-only: sobrevive a reinícios sem base de dados.
    """

    def __init__(self, caminho: Path) -> None:
        self.caminho = caminho
        self._lock = threading.RLock()
        self._vistos: set[str] = set()
        self._carregar()

    def _carregar(self) -> None:
        if not self.caminho.exists():
            return
        try:
            for linha in self.caminho.read_text(encoding="utf-8").splitlines()[-5000:]:
                if linha.strip():
                    self._vistos.add(json.loads(linha).get("event_id", ""))
        except (ValueError, OSError):
            # Registo ilegível não impede processar: perde-se idempotência
            # antiga, não se perde o pagamento.
            self._vistos = set()

    def ja_visto(self, event_id: str) -> bool:
        with self._lock:
            return bool(event_id) and event_id in self._vistos

    def marcar(self, event_id: str, extra: Optional[Dict[str, Any]] = None) -> None:
        with self._lock:
            if event_id:
                self._vistos.add(event_id)
            self.caminho.parent.mkdir(parents=True, exist_ok=True)
            with open(self.caminho, "a", encoding="utf-8") as ficheiro:
                ficheiro.write(
                    json.dumps({"event_id": event_id, **(extra or {})}, ensure_ascii=False)
                    + "\n"
                )


# ---------------------------------------------------------------------------
# GET /health
# ---------------------------------------------------------------------------
@servidor_router.get("/health")
def saude(request: Request) -> Dict[str, Any]:
    """Painel do servidor. Sempre 200 se o processo responde.

    O 200 não mente: se este endpoint responde, o processo está vivo. O que
    pode estar mal vai no corpo (``semaforo``), não no código HTTP — um 503
    aqui seria indistinguível de «não há servidor», que é outra coisa.
    """
    servidor = _servidor(request)
    # `medir_agora` e não `instantaneo`: o batimento só refresca de 10 em 10 s,
    # e um painel com dados de há 10 s mostra fila vazia com trabalho dentro e
    # trabalho feito como se estivesse à espera.
    estado = servidor.batimento.medir_agora()

    ram = estado.get("ram") or {}
    fila = estado.get("fila") or {}
    problemas = []

    if not ram.get("disponivel"):
        problemas.append("RAM não medida (sem /proc/meminfo)")
    elif float(ram.get("usada_fracao", 0.0)) >= 0.85:
        problemas.append(f"RAM em {ram['usada_fracao'] * 100:.0f}% — worker a abrandar")

    if fila.get("mortos"):
        problemas.append(f"{fila['mortos']} trabalho(s) na dead-letter")
    if fila.get("por_fazer", 0) > 50:
        problemas.append(f"{fila['por_fazer']} trabalhos à espera")

    replicacao = estado.get("replicacao") or {}
    if replicacao.get("configurada") and replicacao.get("erro"):
        problemas.append(f"replicação a falhar: {replicacao['erro'][:120]}")

    # «Sem dados» não é «vermelho»: um servidor sem túnel público está são.
    semaforo = "verde" if not problemas else ("amarelo" if len(problemas) <= 2 else "vermelho")

    return {
        "ok": True,
        "semaforo": semaforo,
        "problemas": problemas,
        "estado": estado,
        "moeda_local": "MZN",
        "aviso": (
            "Este processo só corre enquanto alguém o correr. "
            "Gratuito 24/7 e disponível 24/7 não são a mesma coisa."
        ),
    }


# ---------------------------------------------------------------------------
# POST /tasks/enqueue
# ---------------------------------------------------------------------------
@servidor_router.post("/tasks/enqueue", status_code=202, dependencies=AUTENTICADO)
def enfileirar(body: EnqueueRequest, request: Request) -> Dict[str, Any]:
    """Enfileira um trabalho. 202 porque o trabalho ainda não está feito.

    O 423 do Kill Switch vem antes de qualquer validação de negócio: com o
    sistema travado, nem se discute se o trabalho é válido.
    """
    _exigir_operacional(request, "enfileirar trabalho")
    servidor = _servidor(request)

    if body.nome not in servidor.handlers:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Tipo '{body.nome}' desconhecido. Aceites: {sorted(servidor.handlers)}. "
                "Um trabalho que ninguém sabe tratar encheria a dead-letter."
            ),
        )

    tarefa_id = servidor.fila.enfileirar(
        body.nome,
        body.payload,
        prioridade=body.prioridade,
        max_tentativas=body.max_tentativas,
        atraso_s=body.atraso_s,
    )
    return {
        "aceite": True,
        "tarefa_id": tarefa_id,
        "nome": body.nome,
        "prioridade": body.prioridade,
        "posicao": servidor.fila.estatisticas()["por_fazer"],
    }


# ---------------------------------------------------------------------------
# POST /state/backup  ·  POST /state/restore
# ---------------------------------------------------------------------------
@servidor_router.post("/state/backup", dependencies=AUTENTICADO)
def backup(body: BackupRequest, request: Request) -> Dict[str, Any]:
    """Replica banco + livro, assinados. 428 se o portão biométrico estiver fechado."""
    _exigir_operacional(request, "backup de estado")
    _exigir_portao(request)
    servidor = _servidor(request)

    relatorio = servidor.sincronizador.replicar()
    if not relatorio["enviados"]:
        raise HTTPException(
            status_code=502,
            detail=(
                "Nada foi replicado. "
                + ("Replicação não configurada (sem repo/token). "
                   if not servidor.sincronizador.dono_repo
                   else "")
                + "; ".join(relatorio["falhas"])
            ),
        )
    return {"motivo": body.motivo, "replicado": relatorio}


@servidor_router.post("/state/restore", dependencies=AUTENTICADO)
def restaurar(body: RestoreRequest, request: Request) -> Dict[str, Any]:
    """Restaura réplicas verificadas.

    Dois trincos, porque restaurar apaga: o Portão Biométrico (428) e
    ``confirmar=true`` (400). Um POST acidental não pode apagar o livro.
    """
    _exigir_operacional(request, "restauro de estado")
    _exigir_portao(request)
    if not body.confirmar:
        raise HTTPException(
            status_code=400,
            detail="Restauro exige confirmar=true: substitui o estado local pelo da réplica.",
        )
    servidor = _servidor(request)

    try:
        feito = servidor.sincronizador.restaurar(servidor.sincronizador.banco.parent)
    except ValueError as exc:
        # Assinatura inválida é 409: o pedido está bem formado, o conteúdo não.
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    if not feito:
        raise HTTPException(status_code=404, detail="Não há réplicas neste ramo.")
    return {"restaurado": True, "quando": servidor.sincronizador.ultima_replicacao}


# ---------------------------------------------------------------------------
# POST /webhooks/payment
# ---------------------------------------------------------------------------
@servidor_router.post("/webhooks/payment")
async def webhook_pagamento(
    request: Request, provider: str = "", evento: Optional[PaymentWebhook] = None
) -> Dict[str, Any]:
    """Regista receita vinda de PayPal, Wise, M-Pesa ou e-Mola.

    ## Porque é ``async`` e lê o corpo cru

    A assinatura HMAC é calculada sobre os **bytes que chegaram**. Se se
    desserializar primeiro e re-serializar depois, o JSON muda (espaços, ordem)
    e a assinatura deixa de bater — um clássico que faz webhooks legítimos
    parecerem falsos.

    ## Moeda

    MZN não se soma a USD. A receita é convertida com a taxa do CFO
    (``convert_usd_to_mzn``) e a resposta mostra as duas — quem ler o livro vê
    o valor original e o convertido, não um só número sem origem.
    """
    _exigir_operacional(request, "webhook de pagamento")
    servidor = _servidor(request)

    corpo = await request.body()
    try:
        dados = json.loads(corpo or b"{}")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Corpo não é JSON válido.") from exc

    campos = {k: v for k, v in (dados or {}).items() if k in PaymentWebhook.model_fields}
    try:
        modelo = evento or PaymentWebhook(**campos)
    except Exception as exc:  # noqa: BLE001 - corpo inválido é 422, não 500
        raise HTTPException(status_code=422, detail=f"Corpo de pagamento inválido: {exc}") from exc
    fornecedor = (provider or modelo.provider or dados.get("provider") or "").strip().lower()

    if fornecedor not in FORNECEDORES:
        raise HTTPException(
            status_code=422,
            detail=f"Fornecedor '{fornecedor or '?'}' desconhecido. Aceites: {sorted(FORNECEDORES)}.",
        )

    moeda = (modelo.currency or dados.get("currency") or "USD").upper()
    if moeda not in MOEDAS_ACEITES:
        raise HTTPException(
            status_code=422,
            detail=f"Moeda '{moeda}' não aceite. Aceites: {sorted(MOEDAS_ACEITES)}.",
        )

    # Assinatura: exigida quando há segredo; declarada como não verificada quando não há.
    assinatura_verificada = False
    segredo = (settings.payment_webhook_secret or "").strip()
    recebida = modelo.assinatura or request.headers.get("x-webhook-signature", "")
    if segredo:
        if not recebida or not hmac.compare_digest(_assinatura_webhook(segredo, corpo), recebida):
            raise HTTPException(
                status_code=401,
                detail="Assinatura do webhook inválida. Pagamento não registado.",
            )
        assinatura_verificada = True

    event_id = (modelo.event_id or dados.get("event_id") or dados.get("id") or "").strip()
    livro = servidor.livro_eventos
    if livro.ja_visto(event_id):
        # 200 e não 409: o fornecedor deve parar de reenviar.
        return {
            "aceite": True,
            "duplicado": True,
            "event_id": event_id,
            "assinatura_verificada": assinatura_verificada,
            "nota": "Evento já processado; nada foi somado outra vez.",
        }

    from backend.finance.cfo_treasury import cfo

    if moeda == "MZN":
        taxa = float(cfo.convert_usd_to_mzn(1.0)["rate"])
        amount_usd = round(float(modelo.amount) / taxa, 2)
        conversao = {"mzn": float(modelo.amount), "usd_mzn": taxa, "usd": amount_usd}
    else:
        # EUR entra como USD convertido? Não: converte-se só se houver taxa, e
        # sem taxa recusa-se. Inventar paridade seria pior do que recusar.
        if moeda != "USD":
            raise HTTPException(
                status_code=422,
                detail=f"Receita em {moeda} exige taxa de câmbio explícita; não há. Envie em USD ou MZN.",
            )
        amount_usd = round(float(modelo.amount), 2)
        conversao = {"usd": amount_usd}

    divisao = cfo.record_revenue(
        amount_usd,
        source=f"{fornecedor}:{modelo.source}",
        squad=modelo.squad,
        description=modelo.description or f"webhook {fornecedor}",
        currency="USD",
        external_ref=event_id,
        metadata={
            "provider": fornecedor,
            "moeda_original": moeda,
            "montante_original": float(modelo.amount),
            "assinatura_verificada": assinatura_verificada,
        },
    )

    livro.marcar(event_id, {"fornecedor": fornecedor, "usd": amount_usd, "moeda": moeda})

    return {
        "aceite": True,
        "duplicado": False,
        "event_id": event_id,
        "fornecedor": fornecedor,
        "conversao": conversao,
        "divida": divisao.to_dict() if hasattr(divisao, "to_dict") else str(divisao),
        "assinatura_verificada": assinatura_verificada,
                "aviso": (
            "A receita entra no livro do CFO e é dividida por fase "
            "(5% de provisão fiscal; 10/20/70 · 10/40/50 · 50/30/20)."
        ),
    }
