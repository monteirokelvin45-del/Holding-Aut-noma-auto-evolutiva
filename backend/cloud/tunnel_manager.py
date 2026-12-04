"""Módulo 3 - Túnel Zero-Trust & Bypass de CGNAT (TunnelManager).

Contexto: em Moçambique, Vodacom/Movitel operam atrás de CGNAT, impedindo
abrir portas no roteador local. O TunnelManager resolve isso com:

* **Cloudflare Quick Tunnels (`cloudflared`)** - URL HTTPS pública efêmera;
* **Tailscale WireGuard Mesh** - IP estável na malha privada;
* **Modo Local LAN** - fallback determinístico sempre disponível.

Auto-Discovery Registry: ao subir, o túnel publica a URL/endpoint atualizado
num manifesto assinado (HMAC-SHA256) que o APK Android lê para descobrir o
servidor de qualquer lugar do mundo via 4G/5G.

Health-check contínuo com reconexão em backoff exponencial automático.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

__all__ = [
    "TunnelEndpoint",
    "TunnelUnavailableError",
    "TunnelProvider",
    "CloudflareQuickTunnel",
    "TailscaleMeshProvider",
    "LocalLanProvider",
    "TunnelManager",
]

CLOUDFLARE_URL_PATTERN = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class TunnelEndpoint:
    """Endpoint público (ou LAN) descoberto para o servidor Automaton."""

    url: str
    provider: str
    is_public: bool
    discovered_at: str = field(default_factory=_utc_now)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "url": self.url,
            "provider": self.provider,
            "is_public": self.is_public,
            "discovered_at": self.discovered_at,
            "metadata": dict(self.metadata),
        }


class TunnelUnavailableError(Exception):
    """Provedor de túnel indisponível (binário ausente, rede bloqueada, etc.)."""


class TunnelProvider(ABC):
    """Interface de um provedor de túnel/endpoint."""

    name: str = "abstract"

    @abstractmethod
    def is_available(self) -> bool:
        """Indica se o provedor pode ser usado neste nó (binário/rede/licença)."""

    @abstractmethod
    def start(self) -> TunnelEndpoint:
        """Sobe o túnel e retorna o endpoint descoberto."""

    @abstractmethod
    def stop(self) -> None:
        """Derruba o túnel liberando processos/recursos."""

    @abstractmethod
    def health_check(self, endpoint: TunnelEndpoint) -> bool:
        """Verifica se o endpoint segue vivo e respondendo."""


class CloudflareQuickTunnel(TunnelProvider):
    """Cloudflare Quick Tunnel (`cloudflared tunnel --url http://localhost:PORT`).

    Descobre a URL HTTPS efêmera lendo a saída do processo (regex
    *.trycloudflare.com) e faz health-check HTTP no endpoint público.
    """

    name = "cloudflare-quick-tunnel"

    def __init__(
        self,
        local_url: str = "http://127.0.0.1:8000",
        binary: str = "cloudflared",
        startup_timeout: float = 25.0,
        health_timeout: float = 8.0,
    ) -> None:
        self._local_url = local_url.rstrip("/")
        self._binary = binary
        self._startup_timeout = startup_timeout
        self._health_timeout = health_timeout
        self._process: Optional[subprocess.Popen] = None

    def is_available(self) -> bool:
        return shutil.which(self._binary) is not None

    def start(self) -> TunnelEndpoint:
        if not self.is_available():
            raise TunnelUnavailableError(
                f"Binário '{self._binary}' não encontrado; instale o cloudflared "
                "ou use o modo Local LAN."
            )
        self._process = subprocess.Popen(
            [self._binary, "tunnel", "--url", self._local_url, "--no-autoupdate"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        deadline = time.monotonic() + self._startup_timeout
        public_url: Optional[str] = None
        while time.monotonic() < deadline:
            line = self._process.stdout.readline() if self._process.stdout else ""
            if not line and self._process.poll() is not None:
                raise TunnelUnavailableError(
                    "cloudflared encerrou antes de publicar a URL do túnel."
                )
            match = CLOUDFLARE_URL_PATTERN.search(line)
            if match:
                public_url = match.group(0)
                break
        if not public_url:
            self.stop()
            raise TunnelUnavailableError(
                f"URL pública não descoberta em {self._startup_timeout}s de startup."
            )
        return TunnelEndpoint(
            url=public_url,
            provider=self.name,
            is_public=True,
            metadata={"local_url": self._local_url, "pid": self._process.pid},
        )

    def stop(self) -> None:
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=5)
        self._process = None

    def health_check(self, endpoint: TunnelEndpoint) -> bool:
        if self._process is None or self._process.poll() is not None:
            return False
        probe = f"{endpoint.url}/healthz"
        try:
            with urllib.request.urlopen(probe, timeout=self._health_timeout) as response:
                return 200 <= getattr(response, "status", 200) < 500
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return False


class TailscaleMeshProvider(TunnelProvider):
    """Malha WireGuard via Tailscale - IP estável mesmo atrás de CGNAT.

    Usa `tailscale status --json` para descobrir o TailscaleIP do próprio nó.
    """

    name = "tailscale-wireguard-mesh"

    def __init__(self, binary: str = "tailscale", port: int = 8000) -> None:
        self._binary = binary
        self._port = port

    def is_available(self) -> bool:
        return shutil.which(self._binary) is not None

    def start(self) -> TunnelEndpoint:
        if not self.is_available():
            raise TunnelUnavailableError(
                f"Binário '{self._binary}' não encontrado; instale o Tailscale "
                "ou use o modo Local LAN."
            )
        up = subprocess.run(
            [self._binary, "up", "--json"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if up.returncode not in (0, 1):
            raise TunnelUnavailableError(f"tailscale up falhou: {up.stderr.strip()[:300]}")
        status = subprocess.run(
            [self._binary, "status", "--json"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if status.returncode != 0:
            raise TunnelUnavailableError(
                f"tailscale status falhou: {status.stderr.strip()[:300]}"
            )
        try:
            payload = json.loads(status.stdout)
            self_info = payload.get("Self", {})
            ips = self_info.get("TailscaleIPs") or []
            tailscale_ip = ips[0] if ips else None
        except (ValueError, IndexError, KeyError) as exc:
            raise TunnelUnavailableError(f"Status Tailscale ilegível: {exc}") from exc
        if not tailscale_ip:
            raise TunnelUnavailableError("Nenhum TailscaleIP atribuído a este nó.")
        return TunnelEndpoint(
            url=f"http://{tailscale_ip}:{self._port}",
            provider=self.name,
            is_public=False,
            metadata={"tailscale_ip": tailscale_ip, "port": self._port},
        )

    def stop(self) -> None:
        if self.is_available():
            subprocess.run(
                [self._binary, "logout"],
                capture_output=True,
                text=True,
                timeout=15,
            )

    def health_check(self, endpoint: TunnelEndpoint) -> bool:
        if not self.is_available():
            return False
        probe_ip = endpoint.metadata.get("tailscale_ip", "")
        if not probe_ip:
            return False
        try:
            with socket.create_connection((probe_ip, self._port), timeout=4):
                return True
        except (OSError, TimeoutError):
            return False


class LocalLanProvider(TunnelProvider):
    """Fallback determinístico: endpoint na LAN local (sempre disponível)."""

    name = "local-lan"

    def __init__(self, port: int = 8000) -> None:
        self._port = port

    def is_available(self) -> bool:
        return True

    def _lan_ip(self) -> str:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
                probe.connect(("8.8.8.8", 53))
                return str(probe.getsockname()[0])
        except (OSError, TimeoutError):
            return "127.0.0.1"

    def start(self) -> TunnelEndpoint:
        return TunnelEndpoint(
            url=f"http://{self._lan_ip()}:{self._port}",
            provider=self.name,
            is_public=False,
            metadata={"port": self._port},
        )

    def stop(self) -> None:
        return None

    def health_check(self, endpoint: TunnelEndpoint) -> bool:
        host = endpoint.url.split("://", 1)[-1].split(":", 1)[0]
        try:
            with socket.create_connection((host, self._port), timeout=2):
                return True
        except (OSError, TimeoutError):
            return False


class TunnelManager:
    """Orquestra provedores de túnel com auto-discovery e backoff exponencial.

    Ordem de preferência: Cloudflare Quick Tunnel -> Tailscale -> Local LAN.
    O manifesto de descoberta (registry) é assinado com HMAC-SHA256 para o APK
    Android confiar na URL publicada.
    """

    def __init__(
        self,
        local_url: str = "http://127.0.0.1:8000",
        registry_path: str | Path = "storage/tunnel_registry.json",
        providers: Optional[List[TunnelProvider]] = None,
        secret_key: Optional[bytes] = None,
        backoff_base_seconds: float = 1.0,
        backoff_max_seconds: float = 60.0,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self._local_url = local_url.rstrip("/")
        self._registry_path = Path(registry_path)
        self._providers = providers if providers is not None else [
            CloudflareQuickTunnel(local_url=self._local_url),
            TailscaleMeshProvider(),
            LocalLanProvider(),
        ]
        self._secret_key = secret_key or self._load_or_create_key()
        self._backoff_base = backoff_base_seconds
        self._backoff_max = backoff_max_seconds
        self._clock = clock or time.monotonic
        self._endpoint: Optional[TunnelEndpoint] = None
        self._active_provider: Optional[TunnelProvider] = None
        self._consecutive_failures = 0
        self._last_health_at: Optional[str] = None
        self._healthy = False

    # ------------------------------------------------------------------
    # Chave HMAC do manifesto
    # ------------------------------------------------------------------
    def _load_or_create_key(self) -> bytes:
        key_file = self._registry_path.parent / ".tunnel_registry_key"
        if key_file.exists():
            return key_file.read_bytes()
        key_file.parent.mkdir(parents=True, exist_ok=True)
        key = secrets.token_bytes(32)
        key_file.write_bytes(key)
        os.chmod(key_file, 0o600)
        return key

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------
    def start(self) -> TunnelEndpoint:
        """Sobe o primeiro provedor disponível e publica o registry assinado."""
        errors: List[str] = []
        for provider in self._providers:
            if not provider.is_available():
                errors.append(f"{provider.name}: indisponível neste nó")
                continue
            try:
                endpoint = provider.start()
            except TunnelUnavailableError as exc:
                errors.append(f"{provider.name}: {exc}")
                continue
            self._active_provider = provider
            self._endpoint = endpoint
            self._healthy = True
            self._consecutive_failures = 0
            self._publish_registry(errors)
            return endpoint
        raise TunnelUnavailableError(
            "Nenhum provedor de túnel pôde subir (nenhum respondeu). "
            f"Detalhes: {errors}"
        )

    def stop(self) -> None:
        if self._active_provider is not None:
            self._active_provider.stop()
        self._healthy = False

    def get_endpoint(self) -> Optional[TunnelEndpoint]:
        return self._endpoint

    # ------------------------------------------------------------------
    # Health-check com backoff exponencial
    # ------------------------------------------------------------------
    def next_reconnect_delay(self) -> float:
        """Delay exponencial: base * 2^falhas, limitado ao teto configurado."""
        delay = self._backoff_base * (2 ** self._consecutive_failures)
        return float(min(delay, self._backoff_max))

    def health_check(self) -> bool:
        """Executa um ciclo de health-check; reconecta (com backoff) se preciso."""
        self._last_health_at = _utc_now()
        if self._active_provider is None or self._endpoint is None:
            self._healthy = False
            return False
        alive = self._active_provider.health_check(self._endpoint)
        if alive:
            self._healthy = True
            self._consecutive_failures = 0
            return True

        self._healthy = False
        self._consecutive_failures += 1
        delay = self.next_reconnect_delay()
        time.sleep(min(delay, 2.0) if delay > 0 else 0.0)
        try:
            self.start()
            return True
        except TunnelUnavailableError:
            return False

    # ------------------------------------------------------------------
    # Auto-Discovery Registry (manifesto assinado)
    # ------------------------------------------------------------------
    def _sign_registry(self, payload: Dict[str, Any]) -> str:
        canonical = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return hmac.new(self._secret_key, canonical, hashlib.sha256).hexdigest()

    def publish_registry(self) -> Dict[str, Any]:
        """Publica o manifesto de descoberta com o endpoint atual."""
        return self._publish_registry([])

    def _publish_registry(self, provider_errors: List[str]) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "updated_at": _utc_now(),
            "endpoint": self._endpoint.to_dict() if self._endpoint else None,
            "providers_tried": [p.name for p in self._providers],
            "provider_errors": list(provider_errors),
            "grounding": {
                "country": "Moçambique",
                "carrier_note": "CGNAT Vodacom/Movitel bypassado via túnel",
            },
        }
        payload["signature"] = self._sign_registry(payload)
        self._registry_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self._registry_path.parent), prefix=".tmp-registry-"
        )
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, self._registry_path)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        return payload

    def verify_registry(self) -> bool:
        """Valida a assinatura HMAC-SHA256 do manifesto de descoberta."""
        if not self._registry_path.exists():
            return False
        with open(self._registry_path, "rb") as handle:
            payload = json.loads(handle.read().decode("utf-8"))
        signature = str(payload.pop("signature", ""))
        expected = self._sign_registry(payload)
        return hmac.compare_digest(signature, expected)

    # ------------------------------------------------------------------
    # Telemetria
    # ------------------------------------------------------------------
    def status(self) -> Dict[str, Any]:
        """Status do túnel para GET /api/v1/cloud/status (não bloqueante)."""
        mode = "Nuvem Ativa (Túnel Criptografado)" if (
            self._healthy and self._endpoint and self._endpoint.is_public
        ) else "Modo Local LAN"
        return {
            "mode": mode,
            "healthy": self._healthy,
            "endpoint": self._endpoint.to_dict() if self._endpoint else None,
            "active_provider": self._active_provider.name if self._active_provider else None,
            "consecutive_failures": self._consecutive_failures,
            "next_reconnect_delay_seconds": self.next_reconnect_delay(),
            "last_health_at": self._last_health_at,
            "registry_path": str(self._registry_path),
            "registry_signed": self.verify_registry(),
        }
