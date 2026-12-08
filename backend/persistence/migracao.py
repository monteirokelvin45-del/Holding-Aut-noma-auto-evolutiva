"""Migração e seed do cofre local (JSON) para o Postgres do Supabase.

Duas metades, e a diferença importa:

* **planear()** — lê o cofre do disco e produz o SQL exacto que seria aplicado.
  Não toca na rede. É o que corre em teste e o que o Presidente pode ler num
  PR antes de autorizar.
* **aplicar()** — envia os documentos por PostgREST (``upsert``). Idempotente:
  correr duas vezes grava o mesmo, não duplica.

Sem servidor Postgres neste ambiente, a prova é o SQL planeado + o cliente
REST testado com ``httpx.MockTransport``. O que **não** foi provado aqui é a
execução contra o Postgres real do Supabase — isso é o smoke test da Fase 2,
que corre no GitHub Actions quando as secrets existirem.
"""

from __future__ import annotations

# ruff: noqa: S608  (SQL gerado a partir do próprio cofre/JSONL da holding,
# com json.dumps + escape de aspas; não há entrada de utilizador externo.
# O destino é o SQL Editor do Supabase — não há driver por onde passar
# parâmetros.)
import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

from ..core import vault_store as vs
from ..core.logger import get_logger
from .cofre_cloud import CofreCloud
from .supabase_rest import ErroSupabase

log = get_logger("persistence.migracao")


def documentos_locais(
    vault_dir: Path, *, seed: bool = False
) -> Tuple[Dict[str, Dict[str, Any]], List[str]]:
    """Lê os documentos do cofre. Devolve ``(documentos, avisos)``.

    Com ``seed=True``, ficheiros em falta são preenchidos com o esquema por
    omissão (é assim que um projecto novo nasce com contabilidade válida em
    vez de zero tabelas).
    """
    documentos: Dict[str, Dict[str, Any]] = {}
    avisos: List[str] = []
    for nome in vs.VAULT_FILES:
        caminho = Path(vault_dir) / nome
        if caminho.is_file():
            try:
                dados = json.loads(caminho.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                avisos.append(f"{nome}: ilegível ({exc}); a usar esquema por omissão")
                dados = vs.DEFAULTS[nome]()
        elif seed:
            dados = vs.DEFAULTS[nome]()
            avisos.append(f"{nome}: ausente; semente criada")
        else:
            avisos.append(f"{nome}: ausente; ignorado (usar --seed para criar)")
            continue
        if not isinstance(dados, dict):
            avisos.append(f"{nome}: não é um objecto JSON; ignorado")
            continue
        documentos[nome] = dados
    return documentos, avisos


def _jsonb(valor: Any) -> str:
    """Literal SQL seguro para jsonb (aspas simples duplicadas)."""
    return "'" + json.dumps(valor, ensure_ascii=False).replace("'", "''") + "'::jsonb"


def sql_upsert_documentos(documentos: Dict[str, Dict[str, Any]]) -> str:
    """SQL idempotente para carregar o cofre à mão no SQL Editor.

    O SQL é construído por concatenação porque não há driver: o destino é o
    SQL Editor do Supabase, não uma execução local. Toda a entrada vem do
    próprio cofre (documentos que a holding escreveu) e passa por
    ``json.dumps`` + escape de aspas em ``_jsonb``. Não há entrada de utilizador
    externo neste caminho — o ``# noqa: S608`` abaixo é isso mesmo.
    """
    linhas: List[str] = [
        "-- Gerado por scripts/migrar_cofre.py --dry-run",
        "-- Colar em Supabase -> SQL Editor -> Run (idempotente).",
        "begin;",
    ]
    for nome, dados in documentos.items():
        nome_sql = "'" + nome.replace("'", "''") + "'"
        linhas.append(
            "insert into public.cofre_documentos (nome, conteudo, versao)"
            f" values ({nome_sql}, {_jsonb(dados)},"
            f" {int(dados.get('schema_version', 1) or 1)})"
            " on conflict (nome) do update set"
            " conteudo = excluded.conteudo,"
            " versao = excluded.versao,"
            " atualizado_em = now();"
        )
    linhas.append("commit;")
    return "\n".join(linhas) + "\n"


def sql_upsert_brain_calls(registos: Iterable[Dict[str, Any]]) -> str:
    """SQL para as chamadas ao cérebro (JSONL -> brain_calls)."""
    linhas = ["begin;"]
    for r in registos:
        provider = str(r.get("provider", ""))[:80].replace("'", "''")
        tarefa = str(r.get("task", "fast"))[:40].replace("'", "''")
        outcome = str(r.get("outcome", ""))[:40].replace("'", "''")
        detalhe = str(r.get("detail", ""))[:300].replace("'", "''")
        linhas.append(
            "insert into public.brain_calls"
            " (criado_em, provider, tarefa, latencia_ms, tokens, outcome, detalhe)"
            " values (coalesce("
            + (
                "'" + str(r.get("ts"))[:40].replace("'", "''") + "'::timestamptz, now())"
                if r.get("ts")
                else "now(), now())"
            )
            + f", '{provider}', '{tarefa}', {int(r.get('latency_ms', 0) or 0)},"
            f" {int(r.get('tokens', 0) or 0)}, '{outcome}', '{detalhe}');"
        )
    linhas.append("commit;")
    return "\n".join(linhas) + "\n"


def ler_brain_calls(caminho: Path, limite: int = 2000) -> List[Dict[str, Any]]:
    """Lê o JSONL do cérebro; linhas inválidas são ignoradas, não fatais."""
    if not Path(caminho).is_file():
        return []
    registos: List[Dict[str, Any]] = []
    try:
        linhas = Path(caminho).read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        log.warning("Não consegui ler %s: %s", caminho, exc)
        return []
    for bruta in linhas[-limite:]:
        linha = bruta.strip()
        if not linha:
            continue
        try:
            registo = json.loads(linha)
        except json.JSONDecodeError:
            continue
        if isinstance(registo, dict):
            registos.append(registo)
    return registos


def aplicar(documentos: Dict[str, Dict[str, Any]], *, cloud: CofreCloud) -> Dict[str, Any]:
    """Envia os documentos por REST. Devolve relatório (nunca levanta)."""
    if not cloud.ativo:
        return {
            "aplicado": False,
            "motivo": "cofre cloud inactivo (SUPABASE_URL/SUPABASE_SERVICE_KEY?)",
            "enviados": [],
            "falhas": [],
        }
    enviados: List[str] = []
    falhas: List[Dict[str, str]] = []
    for nome, dados in documentos.items():
        linha = {
            "nome": nome,
            "conteudo": dados,
            "versao": int(dados.get("schema_version", 1) or 1),
        }
        try:
            cloud.rest.upsert(CofreCloud.TABELA, linha, on_conflict=("nome",))
            enviados.append(nome)
        except ErroSupabase as exc:
            falhas.append({"nome": nome, "erro": str(exc)[:200]})
    return {
        "aplicado": not falhas,
        "enviados": enviados,
        "falhas": falhas,
    }


__all__ = [
    "aplicar",
    "documentos_locais",
    "ler_brain_calls",
    "sql_upsert_brain_calls",
    "sql_upsert_documentos",
]
