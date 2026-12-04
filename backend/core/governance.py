"""Governança central da Automaton Cloud.

Implementa as duas travas de segurança invioláveis do sistema:

1. **Kill Switch de Emergência** - quando ativo, NENHUM job pode ser
   despachado para a nuvem (resposta HTTP 423 Locked na API).
2. **Portão Biométrico** - operações críticas (manipulação do cofre
   financeiro) exigem autenticação biométrica prévia
   (resposta HTTP 428 Precondition Required na API quando fechado).

Grounding: Moçambique, Metical (MZN/MT) local, USD global.
"""

from __future__ import annotations

import hashlib
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

__all__ = [
    "GovernanceError",
    "KillSwitchActiveError",
    "BiometricGateClosedError",
    "GovernanceState",
]


class GovernanceError(Exception):
    """Erro base de governança - política de segurança violada."""


class KillSwitchActiveError(GovernanceError):
    """Kill Switch ativo: despacho para a nuvem proibido (HTTP 423)."""


class BiometricGateClosedError(GovernanceError):
    """Portão biométrico fechado: operação crítica proibida (HTTP 428)."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def hash_token(token: str) -> str:
    """Deriva o hash SHA-256 de um token biométrico (nunca armazena o token)."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass
class GovernanceState:
    """Estado mutável de governança, thread-safe, compartilhado por API e grid."""

    kill_switch_active: bool = False
    kill_switch_reason: Optional[str] = None
    kill_switch_activated_at: Optional[str] = None
    _biometric_token_hash: Optional[str] = field(default=None, repr=False)
    _biometric_gate_open: bool = field(default=False, repr=False)
    events: List[Dict[str, Any]] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    # ------------------------------------------------------------------
    # Kill Switch
    # ------------------------------------------------------------------
    def activate_kill_switch(self, reason: str = "manual emergency stop") -> None:
        """Ativa o Kill Switch de Emergência e registra o evento de auditoria."""
        with self._lock:
            self.kill_switch_active = True
            self.kill_switch_reason = reason
            self.kill_switch_activated_at = _utc_now()
            self._record_event("kill_switch_activated", {"reason": reason})

    def deactivate_kill_switch(self, reason: str = "manual release") -> None:
        """Desativa o Kill Switch e registra o evento de auditoria."""
        with self._lock:
            self.kill_switch_active = False
            self.kill_switch_reason = None
            self.kill_switch_activated_at = None
            self._record_event("kill_switch_deactivated", {"reason": reason})

    def ensure_cloud_dispatch_allowed(self) -> None:
        """Levanta KillSwitchActiveError se a nuvem estiver bloqueada."""
        with self._lock:
            if self.kill_switch_active:
                raise KillSwitchActiveError(
                    "Kill Switch ativo: despacho para a nuvem bloqueado (HTTP 423 Locked). "
                    f"Motivo registrado: {self.kill_switch_reason}"
                )

    # ------------------------------------------------------------------
    # Portão Biométrico
    # ------------------------------------------------------------------
    def configure_biometric_token(self, token: str) -> str:
        """Fixa o token biométrico esperado (apenas o hash SHA-256 é guardado)."""
        token_hash = hash_token(token)
        with self._lock:
            self._biometric_token_hash = token_hash
            self._record_event("biometric_token_configured", {"token_hash": token_hash[:12]})
        return token_hash

    def open_biometric_gate(self, token: str) -> bool:
        """Abre o portão biométrico se o token corresponder ao hash registrado.

        Se nenhum token foi configurado previamente, o primeiro token apresentado
        é fixado (pin) e o portão abre - comportamento determinístico de bootstrap.
        """
        token_hash = hash_token(token)
        with self._lock:
            if self._biometric_token_hash is None:
                self._biometric_token_hash = token_hash
                self._biometric_gate_open = True
                self._record_event("biometric_gate_opened", {"bootstrap_pin": True})
                return True
            if token_hash != self._biometric_token_hash:
                self._record_event("biometric_gate_denied", {"token_hash": token_hash[:12]})
                return False
            self._biometric_gate_open = True
            self._record_event("biometric_gate_opened", {"bootstrap_pin": False})
            return True

    def close_biometric_gate(self) -> None:
        """Fecha o portão biométrico (operações críticas voltam a exigir token)."""
        with self._lock:
            self._biometric_gate_open = False
            self._record_event("biometric_gate_closed", {})

    @property
    def biometric_gate_open(self) -> bool:
        with self._lock:
            return self._biometric_gate_open

    def ensure_critical_operation_allowed(self) -> None:
        """Levanta BiometricGateClosedError se o portão estiver fechado."""
        with self._lock:
            if not self._biometric_gate_open:
                raise BiometricGateClosedError(
                    "Portão biométrico fechado: operação crítica bloqueada "
                    "(HTTP 428 Precondition Required)."
                )

    # ------------------------------------------------------------------
    # Auditoria / telemetria
    # ------------------------------------------------------------------
    def _record_event(self, kind: str, detail: Dict[str, Any]) -> None:
        self.events.append({"at": _utc_now(), "kind": kind, "detail": detail})
        if len(self.events) > 500:
            self.events = self.events[-500:]

    def to_dict(self) -> Dict[str, Any]:
        """Retorna o estado de governança para a telemetria da API."""
        with self._lock:
            return {
                "kill_switch_active": self.kill_switch_active,
                "kill_switch_reason": self.kill_switch_reason,
                "kill_switch_activated_at": self.kill_switch_activated_at,
                "biometric_gate_open": self._biometric_gate_open,
                "recent_events": list(self.events[-10:]),
            }
