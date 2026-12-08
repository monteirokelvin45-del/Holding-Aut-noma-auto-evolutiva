"""Imprime a idade (em segundos) do campo `idade_segundos` do JSON do stdin.

Faz parte do passo de descoberta do workflow 03. Existe como script porque
dentro de um `run: |` cada `python3 -c '...'` com aspas simples parte o YAML, e
porque a comparação numérica em bash (`[ "$X" -lt 60 ]`) rebenta com o valor
vazio ou com notação científica — que é o que `round(x, 1)` produz em alguns
casos.

Saída: um inteiro. `-1` quando não há o campo (nunca esperar por uma publicação
de idade desconhecida).
"""
import json
import sys


def main() -> int:
    try:
        dados = json.load(sys.stdin)
        valor = int(float(dados.get("idade_segundos", -1)))
    except Exception:
        valor = -1
    print(valor)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
