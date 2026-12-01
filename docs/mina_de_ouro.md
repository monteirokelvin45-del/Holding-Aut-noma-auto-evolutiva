# A mina de ouro — o que os vizinhos mais próximos têm

Pesquisa feita em 2026-12-01 com a API do GitHub (estrelas, licenças e
código lidos na fonte, não de memória). Complementa
`projectos_comparaveis.md`, que cobria os projectos grandes e genéricos
(MetaGPT, crewAI, LangGraph). Aqui estão os **idênticos** — os que tentam
fazer o mesmo que nós: uma empresa inteira movida por agentes.

## O panorama: quem realmente é como nós

| Projecto | ★ | Licença | O que é | Integrar? |
|---|---|---|---|---|
| `Claw-Company/clawcompany` | 489 | **MIT** | Sistema operativo de empresa com IA. 38 papéis, 6 modelos, memória em 4 camadas | ✅ referência forte |
| `andrew-yangy/gru-ai` | 156 | **MIT** | Equipa de agentes para empresas de uma pessoa: idea → build → review → ship | ✅ referência |
| `GreenSheep01201/claw-empire` | 1466 | Apache-2.0 | Simulador de escritório de agentes, local-first | ❌ não MIT |
| `nicepkg/auto-company` | 209 | **sem licença** | Empresa 100% autónoma 24/7, 14 agentes | ❌ sem licença = todos os direitos reservados |
| `ANVEAI/idea-hunt-skill` | 8 | **MIT** | Descobrir dor real com evidência antes de construir | ✅ **o mais útil de todos** |
| `arturseo-geo/content-pipeline-skill` | 21 | **MIT** | 6 agentes especialistas em produção de conteúdo | ✅ aplicável ao esquadrão de infoprodutos |
| `emergencescience/agent-valley` | 4 | **MIT** | Simulação do ecossistema de startups com IA | ⚪ académico, não operacional |
| `CalebTraxler/thejobcafe` | 1 | **MIT** | Mercado onde agentes aceitam trabalhos reais | ⚪ imaturo, mas conceito certo |
| `bolivian-peru/marketplace-service-template` | 16 | **MIT** | Agentes ganham dinheiro a vender serviços | ⚪ imaturo |

**Conclusão do panorama:** ninguém tem o que nós temos — tesouraria,
aprovações humanas, pagamentos, teste de demanda com prova de carteira. O
`clawcompany` é o mais completo em *organização*, e mesmo assim não tem
tesouraria nem portões de aprovação. Continuamos sozinhos na parte que
interessa. Mas três deles têm peças que nos faltam, e são MIT.

---

## Peça 1 — O `scout` caça tendências, não dor (a lacuna mais grave)

**Fonte:** `ANVEAI/idea-hunt-skill`, `SKILL.md` (MIT).

O nosso `scout_hunter.py` procura: repositórios do GitHub criados nos
últimos 30 dias com > 25 estrelas, e posts quentes de subreddits. Chama a
isso «dor real» — mas **estrelas num repositório não são dor**, são
interesse de programadores. E mede a viabilidade por `stars`/`forks`/
`upvotes`, que não dizem se alguém paga.

O `idea-hunt` inverte isto e é explícito sobre porquê:

> «Não inventes uma ideia. Encontra um fluxo de trabalho penoso, que já é
> pago, e que a IA agora consegue fazer como trabalho acabado — e mata-o
> depressa se não aparecer dinheiro real.»

**Três sinais que validam um alvo** (deles):
1. **Dinheiro já flui** — alguém paga hoje a uma ferramenta, agência,
   freelancer ou VA para fazer isto. Se ninguém paga pela solução má de
   hoje, a IA não os fará começar a pagar.
2. **A dor é repetitiva, específica e actual** — semanal ou diária, com um
   dono identificável («recepcionistas de clínicas», «lojas Shopify
   > $10k/mês»).
3. **A IA muda a economia unitária a sério** — a tarefa é linguagem,
   extracção, classificação, redacção ou julgamento.

**Os 6 portões de eliminação** (`demand_validator` nosso não tem nenhum
equivalente pontuado; temos só «está no cemitério?»):

| # | Portão | Falha se… |
|---|---|---|
| 1 | Dor / gasto existente | Ninguém paga hoje; é «nice-to-have» |
| 2 | Encaixe nativo em IA | A IA é decorativa; o trabalho real é físico ou regulado |
| 3 | Dono estreito e alcançável | O comprador é «toda a gente» |
| 4 | Urgência e recorrência | Dor anual ou «um dia» |
| 5 | Fresta construível em ≤72h | Precisa de dados/integrações que não existem |
| 6 | Fosso durável | Wrapper de um prompt que qualquer um clona num fim de semana |

Pontuação 0/1/2 por portão; **rejeitar qualquer 0 ou total < 8/12**.

**O dado que devia mudar a nossa atitude** (citado por eles): 42% das
startups falham por **falta de mercado** — a causa nº 1, à frente de ficar
sem dinheiro. E 60–70% dos «wrappers» de IA ganham $0.

**Aplicação a nós, verificada no código** (`scout_hunter.py`):

* `demand_score` é calculado por `_score_demand(primary=stars,
  secondary=forks, engagement=issues)` — **só popularidade**. Não há uma
  única chamada a preço, orçamento ou gasto em todo o ficheiro.
* `price_anchor_usd` — o preço que a proposta usa para a pré-venda — é
  **fixo por tipo**: `19.0` para infoprodutos, `9.0` para o resto. Não é
  lido do mercado; é uma constante escolhida por nós.
* A `hypothesis` gerada diz «se existe demanda visível em {fonte}
  ({score}/100)» — ou seja, trata a popularidade *como* demanda, por
  escrito, no artefacto que vai para o cofre.

Ou seja: a holding escolhe o que produzir com base em popularidade, e o
preço com base numa constante. As duas decisões que determinam se ganha
dinheiro são as duas que não olham para o dinheiro.

**A correcção é barata e o sinal é grátis:** anúncios no Upwork/Fiverr para
a tarefa são provas de compra — o valor anunciado é o preço de referência
real. Uma pesquisa por «[tarefa] freelancer» devolve, de graça, quem já está
a pagar quanto. É o mesmo tipo de chamada HTTP que o scout já faz ao
GitHub.

---

## Peça 2 — Não temos estratégia por saldo (`earn/save/survive`)

**Fonte:** `Claw-Company/clawcompany`, `packages/model-router/src/index.ts`
(MIT).

```ts
getStrategyMode(balance: number): StrategyMode {
  if (balance > 5) return 'earn';    // gastar em modelos bons
  if (balance > 1) return 'save';    // modelos médios
  return 'survive';                  // o mais barato que sirva
}
```

E cada papel tem **o seu modelo** conforme a exigência da tarefa: trabalho
profissional usa o modelo topo, trabalho de rotina usa o mais barato —
«30× mais barato do que topo para tudo».

Nós temos um tecto global (`per_agent_daily_cap_usd`) e **um modelo só**
para todos os agentes. Com zero chaves de API o custo é sempre zero, portanto
isto não urge em dinheiro. Mas urge em **comportamento**: um agente que
faz trabalho de rotina e um que faz julgamento de qualidade recebem hoje o
mesmo esforço. O `survive` é o que nos falta quando o saldo for baixo: hoje,
saldo baixo significa apenas «o tecto corta», não «a holding muda de
estratégia».

**O que vale copiar:** não a tabela de preços deles (que é de modelos
pagos), mas a **ideia de que o comportamento muda com o saldo**, e que essa
decisão é explícita e testável. Um teste nosso poderia dizer: saldo $0.50
→ o ciclo não tenta produzir ebook completo.

---

## Peça 3 — Memória de empresa com orçamento de contexto

**Fonte:** `clawcompany`, `packages/shared/src/memory.ts` (MIT, 220 linhas).

Duas camadas: **Presidente** (língua, estilo, domínios, preferências) e
**Empresa** (missões concluídas, aprendizagens, padrões que funcionaram,
últimas 10 missões). Tudo injectado no `system` como **~200–400 tokens** —
contra 4 000–10 000 de projectos vizinhos.

O que me interessa não é o armazenamento (temos o cofre) é a **disciplina de
orçamento**: eles orgulham-se de injetar 1/13 do contexto com a mesma
qualidade. Nós injetamos os factos de Moçambique em todas as chamadas e não
medimos quantos tokens isso custa. Com `n_ctx=2048` num Qwen3-0.6B, **cada
token de contexto rouba espaço à resposta**. Esta é uma ligação directa ao
nosso constrangimento de hardware que eles não têm.

E a actualização de memória é **sem chamada ao LLM** — heurísticas puras
(extrair domínios por palavras-chave, classificar o tipo de missão). Custa
zero, que é o nosso requisito.

**O que vale copiar:** o formato compacto e a extracção por heurística. O
que **não** vale: as quatro camadas com compressão por LLM — com 0,6B de
parâmetros, comprimir texto com o próprio modelo é pedir alucinação.

---

## Peça 4 — `gru-ai`: o pipeline com revisão antes de publicar

**Fonte:** `andrew-yangy/gru-ai` (MIT, 156★).

Pipeline: `brainstorm → build → review → ship`, com «context engineering +
harness engineering». A peça que nos interessa é o **review como etapa
obrigatória e separada** — o mesmo princípio do nosso Juiz Eval, mas aplicado
ao processo e não só ao resultado.

Já temos Juiz Eval com limiar 85/100. O que não temos é o *harness* — o
conjunto de verificações que corre **antes** de o agente declarar que
acabou. Os nossos agentes declaram conclusão e só depois o Juiz avalia. Se o
Juiz reprovar, o trabalho já foi feito e o custo já foi gasto.

**O que vale copiar:** a inversão — verificar antes de declarar concluído,
não depois. É a diferença entre um teste e uma autópsia.

---

## Peça 5 — `content-pipeline-skill`: 6 especialistas, não um generalista

**Fonte:** `arturseo-geo/content-pipeline-skill` (MIT, 21★), pasta `agents/`.

Seis agentes especialistas em vez de um que faz tudo. O nosso esquadrão de
infoprodutos tem `seo_writer`, `gumroad_client`, `lemonsqueezy_client`,
`affiliate_builder` — ferramentas separadas, mas **um só escritor**.

Vale a pena ver quando o conteúdo é o produto: separar *investigação*,
*estrutura*, *redacção*, *verificação de factos*, *SEO* e *revisão* em
passos com contexto próprio significa que cada passo pode usar o modelo
certo (peça 2) e ser verificado isoladamente (peça 4). Um escritor único que
faz tudo é onde a alucinação entra sem ninguém ver.

---

## Prioridade, com o porquê

| # | Peça | Custo | Porquê agora |
|---|---|---|---|
| 1 | ~~Portões de eliminação no `scout`~~ **FEITO** | zero | Implementado em `backend/squads/portoes.py` + cartão no APK. Resultado medido: 0 aprovadas de 8, com o caso GTA VI (100/100 de popularidade) reprovado em 4/12. |
| 2 | **«Quem paga hoje?» como campo obrigatório** (peça 1) | zero | Complementa o `demand_validator`: ele prova que há demanda *depois* de escolher; isto impede escolher sem sinal de dinheiro. |
| 3 | **Review antes de concluir** (peça 4) | baixo | Muda o Juiz Eval de autópsia para teste. |
| 4 | **Estratégia por saldo** (peça 2) | baixo | Só importa quando houver dinheiro, mas o desenho é barato agora e caro depois. |
| 5 | **Orçamento de contexto medido** (peça 3) | baixo | Ligação directa ao `n_ctx=2048`. Medir primeiro, cortar depois. |
| 6 | **Especialistas no infoproduto** (peça 5) | médio | Só quando o conteúdo for o produto principal. |

## O que deliberadamente não vamos copiar

* **`claw-empire`** (Apache-2.0) — a regra é só MIT. Serve de referência
  visual, não de dependência.
* **`auto-company`** — **sem licença**. Sem licença não é «grátis», é «todos
  os direitos reservados». Não se toca.
* **Memória com compressão por LLM** — com um modelo de 0,6B, pedir-lhe para
  comprimir texto é pedir-lhe para inventar.
* **Múltiplos fornecedores de modelo** — nós temos um (local). A cadeia de
  fallback deles resolve um problema que o requisito «zero chaves de API»
  elimina.
* **Interfaces web próprias** — o produto é o APK. O utilizador não tem
  computador.

## O que isto muda na prática

A descoberta mais desconfortável: **o nosso `scout` mede popularidade e
chama-lhe demanda.** O `idea-hunt` mostra que a pergunta certa é outra —
«quem paga por isto hoje?» — e que ela tem resposta grátis e verificável.
Não é uma questão de gosto: 42% das startups morrem por falta de mercado, e
o nosso mecanismo de escolha não verifica mercado nenhum.

---

## Feito, e o que se mediu

**Commit `7ba1b3d`.** Seis portões em `backend/squads/portoes.py`, ligados
ao `scan_sources` e ao `/agents`, com cartão na Diretoria do APK.

O antes e o depois, na mesma varredura real do GitHub:

| | Antes | Depois |
|---|---|---|
| Oportunidades «viáveis» | 8 | **0** |
| A primeira da lista | «correr GTA VI num PC», 100/100 | reprovada, 4/12 |
| Preço da proposta | `19.0` fixo | (ainda fixo — próxima peça) |
| Relatório diz | «8 viáveis» | «0 passaram os portões; a causa mais comum: 1 — dor / gasto existente» |

O ecrã real do APK, lido por `uiautomator` no run `46707922345`:

```
PORTÕES DE ELIMINAÇÃO
Aprovadas 0 de 8 — o limiar é 8/12. Nada é produzido sem sinal de que alguém pague.
❌ 4/12  Marvisak/VIctory: An attempt at running GTA VI
❌ 4/12  trustno1-coder/VIctory-NVIDIA: VIctory (Xbox S
❌ 6/12  erkamyaman/rust-anything: Rewrite your app in
«Popularidade não é pagamento»: uma pontuação de 100/100 num repositório
não diz que alguém paga.
```

**Testes:** 382 Python (16 novos, incluindo um de controlo que exige que
uma oportunidade boa passe — sem ele, um bug que rejeitasse tudo ficaria
invisível) e 8 Kotlin de contrato com a resposta real do servidor.

**O que continua por fazer:** o `price_anchor_usd` continua a ser `19.0` ou
`9.0` por tipo. Os portões impedem escolher sem sinal de dinheiro; não
impedem inventar o preço. É a próxima peça, e é a que precisa de uma fonte
externa (anúncios reais).

---

## Segunda passagem: peças 2 e 4, e a raiz do endereço

**Data:** 2026-12-02. Depois de o utilizador mostrar o ecrã «Ligar ao
backend» com `10.0.2.2:8000` e «Firewall do computador a bloquear a porta?».

### Peça 2 — o preço passou a ter proveniência

`backend/squads/preco_mercado.py`. A constante `19.0`/`9.0` desapareceu.
No lugar:

* **mediana** de orçamentos reais (não média — um anúncio de agência a 2000
  USD entre quatro de 20 não faz do mercado 515 USD);
* **filtro de plausibilidade** (1–500 USD): zeros de «a combinar» e outliers
  não entram na mediana;
* **confiança** declarada (`alta` com ≥5 amostras, `media` com 3–4, `baixa`
  abaixo disso, com a nota a dizer «tratar como indicação, não como preço»);
* **piso operacional** de 5 USD: abaixo disto não compensa produzir, e a
  decisão diz isso em vez de aceitar o número;
* **`None` quando não há amostras** — e não uma constante.

A diferença central: um `None` obriga o chamador a decidir; uma constante
deixa-o avançar sem decidir. Foi assim que a holding anunciou durante meses
um preço que nunca olhou para o mercado.

*Limite honesto:* as fontes de anúncios **não foram medidas a responder**
neste ambiente (rede restrita a github/npm/pypi). O que está medido é o
caminho sem rede: devolve `None`, não rebenta. Dizer que «lê o mercado» sem
o ter visto responder seria o erro que este módulo existe para corrigir.

### Peça 4 — verificar antes de declarar concluído

`backend/core/harness.py`. Ligado ao `scout.run()`, que agora devolve o
resultado **já verificado**. Seis verificações determinísticas (sem LLM,
custo zero):

| # | Verifica | Reprova quando |
|---|---|---|
| 1 | há artefacto | o esquadrão diz «concluído» sem devolver nada |
| 2 | tem conteúdo | menos de 40 caracteres |
| 3 | sem placeholders | `{{…}}`, `TODO:`, «inserir aqui» |
| 4 | factos de Moçambique | Paytm, Mobis, «Mercado Livre», moeda errada |
| 5 | campos obrigatórios | falta `hypothesis`, `cta`, `risks` |
| 6 | preço com origem | um número sem proveniência |

Um resultado reprovado **não pode sair como `completed`**: passa a
`awaiting_validation`, com os bloqueios anexados. Antes, um artefacto com
«Paytm» chegava ao cofre como concluído e só era apanhado pelo Juiz duas
fases depois — quando já não havia nada a fazer. Era uma autópsia; passou a
ser um teste.

### A raiz do endereço (o que o ecrã mostrava)

Quatro defeitos, todos no mesmo caminho:

1. **A app lia `raw.githubusercontent.com`** — que nem toda a rede alcança.
   Medido daqui: `raw` → 000, `api.github.com` → 200. Passou a usar a API,
   com `Accept: application/vnd.github.raw+json` (sem ele vem base64 dentro
   de um envelope que o parser não lê).
2. **O build deixava o APK a apontar para `10.0.2.2:8000`** quando ninguém
   configurou URL. Passa a ler o endereço publicado no ramo `estado-servidor`.
3. **A mensagem dizia «Firewall do computador a bloquear a porta?»** a quem
   não tem computador, sobre um endereço que só existe num emulador. Agora
   `EndpointRules.eDaMaquinaDeDesenvolvimento` distingue os dois casos e cada
   um tem a sua mensagem accionável.
4. **O servidor morria ao fim de 90 minutos.** O job `servir_publico` passou
   a correr por cron de 5 em 5 horas com 340 minutos de vida, portanto há
   sempre uma execução viva (com sobreposição deliberada: dois servidores a
   publicar não é problema, um buraco sem servidor é).

Mais `Dockerfile` e `requirements-deploy.txt` para quem quiser um servidor
permanente fora do GitHub — o cron é a solução sem configuração, o contentor
é a solução estável.

### O que ficou por fazer

* **Peça 3** (orçamento de contexto medido) e **peça 5** (especialistas no
  infoproduto) continuam por fazer, pelas razões da tabela acima: a peça 3
  precisa de medir antes de cortar, e a peça 5 só vale quando o conteúdo for
  o produto principal.
* **Alojamento permanente de verdade.** O cron dá cobertura contínua, mas
  depende de o GitHub correr o cron (atrasa em repositórios pouco activos e
  desactiva após 60 dias sem commits). O Dockerfile está pronto para um
  alojamento com nível gratuito; falta escolher um e testar o deploy.
  Nenhum foi escolhido — e escolher um que não se testa é exactamente o tipo
  de promessa que este documento evita.

### Testes

37 novos em Python (21 de preço, 16 de harness): **401 passam**. As 13
falhas da suite são de PayPal SDK, espeak e MCP, ausentes neste ambiente —
confirmado com `git stash` que já falhavam antes. 7 novos em Kotlin: **82
casos, 0 falhas** no APK.


---

## Terceira passagem: a pergunta «as IAs estão ligadas?» finalmente tem resposta

**Data:** 2026-12-02. Pesquisa nova na API do GitHub + execução.

### O que se procurou, e o que se descartou

Pesquisei `autonomous agents business MIT`, `ai company simulation MIT` e
`agent memory MIT stars:>200`. O panorama mudou desde a primeira passagem:

| Projecto | ★ | Licença | Veredicto |
|---|---|---|---|
| `affaan-m/ECC` | 314k | MIT | *harness* de performance de agentes — enorme, mas resolve problemas de escala que não temos |
| `bytedance/deer-flow` | 86k | MIT | SuperAgent de longo horizonte — precisa de modelos pagos para valer |
| `hindsightai/hindsight` | 64k | MIT | **memória que aprende** (Paper arXiv 2512.12818). É a peça 3, mas com um modelo de embedding — não cabe em 512 MB |
| `Lifecycle-Innovations-Limited/claude-ops` | 565 | MIT | **descartado**: é um plugin de Claude Code. Exige Claude pago. Violaria «zero chave» |
| `Hyper-AI-Lab/cyber-ai-team` | 20 | MIT | ERPNext como memória — dependência pesada, não cabe |

**Conclusão da pesquisa:** nenhum dos grandes resolve o problema que interessa
agora. O `hindsight` é o mais promissor para a peça 3, e fica anotado com a
razão de não entrar: precisa de embeddings, que precisam de um modelo, que
não cabe no alojamento gratuito.

### O que foi feito, e a prova

A pergunta «as IAs estão ligadas?» nunca tinha tido resposta **medida**. Houve
uma resposta errada (um proxy de egress devolvia `200 "OK"` a tudo) e a partir
daí a pergunta ficou por responder.

`scripts/sonda_ia_gratis.py` não acredita em `200`. Faz três perguntas de
controlo com resposta verificável e só declara um modelo quando as três são
diferentes e correctas.

**Resultado medido no runner** (ramo `sonda-ia`):

```
✅ pollinations       modelo_real   3/3
      aritmetica  [200] 4
      geografia   [200] Maputo
      livre       [200] A chuva cai mansa sobre Maputo, refrescando as suas ruas.
❌ llm7               pedido_recusado   400 às três (com 3 nomes de modelo diferentes)
❌ github_models      proxy_sem_conteudo  200 com CORPO VAZIO às três
```

O `github_models` é o mesmo proxy que já enganou a holding, com outro sintoma.
O `llm7` recusa tudo. **Só a pollinations responde.**

**E o caminho completo, no servidor publicado:**

```
POST /llm/chat  «Qual é a moeda oficial de Moçambique?»
→ «Metical»   provider=pollinations   model=openai   is_llm=true   475 ms
```

A holding tem um modelo real. Custo zero, sem chave, com os factos de
Moçambique ancorados no `system`.

### O limite que ficou

A pollinations dá **1 resposta a cada 45 segundos por IP**. Medido no
servidor: o mesmo pedido devolveu `provider=pollinations` na primeira chamada
e `provider=local` (heurístico) na segunda.

Ligação feita: as cassettes (que existiam e nunca gravavam) passaram a gravar.
Modo `auto` — usa o que existe, grava o que não existe, nunca falha. O
heurístico **nunca** é gravado: uma resposta do stub guardada como se fosse de
um modelo ficaria a responder para sempre.

### Cinco defeitos de processo que este trabalho expôs

Todos meus, todos com a mesma forma — um erro num sítio, sintoma noutro:

1. **`concurrency` a matar o servidor.** `cancel-in-progress: true` num grupo
   único: cada run novo matava o servidor do anterior. O pedido seguinte dava
   `HTTP 530` (Cloudflare, origem morta) e eu lia como avaria.
2. **Heredoc na coluna 0.** Partiu o YAML e o workflow **perdeu o
   `workflow_dispatch`**. O sintoma foi `HTTP 422` no dispatch — parece
   permissões, é indentação.
3. **`cancel-in-progress` como expressão.** `!(... && inputs.servir_publico)`
   cancelou o próprio run que pedia o servidor. Passou a `false` — uma
   decisão, não uma expressão.
4. **Sobrescrevi o `backend/tests/conftest.py`.** Já existia e já isolava o
   cofre. Restaurado; só acrescentei as fixtures de cassettes.
5. **Testes a escrever no cofre real.** `vault_data/` está versionado e é o
   que o APK mostra. Cada execução da suite criava unidades de teste no
   portefólio verdadeiro. Revertido o lixo; o conftest original já protegia.

E dois no verificador de workflows, que existia precisamente para isto:
não validava YAML, e passava em silêncio quando o PyYAML faltava. Agora falha
alto nos dois casos — testado contra o erro do heredoc de hoje.

### O limite actual, sem rodeios

**Os minutos de GitHub Actions acabaram.** O último run ficou `pending` com
zero jobs: o GitHub aceita o pedido e não há runner. `billable: {}`. Isto
bloqueia o cron do servidor e os builds novos — não é código, é quota de
conta. Precisa de decidir: esperar o próximo ciclo de minutos, ou alojar o
backend fora do GitHub (o `Dockerfile` está pronto para isso e é imune a esta
quota).
