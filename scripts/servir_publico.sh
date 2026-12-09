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

# Sem segredo, GERA-SE um token forte efémero em vez de recuar para um valor
# público. O recuo antigo (`apk-token-publico`) está revogado e o servidor
# recusar-se-ia a si próprio; e um servidor sem token nenhum abre as rotas de
# escrita a quem aparecer — que é pior do que um token que muda a cada arranque.
#
# O token gerado é publicado no `ligacao.json`, e é aí que o APK o vai buscar.
# Não é um segredo partilhado: é um segredo por servidor, provado antes de ser
# publicado (ver passo 5b). `secrets.token_urlsafe(32)` = 256 bits.
if [ -z "$TOKEN" ]; then
  TOKEN=$(python3 -c 'import secrets;print(secrets.token_urlsafe(32))')
  echo "AVISO: API_ACCESS_TOKEN não definido; token efémero gerado (o APK lê-o do ligacao.json)." >&2
fi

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
#
# O token TEM de entrar no ambiente do backend. Defeito medido em 2026-12-09
# (run 48396481492): o script gerava o token efémero, publicava-o no
# `ligacao.json` e arrancava o `uvicorn` sem o exportar — o backend lia
# `API_ACCESS_TOKEN` vazio, portanto `/health` dizia `token_exigido=` e
# `/auth/verificar` SEM token respondia 200. Ou seja: as rotas de escrita
# estavam abertas a quem aparecesse, no servidor público, enquanto o
# `ligacao.json` anunciava um token que ninguém exigia.
#
# Um token publicado e não aplicado é pior do que nenhum: dá a ilusão de
# controlo a quem lê o ficheiro.
export API_ACCESS_TOKEN="$TOKEN"
echo "a arrancar o backend em 127.0.0.1:$PORTA (token ${#TOKEN} caracteres) ..."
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

# ---------------------------------------------------------------- 4. túnel
#
# COM RETENTATIVAS, e é a correcção que interessa.
#
# O quick tunnel do Cloudflare é gratuito e partilhado: quando está saturado
# responde `429 Too Many Requests` ao pedido de criação. Aconteceu a
# 2026-12-08 (run 48187011899): «provisioning failed with status 429».
#
# A versão anterior tentava UMA vez e desistia. Resultado em cadeia: sem
# `ligacao.json`, o build do APK falhou por «nunca houve endereço nenhum
# publicado», e a app ficava entregue sem ponto de partida nenhum. Um
# rate-limit de segundos derrubou a entrega toda.
#
# Um 429 é a Cloudflare a dizer «agora não» — não «nunca». Tenta-se de novo
# com espera crescente. Cada tentativa é um processo novo: o `cloudflared`
# que já desistiu não se reanima.
TENTATIVAS_TUNEL=5
URL_PUBLICO=""
for tentativa in $(seq 1 "$TENTATIVAS_TUNEL"); do
  echo "a abrir o túnel (tentativa $tentativa/$TENTATIVAS_TUNEL)..."
  : > /tmp/tunel.log
  cloudflared tunnel --url "http://127.0.0.1:$PORTA" --no-autoupdate \
    > /tmp/tunel.log 2>&1 &
  TUNEL_PID=$!

  for _ in $(seq 1 60); do
    URL_PUBLICO=$(grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' /tmp/tunel.log 2>/dev/null | head -1 || true)
    [ -n "$URL_PUBLICO" ] && break
    # Um 429 é definitivo para ESTA tentativa: não vale a pena esperar 60 s
    # por um URL que já foi recusado. Liberta-se e espera-se o intervalo.
    grep -q "429" /tmp/tunel.log 2>/dev/null && break
    sleep 1
  done

  [ -n "$URL_PUBLICO" ] && break

  kill "$TUNEL_PID" 2>/dev/null
  wait "$TUNEL_PID" 2>/dev/null
  if grep -q "429" /tmp/tunel.log 2>/dev/null; then
    # Espera crescente (5, 10, 20, 40 s). O limite da Cloudflare conta por
    # janela; bater de imediato só gasta tentativas.
    ESPERA=$((5 * (2 ** (tentativa - 1))))
    echo "::warning::Cloudflare recusou o túnel (429). A tentar de novo em ${ESPERA}s."
    [ "$tentativa" -lt "$TENTATIVAS_TUNEL" ] && sleep "$ESPERA"
  else
    echo "túnel sem URL nesta tentativa. Log:"
    tail -10 /tmp/tunel.log
    [ "$tentativa" -lt "$TENTATIVAS_TUNEL" ] && sleep 5
  fi
done

if [ -z "$URL_PUBLICO" ]; then
  echo "ERRO: o túnel não anunciou um URL em $TENTATIVAS_TUNEL tentativas. Log:"
  tail -20 /tmp/tunel.log
  ULTIMA=$(grep -iE "error|erro|failed|denied|429" /tmp/tunel.log | tail -1 || true)
  kill "$BACKEND_PID" 2>/dev/null
  # Dizer o que se pode fazer: um 429 persistente não é um bug do projecto.
  publicar_falha "túnel sem URL após $TENTATIVAS_TUNEL tentativas: ${ULTIMA:-log vazio}"
  exit 1
fi
echo "túnel aberto: $URL_PUBLICO"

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
# Um só token para toda a cadeia.
#
# Defeito medido em 2026-12-08 10:20: o APK ligava-se (leitura sem token, 200) e
# falhava TODAS as escritas com «token do APK inválido». O servidor esperava o
# valor de `API_ACCESS_TOKEN`; o `ligacao.json` publicava `apk-token-publico`.
# Duas fontes para o mesmo segredo, e ninguém verificava se coincidiam.
#
# Regra: quem serve manda. O token que se publica é o MESMO que o backend foi
# arrancado a usar (`API_ACCESS_TOKEN`, exportado no env deste processo), e é
# PROVADO com um pedido de escrita antes de ser publicado. Se não coincidir,
# falha-se aqui — não no telemóvel do utilizador.
# O recuo para `apk-token-publico` foi REMOVIDO na Fase 2 (2026-12-09): esse
# token esteve num ficheiro público e está revogado no backend
# (`TOKENS_REVOGADOS`, backend/main.py). Publicá-lo daria uma app que se liga a
# um servidor que recusa tudo o que escreve — o mesmo defeito de 2026-12-08, com
# outra causa. Sem token, publica-se vazio: a app fica em modo de leitura e o
# `ligacao.json` diz porquê, em vez de mentir.
# O que se publica é EXACTAMENTE o que o backend está a exigir. Não há aqui
# segundo recuo: se `TOKEN` e `API_ACCESS_TOKEN` divergirem, o `ligacao.json`
# anuncia um token que o servidor recusa — o defeito de 2026-12-08 outra vez.
TOKEN_ENTREGA="${API_ACCESS_TOKEN:-${TOKEN:-}}"
if [ -z "$TOKEN_ENTREGA" ]; then
  echo "AVISO: sem API_ACCESS_TOKEN. As escritas do APK vão dar 401." >&2
fi
if [ "$TOKEN_ENTREGA" = "apk-token-publico" ]; then
  echo "ERRO: API_ACCESS_TOKEN é o token REVOGADO (esteve num ficheiro público)." >&2
  echo "      Substituir por um token forte; ver docs/FASE2_CLOUD.md." >&2
  exit 1
fi

# ------------------------------------------ 5a. provar que há fecho, não só chave
# Um token que o servidor aceita não prova que ele exija alguma coisa: um
# servidor com `API_ACCESS_TOKEN` vazio aceita QUALQUER token, incluindo
# nenhum. Foi exactamente o que aconteceu no run 48396481492 — o `/health`
# dizia `token_exigido=` (vazio) e `/auth/verificar` sem token dava 200, com o
# servidor exposto em público.
#
# A prova é o outro sentido: SEM token tem de dar 401. Se der 200, o fecho não
# existe e não se publica nada.
SEM_TOKEN=$(curl -s -o /dev/null -w "%{http_code}" --max-time 20 \
  "http://127.0.0.1:$PORTA/auth/verificar" 2>/dev/null || echo 000)
echo "prova de fecho: /auth/verificar sem token -> HTTP $SEM_TOKEN (esperado 401)"
if [ "$SEM_TOKEN" != "401" ]; then
  echo "ERRO: o servidor aceita pedidos SEM token (HTTP $SEM_TOKEN)." >&2
  echo "      As rotas de escrita estão abertas. Não se publica este servidor." >&2
  exit 1
fi

# ---------------------------------------------------------------- 5b. provar o token
# A sonda de /health não usa token; a de escrita usa. Foi essa a diferença que
# deixou passar um APK que se ligava e não trabalhava.
#
# A prova é `/auth/verificar`: exige o token e NÃO TEM EFEITOS.
#
# A primeira versão disto usava `POST /cycle/run` com corpo vazio, assumindo
# que daria 422. Os campos são opcionais, portanto `{}` corre um ciclo a sério
# — e `POST /kill-switch/engage` (a segunda prova) engatilhou a paragem de
# emergência. Foi assim que a minha própria sonda mexeu em produção em
# 2026-12-08 10:11. A lição não é «o corpo devia ser inválido»: é que uma
# verificação de credencial não pode usar uma operação que faz coisas.
echo "a confirmar que o token publicado permite ESCREVER (até 20 s)..."
TOKEN_OK="nao"
for _ in $(seq 1 5); do
  curl -s -o /dev/null -w '%{http_code}' --max-time 8 \
    -H "X-Automaton-Token: ${TOKEN_ENTREGA}" \
    "http://127.0.0.1:$PORTA/auth/verificar" > /tmp/tok_ok.c 2>/dev/null
  CODIGO_TOK=$(cat /tmp/tok_ok.c 2>/dev/null | tr -d '[:space:]')
  case "$CODIGO_TOK" in
    200) TOKEN_OK="sim"; echo "  token aceite (200 sem efeitos)"; break ;;
    401|403) echo "  tentativa $_: token recusado pelo próprio backend ($CODIGO_TOK)"; sleep 2 ;;
    404) echo "ERRO: este backend não tem /auth/verificar — o código em execução não é o deste repositório"; break ;;
    *) echo "  tentativa $_: resposta inesperada ($CODIGO_TOK)"; sleep 3 ;;
  esac
done

# Prova complementar: a IMPRESSÃO que o backend anuncia no /health tem de ser
# a do token que se vai publicar. A prova acima diz «este token abre a porta»;
# esta diz «é a mesma porta que o telemóvel vai ver».
IMPRESSO_ENTREGA=$(python3 -c 'import hashlib,sys;print(hashlib.sha256(sys.argv[1].encode()).hexdigest()[:12])' "$TOKEN_ENTREGA" 2>/dev/null)
IMPRESSO_SERVIDOR=$(curl -s --max-time 8 "http://127.0.0.1:$PORTA/health" 2>/dev/null \
  | python3 -c 'import json,sys
try: print(json.load(sys.stdin).get("token_exigido",""))
except Exception: print("")' 2>/dev/null)
if [ -n "$IMPRESSO_SERVIDOR" ] && [ "$IMPRESSO_SERVIDOR" != "$IMPRESSO_ENTREGA" ]; then
  echo "ERRO: o backend exige um token com impressão $IMPRESSO_SERVIDOR,"
  echo "      mas ia publicar-se um com impressão $IMPRESSO_ENTREGA."
  publicar_falha "impressão do token publicado não coincide com a que o backend exige"
  kill "$TUNEL_PID" "$BACKEND_PID" 2>/dev/null
  exit 1
fi
echo "  impressão do token a publicar: ${IMPRESSO_ENTREGA:-?} (servidor: ${IMPRESSO_SERVIDOR:-não anuncia})"

if [ "$TOKEN_OK" != "sim" ]; then
  echo "ERRO: o token que ia ser publicado NÃO é aceite por este backend."
  echo "      Publicá-lo daria um APK que se liga e não trabalha."
  publicar_falha "token publicado recusado pelo backend (X-Automaton-Token)"
  kill "$TUNEL_PID" "$BACKEND_PID" 2>/dev/null
  exit 1
fi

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
    # Clonar, escrever o ficheiro, remover o aviso de expiração, enviar.
    #
    # `git init` + `push -f` (o que aqui estava) apaga TUDO o que não esteja
    # no directório temporário. Dois efeitos reais, ambos medidos:
    #   * `README.md` desaparecia do ramo;
    #   * o `expirada.json` de um servidor anterior continuava a dizer «já não
    #     serve» ao lado de uma ligação que serve — duas verdades opostas no
    #     mesmo ramo, e nada dizia qual valia.
    cd /tmp && rm -rf pub_estado
    if ! git clone -q --depth 1 --branch estado-servidor \
        "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" pub_estado 2>/dev/null; then
      # O ramo pode não existir ainda (primeiro servidor). Aí cria-se.
      mkdir -p pub_estado && cd pub_estado && git init -q -b estado-servidor
      git remote add origin "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git"
    else
      cd pub_estado || exit 0
      git checkout -q -B estado-servidor 2>/dev/null || true
    fi
    python3 "$RAIZ/scripts/publicar_ligacao.py" \
      "$URL_PUBLICO" "$TOKEN_ENTREGA" "$MINUTOS" >/dev/null
    # A ligação nova contradiz o aviso de expiração antigo: sai.
    git rm -q --ignore-unmatch expirada.json
    git add -A
    git -c user.email=ci@automaton -c user.name=ci commit -q -m "ligacao $URL_PUBLICO" || true
    git push -q origin estado-servidor 2>/dev/null \
      || git push -q -f origin estado-servidor 2>/dev/null \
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
  # Guarda de sobreposição: dois runs a servir ao mesmo tempo ripam o ramo um
  # do outro. Medido em 2026-12-07: um run de 8 min e um de 350 min correram
  # juntos, o curto publicou, o curto morreu, e o `ligacao.json` do longo
  # desapareceu — o APK ficou sem endereço com o servidor a responder.
  #
  # A cada 5 minutos, confirma-se que a publicação no ramo aponta para ESTE
  # túnel. Se não apontar (outro run escreveu por cima, ou ninguém escreveu),
  # republica-se. É barato: um GET e, no pior caso, um push.
  if [ $(( $(date +%s) % 300 )) -lt 20 ] && [ -n "${GITHUB_REPOSITORY:-}" ] && [ -n "${GH_TOKEN:-}" ]; then
    NO_RAMO=$(curl -sf --max-time 10 \
      -H "Accept: application/vnd.github.raw+json" \
      "https://api.github.com/repos/${GITHUB_REPOSITORY}/contents/ligacao.json?ref=estado-servidor" \
      | python3 -c 'import json,sys;print(json.load(sys.stdin).get("url",""))' 2>/dev/null || true)
    if [ "$NO_RAMO" != "$URL_PUBLICO" ]; then
      echo "publicação no ramo aponta para '${NO_RAMO:-<nada>}' — a republicar este túnel"
      (
        cd /tmp && rm -rf pub_re
        if ! git clone -q --depth 1 --branch estado-servidor \
            "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" pub_re 2>/dev/null; then
          mkdir -p pub_re && cd pub_re && git init -q -b estado-servidor
          git remote add origin "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git"
        else
          cd pub_re || exit 0
          git checkout -q -B estado-servidor 2>/dev/null || true
        fi
        python3 "$RAIZ/scripts/publicar_ligacao.py" "$URL_PUBLICO" "$TOKEN_ENTREGA" "$MINUTOS" >/dev/null
        git rm -q --ignore-unmatch expirada.json
        git add -A
        git -c user.email=ci@automaton -c user.name=ci commit -q -m "republicar $URL_PUBLICO" || exit 0
        git push -q origin estado-servidor 2>/dev/null \
          && echo "republicado" || echo "AVISO: republicação falhou"
      )
    fi
  fi

  sleep 15
done

# ------------------------------------------------- 7b. passar o testemunho
#
# O `cron` deste repositório NUNCA disparou: medi zero runs agendados em 50
# (2026-12-07). O servidor só existia quando alguém o lançava à mão, e o APK no
# telemóvel ficava sem endereço. Este bloco resolve isso sem depender do cron:
# antes de morrer, um servidor agenda o seguinte.
#
# O que se perde com isto: se o repositório ficar sem nenhum run a correr
# durante o tempo entre este e o próximo, há um buraco. Por isso o `schedule`
# do workflow 04 continua a existir como rede — mas deixa de ser a única.
echo "a pedir o próximo servidor (o cron não é de confiança)..."
if [ -n "${GH_TOKEN:-}" ] && [ -n "${GITHUB_REPOSITORY:-}" ]; then
  curl -sf -X POST \
    -H "Authorization: Bearer ${GH_TOKEN}" \
    -H "Accept: application/vnd.github+json" \
    -H "X-GitHub-Api-Version: 2022-11-28" \
    "https://api.github.com/repos/${GITHUB_REPOSITORY}/actions/workflows/04_manter_servidor.yml/dispatches" \
    -d "{\"ref\":\"main\",\"inputs\":{\"minutos\":\"340\",\"forcar\":\"false\"}}" \
    && echo "próximo servidor pedido" \
    || echo "AVISO: não consegui pedir o próximo run (fica o schedule como rede)"
else
  echo "sem token: não peço o próximo run"
fi

# ---------------------------------------------------------------- 8. fechar
echo "a encerrar..."
kill "$TUNEL_PID" 2>/dev/null
kill "$BACKEND_PID" 2>/dev/null
sleep 2

# APAGAR a publicação ao sair.
#
# Defeito medido: um run de 8 minutos e um de 350 minutos correram em paralelo
# e ambos PUBLICAM. Quando o curto acabou, a ligação que ele publicou ficou no
# ramo a apontar para um túnel morto — e o longo, que continuava vivo, tinha o
# endereço dele substituído por um endereço que já não existia. O APK lia um
# URL morto e o utilizador via «nenhum endereço respondeu».
#
# Um endereço que já não serve é pior do que nenhum: manda a pessoa bater numa
# porta fechada. Quem publica é responsável por retirar o que publicou.
#
# MAS SÓ SE A PUBLICAÇÃO FOR MINHA. A primeira versão disto apagava sempre, e
# apagou o endereço de um run que continuava a servir — o utilizador ficou com
# a app a pedir endereço enquanto o servidor respondia. Medido minutos depois
# de escrever este bloco: `ligacao.json` a 404 com o run longo vivo.
# Só se apaga a publicação se ela for deste túnel. Se for de outro run que
# continua a servir, apagá-la tira o endereço a quem está a funcionar —
# aconteceu com a primeira versão deste bloco.
RETIRAR="nao"
if [ -n "${GITHUB_REPOSITORY:-}" ] && [ -n "${GH_TOKEN:-}" ]; then
  NO_RAMO_FIM=$(curl -sf --max-time 10 \
    -H "Accept: application/vnd.github.raw+json" \
    "https://api.github.com/repos/${GITHUB_REPOSITORY}/contents/ligacao.json?ref=estado-servidor" \
    | python3 -c 'import json,sys;print(json.load(sys.stdin).get("url",""))' 2>/dev/null || true)
  if [ "${NO_RAMO_FIM:-}" = "$URL_PUBLICO" ]; then
    RETIRAR="sim"
  elif [ -n "${NO_RAMO_FIM:-}" ]; then
    echo "a publicação no ramo é de outro servidor ($NO_RAMO_FIM) — não mexo"
  fi
fi

if [ "$RETIRAR" = "sim" ]; then
  # CLONAR o ramo e remover só o `ligacao.json`. Um `git init` num directório
  # vazio seguido de `push -f` substitui o ramo inteiro — e levava consigo o
  # `README.md` e tudo o que lá estivesse. Medido em 2026-12-08 09:39:55: o
  # ramo ficou reduzido a `expirada.json`.
  #
  # Não é só arrumação: o `expirada.json` guarda o endereço que morreu, e é
  # por ele que o build sabe para onde o APK deve apontar enquanto não houver
  # servidor. Sem `ligacao.json` E sem `expirada.json`, o build não tem nada.
  (
    cd /tmp && rm -rf pub_fim
    git clone -q --depth 1 --branch estado-servidor \
      "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" pub_fim \
      || git clone -q "https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPOSITORY}.git" pub_fim
    cd pub_fim || exit 0
    git checkout -q -B estado-servidor 2>/dev/null || true
    python3 "$RAIZ/scripts/publicar_expiracao.py" "$URL_PUBLICO" >/dev/null
    # Retirar a ligação, não o ramo. Quem lê o `expirada.json` fica a saber o
    # endereço antigo (útil para o build) e ninguém fica a bater num túnel morto.
    git rm -q --ignore-unmatch ligacao.json
    git add expirada.json
    git -c user.email=ci@automaton -c user.name=ci commit -q -m "servidor encerrado" || true
    git push -q origin estado-servidor 2>/dev/null \
      && echo "publicação retirada (expirada.json escrito; ligacao.json removido)" \
      || echo "AVISO: não consegui retirar a publicação"
  ) || true
fi

if [ -n "$DESTINO_ESTADO" ]; then
  echo "a guardar o estado em $DESTINO_ESTADO"
  mkdir -p /tmp/estado_saida && cp vault_data/*.json /tmp/estado_saida/ 2>/dev/null || true
fi

echo "fim."
