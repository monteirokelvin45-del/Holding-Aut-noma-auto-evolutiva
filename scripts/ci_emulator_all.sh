#!/usr/bin/env bash
# =============================================================================
# As duas passagens do emulador, num sítio só.
#
# Porque existe este ficheiro: a lógica estava dentro do `script:` do
# android-emulator-runner, e o runner falhava com exit 2 antes de correr
# uma linha — sem deixar rasto, porque os logs do job não são acessíveis
# por API. Um script no repositório testa-se com `bash -n`, corre-se
# localmente, e o YAML fica com uma linha.
#
# Uso: bash scripts/ci_emulator_all.sh <apk> <dir_smoke> <dir_botoes> [fase]
#                                        [dir_profundo] [url_backend]
#
# Corre as duas passagens sempre, mesmo que a primeira falhe: interessa o
# retrato completo, não parar no primeiro sintoma. No fim, sai 1 se alguma
# falhou.
# =============================================================================
set -uo pipefail

APK="${1:?falta o caminho do APK}"
DIR_SMOKE="${2:?falta o directório do smoke}"
DIR_BOTOES="${3:?falta o directório dos botões}"
FASE="${4:-descartavel}"
DIR_PROFUNDO="${5:-}"
BASE_BACKEND="${6:-http://127.0.0.1:8000}"
DIR_FUNDO="${7:-}"

AQUI="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

falhou=0
rc_smoke=0
rc_botoes=0

echo "=== emulador: smoke ==="
# `URL_ESPERADA` (do workflow) diz ao smoke contra que servidor a app devia
# falar. Vazio = backend local. Exporta-se explicitamente para o script filho
# poder comparar o endereço guardado pela app com o que se espera.
export URL_ESPERADA="${URL_ESPERADA:-}"
bash "$AQUI/ci_emulator_smoke.sh" "$APK" "$DIR_SMOKE" || rc_smoke=$?
echo "smoke: exit=$rc_smoke"

echo "=== emulador: botões ==="
bash "$AQUI/ci_emulator_buttons.sh" "$DIR_BOTOES" "$FASE" || rc_botoes=$?
echo "botões: exit=$rc_botoes"

# ---------------------------------------------------------------------------
# Terceira passagem: o teste profundo.
#
# Porque é AQUI e não num passo seguinte do YAML: o
# `reactivecircus/android-emulator-runner` desliga o emulador quando este
# bloco `script` acaba. O teste profundo corria num passo posterior — ou
# seja, com o telemóvel virtual já desligado. Resultado: onze falhas a dizer
# «não consegui abrir a aba» durante quatro rondas de CI, quando a causa era
# `adb: no devices/emulators found`.
#
# Eu andei a corrigir `tocar_aba` e o `uiautomator dump` — ambos estavam
# bem. O erro era de sítio: pedir a um emulador desligado que mostre o ecrã.
# ---------------------------------------------------------------------------
rc_profundo=0
if [ -n "$DIR_PROFUNDO" ]; then
  echo "=== emulador: teste profundo ==="
  bash "$AQUI/ci_emulator_deep.sh" "$DIR_PROFUNDO" "$BASE_BACKEND" || rc_profundo=$?
  echo "profundo: exit=$rc_profundo"
fi

# ---------------------------------------------------------------------------
# Quarta passagem: a operação em segundo plano.
#
# As outras três olham para o ecrã aceso. Esta desliga-o — é a única que testa
# a promessa «fica ligada e não morre», e a única que veria um serviço em
# primeiro plano mal declarado (que rebenta no Android 14+, não antes).
# ---------------------------------------------------------------------------
rc_fundo=0
if [ -n "$DIR_FUNDO" ]; then
  echo "=== emulador: segundo plano ==="
  bash "$AQUI/ci_emulator_fundo.sh" "$DIR_FUNDO" || rc_fundo=$?
  echo "fundo: exit=$rc_fundo"
fi

if [ "$rc_smoke" -ne 0 ] || [ "$rc_botoes" -ne 0 ] || [ "$rc_profundo" -ne 0 ]; then
  falhou=1
  echo "::error::emulador falhou (smoke=$rc_smoke botoes=$rc_botoes profundo=$rc_profundo)"
else
  echo "emulador: 0 falhas nas quatro passagens"
fi

exit "$falhou"
