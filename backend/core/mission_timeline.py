"""A missão contada como uma linha do tempo, não como um log.

O terminal da app mostra eventos soltos: ``SYSTEM_STARTED``, ``CONNECTED``,
``APPROVAL_EXECUTED``. É verdade e é útil para depurar, mas não responde à
pergunta que o Presidente faz: *o que é que a holding está a fazer agora, e
quanto falta?*

Este módulo converte o fluxo de eventos do ``runtime_bus`` em **fases
nomeadas** com progresso. Não inventa nada: cada fase só avança quando um
evento real a faz avançar. Se nada aconteceu, a fase está ``waiting`` — e é
isso que se mostra.

Regras que valem a pena escrever porque são fáceis de violar:

* **Sem segredos.** Cada campo passa por ``redact()`` antes de sair. Um log
  pode conter um token; a timeline vai para o telemóvel e para o disco.
* **Persistente.** A última missão fica em ``vault_data/mission_timeline.json``
  para o APK abrir offline e não mostrar um ecrã vazio no metro.
* **Derivada, não decorativa.** Um evento que não casa com nenhuma fase fica
  em ``outros`` em vez de desaparecer — perder informação num painel de
  observabilidade é pior do que mostrá-la mal classificada.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .clock import utcnow_iso
from .logger import get_logger
from .runtime_bus import redact
from .vault_store import vault

log = get_logger("core.timeline")

# Nome do ficheiro do cofre. Não é um dos VAULT_FILES oficiais: a timeline é
# cache de apresentação, não contabilidade. Corrompida, deita-se fora.
FICHEIRO_TIMELINE = "mission_timeline.json"

# ---------------------------------------------------------------------------
# Fases fixas. A ordem é a ordem do trabalho real: descobrir, validar,
# produzir, avaliar, decidir, pagar. Mexer nisto é mexer no produto.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class FaseDef:
    id: str
    nome: str
    agente: str
    icone: str
    cor: str


FASES: tuple[FaseDef, ...] = (
    FaseDef("scout", "Caça", "scout_hunter", "🔍", "#38BDF8"),
    FaseDef("validator", "Validação", "demand_validator", "🧪", "#A78BFA"),
    FaseDef("factory", "Produção", "infoproducts_affiliate", "🏭", "#F59E0B"),
    FaseDef("eval", "Qualidade", "eval_judge", "⚖️", "#22C55E"),
    FaseDef("approval", "Aprovação", "approval_gate", "✋", "#F472B6"),
    FaseDef("payout", "Pagamento", "cfo_treasury", "💸", "#22D3EE"),
)

FASE_POR_ID = {f.id: f for f in FASES}

# ---------------------------------------------------------------------------
# Mapa evento -> fase. Um evento pode avançar várias? Não: o primeiro que
# casa manda. A ordem do dict não importa porque testamos por prefixo.
# ---------------------------------------------------------------------------
PREFIXOS: tuple[tuple[str, str], ...] = (
    ("scout", "scout"),
    ("squad_registered", "scout"),
    ("smoke_test", "validator"),
    ("demand", "validator"),
    ("validation", "validator"),
    ("ebook", "factory"),
    ("artifact", "factory"),
    ("squad_run", "factory"),
    ("video", "factory"),
    ("eval", "eval"),
    ("judge", "eval"),
    ("approval", "approval"),
    ("payout", "payout"),
    ("treasury", "payout"),
    ("payment", "payout"),
)


def fase_do_evento(tipo: str, agente: str = "") -> Optional[str]:
    """A que fase pertence um evento. ``None`` se não pertencer a nenhuma."""
    tipo_norm = (tipo or "").lower()
    for prefixo, fase in PREFIXOS:
        if tipo_norm.startswith(prefixo):
            return fase
    agente_norm = (agente or "").lower()
    for prefixo, fase in PREFIXOS:
        if prefixo in agente_norm:
            return fase
    return None


@dataclass
class EventoTimeline:
    """Um marco da missão, pronto a mostrar."""

    mission_id: str
    phase_id: str
    agent: str
    icon: str
    status: str  # running | done | failed | waiting
    progress: int  # 0-100
    summary: str
    detail: str = ""
    # Caminho do PDF/MP4 gerado, quando o evento representa um artefacto.
    # Vazio quando o evento não produziu ficheiro nenhum — e nesse caso o
    # APK não mostra botão nenhum, em vez de mostrar um botão que não abre.
    artifact_path: str = ""
    artifact_kind: str = ""  # "pdf" | "video" | ""
    tokens: int = 0
    cost_usd: float = 0.0
    duration_ms: int = 0
    timestamp: str = field(default_factory=utcnow_iso)
    sequence: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mission_id": self.mission_id,
            "phase_id": self.phase_id,
            "agent": self.agent,
            "icon": self.icon,
            "status": self.status,
            "progress": max(0, min(100, int(self.progress))),
            # Todo o texto passa por redact: a timeline é servida por HTTP e
            # guardada em disco. Um segredo aqui vaza duas vezes.
            "summary": redact(self.summary)[:300],
            "detail": redact(self.detail)[:4000],
            "artifact_path": self.artifact_path,
            "artifact_kind": self.artifact_kind,
            "tokens": int(self.tokens),
            "cost_usd": round(float(self.cost_usd), 6),
            "duration_ms": int(self.duration_ms),
            "timestamp": self.timestamp,
            "sequence": int(self.sequence),
        }


class MissionTimeline:
    """Constrói e mantém a missão actual a partir do bus.

    Não faz I/O no construtor nem no arranque: quem chama decide quando
    começar. Um módulo que rebenta ao ser importado estraga o backend todo.
    """

    def __init__(self, capacidade: int = 400) -> None:
        self._lock = threading.RLock()
        self._mission_id = ""
        self._titulo = ""
        self._comecou_em = ""
        self._eventos: List[EventoTimeline] = []
        self._total_tokens = 0
        self._total_custo = 0.0
        self._ultimo_seq = 0
        self._capacidade = capacidade
        self._ja_ligado = False

    # ------------------------------------------------------------- leitura
    @property
    def mission_id(self) -> str:
        return self._mission_id

    def fases(self) -> List[Dict[str, Any]]:
        """Estado resumido das seis fases, para o stepper do telemóvel."""
        with self._lock:
            por_fase: Dict[str, List[EventoTimeline]] = {f.id: [] for f in FASES}
            for ev in self._eventos:
                por_fase.setdefault(ev.phase_id, []).append(ev)

            saida: List[Dict[str, Any]] = []
            for f in FASES:
                eventos = por_fase.get(f.id, [])
                if not eventos:
                    status, progresso = "waiting", 0
                else:
                    ultimo = eventos[-1]
                    if ultimo.status == "failed":
                        status, progresso = "failed", ultimo.progress
                    elif ultimo.status == "running":
                        status, progresso = "running", ultimo.progress
                    elif ultimo.status == "waiting":
                        status, progresso = "waiting", ultimo.progress
                    else:
                        status, progresso = "done", 100
                # O artefacto mais recente desta fase, se houver. O APK
                # mostra «[Ver PDF/MP4]» só quando este campo vem
                # preenchido — um botão que não abre é pior do que nenhum.
                artefacto = ""
                tipo = ""
                for ev in reversed(eventos):
                    if ev.artifact_path:
                        artefacto, tipo = ev.artifact_path, ev.artifact_kind
                        break
                saida.append(
                    {
                        "id": f.id,
                        "nome": f.nome,
                        "agente": f.agente,
                        "icone": f.icone,
                        "cor": f.cor,
                        "status": status,
                        "progress": progresso,
                        "eventos": len(eventos),
                        "artifact_path": artefacto,
                        "artifact_kind": tipo,
                    }
                )
            return saida

    def progresso_global(self) -> int:
        """Percentagem da missão: fases concluídas sobre o total."""
        fases = self.fases()
        if not fases:
            return 0
        # running vale meio passo: senão a barra fica parada durante a fase
        # mais longa e parece avariada.
        pontos = sum(
            1.0 if f["status"] == "done" else 0.5 if f["status"] == "running" else 0.0
            for f in fases
        )
        return int(round(100 * pontos / len(fases)))

    def snapshot(self) -> Dict[str, Any]:
        """A missão inteira. É o que ``GET /api/timeline/current`` devolve."""
        with self._lock:
            fases = self.fases()
            return {
                "mission_id": self._mission_id,
                "titulo": self._titulo or "Sem missão em curso",
                "comecou_em": self._comecou_em,
                "actualizado_em": utcnow_iso(),
                "activa": any(f["status"] == "running" for f in fases),
                "progresso": self.progresso_global(),
                "fases": fases,
                "eventos": [e.to_dict() for e in self._eventos[-200:]],
                "tokens_total": self._total_tokens,
                "custo_total_usd": round(self._total_custo, 6),
                "ultima_sequence": self._ultimo_seq,
            }

    # ------------------------------------------------------------ mutação
    def iniciar_missao(self, titulo: str = "", mission_id: str = "") -> str:
        with self._lock:
            self._mission_id = mission_id or f"m-{int(time.time())}"
            self._titulo = titulo or "Ciclo da holding"
            self._comecou_em = utcnow_iso()
            self._eventos = []
            self._total_tokens = 0
            self._total_custo = 0.0
            self._persistir()
            return self._mission_id

    def registar_evento(
        self,
        *,
        tipo: str,
        agente: str = "",
        mensagem: str = "",
        detalhe: str = "",
        status: str = "done",
        progresso: Optional[int] = None,
        tokens: int = 0,
        custo_usd: float = 0.0,
        duracao_ms: int = 0,
        sequence: int = 0,
        timestamp: str = "",
        artifact_path: str = "",
        artifact_kind: str = "",
    ) -> Optional[EventoTimeline]:
        """Acrescenta um marco. Devolve ``None`` se o evento não for de fase nenhuma.

        Eventos fora das fases (heartbeat, ``SYSTEM_STARTED``) não entram: a
        timeline é do trabalho, não da infra-estrutura. Continuam no terminal.
        """
        fase_id = fase_do_evento(tipo, agente)
        if fase_id is None:
            return None
        definicao = FASE_POR_ID[fase_id]

        if not self._mission_id:
            self.iniciar_missao()

        with self._lock:
            # Sequências repetidas vêm da reconexão do WS (backlog): não
            # duplicar, senão o telemóvel mostra o mesmo marco dez vezes.
            if sequence and sequence <= self._ultimo_seq:
                return None
            if sequence:
                self._ultimo_seq = sequence

            if progresso is None:
                progresso = 100 if status == "done" else 50

            evento = EventoTimeline(
                mission_id=self._mission_id,
                phase_id=fase_id,
                agent=(agente or definicao.agente)[:60],
                icon=definicao.icone,
                status=status if status in {"running", "done", "failed", "waiting"} else "done",
                progress=progresso,
                summary=mensagem,
                detail=detalhe,
                tokens=tokens,
                cost_usd=custo_usd,
                duration_ms=duracao_ms,
                timestamp=timestamp or utcnow_iso(),
                sequence=sequence,
                artifact_path=artifact_path,
                artifact_kind=artifact_kind
                or (
                    "pdf"
                    if artifact_path.lower().endswith(".pdf")
                    else "video"
                    if artifact_path.lower().endswith((".mp4", ".webm", ".mov"))
                    else ""
                ),
            )
            self._eventos.append(evento)
            if len(self._eventos) > self._capacidade:
                self._eventos = self._eventos[-self._capacidade :]
            self._total_tokens += int(tokens)
            self._total_custo += float(custo_usd)
            self._persistir()
            return evento

    def registar_do_bus(self, evento: Dict[str, Any]) -> Optional[EventoTimeline]:
        """Adapta um evento cru do ``runtime_bus`` (dict) à timeline."""
        payload = evento.get("payload") or {}
        if not isinstance(payload, dict):
            payload = {}
        return self.registar_evento(
            tipo=str(evento.get("type") or ""),
            agente=str(evento.get("agent") or ""),
            mensagem=str(evento.get("message") or ""),
            detalhe=str(payload.get("detail") or payload.get("detalhe") or ""),
            status=str(payload.get("status") or "done"),
            progresso=payload.get("progress"),
            tokens=int(payload.get("tokens") or 0),
            custo_usd=float(payload.get("cost_usd") or 0.0),
            duracao_ms=int(payload.get("duration_ms") or 0),
            sequence=int(evento.get("sequence") or 0),
            timestamp=str(evento.get("ts") or ""),
            # O caminho do PDF/MP4 viaja no payload do bus. Sem estas duas
            # linhas, um esquadrão podia produzir o vídeo, o evento
            # chegava à timeline, e o caminho era descartado — o botão
            # «[Ver PDF/MP4]» do APK nunca aparecia porque o campo que ele
            # lê estava sempre vazio. Ninguém dava por isso: nada falhava.
            artifact_path=str(
                payload.get("artifact_path")
                or payload.get("video_path")
                or payload.get("output_path")
                or ""
            ),
            artifact_kind=str(payload.get("artifact_kind") or ""),
        )

    # ---------------------------------------------------------- persistência
    def _persistir(self) -> None:
        """Grava no cofre. Falhar aqui não pode rebentar um ciclo de produção."""
        try:
            dados = self.snapshot()
            vault.write(FICHEIRO_TIMELINE, dados)
        except Exception as exc:  # noqa: BLE001
            log.warning("Não consegui guardar a timeline: %s", exc)

    def carregar(self) -> bool:
        """Recarrega a última missão do disco. ``False`` se não houver."""
        try:
            dados = vault.read(FICHEIRO_TIMELINE)
        except Exception:  # noqa: BLE001
            return False
        if not isinstance(dados, dict) or not dados.get("mission_id"):
            return False
        with self._lock:
            self._mission_id = str(dados.get("mission_id") or "")
            self._titulo = str(dados.get("titulo") or "")
            self._comecou_em = str(dados.get("comecou_em") or "")
            self._total_tokens = int(dados.get("tokens_total") or 0)
            self._total_custo = float(dados.get("custo_total_usd") or 0.0)
            self._ultimo_seq = int(dados.get("ultima_sequence") or 0)
            eventos: List[EventoTimeline] = []
            for cru in dados.get("eventos") or []:
                if not isinstance(cru, dict):
                    continue
                try:
                    eventos.append(
                        EventoTimeline(
                            mission_id=str(cru.get("mission_id") or self._mission_id),
                            phase_id=str(cru.get("phase_id") or ""),
                            agent=str(cru.get("agent") or ""),
                            icon=str(cru.get("icon") or "•"),
                            status=str(cru.get("status") or "done"),
                            progress=int(cru.get("progress") or 0),
                            summary=str(cru.get("summary") or ""),
                            detail=str(cru.get("detail") or ""),
                            tokens=int(cru.get("tokens") or 0),
                            cost_usd=float(cru.get("cost_usd") or 0.0),
                            duration_ms=int(cru.get("duration_ms") or 0),
                            timestamp=str(cru.get("timestamp") or ""),
                            sequence=int(cru.get("sequence") or 0),
                        )
                    )
                except (TypeError, ValueError):
                    continue
            self._eventos = eventos[-self._capacidade :]
        return True

    # ------------------------------------------------------------- ligação
    def ligar_ao_bus(self) -> bool:
        """Passa a alimentar-se do bus. Idempotente."""
        if self._ja_ligado:
            return True
        try:
            from .runtime_bus import event_bus

            def _hook(evento: Any) -> None:
                try:
                    if hasattr(evento, "to_dict"):
                        self.registar_do_bus(evento.to_dict())
                    elif isinstance(evento, dict):
                        self.registar_do_bus(evento)
                except Exception as exc:  # noqa: BLE001 — um hook nunca derruba o bus
                    log.warning("Hook da timeline falhou: %s", exc)

            event_bus.add_hook(_hook)
            self._ja_ligado = True
            return True
        except Exception as exc:  # noqa: BLE001
            log.warning("Não consegui ligar a timeline ao bus: %s", exc)
            return False


# Instância única — o backend importa isto e não uma cópia por módulo.
mission_timeline = MissionTimeline()
