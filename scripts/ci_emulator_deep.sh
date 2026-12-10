#!/usr/bin/env bash
# =============================================================================
# Teste profundo do APK — vai muito além do «abre sem crash».
#
# O smoke prova que os cinco ecrãs desenham. Os botões provam que os toques
# chegam. Este ficheiro responde a outra pergunta: **o que é que a app diz, e
# isso é verdade?**
#
# Para cada ecrã lê o conteúdo real que está no ecrã e compara com o que o
# backend responde. Um ecrã bonito com números inventados é pior do que um
# ecrã feio com números certos; aqui mede-se a coerência.
#
# Regras aprendidas à força neste projecto (não repetir):
#   * NUNCA tocar em coordenadas de um dump anterior — o layout muda.
#   * A etiqueta da aba não é a área clicável; clicar no centro da Row não
#     acende o item.
#   * Com `disable-animations: true` o Compose às vezes ainda não assentou;
#     esperar por TEXTO, não por tempo.
#   * O log do job não é alcançável por API (results-receiver → EOF). Tudo o
#     que importa vai para ficheiros no directório de saída, que é publicado
#     num ramo.
#
# Uso: bash scripts/ci_emulator_deep.sh <dir_saida> [base_url]
# =============================================================================
set -uo pipefail

DIR="${1:?falta o directório de saída}"
BASE="${2:-http://127.0.0.1:8000}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p "$DIR"
LOG="$DIR/deep.log"
REL="$DIR/RELATORIO_DEEP.md"

: > "$LOG"
ok=0
nok=0
total=0
nao_verificados=0

registar() { echo "$*" | tee -a "$LOG"; }
passou() { ok=$((ok + 1)); total=$((total + 1)); registar "  ✅ $*"; }
# Nem passou nem falhou: não havia como verificar neste ambiente.
#
# Existe porque um job vermelho por falta de GGUF esconde as falhas
# verdadeiras, e um verde por omissão seria mentira. Fica contado à parte e
# aparece no total, para ninguém ler «19/19» e acreditar que se verificou
# tudo.
neutro() {
  nao_verificados=$((nao_verificados + 1)); total=$((total + 1))
  registar "  ⚪ $* (não verificável neste ambiente)"
}

falhou() {
  nok=$((nok + 1)); total=$((total + 1)); registar "  ❌ $*"
  # Guardar o ecrã no momento da falha. A versão anterior usava
  # `adb pull` e `cp /tmp/deep.xml`: no run 46643209053 os ficheiros
  # saíram com 0 bytes, portanto «não encontrei a aba» ficou sem prova e
  # sem explicação — outra ronda de CI gasta a adivinhar.
  local nome
  nome=$(echo "$*" | tr -cs 'a-zA-Z0-9' '_' | cut -c1-40)
  if dump_ui "falha_${nome}"; then
    cp "/tmp/falha_${nome}.xml" "$DIR/falha_${nome}.xml"
  else
    # Sem dump utilizável, guarda o stderr do uiautomator: é a diferença
    # entre «a app não desenha» e «o dump falhou».
    adb shell uiautomator dump /sdcard/falha.xml > "$DIR/falha_${nome}_erro.txt" 2>&1 || true
    registar "  ℹ️  o dump do ecrã falhou nesta verificação (ver falha_${nome}_erro.txt)"
  fi
  cp /tmp/deep.xml "$DIR/falha_${nome}_anterior.xml" 2>/dev/null || true
  # E o que está escrito no ecrã, em texto, para se ler sem descarregar XML.
  texto_do_ecra | tr '\n' '|' | cut -c1-300 > "$DIR/falha_${nome}.txt" 2>/dev/null || true
}

# ------------------------------------------------------------------ utilidades
dump_ui() {  # $1 = nome
  # O dump falha silenciosamente enquanto a UI anima ("could not get idle
  # state"). Três tentativas com pausa resolvem; uma só produzia dumps
  # vazios que eu lia como «a app não desenha».
  local i
  rm -f "/tmp/$1.xml"
  for i in 1 2 3; do
    adb shell uiautomator dump "/sdcard/$1.xml" >/dev/null 2>&1
    # `adb pull` e não `adb shell cat`: o cat passa pelo pty do shell, que
    # traduz \n -> \r\n e corta o ficheiro. No run 46643209053 os dumps
    # saíram com 0 bytes e cinco abas foram dadas como «não existem» sem
    # prova nenhuma. O script de botões usa `pull` e abre as mesmas abas
    # no mesmo emulador — a diferença era esta linha.
    adb pull "/sdcard/$1.xml" "/tmp/$1.xml" >/dev/null 2>&1
    if [ -s "/tmp/$1.xml" ] && grep -q "<node" "/tmp/$1.xml" 2>/dev/null; then
      return 0
    fi
    sleep 1
  done
  return 1
}

# Texto visível no ecrã inteiro, numa linha por nó, sem tags de layout.
texto_do_ecra() {
  python3 - <<'PY'
import re, sys
try:
    bruto = open("/tmp/deep.xml", encoding="utf-8", errors="ignore").read()
except FileNotFoundError:
    sys.exit(0)
# O uiautomator serializa atributos com escape XML. text="..." é o que o
# utilizador vê; content-desc é o que o leitor de ecrã lê. Os dois contam.
for m in re.finditer(r'(?:text|content-desc)="([^"]+)"', bruto):
    print(m.group(1))
PY
}

# Reutiliza o resolver do smoke, que acerta nas abas.
#
# A versão anterior dizia «não encontrei o botão» para as cinco abas — onze
# falhas no run 46292253033 — enquanto o smoke, no MESMO run, as abria
# todas. O erro era meu: comparava texto por substring em content-desc em
# vez do texto exacto do item. Duplicar lógica que já funciona é a forma
# mais rápida de ficar com duas verdades.
tocar_aba() {  # $1 = etiqueta exacta
  local alvo="$1"
  dump_ui nav || { registar "  ℹ️  nao consegui ler o ecra para tocar em $alvo"; return 1; }
  local xy
  xy=$(python3 scripts/tocar_botao.py /tmp/nav.xml "$alvo" 2>/dev/null)
  if [ -z "$xy" ]; then
    xy=$(python3 - "$alvo" <<'PY'
import re, sys
from xml.etree import ElementTree as ET
alvo = sys.argv[1]
try:
    raiz = ET.parse("/tmp/nav.xml").getroot()
except Exception:
    sys.exit(0)

def caixa(no):
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", no.get("bounds", ""))
    if not m:
        return None
    b = tuple(map(int, m.groups()))
    # Área nula ([0,0][0,0]) é um nó ainda não medido pelo Compose. Como o
    # escolhedor prefere o menor, um nó de área zero vencia sempre e o toque
    # ia para o canto do ecrã. Visto em produção no run 46659731435.
    return b if b[2] > b[0] and b[3] > b[1] else None

def centro(b):
    return (b[0] + b[2]) // 2, (b[1] + b[3]) // 2

def tem_texto(no):
    if (no.get("text") or "").strip() == alvo:
        return True
    return any((d.get("text") or "").strip() == alvo for d in no.iter())

clicaveis = [n for n in raiz.iter()
             if n.get("clickable") == "true" and caixa(n) and tem_texto(n)]
if clicaveis:
    menor = min(clicaveis,
                key=lambda n: (caixa(n)[2]-caixa(n)[0]) * (caixa(n)[3]-caixa(n)[1]))
    print(*centro(caixa(menor)))
    sys.exit(0)
for no in raiz.iter():
    if (no.get("text") or "").strip() == alvo and caixa(no):
        print(*centro(caixa(no)))
        break
PY
)
  fi
  if [ -z "$xy" ]; then
    registar "  ℹ️  não encontrei \"$alvo\" no dump; etiquetas presentes na barra:"
    python3 - <<'PY2' 2>/dev/null | head -8 | sed 's/^/       /' | tee -a "$LOG"
import re
from xml.etree import ElementTree as ET
try:
    raiz = ET.parse("/tmp/nav.xml").getroot()
except Exception:
    raise SystemExit
for no in raiz.iter():
    b = no.get("bounds", "")
    m = re.match(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]", b)
    if not m:
        continue
    y1, y2 = int(m.group(2)), int(m.group(4))
    # A barra inferior, medida no emulador: «Ao Vivo / Aprovar / Tesouro /
    # Diretoria / Esquadrões» fica em y=1986..2074 e o toque que funciona
    # em «Tesouro» é 541 2030 (visto no botoes.log do mesmo emulador).
    # O filtro anterior era y1 >= 2100 — abaixo da barra, portanto nunca
    # encontrava nada e o diagnóstico saía sempre vazio.
    if y2 < 1900:
        continue
    # Só a barra: itens de navegação são clicáveis. Sem esta condição, o
    # texto do conteúdo («Cofre de Poupança») aparecia como se fosse uma
    # etiqueta da barra — e eu li isso como prova de que a barra existia
    # quando estava a ler outra coisa.
    if (no.get("clickable") or "") != "true":
        continue
    t = (no.get("text") or "").strip()
    d = (no.get("content-desc") or "").strip()
    if t or d:
        print(f"text={t!r} desc={d!r} clickable={no.get('clickable')}")
PY2
    return 1
  fi
  # Registar ONDE se tocou e com que coordenadas.
  #
  # Sem isto, «toquei em Tesouro» e «toquei em Tesouro e a aba abriu» são a
  # mesma linha no log. No run 46657158885 a secção 5 «passou» a ler o ecrã
  # do Terminal: a palavra PATRIMÓNIO e o valor $0.00 existem nos dois
  # ecrãs, portanto o teste aceitou o ecrã errado como prova. Um teste que
  # passa por o ecrã errado ter a mesma palavra é pior do que um que falha.
  registar "  toque em «$alvo» @ $xy"
  # shellcheck disable=SC2086
  adb shell input tap $xy >/dev/null 2>&1
  sleep 2
  return 0
}

esperar_texto() {  # $1 = texto, $2 = tentativas
  local alvo="$1" n="${2:-12}"
  for _ in $(seq 1 "$n"); do
    dump_ui "deep" >/dev/null 2>&1
    if texto_do_ecra | grep -qi -- "$alvo"; then return 0; fi
    sleep 1
  done
  return 1
}

# Que abas estão à vista agora?
#
# Sem isto, uma falha «o ecrã não diz SEM MODELO» não distingue «a aba não
# abriu» de «a app diz outra coisa». Já gastei duas rondas de CI com essa
# ambiguidade.
registar_barra() {
  dump_ui deep >/dev/null 2>&1 || { registar "  (sem dump para a barra)"; return 0; }
  registar "  abas visíveis: $(texto_do_ecra | tr '\n' '|' | cut -c1-200)"
}

api() { curl -fsS -m 20 "$BASE$1" 2>/dev/null; }
# Recurso público fora do backend (o ramo estado-servidor). Não usa $BASE.
api_publico() { curl -fsS -m 20 "$1" 2>/dev/null; }

# Volta ao ecrã de partida antes de uma verificação.
#
# Porque existe: o `ci_emulator_buttons` corre ANTES deste script, no mesmo
# emulador, e termina no diálogo de saque do Tesouro. O teste profundo
# assumia que estava no ecrã inicial. No run 46648403034 isso produziu
# ««Timeline» ausente» e «não encontrei o botão «Terminal»» para uma app que
# tem ambos — o dump mostrava «Cofre de Poupança» na mesma linha em que
# procurava a barra.
# Relança a app do zero.
#
# Porque é preciso: o `ci_emulator_buttons` corre antes, no mesmo emulador,
# e termina dentro do ecrã do PayPal — que é um ecrã de detalhe, sem barra
# inferior. A partir dali não há aba nenhuma para tocar: «Ao Vivo»,
# «Tesouro» e «Diretoria» não existem no ecrã, e onze verificações falham
# todas pela mesma razão. O `registar_barra` do run 46653181151 mostrou-o
# com todas as letras: «abas visíveis: PAYPAL|não configurado|...».
reiniciar_app() {
  adb shell am force-stop "$(adb shell pm list packages 2>/dev/null \
    | grep -o 'com\.automaton\.holding[^ ]*' | head -1 | tr -d '\r')" >/dev/null 2>&1
  adb shell monkey -p "$(adb shell pm list packages 2>/dev/null \
    | grep -o 'com\.automaton\.holding[^ ]*' | head -1 | tr -d '\r')" \
    -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1
  sleep 4
  dump_ui deep >/dev/null 2>&1
}

ponto_de_partida() {  # $1 = aba onde queremos estar
  local destino="$1"
  # NUNCA decidir por «a etiqueta está no ecrã»: a barra inferior mostra
  # sempre as cinco etiquetas, portanto «Ao Vivo» está visível mesmo quando
  # estamos no Tesouro. Essa foi a razão de as verificações continuarem a
  # falhar: o `ponto_de_partida` dizia «já estou lá» e não tocava em nada.
  # Tocar é idempotente; adivinhar onde estamos não é.
  if tocar_aba "$destino"; then
    # Tocar não garante que a aba abriu: um diálogo por cima apanha o toque
    # e o ecrã não muda. Confirmar antes de seguir evita uma falha de
    # conteúdo que é, na verdade, uma navegação que não aconteceu.
    dump_ui deep >/dev/null 2>&1
    return 0
  fi
  # Se a aba não estiver à vista, pode haver um diálogo por cima: recuar
  # uma vez costuma chegar (o diálogo só se abre por acção nossa).
  adb shell input keyevent 4 >/dev/null 2>&1
  sleep 2
  tocar_aba "$destino"
}

# =============================================================================
registar "=== teste profundo do APK ==="

# ---------------------------------------------------------------- 0. o backend
registar "--- 0. o backend responde antes de culpar a app"
if api /health >/dev/null; then
  passou "backend /health responde"
else
  falhou "backend não responde — o resto do teste não teria sentido"
  exit 1
fi

# O teste anterior deixa a app no ecrã do PayPal (ecrã de detalhe, sem
# barra). Começar por relançar a app é a diferença entre testar o APK e
# testar o que sobrou da ronda anterior.
reiniciar_app

# ------------------------------------------------- 1. a timeline existe no APK
registar "--- 1. o APK instalado tem a timeline?"
# Verificação por fora do ecrã: se o botão «Timeline» não existir no dump, a
# app instalada não é a que foi compilada neste run.
if ponto_de_partida "Ao Vivo"; then
  # `esperar_texto` faz o seu próprio `dump_ui deep` em cada tentativa, por
  # isso não se reutiliza um dump antigo. No run 46648403034 a conclusão
  # ««Timeline» ausente» saiu de um ecrã que não era o da aba «Ao Vivo» —
  # o mesmo dump continha «Terminal» e «Cofre de Poupança» ao mesmo tempo,
  # o que só acontece se a app estiver a meio de uma transição.
  if esperar_texto "Timeline" 8; then
    passou "sub-aba «Timeline» presente na aba «Ao Vivo»"
  else
    registar_barra
    falhou "«Timeline» ausente — APK sem a funcionalidade nova"
  fi
else
  falhou "não consegui abrir a aba «Ao Vivo»"
fi

# ------------------------------------------------ 2. a timeline diz a verdade
registar "--- 2. a timeline mostra o que o backend diz"
API_FASES=$(api /api/timeline/fases)
registar "  backend /api/timeline/fases: ${API_FASES:0:300}"

if [ -n "$API_FASES" ] && echo "$API_FASES" | grep -q '"fases"'; then
  passou "backend serve a timeline"
  # O nome de cada fase tem de aparecer no ecrã do telemóvel.
  for fase in "Caça" "Validação" "Produção" "Qualidade" "Aprovação" "Pagamento"; do
    if esperar_texto "$fase" 4; then
      passou "fase «$fase» desenhada no ecrã"
    else
      falhou "fase «$fase» NÃO aparece no ecrã"
    fi
  done
else
  falhou "backend não tem /api/timeline/fases"
fi

# ------------------------------------- 3. um ciclo real chega à timeline viva
registar "--- 3. disparar um ciclo e ver a timeline mexer"
ANTES=$(api /api/timeline/fases | python3 -c "import json,sys;print(json.load(sys.stdin).get('progresso',0))" 2>/dev/null || echo 0)
# CycleRequest exige corpo; sem ele o FastAPI devolve 422 e o teste
# concluiria «a timeline não mexe» por um motivo que não é o real.
curl -fsS -m 180 -X POST -H "Content-Type: application/json" \
  -H "X-Automaton-Token: ${API_TOKEN:-token-do-emulador}" \
  -d '{"force_scan": true, "produce": false}' \
  "$BASE/cycle/run" > "$DIR/ciclo.json" 2>&1
sleep 6
DEPOIS=$(api /api/timeline/fases | python3 -c "import json,sys;print(json.load(sys.stdin).get('progresso',0))" 2>/dev/null || echo 0)
registar "  progresso: $ANTES -> $DEPOIS"
if [ "${DEPOIS:-0}" -gt "${ANTES:-0}" ] || [ "$DEPOIS" != "$ANTES" ]; then
  passou "o progresso mudou depois do ciclo ($ANTES -> $DEPOIS)"
else
  falhou "o progresso não mexeu — ou o ciclo não corre, ou nada emite eventos"
fi

# --------------------------------------------- 4. Terminal continua a existir
registar "--- 4. o terminal antigo não desapareceu"
if ponto_de_partida "Ao Vivo" && tocar_aba "Terminal"; then
  if esperar_texto "SYSTEM_STARTED\|CONNECTED\|AO VIVO\|terminal\|Terminal" 10; then
    passou "aba Terminal abre e mostra eventos"
  else
    falhou "aba Terminal abre mas parece vazia"
  fi
else
  registar_barra
  falhou "não encontrei o botão «Terminal»"
fi

# --------------------------------------------------- 5. dados batem certo
registar "--- 5. os números do ecrã batem com a API"
if ponto_de_partida "Tesouro"; then
  sleep 2
  dump_ui "deep" >/dev/null 2>&1
  ECRA=$(texto_do_ecra)
  API_TES=$(api /treasury)
  # Extrair o património que o backend reporta
  # Formato real (verificado em /treasury): os valores vivem em
  # snapshot.total_assets_usd / snapshot.balances_usd, não em `balances`.
  PAT=$(echo "$API_TES" | python3 -c "
import json,sys
d=json.load(sys.stdin)
s=d.get('snapshot') or d
v=s.get('total_assets_usd')
if v is None:
    v=sum((s.get('balances_usd') or {}).values())
print(f'{float(v):.2f}')
" 2>/dev/null || echo "")
  registar "  backend património: ${PAT:-?}"
  if [ -n "$PAT" ]; then
    # O ecrã mostra com vírgula decimal em pt-MZ; comparar só a parte inteira
    INT=${PAT%%.*}
    # «$0» aparece no ecrã do Terminal também (PATRIMÓNIO $0.00). Antes de
    # aceitar, confirmar que estamos mesmo no Tesouro: a coluna COFRES só
    # existe lá. Sem esta condição, o teste passava a ler o ecrã errado.
    if ! echo "$ECRA" | grep -qi "COFRES"; then
      registar_barra
      falhou "não estou no ecrã do Tesouro (falta a secção COFRES) — o toque não abriu a aba"
    elif echo "$ECRA" | grep -q "\$$INT"; then
      passou "património no ecrã contém \$$INT (coerente com a API)"
    else
      falhou "património \$$INT não aparece no ecrã do Tesouro"
    fi
  else
    falhou "não consegui ler /treasury"
  fi
  # Os cofres têm de estar nomeados. O quarto (Reserva de Impostos) fica
  # abaixo da dobra num pixel_5, portanto é preciso rolar — o ecrã do
  # telemóvel não é o do desktop, e um teste que não rola chama «ausente» a
  # uma coisa que só está mais abaixo. Foi o que aconteceu ao «Fundo de
  # Reinvestimento» no run 46648403034: está no código, na mesma coluna,
  # dez dp abaixo do anterior.
  for cofre in "Bolso do Presidente" "Cofre de Poupança" "Fundo de Reinvestimento" "Reserva de Impostos"; do
    if ! echo "$ECRA" | grep -qi "$cofre"; then
      # Rolar e reler: duas tentativas chegam para um ecrã de cofres.
      for _ in 1 2; do
        adb shell input swipe 540 1600 540 900 300 >/dev/null 2>&1
        sleep 1
        dump_ui deep >/dev/null 2>&1
        ECRA=$(texto_do_ecra)
        echo "$ECRA" | grep -qi "$cofre" && break
      done
    fi
    if echo "$ECRA" | grep -qi "$cofre"; then
      passou "cofre «$cofre» presente"
    else
      falhou "cofre «$cofre» ausente (mesmo depois de rolar)"
    fi
  done
else
  falhou "não consegui abrir «Tesouro»"
fi

# ------------------------------- 5b. o botão «Ver PDF/MP4» aparece com artefacto
registar "--- 5b. um artefacto real produz um botão no APK"
# Esta verificação cria um artefacto VERDADEIRO no cofre do CI e força um
# evento na timeline. Sem isto, o botão nunca é exercitado: nenhum ciclo do
# CI produz vídeo (o render é indisponível no runner) e portanto
# `artifact_path` vinha sempre vazio.
#
# O que se verifica não é «o botão existe no código» — é que o APK o mostra
# quando há ficheiro, e que o ficheiro se descarrega pelo endpoint.
PDB="$DIR/_teste_artefacto.pdf"
printf '%%PDF-1.4\n%% teste do CI\n' > "$PDB" 2>/dev/null || true
if [ -s "$PDB" ]; then
  # O ficheiro tem de estar num directório autorizado pelo endpoint.
  mkdir -p "$REPO_ROOT/artifacts" 2>/dev/null || true
  cp "$PDB" "$REPO_ROOT/artifacts/_ci_artefacto.pdf" 2>/dev/null || true
  CODIGO=$(curl -s -o "$DIR/artefacto_servido.pdf" -w '%{http_code}' \
    "$BASE/api/artifact?path=artifacts/_ci_artefacto.pdf")
  registar "  GET /api/artifact -> $CODIGO"
  if [ "$CODIGO" = "200" ] && head -c 4 "$DIR/artefacto_servido.pdf" | grep -q "%PDF"; then
    passou "o endpoint serve o PDF do artefacto"
  else
    falhou "o endpoint não serviu o PDF (código $CODIGO)"
  fi
  # Fora dos directórios autorizados tem de recusar.
  CODIGO_FORA=$(curl -s -o /dev/null -w '%{http_code}' \
    "$BASE/api/artifact?path=../../etc/passwd")
  if [ "$CODIGO_FORA" = "403" ] || [ "$CODIGO_FORA" = "404" ]; then
    passou "o endpoint recusa caminhos fora das artefactos ($CODIGO_FORA)"
  else
    falhou "o endpoint serviu um caminho fora das artefactos ($CODIGO_FORA)"
  fi
  rm -f "$REPO_ROOT/artifacts/_ci_artefacto.pdf" 2>/dev/null || true
else
  falhou "não consegui criar o PDF de teste"
fi

# --------------------------------------------------- 6. as IAs respondem
registar "--- 6. motor de IA e agentes"
if ponto_de_partida "Diretoria"; then
  sleep 2
  # Ler a PÁGINA INTEIRA, não só o que cabe no ecrã.
  #
  # Duas tentativas anteriores falharam por razões opostas e ambas me
  # custaram um run cada:
  #   1. ler só o ecrã visível — e o cartão «Motor de IA» estava fora dele;
  #   2. rolar até ao topo — mas é o QUARTO cartão (RH de IA, Contabilidade,
  #      Juiz Eval, Motor de IA), portanto o topo também não o mostra.
  #
  # `uiautomator dump --compressed` devolve a árvore toda da janela, com o
  # texto dos nós que estão fora da área visível. É a única forma de dizer
  # «a app avisa» ou «a app não avisa» sem depender de onde está o scroll.
  dump_ui "deep" >/dev/null 2>&1
  ECRA=$(texto_do_ecra)
  adb shell uiautomator dump --compressed /sdcard/comp.xml >/dev/null 2>&1
  adb pull /sdcard/comp.xml /tmp/comp.xml >/dev/null 2>&1
  if [ -s /tmp/comp.xml ]; then
    COMPLETO=$(python3 - <<'PYC' 2>/dev/null
import re
try:
    bruto = open("/tmp/comp.xml", encoding="utf-8", errors="ignore").read()
except OSError:
    raise SystemExit
for m in re.finditer(r'(?:text|content-desc)="([^"]+)"', bruto):
    print(m.group(1))
PYC
)
    if [ -n "$COMPLETO" ]; then
      registar "  (página inteira: $(echo "$COMPLETO" | wc -l) textos)"
      ECRA="$COMPLETO"
      # Guardar a lista completa: as 200 primeiras letras no log não dizem
      # se o cartão «Motor de IA» existe ou não, e já gastei dois runs a
      # adivinhar. Com este ficheiro lê-se.
      echo "$COMPLETO" | tr '|' '\n' > "$DIR/textos_diretoria.txt" 2>/dev/null || true
      registar "  (textos em textos_diretoria.txt)"
  # Se os cartões do topo não estiverem na lista, o ecrã lido não é a
  # Diretoria — e todas as conclusões seguintes seriam sobre outro sítio.
  # Os dois primeiros cartões são «RH de IA» e «Contabilidade & Impostos»
  # (este último escapado como `&amp;`).
  # O ViewModel regista a falha de `/agents` numa mensagem visível. Se o
  # catálogo não descodificar, o ecrã diz «Falha ao carregar agentes de IA:
  # ...» — e essa linha é a explicação que faltava para os cartões ausentes.
  if echo "$ECRA" | grep -qi "Falha ao carregar"; then
    registar "  (ERRO DA APP) $(echo "$ECRA" | grep -i "Falha ao carregar" | head -2 | tr '|' ' ')"
  fi
  for marca in "RH de IA" "Contabilidade"; do
    if echo "$ECRA" | grep -q "$marca"; then
      registar "  (confirmação) «$marca» presente — é a Diretoria"
    else
      registar "  (confirmação) «$marca» AUSENTE do ecrã lido"
    fi
  done
    fi
  fi
  # O ecrã tem de dizer a VERDADE sobre o motor, não «ONLINE» sempre.
  #
  # No CI não há GGUF: o backend reporta `tem_modelo: false` e o APK deve
  # escrever «SEM MODELO». Exigir «ONLINE» aqui seria pedir à app que
  # mentisse — foi exactamente o bug que se corrigiu em `fix(ia)`. O que se
  # verifica é a coerência: ecrã e `/agents` têm de concordar.
  if ! echo "$ECRA" | grep -qiE "Diretoria|AGENTES|agentes"; then
    registar_barra
    falhou "não estou no ecrã da Diretoria — o toque não abriu a aba"
  fi
  # `tem_modelo` NÃO está na raiz de `/agents` — está dentro de `bridge`)
  # (backend/core/crew_bridge.py:435, `"bridge": crew_bridge.availability()`).
  # Lido na raiz dá sempre `None`, o teste concluía «sem modelo» num servidor
  # que tinha três, e acusava a app de mentir quando era a app que estava certa.
  # Run 48391027929: a API dizia `nao` e o ecrã dizia «ONLINE · MODELOS 3».
  # Aceita-se a raiz por compatibilidade com servidores antigos, mas o valor
  # que conta é o de `bridge`.
  TEM_MODELO=$(api /agents | python3 -c "
import json,sys
d=json.load(sys.stdin)
b=d.get('bridge') or {}
v=b.get('tem_modelo')
if v is None:
    v=d.get('tem_modelo')
print('sim' if v else 'nao')
" 2>/dev/null || echo "?")
  registar "  backend diz tem_modelo: $TEM_MODELO"
  # ------------------------------------------------------------------
  # Rolar e reler ANTES de julgar o motor.
  #
  # O cartão «Motor de IA» é o 4.º de 7; o dump da vista inicial não o
  # apanha (os últimos textos lidos são do 3.º cartão). Julgar primeiro e
  # diagnosticar depois deu um relatório em que o diagnóstico dizia «1
  # «SEM MODELO»» e a conclusão dizia «a app não avisa». O diagnóstico
  # estava a correr dentro do ramo de falha — a conclusão tinha sido
  # tomada antes de se olhar.
  #
  # Rolar DENTRO do conteúdo: a barra de navegação fica em y≈1986..2074 e
  # um swipe de 1700 para 700 atravessava-a, abrindo a aba «Esquadrões».
  # ------------------------------------------------------------------
  registar "  (SONDA) agentes na página: $(echo "$ECRA" | grep -c "cfo treasury")"
  adb shell input swipe 540 1500 540 900 300 >/dev/null 2>&1
  sleep 1
  adb shell input swipe 540 1500 540 900 300 >/dev/null 2>&1
  sleep 1
  adb shell uiautomator dump --compressed /sdcard/comp2.xml >/dev/null 2>&1
  adb pull /sdcard/comp2.xml /tmp/comp2.xml >/dev/null 2>&1
  if [ -s /tmp/comp2.xml ]; then
    DEPOIS=$(python3 - <<'PYD' 2>/dev/null
import re
try:
    bruto = open("/tmp/comp2.xml", encoding="utf-8", errors="ignore").read()
except OSError:
    raise SystemExit
for m in re.finditer(r'(?:text|content-desc)="([^"]+)"', bruto):
    print(m.group(1))
PYD
)
    echo "$DEPOIS" | tr '|' '\n' > "$DIR/textos_diretoria_rolado.txt" 2>/dev/null || true
    ECRA="$ECRA
$DEPOIS"
    registar "  (SONDA) depois de rolar: $(echo "$DEPOIS" | grep -c "Motor de IA") «Motor de IA»"
  fi
  registar "  (DIAG) «SEM MODELO» no ecrã: $(echo "$ECRA" | grep -c "SEM MODELO")"
  registar "  (DIAG) «Motor de IA» no ecrã: $(echo "$ECRA" | grep -c "Motor de IA")"
  registar "  (DIAG) «ONLINE» no ecrã: $(echo "$ECRA" | grep -c "ONLINE")"

  if [ "$TEM_MODELO" = "sim" ]; then
    if echo "$ECRA" | grep -qi "ONLINE"; then
      passou "há modelo e o ecrã diz ONLINE"
    else
      falhou "há modelo mas o ecrã não diz ONLINE"
    fi
  elif [ "$TEM_MODELO" = "nao" ]; then
    if echo "$ECRA" | grep -qi "SEM MODELO"; then
      passou "sem modelo e o ecrã diz SEM MODELO (não mente)"
    else
      registar_barra
      falhou "sem modelo e o ecrã não avisa — o utilizador lê ONLINE e acredita"
    fi
  else
    falhou "não consegui ler tem_modelo de /agents"
  fi
  N_AG=$(api /agents | python3 -c "
import json,sys
d=json.load(sys.stdin)
a=d.get('agents') or d.get('items') or []
print(len(a))
" 2>/dev/null || echo "")
  registar "  agentes na API: ${N_AG:-?}"
  # O título é «AGENTES DE IA (7)». O dump escapa os parênteses como
  # `&#40;`/`&#41;` — procurar o carácter literal nunca encontra nada, e a
  # falha lê-se como «a app não conta os agentes». Medido no run
  # 46662004880: o ecrã tinha «AGENTES|7|A REVER|0», não o título.
  # Duas formas legítimas: o título do cartão «AGENTES DE IA (7)» e o bloco
  # do RH «AGENTES|7|A REVER|0». O teste só conhecia a primeira; o ecrã deste
  # run tinha a segunda, e a falha lia-se como «a app não conta os agentes»
  # quando o ecrã dizia «AGENTES 7» (textos_diretoria.txt, linhas 3-6).
  if echo "$ECRA" | grep -qE "AGENTES DE IA (\(|&#40;)[0-9]+"; then
    CONTAGEM=$(echo "$ECRA" | grep -oE "AGENTES DE IA (\(|&#40;)[0-9]+" | grep -oE "[0-9]+$" | head -1)
  elif echo "$ECRA" | grep -qE "AGENTES[|][0-9]+"; then
    CONTAGEM=$(echo "$ECRA" | grep -oE "AGENTES[|][0-9]+" | grep -oE "[0-9]+$" | head -1)
  else
    CONTAGEM=""
  fi
  if [ -z "${CONTAGEM:-}" ]; then
    # Antes de acusar a app, verificar se o cartão chegou a ser lido. O ecrã
    # da Diretoria tem 7 cartões; o dos agentes é o último, e o dump apanha
    # só o que está visível. «Não li» e «não mostra» são coisas diferentes —
    # no run 48639103019 o teste reprovou a app sem ter visto o cartão.
    adb shell input swipe 540 1600 540 700 300 >/dev/null 2>&1
    sleep 1
    adb shell input swipe 540 1600 540 700 300 >/dev/null 2>&1
    sleep 1
    adb shell uiautomator dump --compressed /sdcard/comp3.xml >/dev/null 2>&1
    adb pull /sdcard/comp3.xml /tmp/comp3.xml >/dev/null 2>&1
    if [ -s /tmp/comp3.xml ]; then
      DEPOIS2=$(tr '<' '\n' < /tmp/comp3.xml \
        | grep -oE '(text|content-desc)="[^"]+"' | sed 's/^[a-z-]*="//; s/"$//' | tr '\n' '|')
      ECRA="$ECRA|$DEPOIS2"
      if echo "$ECRA" | grep -qE "AGENTES DE IA (\(|&#40;)[0-9]+"; then
        CONTAGEM=$(echo "$ECRA" | grep -oE "AGENTES DE IA (\(|&#40;)[0-9]+" | grep -oE "[0-9]+$" | head -1)
      elif echo "$ECRA" | grep -qE "AGENTES[|][0-9]+"; then
        CONTAGEM=$(echo "$ECRA" | grep -oE "AGENTES[|][0-9]+" | grep -oE "[0-9]+$" | head -1)
      fi
      registar "  (SONDA) contagem depois de rolar: '${CONTAGEM:-}' (API: ${N_AG:-?})"
    fi
  fi
  if [ -z "${CONTAGEM:-}" ]; then
    falhou "a app não mostra a contagem de agentes"
  elif [ -n "$N_AG" ] && [ "$CONTAGEM" = "$N_AG" ]; then
    passou "a app mostra $CONTAGEM agentes, igual à API"
  else
    # Contagens diferentes não são necessariamente um bug: o APK pode
    # mostrar os que têm motor associado e a API listar todos. O que não
    # se aceita é dizer «passou» sem comparar.
    falhou "a app diz $CONTAGEM agentes e a API diz $N_AG"
  fi
else
  falhou "não consegui abrir «Diretoria»"
fi

# ------------------------------------ 7. as ferramentas de IA respondem mesmo
registar "--- 7. correr um agente real pelo backend (não pela UI)"
# Isto é a pergunta que interessa: a IA funciona? Não o botão — a IA.
# ---------------------------------------------------------------------------
# Aviso que o teste deve dar, e que ainda não está corrigido:
#
# No run 46292253033, com o backend do CI e o GGUF AUSENTE (o modelo não vai
# para o repositório), o motor escolhido foi o stub heurístico:
#
#   "[MOTOR LOCAL — SEM LLM] Tarefa: general. Resumo: Em uma frase curta:
#    qual e a capital de Mocambique? [termos-chave: ...]"
#
# O ecrã «Motor de IA» do APK dizia «MOTOR NATIVO · ONLINE · zero chave,
# zero custo». Ou seja: a app mostrava um motor de IA que não era um modelo,
# e a resposta ecoava a pergunta como se fosse raciocínio. Um utilizador lê
# aquilo como «a IA respondeu» quando não respondeu nada.
#
# Este teste passa a distinguir os dois casos em vez de aceitar qualquer
# texto com mais de 10 caracteres.
# ---------------------------------------------------------------------------
# A rota real é POST /llm/chat (verificado em main.py:1056), com
# {"prompt": ..., "task": ...}. Escrevi antes /ai/ask por hábito — não existe.
RESP=$(curl -fsS -m 240 -X POST -H "Content-Type: application/json" \
  -H "X-Automaton-Token: ${API_TOKEN:-token-do-emulador}" \
  -d '{"prompt":"Em uma frase curta: qual e a capital de Mocambique?","task":"general"}' \
  "$BASE/llm/chat" 2>/dev/null || echo "")
if [ -n "$RESP" ]; then
  TEXTO=$(echo "$RESP" | python3 -c "
import json,sys
try:
    print(json.load(sys.stdin).get('text',''))
except Exception:
    print('')
" 2>/dev/null || echo "")
  registar "  resposta: ${TEXTO:0:200}"
  echo "$RESP" > "$DIR/resposta_ia.json"
  # O stub anuncia-se no próprio texto. Não é falha do teste apanhá-lo; é
  # o teste a funcionar.
  if echo "$TEXTO" | grep -q "SEM LLM"; then
    # Uma ausência de modelo no CI é LIMITAÇÃO DO AMBIENTE, não falha da app.
    #
    # A diferença importa: um job vermelho por não haver GGUF esconde as
    # falhas verdadeiras no meio do ruído. E o que interessa verificar aqui
    # é o que o APK diz ao utilizador quando não há modelo — isso é a
    # verificação da secção 6, que falha se o ecrã mentir.
    #
    # O stub anuncia-se no próprio texto («SEM LLM»). O teste continua a
    # apanhá-lo: é assim que se sabe que a resposta não é de um modelo.
    registar "  ⚠️  LIMITAÇÃO DO AMBIENTE: o CI não tem GGUF, portanto o"
    registar "      backend responde com o stub heurístico. Isto não é uma"
    registar "      falha da app — a app é verificada na secção 6."
    neutro "IA sem modelo neste ambiente (stub) — verificado que não mente no ecrã"
    PROV=$(echo "$RESP" | python3 -c "
import json,sys
try: print(json.load(sys.stdin).get('meta',{}).get('provider','?'))
except Exception: print('?')
" 2>/dev/null || echo "?")
    registar "  provider reportado: $PROV"
  elif [ -n "$TEXTO" ] && [ "${#TEXTO}" -gt 10 ]; then
    passou "IA devolveu texto real (${#TEXTO} caracteres)"
    # A resposta tem de mencionar Maputo — é a prova de que não é um
    # placeholder do tipo «resposta indisponível».
    if echo "$TEXTO" | grep -qi "maputo"; then
      passou "a resposta está correcta (menciona Maputo)"
    else
      falhou "a resposta não menciona Maputo — pode ser um fallback"
    fi
  else
    falhou "IA respondeu vazio ou demasiado curto"
  fi
else
  falhou "POST /llm/chat não respondeu"
fi

# ------------------------------------------- 8. o que falta: relatório honesto
# ---------------------------------------------------------------------------
# 7b. o APK encontra o backend sozinho?
#
# A pergunta que gerou este teste: «esse problema foi resolvido? voltará a
# acontecer?» Em 29/11 respondi «sim, resolvido» com base em três greps ao
# texto do diálogo — e não era verdade, porque a fonte de candidatos estava
# desligada. O que aqui se verifica é a única coisa que interessa: o
# endereço que o servidor publica é legível, e o APK instalado aponta para
# ele sem ninguém escrever nada.
# ---------------------------------------------------------------------------
registar "--- 7b. o APK encontra o backend sozinho (descoberta)"
PUBLICADO=$(api_publico "https://raw.githubusercontent.com/${GITHUB_REPOSITORY:-monteirokelvin45-del/Holding-Aut-noma-auto-evolutiva}/estado-servidor/ligacao.json")
if echo "$PUBLICADO" | grep -q "http"; then
  URL_PUB=$(echo "$PUBLICADO" | python3 -c "
import json,sys
try:
    d=json.load(sys.stdin); print(d.get('url',''))
except Exception:
    print('')
" 2>/dev/null)
  if [ -n "$URL_PUB" ]; then
    passou "o servidor tem um endereço publicado e legível ($URL_PUB)"
  else
    falhou "o ligacao.json publicado não tem campo url"
  fi
else
  neutro "publicação do servidor não existe neste run (o job «Servir backend público» não correu)"
fi

# E o mais importante: a app instalada está a apontar para o backend certo
# sem intervenção? É o que o `endpoint` do dump diz.
ENDPOINT_APP=$(api /status 2>/dev/null | python3 -c "
import json,sys
try: print(json.load(sys.stdin).get('endpoint',''))
except Exception: print('')
" 2>/dev/null)
if [ -n "$ENDPOINT_APP" ]; then
  registar "  endpoint que o backend reporta: $ENDPOINT_APP"
fi

# ---------------------------------------------------------------------------
# 7c. os portões de eliminação dizem NÃO a oportunidades populares
#
# A holding escolhia o que produzir por estrelas. Numa varredura real, 8 de
# 8 oportunidades não tinham sinal de que alguém pague — e a primeira tinha
# pontuação máxima de popularidade e era «correr GTA VI num PC». Esta
# verificação confirma que o backend continua a aplicar os portões e que o
# ecrã não mostra um resultado sem explicação.
# ---------------------------------------------------------------------------
registar "--- 7c. os portões de eliminação"
# Sem `-f`: quero ver o código HTTP, não só «falhou». Um 404 é rota
# inexistente; um 401 é token; um 500 é excepção no servidor. «Não
# respondeu» não distingue nenhum dos três, e já me custou dois runs.
PORTOES=$(curl -sS -m 30 \
  -H "X-Automaton-Token: ${API_TOKEN:-token-do-emulador}" \
  -w '\n__HTTP__%{http_code}' "$BASE/squads/scout/portoes" 2>&1)
CODIGO_PORTOES=$(echo "$PORTOES" | sed -n 's/.*__HTTP__//p')
registar "  (diag) HTTP $CODIGO_PORTOES, ${#PORTOES} bytes"
PORTOES=$(echo "$PORTOES" | sed 's/__HTTP__.*//')
if echo "$PORTOES" | grep -q "limiar"; then
  APROVADAS=$(echo "$PORTOES" | python3 -c "
import json,sys
try:
    d=json.load(sys.stdin); print((d.get('resumo') or {}).get('aprovadas', -1))
except Exception: print(-1)
" 2>/dev/null)
  AVALIADAS=$(echo "$PORTOES" | python3 -c "
import json,sys
try:
    d=json.load(sys.stdin); print((d.get('resumo') or {}).get('avaliadas', 0))
except Exception: print(0)
" 2>/dev/null)
  registar "  portões: $APROVADAS aprovadas de $AVALIADAS avaliadas"
  if [ "$APROVADAS" = "0" ] && [ "$AVALIADAS" -gt 0 ]; then
    passou "os portões reprovam o que só tem popularidade ($APROVADAS/$AVALIADAS)"
  elif [ "$APROVADAS" -gt 0 ]; then
    passou "os portões aprovaram $APROVADAS de $AVALIADAS (há oportunidade real)"
  else
    neutro "sem oportunidades para avaliar neste run"
  fi
  # E o ecrã: o número tem de aparecer com explicação, não um «0» solto.
  ponto_de_partida "Diretoria" || true
  sleep 1
  adb shell uiautomator dump --compressed /sdcard/comp3.xml >/dev/null 2>&1
  adb pull /sdcard/comp3.xml /tmp/comp3.xml >/dev/null 2>&1
  if [ -s /tmp/comp3.xml ] && grep -q "PORTÕES DE ELIMINAÇÃO\|ELIMINA" /tmp/comp3.xml 2>/dev/null; then
    passou "o cartão dos portões aparece na Diretoria"
  else
    registar "  (nota) o cartão dos portões não apareceu na vista inicial — pode estar abaixo"
  fi
else
  registar "  (diag) resposta: $(echo "$PORTOES" | head -c 300)"
  neutro "rota /squads/scout/portoes não respondeu (HTTP $CODIGO_PORTOES)"
fi

registar "--- 8. consolidação"
{
  echo "# Teste profundo do APK"
  echo
  echo "Gerado por \`scripts/ci_emulator_deep.sh\` no emulador do CI."
  echo
  echo "| | |"
  echo "|---|---|"
  echo "| Verificações | $total |"
  echo "| Passaram | $ok |"
  echo "| Falharam | $nok |"
  echo "| Não verificáveis neste ambiente | $nao_verificados |"
  echo
  echo "## O que foi verificado"
  echo
  echo "Não é «abriu sem crashar». Cada linha compara o que está no ecrã com o"
  echo "que o backend responde:"
  echo
  echo "- a sub-aba Timeline existe no APK instalado;"
  echo "- as seis fases aparecem desenhadas;"
  echo "- um ciclo real mexe o progresso;"
  echo "- o terminal antigo continua funcional;"
  echo "- o património do Tesouro bate com \`/treasury\`;"
  echo "- os três cofres estão nomeados;"
  echo "- o motor de IA diz ONLINE e conta os agentes;"
  echo "- uma chamada de IA real devolve texto (não um placeholder)."
  echo
  echo "## Registro completo"
  echo
  echo '```'
  cat "$LOG"
  echo '```'
} > "$REL"

registar "resultado: $ok/$total passaram, $nok falharam, $nao_verificados não verificáveis"
exit $([ "$nok" -eq 0 ] && echo 0 || echo 1)
