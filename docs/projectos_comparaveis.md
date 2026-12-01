# O que os projectos vizinhos têm e nós não

Pesquisa feita com a API do GitHub (estrelas e licenças lidas hoje), não de
memória. Só se consideram projectos **MIT** ou equivalentes para integrar;
os outros servem de referência, não de dependência.

## O panorama

| Projecto | ★ | Licença | O que faz |
|---|---|---|---|
| `Significant-Gravitas/AutoGPT` | 188k | NOASSERTION | Plataforma de agentes; **não é MIT**, não integrar |
| `All-Hands-AI/OpenHands` | 95k | **MIT** | Agentes que escrevem código |
| `geekan/MetaGPT` | 72k | **MIT** | «Empresa de software» multi-agente |
| `crewAIInc/crewAI` | 61k | **MIT** | Orquestração de equipas de agentes |
| `microsoft/autogen` | 62k | CC-BY-4.0 | Conversa multi-agente; **não é MIT** |
| `langchain-ai/langgraph` | 46k | **MIT** | Grafos de agentes com checkpoint |
| `OpenBMB/ChatDev` | 35k | Apache-2.0 | Empresa virtual |
| `assafelovic/gpt-researcher` | — | **MIT** | Investigação com fontes; **já usamos** |

Nenhum deles é uma holding que ganha dinheiro sozinha. Os mais próximos em
ambi��ão — ChatDev, MetaGPT — simulam uma empresa para escrever software; não
têm tesouraria, aprovações humanas nem pagamentos. Nessa dimensão estamos
sozinhos, e isso é bom: não há um projecto de onde copiar a parte que
interessa.

## O que eles têm e nós não

### 1. Avaliação da qualidade do que a IA produz — a lacuna que importa

O `gpt-researcher` — que já usamos como dependência — tem uma pasta `evals/`
com três sistemas, cada um a responder a uma pergunta diferente:

| Sistema | Pergunta | Precisa de verdade de referência? |
|---|---|---|
| `simple_evals/` | A resposta está factualmente certa? | Sim |
| `quality_eval/` | O relatório tem fontes e está completo? | **Não** |
| `hallucination_eval/` | O relatório inventa conteúdo? | **Não** — compara com as fontes recolhidas |

Nós não temos nada disto. Temos 353 testes, mas todos verificam que o
**código** faz o que deve. Nenhum verifica se o **texto que a IA escreve** é
verdade. Um teste que confirma «a função devolveu uma string não vazia» passa
igualmente com uma alucinação.

Porque isto é grave neste projecto em concreto: o modelo é um Qwen3-0.6B. Um
modelo de 0,6 mil milhões de parâmetros inventa factos de Moçambique — já se
mediu («a moeda é o moeda nacional», pagamentos via «Paytm» e «Mobis»). A
mitigação actual é ancorar o `system` com factos. A ancoragem reduz; não
mede. Sem medir, não se sabe se a taxa de invenção é 5% ou 40%.

O `hallucination_eval` deles não precisa de verdade de referência: compara o
que a IA escreveu com os documentos que ela própria recolheu. É aplicável
aqui quase sem adaptação — temos os artefactos e os eventos na timeline.

### 2. Contabilidade de custo por chamada e por modelo

O `MetaGPT` tem `metagpt/utils/cost_manager.py`: acumula tokens de prompt e
de resposta, multiplica pela tabela de preços de cada modelo, e **recusa**
quando passa do orçamento (`max_budget`, por omissão 10 dólares).

Nós temos `per_agent_daily_cap_usd` em `settings.py` e o
`security_guard.py` aplica-o. Ou seja, o limite existe. A diferença é a
granularidade: eles contam por chamada e por modelo; nós temos um tecto
global. Com zero chaves de API o custo é sempre zero, portanto isto não urge
— mas no dia em que houver uma chave paga, um tecto global não diz **que**
agente gastou.

### 3. Memória de longo prazo

O `MetaGPT` tem `metagpt/memory/` com `longterm_memory.py`,
`memory_storage.py` e `role_zero_memory.py`. O `gpt-researcher` tem
`memory/`.

Nós temos o cofre (JSON em disco) e a timeline em memória. É suficiente para
o que o APK mostra, e não temos um problema de contexto que justifique
vetores. **Não é uma lacuna a resolver agora** — registry isto aqui para não
voltar a ser "descoberto" como novidade.

### 4. Checkpoint por passo — feito nesta sessão

O `LangGraph` tem `libs/checkpoint`, `checkpoint-sqlite`,
`checkpoint-postgres`. Nós passámos a gravar o ciclo a cada passo
(`_passo` em `ceo_orchestrator.py`) e a sobreviver a SIGKILL. Ganho real,
medido: antes, um ciclo morto a meio não deixava rasto nenhum.

### 5. Cassettes de LLM — feito nesta sessão

O `crewAI` tem 242 cassettes. Nós passámos a ter `llm_cassettes.py` com
gravação/reprodução. Falta o essencial: **gravar as cassettes do modelo
real**, que neste ambiente não existe.

## Prioridade, com o porquê

1. **Medir alucinação nos artefactos** — é a única lacuna que afecta o
   utilizador final. Um ebook com factos inventados sobre Moçambique é pior
   do que não haver ebook. Custa zero (compara texto com texto).
2. **Gravar cassettes do modelo real** — sem elas, o caminho da IA nunca é
   testado no CI; só o stub é.
3. **Custo por chamada** — só faz sentido quando houver chaves pagas. Zero
   chaves é um requisito, portanto fica para quando deixar de ser.

## O que deliberadamente não vamos copiar

* **Grafos de estado (LangGraph)** — a nossa unidade é o ciclo da holding com
  seis fases, não um grafo arbitrário. Trazer o LangGraph seria adoptar uma
  arquitectura para resolver um problema que não temos.
* **AutoGPT e autogen** — nenhum é MIT. A regra é só MIT.
* **Interfaces web próprias** — o utilizador não tem computador; o produto é
  o APK.
