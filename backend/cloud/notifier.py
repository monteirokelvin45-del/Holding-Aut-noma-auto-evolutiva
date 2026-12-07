"""Módulo extra C - Notifier: notificações push multi-canal estilo ntfy.

Ideias destiladas da pesquisa no GitHub:
* ntfy (35k stars) - notificações push com um simples PUT/POST HTTP;
* Backrest (8k stars) - alertas de backup/incidente para múltiplos canais;
* Uptime Kuma - alertas em 14+ canais quando um endpoint cai.

Implementado aqui: canais Webhook (ntfy/Slack-generico via HTTP), Console e
FileSpool (fila offline determinística - nada se perde sem internet), com
prioridades, histórico e entrega com fallback garantido.
"""

from __future__ import annotations

import json
import os
import tempfile
import urllib.error
import urllib.request
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

__all__ = [
    "Notification",
    "NotificationChannel",
    "ConsoleChannel",
    "FileSpoolChannel",
    "WebhookChannel",
    "NtfyChannel",
    "Notifier",
]


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Notification:
    """Evento de notificação com prioridade e origem."""

    title: str
    message: str
    priority: str = "info"  # "info" | "warning" | "critical"
    source: str = "automaton-cloud"
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    created_at: str = field(default_factory=_utc_now)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "message": self.message,
            "priority": self.priority,
            "source": self.source,
            "created_at": self.created_at,
        }


class NotificationChannel(ABC):
    """Interface de um canal de entrega de notificações."""

    name: str = "abstract"

    @abstractmethod
    def send(self, notification: Notification) -> bool:
        """Entrega a notificação; True quando entregue com sucesso."""


class ConsoleChannel(NotificationChannel):
    """Canal de consola (log local) - sempre disponível."""

    name = "console"

    def __init__(self) -> None:
        self.sent: List[Notification] = []

    def send(self, notification: Notification) -> bool:
        self.sent.append(notification)
        return True


class FileSpoolChannel(NotificationChannel):
    """Fila offline em disco (JSONL) - fallback determinístico sem internet."""

    name = "file-spool"

    def __init__(self, spool_dir: str | Path) -> None:
        self._spool_dir = Path(spool_dir)
        self._spool_dir.mkdir(parents=True, exist_ok=True)

    @property
    def _spool_file(self) -> Path:
        return self._spool_dir / "pending_notifications.jsonl"

    def send(self, notification: Notification) -> bool:
        line = json.dumps(notification.to_dict(), ensure_ascii=False, sort_keys=True)
        with open(self._spool_file, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
        return True

    def pending(self) -> List[Dict[str, Any]]:
        """Notificações ainda não confirmadas como enviadas."""
        if not self._spool_file.exists():
            return []
        entries: List[Dict[str, Any]] = []
        with open(self._spool_file, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line:
                    entries.append(json.loads(line))
        return entries

    def mark_sent(self, notification_id: str) -> bool:
        """Remove uma notificação confirmada do spool (reescrita atômica)."""
        entries = [e for e in self.pending() if e["id"] != notification_id]
        removed = len(entries) != len(self.pending())
        payload = "\n".join(json.dumps(e, ensure_ascii=False, sort_keys=True) for e in entries)
        fd, tmp_name = tempfile.mkstemp(dir=str(self._spool_dir), prefix=".tmp-spool-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload + ("\n" if payload else ""))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self._spool_file)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        return removed


class WebhookChannel(NotificationChannel):
    """Canal HTTP genérico (Slack/Discord/gateways) via POST JSON."""

    name = "webhook"

    def __init__(
        self,
        url: str,
        timeout: float = 8.0,
        opener: Optional[Callable[..., Any]] = None,
    ) -> None:
        self._url = url
        self._timeout = timeout
        self._opener = opener or urllib.request.urlopen

    def send(self, notification: Notification) -> bool:
        body = json.dumps(notification.to_dict(), ensure_ascii=False).encode("utf-8")
        request = urllib.request.Request(
            self._url,
            data=body,
            method="POST",
            headers={"Content-Type": "application/json", "User-Agent": "AutomatonCloud-Notifier/1.0"},
        )
        try:
            with self._opener(request, timeout=self._timeout) as response:
                response.read()
            return True
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return False


class NtfyChannel(WebhookChannel):
    """Canal ntfy.sh: PUT/POST no tópico envia push para o telemóvel."""

    name = "ntfy"

    def __init__(
        self,
        server: str = "https://ntfy.sh",
        topic: str = "automaton-cloud",
        timeout: float = 8.0,
        opener: Optional[Callable[..., Any]] = None,
    ) -> None:
        super().__init__(url=f"{server.rstrip('/')}/{topic}", timeout=timeout, opener=opener)
        self._topic = topic

    def send(self, notification: Notification) -> bool:
        priority_map = {"info": "default", "warning": "high", "critical": "urgent"}
        body = notification.message.encode("utf-8")
        request = urllib.request.Request(
            self._url,
            data=body,
            method="POST",
            headers={
                "Title": notification.title.encode("utf-8").decode("latin-1", errors="replace"),
                "Priority": priority_map.get(notification.priority, "default"),
                "Tags": "cloud,automaton",
                "User-Agent": "AutomatonCloud-Notifier/1.0",
            },
        )
        try:
            with self._opener(request, timeout=self._timeout) as response:
                response.read()
            return True
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return False


@dataclass
class DeliveryReport:
    """Resultado de entrega de uma notificação em cada canal."""

    notification_id: str
    results: Dict[str, bool]
    spooled: bool

    def to_dict(self) -> Dict[str, Any]:
        return {
            "notification_id": self.notification_id,
            "results": dict(self.results),
            "spooled": self.spooled,
            "delivered_anywhere": any(self.results.values()),
        }


class Notifier:
    """Orquestra canais com fallback garantido: se tudo falhar, o spool guarda."""

    def __init__(
        self,
        channels: Optional[List[NotificationChannel]] = None,
        spool: Optional[FileSpoolChannel] = None,
    ) -> None:
        self._spool = spool or FileSpoolChannel(Path("storage") / "notifications")
        self._channels: List[NotificationChannel] = list(channels or [ConsoleChannel()])
        self._history: List[Dict[str, Any]] = []

    def notify(
        self,
        title: str,
        message: str,
        priority: str = "info",
        source: str = "automaton-cloud",
    ) -> DeliveryReport:
        """Envia a notificação em cada canal; espola em disco se preciso."""
        notification = Notification(
            title=title, message=message, priority=priority, source=source
        )
        results: Dict[str, bool] = {}
        for channel in self._channels:
            results[channel.name] = channel.send(notification)

        spooled = False
        if not any(results.values()):
            spooled = self._spool.send(notification)

        report = DeliveryReport(
            notification_id=notification.id, results=results, spooled=spooled
        )
        self._history.append({**notification.to_dict(), "delivery": report.to_dict()})
        if len(self._history) > 200:
            self._history = self._history[-200:]
        return report

    def history(self, limit: int = 50) -> List[Dict[str, Any]]:
        return list(self._history[-limit:])

    def pending_spool(self) -> List[Dict[str, Any]]:
        return self._spool.pending()
