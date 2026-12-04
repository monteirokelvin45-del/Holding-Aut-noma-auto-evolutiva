#!/usr/bin/env python3
"""Avisa sobre identificadores Compose usados sem o import correspondente.

Porque existe: não há Android SDK neste ambiente, portanto um import em
falta só se descobre no CI — e cada ronda custa dez minutos. Aconteceu duas
vezes nesta sessão: `EndpointDiscovery` (uma classe nossa) e `sp` (um
modificador de unidades).

O que faz: para um conjunto conhecido de nomes que **exigem** import (os que
vêm de `androidx.compose.ui.unit`, `.text.style`, `.graphics.Color`, etc.),
verifica se o ficheiro os usa e se os importa. Não é um compilador; é uma
rede para os casos que já falharam.

Alguns nomes existem em dois namespaces, com o mesmo nome e tipos diferentes:
`FontWeight` e `Alignment` são `androidx.compose.ui.*` para Compose normal e
`androidx.glance.*` para widgets. Aceitar as duas grafias é o mínimo — a
primeira versão recusou `widgeta/WidgetDaHolding.kt` por «FontWeight sem
import» quando o import lá estava, só que da outra casa. Uma ferramenta que dá
um falso positivo obriga a ignorá-la, e uma ferramenta ignorada não protege
nada.

Uso:
    python3 scripts/verificar_imports_kotlin.py android_apk/app/src/main/java
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

# nome usado -> fragmento que o import tem de conter (ou lista de fragmentos,
# qualquer um serve — ver a nota sobre Glance no topo).
EXIGEM_IMPORT: dict[str, object] = {
    "sp": "androidx.compose.ui.unit.sp",
    "dp": "androidx.compose.ui.unit.dp",
    "TextOverflow": "androidx.compose.ui.text.style.TextOverflow",
    "TextAlign": "androidx.compose.ui.text.style.TextAlign",
    "FontWeight": (
        "androidx.compose.ui.text.font.FontWeight",
        "androidx.glance.text.FontWeight",
    ),
    "FontStyle": "androidx.compose.ui.text.font.FontStyle",
    "Color": "androidx.compose.ui.graphics.Color",
    "Brush": "androidx.compose.ui.graphics.Brush",
    "Alignment": (
        "androidx.compose.ui.Alignment",
        "androidx.glance.layout.Alignment",
    ),
    "Modifier": "androidx.compose.ui.Modifier",
    "RoundedCornerShape": "androidx.compose.foundation.shape.RoundedCornerShape",
    "CircleShape": "androidx.compose.foundation.shape.CircleShape",
    "rememberScrollState": "androidx.compose.foundation.rememberScrollState",
    "verticalScroll": "androidx.compose.foundation.verticalScroll",
    "rememberSaveable": "androidx.compose.runtime.saveable.rememberSaveable",
    "mutableStateOf": "androidx.compose.runtime.mutableStateOf",
    "LaunchedEffect": "androidx.compose.runtime.LaunchedEffect",
    "Icons": "androidx.compose.material.icons.Icons",
}

# Ficheiros que declaram o próprio `Modifier`/`Color` (raro, mas evita ruído).
IGNORAR_ARQUIVOS = {"theme"}


def verificar(caminho: Path) -> list[str]:
    texto = caminho.read_text(encoding="utf-8", errors="ignore")
    imports = "\n".join(
        linha for linha in texto.splitlines() if linha.startswith("import ")
    )
    problemas: list[str] = []
    for nome, alvo in EXIGEM_IMPORT.items():
        alvos = (alvo,) if isinstance(alvo, str) else tuple(alvo)  # type: ignore[arg-type]
        # Usado como identificador (não como parte de outra palavra)?
        usado = re.search(rf"(?<![\w.]){re.escape(nome)}\b", texto)
        if not usado:
            continue
        if any(a in imports for a in alvos):
            continue
        # Pode estar declarado localmente (ex.: `val dp = ...`); raro, mas
        # um falso positivo aqui custa menos do que um import em falta no CI.
        esperado = " ou ".join(f"`import {a}`" for a in alvos)
        problemas.append(f"{caminho}: «{nome}» usado sem {esperado}")
    return problemas


def main() -> int:
    raiz = Path(sys.argv[1] if len(sys.argv) > 1 else "android_apk/app/src/main/java")
    if not raiz.exists():
        print(f"não encontrei {raiz}", file=sys.stderr)
        return 2
    problemas: list[str] = []
    ficheiros = 0
    for ficha in raiz.rglob("*.kt"):
        if any(p in str(ficha).lower() for p in IGNORAR_ARQUIVOS):
            continue
        ficheiros += 1
        problemas.extend(verificar(ficha))
    for p in problemas:
        print(p)
    print(f"\n{ficheiros} ficheiros verificados, {len(problemas)} problemas")
    return 1 if problemas else 0


if __name__ == "__main__":
    raise SystemExit(main())
