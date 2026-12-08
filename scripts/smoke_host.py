#!/usr/bin/env python3
"""Smoke test real contra o backend no host fixo.

Não é um teste unitário: bate na URL pública, com rede, e imprime as respostas
verbatim. É a diferença entre "deve funcionar" e "testei e deu isto".

O que verifica, pela ordem em que o APK também o faz:

1. ``GET /health`` — 200 e ``status: ok``. É o que o cron usa para manter o
   host acordado (Render free adormece aos 15 min) e para detetar queda.
2. ``GET /api/brain/status`` — 200, com provedores e resumo (painel «Motor de IA»).
3. Autenticação — ``GET /auth/verificar`` sem token tem de dar 401 (se o
   servidor exigir token) e com token 200. Prova os dois lados: que a porta
   está fechada e que a chave do APK abre.
4. Opcional: mantém o Supabase acordado, inserindo uma linha em ``pings``
   (o plano free pausa o projecto após 7 dias sem actividade).

Uso:

    python scripts/smoke_host.py --url https://exemplo.onrender.com --token "$TOKEN"
    python scripts/smoke_host.py            # lê AUTOMATON_BASE_URL / AUTOMATON_API_TOKEN

Sai com código 0 só se tudo passar. Nunca imprime o token — só a impressão
sha256 truncada, a mesma que o ``/health`` publica.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import time
from typing import Any, Dict, List, Optional

import httpx

TIMEOUT = 90.0  # Render free pode levar ~60 s a acordar


def impressao(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()[:12]


class Resultado:
    def __init__(self) -> None:
        self.checks: List[Dict[str, Any]] = []

    def add(self, nome: str, ok: bool, detalhe: Any) -> bool:
        self.checks.append({"check": nome, "ok": ok, "detalhe": detalhe})
        simbolo = "OK  " if ok else "FALHA"
        print(f"[{simbolo}] {nome}: {json.dumps(detalhe, ensure_ascii=False)[:400]}")
        return ok

    @property
    def ok(self) -> bool:
        return bool(self.checks) and all(c["ok"] for c in self.checks)


def _get(
    cliente: httpx.Client, url: str, *, headers: Optional[Dict[str, str]] = None
) -> httpx.Response:
    """GET com uma segunda tentativa: acordar um host free não é falhar."""
    inicio = time.monotonic()
    resposta = cliente.get(url, headers=headers or {})
    if resposta.status_code >= 500 and time.monotonic() - inicio < 70:
        time.sleep(3)
        resposta = cliente.get(url, headers=headers or {})
    return resposta


def verificar_host(base: str, token: str, *, cliente: Optional[httpx.Client] = None) -> Resultado:
    base = base.rstrip("/")
    res = Resultado()
    proprio = cliente is None
    cliente = cliente or httpx.Client(timeout=TIMEOUT, follow_redirects=True)
    cabecalhos = {"X-Automaton-Token": token} if token else {}
    try:
        # 1) /health
        inicio = time.monotonic()
        r = _get(cliente, f"{base}/health")
        duracao = round((time.monotonic() - inicio) * 1000)
        corpo: Dict[str, Any] = {}
        with contextlib.suppress(ValueError):
            corpo = r.json()
        res.add(
            "GET /health",
            r.status_code == 200 and corpo.get("status") == "ok",
            {
                "http": r.status_code,
                "ms": duracao,
                "status": corpo.get("status"),
                "version": corpo.get("version"),
                "env": corpo.get("env"),
                "websocket": corpo.get("websocket_disponivel"),
                "vault_cloud": (corpo.get("vault") or {}).get("cloud"),
            },
        )
        impressao_servidor = (corpo.get("token_exigido") or "").strip()
        if token and impressao_servidor:
            res.add(
                "token do APK coincide com o servidor",
                impressao_servidor == impressao(token),
                {"servidor": impressao_servidor, "apk": impressao(token)},
            )

        # 2) /api/brain/status
        r = _get(cliente, f"{base}/api/brain/status")
        cerebro: Dict[str, Any] = {}
        with contextlib.suppress(ValueError):
            cerebro = r.json()
        resumo = cerebro.get("summary") or {}
        res.add(
            "GET /api/brain/status",
            r.status_code == 200 and bool(resumo),
            {
                "http": r.status_code,
                "providers": len(cerebro.get("providers") or []),
                "healthy": resumo.get("healthy"),
                "degraded": resumo.get("degraded"),
                "down": resumo.get("down"),
                "verificados": resumo.get("verificados"),
            },
        )

        # 3) autenticação, nos dois sentidos
        r = _get(cliente, f"{base}/auth/verificar")
        esperado_sem_token = 401 if impressao_servidor else 200
        res.add(
            "GET /auth/verificar sem token",
            r.status_code == esperado_sem_token,
            {"http": r.status_code, "esperado": esperado_sem_token},
        )
        if token:
            r = _get(cliente, f"{base}/auth/verificar", headers=cabecalhos)
            res.add(
                "GET /auth/verificar com token",
                r.status_code == 200,
                {"http": r.status_code},
            )
        return res
    finally:
        if proprio:
            cliente.close()


def acordar_supabase(url: str, chave: str, *, cliente: Optional[httpx.Client] = None) -> bool:
    """Insere um ping no Postgres. Mantém o projecto free fora da pausa."""
    if not (url and chave):
        print("[SKIP ] Supabase: SUPABASE_URL/SUPABASE_SERVICE_KEY ausentes")
        return True
    proprio = cliente is None
    cliente = cliente or httpx.Client(timeout=30.0)
    try:
        resposta = cliente.post(
            f"{url.rstrip('/')}/rest/v1/pings",
            json={"origem": "github-actions"},
            headers={
                "apikey": chave,
                "Authorization": f"Bearer {chave}",
                "Content-Type": "application/json",
                "Prefer": "return=minimal",
            },
        )
        ok = 200 <= resposta.status_code < 300
        print(f"[{'OK  ' if ok else 'FALHA'}] Supabase ping: HTTP {resposta.status_code}")
        return ok
    finally:
        if proprio:
            cliente.close()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("AUTOMATON_BASE_URL", ""))
    parser.add_argument("--token", default=os.environ.get("AUTOMATON_API_TOKEN", ""))
    parser.add_argument("--sem-supabase", action="store_true")
    parser.add_argument("--json", type=str, default="", help="gravar relatório JSON")
    args = parser.parse_args(argv)

    if not args.url:
        print("FALHA: sem URL. Usar --url ou AUTOMATON_BASE_URL.")
        return 2

    print(f"Alvo: {args.url}")
    res = verificar_host(args.url, args.token)
    if not args.sem_supabase:
        res.add(
            "Supabase acordado",
            acordar_supabase(
                os.environ.get("SUPABASE_URL", ""),
                os.environ.get("SUPABASE_SERVICE_KEY", ""),
            ),
            {"ping": "pings"},
        )

    relatorio = {"url": args.url, "ok": res.ok, "checks": res.checks}
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(relatorio, fh, ensure_ascii=False, indent=2)
        print(f"Relatório: {args.json}")
    print("RESULTADO:", "TUDO OK" if res.ok else "HÁ FALHAS")
    return 0 if res.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
