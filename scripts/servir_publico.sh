#!/usr/bin/env bash
# =============================================================================
# Backend público para testar o APK — sem computador nenhum.
#
# O problema: o Presidente só tem telemóvel. Todas as instruções anteriores
# assumiam um PC na mesma Wi-Fi. Não servem.
#
# A solução: o backend corre num runner do GitHub (grátis, repo público =
# minutos ilimitados) e expõe-se por um túnel Cloudflare. O telemóvel liga-se
# a um URL https:// público, de qualquer rede — Wi-Fi ou dados móveis.
#
# O que este script faz:
#   1. instala as dependências do backend;
#   2. arranca o backend em 127.0.0.1:8000 (só o túnel lhe chega);
#   3. abre o túnel e extrai o URL trycloudflare.com;
#   4. imprime um bloco com URL + token, pronto a copiar para o APK;
#   5. fica vivo até ao limite de tempo, a servir;
#   6. ao sair, guarda o estado onde lhe disserem.
#
# Uso:
#   bash scripts/servir_publico.sh <minutos> [url_do_artefacto_de_estado]
#
# Variáveis: API_ACCESS_TOKEN (obrigatória para escritas), PORT.
# =============================================================================
set -uo pipefail

MINUTOS="${1:-55}"
DESTINO_ESTADO="${2:-}"
PORTA="${PORT:-8000}"
TOKEN="${API_ACCESS_TOKEN:-}"

RAIZ="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$RAIZ" || exit 1

# A saída tem de aparecer imediatamente: no Actions os logs são lidos ao vivo
# e um bloco em buffer chega depois de o utilizador já ter desistido.
export PYTHONUNBUFFERED=1

# ------------------------------------------------------------------ 0. falhas
# Uma falha do servidor tem de ser legível de QUALQUER lado.
#
# Motivo concreto: o job «Servir backend público» falhou em 71 s no run
# 47634803386 e eu não consegui ler o log. Os logs do runner são servidos de
# `productionresultssa18.blob.core.windows.net`, que o sandbox de
# desenvolvimento não alcança; no telemóvel é preciso abrir a interface do
# GitHub, escolher o run, abrir o job e expandir o passo — e às vezes o log
# expira antes disso. Resultado: um job vermelho que não diz porquê.
#
# Esta função publica o motivo no ramo `estado-servidor`, num ficheiro com nome
# estável ao lado do `ligacao.json`. Lê-se com um pedido HTTP, de qualquer
# sítio, sem interface nenhuma.
publicar_falha() {
  local motivo="$1"
  echo "FALHA: $motivo"
  if [ -z "${GITHUB_REPOSITORY:-}" ] || [ -z "${GH_TOKEN:-}" ]; then
    return 0
  fi
  (
    cd /tmp && rm -rf pub_falha && mkdir pub_falha && cd pub_falha
    git init -q -b estado-servidor
    python3 - "$motivo" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" <<'PYJSON' > falha_servidor.json
import json, sys, os, platform, shutil
motivo, quando = sys.argv[1], sys.argv[2]
print(json.dumps({
    "ok": False,
    "motivo": motivo,
    "quando": quando,
    "run": os.environ.get("GITHUB_RUN_ID", ""),
    "python": platform.python_version(),
    "cloudflared": shutil.which("cloudflared") or "ausente",
}, ensure_ascii=False, indent=2))
PYJSON
    git add falha_servidor.json
    git -c user.name="automaton-servidor" -c user.email="servidor@ai-automaton-corp" \
        commit -q -m "falha do servidor: $motivo" || return 0
    git push -q -f "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" \
        estado-servidor 2>/dev/null \
      || echo "AVISO: não consegui publicar a falha em estado-servidor"
  ) || true
}

echo "==============================================================="
echo "  Backend público da holding"
echo "==============================================================="

# ---------------------------------------------------------------- 1. deps
if ! python3 -c "import fastapi, uvicorn" >/dev/null 2>&1; then
  echo "a instalar dependências..."
  python3 -m pip install --quiet \
    "fastapi==0.115.6" "uvicorn[standard]==0.34.0" "pydantic==2.10.4" \
    "PyYAML==6.0.2" "httpx==0.28.1" "websockets==12.0" || {
      echo "ERRO: falha a instalar dependências"; exit 1; }
fi
# websockets NÃO é opcional: sem ele o /ws/live responde 404 e a aba «Ao Vivo»
# do APK fica em pausa com um erro que parece de rede.
python3 -c "import websockets" 2>/dev/null || {
  echo "ERRO: websockets ausente — /ws/live daria 404"; exit 1; }
echo "dependências ok"

# ---------------------------------------------------------------- 2. cofre
# Cofre descartável: os testes podem decidir sem mexer no estado real.
mkdir -p vault_data
echo "cofre: $(ls vault_data/*.json 2>/dev/null | wc -l) ficheiro(s)"

# ---------------------------------------------------------------- 3. backend
echo "a arrancar o backend em 127.0.0.1:$PORTA ..."
python3 -m uvicorn backend.main:app \
  --host 127.0.0.1 --port "$PORTA" --log-level info \
  > /tmp/backend_publico.log 2>&1 &
BACKEND_PID=$!

for _ in $(seq 1 40); do
  if curl -fsS "http://127.0.0.1:$PORTA/health" >/dev/null 2>&1; then break; fi
  sleep 1
done
if ! curl -fsS "http://127.0.0.1:$PORTA/health" >/dev/null 2>&1; then
  echo "ERRO: o backend não respondeu em 40 s. Últimas linhas:"
  tail -30 /tmp/backend_publico.log
  ULTIMA=$(grep -iE "error|erro|traceback|exception" /tmp/backend_publico.log | tail -1 || true)
  publicar_falha "backend não respondeu em 40 s: ${ULTIMA:-sem erro no log}"
  exit 1
fi
echo "backend a responder"

# ---------------------------------------------------------------- 4. túnel
if ! command -v cloudflared >/dev/null 2>&1; then
  echo "a descarregar cloudflared..."
  URL_BIN="https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64"
  if ! curl -fsSL --retry 3 -o /tmp/cloudflared "$URL_BIN"; then
    publicar_falha "não consegui descarregar o cloudflared de github releases"
    exit 1
  fi
  chmod +x /tmp/cloudflared
  export PATH="/tmp:$PATH"
fi
cloudflared --version 2>&1 | head -1

echo "a abrir o túnel..."
cloudflared tunnel --url "http://127.0.0.1:$PORTA" --no-autoupdate \
  > /tmp/tunel.log 2>&1 &
TUNEL_PID=$!

URL_PUBLICO=""
for _ in $(seq 1 60); do
  URL_PUBLICO=$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' /tmp/tunel.log 2>/dev/null | head -1 || true)
  [ -n "$URL_PUBLICO" ] && break
  sleep 1
done

if [ -z "$URL_PUBLICO" ]; then
  echo "ERRO: o túnel não anunciou um URL em 60 s. Log:"
  tail -20 /tmp/tunel.log
  ULTIMA=$(grep -iE "error|erro|failed|denied" /tmp/tunel.log | tail -1 || true)
  kill "$BACKEND_PID" "$TUNEL_PID" 2>/dev/null
  publicar_falha "túnel sem URL em 60 s: ${ULTIMA:-log vazio}"
  exit 1
fi

# ---------------------------------------------------------------- 5. provar
# PROVAR, e não desistir. Antes isto dava até 60 s e depois SEGUIA NA MESMA,
# com um AVISO. Resultado medido no run 47637536418: o túnel anunciou
# `racing-dozen-created-praise.trycloudflare.com`, o script publicou-o, e todos
# os pedidos a esse endereço devolveram **530** do Cloudflare — o DNS do túnel
# ainda não propagava. A sonda, que já esperava pelo servidor, testou o backend
# e reportou «HTTP 530». Publicar um endereço que não serve é pior do que não
# publicar nenhum: o APK fica com um endereço que parece bom e não funciona.
#
# Agora: até 150 s (o DNS do trycloudflare pode levar mais de dois minutos), e
# se continuar a não dar 200, FALHA em vez de publicar uma mentira.
echo "a confirmar que o túnel serve mesmo (até 150 s)..."
CODIGO="000"
for tentativa in $(seq 1 50); do
  CODIGO=$(curl -s -o /dev/null -w "%{http_code}" --max-time 10 \
    "$URL_PUBLICO/health" 2>/dev/null || echo "000")
  if [ "$CODIGO" = "200" ]; then
    echo "túnel a servir (tentativa $tentativa)"
    break
  fi
  sleep 3
done
if [ "$CODIGO" != "200" ]; then
  echo "ERRO: o túnel anunciou-se mas não serve (HTTP $CODIGO em 150 s)."
  echo "      Últimas linhas do túnel:"
  tail -20 /tmp/tunel.log || true
  kill "$TUNEL_PID" "$BACKEND_PID" 2>/dev/null
  publicar_falha "túnel anunciado ($URL_PUBLICO) mas HTTP $CODIGO em 150 s — DNS não propagou ou o cloudflared foi bloqueado"
  exit 1
fi

# ---------------------------------------------------------------- 6. entregar
TOKEN_ENTREGA="${TOKEN:-$(python3 -c 'import secrets;print(secrets.token_urlsafe(18))')}"

echo
echo "==============================================================="
echo "  LIGA O TELEMÓVEL A ISTO"
echo "==============================================================="
echo "  Endereço:  $URL_PUBLICO"
echo "  Token:     $TOKEN_ENTREGA"
echo
echo "  Abre o APK e escreve os dois no ecrã «Ligar ao backend»."
echo "  Funciona em Wi-Fi ou em dados móveis — é https público."
echo "  O backend está vivo por $MINUTOS minutos."
echo "==============================================================="

# Ficheiro para o artefacto e para o resumo do run (o utilizador lê no telemóvel)
{
  echo "URL=$URL_PUBLICO"
  echo "TOKEN=$TOKEN_ENTREGA"
  echo "MINUTOS=$MINUTOS"
  echo "INICIADO=$(date -u +%Y-%m-%dT%H:%M:%SZ)"
} > /tmp/ligacao.env
cat /tmp/ligacao.env

# Publicar o URL IMEDIATAMENTE, não só no fim.
# Defeito corrigido: a primeira versão só gravava o ramo no fim do run, o que
# obrigava a esperar os minutos todos para saber o endereço. Um endereço que
# só se conhece no fim não serve para nada — o utilizador quer ligar-se já.
if [ -n "${GITHUB_REPOSITORY:-}" ] && [ -n "${GH_TOKEN:-}" ]; then
  (
    cd /tmp && rm -rf pub_estado && mkdir pub_estado && cd pub_estado
    git init -q -b estado-servidor
    {
      echo "# Ligação ao APK"
      echo
      echo "Endereço: $URL_PUBLICO"
      echo
      echo "Token: $TOKEN_ENTREGA"
      echo
      echo "Válido até: $(date -u -d "+$MINUTOS minutes" +%H:%MZ 2>/dev/null || echo "$MINUTOS min")"
    } > README.md
    # Ficheiro estável, com o mesmo nome em cada arranque.
    #
    # Porquê um JSON além do README: o README é para humanos, este é para a
    # app. O nome do ficheiro nunca muda, portanto o endereço que o APK lê
    # (`raw.githubusercontent.com/.../estado-servidor/ligacao.json`) é sempre
    # o mesmo — é o *conteúdo* que muda quando o túnel renasce com outro nome.
    # Sem isto a app tinha de saber ler texto em português para descobrir um
    # URL, que é frágil e já obrigou a três regex.
    python3 - "$URL_PUBLICO" "$TOKEN_ENTREGA" "$MINUTOS" <<'PYJSON' > ligacao.json
import json, sys, datetime
url, token, minutos = sys.argv[1], sys.argv[2], sys.argv[3]
agora = datetime.datetime.now(datetime.timezone.utc)
print(json.dumps({
    "url": url,
    "token_publico": token,
    "valido_ate": (agora + datetime.timedelta(minutes=int(minutos)))
        .strftime("%Y-%m-%dT%H:%M:%SZ"),
    "publicado_em": agora.strftime("%Y-%m-%dT%H:%M:%SZ"),
    "aviso": "morre quando o processo do tunel terminar",
}, indent=2))
PYJSON
    git add -A
    git -c user.email=ci@automaton -c user.name=ci commit -q -m "ligacao $URL_PUBLICO" || true
    git push -f "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" estado-servidor >/dev/null 2>&1 \
      && echo "URL publicado no ramo estado-servidor" \
      || echo "AVISO: não consegui publicar o URL no ramo (o resumo do run continua a ter)"
  ) &
fi

# QR no terminal, se houver biblioteca (útil para digitalizar com a câmara)
python3 - <<PY 2>/dev/null || true
try:
    import qrcode
    qr = qrcode.QRCode(border=1)
    qr.add_data("$URL_PUBLICO")
    qr.make(fit=True)
    for linha in qr.get_matrix():
        print("".join("██" if c else "  " for c in linha))
except Exception:
    pass
PY

# ---------------------------------------------------------------- 7. servir
FIM=$(( $(date +%s) + MINUTOS * 60 ))
while [ "$(date +%s)" -lt "$FIM" ]; do
  if ! kill -0 "$BACKEND_PID" 2>/dev/null; then
    echo "ERRO: o backend caiu. Últimas linhas:"
    tail -40 /tmp/backend_publico.log
    break
  fi
  if ! kill -0 "$TUNEL_PID" 2>/dev/null; then
    echo "ERRO: o túnel caiu."
    tail -20 /tmp/tunel.log
    break
  fi
  sleep 15
done

# ---------------------------------------------------------------- 8. fechar
echo "a encerrar..."
kill "$TUNEL_PID" 2>/dev/null
kill "$BACKEND_PID" 2>/dev/null
sleep 2

if [ -n "$DESTINO_ESTADO" ]; then
  echo "a guardar o estado em $DESTINO_ESTADO"
  mkdir -p /tmp/estado_saida && cp vault_data/*.json /tmp/estado_saida/ 2>/dev/null || true
fi

echo "fim."
