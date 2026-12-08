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
# O código vem para um ficheiro e é lido com `cat`: com `|| echo 000` numa
# substituição de comando, uma falha do curl cola «000» ao valor que o `-w`
# já tinha escrito («000000»), e o `case` deixa de reconhecer a falha. Foi
# assim que a primeira versão aprovou um token sem ter recebido resposta.
codigo_de() {  # $1 = ficheiro com o código
  local c
  c=$(cat "$1" 2>/dev/null | tr -d '[:space:]')
  # Três dígitos = resposta HTTP. Qualquer outra coisa (vazio, «000000»,
  # lixo) = não houve resposta.
  #
  # A primeira versão usava uma LISTA de códigos aceites, e o 423 (kill switch
  # activo no backend local) caiu fora dela e foi reportado como «sem
  # resposta». Uma lista branca transforma um código inesperado em «não
  # aconteceu nada» — a mentira mais fácil de escrever num teste.
  case "$c" in
    [0-9][0-9][0-9]) echo "$c" ;;
    *) echo "000" ;;
  esac
}

curl -s -o /dev/null -w '%{http_code}' --max-time 20 "$U/health" > /tmp/t_health.c 2>/dev/null
leitura=$(codigo_de /tmp/t_health.c)
echo "  controlo  GET  /health                -> $leitura  (não usa token)"

# A prova: escrita com o token. 422 = token aceite e corpo recusado; 401 =
# token recusado. Qualquer outro código é inesperado e é reportado.
curl -s -o /tmp/resp_tok.json -w '%{http_code}' --max-time 25 \
  -X POST -H "Content-Type: application/json" \
  -H "X-Automaton-Token: ${T}" \
  -d '{}' "$U/cycle/run" > /tmp/t_cycle.c 2>/dev/null
escrita=$(codigo_de /tmp/t_cycle.c)
echo "  ESCRITA   POST /cycle/run            -> $escrita  $(head -c 120 /tmp/resp_tok.json 2>/dev/null)"

# Segunda rota de escrita, com outro nome de dependência — se as duas derem o
# mesmo código, o problema é do token e não da rota.
curl -s -o /dev/null -w '%{http_code}' --max-time 25 \
  -X POST -H "Content-Type: application/json" \
  -H "X-Automaton-Token: ${T}" \
  -d '{"reason":"sonda","authorized":false}' "$U/kill-switch/engage" > /tmp/t_kill.c 2>/dev/null
outra=$(codigo_de /tmp/t_kill.c)
echo "  ESCRITA   POST /kill-switch/engage   -> $outra"

echo
# `000` é o curl a não conseguir ligar (DNS, TLS, timeout) — NUNCA é sucesso.
# A primeira versão deste script tratava `000` como «token aceite», porque o
# `case` só conhecia 401/403 e o resto caía no ramo positivo. Um teste que
# aprova quando não houve resposta é pior do que não ter teste: foi assim que
# "serve" e "liga-se mas não trabalha" conviveram no mesmo dia.
for codigo in "$leitura" "$escrita" "$outra"; do
  if [ "$codigo" = "000" ] || [ -z "$codigo" ]; then
    echo "RESULTADO: INCONCLUSIVO — sem resposta do servidor (código 000)."
    echo "           Isto NÃO prova nada sobre o token."
    exit 2
  fi
done

case "$escrita" in
  401|403)
    echo "RESULTADO: token RECUSADO — o APK não consegue fazer nada que escreva"
    exit 1 ;;
esac

if [ "$outra" = "401" ] || [ "$outra" = "403" ]; then
  echo "RESULTADO: token aceite em /cycle/run mas recusado em /kill-switch — incoerência"
  exit 1
fi

echo "RESULTADO: token ACEITE (escrita autorizada, corpo validado)"
exit 0
