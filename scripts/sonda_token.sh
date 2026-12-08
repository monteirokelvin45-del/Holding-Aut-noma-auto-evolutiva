#!/usr/bin/env bash
# =============================================================================
# Prova, contra o servidor REAL, que o token publicado serve para ESCREVER.
#
# Porque existe: em 2026-12-08 o APK ligava-se (Wi-Fi verde, timeline a rolar) e
# falhava em tudo o que escrevia: «token do APK inválido (X-Automaton-Token)».
# A sonda anterior testava /health e rotas de leitura, e todas davam 200 —
# portanto dizia «serve» com a app meio avariada. A leitura não usa o token; a
# escrita sim. «Serve para ler» e «serve para trabalhar» são coisas diferentes.
#
# Duas provas independentes, porque uma delas pode estar a mentir:
#   1. IMPRESSÃO — o `/health` devolve `token_exigido` (sha256 truncado do
#      token que o servidor exige). Se a impressão do token publicado não
#      coincidir, não é preciso fazer mais nenhum pedido para saber que está
#      errado. E se coincidir, sabe-se PORQUE é que o próximo pedido corre bem.
#   2. ESCRITA — `POST /cycle/run` com o corpo vazio: 422/400 = autenticação
#      passou e o corpo é que foi recusado; 401/403 = token recusado. Nunca
#      corre um ciclo a sério.
#
# Uso: bash scripts/sonda_token.sh <url> <token>
# Saída: 0 = aceite · 1 = recusado · 2 = inconclusivo (sem resposta)
# =============================================================================
set -uo pipefail
U="${1%/}"
T="${2:-}"

echo "url: $U"
if [ -n "$T" ]; then echo "token: enviado (${#T} caracteres)"; else echo "token: VAZIO"; fi

# Impressão do token que temos. tem de ser a MESMA função do backend e do
# publicar_ligacao.py: sha256 em hexadecimal, primeiros 12 caracteres.
# Se estas três implementações divergirem, a comparação passa a dar «não
# coincide» com o token certo — e uma sonda que grita sem motivo é uma sonda
# que se aprende a ignorar. Por isso o algoritmo está escrito aqui, ao lado.
impressao() {
  # python3 e não sha256sum/shasum: `sha256sum` não existe no macOS e o
  # `shasum` não existe no runner Linux. Uma sonda que diz «?» no portátil do
  # utilizador não serve. O python3 é o mesmo que já corre o resto dos scripts.
  python3 -c 'import hashlib,sys; print(hashlib.sha256(sys.argv[1].encode()).hexdigest()[:12])' "$1" 2>/dev/null
}
IMPRESSO_TEMOS=$(impressao "$T")
echo "impressão do token enviado: ${IMPRESSO_TEMOS:-?}"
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

curl -s -o /tmp/h_tok.json -w '%{http_code}' --max-time 20 "$U/health" > /tmp/t_health.c 2>/dev/null
leitura=$(codigo_de /tmp/t_health.c)
IMPRESSO_SERVIDOR=""
if [ "$leitura" = "200" ]; then
  IMPRESSO_SERVIDOR=$(python3 - <<'PY' 2>/dev/null || true
import json
try:
    with open("/tmp/h_tok.json", encoding="utf-8", errors="ignore") as f:
        print(json.load(f).get("token_exigido", ""))
except Exception:
    print("")
PY
)
fi
echo "  controlo  GET  /health                -> $leitura  (não usa token)"
echo "  servidor  token_exigido               -> ${IMPRESSO_SERVIDOR:-<não anunciado>}"
if [ -n "$IMPRESSO_TEMOS" ]; then
  echo "  temos     impressão do token enviado  -> $IMPRESSO_TEMOS"
fi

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

# A escrita passou. Agora a pergunta que interessa para o telemóvel: é este o
# token que o servidor diz exigir? Um 401 de outra camada (proxy, kill switch)
# não chega para afirmar que os dois valores coincidem.
if [ -n "$IMPRESSO_SERVIDOR" ] && [ "$IMPRESSO_SERVIDOR" != "$IMPRESSO_TEMOS" ]; then
  echo "RESULTADO: INCOERENTE — a escrita passou mas a impressão não coincide."
  echo "           Servidor: $IMPRESSO_SERVIDOR · publicado: $IMPRESSO_TEMOS"
  echo "           Isto significa que o servidor em $U não é o que publicou este"
  echo "           token, ou que o /health está desactualizado."
  exit 1
fi

echo "RESULTADO: token ACEITE (escrita autorizada, corpo validado${IMPRESSO_SERVIDOR:+, impressão confirmada $IMPRESSO_SERVIDOR})"
exit 0
