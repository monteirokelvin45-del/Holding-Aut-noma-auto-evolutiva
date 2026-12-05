# Auditoria final — «dá para testar no meu telemóvel?»

Data: 2026-11-29. HEAD: `c0415c5` (o commit seguinte soma uma limpeza de import).

Este documento responde a uma pergunta concreta. Não é um inventário de
funcionalidades: é a verificação de cada peça, com o comando que a verificou
e o resultado obtido. Onde não consegui verificar, di-lo.

---

## 1. A resposta curta

**Sim, dá — com um passo teu que eu não posso dar por ti.**

O APK está compilado, assinado e publicado. O backend arranca com um
comando. Falta uma coisa só: **o teu telemóvel tem de estar na mesma Wi-Fi
que o computador onde corres o backend** (ou usar túnel).

Eu não posso instalar a app no teu telemóvel a partir daqui — não tenho
`adb`, nem `/dev/kvm`, e o sandbox não é o teu telefone. O que fiz foi
verificar tudo o que *é* verificável e remover cada obstáculo conhecido.

---

## 2. As peças, uma por uma

| Peça | Comando | Resultado |
|---|---|---|
| Suíte backend | `pytest backend/tests` | **255 passed**, 0 falhas |
| Backend arranca | `uvicorn backend.main:app` | 76 rotas, `/health` 200 |
| WebSocket `/ws/live` | `device_sim.py` passo 6 | **200** (com `websockets` instalado) |
| Protocolo completo do APK | `device_sim.py` | **20/20 passos** |
| Contrato APK↔API | `check_apk_contract.py` | **contrato íntegro** (13 modelos) |
| Motor local de IA | `llm_router.complete` | `provider=local_gguf`, 5.6 s, `is_llm=True` |
| Ciclo da holding | `ceo.run_cycle` | 8 passos, `status=completed`, 0 erros |
| APK compila | CI `46277108700` | `Compilar APK: success` |
| APK corre no emulador | CI `46277108700` | `success` — 16 OK no smoke, 18 OK nos botões |
| Saque ponta a ponta | `botoes.log` | `POST /treasury/payouts` recebido |
| APK publicado | ramo `apk-artifact` | 18 746 792 bytes, **assinado v2/v3** |

### O APK

- `sha256`: `d6bf8a856cc2fd01997a31abc5132d459c7abad4e74a4519f85a5b8af4848de6`
- Assinatura **v2/v3 presente** (o Android moderno aceita; v1 ausente é
  normal em builds Gradle recentes).
- Arquitecturas: `arm64-v8a`, `armeabi-v7a`, `x86`, `x86_64` — cobre
  telemóveis actuais.
- **Endereço configurável dentro da app**: não é preciso recompilar.

---

## 3. O que descobri nesta auditoria

### 3.1 O backend mínimo parte o «Ao Vivo» em silêncio

Documentei antes que o backend arranca com **5 pacotes** (`fastapi`,
`uvicorn`, `pydantic`, `pyyaml`, `httpx`). É verdade — e é incompleto.

Com esses cinco, tudo responde menos o `/ws/live`:

```
[FALHA] snapshot do stream — HTTP 404
=== 19/20 passos OK ===
```

`uvicorn` sem `[standard]` não traz motor de WebSocket e devolve **404** —
não 500, não uma mensagem clara. O APK mostra «stream em pausa» e o
utilizador pensa que é a rede.

Com `websockets` instalado: **20/20**.

Correcção: `/health` passou a responder `websocket_disponivel: true|false`,
e o arranque emite um erro explícito quando é `false`. O CI já instalava o
pacote (com o comentário certo); quem instala à mão é que caía nisto.

### 3.2 O lançador imprimia o endereço errado com confiança

Criei `scripts/servir_para_apk.py` para dar o endereço, o token e um QR.
Três defeitos meus, apanhados a testar:

1. Num ambiente sem DHCP (o sandbox), o IP descoberto é `169.254.0.21` —
   link-local. O script imprimia-o como «endereço para a mesma Wi-Fi».
   Passou a avisar que o telefone **não** o alcança.
2. A saída ficava no buffer de stdout: `python servir_para_apk.py > log`
   mostrava o uvicorn a correr e **nenhum endereço**. Corrigido com
   `sys.stdout.reconfigure(line_buffering=True)`.
3. `threading` importado sem uso.

---

## 4. Como testar no telemóvel (5 minutos)

### Passo 1 — no computador

```bash
cd Holding-Aut-noma-auto-evolutiva
python scripts/servir_para_apk.py
```

Vais ver algo assim:

```
Endereço (telemóvel na mesma Wi-Fi): http://192.168.1.42:8000
Endereço (emulador Android):        http://10.0.2.2:8000
Token:                              zGM1328A8jGzjRwL_i95ixWk
```

Se aparecer `ATENÇÃO: ... 169.254...`, o computador não tem Wi-Fi com DHCP —
usa `--tunel` (com `cloudflared` instalado) ou liga o portátil por cabo.

### Passo 2 — no telemóvel

1. Descarregar `app-debug.apk` do ramo **`apk-artifact`** do repositório.
2. Instalar. O Android vai pedir para permitir instalação de fontes
   desconhecidas — é um APK de debug fora da Play Store.
3. Abrir. Aparece o ecrã **«Ligar ao backend»**.
4. Escrever o endereço (`http://192.168.1.42:8000` — o do **teu** IP) e o
   token, e confirmar.
5. A app guarda. Não é preciso recompilar nada.

### O que deves conseguir ver

- **Ao Vivo** — o stream liga (é o WebSocket que estava a dar 404).
- **Tesouro** — saldos, cartão PayPal, botão «Pedir saque».
- **Aprovar** — 5 pedidos pendentes ($18.00 no estado actual).
- **Diretoria**, **Esquadrões** — relatórios dos departamentos.
- O botão **STOP** vermelho congela as escritas (leituras continuam).

### O que NÃO vai funcionar (e é desenho, não avaria)

| Ecrã | Porquê |
|---|---|
| Pagamentos reais | `mpesa: false`, `paypal: false` — **sem credenciais**. Tudo corre em dry-run: o pedido é auditado e nenhum dinheiro se move |
| Geração de vídeo | `pexels: false` — vídeo é 100% offline, mas não há modelo de vídeo neste hardware |
| Busca na internet | Reddit e Gumroad devolvem «sem resultados» — sem chave e sem Crawl4AI instalado |

Isto está visível no `/system/config`: **`github_models: true` e
`github: true`** são as únicas integrações activas. O resto diz `false` e
não finge.

---

## 5. Sobre o blueprint «$0/24-7»

Verifiquei o que deste mapa se aplica a **este** projecto.

### O que já existe e não precisa de mudar

| Proposta | Estado real |
|---|---|
| GitHub Actions cron | **Já implementado**: `01_autonomous_holding_cron.yml` corre o ciclo a cada 6 h (`0 */6 * * *`), com estado persistido no ramo `state/vault` |
| Cron no servidor | Não é necessário: o ciclo não precisa de processo vivo |
| Celery worker 24/7 | **Não existe Celery neste projecto.** Não há fila nem worker — o ciclo corre e termina. Criar um worker 24/7 para um ciclo que dura 0,41 s seria infraestrutura a olhar para o vazio |

### O que a Oracle daria — e o que custaria

O argumento a favor é real: 2 OCPU / 12 GB ARM correria um modelo local
maior. Mas:

- **O modelo actual é 0.6B e responde em 5-11 s** com 3 GB de RAM. Numa VM
  Oracle o ganho estaria em poder correr um 7B — que este projecto **ainda
  não usa** em nenhum caminho crítico.
- **Cartão obrigatório** para identidade, e o próprio texto avisa que VMs
  ociosas (<20 % por 7 dias) podem ser recuperadas. Um ciclo de 0,41 s a
  cada 6 h tem 0,001 % de uso — seria exactamente o perfil que é recolhido.
- A regra em vigor é **zero custo e zero chaves**. Um cartão é uma chave.

**Recomendação:** não montar Oracle agora. O gargalo deste projecto não é
CPU — é não haver credenciais de pagamento nem publicação. Um servidor
maior não resolve nenhum dos dois.

### O que vale a pena dos outros itens

| Item | Vale? | Porquê |
|---|---|---|
| **Cloudflare Tunnel** | ✅ **Sim, e já está integrado** | `servir_para_apk.py --tunel` usa-o. Resolve o caso «telefone noutra rede» com HTTPS, que dispensa a regra de HTTP só em rede local |
| **ntfy** | ⏸️ Não agora | O Telegram já está integrado e faz o mesmo. ntfy só compensa para quem não quer conta — mas o valor de notificação é o mesmo e já temos um caminho |
| **Cloudflare R2** | ⏸️ Não agora | Não há vídeos produzidos para guardar. O `vault_data/` são 5 JSON |
| **Kaggle/Colab GPU** | ⏸️ Não agora | Unsloth exige CUDA e não há dataset ainda (0 vídeos publicados, 0 retenções medidas) |
| **Uptime-Kuma** | ✅ Faz sentido | Mas `/health` já é monitorizável; qualquer pinger serve |
| **Tailscale** | ⏸️ Só se expuseres isto à internet | Para testar em casa, a Wi-Fi local chega |

---

## 6. O que continua em falta — e é honesto dizer

1. **Credenciais de pagamento.** Sem `PAYPAL_CLIENT_ID`/`M-PESA_*`, todos os
   fluxos param em dry-run. O desenho funciona; o dinheiro não se move.
2. **Um vídeo publicado de ponta a ponta.** Há pipeline offline e renderer,
   mas nenhum vídeo real saiu com métricas.
3. **Verificação num telemóvel verdadeiro.** Este documento prova o
   protocolo e o APK no emulador. **Não prova no teu telefone** — isso só
   tu podes fazer, e é o próximo passo.
4. **Ciclo com `produce=True`.** Só testei com `produce=False` (0 produções).
   Produzir exige demanda validada, e não há smoke tests activos.

---

## 7. Como saber, em 10 segundos, se o telemóvel fala com o backend

A app mostra o estado no topo. Mas há uma verificação que não depende da
app: no log do backend, cada pedido do APK aparece.

```bash
# noutro terminal, enquanto mexes na app:
tail -f /tmp/backend.log | grep -E "GET /(treasury|approvals|squads)"
```

Se aparecerem linhas quando mexes na app, está a falar. Se não aparecer
nada, o problema é rede/endereço — e `/health` dirá se o `websocket_disponivel`
está `true`.
