"""Entrada única do Worker Remoto de 16 GB RAM (GitHub Actions Runner).

Executa o pipeline solicitado pelo workflow automaton_cloud_worker.yml:

* video_card     -> backend/squads/video_card_pipeline.py (cartões drawtext 1080x1920);
* video_narrado  -> backend/squads/video_narrado_pipeline.py (gradiente + tarja +
                    acentos corretos + narração com áudio);
* ledger_backup  -> backend/cloud/storage_vault.py (snapshot HMAC-SHA256);
* market_scrape  -> coleta determinística de mercado com fallback offline;
* llm_batch      -> processamento em lote determinístico (offline-first; huggingface.co
                    e ollama.com estão bloqueados na sandbox -> nunca são chamados);
* uptime_check   -> rodada de probes estilo upptime (histórico git-native).

Uso:
    python -m backend.cloud.worker_entry \
        --job-id <id> --job-type video_narrado \
        --payload-json '{"title":"Automação","lines":["M-Pesa","três"]}' --out-dir out
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List

__all__ = ["run_job", "main", "MARKET_SOURCES", "run_market_scrape", "run_llm_batch"]

MARKET_SOURCES: List[str] = [
    "https://api.github.com/rate_limit",
]

MAX_SCRAPE_BYTES = 512_000
SCRAPE_TIMEOUT = 10.0


def run_video_card(payload: Dict[str, Any], out_dir: Path) -> Dict[str, Any]:
    """Cartões de vídeo com drawtext por cena (pipeline video_card)."""
    from backend.squads.video_card_pipeline import render_batch

    return render_batch(payload, out_dir)


def run_video_narrado(payload: Dict[str, Any], out_dir: Path) -> Dict[str, Any]:
    """Vídeo narrado: gradiente + tarja + acentos corretos + áudio."""
    from backend.squads.video_narrado_pipeline import run_narrated_batch

    return run_narrated_batch(payload, out_dir)


def run_ledger_backup(payload: Dict[str, Any], out_dir: Path) -> Dict[str, Any]:
    from backend.cloud.storage_vault import CloudStorageVault

    root = Path(payload.get("root_dir", "."))
    vault = CloudStorageVault.build_default(root_dir=root, ledger_path=root / "ledger.json")
    report = vault.sync_financial_ledger()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "ledger_backup_report.json").write_text(
        json.dumps(report.to_dict(), ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    return {"pipeline": "ledger_backup", "report": report.to_dict()}


def run_market_scrape(payload: Dict[str, Any], out_dir: Path) -> Dict[str, Any]:
    """Coleta de mercado com fallback determinístico 100% offline.

    Para cada URL do payload tenta baixar o conteúdo (limite 512 KB); sem rede,
    gera um registro determinístico derivado da própria URL (nunca falha os
    testes sem internet).
    """
    urls: List[str] = [str(u) for u in payload.get("urls", MARKET_SOURCES)]
    records: List[Dict[str, Any]] = []
    for url in urls:
        record: Dict[str, Any] = {"url": url}
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "AutomatonCloud/1.0"})
            with urllib.request.urlopen(request, timeout=SCRAPE_TIMEOUT) as response:
                body = response.read(MAX_SCRAPE_BYTES)
            record["source"] = "live"
            record["status"] = getattr(response, "status", 200)
            record["content_sha256"] = hashlib.sha256(body).hexdigest()
            record["size_bytes"] = len(body)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            seed = hashlib.sha256(url.encode("utf-8")).hexdigest()
            record["source"] = "offline-deterministic"
            record["status"] = 0
            record["content_sha256"] = seed
            record["size_bytes"] = 0
            record["offline_reason"] = f"{type(exc).__name__}: {exc}"[:200]
        records.append(record)

    result = {
        "pipeline": "market_scrape",
        "records": records,
        "live": sum(1 for r in records if r["source"] == "live"),
        "offline": sum(1 for r in records if r["source"] == "offline-deterministic"),
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "market_snapshot.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )
    return result


def run_llm_batch(payload: Dict[str, Any], out_dir: Path) -> Dict[str, Any]:
    """Lote de processamento de texto determinístico (sem modelos externos).

    huggingface.co e ollama.com estão bloqueados na sandbox: este pipeline aplica
    transformações determinísticas (normalização, títulos, digest) sobre cada
    item, gerando resultados reproduzíveis byte a byte.
    """
    items: List[Dict[str, Any]] = [dict(item) for item in payload.get("items", [])]
    if not items:
        raise ValueError("Payload llm_batch sem 'items' (lista de itens de texto).")
    processed: List[Dict[str, Any]] = []
    for index, item in enumerate(items):
        text = str(item.get("text", "")).strip()
        if not text:
            raise ValueError(f"Item {index} do lote sem campo 'text'.")
        normalized = " ".join(text.split())
        title = normalized[:60] + ("..." if len(normalized) > 60 else "")
        words = normalized.lower().split()
        processed.append(
            {
                "id": item.get("id", f"item-{index:04d}"),
                "title": title,
                "word_count": len(words),
                "digest": hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16],
                "summary": f"{title} ({len(words)} palavras)",
            }
        )
    result = {"pipeline": "llm_batch", "processed": processed, "count": len(processed)}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "llm_batch_results.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )
    return result


def run_uptime_check(payload: Dict[str, Any], out_dir: Path) -> Dict[str, Any]:
    """Rodada de uptime estilo upptime: probes, incidentes e relatório git-native.

    Os alvos vêm do payload (lista de {id, kind, address}); o histórico é gravado
    em out/ para ser commitado em state/health/ pelo workflow agendado.
    """
    from backend.cloud.health_monitor import HealthMonitor, MonitorTarget

    raw_targets = payload.get("targets") or [
        {"id": "github-api", "kind": "http", "address": "https://api.github.com/rate_limit"},
        {"id": "github-main", "kind": "http", "address": "https://github.com"},
    ]
    targets = [
        MonitorTarget(
            id=str(item["id"]),
            kind=str(item.get("kind", "http")),
            address=str(item["address"]),
            timeout=float(item.get("timeout", 8.0)),
            expected_status=int(item.get("expected_status", 200)),
        )
        for item in raw_targets
    ]
    monitor = HealthMonitor(
        history_path=out_dir / "health_history.json",
        targets=targets,
        failure_threshold=int(payload.get("failure_threshold", 2)),
    )
    results = monitor.check_all()
    report = {
        "pipeline": "uptime_check",
        "status_page": monitor.status_page(),
        "results": [result.to_dict() for result in results],
    }
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "uptime_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )
    return report


HANDLERS: Dict[str, Callable[[Dict[str, Any], Path], Dict[str, Any]]] = {
    "video_card": run_video_card,
    "video_narrado": run_video_narrado,
    "ledger_backup": run_ledger_backup,
    "market_scrape": run_market_scrape,
    "llm_batch": run_llm_batch,
    "uptime_check": run_uptime_check,
}


def run_job(job_id: str, job_type: str, payload: Dict[str, Any], out_dir: str | Path) -> Dict[str, Any]:
    """Executa o pipeline do job e grava result.json no diretório de saída."""
    if job_type not in HANDLERS:
        raise ValueError(
            f"job_type desconhecido: '{job_type}'. Suportados: {sorted(HANDLERS)}."
        )
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    result = HANDLERS[job_type](payload, out)
    envelope = {
        "job_id": job_id,
        "job_type": job_type,
        "status": "COMPLETED",
        "result": result,
    }
    (out / "result.json").write_text(
        json.dumps(envelope, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )
    return envelope


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Automaton Cloud Worker (GitHub Actions 16 GB)")
    parser.add_argument("--job-id", required=True, help="ID único do job (MissionTimeline).")
    parser.add_argument(
        "--job-type",
        required=True,
        choices=sorted(HANDLERS),
        help="Tipo do pipeline a executar.",
    )
    parser.add_argument("--payload-json", required=True, help="Payload do job em JSON.")
    parser.add_argument("--out-dir", default="out", help="Diretório de artefatos (padrão: out).")
    args = parser.parse_args(argv)

    try:
        payload = json.loads(args.payload_json)
    except ValueError as exc:
        print(f"[automaton-worker] payload_json inválido: {exc}", file=sys.stderr)
        return 2
    if not isinstance(payload, dict):
        print("[automaton-worker] payload_json deve ser um objeto JSON.", file=sys.stderr)
        return 2

    try:
        envelope = run_job(args.job_id, args.job_type, payload, args.out_dir)
    except Exception as exc:  # noqa: BLE001 - worker sempre reporta erro estruturado
        failure = {
            "job_id": args.job_id,
            "job_type": args.job_type,
            "status": "FAILED",
            "error": f"{type(exc).__name__}: {exc}",
        }
        out = Path(args.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        (out / "result.json").write_text(
            json.dumps(failure, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
        )
        print(f"[automaton-worker] job falhou: {failure['error']}", file=sys.stderr)
        return 1

    print(f"[automaton-worker] job {envelope['job_id']} COMPLETED via {args.job_type}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
