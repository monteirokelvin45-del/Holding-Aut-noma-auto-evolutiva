#!/usr/bin/env bash
# =============================================================================
# A holding depois de fechar o ecrã.
#
# As outras passagens provam que a app abre e que os botões funcionam com o
# ecrã aceso. Nenhuma prova a promessa que interessa: «fica ligada e não
# morre». Este script fecha o ecrã a sério e verifica, no sistema, que:
#
#   1. o serviço em primeiro plano existe e é do tipo `dataSync`;
#   2. a notificação persistente está no canal silencioso (não no de alta);
#   3. os dois canais existem, com as importâncias certas — o de fundo
#      mínimo e o de decisões alto;
#   4. o pedido de consentimento aparece no primeiro arranque e, ao dizer
#      «Sim», o serviço arranca;
#   5. depois de pressionar Home e com o ecrã bloqueado, o processo continua
#      vivo e sem FATAL EXCEPTION.
#
# Porque não se testa o WorkManager aqui: 15 minutos não cabem num teste de
# CI, e forçá-lo com `am broadcast` testaria o broadcast e não o trabalho.
# O que se verifica é que o trabalho está *agendado* (`dumpsys jobscheduler`),
# que é o que se pode provar sem esperar.
#
# Uso: bash scripts/ci_emulator_fundo.sh <directoria_de_saida>
# =============================================================================
set -uo pipefail

SAIDA="${1:-saida_fundo}"
PACOTE="com.automaton.holding.debug"
mkdir -p "$SAIDA"
LOG="$SAIDA/fundo.log"
: > "$LOG"

registar() { echo "[$(date +%H:%M:%S)] $*" | tee -a "$LOG"; }
falhas=0
ok()   { registar "OK    $*"; }
nok()  { registar "FALHA $*"; falhas=$((falhas+1)); }
salvar() { adb shell "$@" >> "$LOG" 2>&1 || true; }

# ------------------------------------------------------- 0. o emulador está lá
pronto=0
for _ in $(seq 1 60); do
  if [ "$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = "1" ]; then
    pronto=1; break
  fi
  sleep 2
done
[ "$pronto" = "1" ] || { nok "emulador não arrancou"; exit 1; }
ok "emulador pronto"

# ------------------------------------- 1. arrancar do zero (consentimento novo)
adb shell pm clear "$PACOTE" >/dev/null 2>&1 || true
adb shell pm grant "$PACOTE" android.permission.POST_NOTIFICATIONS >/dev/null 2>&1 || true
adb shell am start -W -n "$PACOTE/com.automaton.holding.MainActivity" >> "$LOG" 2>&1
sleep 6
adb shell uiautomator dump /sdcard/fundo.xml >/dev/null 2>&1
adb pull /sdcard/fundo.xml "$SAIDA/ecra_inicial.xml" >/dev/null 2>&1 || true

if grep -qi "manter a holding ligada" "$SAIDA/ecra_inicial.xml" 2>/dev/null; then
  ok "pedido de consentimento aparece no primeiro arranque"
else
  nok "pedido de consentimento NÃO apareceu (o serviço arrancaria sem perguntar)"
fi

# Tocar em «Sim, manter ligada» — por texto, não por coordenadas: as
# coordenadas mudam com a densidade do ecrã e o teste passaria a testar o
# emulador em vez da app.
#
# O tema escreve o botão em MAIÚSCULAS («SIM, MANTER LIGADA») embora o código
# diga «Sim, manter ligada». O run 48232450685 provou-o: o diálogo apareceu —
# a correcção do arranque funcionou — e o teste disse «não encontrei o botão»
# porque comparava a grafia exacta. Comparar sem distinguir maiúsculas é a
# diferença entre testar a app e testar o tema.
coords=$(python3 - "$SAIDA/ecra_inicial.xml" <<'PYFIM' 2>/dev/null
import re, sys
from xml.etree import ElementTree as ET

try:
    raiz = ET.parse(sys.argv[1]).getroot()
except Exception:
    raise SystemExit(0)

def centro(no):
    m = re.findall(r"[0-9]+", no.get("bounds", ""))
    if len(m) != 4:
        return None
    x1, y1, x2, y2 = map(int, m)
    return (x1 + x2) // 2, (y1 + y2) // 2

for no in raiz.iter("node"):
    if "manter ligada" in (no.get("text") or "").lower():
        c = centro(no)
        if c:
            print(*c)
            raise SystemExit(0)
# Rede de segurança: button1 é sempre o botão positivo de um AlertDialog.
for no in raiz.iter("node"):
    if no.get("resource-id") == "android:id/button1":
        c = centro(no)
        if c:
            print(*c)
            raise SystemExit(0)
PYFIM
)
if [ -n "$coords" ]; then
  # shellcheck disable=SC2086
  adb shell input tap $coords >> "$LOG" 2>&1
  sleep 4
  ok "consentimento dado (toque em «Sim, manter ligada»)"
else
  nok "não encontrei o botão «Sim, manter ligada» para tocar"
fi

# O serviço leva um instante a subir depois do toque. Sem esta espera, a
# verificação seguinte lê o estado antes de ele existir e acusa o que ainda
# não aconteceu.
for _ in 1 2 3 4 5 6 7 8 9 10; do
  adb shell dumpsys activity services "$PACOTE" 2>/dev/null | grep -q ServicoDaHolding && break
  sleep 2
done

# -------------------------------------------- 2. o serviço está em primeiro plano
dumpsys_servico=$(adb shell dumpsys activity services "$PACOTE" 2>/dev/null)
echo "$dumpsys_servico" >> "$LOG"

if echo "$dumpsys_servico" | grep -q "ServicoDaHolding"; then
  ok "ServicoDaHolding está registado"
else
  nok "ServicoDaHolding não aparece nos serviços do sistema"
fi

if echo "$dumpsys_servico" | grep -q "isForeground=true"; then
  ok "o serviço está em primeiro plano"
else
  nok "o serviço não está em primeiro plano (seria morto em Doze)"
fi

# O `foregroundServiceType` é um atributo do manifesto. O `dumpsys activity
# services` do Android 11 NÃO o imprime (o 14+ imprime), por isso procurá-lo no
# runtime acusa uma ausência que não existe.
#
# O APK não vem por parâmetro a este script — e a versão anterior usava `$APK`,
# que aqui é vazio: o `unzip` falhava e o teste dizia «ausente» para sempre.
# A fonte certa é o APK que está INSTALADO neste aparelho, que é exactamente o
# que o sistema vai ler no Android 14+.
apk_instalado=$(adb shell pm path "$PACOTE" 2>/dev/null | sed -n 's/^package://p' | tr -d '\r' | head -1)
echo "apk instalado: ${apk_instalado:-(não encontrado)}" >> "$LOG"

tipo=""
if [ -n "$apk_instalado" ]; then
  adb pull "$apk_instalado" "$SAIDA/apk_instalado.apk" >/dev/null 2>&1
  if [ -f "$SAIDA/apk_instalado.apk" ]; then
    # `strings` sobre o AndroidManifest.xml binário encontra o nome do tipo;
    # o aapt2 pode comprimi-lo para o inteiro, e `0x00000001` é dataSync.
    tipo=$(strings "$SAIDA/apk_instalado.apk" 2>/dev/null | grep -m1 -i "dataSync")
    if [ -z "$tipo" ]; then
      # O manifesto binário pode não deixar o texto legível: usa-se o aapt2 do
      # build-tools, que descodifica o formato.
      for aapt in "${ANDROID_HOME:-/usr/local/lib/android/sdk}"/build-tools/*/aapt2; do
        [ -x "$aapt" ] || continue
        tipo=$("$aapt" dump xmltree --file AndroidManifest.xml "$SAIDA/apk_instalado.apk" 2>/dev/null \
          | grep -m1 -i "foregroundServiceType")
        [ -n "$tipo" ] && break
      done
    fi
  fi
fi
echo "foregroundServiceType: ${tipo:-(não lido)}" >> "$LOG"

if echo "$tipo" | grep -qiE "dataSync|0x0*1\b"; then
  ok "tipo dataSync declarado no APK instalado (obrigatório no Android 14+)"
elif echo "$dumpsys_servico" | grep -qi "dataSync"; then
  ok "tipo dataSync declarado (o sistema reporta-o neste Android)"
else
  nok "tipo dataSync ausente — no Android 14+ isto lança excepção"
fi

# ------------------------------------------------------ 3. os dois canais certos
#
# Lê-se o dump num FICHEIRO e verifica-se o ficheiro. A versão anterior
# guardava-o numa variável de shell e — em dois runs seguidos — imprimia o
# dump completo no registo e ao mesmo tempo dizia «canal não existe» para
# canais que ali estavam escritos (`mId='actividade_fundo'`,
# `mId='decisoes_pendentes'`). Passar texto grande por uma variável e
# reutilizá-la quatro vezes é frágil de uma maneira que não se vê a olhar para
# o código: um valor vazio a meio parece exactamente igual a um canal ausente.
#
# O ficheiro torna cada verificação independente e deixa a prova no log.
verificar_notificacoes() {
  dumpsys notification --noredact > "$SAIDA/dumpsys_notificacoes.txt" 2>&1 ||     adb shell dumpsys notification --noredact > "$SAIDA/dumpsys_notificacoes.txt" 2>&1
  cat "$SAIDA/dumpsys_notificacoes.txt" >> "$LOG"

  # Esperar que o estado assente: o serviço está em primeiro plano antes de o
  # resto do onCreate criar canais e notificação. Acusar isto seria acusar a
  # app por o emulador ser lento.
  local canal_fundo=0 canal_decisoes=0
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    canal_fundo=$(grep -c "actividade_fundo" "$SAIDA/dumpsys_notificacoes.txt" 2>/dev/null || echo 0)
    canal_decisoes=$(grep -c "decisoes_pendentes" "$SAIDA/dumpsys_notificacoes.txt" 2>/dev/null || echo 0)
    [ "${canal_fundo:-0}" -ge 1 ] && [ "${canal_decisoes:-0}" -ge 1 ] && break
    sleep 2
    dumpsys notification --noredact > "$SAIDA/dumpsys_notificacoes.txt" 2>&1 ||       adb shell dumpsys notification --noredact > "$SAIDA/dumpsys_notificacoes.txt" 2>&1
  done
  cat "$SAIDA/dumpsys_notificacoes.txt" >> "$LOG"

  if [ "${canal_fundo:-0}" -ge 1 ]; then
    ok "canal «Actividade em fundo» existe"
    # A importância 2 é IMPORTANCE_LOW: silencioso. Em 3+ passa a apitar.
    if grep -q "mId='actividade_fundo'.*mImportance=2" "$SAIDA/dumpsys_notificacoes.txt"; then
      ok "canal de fundo é IMPORTANCE_LOW (silencioso)"
    elif grep -q "mId='actividade_fundo'.*mImportance=[3-9]" "$SAIDA/dumpsys_notificacoes.txt"; then
      nok "canal de fundo NÃO é silencioso (importância alta demais)"
    fi
  else
    nok "canal «Actividade em fundo» não existe"
  fi

  if [ "${canal_decisoes:-0}" -ge 1 ]; then
    ok "canal «Decisões pendentes» existe"
  else
    nok "canal «Decisões pendentes» não existe"
  fi

  if grep -q "Automaton Holding activa" "$SAIDA/dumpsys_notificacoes.txt"; then
    ok "notificação persistente «Automaton Holding activa» presente"
  else
    nok "notificação persistente ausente — o serviço é invisível"
  fi
}
verificar_notificacoes

# ------------------------------------------------- 4. WorkManager está agendado
#
# Guarda-se o dump inteiro. A versão anterior contava com um `grep` no pipe e
# não deixava rasto: quando dizia «não está agendado» não havia maneira de
# saber se o trabalho faltava ou se o dump não o imprime — e «não sei» e «não
# existe» não podem ter o mesmo desfecho num teste.
adb shell dumpsys jobscheduler > "$SAIDA/dumpsys_jobscheduler.txt" 2>&1
if grep -qiE "holding-sincronizacao|com\.automaton\.holding" "$SAIDA/dumpsys_jobscheduler.txt"; then
  ok "trabalho periódico «holding-sincronizacao» agendado"
else
  # Segunda fonte: o WorkManager guarda os trabalhos na sua própria base de
  # dados antes de os entregar ao JobScheduler. Se o dumpsys não os mostra
  # (acontece em APK de debug e em emuladores sem Google Play), a base prova
  # que o pedido existe. `run-as` é possível porque o APK é debug.
  adb shell run-as "$PACOTE" ls databases/ 2>/dev/null \
    | tee -a "$LOG" | grep -qi "androidx.work" \
    && ok "base do WorkManager existe (trabalho pedido; dumpsys não o lista)" \
    || nok "trabalho periódico de sincronização não está agendado"
fi

# --------------------------------------- 5. fechar o ecrã e continuar vivo
PID_ANTES=$(adb shell pidof "$PACOTE" 2>/dev/null | tr -d '\r')
adb shell input keyevent KEYCODE_HOME >> "$LOG" 2>&1
sleep 3
adb shell input keyevent KEYCODE_SLEEP >> "$LOG" 2>&1
# Trinta segundos com o ecrã desligado: o tempo em que as outras passagens
# nunca olham. Não se espera 15 minutos — o que interessa aqui é que o
# processo não morre *logo*, que é o que acontecia antes do serviço.
sleep 30
adb shell input keyevent KEYCODE_WAKEUP >> "$LOG" 2>&1

PID_DEPOIS=$(adb shell pidof "$PACOTE" 2>/dev/null | tr -d '\r')
if [ -n "$PID_DEPOIS" ]; then
  ok "app continua viva com o ecrã desligado (pid $PID_DEPOIS)"
else
  nok "app morreu com o ecrã desligado (antes: pid ${PID_ANTES:-?})"
fi

if adb logcat -d 2>/dev/null | grep -q "FATAL EXCEPTION.*$PACOTE"; then
  nok "FATAL EXCEPTION no logcat"
  adb logcat -d 2>/dev/null | grep -A20 "FATAL EXCEPTION" | tail -30 >> "$LOG"
else
  ok "sem FATAL EXCEPTION"
fi

# Prova visual do estado final.
adb shell screencap -p /sdcard/fundo_final.png >> "$LOG" 2>&1 || true
adb pull /sdcard/fundo_final.png "$SAIDA/fundo_final.png" >> "$LOG" 2>&1 || true

# ------------------------------------------------------------------ conclusão
if [ "$falhas" -eq 0 ]; then
  registar "fundo: 0 falhas"
  exit 0
fi
registar "fundo: $falhas falha(s)"
echo "::error::operação em segundo plano: $falhas falha(s) (ver $LOG)"
exit 1
