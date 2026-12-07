#!/usr/bin/env python3
"""Verifica a sintaxe de todos os blocos `run:` dos workflows.

## Porque existe

No run 46717518631 acrescentei um `fi` a mais a um bloco do workflow. O
GitHub Actions não valida a sintaxe de shell antes de correr: o passo
falhou com «Chave de debug estável», e o APK nem chegou a ser compilado.
Depois disso gastei mais dois runs a olhar para outra coisa.

Um `bash -n` local teria dito em meio segundo. Este script extrai cada
bloco `run: |` de cada workflow e passa-o por `bash -n`.

## Limite

Verifica sintaxe, não semântica. Um comando que não existe, uma variável
vazia ou um `if` logicamente invertido passam. Apanha a classe de erro mais
comum e mais caro — o script que não é um script válido.

Uso:
    python3 scripts/verificar_workflows.py
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Optional

WORKFLOWS = Path(".github/workflows")


def extrair_blocos(texto: str) -> list[tuple[int, str]]:
    """Extrai os blocos `run: |` com a sua linha inicial."""
    blocos: list[tuple[int, str]] = []
    linhas = texto.splitlines()
    i = 0
    while i < len(linhas):
        if re.match(r"^\s*run:\s*\|", linhas[i]):
            indentacao = len(linhas[i]) - len(linhas[i].lstrip())
            corpo: list[str] = []
            inicio = i + 2  # 1-based
            j = i + 1
            while j < len(linhas):
                linha = linhas[j]
                if linha.strip() and (len(linha) - len(linha.lstrip())) <= indentacao:
                    break
                corpo.append(linha)
                j += 1
            # Remover a indentação comum.
            margem = min(
                (len(l) - len(l.lstrip()) for l in corpo if l.strip()), default=0
            )
            texto_script = "\n".join(l[margem:] if len(l) >= margem else l for l in corpo)
            blocos.append((inicio, texto_script))
            i = j
        else:
            i += 1
    return blocos


def validar_yaml(ficheiro: Path) -> Optional[str]:
    """O ficheiro é YAML válido? Devolve a mensagem de erro, ou None.

    ## Porque esta verificação faltava e porque importa

    O script original só fazia `bash -n` nos blocos `run:`. Um heredoc com o
    corpo na coluna 0 passa nesse teste — o shell é válido — mas parte a
    indentação do bloco YAML e **invalida o ficheiro inteiro**.

    O sintoma não foi um erro de YAML: foi o workflow perder o gatilho
    `workflow_dispatch` («Workflow does not have 'workflow_dispatch'
    trigger», HTTP 422), o que fez parecer um problema de permissões ou de
    registo do workflow. Perdi tempo a procurar no sítio errado porque a
    única verificação que tinha corria dentro do bloco que estava partido.

    É a mesma lição do `fi` a mais: o que valida tem de ser independente do
    que é validado.
    """
    try:
        import yaml  # type: ignore
    except ImportError:
        # PyYAML não vem com o Python do sistema, e o passo do CI corre com
        # ele. Sem a biblioteca, a verificação falha em silêncio — e uma
        # verificação que passa quando não verificou nada é pior do que não
        # existir. Foi exactamente isto que aconteceu na primeira versão:
        # testei-a com o `python3` que tinha PyYAML, e o CI não tem.
        return "PyYAML ausente — não consigo validar o YAML"
    try:
        with ficheiro.open() as f:
            yaml.safe_load(f)
        return None
    except Exception as exc:  # ScannerError, ParserError, …
        # Só a primeira linha: a mensagem completa tem 20 linhas de contexto
        # e o que interessa é o número da linha.
        primeira = str(exc).splitlines()
        return " | ".join(p.strip() for p in primeira[:4] if p.strip())


def main() -> int:
    if not WORKFLOWS.exists():
        print(f"não encontrei {WORKFLOWS}", file=sys.stderr)
        return 2

    problemas = 0
    total = 0

    # 0. O ficheiro é YAML válido? Sem isto, as verificações seguintes estão a
    #    analisar um ficheiro que o GitHub não consegue ler.
    for ficheiro in sorted(WORKFLOWS.glob("*.yml")):
        erro = validar_yaml(ficheiro)
        if erro:
            problemas += 1
            print(f"❌ {ficheiro.name}: YAML inválido — {erro}")
    for ficheiro in sorted(WORKFLOWS.glob("*.yml")):
        blocos = extrair_blocos(ficheiro.read_text())
        for linha, script in blocos:
            total += 1
            with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as f:
                f.write(script)
                caminho = f.name
            resultado = subprocess.run(
                ["bash", "-n", caminho], capture_output=True, text=True
            )
            os.unlink(caminho)
            if resultado.returncode != 0:
                problemas += 1
                erro = (resultado.stderr or "").strip().splitlines()
                detalhe = erro[0].replace(caminho, f"{ficheiro.name}:{linha}") if erro else "?"
                print(f"❌ {ficheiro.name} (bloco na linha {linha}): {detalhe}")

    # Segunda classe de erro, que também já custou runs: `cmd 2>/dev/null`
    # num comando que devolve != 0 mata o passo, porque o Actions corre os
    # blocos com `bash -e`. O `2>/dev/null` esconde a mensagem mas não o
    # código de saída. A cura é `|| true`.
    #
    # Detecta o padrão conservador: `cat`/`head`/`grep` de ficheiro com
    # redireccionamento de stderr para /dev/null, sem `|| true` na linha.
    RISCO = re.compile(
        r"^\s*(cat|head|tail|grep|stat|ls)\s+[^|]*2>\s*/dev/null(?!.*\|\|)"
    )
    for ficheiro in sorted(WORKFLOWS.glob("*.yml")):
        for n, linha in enumerate(ficheiro.read_text().splitlines(), 1):
            if RISCO.match(linha) and ">>" in linha:
                problemas += 1
                print(
                    f"❌ {ficheiro.name}:{n}: `2>/dev/null` esconde a mensagem "
                    f"mas não o código de saída — acrescentar `|| true`"
                )

    print(f"\n{total} blocos em {len(list(WORKFLOWS.glob('*.yml')))} workflows, "
          f"{problemas} problemas")
    return 1 if problemas else 0


if __name__ == "__main__":
    raise SystemExit(main())
