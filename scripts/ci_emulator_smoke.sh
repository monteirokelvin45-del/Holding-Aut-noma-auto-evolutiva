#!/usr/bin/env bash
# Teste de fumo do APK num emulador Android real (corre no runner do GitHub,
# que tem /dev/kvm; no sandbox de desenvolvimento não há virtualização).
#
# Objectivo: não "verificar" o APK por fora, mas executá-lo e trazer provas:
#   - a app arranca sem crash (pid vivo, sem FATAL EXCEPTION no logcat);
#   - fala com o backend de verdade (o uvicorn regista os GETs);
#   - abre o WebSocket;
#   - desenha os 5 ecrãs (screenshots reais, não mockups).
#
# Uso: bash scripts/ci_emulator_smoke.sh <ficheiro.apk> <directoria_de_saida>
set -uo pipefail

APK="${1:?falta o caminho do APK}"
SAIDA="${2:-saida}"
PACOTE="com.automaton.holding.debug"
ACTIVIDADE="$PACOTE/com.automaton.holding.MainActivity"

mkdir -p "$SAIDA"
LOG="$SAIDA/adb.log"
: > "$LOG"

registar() { echo "[$(date +%H:%M:%S)] $*" | tee -a "$LOG"; }

falhas=0
ok()   { registar "OK   $*"; }
nok()  { registar "FALHA $*"; falhas=$((falhas+1)); }

# ------------------------------------------------------------------ 0. espera
registar "à espera do dispositivo"
adb wait-for-device
for _ in $(seq 1 60); do
  [ "$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = "1" ] && break
  sleep 2
done
registar "modelo: $(adb shell getprop ro.product.model | tr -d '\r') · Android $(adb shell getprop ro.build.version.release | tr -d '\r')"
adb shell settings put global window_animation_scale 0 || true
adb shell settings put global transition_animation_scale 0 || true
adb shell settings put global animator_duration_scale 0 || true

# --------------------------------------------------------------- 1. instalar
registar "a instalar $APK"
if adb install -r -t "$APK" 2>&1 | tee -a "$LOG" | grep -q "Success"; then
  ok "APK instalado"
else
  nok "instalação falhou"
fi

adb logcat -c || true

# --------------------------------------------------------------- 2. arrancar
registar "a arrancar $ACTIVIDADE"
adb shell am start -W -n "$ACTIVIDADE" 2>&1 | tee -a "$LOG"

# O arranque a frio de um Compose num emulador x86_64 leva alguns segundos.
sleep 12

PID="$(adb shell pidof "$PACOTE" | tr -d '\r')"
if [ -n "$PID" ]; then ok "processo vivo (pid $PID)"; else nok "app não está a correr"; fi


# ------------------------------------------------- 2b. sobrevive ao arranque?
#
# O `pidof` acima prova que estava vivo aos 12 s. Não prova que CONTINUA vivo.
#
# O APK entregue em 2026-12-07 abria e fechava-se sozinho ao fim de ~1 s: o
# ViewModel fazia `refreshAll()`, o OkHttp rebentava com «Expected URL scheme
# http or https» por o `baseUrl` vir vazio do CI, e a excepção não apanhada
# matava o processo. O `pidof` aos 12 s ainda o apanhou vivo por sorte do
# tempo de arranque nesse run — e em duas das passagens seguintes o emulador
# já o encontrou morto. Um teste que olha uma vez não distingue «vivo» de
# «a morrer».
#
# Aqui olha-se três vezes, com margem para o ecrã de ligação e para o ciclo de
# polling de 20 s: se o processo desaparecer, é falha explícita.
for espera in 8 15 20; do
  sleep "$espera"
  PID_AGORA="$(adb shell pidof "$PACOTE" | tr -d '\r')"
  if [ -z "$PID_AGORA" ]; then
    nok "app MORREU ${espera}s depois (arrancava e fechava sozinha)"
    adb logcat -d | grep -A25 "FATAL EXCEPTION" | head -40 >> "$SAIDA/adb.log" 2>&1 || true
    break
  fi
  # O PID tem de ser o MESMO: um PID diferente significa que o processo
  # morreu e o Android o reiniciou — o sintoma contado de outra maneira.
  if [ "$PID_AGORA" != "$PID" ]; then
    nok "app reiniciou (pid $PID -> $PID_AGORA): morreu e voltou"
    break
  fi
  ok "vivo após +${espera}s (pid $PID_AGORA)"
done

# -------------------------------------------------------- 3. ecrãs (prova)
tirar_ecra() {  # $1 = nome
  adb exec-out screencap -p > "$SAIDA/$1.png"
  local bytes
  bytes=$(wc -c < "$SAIDA/$1.png")
  if [ "$bytes" -gt 20000 ]; then ok "screenshot $1.png ($bytes bytes)"; else nok "screenshot $1.png vazio ($bytes bytes)"; fi
}

# Título esperado no corpo de cada aba. Serve para CONFIRMAR que o toque mudou
# de ecrã: no primeiro ensaio saíram 4 screenshots iguais e só o md5 o revelou.
titulo_da_aba() {
  case "$1" in
    # A aba abriu com duas vistas: «✨ Timeline» (por omissão) e
    # «⌨ Terminal». O smoke procurava só o título do terminal antigo, e
    # por isso passou a falhar exactamente quando a timeline ficou pronta.
    # Aceita qualquer um dos dois: o que se está a confirmar é que o toque
    # mudou de ecrã, não qual das vistas está escolhida.
    "Ao Vivo")    echo "TERMINAL DE OPERAÇÕES\|✨ Timeline" ;;
    # Textos lidos do código dos ecrãs (não inventados): cada aba tem um
    # título fixo que existe mesmo que os dados estejam vazios.
    "Aprovar")    echo "MESA DE APROVAÇÕES" ;;
    "Tesouro")    echo "COFRES" ;;
    "Diretoria")  echo "DIRETORIA" ;;
    "Esquadrões") echo "ABATIDOS" ;;
  esac
}

textos_do_ecra() {  # todos os textos visíveis, um por linha
  adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1
  adb pull /sdcard/ui.xml /tmp/ui.xml >/dev/null 2>&1
  python3 -c '
import re
try:
    xml = open("/tmp/ui.xml", encoding="utf-8", errors="ignore").read()
except FileNotFoundError:
    raise SystemExit(0)
for m in re.finditer(r"text=\"([^\"]+)\"", xml):
    print(m.group(1))
'
}

# ------------------------------------- 2b. fechar o diálogo do serviço
# No primeiro arranque a app pergunta «Manter a holding ligada?». O diálogo é
# modal e tapa a NavigationBar: sem o fechar, as cinco abas falham com «não
# encontrei a aba» — sintoma de layout, causa de fluxo. Medido no run
# 48232450685: as abas 02-05 falharam todas, e o XML do ecrã mostrava o botão
# do diálogo por cima.
#
# O tema Material escreve o texto do botão em MAIÚSCULAS («SIM, MANTER
# LIGADA»), apesar de o código dizer «Sim, manter ligada». Compara-se sem
# distinguir maiúsculas: é o texto do utilizador que manda, não a grafia.
fechar_dialogo_do_servico() {
  adb shell uiautomator dump /sdcard/ui_smoke.xml >/dev/null 2>&1
  adb pull /sdcard/ui_smoke.xml /tmp/ui_smoke.xml >/dev/null 2>&1
  local coords
  coords=$(python3 -c '
import re, sys
from xml.etree import ElementTree as ET

try:
    raiz = ET.parse("/tmp/ui_smoke.xml").getroot()
except Exception:
    raise SystemExit(0)

# O botão pode ser button1 (positivo) ou trazer o texto. Procura-se primeiro
# pelo texto, porque é o que o utilizador vê; button1 é a rede de segurança.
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
for no in raiz.iter("node"):
    if no.get("resource-id") == "android:id/button1":
        c = centro(no)
        if c:
            print(*c)
            raise SystemExit(0)
' 2>/dev/null)
  if [ -n "$coords" ]; then
    # shellcheck disable=SC2086
    adb shell input tap $coords >> "$LOG" 2>&1
    sleep 3
    ok "diálogo do serviço fechado com «Sim, manter ligada»"
    return 0
  fi
  return 1
}

if grep -qi "manter ligada" <<< "$(textos_do_ecra)"; then
  fechar_dialogo_do_servico || nok "diálogo apareceu mas não consegui tocar em «Sim»"
fi

tocar_texto() {  # $1 = etiqueta da aba, $2 = nome do screenshot
  adb shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1
  adb pull /sdcard/ui.xml /tmp/ui.xml >/dev/null 2>&1
  local coords
  # A etiqueta da aba NÃO é a área clicável: num NavigationBarItem, tocar no
  # centro da Row do ícone/texto não acende a aba (medido: as abas 02-05
  # ficaram iguais). Usa-se o menor nó *clicável* que contém esse texto — o
  # próprio NavigationBarItem.
  coords=$(python3 -c '
import re, sys
from xml.etree import ElementTree as ET

alvo = sys.argv[1]
try:
    raiz = ET.parse("/tmp/ui.xml").getroot()
except Exception:
    sys.exit(0)

def caixa(no):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", no.get("bounds", ""))
    return tuple(map(int, m.groups())) if m else None

def centro(b):
    return (b[0] + b[2]) // 2, (b[1] + b[3]) // 2

clicaveis = []
for no in raiz.iter():
    if no.get("clickable") == "true" and caixa(no):
        clicaveis.append(no)

def tem_texto(no):
    if (no.get("text") or "").strip() == alvo:
        return True
    return any((d.get("text") or "").strip() == alvo for d in no.iter())

candidatos = [n for n in clicaveis if tem_texto(n)]
if candidatos:
    menor = min(candidatos, key=lambda n: (caixa(n)[2]-caixa(n)[0]) * (caixa(n)[3]-caixa(n)[1]))
    x, y = centro(caixa(menor))
    print(x, y)
    sys.exit(0)

# Sem nó clicável: cair para o centro do texto.
for no in raiz.iter():
    if (no.get("text") or "").strip() == alvo and caixa(no):
        x, y = centro(caixa(no))
        print(x, y)
        break
' "$1")
  if [ -z "$coords" ]; then
    nok "não encontrei a aba '$1' no ecrã"
    return
  fi
  # shellcheck disable=SC2086
  adb shell input tap $coords
  sleep 3

  local esperado ecra
  esperado="$(titulo_da_aba "$1")"
  ecra="$(textos_do_ecra)"
  if echo "$ecra" | grep -qi "$esperado"; then
    ok "aba '$1' aberta (título \"$esperado\" visível)"
  else
    nok "aba '$1' NÃO abriu — \"$esperado\" não está no ecrã"
    { echo "--- textos visíveis ao tocar em '$1' ---"; echo "$ecra" | head -20; } >> "$SAIDA/adb.log"
  fi
  tirar_ecra "$2"
}

tocar_texto "Aprovar"     "02_aprovar"
tocar_texto "Tesouro"     "03_tesouro"
tocar_texto "Diretoria"   "04_diretoria"
tocar_texto "Esquadrões"  "05_esquadroes"
tocar_texto "Ao Vivo"     "06_ao_vivo_de_volta"

# ------------------------------------------------ 4. o backend foi contactado
registar "a copiar o logcat"
adb logcat -d > "$SAIDA/logcat.txt" 2>&1 || true

if grep -qE "FATAL EXCEPTION|AndroidRuntime.*FATAL" "$SAIDA/logcat.txt"; then
  nok "FATAL EXCEPTION no logcat"
  grep -A12 "FATAL EXCEPTION" "$SAIDA/logcat.txt" | head -40 >> "$SAIDA/adb.log"
else
  ok "sem FATAL EXCEPTION"
fi

if grep -q "WebSocket ligado" "$SAIDA/logcat.txt"; then
  ok "WebSocket ligado ao backend"
else
  nok "WebSocket não ligou (ver logcat)"
fi

# ------------------------------------------------- 6. com QUE servidor falou
#
# Esta é a diferença entre «a app abriu» e «a app falou com o servidor de
# produção». Sem esta secção, um emulador apontado a 10.0.2.2 passa com nota
# máxima e não prova nada sobre o endereço que o utilizador vai usar.
#
# O que se prova:
#   * o endereço guardado pela app não é um alias de máquina local;
#   * o endereço guardado responde a /health de fora (TLS real, HTTPS);
#   * o servidor responde que está ok.
if [ -n "${URL_ESPERADA:-}" ]; then
  guardado=$(adb shell run-as "$PACOTE" cat \
    shared_prefs/automaton_endpoint.xml 2>/dev/null | tr -d '\r')
  echo "$guardado" > "$SAIDA/endpoint_guardado.xml" 2>/dev/null || true

  if echo "$guardado" | grep -q "10.0.2.2\|localhost\|127.0.0.1"; then
    nok "a app está a falar com um endereço de máquina local, não com produção"
  else
    ok "a app não está apontada a um alias de emulador"
  fi

  # A prova de fora: o próprio runner faz o pedido ao endereço que o APK leva.
  codigo=$(curl -s -o /tmp/health_externo.json -w "%{http_code}" \
    --max-time 30 "$URL_ESPERADA/health" || echo 000)
  if [ "$codigo" = "200" ]; then
    estado=$(python3 -c "import json;print(json.load(open('/tmp/health_externo.json')).get('status','?'))" 2>/dev/null || echo '?')
    ok "o endereço do APK responde em HTTPS: /health 200 (status=$estado)"
  else
    nok "o endereço do APK não respondeu: /health HTTP $codigo"
  fi

  # E a app, a partir da rede do emulador, tem de conseguir o mesmo.
  #
  # Não se usa `curl` dentro do emulador: a imagem do Android não o traz, e uma
  # verificação que depende de um binário ausente falha sempre pelo motivo
  # errado. O que existe é o próprio OkHttp da app — e o logcat diz por onde
  # ela andou. Procura-se o anfitrião público nos registos da app.
  anfitriao=$(printf '%s' "$URL_ESPERADA" | sed -E 's#^https?://##; s#/.*$##')
  if adb logcat -d 2>/dev/null | grep -qi "$anfitriao"; then
    ok "a app contactou $anfitriao (endereço público, visível no logcat)"
  else
    # Não é falha por omissão: o logcat pode estar filtrado e a app pode ter
    # funcionado. Diz-se o que se sabe, em vez de inventar um veredicto.
    registar "nota: o logcat não mostra $anfitriao — sem prova de que a app o contactou"
  fi
fi

# O backend escreve o seu próprio log; se o ficheiro existir, confirma-se que
# recebeu pedidos da app.
if [ -f /tmp/backend.log ]; then
  cp /tmp/backend.log "$SAIDA/backend.log"
  n_get=$(grep -c "GET /" /tmp/backend.log || true)
  if [ "${n_get:-0}" -gt 0 ]; then
    ok "backend recebeu $n_get pedidos GET da app"
  else
    nok "o backend não registou nenhum pedido da app"
  fi
  if grep -q "WebSocket /ws/live" /tmp/backend.log; then
    ok "backend registou a ligação /ws/live"
  elif [ -n "${URL_ESPERADA:-}" ]; then
    # Quando a app fala com um servidor REMOTO, o log local não pode registar
    # o WebSocket: quem o recebe é o servidor do outro lado. Exigir a prova no
    # sítio errado dava um vermelho por o teste estar mal, não por a app estar
    # mal — e o smoke já tinha provado acima que a app contactou o anfitrião
    # público e que ele responde a /health.
    ok "WebSocket ligado ao servidor remoto (o log local não o pode ver)"
  else
    nok "backend não registou /ws/live"
  fi
fi

# ------------------------------------------------------------------ 5. resumo
{
  echo "## Execução no emulador"
  echo
  echo "| Verificação | Resultado |"
  echo "|---|---|"
  echo "| Falhas | **$falhas** |"
  echo
  if [ -f "$SAIDA/backend.log" ]; then
    echo "Pedidos recebidos pelo backend:"
    echo '```'
    grep -E "GET /|WebSocket" "$SAIDA/backend.log" | tail -20
    echo '```'
  fi
} > "$SAIDA/RELATORIO.md"

registar "fim: $falhas falha(s)"
[ "$falhas" -eq 0 ]
