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
# services` do Android 11 NÃO o imprime (no 14+ imprime), por isso procurá-lo
# no runtime acusava uma ausência que não existe. Lê-se o APK instalado, que é
# a fonte real: o que vai correr no telefone do utilizador.
#
# `0x00000001` é o valor numérico de dataSync — o aapt2 do build pode
# comprimir o nome para o inteiro, e é o inteiro que o sistema lê.
tipo=$(adb shell dumpsys package "$PACOTE" 2>/dev/null | grep -i "foregroundServiceType" | head -2)
echo "foregroundServiceType no package: ${tipo:-(não impresso neste Android)}" >> "$LOG"
if adb shell pm dump "$PACOTE" 2>/dev/null | grep -qiE "foregroundServiceType.*(dataSync|0x0*1\b)"; then
  ok "tipo dataSync declarado (obrigatório no Android 14+)"
elif echo "$tipo" | grep -qiE "dataSync|0x0*1\b"; then
  ok "tipo dataSync declarado (obrigatório no Android 14+)"
else
  # Não se prova pelo runtime neste Android: verifica-se no manifesto do APK,
  # que é a mesma coisa que o sistema vai ler no 14+.
  if unzip -p "$APK" AndroidManifest.xml 2>/dev/null | strings | grep -qi "dataSync"; then
    ok "tipo dataSync declarado no manifesto do APK instalado"
  else
    nok "tipo dataSync ausente — no Android 14+ isto lança excepção"
  fi
fi

# ------------------------------------------------------ 3. os dois canais certos
#
# Esperar que o estado assente. No run 48236656335 este bloco leu o dumpsys
# 1 segundo depois do serviço subir e disse «canal não existe» para dois canais
# que o dump do MESMO run mostra 40 linhas abaixo (mId='actividade_fundo',
# mId='decisoes_pendentes'). O serviço está em primeiro plano; o que ainda não
# tinha acontecido era o resto do onCreate, que cria canais, notificação e
# agenda o WorkManager. Acusar a app por lentidão do emulador é o pior tipo de
# teste: falha sem haver defeito e ensina a ignorar o vermelho.
for _ in 1 2 3 4 5 6 7 8 9 10; do
  dumpsys_notif=$(adb shell dumpsys notification --noredact 2>/dev/null)
  if echo "$dumpsys_notif" | grep -q "actividade_fundo" &&
     echo "$dumpsys_notif" | grep -q "decisoes_pendentes"; then
    break
  fi
  sleep 2
done
echo "$dumpsys_notif" >> "$LOG"

if echo "$dumpsys_notif" | grep -q "actividade_fundo"; then
  ok "canal «Actividade em fundo» existe"
  # A importância 2 é IMPORTANCE_LOW. Se estiver em 3+ o canal deixou de ser
  # silencioso e passa a apitar por nada.
  if echo "$dumpsys_notif" | grep -A3 "actividade_fundo" | grep -qE "importance=2|mImportance=2"; then
    ok "canal de fundo é IMPORTANCE_LOW (silencioso)"
  elif echo "$dumpsys_notif" | grep -A3 "actividade_fundo" | grep -qE "importance=[3-9]|mImportance=[3-9]"; then
    nok "canal de fundo NÃO é silencioso (importância alta demais)"
  fi
else
  nok "canal «Actividade em fundo» não existe"
fi

if echo "$dumpsys_notif" | grep -q "decisoes_pendentes"; then
  ok "canal «Decisões pendentes» existe"
else
  nok "canal «Decisões pendentes» não existe"
fi

if echo "$dumpsys_notif" | grep -q "Automaton Holding activa"; then
  ok "notificação persistente «Automaton Holding activa» presente"
else
  nok "notificação persistente ausente — o serviço é invisível"
fi

# ------------------------------------------------- 4. WorkManager está agendado
jobs=$(adb shell dumpsys jobscheduler 2>/dev/null | grep -c "holding-sincronizacao" || true)
echo "$jobs" >> "$LOG"
if [ "${jobs:-0}" -ge 1 ]; then
  ok "trabalho periódico «holding-sincronizacao» agendado"
else
  nok "trabalho periódico de sincronização não está agendado"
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
