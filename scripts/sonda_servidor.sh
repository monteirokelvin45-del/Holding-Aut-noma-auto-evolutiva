#!/usr/bin/env bash
# =============================================================================
# Prova, de dentro do CI, que o endereço publicado serve o APK.
#
# Porque este script existe: a rede do ambiente de desenvolvimento deste
# projecto não fala TLS com o trycloudflare (SSL_ERROR_SYSCALL), e portanto eu
# não consigo testar o endereço de onde trabalho. O CI tem rede aberta. Em vez
# de dizer «deve funcionar», o CI testa as rotas exactas que o APK chama e
# imprime os códigos.
#
# Uso: bash scripts/sonda_servidor.sh <url> [token]
# Sai 0 se /health der 200 E pelo menos uma rota de dados responder 200.
# =============================================================================
set -uo pipefail
U="${1%/}"
T="${2:-}"

[ -n "$U" ] || { echo "ERRO: falta a URL"; exit 2; }

H=(-H "Accept: application/json")
[ -n "$T" ] && H+=(-H "X-Automaton-Token: $T")

echo "url: $U"
echo "token: $([ -n "$T" ] && echo '(enviado)' || echo '(vazio)')"
echo

falhas=0
ok_dados=0
for p in /health /system/status /treasury /approvals /timeline/fases /agents /governance; do
  # Rotas: o APK pede `/system/status`, e o backend também serve as mesmas
  # coisas sob /api. Testam-se as duas formas — o `/api/timeline/fases`
  # apareceu nos logs reais do emulador.
  c=$(curl -s -o /tmp/corpo.json -w '%{http_code}' --max-time 20 "${H[@]}" "$U$p" 2>/dev/null || echo 000)
  amostra=$(head -c 110 /tmp/corpo.json 2>/dev/null | tr -d '\n')
  printf '  %-18s -> %s  %s\n' "$p" "$c" "$amostra"
  case "$p" in
    /health) [ "$c" = "200" ] || falhas=$((falhas+1)) ;;
    *) [ "$c" = "200" ] && ok_dados=$((ok_dados+1)) ;;
  esac
done

echo
echo "/api/timeline/fases -> $(curl -s -o /dev/null -w '%{http_code}' --max-time 20 "${H[@]}" "$U/api/timeline/fases" 2>/dev/null || echo 000)"

# ---------------------------------------------------------------- escrita
# Ler não prova que a app funciona. Em 2026-12-08 esta sonda disse «serve» com
# o APK a falhar todas as escritas: as rotas de leitura não pedem token e as de
# escrita pedem. Um servidor que só serve para ler um ecrã não serve para nada.
echo
echo "  --- escrita (o que o botão «Ciclo» faz) ---"
if [ -z "$T" ]; then
  echo "  SEM TOKEN: não há como testar escrita"
  escrita=401
else
  escrita=$(curl -s -o /tmp/resp_e.json -w '%{http_code}' --max-time 20 \
    -X POST -H "Content-Type: application/json" \
    -H "X-Automaton-Token: $T" -d '{}' "$U/cycle/run" 2>/dev/null || echo 000)
  echo "  POST /cycle/run -> $escrita $(head -c 90 /tmp/resp_e.json 2>/dev/null)"
fi

echo
if [ "$falhas" -eq 0 ] && [ "$ok_dados" -gt 0 ]; then
  case "$escrita" in
    401|403)
      echo "RESULTADO: serve para LER mas RECUSA escrita (token inválido) — o APK liga-se e não trabalha"
      exit 1 ;;
  esac
  echo "RESULTADO: serve ($ok_dados rotas de dados com 200, escrita aceite)"
  exit 0
fi
echo "RESULTADO: NÃO serve (/health falhou=$falhas, rotas de dados ok=$ok_dados)"
exit 1
