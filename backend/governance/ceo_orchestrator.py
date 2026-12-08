"""CEO Orquestrador: coordena o ciclo completo da holding.

Um ciclo (agendado a cada 6h pelo GitHub Actions ou on-demand pelo APK) executa:

  1. **Kill switch** — se activo, aborta antes de qualquer gasto.
  2. **Higiene** — expira aprovações vencidas e reavalia smoke tests.
  3. **Caça** — ``ScoutHunter`` procura oportunidades (se o intervalo passou).
  4. **Validação** — cria smoke tests para as melhores propostas (limite por ciclo).
  5. **Produção** — esquadrões produzem **apenas** para smoke tests aprovados.
  6. **Contabilidade** — TTFD/CAC/LTV e Regra de Abate; abates viram pedidos
     de aprovação ``kill_squad`` (nunca execução silenciosa).
  7. **RH** — reescreve prompts de agentes com ROI baixo.
  8. **Jurídico** — auditoria de licenças do repositório.
  9. **Tesouraria** — recalcula a fase e consolida o relatório.
 10. **Anti-fadiga** — agrupa tudo num único *batch* de aprovações com resumo
     para o APK/Telegram.

O ciclo é idempotente e serializado (um único ciclo corre de cada vez).
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from pathlib import Path

from ..config.settings import settings
from ..core.approvals import approval_gate
from ..core.clock import days_since, utcnow_iso
from ..core.errors import KillSwitchActive
from ..core.logger import get_logger
from ..core.runtime_bus import event_bus
from ..core.security_guard import kill_switch
from ..core.shared_memory import shared_memory
from ..core.vault_store import SQUAD_METRICS, vault
from ..finance.cfo_treasury import cfo
from ..governance.accountant_auditor import accountant
from ..governance.hr_department import hr_department
from ..governance.legal_compliance import legal_department
from ..squads.infoproducts_affiliate_squad import infoproducts_squad
from ..squads.micro_saas_dev_squad import micro_saas_squad
from ..squads.scout_hunter import scout_hunter
from ..squads.storefront_publisher import Produto, storefront
from ..squads.video_factory_squad import video_factory
from .publicacao import executar_publicacoes_aprovadas
from ..validation.demand_validator import demand_validator

log = get_logger("governance.ceo")

MAX_PROPOSALS_PER_CYCLE = 3
MAX_PRODUCTIONS_PER_CYCLE = 2
CYCLE_HISTORY_LIMIT = 60


@dataclass
class CycleReport:
    cycle_id: str
    status: str
    started_at: str
    finished_at: str = ""
    duration_seconds: float = 0.0
    steps: List[Dict[str, Any]] = field(default_factory=list)
    approvals_created: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    summary: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "cycle_id": self.cycle_id,
            "status": self.status,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_seconds": round(self.duration_seconds, 2),
            "steps": self.steps,
            "approvals_created": list(self.approvals_created),
            "errors": list(self.errors),
            "summary": self.summary,
        }


def _estado_cloud_seguro() -> Dict[str, Any]:
    """Estado da Automaton Cloud, ou um motivo honesto para não o ter.

    Import tardio de propósito: ``ceo_orchestrator`` é importado por
    ``backend.main`` **antes** de a cloud ser montada. Um import no topo do
    módulo fecharia o ciclo e o produto não arrancava — o mesmo tipo de erro
    que já apagou este app uma vez.
    """
    try:
        from backend.main import _estado_cloud

        return _estado_cloud()
    except Exception as exc:  # pragma: no cover - durante arranque
        return {
            "estado": "indeterminado",
            "erro": f"{type(exc).__name__}: {exc}",
            "subsistemas": [],
        }


def _estado_ias_seguro() -> Dict[str, Any]:
    """Estado das IAs gratuitas e do trabalho que espera por elas.

    Duas perguntas que o dashboard NÃO respondia, e sem as quais «tudo ok» é
    uma afirmação que ninguém verificou:

      1. Há alguma IA viva? Se não houver, tudo o que aparece escrito no app
         foi heurística local, e tem de ser lido como tal.
      2. Há trabalho acumulado à espera de uma IA? Uma holding parada e uma
         holding saudável eram indistinguíveis: o ``/system/status`` dizia «ok»,
         o tesouro dizia US$ 0, e ninguém sabia que havia dezenas de tarefas
         adiadas à espera de um modelo.

    Nunca sonda a rede — isso demora segundos e gasta o limite dos provedores.
    Devolve o que já se sabe, e diz ``nao_sondado`` quando não se sabe nada. A
    sonda explícita fica em ``GET /ia/vigia?sondar=true``.

    Import tardio pelo mesmo motivo de :func:`_estado_cloud_seguro`: ``main``
    ainda não acabou de carregar quando isto é chamado pela primeira vez.
    """
    try:
        from backend.main import _fila_de_trabalho, _ultimo_relatorio_ia

        relatorio = _ultimo_relatorio_ia
        if relatorio is None:
            vigia: Dict[str, Any] = {
                "veredicto": "nao_sondado",
                "sondas": [],
                "nota": (
                    "Nunca se perguntou aos provedores se estão vivos. "
                    "GET /ia/vigia?sondar=true responde. Até lá, texto sem "
                    "marca de IA é heurística local."
                ),
            }
        else:
            dados = relatorio if isinstance(relatorio, dict) else relatorio.to_dict()
            vigia = {
                "veredicto": dados.get("veredicto", "desconhecido"),
                "sondas": [
                    {
                        "nome": s.get("nome", ""),
                        "estado": s.get("estado", ""),
                        "latencia_ms": s.get("latencia_ms", 0),
                    }
                    for s in dados.get("sondas", [])
                ],
                "nota": dados.get("nota", ""),
            }

        fila = _fila_de_trabalho().resumo()
        return {"vigia": vigia, "fila": fila}
    except Exception as exc:  # pragma: no cover - durante arranque
        return {
            "vigia": {"veredicto": "indeterminado", "sondas": [], "nota": ""},
            "fila": {"total": 0, "por_fazer": 0, "adiados_por_falta_de_llm": 0},
            "erro": f"{type(exc).__name__}: {exc}",
        }


class CEOOrchestrator:
    """Coordena todas as camadas. Um ciclo de cada vez (lock global)."""

    def __init__(self) -> None:
        self._cycle_lock = threading.Lock()
        self._last_cycle: Optional[Dict[str, Any]] = None

    # ------------------------------------------------------------------ estado
    def _metrics(self) -> Dict[str, Any]:
        data = vault.read(SQUAD_METRICS)
        if not isinstance(data.get("cycles"), list):
            data["cycles"] = []
        return data

    def last_cycle(self) -> Optional[Dict[str, Any]]:
        if self._last_cycle is not None:
            return self._last_cycle
        cycles = self._metrics().get("cycles", [])
        return cycles[-1] if cycles else None

    def cycle_history(self, limit: int = 20) -> List[Dict[str, Any]]:
        return list(reversed(self._metrics().get("cycles", [])[-limit:]))

    def _passo(self, report: CycleReport, entrada: Dict[str, Any]) -> None:
        """Acrescenta um passo e grava imediatamente.

        Existe para não haver um `append` sem gravação: a versão anterior
        tinha onze appends e uma gravação, e o ciclo morria sem rasto.
        """
        report.steps.append(entrada)
        self._persist_cycle(report)

    def _persist_cycle(self, report: CycleReport) -> None:
        """Grava o ciclo no cofre. Chamado a cada passo E no fim.

        Antes só era chamado no fim, e o resultado media-se: um ciclo morto
        com SIGKILL a meio não deixava **nada** — nem o registo de que
        tinha começado. O cofre ficava sem `cycles` e a app não tinha como
        saber que houve um ciclo interrompido.

        Agora o registo é *upsert* por `cycle_id`: o mesmo ciclo é
        reescrito a cada passo, em vez de acrescentado. Sem isto, a
        gravação por passo enchia o histórico com dez entradas do mesmo
        ciclo, cada uma mais completa que a anterior.

        É o mesmo princípio dos checkpoints do LangGraph: o estado tem de
        estar em disco entre passos, não só no fim.
        """
        with vault.transaction(SQUAD_METRICS) as data:
            cycles = data.setdefault("cycles", [])
            registo = report.to_dict()
            for i, existente in enumerate(cycles):
                if existente.get("cycle_id") == registo.get("cycle_id"):
                    cycles[i] = registo
                    break
            else:
                cycles.append(registo)
            data["cycles"] = cycles[-CYCLE_HISTORY_LIMIT:]

    def status_snapshot(self) -> Dict[str, Any]:
        """Estado consolidado para o APK (dashboard de topo)."""
        treasury = cfo.snapshot()
        portfolio = accountant.portfolio()
        pending = approval_gate.pending_batches()
        smoke = demand_validator.report()
        return {
            "kill_switch": kill_switch.status(),
            "treasury": {
                "phase": treasury["phase"],
                "phase_name": treasury["phase_meta"]["name"],
                "total_assets_usd": treasury["total_assets_usd"],
                "balances_usd": treasury["balances_usd"],
                "balances_mzn": treasury["balances_mzn"],
                "monthly_revenue_usd": treasury["monthly_revenue_usd"],
            },
            "portfolio": portfolio["summary"],
            "approvals": {
                "pending": pending["pending_count"],
                "critical": pending["critical_count"],
                "pending_usd": pending["total_pending_usd"],
            },
            "validation": smoke["summary"],
            "cemetery": shared_memory.stats(),
            "last_cycle": self.last_cycle(),
            "budget": {
                "daily_cap_usd": settings.daily_spend_cap_usd,
                "per_agent_cap_usd": settings.per_agent_daily_cap_usd,
                "approval_threshold_usd": settings.approval_threshold_usd,
            },
        "generated_at": utcnow_iso(),
        # A cloud não é um detalhe de implementação: se estiver em baixo, o dono
        # tem de o ver aqui, no topo do APK, e não descobri-lo quando um
        # despacho falha sem explicação.
        "cloud": _estado_cloud_seguro(),
        # As IAs e a fila, no mesmo sítio que a cloud: o dono tem de ver aqui,
        # no topo, que uma tarefa está à espera de um modelo — e não descobrir
        # mais tarde que a holding esteve parada três dias a dizer «ok».
        "ias": _estado_ias_seguro(),
    }

    # ------------------------------------------------------------------- ciclo
    def run_cycle(
        self,
        *,
        source: str = "scheduler",
        force_scan: bool = False,
        produce: bool = True,
        producao_ativa: bool = True,
    ) -> Dict[str, Any]:
        """Executa um ciclo completo. Devolve o relatório.

        `producao_ativa` decide se este ciclo produz uma peça nova (vídeo).
        É separado de `produce` porque são coisas diferentes: `produce` é
        «autorizado a produzir o que a demanda validou» (e já existia);
        `producao_ativa` é «este turno paga os minutos de renderização».
        O turno nocturno desliga o segundo e mantém o primeiro.
        """
        if not self._cycle_lock.acquire(blocking=False):
            log.info("Ciclo já em execução; pedido de %s ignorado.", source)
            return {
                "status": "busy",
                "message": "Já existe um ciclo em execução.",
                "last_cycle": self.last_cycle(),
            }
        started = time.monotonic()
        report = CycleReport(
            cycle_id="cyc_" + utcnow_iso().replace(":", "").replace("-", "")[:15],
            status="running",
            started_at=utcnow_iso(),
        )
        # Registo em disco ANTES do primeiro passo. Se o processo morrer
        # agora, já existe a prova de que este ciclo começou.
        self._persist_cycle(report)
        try:
            # ---- 1. kill switch -------------------------------------------
            if kill_switch.engaged:
                state = kill_switch.status()
                report.status = "aborted"
                report.summary = (
                    f"Ciclo abortado: kill switch activo ({state['reason']})."
                )
                self._passo(report, {"step": "kill_switch", "status": "blocked",
                                     "detail": state})
                report.finished_at = utcnow_iso()
                self._persist_cycle(report)
                event_bus.publish(
                    "cycle_aborted", agent="ceo_orchestrator",
                    message=report.summary, level="critical",
                    payload=state,
                )
                return report.to_dict()

            event_bus.publish(
                "cycle_started",
                agent="ceo_orchestrator",
                message=f"Ciclo iniciado ({source}).",
                payload={"cycle_id": report.cycle_id, "source": source},
            )

            # ---- 2. higiene ------------------------------------------------
            expired = approval_gate.sweep()
            smoke_changed = demand_validator.sweep_expired()
            # Testes criados a partir de respostas gravadas por testes, antes
            # de o cache de cassettes deixar de ler `backend/tests/` em
            # produção. Reconhecidos por prova documental (a ideia existe numa
            # cassette); cancelados, nunca apagados.
            contaminados = []
            try:
                contaminados = demand_validator.arquivar_contaminados_por_cassette()
            except Exception as exc:  # nunca parte o ciclo
                log.warning("Higiene de cassettes falhou: %s", exc)
            self._passo(report, {
                    "step": "hygiene",
                    "status": "ok",
                    "detail": {
                        "approvals_expired": expired,
                        "smoke_tests_decided": smoke_changed,
                        "smoke_tests_contaminados": len(contaminados),
                    },
                }
            )

            # ---- 3. caça ---------------------------------------------------
            should_scan = force_scan or self._scan_due()
            scan_result: Dict[str, Any] = {}
            proposals: List[Dict[str, Any]] = []
            if should_scan:
                try:
                    scout_run = scout_hunter.run(max_viable=MAX_PROPOSALS_PER_CYCLE)
                    scan_result = scout_run.to_dict()
                    proposals = [
                        a for a in scout_run.artifacts
                        if isinstance(a, dict) and a.get("opportunity_id")
                    ]
                    self._passo(report, {
                            "step": "scout",
                            "status": scout_run.status,
                            "detail": {
                                "found": scout_run.metrics.get("total_found"),
                                "viable": scout_run.metrics.get("viable"),
                                "sources_skipped": scout_run.metrics.get("sources_skipped"),
                            },
                        }
                    )
                except Exception as exc:
                    report.errors.append(f"scout: {exc}")
                    log.exception("Scout falhou no ciclo")
                    self._passo(report, {"step": "scout", "status": "error",
                                         "detail": str(exc)})
            else:
                self._passo(report, {"step": "scout", "status": "skipped",
                     "detail": "intervalo mínimo não atingido"}
                )

            # ---- 4. validação (smoke tests para propostas) -----------------
            created_tests: List[Dict[str, Any]] = []
            for proposal in proposals[:MAX_PROPOSALS_PER_CYCLE]:
                try:
                    existing = demand_validator.list_tests(status="running")
                    if any(
                        p["idea"][:80].lower() == proposal["idea"][:80].lower()
                        for p in existing
                    ):
                        continue
                    result = demand_validator.create_smoke_test(
                        idea=proposal["idea"],
                        niche=proposal["niche"],
                        squad_type=proposal["squad_type"],
                        hypothesis=proposal.get("hypothesis", ""),
                        cta=proposal.get("cta", "Quero entrar na lista VIP"),
                        # `0.0` é uma afirmação («custa zero»); `None` é a
                        # ausência de âncora. A regra do projecto é que um
                        # valor não medido aparece como «—» na interface,
                        # nunca como 0.00. O `get(..., 0.0)` transformava
                        # «não sei» em «é grátis».
                        price_anchor_usd=proposal.get("price_anchor_usd"),
                        campaign_source=proposal.get("source", "scout"),
                    )
                    created_tests.append(result["test"])
                except Exception as exc:
                    report.errors.append(f"smoke_test: {exc}")
                    log.info("Smoke test não criado: %s", exc)
            self._passo(report, {
                    "step": "validation",
                    "status": "ok" if created_tests else "skipped",
                    "detail": {
                        "created": len(created_tests),
                        "tests": [
                            {"id": t["id"], "idea": t["idea"][:70]} for t in created_tests
                        ],
                    },
                }
            )

            # ---- 5. produção (só com demanda validada) ---------------------
            productions: List[Dict[str, Any]] = []
            if produce:
                productions = self._produce_for_validated(limit=MAX_PRODUCTIONS_PER_CYCLE)
            self._passo(report, {
                    "step": "production",
                    "status": "ok" if productions else "skipped",
                    "detail": {
                        "count": len(productions),
                        "items": [
                            {
                                "squad_id": p.get("squad_id"),
                                "type": p.get("squad_type"),
                                "status": p.get("status"),
                                "summary": str(p.get("summary", ""))[:160],
                            }
                            for p in productions
                        ],
                    },
                }
            )

            # ---- 5b. publicar o que o Presidente já aprovou ----------------
            #
            # O passo que faltava. A produção cria o `pending` (ver
            # squads/infoproducts_affiliate_squad.py); o Presidente aprova no
            # APK; este passo é o que faz a aprovação valer alguma coisa.
            # Sem ele, «aprovado» era um estado num ficheiro e a loja nunca
            # mudava — o botão parecia não funcionar, e de facto não funcionava.
            #
            # Não decide nada: só executa o que já foi decidido, uma vez cada.
            try:
                publicacoes = executar_publicacoes_aprovadas()
                self._passo(report, {
                        "step": "publicacao",
                        "status": "ok" if publicacoes["publicados"] else "skipped",
                        "detail": {
                            "aprovadas_em_fila": publicacoes["total_aprovadas"],
                            "publicadas": len(publicacoes["publicados"]),
                            "falhadas": len(publicacoes["falhados"]),
                            "saltadas": len(publicacoes["saltados"]),
                        },
                    }
                )
            except Exception as exc:  # nunca derruba o ciclo
                report.errors.append(f"publicacao: {exc}")
                log.warning("Passo de publicação falhou: %s", exc)

            # ---- 5c. a peça do dia ---------------------------------------
            # Produzir é o que distingue uma holding viva de um relógio que
            # decide. Fica ANTES da publicação de propósito: uma peça
            # produzida neste ciclo e aprovada há muito tempo não deve
            # esperar pelo próximo turno para sair.
            #
            # Só corre com produção ligada. O turno da noite (23:00 UTC)
            # passa `producao_ativa=False`: prepara a fila mas não gasta
            # minutos de Actions a renderizar vídeo que ninguém vai ver
            # durante a noite.
            try:
                from ..production.peca_diaria import passo_no_ciclo

                peca = passo_no_ciclo(producao_ativa=producao_ativa)
                self._passo(report, {
                        "step": "producao_diaria",
                        "status": (
                            "ok" if peca.get("approval_id")
                            else ("skipped" if peca.get("skipped") else "failed")
                        ),
                        "detail": {
                            "titulo": peca.get("titulo", ""),
                            "video": bool(peca.get("video")),
                            "approval_id": peca.get("approval_id", ""),
                            "tts_engine": peca.get("tts_engine", ""),
                            "duracao_s": peca.get("duracao_s", 0.0),
                            # O runner é efémero: quem publica depois precisa
                            # do caminho para buscar o ficheiro à cache.
                            "video_local": peca.get("video") or "",
                            "motivo": peca.get("motivo", ""),
                        },
                    }
                )
            except Exception as exc:  # nunca derruba o ciclo
                report.errors.append(f"producao_diaria: {exc}")
                log.warning("Passo de produção diária falhou: %s", exc)

            # ---- 6. contabilidade + regra de abate ------------------------
            audit = accountant.audit_all()
            kill_orders = audit["kill_orders"]
            batch_id = f"batch::{report.cycle_id}"
            for order in kill_orders:
                try:
                    approval_id = approval_gate.request(
                        title=(
                            f"Abater esquadrão {order['squad_id']}: "
                            f"{'; '.join(order['reasons'])[:120]}"
                        ),
                        kind="kill_squad",
                        amount_usd=0.0,
                        reason="; ".join(order["reasons"]),
                        requested_by="accountant_auditor",
                        metadata={"squad_id": order["squad_id"], "verdict": order},
                        batch_id=batch_id,
                    )
                    report.approvals_created.append(approval_id)
                except Exception as exc:
                    report.errors.append(f"kill_approval: {exc}")
            self._passo(report, {
                    "step": "accounting",
                    "status": "ok",
                    "detail": {
                        "evaluated": len(audit["verdicts"]),
                        "kill_orders": len(kill_orders),
                        "watched": audit["watched"],
                    },
                }
            )

            # ---- 7. RH -----------------------------------------------------
            hr_report = hr_department.review_all(auto_rewrite=True)
            self._passo(report, {
                    "step": "hr",
                    "status": "ok",
                    "detail": {
                        "agents_reviewed": len(hr_report["reviews"]),
                        "actions_needed": hr_report["actions_needed"],
                    },
                }
            )

            # ---- 8. jurídico ----------------------------------------------
            repo_audit = legal_department.audit_repository()
            self._passo(report, {
                    "step": "legal",
                    "status": "ok" if repo_audit.passed else "warning",
                    "detail": {
                        "passed": repo_audit.passed,
                        "critical": [
                            f.message for f in repo_audit.findings if f.severity == "critical"
                        ],
                    },
                }
            )

            # ---- 9. tesouraria --------------------------------------------
            phase = cfo.recompute_phase()
            revenue_audit = cfo.audit()
            if not revenue_audit["balanced"]:
                approval_id = approval_gate.request(
                    title=(
                        f"Revisar desvio contabilístico de ${revenue_audit['delta_usd']:.2f}"
                    ),
                    kind="custom",
                    reason="A verificação aritmética do ledger não fechou.",
                    requested_by="cfo_treasury",
                    metadata=revenue_audit,
                    priority="critical",
                    batch_id=batch_id,
                )
                report.approvals_created.append(approval_id)
            self._passo(report, {
                    "step": "treasury",
                    "status": "ok",
                    "detail": {
                        "phase": phase["phase"],
                        "phase_changed": phase["changed"],
                        "monthly_revenue_usd": phase["monthly_revenue_usd"],
                        "audit_balanced": revenue_audit["balanced"],
                    },
                }
            )

            # ---- 10. batch anti-fadiga ------------------------------------
            pending = approval_gate.pending_batches()
            report.summary = self._build_summary(
                report, pending, created_tests, productions, len(kill_orders)
            )
            report.status = "completed" if not report.errors else "completed_with_errors"
            report.finished_at = utcnow_iso()
            report.duration_seconds = time.monotonic() - started
            self._persist_cycle(report)
            self._last_cycle = report.to_dict()

            event_bus.publish(
                "cycle_completed",
                agent="ceo_orchestrator",
                message=report.summary,
                level="info" if not report.errors else "warning",
                payload={
                    "cycle_id": report.cycle_id,
                    "duration_seconds": round(report.duration_seconds, 2),
                    "approvals_created": report.approvals_created,
                    "errors": report.errors,
                    "pending_approvals": pending["pending_count"],
                },
            )
            return report.to_dict()
        except KillSwitchActive as exc:
            report.status = "aborted"
            report.errors.append(exc.message)
            report.finished_at = utcnow_iso()
            report.duration_seconds = time.monotonic() - started
            self._persist_cycle(report)
            return report.to_dict()
        except Exception as exc:
            log.exception("Ciclo falhou inesperadamente")
            report.status = "failed"
            report.errors.append(str(exc))
            report.finished_at = utcnow_iso()
            report.duration_seconds = time.monotonic() - started
            self._persist_cycle(report)
            event_bus.publish(
                "cycle_failed", agent="ceo_orchestrator",
                message=f"Ciclo falhou: {exc}", level="error",
                payload={"cycle_id": report.cycle_id},
            )
            return report.to_dict()
        finally:
            self._cycle_lock.release()

    # ---------------------------------------------------------------- internos
    def _scan_due(self) -> bool:
        cycles = self._metrics().get("cycles", [])
        last_scout = None
        for cycle in reversed(cycles):
            for step in cycle.get("steps", []):
                if step.get("step") == "scout" and step.get("status") not in {"skipped", "error"}:
                    last_scout = cycle.get("started_at")
                    break
            if last_scout:
                break
        if last_scout is None:
            return True
        elapsed_days = days_since(last_scout)
        return elapsed_days * 24 * 60 >= settings.scout_interval_minutes

    def _produce_for_validated(self, limit: int = 2) -> List[Dict[str, Any]]:
        """Produz para smoke tests aprovados ainda sem produção associada."""
        produced: List[Dict[str, Any]] = []
        passed_tests = demand_validator.list_tests(status="passed")
        cycles = self._metrics().get("cycles", [])
        already_produced: set[str] = set()
        for cycle in cycles:
            for step in cycle.get("steps", []):
                if step.get("step") == "production":
                    for item in step.get("detail", {}).get("items", []):
                        if item.get("smoke_test_id"):
                            already_produced.add(str(item["smoke_test_id"]))
        for test in passed_tests:
            if len(produced) >= limit:
                break
            if test["id"] in already_produced:
                continue
            if test.get("metadata", {}).get("produced"):
                continue
            squad_type = test.get("squad_type", "generic")
            try:
                result = self._dispatch_production(test)
                if result is not None:
                    item = {
                        "squad_id": result.squad_id,
                        "squad_type": squad_type,
                        "status": result.status,
                        "summary": result.summary,
                        "smoke_test_id": test["id"],
                    }
                    # Encostar o produto à loja no mesmo ciclo. Sem isto, um
                    # produto aprovado ficava só em vault_data/artifacts e
                    # alguém tinha de chamar storefront.publicar() à mão.
                    loja = self._publicar_na_loja(test, result)
                    if loja:
                        item["loja"] = loja
                    produced.append(item)
                    self._mark_produced(test["id"], result.squad_id)
            except Exception as exc:
                log.warning("Produção falhou para %s: %s", test["id"], exc)
                produced.append(
                    {
                        "squad_id": None,
                        "squad_type": squad_type,
                        "status": "error",
                        "summary": str(exc)[:200],
                        "smoke_test_id": test["id"],
                    }
                )
        return produced

    def _publicar_na_loja(
        self, test: Dict[str, Any], result: Any
    ) -> Optional[Dict[str, Any]]:
        """Leva um produto acabado à loja estática, se for vendável.

        Regras (por código, não por confiança no esquadrão):

        * só entra na loja o que tem ficheiro de entrega legível;
        * vídeo só entra se ``publishable`` — um vídeo sem áudio não é produto;
        * o Juiz Eval tem de ter aprovado; e-book reprovado fica nos artifacts.

        A loja é só a montra: o dinheiro continua a passar pelo portão de
        aprovação humana, portanto publicar não move um cêntimo.
        """
        if str(getattr(result, "status", "")) != "completed":
            return None
        pacote: Dict[str, Any] = {}
        for artefato in getattr(result, "artifacts", []) or []:
            if artefato.get("type") in {
                "ebook_package", "seo_article_package", "funnel_package",
                "video_package", "saas_package", "product_package",
            }:
                pacote = artefato
                break
        if not pacote:
            return None
        if pacote.get("type") == "video_package" and not pacote.get("publishable"):
            return None
        juiz = pacote.get("judge") or {}
        if juiz and juiz.get("passed") is False:
            return None

        ficheiros = pacote.get("files") or {}
        entrega = str(
            ficheiros.get("html") or ficheiros.get("markdown") or ""
        )
        if not entrega:
            video = (pacote.get("render") or {}).get("video_path") or (
                pacote.get("render") or {}
            ).get("path")
            entrega = str(video or "")
        if not entrega or not Path(entrega).is_file():
            return None

        titulo = str(
            pacote.get("title") or test.get("idea") or "Produto sem título"
        )[:120]
        preco = float(
            pacote.get("price_usd") or test.get("price_anchor_usd") or 12.0
        )
        produto = Produto(
            id=str(result.squad_id),
            titulo=titulo,
            resumo=str(pacote.get("description") or pacote.get("subtitle") or "")[:240],
            descricao=str(pacote.get("description") or "")[:2000],
            preco_usd=round(max(0.0, preco), 2),
            ficheiro_entrega=entrega,
            tags=[str(t)[:40] for t in (pacote.get("tags") or [])][:8],
            sqad_id=str(result.squad_id),
        )
        try:
            publicado = storefront.publicar([produto])
        except Exception as exc:  # a loja nunca pode derrubar o ciclo
            log.warning("Loja: falha a publicar %s: %s", produto.id, exc)
            return {"publicado": False, "erro": str(exc)[:200]}
        return {
            "publicado": True,
            "produto_id": produto.id,
            "titulo": titulo,
            "preco_usd": produto.preco_usd,
            "preco_mzn": produto.preco_local(),
            "url_publica": publicado.get("url_publica"),
        }

    def _dispatch_production(self, test: Dict[str, Any]) -> Optional[Any]:
        squad_type = str(test.get("squad_type", "generic"))
        idea = str(test.get("idea", ""))
        niche = str(test.get("niche", ""))
        price = float(test.get("price_anchor_usd", 0.0) or 0.0)
        # Cada esquadrão tem um limite de guiões/ficheiros por ciclo para
        # manter o custo em $0.00 e a duração do ciclo controlada.
        if squad_type == "video_factory":
            return video_factory.run(
                idea=idea,
                niche=niche,
                smoke_test_id=test["id"],
                duration_target=30,
            )
        if squad_type == "infoproducts_affiliate":
            return infoproducts_squad.run(
                idea=idea,
                niche=niche,
                smoke_test_id=test["id"],
                product_type="ebook",
                price_usd=price or 12.0,
            )
        if squad_type == "micro_saas_dev":
            return micro_saas_squad.run(
                idea=idea,
                niche=niche,
                smoke_test_id=test["id"],
                price_usd=price or 9.0,
            )
        if squad_type == "data_b2b":
            # O esquadrão B2B reaproveita o pipeline de infoprodutos (lista +
            # guia de prospecção), mantendo o mesmo portão de qualidade.
            return infoproducts_squad.run(
                idea=idea,
                niche=niche,
                smoke_test_id=test["id"],
                product_type="seo_article",
            )
        log.info("Tipo de esquadrão sem produtor dedicado: %s", squad_type)
        return None

    def _mark_produced(self, test_id: str, squad_id: str) -> None:
        with vault.transaction(SQUAD_METRICS) as data:
            for raw in data.setdefault("smoke_tests", []):
                if raw.get("id") == test_id:
                    metadata = raw.setdefault("metadata", {})
                    metadata["produced"] = True
                    metadata["produced_by"] = squad_id
                    metadata["produced_at"] = utcnow_iso()
                    break

    def _build_summary(
        self,
        report: CycleReport,
        pending: Dict[str, Any],
        tests: List[Dict[str, Any]],
        productions: List[Dict[str, Any]],
        kill_orders: int,
    ) -> str:
        parts = [
            f"Ciclo {report.cycle_id}",
            f"{len(tests)} smoke test(s) novo(s)",
            f"{len(productions)} produção(ões)",
            f"{kill_orders} ordem(ns) de abate para aprovação",
            f"{pending['pending_count']} aprovação(ões) pendente(s) "
            f"(${pending['total_pending_usd']:.2f})",
        ]
        if report.errors:
            parts.append(f"{len(report.errors)} erro(s)")
        return " · ".join(parts)

    # ------------------------------------------------------- executar aprovado
    def execute_approved(self, approval_id: str) -> Dict[str, Any]:
        """Executa um item já aprovado (chamado após decisão no APK/Telegram)."""
        item = approval_gate.get(approval_id)
        if item.status != "approved":
            return {
                "ok": False,
                "status": item.status,
                "message": f"Aprovação {approval_id} não está aprovada.",
            }
        try:
            if item.kind == "kill_squad":
                squad_id = str((item.metadata or {}).get("squad_id", ""))
                result = accountant.kill_squad(
                    squad_id,
                    cause=item.reason or item.title,
                    approved_by="president",
                )
            elif item.kind == "payout":
                from ..finance.payout_bridge import PayoutRequest, payout_bridge

                channel = str((item.metadata or {}).get("channel", "mpesa"))
                result = payout_bridge.request_payout(
                    PayoutRequest(
                        amount_usd=float(item.amount_usd),
                        channel=channel,
                        approval_id=approval_id,
                        destination=str((item.metadata or {}).get("destination", "")),
                        note=item.title,
                        idempotency_key=approval_id,
                    )
                ).to_dict()
            elif item.kind == "spend":
                result = cfo.spend(
                    float(item.amount_usd),
                    agent_id=str((item.metadata or {}).get("agent_id", "ceo")),
                    purpose=item.title,
                    approved_by="president",
                    approval_id=approval_id,
                )
            elif item.kind == "phase_change":
                result = cfo.recompute_phase()
            elif item.kind == "publication":
                # O botão «Aprovar» do APK chega aqui. Antes desta linha caía
                # no `else` e respondia «sem efeito automático» — o Presidente
                # aprovava e nada acontecia. É o defeito que a Fase 4 fecha.
                from .publicacao import executar_publicacao

                resultado_pub = executar_publicacao(approval_id, aprovo_por="apk")
                if not resultado_pub.get("ok"):
                    return {
                        "ok": False,
                        "status": "error",
                        "message": resultado_pub.get("motivo", "publicação falhou"),
                    }
                result = resultado_pub
            elif item.kind == "production":
                result = {"note": "Produção é despoletada pelo ciclo.", "item": item.to_dict()}
            else:
                result = {
                    "note": "Item aprovado sem efeito automático; requer acção manual.",
                    "item": item.to_dict(),
                }
            try:
                if item.kind == "publication":
                    # `executar_publicacao` já gravou `execution_result` com
                    # `executed_at`. Sobrescrevê-lo aqui apagava a marca e a
                    # peça voltava a publicar-se no ciclo seguinte.
                    log.info("Publicação %s já marcada por marcar_executada.", approval_id)
                else:
                    approval_gate.mark_executed(approval_id, {"result": result})
            except Exception as exc:
                log.warning("Aprovação não marcada como executada: %s", exc)
            return {"ok": True, "status": "executed", "result": result}
        except Exception as exc:
            log.exception("Execução de aprovação %s falhou", approval_id)
            return {"ok": False, "status": "error", "message": str(exc)}


ceo = CEOOrchestrator()

__all__ = ["CEOOrchestrator", "ceo", "CycleReport"]
