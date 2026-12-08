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
# NÃO ESCREVE NADA. Repito, porque esta é a parte que me correu mal:
# a primeira versão desta sonda usava `POST /cycle/run` com corpo vazio,
# assumindo que os campos eram obrigatórios e que o servidor responderia 422.
# São OPCIONAIS (`CycleRequest.force_scan = False`, `produce = True`), portanto
# `{}` é um pedido válido: em 2026-12-08 10:11:59 a sonda criou o ciclo
# `cyc_20261208T101159` em produção e, logo a seguir, ENGATILHOU O KILL SWITCH
# por ter testado `/kill-switch/engage` — porque o `case` tratava qualquer
# código diferente de 401 como «token aceite».
#
# O erro de raciocínio não foi o corpo vazio: foi usar uma operação com efeitos
# para testar uma credencial. Uma verificação tem de ter efeito nenhum por
# construção, não por o corpo estar mal formado.
#
# A rota usada agora é `GET /auth/verificar`: exige o token e devolve 200 sem
# tocar em nada.
#
# Duas provas independentes, porque uma delas pode estar a mentir:
#   1. IMPRESSÃO — o `/health` devolve `token_exigido` (sha256 truncado do
#      token que o servidor exige). Se a impressão do token publicado não
#      coincidir, não é preciso fazer mais nenhum pedido para saber que está
#      errado. E se coincidir, sabe-se PORQUE é que o próximo pedido corre bem.
#   2. AUTENTICAÇÃO — `GET /auth/verificar`: 200 = aceite, 401/403 = recusado.
#      Zero efeitos: não corre ciclo, não mexe em estado.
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
# Estado do kill switch, lido do /health. Sem isto, uma holding parada por
# engano (por esta sonda accioná-la, por exemplo) parece «token recusado» em
# todas as escritas: o 423 não se distingue de um 401 sem olhar.
KILL=$(python3 -c '
import json
try:
    with open("/tmp/h_tok.json", encoding="utf-8", errors="ignore") as f:
        print(json.load(f).get("kill_switch", {}).get("engaged"))
except Exception:
    print("?")' 2>/dev/null)
echo "  estado    kill switch                 -> ${KILL:-?}  (true = nada escreve, de propósito)"
echo "  servidor  token_exigido               -> ${IMPRESSO_SERVIDOR:-<não anunciado>}"
if [ -n "$IMPRESSO_TEMOS" ]; then
  echo "  temos     impressão do token enviado  -> $IMPRESSO_TEMOS"
fi

# A prova: `GET /auth/verificar` — exige o token e não tem efeitos.
curl -s -o /tmp/resp_tok.json -w '%{http_code}' --max-time 25 \
  -H "X-Automaton-Token: ${T}" \
  "$U/auth/verificar" > /tmp/t_auth.c 2>/dev/null
escrita=$(codigo_de /tmp/t_auth.c)
echo "  ESCRITA   GET  /auth/verificar        -> $escrita  $(head -c 120 /tmp/resp_tok.json 2>/dev/null)"

# Um servidor antigo (sem a rota) devolve 404. Isso NÃO é token aceite nem
# recusado: é «não consigo provar por aqui». Distingui-lo evita repetir o erro
# de tratar «resposta inesperada» como aprovação.
echo
# `000` é o curl a não conseguir ligar (DNS, TLS, timeout) — NUNCA é sucesso.
# A primeira versão deste script tratava `000` como «token aceite», porque o
# `case` só conhecia 401/403 e o resto caía no ramo positivo. Um teste que
# aprova quando não houve resposta é pior do que não ter teste: foi assim que
# "serve" e "liga-se mas não trabalha" conviveram no mesmo dia.
for codigo in "$leitura" "$escrita"; do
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
  404)
    echo "RESULTADO: INCONCLUSIVO — este servidor não tem /auth/verificar"
    echo "           (versão anterior). Não prova nada sobre o token."
    exit 2 ;;
  200)
    : ;;
  *)
    # Qualquer outro código é inesperado. Recusar aqui e não «assumir aceite»
    # é a diferença entre uma sonda e um carimbo.
    echo "RESULTADO: INCONCLUSIVO — /auth/verificar devolveu $escrita (esperado 200)."
    exit 2 ;;
esac

if [ -n "$IMPRESSO_SERVIDOR" ] && [ "$IMPRESSO_SERVIDOR" != "$IMPRESSO_TEMOS" ]; then
  echo "RESULTADO: INCOERENTE — a escrita passou mas a impressão não coincide."
  echo "           Servidor: $IMPRESSO_SERVIDOR · publicado: $IMPRESSO_TEMOS"
  echo "           Isto significa que o servidor em $U não é o que publicou este"
  echo "           token, ou que o /health está desactualizado."
  exit 1
fi

echo "RESULTADO: token ACEITE (verificado sem efeitos${IMPRESSO_SERVIDOR:+, impressão confirmada $IMPRESSO_SERVIDOR})"
exit 0
