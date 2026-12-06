# Servidor dedicado autónomo — o que existe, o que não existe

Este documento existe porque o pedido era «servidor 24/7 de custo zero» e a
resposta honesta tem duas metades: o software está feito e testado; o
alojamento gratuito permanente **não existe**. Separar as duas coisas é o
objectivo deste ficheiro.

## 1. O que está construído

| Peça | Ficheiro | O que faz |
|---|---|---|
| Fila persistente | `backend/server/autonomous_server.py` → `SQLiteTaskQueue` | SQLite em WAL, prioridades, retries exponenciais com jitter, dead-letter, recuperação de trabalho interrompido por crash |
| Réplica assinada | `…` → `LitestreamGitSync` | empacota banco + livro, assina HMAC-SHA256, envia para um ramo Git, restaura no arranque |
| Batimento | `…` → `ServerHeartbeatDaemon` | uptime, RAM de `/proc/meminfo`, estado da fila e da réplica, numa thread |
| Worker | `…` → `TaskWorker` | uma thread, com travão aos 85% de RAM |
| Rotas | `backend/api/server_routes.py` | `/health`, `/tasks/enqueue`, `/state/backup`, `/state/restore`, `/webhooks/payment` |
| Composição | `backend/server/runtime.py` | liga as peças e monta em `app.state.servidor` |
| Imagem | `Dockerfile.zero_server` | contentor com estado em volume e servidor ligado |
| Monitor | `.github/workflows/server_upptime_monitor.yml` | ping de 5 em 5 minutos, histórico em `state/servidor/` |
| APK | `DedicatedServerCard.kt` | cartão com semáforo, uptime, RAM, fila e réplica |
| Testes | `backend/tests/test_autonomous_server.py` | 30 testes, 0,8 s |

## 2. O que não está

**Não há alojamento gratuito, permanente e sem intervenção.** Verificado em
novembro de 2026:

| Opção | Estado real |
|---|---|
| Hugging Face Spaces (Docker) | **deixou de ser grátis** — exige PRO a $9/mês desde Jul 2026; adormece às 48 h; disco não persistente |
| Render | 750 h/mês, mas **adormece aos 15 min** e não tem disco persistente |
| Koyeb | 512 MB, adormece a 1 h, cartão com retenção de $29 |
| Fly.io | sem nível gratuito (só $1 por 7 dias) |
| Google Cloud Run | free-tier com *scale-to-zero*: frio a cada pedido |
| Oracle Cloud Always Free | VM real e sempre ligada, mas é o utilizador que a administra |
| Northflank Sandbox | $20/mês de crédito, «always on», sem cartão — **não testado**, e o crédito acaba |

Qualquer opção gratuita que «não adormece» acaba de uma de três maneiras: exige
cartão, acaba o crédito, ou é uma VM que alguém tem de manter.

## 3. Como pôr isto no ar em 10 minutos

### Caminho A — Docker, num sítio qualquer

```bash
docker build -f Dockerfile.zero_server -t holding-servidor .
docker run -d --name holding \
  -p 8000:8000 \
  -v holding-estado:/data \
  -e SERVIDOR_HMAC_KEY="<32 bytes aleatórios>" \
  -e PAYMENT_WEBHOOK_SECRET="<segredo do webhook>" \
  -e SERVIDOR_REPLICA_REPO="monteirokelvin45-del/Holding-Aut-noma-auto-evolutiva" \
  -e SERVIDOR_REPLICA_TOKEN="<token só com contents:write>" \
  -e SERVIDOR_URL_PUBLICA="https://<o-teu-dominio>" \
  holding-servidor
```

Depois:

```bash
curl -s localhost:8000/api/v1/server/health | python3 -m json.tool
```

E no GitHub, definir a variável `SERVIDOR_URL` (Settings → Variables) para o
monitor começar a vigiar. Enquanto não estiver definida, o monitor regista
`nao_configurado` e **não falha** — não ter servidor não é uma avaria do
monitor.

### Caminho B — GitHub Actions (sem alojamento nenhum)

O ramo `apk-artifact` já publica o APK por Actions. O servidor pode seguir o
mesmo caminho: um workflow que corre o processo durante o tempo do job e
publica o URL. Limite real: o job morre ao fim de 90–360 minutos e o URL muda.
Serve para testar, não para servir o dia inteiro.

## 4. O limite, dito em uma frase

> O servidor arranca em qualquer sítio que corra Docker, mas nenhum sítio
> gratuito o mantém a correr sem dormir, sem cartão ou sem alguém a
> administrá-lo.

O `GET /api/v1/server/health` repete esta frase no campo `aviso` de cada
resposta, para que a limitação viaje com o produto em vez de ficar num README
que ninguém abre.

## 5. Decisões de licença

A regra do projecto é **só MIT**. Isso excluiu duas bibliotecas óbvias:

| Biblioteca | Licença | Consequência |
|---|---|---|
| `PyGithub` | **LGPL-3.0** | replicação feita com `urllib` da stdlib (30 linhas) |
| `benbjohnson/litestream` | **Apache-2.0** | ideia replicada; `etc/litestream.yml` é referência, não dependência |
| `coleifer/huey` | MIT | podia entrar; a fila própria tem adiamento, que o huey não tem |
| `upptime/upptime` | MIT | padrão seguido no workflow de monitor |

## 6. Segurança

- A chave HMAC vive em `<vault>/servidor/.servidor_hmac` com permissão `600`,
  **nunca** relativa ao directório de onde o processo arrancou. A primeira
  versão fazia-o e um `import backend.main` na raiz do repositório deixava lá
  uma chave — o teste
  `test_importar_a_app_nao_escreve_na_raiz_do_repositorio` apanhou-o.
- O webhook exige assinatura HMAC quando `PAYMENT_WEBHOOK_SECRET` está
  definido, e **diz que não verificou** quando não está. Não finge uma
  verificação que não houve.
- `POST /state/restore` exige `confirmar=true` além do Portão Biométrico: um
  POST acidental não apaga o livro.
- O Kill Switch devolve **423** em todas as escritas, incluindo
  `/tasks/enqueue` e `/webhooks/payment`. Enfileirar trabalho num sistema
  travado é precisamente o que o botão vermelho existe para impedir.

## 7. Medido vs. não medido

| Alegação | Estado |
|---|---|
| 30 testes passam em 0,8 s | **medido** nesta máquina |
| Fila sobrevive a reinício | **medido** (teste com duas instâncias) |
| Envelope adulterado é recusado | **medido** (três ataques simulados) |
| RAM lida de `/proc/meminfo` | **medido** (3939 MB totais, 7% usado) |
| 5 endpoints no ar com `SERVIDOR_AUTONOMO_ATIVO=true` | **medido** com `TestClient` |
| Docker build e arranque | **não medido** — sem Docker neste ambiente |
| Alojamento 24/7 grátis | **não existe** (ver §2) |
| Latência do Qwen3-0.6B | **não medido** — `models/` está vazio (0 pesos) |
