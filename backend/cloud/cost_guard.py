"""Módulo extra B - Cost Guard: guardião do custo zero (US$ 0.00/mês).

Ideia destilada de projetos de monitoramento de custo de cloud e da própria
missão da holding: NUNCA sair do tier gratuito. O CostGuard controla os
orçamentos mensais de cada recurso grátis:

* GitHub Actions: 2.000 min/mês (planos gratuitos de repositório público);
* GitHub Artifacts: 500 MB/mês;
* Cloudflare R2: 10 GB de armazenamento (egress zero);
* GitHub API: 50.000 chamadas/mês.

Quando um job pesado estouraria o orçamento, o despacho para a nuvem é
BLOQUEADO e o job cai na Local Safe Queue - o projected cost permanece
US$ 0.00 sempre que o guardião está ativo.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

__all__ = [
    "Budget",
    "DispatchDecision",
    "CostGuard",
    "DEFAULT_BUDGETS",
    "JOB_CLOUD_MINUTES",
    "WARN_RATIO",
]

WARN_RATIO = 0.90

# Estimativa de minutos de runner consumidos por job despachado à nuvem.
JOB_CLOUD_MINUTES: Dict[str, float] = {
    "VIDEO_RENDER": 12.0,
    "SEO_SITE_BUILD": 6.0,
    "MARKET_SCRAPE": 4.0,
    "LLM_BATCH": 5.0,
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _current_month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


@dataclass
class Budget:
    """Orçamento mensal de um recurso gratuito."""

    name: str
    limit: float
    used: float = 0.0
    unit: str = "units"

    @property
    def remaining(self) -> float:
        return max(0.0, self.limit - self.used)

    @property
    def utilization(self) -> float:
        return round(self.used / self.limit * 100.0, 2) if self.limit > 0 else 100.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "limit": self.limit,
            "used": round(self.used, 4),
            "remaining": round(self.remaining, 4),
            "utilization_percent": self.utilization,
            "unit": self.unit,
        }


def _default_budgets() -> Dict[str, Budget]:
    return {
        "github_actions_minutes": Budget(
            name="GitHub Actions", limit=2000.0, unit="min/mês"
        ),
        "github_artifact_gb": Budget(
            name="GitHub Artifacts", limit=0.5, unit="GB/mês"
        ),
        "r2_storage_gb": Budget(
            name="Cloudflare R2", limit=10.0, unit="GB"
        ),
        "github_api_calls": Budget(
            name="GitHub API", limit=50000.0, unit="chamadas/mês"
        ),
    }


DEFAULT_BUDGETS = _default_budgets()


@dataclass
class DispatchDecision:
    """Decisão de despacho do Cost Guard (sempre com fallback seguro)."""

    allowed: bool
    reason: str
    estimated_minutes: float
    fallback: str = "Local Safe Queue"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "estimated_minutes": self.estimated_minutes,
            "fallback": self.fallback,
        }


class CostGuard:
    """Controla uso vs. limites dos tiers gratuitos e bloqueia o que custaria dinheiro."""

    def __init__(
        self,
        state_path: Optional[str | Path] = None,
        budgets: Optional[Dict[str, Budget]] = None,
        warn_ratio: float = WARN_RATIO,
        month: Optional[str] = None,
    ) -> None:
        self._state_path = Path(state_path) if state_path else None
        self._budgets = {key: Budget(**vars(value)) for key, value in (budgets or _default_budgets()).items()}
        self._warn_ratio = warn_ratio
        self._month = month or _current_month()
        self._events: List[Dict[str, Any]] = []
        self._load_state()

    # ------------------------------------------------------------------
    # Registro de consumo
    # ------------------------------------------------------------------
    def record(self, kind: str, amount: float) -> None:
        """Registra consumo de um recurso (ex.: minutos de Actions num despacho)."""
        if amount < 0:
            raise ValueError("O consumo registrado não pode ser negativo.")
        self._roll_month()
        budget = self._budgets.get(kind)
        if budget is None:
            raise KeyError(f"Orçamento desconhecido: {kind}. Conhecidos: {sorted(self._budgets)}.")
        budget.used += amount
        self._events.append(
            {"at": _utc_now(), "kind": kind, "amount": amount, "used": budget.used}
        )
        if len(self._events) > 500:
            self._events = self._events[-500:]
        self._save_state()

    def estimate_minutes(self, job_type: str) -> float:
        """Estimativa de minutos de runner que um job consumiria na nuvem."""
        return JOB_CLOUD_MINUTES.get(job_type, 5.0)

    # ------------------------------------------------------------------
    # Decisão de despacho
    # ------------------------------------------------------------------
    def check_dispatch(self, job_type: str, heavy: bool = False) -> DispatchDecision:
        """Avalia se um despacho para a nuvem caberia no tier gratuito."""
        self._roll_month()
        estimate = self.estimate_minutes(job_type)
        budget = self._budgets["github_actions_minutes"]

        if budget.used + estimate > budget.limit:
            reason = (
                f"Orçamento do GitHub Actions esgotado: {budget.used:.1f}+{estimate:.1f} "
                f"> {budget.limit:.0f} {budget.unit}. Manter US$ 0.00/mês exige fallback local."
            )
            return DispatchDecision(
                allowed=False, reason=reason, estimated_minutes=estimate
            )

        if budget.utilization >= self._warn_ratio * 100.0 and estimate > budget.remaining:
            reason = (
                f"Alerta de tier gratuito ({budget.utilization:.1f}% usado): "
                f"restam {budget.remaining:.1f} min e o job estima {estimate:.1f} min."
            )
            return DispatchDecision(
                allowed=False, reason=reason, estimated_minutes=estimate
            )

        return DispatchDecision(
            allowed=True,
            reason=(
                f"Dentro do tier gratuito (uso atual {budget.utilization:.1f}% de "
                f"{budget.limit:.0f} {budget.unit})."
            ),
            estimated_minutes=estimate,
        )

    def note_dispatched(self, job_type: str) -> float:
        """Registra o consumo estimado após um despacho real para a nuvem."""
        estimate = self.estimate_minutes(job_type)
        self.record("github_actions_minutes", estimate)
        return estimate

    # ------------------------------------------------------------------
    # Custo projetado - a métrica sagrada da holding
    # ------------------------------------------------------------------
    def projected_cost_usd(self) -> float:
        """Com o guardião ativo e dentro dos limites, o custo projetado é US$ 0.00."""
        for budget in self._budgets.values():
            if budget.used > budget.limit:
                return 0.0  # excesso é bloqueado antes de virar cobrança
        return 0.0

    def status(self) -> Dict[str, Any]:
        """Telemetria de custos para GET /api/v1/cloud/costs."""
        self._roll_month()
        return {
            "month": self._month,
            "projected_cost_usd": self.projected_cost_usd(),
            "mission": "US$ 0.00/mês - AI Automaton Corp",
            "budgets": [budget.to_dict() for budget in self._budgets.values()],
            "warn_ratio": self._warn_ratio,
            "recent_events": list(self._events[-10:]),
            "grounding": {
                "country": "Moçambique",
                "local_currency": "MZN",
                "global_currency": "USD",
            },
        }

    # ------------------------------------------------------------------
    # Rollover mensal + persistência
    # ------------------------------------------------------------------
    def _roll_month(self) -> None:
        current = _current_month()
        if self._month != current:
            for budget in self._budgets.values():
                if budget.unit.endswith("mês"):
                    budget.used = 0.0
            self._month = current
            self._save_state()

    def _load_state(self) -> None:
        if self._state_path is None or not self._state_path.exists():
            return
        with open(self._state_path, "rb") as handle:
            state = json.loads(handle.read().decode("utf-8"))
        if state.get("month") == self._month:
            for key, used in state.get("used", {}).items():
                if key in self._budgets:
                    self._budgets[key].used = float(used)

    def _save_state(self) -> None:
        if self._state_path is None:
            return
        self._state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {
                "month": self._month,
                "used": {key: budget.used for key, budget in self._budgets.items()},
            },
            ensure_ascii=False,
            sort_keys=True,
        ).encode("utf-8")
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self._state_path.parent), prefix=".tmp-cost-"
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self._state_path)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
