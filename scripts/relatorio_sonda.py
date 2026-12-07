#!/usr/bin/env python3
"""Relatório completo da sonda: fornecedores + motor do servidor + caminho real.

## Porque é um ficheiro e não um heredoc no workflow

A primeira versão era um heredoc Python dentro do `run:` do YAML. O corpo
ficou na coluna 0, o que quebra a indentação do bloco e invalida o ficheiro
inteiro. O sintoma não foi um erro claro: foi o workflow **perder o gatilho
`workflow_dispatch`** («Workflow does not have 'workflow_dispatch' trigger»,
HTTP 422 no dispatch) — porque o GitHub não consegue ler o `on:`.

Um erro num sítio, sintoma noutro, e nenhuma mensagem a ligar os dois. Um
ficheiro à parte não pode ter esse problema, e pode ser testado sem o YAML.

Uso:
    python3 scripts/relatorio_sonda.py
Lê de: GITHUB_TOKEN, BACKEND_URL, BACKEND_TOKEN.
"""

from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__)))

import sonda_ia_gratis as sonda  # noqa: E402


def main() -> int:
    relatorio = sonda.medir(os.environ.get("GITHUB_TOKEN", ""))
    url = os.environ.get("BACKEND_URL", "")
    if url:
        token = os.environ.get("BACKEND_TOKEN", "apk-token-publico")
        relatorio["motor"] = sonda.estado_do_motor(url, token)
        relatorio["backend"] = sonda.testar_backend(url, token)
    print(json.dumps(relatorio, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
