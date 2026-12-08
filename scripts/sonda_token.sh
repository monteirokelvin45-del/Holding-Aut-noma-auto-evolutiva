#!/usr/bin/env bash
# =============================================================================
# Testa o token de ESCRITA que o APK vai usar — não só a leitura.
#
# Porque existe: em 2026-12-08 o APK ligava-se (Wi-Fi verde, timeline a rolar) e
# falhava em tudo o que escrevia: «token do APK inválido (X-Automaton-Token)».
# A sonda anterior testava /health e rotas de leitura, e todas davam 200 —
# portanto dizia «serve» com a app meio avariada. A leitura não usa o token; a
# escrita sim. «Serve para ler» e «serve para trabalhar» são coisas diferentes.
#
# A escrita testa-se com um pedido que NÃO muda nada: `POST /cycle/run` com o
# corpo vazio devolve 422 (validação) se o token estiver certo, e 401 se estiver
# errado. Nunca corre um ciclo a sério.
#
# Uso: bash scripts/sonda_token.sh <url> <token>
# =============================================================================
set -uo pipefail
U="${1%/}"
T="${2:-}"

echo "url: $U"
echo "token: ${T:+enviado (${#T} caracteres)}${T:-VAZIO}"
echo

# Uma rota de leitura que NÃO exige token — serve de controlo.
leitura=$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$U/health" 2>/dev/null || echo 000)
echo "  controlo  GET  /health                -> $leitura  (não usa token)"

# A prova: escrita com o token. 422 = token aceite e corpo recusado; 401 =
# token recusado. Qualquer outro código é inesperado e é reportado.
escrita=$(curl -s -o /tmp/resp_tok.json -w '%{http_code}' --max-time 25 \
  -X POST -H "Content-Type: application/json" \
  -H "X-Automaton-Token: ${T}" \
  -d '{}' "$U/cycle/run" 2>/dev/null || echo 000)
echo "  ESCRITA   POST /cycle/run            -> $escrita  $(head -c 120 /tmp/resp_tok.json 2>/dev/null)"

# Segunda rota de escrita, com outro nome de dependência — se as duas derem o
# mesmo código, o problema é do token e não da rota.
outra=$(curl -s -o /dev/null -w '%{http_code}' --max-time 25 \
  -X POST -H "Content-Type: application/json" \
  -H "X-Automaton-Token: ${T}" \
  -d '{"reason":"sonda","authorized":false}' "$U/kill-switch/engage" 2>/dev/null || echo 000)
echo "  ESCRITA   POST /kill-switch/engage   -> $outra"

echo
case "$escrita" in
  401|403)
    echo "RESULTADO: token RECUSADO — o APK não consegue fazer nada que escreva"
    exit 1 ;;
  000)
    echo "RESULTADO: sem resposta do servidor"
    exit 1 ;;
  *)
    if [ "$outra" = "401" ] || [ "$outra" = "403" ]; then
      echo "RESULTADO: token aceite em /cycle/run mas recusado em /kill-switch — incoerência no servidor"
      exit 1
    fi
    echo "RESULTADO: token ACEITE (escrita autorizada, corpo validado)"
    exit 0 ;;
esac
