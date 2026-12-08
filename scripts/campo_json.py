"""Lê um campo de um objecto JSON que chega pelo stdin.

Existe para tirar do YAML os `python3 -c '...'` com aspas simples: dentro de um
bloco `run: |` elas fecham a string e invalidam o ficheiro — foi assim que o
workflow 03 deixou de ser YAML válido e o verificador apanhou antes do push.

Uso: echo '{"url":"x"}' | campo_json.py url [valor_por_omissao]
Imprime o valor. Com `--bruto` imprime o JSON tal e qual (para `jq`-like).
"""
import json
import sys


def main() -> int:
    if len(sys.argv) < 2:
        print("uso: campo_json.py <campo> [omissao]", file=sys.stderr)
        return 2
    campo = sys.argv[1]
    omissao = sys.argv[2] if len(sys.argv) > 2 else ""
    try:
        dados = json.load(sys.stdin)
    except Exception:
        print(omissao)
        return 0
    if not isinstance(dados, dict):
        print(omissao)
        return 0
    valor = dados.get(campo, omissao)
    print("" if valor is None else valor)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
