"""Módulo extra A - Monitor de Saúde & Status Page estilo upptime/Uptime Kuma.

Ideias destiladas da pesquisa no GitHub:
* upptime (17k stars) - monitor de uptime 100% via GitHub Actions; histórico de
  tempo de resposta versionado em git (git-native); incidentes abertos/fechados
  automaticamente; status page com uptime %.
* Uptime Kuma (95k stars) - checks multi-protocolo (HTTP/TCP/porta), latência,
  limiar de falhas consecutivas antes de abrir incidente.

Implementado aqui: probes HTTP/TCP/porta-local com latência, histórico persistido
(formato git-native pronto para commit em state/health/), incidentes automáticos,
SLA/uptime % e um status page determinístico para o APK e a API.
"""

from __future__ import annotations

import json
import os
import socket
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

__all__ = [
    "MonitorTarget",
    "ProbeResult",
    "Incident",
    "DefaultProber",
    "HealthMonitor",
]

HTTP_TIMEOUT_DEFAULT = 5.0


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class MonitorTarget:
    """Alvo de monitoramento: endpoint HTTP, host TCP ou porta local."""

    id: str
    kind: str  # "http" | "tcp" | "local_port"
    address: str
    timeout: float = HTTP_TIMEOUT_DEFAULT
    expected_status: int = 200

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "address": self.address,
            "timeout": self.timeout,
            "expected_status": self.expected_status,
        }


@dataclass
class ProbeResult:
    """Resultado de um probe com latência medida (estilo upptime response-time)."""

    target_id: str
    ok: bool
    latency_ms: float
    checked_at: str = field(default_factory=_utc_now)
    error: Optional[str] = None
    status_code: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "target_id": self.target_id,
            "ok": self.ok,
            "latency_ms": round(self.latency_ms, 2),
            "checked_at": self.checked_at,
            "error": self.error,
            "status_code": self.status_code,
        }


@dataclass
class Incident:
    """Incidente (estilo GitHub Issues do upptime): abre na queda, fecha na recuperação."""

    id: str
    target_id: str
    opened_at: str
    reason: str
    closed_at: Optional[str] = None
    resolved_reason: Optional[str] = None

    @property
    def is_open(self) -> bool:
        return self.closed_at is None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "target_id": self.target_id,
            "opened_at": self.opened_at,
            "closed_at": self.closed_at,
            "reason": self.reason,
            "resolved_reason": self.resolved_reason,
        }


class DefaultProber:
    """Probe real offline-first: HTTP via urllib, TCP/porta via socket."""

    def probe(self, target: MonitorTarget) -> ProbeResult:
        start = time.perf_counter()
        try:
            if target.kind == "http":
                return self._probe_http(target, start)
            if target.kind in ("tcp", "local_port"):
                return self._probe_socket(target, start)
            return ProbeResult(
                target_id=target.id,
                ok=False,
                latency_ms=0.0,
                error=f"Tipo de alvo desconhecido: {target.kind}",
            )
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            latency = (time.perf_counter() - start) * 1000.0
            return ProbeResult(
                target_id=target.id,
                ok=False,
                latency_ms=latency,
                error=f"{type(exc).__name__}: {exc}"[:300],
            )

    def _probe_http(self, target: MonitorTarget, start: float) -> ProbeResult:
        try:
            request = urllib.request.Request(
                target.address, headers={"User-Agent": "AutomatonCloud-HealthMonitor/1.0"}
            )
            with urllib.request.urlopen(request, timeout=target.timeout) as response:
                latency = (time.perf_counter() - start) * 1000.0
                status = int(getattr(response, "status", 200))
                response.read(4096)
            ok = status == target.expected_status
            return ProbeResult(
                target_id=target.id,
                ok=ok,
                latency_ms=latency,
                status_code=status,
                error=None if ok else f"HTTP {status} != esperado {target.expected_status}",
            )
        except urllib.error.HTTPError as exc:
            latency = (time.perf_counter() - start) * 1000.0
            ok = exc.code == target.expected_status
            return ProbeResult(
                target_id=target.id,
                ok=ok,
                latency_ms=latency,
                status_code=exc.code,
                error=None if ok else f"HTTP {exc.code} != esperado {target.expected_status}",
            )

    def _probe_socket(self, target: MonitorTarget, start: float) -> ProbeResult:
        host, _, port_text = target.address.rpartition(":")
        host = host.strip("[]") or "127.0.0.1"
        port = int(port_text)
        with socket.create_connection((host, port), timeout=target.timeout):
            latency = (time.perf_counter() - start) * 1000.0
        return ProbeResult(target_id=target.id, ok=True, latency_ms=latency, status_code=None)


class HealthMonitor:
    """Monitor com histórico git-native, incidentes automáticos e SLA.

    O histórico é persistido em JSON (state/health/history.json) para ser
    commitado em git - o mesmo truque do upptime que torna o monitor gratuito.
    """

    def __init__(
        self,
        history_path: str | Path,
        targets: Optional[List[MonitorTarget]] = None,
        prober: Optional[Callable[[MonitorTarget], ProbeResult]] = None,
        failure_threshold: int = 2,
        max_history: int = 2000,
    ) -> None:
        self._history_path = Path(history_path)
        self._prober = prober or DefaultProber().probe
        self._failure_threshold = max(1, failure_threshold)
        self._max_history = max_history
        self._targets: Dict[str, MonitorTarget] = {}
        self._history: List[Dict[str, Any]] = self._load_history()
        self._incidents: List[Incident] = []
        self._open_by_target: Dict[str, Incident] = {}
        self._consecutive_failures: Dict[str, int] = {}
        for target in targets or []:
            self.register(target)

    # ------------------------------------------------------------------
    # Registro e probes
    # ------------------------------------------------------------------
    def register(self, target: MonitorTarget) -> None:
        self._targets[target.id] = target

    def targets(self) -> List[Dict[str, Any]]:
        return [target.to_dict() for target in self._targets.values()]

    def probe_target(self, target_id: str) -> ProbeResult:
        """Executa UM probe, registra histórico e gerencia o ciclo do incidente."""
        target = self._targets.get(target_id)
        if target is None:
            raise KeyError(f"Alvo de monitoramento desconhecido: {target_id}")
        result = self._prober(target)
        self._history.append(result.to_dict())
        if len(self._history) > self._max_history:
            self._history = self._history[-self._max_history :]

        if result.ok:
            self._consecutive_failures[target_id] = 0
            self._close_incident(target_id, "endpoint recuperado")
        else:
            failures = self._consecutive_failures.get(target_id, 0) + 1
            self._consecutive_failures[target_id] = failures
            if failures >= self._failure_threshold and target_id not in self._open_by_target:
                self._open_incident(target_id, result.error or "probe falhou")

        self._persist_history()
        return result

    def check_all(self) -> List[ProbeResult]:
        """Verifica os alvos e devolve os resultados em ordem de registro."""
        return [self.probe_target(target_id) for target_id in list(self._targets)]

    # ------------------------------------------------------------------
    # Incidentes
    # ------------------------------------------------------------------
    def _open_incident(self, target_id: str, reason: str) -> Incident:
        incident = Incident(
            id=uuid.uuid4().hex[:12],
            target_id=target_id,
            opened_at=_utc_now(),
            reason=reason,
        )
        self._incidents.append(incident)
        self._open_by_target[target_id] = incident
        return incident

    def _close_incident(self, target_id: str, resolved_reason: str) -> None:
        incident = self._open_by_target.pop(target_id, None)
        if incident is not None:
            incident.closed_at = _utc_now()
            incident.resolved_reason = resolved_reason

    def incidents(self, include_closed: bool = True) -> List[Dict[str, Any]]:
        if include_closed:
            return [incident.to_dict() for incident in self._incidents]
        return [i.to_dict() for i in self._incidents if i.is_open]

    # ------------------------------------------------------------------
    # Métricas estilo upptime
    # ------------------------------------------------------------------
    def uptime_percent(self, target_id: str, window: Optional[int] = None) -> float:
        """Uptime % sobre o histórico (janela opcional = últimas N verificações)."""
        entries = [e for e in self._history if e["target_id"] == target_id]
        if window is not None:
            entries = entries[-window:]
        if not entries:
            return 100.0
        ups = sum(1 for entry in entries if entry["ok"])
        return round(ups / len(entries) * 100.0, 2)

    def response_time_stats(self, target_id: str, window: Optional[int] = 50) -> Dict[str, Any]:
        entries = [e for e in self._history if e["target_id"] == target_id and e["ok"]]
        if window is not None:
            entries = entries[-window:]
        if not entries:
            return {"samples": 0, "avg_ms": None, "min_ms": None, "max_ms": None}
        latencies = sorted(float(e["latency_ms"]) for e in entries)
        p95_index = max(0, int(len(latencies) * 0.95) - 1)
        return {
            "samples": len(latencies),
            "avg_ms": round(sum(latencies) / len(latencies), 2),
            "min_ms": round(latencies[0], 2),
            "max_ms": round(latencies[-1], 2),
            "p95_ms": round(latencies[p95_index], 2),
        }

    # ------------------------------------------------------------------
    # Status page (formato upptime: 🟩/🟥 por alvo + geral)
    # ------------------------------------------------------------------
    def status_page(self) -> Dict[str, Any]:
        """Página de status agregada para GET /api/v1/cloud/monitor e o APK."""
        entries: List[Dict[str, Any]] = []
        all_up = True
        for target_id, target in self._targets.items():
            open_incident = self._open_by_target.get(target_id)
            up = open_incident is None
            all_up = all_up and up
            entries.append(
                {
                    "id": target_id,
                    "address": target.address,
                    "kind": target.kind,
                    "status": "🟩 Up" if up else "🟥 Down",
                    "is_up": up,
                    "uptime_percent": self.uptime_percent(target_id),
                    "response_time": self.response_time_stats(target_id),
                    "open_incident": open_incident.to_dict() if open_incident else None,
                    "consecutive_failures": self._consecutive_failures.get(target_id, 0),
                    "recent_history": [
                        e for e in self._history if e["target_id"] == target_id
                    ][-10:],
                }
            )
        return {
            "summary": "🟩 All systems operational" if all_up else "🟥 Service disruption detected",
            "all_up": all_up,
            "checked_at": _utc_now(),
            "targets": entries,
            "incidents": self.incidents(include_closed=True)[-20:],
            "grounding": {"country": "Moçambique", "platform": "Automaton Cloud US$ 0.00/mês"},
        }

    # ------------------------------------------------------------------
    # Persistência git-native (estilo upptime)
    # ------------------------------------------------------------------
    def _load_history(self) -> List[Dict[str, Any]]:
        if not self._history_path.exists():
            return []
        with open(self._history_path, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8"))
        return data if isinstance(data, list) else []

    def _persist_history(self) -> None:
        self._history_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._history, ensure_ascii=False, indent=2).encode("utf-8")
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self._history_path.parent), prefix=".tmp-history-"
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self._history_path)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
