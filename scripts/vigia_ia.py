#!/usr/bin/env python3
"""Sonda os provedores de LLM sem chave e guarda o veredicto.

Existe como ficheiro e não como heredoc dentro do YAML porque um ``<<'PY'``
indentado dentro de um bloco ``run: |`` perde a indentação no parser do YAML e
o shell fica à espera de um delimitador que nunca chega. Aconteceu: o passo
«Verificar sintaxe dos workflows» do workflow do APK apanhou-o e falhou, e o
erro — «here-document at line 5 delimited by end-of-file» — não aponta para a
causa.

Um ficheiro é testável, legível e não depende de indentação.

Uso:
    python scripts/vigia_ia.py                # sonda e grava em estado-ia/
    python scripts/vigia_ia.py --resumo       # imprime o resumo em markdown
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

CARPETA = RAIZ / "estado-ia"


def sondar() -> int:
    """Corre a sonda e grava os três ficheiros. Devolve o código de saída."""
    from backend.core.llm_vigia import gravar_historico, sondar_provedores

    try:
        relatorio = sondar_provedores()
    except Exception:
        # Uma sonda que rebenta NÃO é um provedor vivo. Sai com erro para que o
        # job fique vermelho: um verde com zero entregas é falha.
        traceback.print_exc()
        return 1

    print(f"VEREDICTO: {relatorio.veredicto}")
    for sonda_provedor in relatorio.sondas:
        print(
            f"  {sonda_provedor.nome:14} {sonda_provedor.estado:9} "
            f"{sonda_provedor.latencia_ms}ms {sonda_provedor.erro}"
        )

    CARPETA.mkdir(parents=True, exist_ok=True)
    gravar_historico(relatorio, CARPETA / "historico.json")
    (CARPETA / "relatorio.json").write_text(
        json.dumps(relatorio.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (CARPETA / "veredicto.txt").write_text(relatorio.veredicto, encoding="utf-8")
    return 0


def resumo() -> int:
    """Imprime o relatório em markdown, para o sumário do job."""
    caminho = CARPETA / "relatorio.json"
    if not caminho.is_file():
        print("A sonda não produziu relatório — ver o log do passo anterior.")
        return 0

    dados = json.loads(caminho.read_text(encoding="utf-8"))
    print(f"**Veredicto:** `{dados['veredicto']}`")
    print()
    print("| Provedor | Estado | Latência | Nota |")
    print("|---|---|---|---|")
    for sonda_provedor in dados["sondas"]:
        erro = (sonda_provedor.get("erro") or "")[:60].replace("|", "/")
        print(
            f"| {sonda_provedor['nome']} | {sonda_provedor['estado']} "
            f"| {sonda_provedor['latencia_ms']} ms | {erro} |"
        )
    print()
    print(dados["nota"])
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Vigia dos provedores de IA sem chave.")
    parser.add_argument(
        "--resumo", action="store_true", help="Imprime o resumo em markdown."
    )
    args = parser.parse_args(argv)

    if args.resumo:
        return resumo()
    return sondar()


if __name__ == "__main__":
    raise SystemExit(main())
