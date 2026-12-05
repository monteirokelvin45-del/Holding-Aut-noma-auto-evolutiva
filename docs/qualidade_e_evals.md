# Qualidade dos agentes — o que se mediu, não o que se prometeu

Última actualização: 2026-11-29.

Este documento responde à lista de ferramentas de qualidade (DSPy, DeepEval,
promptfoo, LightRAG, Mem0, Letta, Unsloth, LLMLingua). Para cada uma:
**entrou, ficou de fora, ou entrou com uma condição** — e o número que
justifica a decisão.

---

## 1. O hardware decide mais do que a lista

Medido neste ambiente:

| Recurso | Valor |
|---|---|
| RAM total | **3 GB** |
| CPU | **2 núcleos** |
| GPU | **nenhuma** (`/dev/dri` ausente) |
| Ollama | **não instalado** |
| Modelo local | `Qwen3-0.6B-Q4_K_M.gguf` (379 MB) |
| Latência medida | **~11 s por resposta** (1295, 1134, 1248 chars) |

A lista recomendava `qwen2.5:14b` (9 GB) e `qwen2.5:32b` para "24 GB de
RAM". Neste hardware, **um 14B não cabe** — e o pedido de `ollama pull`
falharia por falta de memória a meio. O que existe é um 0.6B, e a 11 s por
resposta isso muda completamente o que é viável.

**Não vale a pena discutir se o DSPy é bom. Vale discutir quanto custa.**

---

## 2. O resultado que muda tudo: ruído de 15 pontos

O teste que interessa não é "o DSPy corre". É "o DSPy melhora". Medi.

Compilei um prompt com `BootstrapFewShot` contra a métrica do juiz que já
existe (`validation/eval_judge.py`), no mesmo conjunto de 4 temas:

```
BASELINE   zero-shot: notas [72.5, 78.4, 86.6, 80.7]  média 79.5
COMPILADO  few-shot : notas [81.5, 79.1, 81.5, 78.2]  média 80.1
GANHO: +0.6 pontos          (74 s de compilação, 10 chamadas)
```

**+0.6 pontos parece uma melhoria.** Não é. Duas rondas seguidas do *mesmo*
prompt, sem compilar nada:

```
ronda 1: média 64.7 | [71.9, 78.4, 31.6, 76.8]
ronda 2: média 80.2 | [75.8, 81.1, 83.2, 80.7]
```

**15.5 pontos entre duas execuções idênticas.** O "ganho" do DSPy é 25 vezes
menor do que o ruído do instrumento que o mediu.

Isto não condena o DSPy. Condena a forma como quase toda a gente o usa:
compilar, ver a média subir, anunciar vitória. Com 4 casos e um juiz que
varia 15 pontos, a média não significa nada.

---

## 3. O que entrou

### `backend/validation/eval_bench.py` — o banco que mede

O que faltava não era o DSPy; era **saber se uma mudança funcionou**.

| Função | Para quê |
|---|---|
| `media`, `desvio_padrao`, `erro_padrao` | o básico, sem numpy |
| `bootstrap_ic` | intervalo de confiança a 95 %, com seed fixa |
| `BancoEvals` | casos + notas por versão, em JSON atómico |
| `comparar(a, b)` | **a decisão**: B é melhor? |
| `estado()` | retrato do banco para `/qualidade/evals` |

`comparar()` tem três guardas, por ordem:

1. **n < 4 em qualquer lado → `amostra_insuficiente`.** Não decide.
2. **diferença < 8 pontos → `sem_diferenca_detectavel`.** O mínimo útil é 8
   porque o erro padrão com 8 casos ronda 5.
3. **intervalos de confiança sobrepõem-se → `sem_diferenca_detectavel`.**

Validado contra os quatro cenários reais:

| Cenário | Decisão |
|---|---|
| ruído medido (mesmo prompt, 2 rondas) | `sem_diferenca_detectavel` ✅ |
| ganho real de 20 pontos, n=8 | `b_melhor` ✅ |
| n=3 com 15 pontos de diferença | `amostra_insuficiente` ✅ |
| B claramente pior | `a_melhor` ✅ |

### `backend/validation/dspy_local.py` — DSPy sobre o motor local

Funciona, e sem Ollama. O caminho foi acidentado: substituir `__call__` do
`dspy.LM` falha com `'list' object has no attribute 'message'` — a
biblioteca espera objectos `Response`. **Três tentativas falhadas** até
encontrar a interface correcta, que é a documentada para backends
alternativos:

```python
class MotorRouter:
    def complete(self, request) -> Response: ...

dspy.configure(lm=dspy.LM(model="router/local", engine=MotorRouter()))
```

Resultado real: `demos_aprendidas: 2`, `exemplos_usados: 3`, `25.3 s`,
provider `local_gguf`.

### Rotas

| Rota | O que diz |
|---|---|
| `GET /qualidade/evals` | casos, versões, o que é estável |
| `GET /qualidade/dspy` | disponível? que optimizadores? o que ficou de fora |
| `GET /qualidade/comparar?a=&b=` | **a decisão estatística**, não as médias |

---

## 4. O que ficou de fora — e porquê

### Instalação recusada: nada. Dependências, sim.

| Ferramenta | Licença | Decisão |
|---|---|---|
| **DSPy** 3.5.0 | MIT | ✅ instalado **opcionalmente** |
| DeepEval 4.3.6 | Apache-2.0 | ⏸️ não instalado |
| promptfoo | MIT | ⏸️ não instalado (precisa de Node + servidor) |
| LightRAG | MIT | ⏸️ não instalado |
| Mem0 2.2.1 | — | ⏸️ não instalado |
| Letta | Apache-2.0 | ❌ servidor próprio com estado: outro processo para vigiar |
| **Unsloth** | Apache-2.0 | ❌ **impossível aqui**: exige GPU CUDA. Sem `/dev/dri` |
| **LLMLingua** | MIT | ❌ **impossível aqui**: arrasta `torch` + `transformers` (≈2 GB), e o hardware tem 3 GB com 2.9 GB livres |
| sentence-transformers | Apache-2.0 | ❌ mesmo motivo: `torch` |
| Chroma | — | ⏸️ possível, mas 0 casos de uso sem RAG ainda |

**O padrão:** tudo o que precisa de `torch` está fora, não por licença (são
todas MIT ou Apache-2.0, e a regra da holding aceita-as), mas porque **2 GB
de dependências não cabem num sistema com 3 GB de RAM.**

### Porque não se instalou DeepEval nem LightRAG

Não é licença — é que já não acrescentam nada mensurável:

- **DeepEval**: o juiz local já existe (`eval_judge.py`, 772 linhas, 4 eixos,
  achados críticos que forçam reprovação). Trocar por DeepEval daria métricas
  melhores **e um problema novo**: o juiz actual é determinístico e auditável
  em Python; o DeepEval traria embeddings e um segundo LLM a julgar. Com 11 s
  por resposta, cada avaliação passaria de instantânea a cara.
- **LightRAG**: RAG só faz sentido com documentos. `vault_data/` tem 5 JSON
  de estado operacional, não um corpus. Instalar um vector DB para indexar
  cinco ficheiros que cabem numa leitura é o tipo de entusiasmo que a
  auditoria deste projecto fechou.
- **Mem0**: já existe `core/shared_memory.py` e
  `vault_data/post_mortem_memory.json`. Duplicar memória criaria duas fontes
  de verdade sobre o que os agentes "lembram" — exactamente o defeito que a
  auditoria encontrou e corrigiu no registo de ferramentas.

**Instalar não é o mesmo que integrar.** A pergunta certa não é "isto é bom?"
mas "isto substitui algo que já funciona — e porquê?".

---

## 5. O ciclo que a lista propunha, e o que se pode dele

> «cada vídeo publicado gera dado → dataset cresce → Unsloth fine-tune
> mensal → modelos especialistas»

O ciclo é bom. **A última seta não existe neste hardware:**

- Unsloth exige GPU NVIDIA (CUDA). Não há GPU.
- Fine-tune de um 0.6B em CPU com 3 GB não é lento: é impossível.
- `ollama pull qwen2.5:14b` precisa de 9 GB. Há 2.9 GB livres.

O que **fica** do ciclo, e já está feito:

1. O juiz pontua cada entrega (`eval_judge`).
2. O banco guarda as notas por versão (`eval_bench`).
3. A comparação diz se mudou alguma coisa (`comparar`).

**Medir é a parte que não precisa de GPU.** É também a parte que quase
ninguém faz antes de treinar.

---

## 6. Padrões de arquitectura: o que já existe

A lista propunha cinco padrões "zero instalação". Confronto com o código:

| Padrão | Estado |
|---|---|
| **Verifier Agent** | ✅ existe: `EvalJudge.enforce()` bloqueia abaixo do limiar e tenta regenerar |
| **Contexto curado** | ✅ parcial: `llm_router` embrulha conteúdo externo no `PromptShield` |
| **Reflexion** | ✅ parcial: `post_mortem_memory.json` guarda lições de falhas |
| **Self-Consistency** | ⏸️ **não implementado** — a 11 s por chamada, 3 amostras por decisão custam 33 s. Só se justifica em decisões críticas; não há hoje nenhuma que o exija |
| **Chain-of-Verification** | ⏸️ não implementado — cada passo de verificação é uma chamada ao modelo |

Os dois que faltam não faltam por esquecimento: **custam três a cinco
chamadas por decisão**, e o modelo disponível tem 0.6B de parâmetros. Um
Verifier Agent a julgar 3 amostras de um 0.6B é um juiz com a mesma
ignorância que o autor, aplicada três vezes.

---

## 7. Estado verificado

| Verificação | Resultado |
|---|---|
| Suíte backend | **241 passed** (eram 224) |
| `pyflakes` nos ficheiros novos | limpo |
| DSPy sem o pacote instalado | backend arranca, `/qualidade/dspy` → `disponivel: false` |
| pydantic 2.10.4 → 2.14.4 | 224 testes continuam verdes (não sobe enquanto não for preciso) |
| Engine DSPy com GGUF local | `provider: local_gguf`, 2 demos aprendidas |
| Ruído do juiz | **15.5 pontos** entre rondas do mesmo prompt |
| Ganho do DSPy nesse juiz | **+0.6 pontos** — 25× abaixo do ruído |

### A honestidade que fica

Não instalei metade da lista. A tentação era instalar tudo, escrever um
`pipeline_qualidade.py` que importa sete bibliotecas, e apresentar um
diagrama.

O que fiz em vez disso foi medir primeiro. E a medição disse uma coisa
desconfortável: **o instrumento de medida deste projecto é mais ruidoso do
que as melhorias que se pretendem detectar.** Consertar o instrumento
(`eval_bench`) valeu mais do que qualquer optimizador.

Um DSPy a compilar contra um juiz de 15 pontos de ruído produz prompts
diferentes, não prompts melhores — e a diferença é indistinguível.

---

## 8. Seis runs de CI para corrigir um teste — e o que isso ensinou

O CI deixou de esconder falhas (ver `docs/arsenal_mcp.md` §8) e
imediatamente mostrou uma: o passo 5 do emulador, «Pedir saque». Levou seis
iterações. **Nenhuma delas foi um bug do produto.**

| Run | O log dizia | O ecrã mostrava | Correcção |
|---|---|---|---|
| 46269747869 | «premi Pedir saque» | teclado aberto por cima do botão | guarda de visibilidade em `coords_de` |
| 46270491629 | «teclado não fechou» | **o launcher** — dois BACK deitaram a app fora | um só BACK |
| 46271093448 | «toque não chegou» | teclado ainda aberto | `fechar_teclado()` a verificar |
| 46271858243 | «toque não chegou» | diálogo de permissões do sistema | `dispensar_dialogos_sistema` |
| 46272537308 | «toque não chegou» | campo com **52** em vez de 5 | IME desligado |
| **46273276700** | **«saque pedido e recebido pelo backend (POST /treasury/payouts)»** | cartão `apr_e14d7eb46ccd` | ✅ |

### As quatro lições

**1. O ecrã contradisse o log cinco vezes.** Cada vez que abri o PNG, a
causa apareceu em menos de um minuto. Cada vez que li só o log, escolhi a
hipótese errada. Um dos diagnósticos já imprimia a resposta desde o segundo
run — `Allow Android Keyboard (AOSP) to access your contacts?` — e eu
chamei-lhe «textos visíveis».

**2. O teste tinha o mesmo tipo de defeito que estava a testar.** Ele
verificava «há um número no campo», não «o campo diz 5». Com `52` lá dentro,
o teste passou. **Um teste que verifica a existência em vez do valor aprova
o erro com a mesma confiança com que aprova o acerto.**

**3. A prova mudou de sítio.** Em vez de acreditar no cartão no ecrã,
passou-se a verificar `POST /treasury/payouts` no log do backend. O servidor
não tem opinião sobre o Compose. Isto distingue três desfechos que antes
eram um só:

| Backend | Ecrã | Significado |
|---|---|---|
| POST | — | o saque foi mesmo pedido |
| nada | cartão | **a UI mentiu** — acção que nunca chegou ao servidor |
| nada | nada | o toque não chegou ao botão |

**4. Contra um ambiente hostil, não se luta: remove-se.** Cinco tentativas
para fechar um teclado que não fecha (ESC não, BACK fecha mas o seguinte
mata a app, tocar fora não tira o foco). A solução foi `ime disable`:
`adb shell input text` injecta no campo focado sem IME visível. Nada se
perde e o problema deixa de existir.

### O que o passo 5 prova agora

O cartão `apr_e14d7eb46ccd` no ecrã e o `POST` no servidor dizem a mesma
coisa: o APK pediu o saque, o backend criou a aprovação, e o dinheiro **não
se moveu** — «Canal em DRY-RUN: faltam credenciais; o pedido é auditado mas
nenhum dinheiro é movido.»

É exactamente o desenho pedido: a ferramenta existe, funciona, e para à
espera do Presidente.
