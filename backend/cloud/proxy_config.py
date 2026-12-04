"""Módulo extra E - Proxy Config: auto-HTTPS reverso estilo Caddy/Traefik.

Ideias destiladas da pesquisa no GitHub:
* Caddy/Traefik (padrões dos PaaS Coolify/Kubero/LoomDeploy) - reverse proxy
  com HTTPS automático, headers de segurança e health checks;
* kipitiny/LoomDeploy - auto-SSL + tunnel Cloudflare + verified health.

Implementado aqui: gerador de Caddyfile e de configuração dinâmica Traefik a
partir do endpoint descoberto pelo TunnelManager (registro assinado), com
HSTS, compressão, proteção contra MIME-sniffing e upstream do nó local.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

__all__ = [
    "ProxyConfigError",
    "generate_caddyfile",
    "generate_traefik_config",
    "ProxyConfigManager",
]

SECURITY_HEADERS = [
    ("Strict-Transport-Security", "max-age=31536000; includeSubDomains"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "strict-origin-when-cross-origin"),
]


class ProxyConfigError(Exception):
    """Endpoint inválido ou configuração impossível de gerar."""


def _validate_endpoint(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ProxyConfigError(f"Endpoint com esquema inválido: {url!r}")
    if not parsed.hostname:
        raise ProxyConfigError(f"Endpoint sem host: {url!r}")
    return parsed.hostname


def generate_caddyfile(public_url: str, upstream: str = "127.0.0.1:8000") -> str:
    """Gera um Caddyfile de reverse proxy com HTTPS automático (on-demand TLS)."""
    host = _validate_endpoint(public_url)
    parsed = urlparse(public_url)
    site_block = host if parsed.scheme == "https" else f"http://{host}"
    header_lines = "\n".join(
        f"\t\t{name} {value}" for name, value in SECURITY_HEADERS
    )
    return f"""# Gerado pela Automaton Cloud (US$ 0.00/mês)
# Caddyfile - reverse proxy com HTTPS automático para o túnel do nó mestre.
{site_block} {{
\tencode gzip zstd

\thealthz /healthz

\treverse_proxy {upstream} {{
\t\thealth_uri /healthz
\t\thealth_interval 30s
\t\thealth_timeout 5s
\t}}

\theader {{
{header_lines}
\t\t-Server
\t}}
}}
"""


def generate_traefik_config(
    public_url: str, upstream: str = "127.0.0.1:8000", service_name: str = "automaton-api"
) -> Dict[str, Any]:
    """Gera a configuração dinâmica do Traefik (dict JSON/YAML-ready)."""
    host = _validate_endpoint(public_url)
    parsed = urlparse(public_url)
    entrypoints = ["websecure"] if parsed.scheme == "https" else ["web"]
    middlewares = {
        "automaton-security": {
            "headers": {
                "stsSeconds": 31536000,
                "stsIncludeSubdomains": True,
                "contentTypeNosniff": True,
                "frameDeny": True,
                "referrerPolicy": "strict-origin-when-cross-origin",
                "customResponseHeaders": {"Server": ""},
            }
        },
        "automaton-compress": {"compress": {}},
    }
    config: Dict[str, Any] = {
        "http": {
            "routers": {
                service_name: {
                    "rule": f"Host(`{host}`)",
                    "entryPoints": entrypoints,
                    "service": service_name,
                    "middlewares": ["automaton-security", "automaton-compress"],
                    "tls": {"certResolver": "le"} if parsed.scheme == "https" else {},
                }
            },
            "services": {
                service_name: {
                    "loadBalancer": {
                        "servers": [{"url": f"http://{upstream}"}],
                        "healthCheck": {
                            "path": "/healthz",
                            "interval": "30s",
                            "timeout": "5s",
                        },
                    }
                }
            },
            "middlewares": middlewares,
        },
        "grounding": {
            "country": "Moçambique",
            "note": "CGNAT Vodacom/Movitel bypassado pelo túnel Automaton Cloud",
        },
    }
    return config


@dataclass
class ProxyConfigManager:
    """Escreve as configurações do proxy em disco a partir do registry do túnel."""

    output_dir: str | Path
    upstream: str = "127.0.0.1:8000"

    def generate_all(self, public_url: str) -> Dict[str, Any]:
        """Gera Caddyfile + Traefik dynamic config e devolve os caminhos."""
        out = Path(self.output_dir)
        out.mkdir(parents=True, exist_ok=True)

        caddyfile_path = out / "Caddyfile"
        caddyfile_path.write_text(
            generate_caddyfile(public_url, self.upstream), encoding="utf-8"
        )

        traefik_path = out / "traefik_dynamic.json"
        traefik_config = generate_traefik_config(public_url, self.upstream)
        traefik_path.write_text(
            json.dumps(traefik_config, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )

        return {
            "public_url": public_url,
            "upstream": self.upstream,
            "caddyfile": str(caddyfile_path),
            "traefik_dynamic": str(traefik_path),
            "host": _validate_endpoint(public_url),
        }

    def generate_from_registry(self, registry_path: str | Path) -> Dict[str, Any]:
        """Lê o manifesto assinado do TunnelManager e gera os configs do endpoint."""
        registry_file = Path(registry_path)
        if not registry_file.exists():
            raise ProxyConfigError(
                f"Registro de túnel inexistente: {registry_file}. "
                "Suba o TunnelManager antes de gerar o proxy."
            )
        with open(registry_file, "rb") as handle:
            registry = json.loads(handle.read().decode("utf-8"))
        endpoint = registry.get("endpoint") or {}
        url = endpoint.get("url")
        if not url:
            raise ProxyConfigError("Registro de túnel sem endpoint.url válido.")
        return self.generate_all(str(url))
