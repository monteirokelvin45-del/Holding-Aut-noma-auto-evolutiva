#!/usr/bin/env bash
# =============================================================================
# Descarrega tudo o que é preciso para entregar, para `entrega/`.
#
# ## Porque é um script
#
# O utilizador só tem telemóvel/Chromebook. Quando o APK ou o servidor mudam,
# alguém tem de ir buscar a versão certa, e «vai ao GitHub e procura o ramo»
# não é uma instrução — é uma caça. Este script faz a caça.
#
# ## Porque por `codeload.github.com` e não pela API
#
# A API devolve ficheiros um a um, com base64 pelo meio, e um APK de 18 MB
# não passa. O `codeload` devolve o ramo inteiro em tar.gz, com um pedido.
#
# Uso:
#   bash scripts/descarregar_entrega.sh
# =============================================================================
set -uo pipefail

REPO_AUTOR="${REPO:-monteirokelvin45-del/Holding-Aut-noma-auto-evolutiva}"
DESTINO="${1:-entrega}"
RAMOS=(apk-artifact apk-verif sonda-ia estado-servidor)

mkdir -p "$DESTINO"

# Uma pasta por ramo. A primeira versão deste script extraía os quatro ramos
# no mesmo sítio (o `--strip-components` só corta a primeira componente do
# caminho, que é o nome do ramo) — e os ficheiros sobrescreviam-se uns aos
# outros sem aviso. Foi apanhado ao correr o script, não ao lê-lo.
for ramo in "${RAMOS[@]}"; do
  printf '%-16s ' "$ramo"
  rm -rf "$DESTINO/$ramo" && mkdir -p "$DESTINO/$ramo"
  if curl -sfL --max-time 300 \
      "https://codeload.github.com/${REPO_AUTOR}/tar.gz/refs/heads/${ramo}" \
      | tar xz -C "$DESTINO/$ramo" --strip-components=1 2>/dev/null; then
    echo ok
  else
    echo "FALHOU (ramo ausente?)"
  fi
done

echo
echo "=== integridade do APK ==="
if [ -f "$DESTINO/apk-artifact/SHA256SUMS" ]; then
  ( cd "$DESTINO/apk-artifact" && sha256sum -c SHA256SUMS )
fi
echo
echo "=== servidor (último publicado, pode estar morto) ==="
cat "$DESTINO/estado-servidor/ligacao.json" 2>/dev/null || echo "sem publicação"
echo
echo "Prazo: comparar 'valido_ate' com a hora actual ($(date -u +%Y-%m-%dT%H:%M:%SZ))."
