#!/usr/bin/env python3
"""Gera o SEO técnico do site do GitHub Pages a partir do que já está em docs/.

Uso:
    python3 scripts/gerar_seo_site.py                    # docs/ com a base do settings
    python3 scripts/gerar_seo_site.py --base https://x/  # base explícita
    python3 scripts/gerar_seo_site.py --verificar        # não escreve, só diz o que falta

Porque existe: o `docs/` deste repositório é servido pelo GitHub Pages, mas até
agora não tinha `sitemap.xml` nem `robots.txt`. Um site sem sitemap é um site
que o Google descobre por sorte.

Sai com código 1 quando há avisos que impedem o SEO de estar certo (base por
omissão, nenhuma página). Um job de CI que diz «success» com o sitemap a
apontar para o site de outra pessoa é o mesmo erro do worker de vídeo que dizia
success com zero vídeos.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from backend.squads.seo_estatico import (  # noqa: E402
    BASE_POR_OMISSAO,
    gerar_site_completo,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SEO técnico para o GitHub Pages")
    parser.add_argument("--docs", default=str(RAIZ / "docs"), help="directório servido pelo Pages")
    parser.add_argument(
        "--base",
        default="",
        help="URL base do site (por omissão: settings.github_pages_base_url)",
    )
    parser.add_argument("--verificar", action="store_true", help="não escreve nada; só relata")
    args = parser.parse_args(argv)

    base = args.base.strip()
    if not base:
        from backend.config.settings import settings

        base = settings.github_pages_base_url

    docs = Path(args.docs)

    if args.verificar:
        # Verificação sem escrever: diz o que falta e sai com 1 se a base for a
        # por omissão. É este modo que o job de CI usa no branch de trabalho,
        # para não commitar HTML gerado a cada run.
        faltam = []
        if base.rstrip("/") == BASE_POR_OMISSAO:
            faltam.append(
                "GITHUB_PAGES_BASE_URL é o valor por omissão "
                f"({BASE_POR_OMISSAO}) e não o endereço deste repositório"
            )
        for nome in ("sitemap.xml", "robots.txt", ".nojekyll"):
            if not (docs / nome).is_file():
                faltam.append(f"docs/{nome} não existe")
        if faltam:
            for f in faltam:
                print(f"✗ {f}")
            return 1
        print(f"✓ SEO do site em ordem (base {base})")
        return 0

    relatorio = gerar_site_completo(docs, base)
    print(json.dumps(relatorio.to_dict(), ensure_ascii=False, indent=2))

    if not relatorio.ok:
        print("✗ nenhuma página encontrada — sitemap só com a raiz", file=sys.stderr)
        return 1
    if any("valor por omissão" in a for a in relatorio.avisos):
        print(
            "✗ a base do Pages é o valor por omissão; o sitemap aponta para "
            "outro site. Definir GITHUB_PAGES_BASE_URL.",
            file=sys.stderr,
        )
        return 1
    print(f"✓ {len(relatorio.paginas)} páginas, {relatorio.corrigidos} canónicos corrigidos")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
