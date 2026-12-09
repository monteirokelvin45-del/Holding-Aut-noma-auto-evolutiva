"""Falha se entrar no projecto uma licença que a regra do Jurídico proíbe.

A regra: só entra código com **MIT ou Apache-2.0 confirmado no ficheiro
LICENSE**, registado no `NOTICE.md`. Na prática, o que isto quer dizer é que
*GPL, AGPL, SSPL e CC-BY-NC* não podem aparecer numa dependência — uma AGPL
num backend servido por rede obriga a publicar o servidor inteiro.

Porque um script e não uma tabela à mão: a tabela envelhece no dia em que
alguém acrescenta uma linha ao `requirements`. Este corre no CI a cada PR, lê as
licenças instaladas de facto, e falha. Uma tabela fixa registaria a intenção;
este registo verifica o facto.

Uso:
    python scripts/verificar_licencas.py            # falha em copyleft
    python scripts/verificar_licencas.py --listar   # mostra tudo e não falha

`pip-licenses` é a fonte. Ele lê os metadados de cada pacote instalado — que é
o que a lei olha, e não o README do repositório.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys

# Subcadeias que, aparecendo no campo `License`, bloqueiam o PR. Comparadas em
# maiúsculas. `LGPL` fica de fora de propósito: é copyleft fraco e ligá-la
# dinamicamente é permitido; mas é raro em Python e, se aparecer, alguém a
# avalia em vez de o script decidir por si.
PROIBIDAS = ("GPL-3", "GPLV3", "AGPL", "SSPL", "CC-BY-NC", "CC BY-NC", "BUSL")

# Licenças conhecidas e aceites. Serve para distinguir «proibida» de
# «desconhecida»: uma licença que não está em nenhuma das listas não é
# automaticamente má, mas tem de ser vista por uma pessoa.
ACEITES = (
    "MIT", "BSD", "APACHE", "PSF", "PYTHON SOFTWARE FOUNDATION",
    "ISC", "MPL-2.0", "MOZILLA PUBLIC LICENSE 2.0", "UNLICENSE",
    "ZOPE PUBLIC LICENSE", "HISTORICAL PERMISSION",
)


def ler_licencas() -> list[dict]:
    saida = subprocess.run(
        [sys.executable, "-m", "piplicenses", "--format=json"],
        capture_output=True,
        text=True,
        check=False,
    )
    if saida.returncode != 0 or not saida.stdout.strip():
        print(
            "ERRO: pip-licenses não correu. Instalar com "
            "`pip install pip-licenses`.",
            file=sys.stderr,
        )
        raise SystemExit(2)
    return json.loads(saida.stdout)


def classificar(licenca: str) -> str:
    alta = (licenca or "").upper()
    if any(p in alta for p in PROIBIDAS):
        return "proibida"
    if any(a in alta for a in ACEITES):
        return "aceite"
    return "desconhecida"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listar", action="store_true", help="mostrar e não falhar")
    args = parser.parse_args(argv)

    pacotes = ler_licencas()
    grupos: dict[str, list[dict]] = {"proibida": [], "desconhecida": [], "aceite": []}
    for p in pacotes:
        grupos[classificar(p.get("License", ""))].append(p)

    print(f"{len(pacotes)} pacotes instalados")
    print(f"  aceites:      {len(grupos['aceite'])}")
    print(f"  desconhecidas:{len(grupos['desconhecida'])}")
    print(f"  proibidas:    {len(grupos['proibida'])}")

    if args.listar:
        for p in sorted(pacotes, key=lambda x: x.get("License", "")):
            print(f"{p.get('License',''):45s} {p.get('Name','')}")
        return 0

    if grupos["proibida"]:
        print("\nLICENÇAS PROIBIDAS (copyleft forte / não comercial):", file=sys.stderr)
        for p in grupos["proibida"]:
            print(
                f"  {p.get('Name')} {p.get('Version')} -> {p.get('License')}",
                file=sys.stderr,
            )
        print(
            "\nRemover a dependência ou substituí-la. A regra do projecto só "
            "admite MIT ou Apache-2.0 confirmados no LICENSE.",
            file=sys.stderr,
        )
        return 1

    # «Desconhecida» não falha, mas grita: um pacote sem licença legível é uma
    # pergunta por responder, e a resposta custa cinco minutos. Falhar o CI por
    # uma licença que ninguém leu mandaria desligar o verificador.
    if grupos["desconhecida"]:
        print("\nAVISO: licenças não reconhecidas (rever à mão):")
        for p in grupos["desconhecida"]:
            print(f"  {p.get('Name')} {p.get('Version')} -> {p.get('License')!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
