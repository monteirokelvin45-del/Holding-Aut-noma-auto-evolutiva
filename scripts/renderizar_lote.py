#!/usr/bin/env python3
"""Renderiza vídeos em lote a partir de um pedido em JSON — para o worker.

## Porque existe

O `offline_video_pipeline` é uma biblioteca: recebe frases, devolve um MP4.
Não tem linha de comandos. Isso bastava enquanto o backend era o único
cliente. Deixa de bastar quando o trabalho pesado tem de sair para um runner
do GitHub, porque aí o pedido chega como **dados**, não como uma chamada de
função dentro do mesmo processo.

Este é o adaptador: lê JSON, chama a biblioteca, escreve os ficheiros e um
relatório do que conseguiu.

## O formato do pedido

```json
{
  "lote": "2026-12-05-semana-1",
  "idioma": "pt",
  "videos": [
    {"id": "v001", "titulo": "M-Pesa para lojas", "frases": ["...", "..."]},
    {"id": "v002", "titulo": "e-Mola em Maputo",  "frases": ["..."]}
  ]
}
```

O `id` é obrigatório e tem de ser único: é o nome da pasta de saída de cada
vídeo. Sem ele, dois vídeos do mesmo lote escrevem no mesmo sítio e um
apaga o outro — o tipo de erro que só se vê no fim.

## O que devolve

Um `relatorio.json` com o que correu e o que não correu, mais o motivo. Um
lote de 20 vídeos onde 3 falham tem de dizer **quais 3 e porquê** — um
relatório que só diz «17 ok» não serve para ninguém.

Código de saída: 0 se pelo menos um vídeo saiu, 1 se nenhum saiu. Um lote
parcialmente falhado não é uma falha do job: o que saiu deve ser publicado.

Uso:
    python3 scripts/renderizar_lote.py pedido.json --saida output
    python3 scripts/renderizar_lote.py pedido.json --limite 3   # ensaio
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

#: Quantos vídeos, no máximo, um pedido pode trazer. Não é uma limitação
#: técnica — é uma proteção contra um pedido malformado que peça 10 000 e
#: consuma seis horas de runner sem ninguém a olhar.
MAX_VIDEOS = 60

#: Frases por vídeo. Um short é 60-200 palavras; 40 frases já é um documentário.
MAX_FRASES = 80


class PedidoInvalido(Exception):
    """O pedido não serve. Nunca é uma falha de render, é uma falha de dados."""


def validar(pedido: Any) -> Dict[str, Any]:
    """Valida o pedido e devolve-o normalizado.

    Tudo o que está errado é dito de uma vez, não à primeira. Um lote com
    cinco problemas que só revela um por execução consome cinco execuções.
    """
    if not isinstance(pedido, dict):
        raise PedidoInvalido("o pedido tem de ser um objecto JSON")
    videos = pedido.get("videos")
    if not isinstance(videos, list) or not videos:
        raise PedidoInvalido("o pedido tem de trazer «videos» como lista não vazia")
    if len(videos) > MAX_VIDEOS:
        raise PedidoInvalido(
            f"{len(videos)} vídeos num pedido; o máximo é {MAX_VIDEOS}. "
            "Dividir em lotes: um job que corre seis horas e falha no fim "
            "não devolve nada."
        )

    problemas: List[str] = []
    vistos: set[str] = set()
    normalizados: List[Dict[str, Any]] = []
    for i, video in enumerate(videos):
        if not isinstance(video, dict):
            problemas.append(f"vídeo {i}: não é um objecto")
            continue
        vid = str(video.get("id") or "").strip()
        if not vid:
            problemas.append(f"vídeo {i}: sem «id» — é o nome da pasta de saída")
        elif vid in vistos:
            problemas.append(f"vídeo {i}: id «{vid}» repetido — dois vídeos escrevem no mesmo sítio")
        else:
            vistos.add(vid)
        frases = video.get("frases")
        if not isinstance(frases, list) or not frases:
            problemas.append(f"vídeo {i} ({vid or '?'}): sem «frases»")
        elif len(frases) > MAX_FRASES:
            problemas.append(f"vídeo {i} ({vid}): {len(frases)} frases, máximo {MAX_FRASES}")
        elif not all(isinstance(f, str) and f.strip() for f in frases):
            problemas.append(f"vídeo {i} ({vid}): há frases vazias ou que não são texto")
        normalizados.append({
            "id": vid,
            "titulo": str(video.get("titulo") or vid)[:120],
            "frases": [str(f).strip() for f in (frases or []) if str(f).strip()],
        })

    if problemas:
        raise PedidoInvalido("; ".join(problemas[:6]))

    return {
        "lote": str(pedido.get("lote") or time.strftime("%Y%m%d-%H%M%S")),
        "idioma": str(pedido.get("idioma") or "pt"),
        "videos": normalizados,
    }


def renderizar(pedido: Dict[str, Any], saida: Path, limite: int = 0) -> Dict[str, Any]:
    """Renderiza o lote. Devolve o relatório. Nunca lança por falha de vídeo."""
    from backend.squads.offline_video_pipeline import offline_pipeline

    saida.mkdir(parents=True, exist_ok=True)
    videos = pedido["videos"][:limite] if limite > 0 else pedido["videos"]
    relatorio: Dict[str, Any] = {
        "lote": pedido["lote"],
        "idioma": pedido["idioma"],
        "pedidos": len(videos),
        "ok": [],
        "falhas": [],
        "iniciado": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }

    for n, video in enumerate(videos, start=1):
        destino = saida / video["id"]
        inicio = time.monotonic()
        print(f"[{n}/{len(videos)}] {video['id']}: {video['titulo']}", flush=True)
        try:
            resultado = offline_pipeline.produzir(
                frases=video["frases"],
                titulo=video["titulo"],
                out_dir=destino,
                language=pedido["idioma"],
            )
            segundos = round(time.monotonic() - inicio, 1)
            entrada = {
                "id": video["id"],
                "titulo": video["titulo"],
                "segundos": segundos,
                **resultado.to_dict(),
            }
            if resultado.ok and resultado.video:
                relatorio["ok"].append(entrada)
                print(f"    ok em {segundos}s -> {resultado.video}", flush=True)
            else:
                relatorio["falhas"].append({
                    **entrada,
                    "motivo": "; ".join(resultado.notas) or "sem vídeo produzido",
                })
                print(f"    FALHOU: {'; '.join(resultado.notas)}", flush=True)
        except Exception as exc:  # um vídeo mau não pode parar o lote
            relatorio["falhas"].append({
                "id": video["id"],
                "titulo": video["titulo"],
                "motivo": f"{type(exc).__name__}: {exc}"[:400],
            })
            print(f"    ERRO: {exc}", flush=True)

    relatorio["terminado"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    relatorio["total_ok"] = len(relatorio["ok"])
    relatorio["total_falhas"] = len(relatorio["falhas"])
    (saida / "relatorio.json").write_text(
        json.dumps(relatorio, indent=2, ensure_ascii=False)
    )
    return relatorio


def main() -> int:
    ap = argparse.ArgumentParser(description="Renderiza um lote de vídeos a partir de JSON.")
    ap.add_argument("pedido", help="ficheiro JSON com o pedido")
    ap.add_argument("--saida", default="output", help="directório de saída (default: output)")
    ap.add_argument("--limite", type=int, default=0, help="renderizar só os primeiros N")
    args = ap.parse_args()

    caminho = Path(args.pedido)
    if not caminho.is_file():
        print(f"ERRO: não encontrei {caminho}", file=sys.stderr)
        return 2
    try:
        pedido = validar(json.loads(caminho.read_text()))
    except json.JSONDecodeError as exc:
        print(f"ERRO: JSON inválido em {caminho}: {exc}", file=sys.stderr)
        return 2
    except PedidoInvalido as exc:
        print(f"ERRO: pedido inválido — {exc}", file=sys.stderr)
        return 2

    relatorio = renderizar(pedido, Path(args.saida), limite=args.limite)
    print(
        f"\n{relatorio['total_ok']} de {relatorio['pedidos']} vídeos produzidos, "
        f"{relatorio['total_falhas']} falhas",
        flush=True,
    )
    for falha in relatorio["falhas"]:
        print(f"  falhou {falha['id']}: {falha.get('motivo', '?')[:120]}", flush=True)

    # 0 se saiu alguma coisa. Um lote parcial não é um job falhado: o que saiu
    # tem de ser publicado, ou perdem-se 17 vídeos por causa de 3.
    return 0 if relatorio["total_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
