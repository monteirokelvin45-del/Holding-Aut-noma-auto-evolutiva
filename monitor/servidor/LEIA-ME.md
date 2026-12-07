# Histórico do servidor dedicado

Escrito por `.github/workflows/server_upptime_monitor.yml`, de 5 em 5 minutos.

- `estado.txt` — último estado no formato `HTTP/semaforo` (ex.: `200/verde`).
- `historico.md` — amostras e transições, podado a 2.000 linhas.
- `ultimo_health.json` — corpo completo da última resposta 200.

## Porque este directório existe

O histórico **não** pode viver em `state/`: essa pasta está no `.gitignore`
(linha 109) e o `git add` seria um no-op silencioso — o job passava a verde sem
registar nada. A primeira versão deste workflow tinha exactamente esse defeito,
apanhado com `git check-ignore` ao cruzar o workflow com o `.gitignore`.

## Enquanto não houver servidor

Se a variável de repositório `SERVIDOR_URL` não estiver definida, este
directório fica como está: o monitor registra `nao_configurado` no log e não
falha. Não há servidor gratuito permanente — ver `docs/servidor_dedicado.md`.
