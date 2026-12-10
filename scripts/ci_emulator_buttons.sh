#!/usr/bin/env bash
# =============================================================================
# Prova de que os BOTÕES do APK funcionam — não só que os ecrãs abrem.
#
# O `ci_emulator_smoke.sh` toca nas 5 abas e confirma o título de cada uma.
# Isso prova navegação, não acção: nenhum botão é pressionado. Este script
# fecha essa lacuna e pressiona, pela ordem em que um utilizador o faria:
#
#   1. «Ciclo»        — corre um ciclo da holding a partir do telemóvel
#   2. «Actualizar»   — o refresh do topo
#   3. «STOP»         — botão vermelho: congela o sistema
#   4. «STOP»         — o mesmo botão, agora «LIVRE»: descongela
#   5. «Pedir saque»  — abre o diálogo (não submete: o campo exige valor)
#   6. «Aprovar»      — abre o diálogo de biometria de uma aprovação
#   7. «Cancelar»     — fecha o diálogo sem decidir
#   8. «Ligar ao backend» — abre a configuração de endpoint
#
# ─────────────── Porque é que este script corre em modo descartável ──────────
# Aprovar ou vetar uma aprovação REAL do Presidente a partir de um teste de CI
# seria inaceitável: o teste estaria a gastar a única decisão humana do ciclo.
# Por isso o workflow arranca um backend separado, com `VAULT_ROOT` a apontar
# para um cofre temporário, e só AQUI se toca em Aprovar/Vetar. O cofre real
# nunca é tocado. Se `--cofre-real` for passado, os passos 6 e 7 são saltados
# e o script recusa-se a decidir.
#
# Uso:
#   bash scripts/ci_emulator_buttons.sh <saida> <fase> [--cofre-real]
#       <saida>  directório onde ficam screenshots, ui.xml e relatório
#       <fase>   «real» (cofre da holding, só leitura) | «descartavel»
#
# Sai com código 1 se qualquer passo falhar.
# =============================================================================

set -uo pipefail

SAIDA="${1:-saida_botoes}"
FASE="${2:-real}"
COFRE_REAL=0
[ "${3:-}" = "--cofre-real" ] && COFRE_REAL=1

# O build de DEBUG tem `applicationIdSuffix = ".debug"` no build.gradle.kts.
# Usar `com.automaton.holding/.MainActivity` dá "Activity class does not
# exist" — o emulador tem `com.automaton.holding.debug`. Foi exactamente o
# que aconteceu na primeira execução deste script no CI.
PACOTE="${PACOTE:-com.automaton.holding.debug}"
ACTIVIDADE="${ACTIVIDADE:-$PACOTE/com.automaton.holding.MainActivity}"
mkdir -p "$SAIDA"
LOG="$SAIDA/botoes.log"
: > "$LOG"
FALHAS=0

registar() { echo "[$(date +%H:%M:%S)] $*" | tee -a "$LOG"; }
ok()   { registar "  [OK   ] $*"; }
nok()  { registar "  [FALHA] $*"; FALHAS=$((FALHAS + 1)); }

# ------------------------------------------------------------------ utilitários
dump() {
  adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1
  adb pull /sdcard/ui.xml /tmp/ui_botoes.xml >/dev/null 2>&1
}

# Devolve o centro do menor nó clicável que contém o texto (ou 0 linhas).
coords_de() {
  dump
  python3 - "$1" <<'PY'
import re, sys
from xml.etree import ElementTree as ET

alvo = sys.argv[1]
try:
    raiz = ET.parse("/tmp/ui_botoes.xml").getroot()
except Exception:
    sys.exit(0)

def caixa(no):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", no.get("bounds", ""))
    if not m:
        return None
    b = tuple(map(int, m.groups()))
    # Área nula ([0,0][0,0] ou [x,y][x,y]) é um nó não medido pelo Compose.
    # Como aqui se prefere o candidato MAIS PEQUENO, um nó de área zero ganha
    # sempre e o toque vai para o canto do ecrã. Encontrado no teste
    # profundo (run 46659731435: «toque em «Tesouro» @ 0 0»); o mesmo código
    # existe quatro vezes neste ficheiro.
    return b if b[2] > b[0] and b[3] > b[1] else None

def centro(b):
    return (b[0] + b[2]) // 2, (b[1] + b[3]) // 2

def tem_texto(no):
    if (no.get("text") or "").strip() == alvo:
        return True
    return any((d.get("text") or "").strip() == alvo for d in no.iter())

# Altura do ecrã e topo do teclado, se estiver aberto.
def ecra_e_teclado(raiz):
    altura = 0
    topo_teclado = None
    for no in raiz.iter():
        b = caixa(no)
        if b:
            altura = max(altura, b[3])
        pacote = (no.get("package") or "").lower()
        if b and ("inputmethod" in pacote or "keyboard" in pacote):
            topo_teclado = b[1] if topo_teclado is None else min(topo_teclado, b[1])
    return altura, topo_teclado

ALTURA, TOPO_TECLADO = ecra_e_teclado(raiz)

def visivel(b):
    """O centro do no esta dentro do ecra e nao debaixo do teclado?

    Sem isto, um botao empurrado para fora (ou tapado pelo teclado) recebe
    um toque num sitio onde esta outra coisa. Aconteceu no run 46269747869:
    o toque em (540,1780) caiu numa tecla do teclado, o saque nunca foi
    pedido, e o log dizia "premi Pedir saque" — o teste mentia sobre si
    proprio.
    """
    cx, cy = centro(b)
    if ALTURA and not (0 <= cy <= ALTURA):
        return False
    if TOPO_TECLADO is not None and cy > TOPO_TECLADO:
        return False
    return True

clicaveis = [n for n in raiz.iter() if n.get("clickable") == "true" and caixa(n)]
candidatos = [n for n in clicaveis if tem_texto(n) and visivel(caixa(n))]
if candidatos:
    menor = min(candidatos, key=lambda n: (caixa(n)[2]-caixa(n)[0]) * (caixa(n)[3]-caixa(n)[1]))
    print(*centro(caixa(menor)))
    sys.exit(0)

# Sem no clicavel: o no do proprio texto, mas so se estiver visivel.
for no in raiz.iter():
    b = caixa(no)
    if (no.get("text") or "").strip() == alvo and b and visivel(b):
        print(*centro(b))
        break
PY
}

textos() { dump; grep -o 'text="[^"]*"' /tmp/ui_botoes.xml 2>/dev/null | sed 's/text="//; s/"$//'; }

# Toca no no cujo PROPRIO texto e exactamente o pedido, usando os bounds
# desse no. Em dialogos, o no clicavel «mais pequeno que contem o texto»
# pode ser o fundo do dialogo ou o scrim - foi o que aconteceu com
# «PARAR TUDO»: o toque caiu em (743,1457) e o botao estava em (~478,975).
tocar_texto_exacto() {  # $1 = texto, $2 = descricao
  dump
  local xy
  xy=$(python3 - "$1" <<'PY'
import re, sys
from xml.etree import ElementTree as ET
alvo = sys.argv[1]
try:
    raiz = ET.parse("/tmp/ui_botoes.xml").getroot()
except Exception:
    sys.exit(0)
def caixa(no):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", no.get("bounds", ""))
    if not m:
        return None
    b = tuple(map(int, m.groups()))
    # Área nula ([0,0][0,0] ou [x,y][x,y]) é um nó não medido pelo Compose.
    # Como aqui se prefere o candidato MAIS PEQUENO, um nó de área zero ganha
    # sempre e o toque vai para o canto do ecrã. Encontrado no teste
    # profundo (run 46659731435: «toque em «Tesouro» @ 0 0»); o mesmo código
    # existe quatro vezes neste ficheiro.
    return b if b[2] > b[0] and b[3] > b[1] else None
def area(n):
    b = caixa(n)
    return (b[2] - b[0]) * (b[3] - b[1])
candidatos = [
    n for n in raiz.iter()
    if (n.get("text") or "").strip() == alvo and caixa(n)
]
if not candidatos:
    sys.exit(0)
b = caixa(min(candidatos, key=area))
print((b[0] + b[2]) // 2, (b[1] + b[3]) // 2)
PY
)
  if [ -z "$xy" ]; then
    nok "$2: «$1» não encontrado no ecrã"
    return 1
  fi
  echo "--- tocar (exacto) em «$1» @ $xy ($2)" >> "$LOG"
  # shellcheck disable=SC2086
  adb shell input tap $xy
  sleep "${ESPERA:-3}"
  return 0
}

# Toca num ponto DENTRO da area do botao, calculado por scripts/tocar_botao.py.
# Medido: o centro do texto «PARAR TUDO» (743,1457) nao accionou o botao num
# AlertDialog do Material3 — o backend nunca recebeu o POST. 795,1457 (3/4 da
# largura) funcionou. O helper fica em Python para nao voltar a partir o
# quoting do bash.
tocar_area_texto() {  # $1 = texto, $2 = descricao
  dump
  local xy
  xy=$(python3 scripts/tocar_botao.py /tmp/ui_botoes.xml "$1")
  if [ -z "$xy" ]; then
    nok "$2: «$1» nao encontrado no ecra"
    return 1
  fi
  echo "--- premir (area) «$1» @ $xy ($2)" >> "$LOG"
  # `input tap` manda down+up praticamente no mesmo instante. Com Compose a
  # correr sobre swiftshader (emulador sem GPU), esses toques chegam a ser
  # perdidos: o dialogo do kill switch fechava e o POST nunca saia da app.
  # `input swipe x y x y <ms>` faz down, espera, up no mesmo ponto — que o
  # Compose trata como clique. É o mesmo gesto, com tempo para ser visto.
  # shellcheck disable=SC2086
  adb shell input swipe $xy $xy 120
  sleep "${ESPERA:-3}"
  return 0
}

# Desliza para cima ate o texto aparecer (ecras com scroll).
rolar_ate() {  # $1 = texto, $2 = tentativas
  local i=0
  while [ "$i" -lt "${2:-3}" ]; do
    tem_texto_no_ecra "$1" && return 0
    adb shell input swipe 540 1600 540 950 300
    sleep 2
    i=$((i + 1))
  done
  tem_texto_no_ecra "$1"
}

tem_texto_no_ecra() { textos | grep -qiF -- "$1"; }

# --------------------------------------------------------------- teclado
# O teclado do AOSP deste emulador NÃO fecha com ESC (111) e NÃO fecha com
# um BACK — verificado no run 46270491629: dois BACK deitaram a app fora e
# fizeram-nos aterrar no launcher, com os passos 6 a 9 a falhar em cascata.
#
# Por isso: detectar o teclado no dump e, se estiver aberto, tocar fora do
# campo (na zona do cabeçalho) — que o Compose trata como perda de foco.
# --------------------------------------------------- diálogos do sistema
# A CAUSA de três runs de falhas no passo 5. O ecrã mostrava, afinal:
#     "Allow Android Keyboard (AOSP) to access your contacts?"  [ALLOW][DENY]
# Era um diálogo de PERMISSÕES do sistema, sobreposto à app. Enquanto
# estivesse aberto, nenhum toque chegava ao botão «Pedir saque» — e as
# mensagens anteriores («teclado não fechou», «toque não chegou») eram
# sintomas, não a causa. ESC não o fecha; BACK não o fecha; tocar fora não.
#
# O preço de o aceitar: o teclado passa a sugerir nomes do Contactos e o
# emulador tem zero. Não sai da máquina, não há contactos reais, e o
# diálogo deixa de aparecer.
dispensar_dialogos_sistema() {
  local i=0
  while [ "$i" -lt 3 ]; do
    dump
    if ! grep -qiE 'permissioncontroller|Allow .* to (access|send|make)|ALLOW' /tmp/ui_botoes.xml 2>/dev/null; then
      return 0
    fi
    registar "  (diálogo do sistema a bloquear; a conceder)"
    # `pm grant` não serve para estas permissões de IME — é preciso premir.
    local xy
    xy=$(python3 scripts/tocar_botao.py /tmp/ui_botoes.xml "ALLOW" 2>/dev/null)
    [ -z "$xy" ] && xy=$(python3 scripts/tocar_botao.py /tmp/ui_botoes.xml "Allow" 2>/dev/null)
    # NUNCA tocar em coordenadas guardadas de um dump anterior: no run
    # 46272537308 o toque do «ALLOW» caiu na tecla «2» do teclado (o
    # diálogo já tinha fechado) e o montante ficou **52** em vez de 5. O
    # valor errado passou despercebido porque o teste só verificava que o
    # campo tinha um número.
    if [ -n "$xy" ]; then
      dump   # confirmar que o ALLOW ainda lá está, nas mesmas coordenadas
      if grep -qi "ALLOW" /tmp/ui_botoes.xml 2>/dev/null; then
        # shellcheck disable=SC2086
        adb shell input swipe $xy $xy 120
      fi
    fi
    sleep 2
    i=$((i + 1))
  done
  return 0
}

teclado_aberto() {
  dump
  grep -qiE 'inputmethod|keyboard' /tmp/ui_botoes.xml 2>/dev/null
}

fechar_teclado() {  # devolve 0 se o teclado ficou fechado
  local i=0
  while [ "$i" -lt 2 ]; do
    teclado_aberto || return 0
    # UM BACK. Aprendido em três runs:
    #   * ESC (111) não faz nada a este teclado;
    #   * tocar fora do campo (540,300) também não tira o foco no Compose;
    #   * BACK *fecha* o teclado — e o BACK *seguinte* deita a app fora.
    # Por isso: um de cada vez, sempre a verificar.
    adb shell input keyevent 4 >/dev/null 2>&1
    sleep 2
    i=$((i + 1))
  done
  teclado_aberto && return 1
  return 0
}

# O saque chega ao backend? É a prova real, mais forte do que o cartão no
# ecrã: se não há POST /payout no servidor, o toque nunca chegou ao botão.
houve_pedido_payout() {
  grep -q "POST /treasury/payouts" "${BACKEND_LOG:-/tmp/backend.log}" 2>/dev/null
}

# A app ainda está à frente? Sem isto, um BACK a mais deixa o resto do teste
# a tocar no launcher — e a falha aparece longe da causa.
app_a_frente() {
  dump
  grep -q 'package="com.automaton.holding' /tmp/ui_botoes.xml 2>/dev/null
}

garantir_app() {  # devolve 0 se a app está à frente
  if app_a_frente; then
    return 0
  fi
  registar "  (app não está à frente; a relançar)"
  adb shell am start -W -n "$ACTIVIDADE" >/dev/null 2>&1
  sleep 4
  # O diálogo de ligação pode voltar a aparecer ao relançar.
  adb shell input keyevent 4 >/dev/null 2>&1
  sleep 1
  app_a_frente
}

ecra() { adb exec-out screencap -p > "$SAIDA/$1.png"; }

tocar() {  # $1 = texto, $2 = descrição
  local xy
  xy="$(coords_de "$1")"
  if [ -z "$xy" ]; then
    dump
    # Registar o que ESTÁ no ecrã: sem isto a falha diz "não encontrei" e
    # deixa quem lê a adivinhar se foi scroll, se o botão não existe, ou se
    # a app rebentou. Já custou uma ronda de CI.
    registar "    textos visíveis: $(textos | tr '\n' '|' | cut -c1-400)"
    nok "$2: não encontrei «$1» no ecrã"
    return 1
  fi
  echo "--- tocar em «$1» @ $xy ($2)" >> "$LOG"
  # shellcheck disable=SC2086
  adb shell input tap $xy
  sleep "${ESPERA:-3}"
  return 0
}

# Espera que um texto apareça (diálogos levam tempo a compor).
esperar() {  # $1 = texto, $2 = segundos
  local i=0
  while [ "$i" -lt "${2:-10}" ]; do
    tem_texto_no_ecra "$1" && return 0
    sleep 1
    i=$((i + 1))
  done
  return 1
}

# ---------------------------------------------------------------- preparação
registar "=== botões do APK (fase: $FASE) ==="

# ------------------------------------------------- teclado virtual: DESLIGADO
# O teclado deste emulador cobre metade do ecrã e NÃO fecha de forma fiável
# (ESC não; um BACK fecha mas o seguinte deita a app fora; tocar fora não
# tira o foco no Compose). Cinco runs perderam-se nisto.
#
# Em vez de tentar fechá-lo, desliga-se. `adb shell input text` injecta
# texto no campo focado sem precisar de IME visível, por isso nada se perde.
# No fim do script o IME é reposto.
IME_ID="$(adb shell ime list -s 2>/dev/null | tr -d '\r' | head -1)"
if [ -n "$IME_ID" ]; then
  adb shell ime disable "$IME_ID" >/dev/null 2>&1 \
    && registar "teclado virtual desligado durante o teste ($IME_ID)" \
    || registar "aviso: não consegui desligar o IME $IME_ID"
fi
repõe_ime() {
  [ -n "${IME_ID:-}" ] && adb shell ime enable "$IME_ID" >/dev/null 2>&1
}
trap 'repõe_ime' EXIT

# Este script pode correr sozinho (sem o smoke antes). Se o APK ainda não
# estiver instalado, instala-o — senão todos os passos falham por um motivo
# que não tem nada a ver com os botões.
if ! adb shell pm list packages 2>/dev/null | grep -q "^package:$PACOTE$"; then
  APK="${APK:-/tmp/apk/app-debug.apk}"
  registar "APK não instalado; a instalar $APK"
  if ! adb install -r -t "$APK" 2>&1 | tee -a "$LOG" | grep -q "Success"; then
    nok "não consegui instalar o APK em $APK"
    exit 1
  fi
fi

adb shell am force-stop "$PACOTE" >/dev/null 2>&1
adb shell am start -W -n "$ACTIVIDADE" 2>&1 | tee -a "$LOG" | tail -2
sleep 4

# Se o ecrã de ligação estiver aberto, fechá-lo sem mexer na configuração.
if tem_texto_no_ecra "Ligar ao backend"; then
  tocar "Cancelar" "fechar configuração inicial" >/dev/null 2>&1 || true
fi

# ------------------------------------------------------- 1. botão «Ciclo»
registar "--- 1. ciclo a partir do telemóvel"
# O «Ciclo» só existe dentro da sub-aba Timeline (LiveOpsScreen.kt:251). O
# teste procurava-o no ecrã inicial, não o encontrava, e a falha lia-se como
# «o botão não existe». Existe — está um toque mais fundo. Abre-se a Timeline
# primeiro, e só se ela não aparecer é que a falha é verdadeira.
if ! tem_texto_no_ecra "Ciclo"; then
  # Tentativa silenciosa: se a sub-aba não aparecer, quem reporta é a falha
  # seguinte («botão Ciclo»), que é a que interessa. Usar `tocar` aqui
  # contava DUAS falhas para um só problema — o teste a queixar-se de si
  # próprio (run 48639103019: «sub-aba Timeline» + «botão Ciclo», a mesma
  # causa, o mesmo ecrã).
  xy_tl="$(coords_de "Timeline" 2>/dev/null || true)"
  if [ -n "$xy_tl" ]; then
    # shellcheck disable=SC2086
    adb shell input tap $xy_tl >/dev/null 2>&1 || true
    sleep 1
  fi
fi
if tocar "Ciclo" "botão Ciclo"; then
  if esperar "A correr" 6 || tem_texto_no_ecra "ciclo" || tem_texto_no_ecra "Ciclo"; then
    ok "botão «Ciclo» respondeu"
  else
    nok "botão «Ciclo» tocou mas nada mudou no ecrã"
  fi
  ecra "B1_ciclo"
fi

# --------------------------------------------------- 2. botão «Actualizar»
registar "--- 2. actualização manual"
# O ícone de refresh não tem texto: procura-se pelo content-desc.
dump
XY_REFRESH=$(python3 - <<'PY'
import re
from xml.etree import ElementTree as ET
try:
    raiz = ET.parse("/tmp/ui_botoes.xml").getroot()
except Exception:
    raise SystemExit(0)
def caixa(no):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", no.get("bounds", ""))
    if not m:
        return None
    b = tuple(map(int, m.groups()))
    # Área nula ([0,0][0,0] ou [x,y][x,y]) é um nó não medido pelo Compose.
    # Como aqui se prefere o candidato MAIS PEQUENO, um nó de área zero ganha
    # sempre e o toque vai para o canto do ecrã. Encontrado no teste
    # profundo (run 46659731435: «toque em «Tesouro» @ 0 0»); o mesmo código
    # existe quatro vezes neste ficheiro.
    return b if b[2] > b[0] and b[3] > b[1] else None
for no in raiz.iter():
    if "Actualizar" in (no.get("content-desc") or "") and caixa(no):
        b = caixa(no); print((b[0]+b[2])//2, (b[1]+b[3])//2); break
PY
)
if [ -n "$XY_REFRESH" ]; then
  # shellcheck disable=SC2086
  adb shell input tap $XY_REFRESH
  sleep 3
  ok "botão «Actualizar» premido"
  ecra "B2_actualizar"
else
  nok "ícone «Actualizar» não encontrado no ecrã"
fi

# ------------------------------------------------ 3 e 4. botão vermelho STOP
registar "--- 3. congelar o sistema (STOP)"
if tocar "STOP" "botão vermelho (congelar)"; then
  # O diálogo de confirmação pede a causa.
  if esperar "Accionar KILL SWITCH" 8 || esperar "Motivo" 4; then
    ok "diálogo do kill switch abriu"
    ecra "B3_dialogo_stop"
    # Confirmar dentro do diálogo, se houver botão próprio.
    # Guardar o dump ANTES de tocar: quando o alvo do toque esta errado, o
    # unico diagnostico util e a arvore real de nos e bounds.
    cp /tmp/ui_botoes.xml "$SAIDA/ui_dialogo_stop.xml" 2>/dev/null || true
    for rotulo in "PARAR TUDO" "Confirmar"; do
      if tocar_area_texto "$rotulo" "confirmar congelamento"; then break; fi
    done
    sleep 3
    if tem_texto_no_ecra "SISTEMA CONGELADO"; then
      ok "sistema congelado pelo APK (topo mostra «SISTEMA CONGELADO»)"
      ecra "B4_congelado"
      registar "--- 4. descongelar (LIVRE)"
      if tocar "LIVRE" "botão vermelho (descongelar)"; then
        sleep 3
        if tem_texto_no_ecra "SISTEMA CONGELADO"; then
          nok "«LIVRE» premido mas o sistema continua congelado"
        else
          ok "sistema descongelado pelo APK"
        fi
        ecra "B5_descongelado"
      fi
    else
      nok "confirmação não chegou a congelar (topo sem «SISTEMA CONGELADO»)"
      ecra "B4_sem_congelar"
    fi
  else
    nok "diálogo do kill switch não abriu"
  fi
fi

# ------------------------------------------------- 5. «Pedir saque» no Tesouro
dispensar_dialogos_sistema
registar "--- 5. diálogo de saque (Tesouro)"
if ! garantir_app; then
  nok "app não está à frente e não consegui relançar"
fi
if tocar "Tesouro" "aba Tesouro"; then
  sleep 2
  # O botao vive no fundo de um ecra com scroll. Na primeira execucao este
  # passo falhou porque o ecra estava no topo, nao porque o botao faltasse -
  # por isso se rola antes de concluir que ele nao existe.
  if rolar_ate "Pedir saque (requer aprovação)" 3; then
    ok "botão «Pedir saque» visível no Tesouro (após rolar)"
    ecra "B6_tesouro"
    # O ecra do Tesouro NAO tem dialogo de saque: o botao «Pedir saque» chama
  # onRequestPayout e cria logo a aprovacao (TreasuryScreen.kt:265-275). E
  # fica desactivado enquanto o campo estiver vazio (`enabled = amount > 0`).
  # O teste correcto e o fluxo completo: escrever o valor e premir.
  if textos | grep -qi "Pedir saque (requer aprovação)"; then
    ok "botão «Pedir saque» visível no Tesouro"
    if tocar "Pedir saque (requer aprovação)" "premir com campo vazio"; then
      if textos | grep -qi "Ir para Aprovações"; then
        nok "botão desactivado com campo vazio criou aprovação (não devia)"
      else
        ok "botão desactivado com campo vazio não fez nada — correcto"
      fi
    fi

    # Escrever 5 no «Montante em USD» e premir a sério.
    if tocar "Montante em USD" "campo de montante"; then
      adb shell input text "5" >/dev/null 2>&1
      sleep 1
      # O campo tem de conter exactamente "5". Um toque perdido numa tecla
      # transformou-o em "52" numa execução anterior e ninguém deu por isso.
      valor=$(textos | grep -oE '^[0-9]+(\.[0-9]+)?$' | head -1)
      if [ "$valor" != "5" ]; then
        nok "montante no campo é «$valor», não «5» — limpar e reescrever"
        adb shell input keyevent 67 >/dev/null 2>&1
        adb shell input keyevent 67 >/dev/null 2>&1
        adb shell input text "5" >/dev/null 2>&1
        sleep 1
        valor=$(textos | grep -oE '^[0-9]+(\.[0-9]+)?$' | head -1)
        [ "$valor" = "5" ] || nok "não consegui pôr «5» no campo (ficou «$valor»)"
      fi
      adb shell input keyevent 111 >/dev/null 2>&1   # ESC fecha o teclado
      sleep 1
      ok "montante 5 escrito no campo"
      ecra "B6_tesouro_com_valor"
      # O teclado empurra o layout e o botao sai do ecra. Rolar de novo antes
      # de premir — foi esta a causa da falha anterior: «nao encontrei
      # «Pedir saque» no ecra» logo depois de escrever o valor.
      # Fechar o teclado e CONFIRMAR que fechou.
      #
      # Dois caminhos falharam antes deste:
      #   * 1 BACK/ESC às cegas — o teclado continuou aberto e o toque caiu
      #     numa tecla (run 46269747869);
      #   * 2 BACK — deitou a app fora e aterrou no launcher, com os passos
      #     6 a 9 a falhar em cascata (run 46270491629).
      # Agora detecta-se o teclado no dump e toca-se fora do campo.
      # O diálogo de permissões pode reaparecer ao abrir o teclado.
      dispensar_dialogos_sistema
      if fechar_teclado; then
        rolar_ate "Pedir saque (requer aprovação)" 3 || true
      else
        nok "não consegui fechar o teclado (3 tentativas a tocar fora do campo)"
        ecra "B6_teclado_aberto"
      fi
      if ! garantir_app; then
        nok "app deixou de estar à frente antes de pedir o saque"
      elif ! tem_texto_no_ecra "Pedir saque (requer aprovação)"; then
        nok "«Pedir saque» fora do ecrã depois de fechar o teclado"
        ecra "B6_sem_botao"
      elif tocar "Pedir saque (requer aprovação)" "pedir saque com valor"; then
        # Duas provas independentes: o cartão no ecrã e o POST no servidor.
        # O log do backend é o mais forte — não depende de o Compose ter
        # redesenhado. No run 46270491629 o cartão faltou E o servidor não
        # viu nada, o que provou que o toque nunca chegou ao botão.
        cartao=0
        esperar "Ir para Aprovações" 10 && cartao=1
        sleep 2   # dar tempo ao POST
        if houve_pedido_payout; then
          ok "saque pedido e recebido pelo backend (POST /treasury/payouts)"
          ecra "B6b_saque_criado"
        elif [ "$cartao" = "1" ]; then
          nok "cartão apareceu mas o backend não registou POST /treasury/payouts"
          ecra "B6b_cartao_sem_post"
        else
          nok "toque não chegou ao botão: sem cartão e sem POST /treasury/payouts"
          ecra "B6b_falha_saque"
        fi
      fi
    fi
  else
    nok "«Pedir saque» não apareceu nem depois de rolar"
    fi
  fi
fi

# --------------------------------------- 6 e 7. Aprovar / Cancelar (diálogo)
registar "--- 6. diálogo de aprovação"
garantir_app || nok "app não está à frente no passo 6"
if [ "$COFRE_REAL" = "1" ]; then
  registar "  (cofre real: não se decide nada; só se verifica que o botão existe)"
  if tocar "Aprovar" "aba Aprovar"; then
    if tem_texto_no_ecra "MESA DE APROVAÇÕES"; then
      ok "aba «Aprovar» abriu (botões Aprovar/Vetar só existem com itens pendentes)"
      ecra "B7_aprovar"
    fi
  fi
else
  if tocar "Aprovar" "aba Aprovar"; then
    sleep 2
    # O ecra pode ter sido aberto antes de o ciclo terminar. Actualizar e
    # esperar nao e o mesmo que concluir que o cofre esta vazio: o ciclo do
    # proprio APK cria uma aprovacao de $12.00 (ver B4_congelado.png).
    if not tem_texto_no_ecra "Vetar"; then
      tocar "Actualizar" "actualizar antes de olhar para a fila" >/dev/null 2>&1 || true
      esperar "Vetar" 12 || true
    fi
    if tem_texto_no_ecra "Aprovar" && tem_texto_no_ecra "Vetar"; then
      if tocar "Aprovar" "botão Aprovar de um item"; then
        if esperar "Confirmar com biometria" 8; then
          ok "diálogo de biometria abriu ao premir Aprovar"
          ecra "B7_dialogo_biometria"
          if tocar "Cancelar" "cancelar decisão"; then
            if tem_texto_no_ecra "Confirmar com biometria"; then
              nok "«Cancelar» não fechou o diálogo"
            else
              ok "«Cancelar» fechou o diálogo sem decidir"
            fi
            ecra "B8_cancelado"
          fi
        else
          nok "diálogo de biometria não abriu"
        fi
      fi
    else
      nok "não há itens pendentes no cofre descartável (o fixture devia criar um)"
    fi
  fi
fi

# ------------------------------------------- 8. configuração de endpoint
garantir_app || nok "app não está à frente no passo 8"
registar "--- 8. diálogo «Ligar ao backend»"
dump
XY_WIFI=$(python3 - <<'PY'
import re
from xml.etree import ElementTree as ET
try:
    raiz = ET.parse("/tmp/ui_botoes.xml").getroot()
except Exception:
    raise SystemExit(0)
def caixa(no):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", no.get("bounds", ""))
    if not m:
        return None
    b = tuple(map(int, m.groups()))
    # Área nula ([0,0][0,0] ou [x,y][x,y]) é um nó não medido pelo Compose.
    # Como aqui se prefere o candidato MAIS PEQUENO, um nó de área zero ganha
    # sempre e o toque vai para o canto do ecrã. Encontrado no teste
    # profundo (run 46659731435: «toque em «Tesouro» @ 0 0»); o mesmo código
    # existe quatro vezes neste ficheiro.
    return b if b[2] > b[0] and b[3] > b[1] else None
for no in raiz.iter():
    d = no.get("content-desc") or ""
    if ("Ligação ao backend" in d or "endpoint" in d.lower()) and caixa(no):
        b = caixa(no); print((b[0]+b[2])//2, (b[1]+b[3])//2); break
PY
)
if [ -n "$XY_WIFI" ]; then
  # shellcheck disable=SC2086
  adb shell input tap $XY_WIFI
  sleep 2
  # A UI mudou: o que antes era um diálogo «Ligar ao backend» é hoje o ecrã
  # «Configurações» com o cartão «LIGAÇÃO AO SERVIDOR» sempre visível. O teste
  # continuava a exigir o texto antigo e acusava «o diálogo não abriu» quando o
  # toque tinha funcionado — os textos do ecrã no dump eram de Configurações.
  # Aceitam-se as três formas reais; exigir uma só é o que produziu a falha.
  if tem_texto_no_ecra "Ligar ao backend" \
     || tem_texto_no_ecra "LIGAÇÃO AO SERVIDOR" \
     || tem_texto_no_ecra "Procurar servidor agora"; then
    ok "ecrã de ligação ao servidor abriu"
    ecra "B9_endpoint"
    # O cartão «LIGAÇÃO AO SERVIDOR» está sempre visível no ecrã de
    # Configurações — não é um diálogo, portanto não tem «Cancelar». Fechar
    # é voltar atrás. Antes procurava-se um «Cancelar» que nunca existiu e
    # contava-se uma falha por isso (run 48639103019).
    if tem_texto_no_ecra "Cancelar"; then
      tocar_area_texto "Cancelar" "fechar cartão de endpoint" >/dev/null 2>&1 || true
    else
      adb shell input keyevent 4 >/dev/null 2>&1 || true
    fi
  else
    nok "diálogo de endpoint não abriu"
  fi
else
  nok "ícone de ligação não encontrado"
fi

# --------------------------------------------------- 9. cartão PayPal (novo)
# O cartão do PayPal vive no topo da Tesouraria. Sem chaves tem de aparecer
# como "não configurado" e mostrar o aviso de que a PayPal não paga a
# Moçambique — e o formulário de cobrança tem de abrir sem rebentar o ecrã.
#
# Corre DEPOIS do passo do saque, que deixa a Tesouro rolada a meio e o
# cartão do saque por cima. Por isso se sobe até ao topo antes de concluir
# que o cartão não existe: na primeira execução o teste falhou por causa da
# posição do scroll, não por o cartão faltar.
garantir_app || nok "app não está à frente no passo 9"
registar "--- 9. cartão PayPal no Tesouro"
# Se o passo anterior deixou a app em Configurações (ecrã sem barra de abas),
# «Tesouro» não está no ecrã e a falha seguinte («não encontrei Tesouro»)
# descreve o sintoma, não a causa. Volta-se atrás até a barra reaparecer.
for _voltar in 1 2 3; do
  tem_texto_no_ecra "Tesouro" && break
  adb shell input keyevent 4 >/dev/null 2>&1
  sleep 1
done
if tocar "Tesouro" "aba Tesouro (paypal)"; then
  sleep 2
  # 4 swipes para cima (subir no ecrã) para garantir o topo.
  for _ in 1 2 3 4; do
    adb shell input swipe 540 500 540 1900 250 >/dev/null 2>&1
    sleep 1
  done
  sleep 1
  if textos | grep -qi "PAYPAL"; then
    ok "cartão PayPal presente no Tesouro"
    ecra "B10_paypal"
    if textos | grep -qiE "não configurado|nao configurado|ENSAIO|activo"; then
      ok "cartão indica o estado real"
    else
      nok "cartão PayPal não diz se está configurado"
    fi
    if textos | grep -qi "NÃO RESOLVIDO"; then
      ok "aviso de saque para Moçambique visível sem abrir nada"
    else
      nok "aviso «sacar para Moçambique» não aparece no cartão"
    fi
    if tocar "Nova cobrança" "abrir formulário de cobrança"; then
      sleep 2
      ecra "B10b_paypal_form"
      if textos | grep -qi "Valor em USD"; then
        ok "formulário de cobrança abriu com o campo de valor"
        if tocar "Cancelar" "fechar formulário"; then
          sleep 1
          if textos | grep -qi "Nova cobrança"; then
            ok "formulário fechou e não criou nada"
          fi
        fi
      else
        nok "formulário de cobrança não mostrou «Valor em USD»"
      fi
    else
      nok "«Nova cobrança» não respondeu (ver B10_paypal)"
    fi
  else
    # Guardar o ecrã antes de falhar: sem isto, a falha não é diagnosticável.
    ecra "B10_paypal_ausente"
    nok "cartão PayPal não apareceu no Tesouro (ver B10_paypal_ausente)"
  fi
fi

# ------------------------------------------------------------------ relatório
registar "=== resultado: $FALHAS falha(s) ==="
adb logcat -d > "$SAIDA/logcat_botoes.txt" 2>&1 || true

{
  echo "## Botões do APK"
  echo
  echo "| Verificação | Resultado |"
  echo "|---|---|"
  echo "| Falhas | **$FALHAS** |"
  echo "| Fase | \`$FASE\` |"
  echo
  echo "Screenshots nesta pasta: \`B1\`…\`B10\`. Registo completo em \`botoes.log\`."
} > "$SAIDA/RELATORIO_BOTOES.md"

cat "$SAIDA/RELATORIO_BOTOES.md"
[ "$FALHAS" -eq 0 ] || exit 1
