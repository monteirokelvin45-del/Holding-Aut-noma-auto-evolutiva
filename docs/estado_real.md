# O que está provado e o que não está

Última revisão: 2026-11-27. Este documento existe porque a pergunta
«está tudo a funcionar?» merece uma resposta com provas, não com
optimismo. Cada linha diz **como** foi verificado — e quando não foi,
diz isso.

---

## 1. Provado, com o comando à vista

| O quê | Como foi verificado | Resultado |
|---|---|---|
| Testes Python | `pytest backend/tests -q` num venv **limpo** | **366 passaram, 0 falharam, 5 saltados** |
| Medir alucinação | `alucinacao.avaliar` com a resposta real do modelo | apanha a alucinação, isola o valor inventado, não acusa texto correcto |
| Cassettes de IA | `pytest test_llm_cassettes.py` | 7 passaram, incl. teste de que não guarda chaves |
| Kokoro fala português | `kokoro_local.sintetizar(...)` nas 3 vozes PT | amplitudes **16499 / 14686 / 20460** (0 seria silêncio) |
| Pesos do Kokoro íntegros | `sha256sum models/kokoro/kokoro-q8.onnx` | `fbae9257…1478`, igual ao instalador |
| Vozes portuguesas presentes | `ls models/kokoro/voices` | 54 ficheiros, com `pf_dora`, `pm_alex`, `pm_santa` |
| MCP arranca e lista ferramentas | `pytest test_mcp_e_guardas.py` | **30 passaram** com servidor real, sem mock |
| Ciclo sobrevive a morte súbita | SIGKILL a meio de `run_cycle` | cofre com `status: running`, ciclo identificado |
| Motor stub confessado | `/agents` devolve `tem_modelo`, `motor_real` | stub reporta `heuristic-v1`, não «ONLINE» |
| Progresso da timeline mexe | run `46294860995` no emulador | `17 -> 50` depois de um ciclo |
| **Teste profundo do APK** | run `46684001768`, emulador real | **20 de 21**, zero falhas — ver §4 |

## 2. Não provado — não afirmar

| O quê | Porque não |
|---|---|
| A timeline no APK | **Provado no emulador** (run `46657158885`): sub-aba «Timeline» presente, **as seis fases desenhadas**, progresso `17 -> 50` depois de um ciclo, aba Terminal com eventos |
| ~~O APK actual compila~~ | **Compila**: run `46684001768`, job «Compilar APK» ✅, commit `46c60009` |
| A IA responde com um modelo | No CI não há GGUF; o teste reporta `provider: local` = stub. É o comportamento correcto, não uma falha — **contado à parte, não é verde** |
| O APK no link serve | Ramo `apk-artifact`, `app-debug.apk` de `46c60009`, `SHA256SUMS` `8f390317…`. Não o descarreguei para testar o download |
| 336 -> 348 | +4 do ciclo resiliente, +7 das cassettes, +6 do endpoint de artefactos, -5 substituídos. Num venv limpo não há falhas |

## 3. O que mudou nesta ronda

Três bugs reais, todos invisíveis enquanto eu corria um subconjunto de testes
num ambiente já “gordo”:

1. **MCP partido em instalação nova.** `vault_data/artifacts` não existe num
   clone limpo; o `server-filesystem` morre e o cliente só vê
   «EOF a espera de initialize». Agora os directórios autorizados são criados
   antes do arranque.
2. **`sintetizar(voz="masculina")` procurava `masculina.bin`.** As vozes
   chamam-se `pm_alex`. `disponivel()` dizia «pronto» e a falha só aparecia na
   síntese.
3. **O dump do emulador usava `adb shell cat`** — passa pelo pty e trunca.
   O script de botões, no mesmo emulador, abre as mesmas abas com `adb pull`.
4. **O teste profundo corria com o emulador desligado.** O
   `android-emulator-runner` desliga o AVD quando o bloco `script` dele
   acaba; o teste profundo era um passo *seguinte* do workflow. Não era
   intermitente: era impossível que passasse. Onze falhas durante quatro
   rondas, todas com a mesma causa — `adb: no devices/emulators found`.

A lição do ponto 4: foram precisas quatro rondas de CI porque eu corrigia
a peça que *parecia* errada (`tocar_aba`) em vez de perguntar porque é que
o ecrã não podia ser lido. Quando o diagnóstico finalmente imprimiu o
stderr do `adb`, a resposta estava na primeira linha.

## 4. O que ainda falta, por ordem de importância

1. **Verde no emulador** — melhor até agora: **12/19**. O que passou está
   provado; o que falha tem, em todas as rondas, sido bug do instrumento e
   não da app: o dump (`adb shell cat`), o sítio onde corria (emulador
   desligado), o ecrã de partida (o PayPal), o localizador (nós de área
   nula → toque em `0 0`). Todos corrigidos; **o último está por confirmar**.
2. ~~Cassettes de LLM~~ — **feito** (`backend/core/llm_cassettes.py`, 7 testes).
   Falta gravar as cassettes do modelo real: neste ambiente não há GGUF, e uma
   cassette inventada seria pior do que nenhuma.
3. ~~Medir alucinação~~ — **feito** (`backend/core/alucinacao.py`, 10 testes).
   A lacuna que a comparação com o `gpt-researcher` expôs. Falta ligá-la ao
   ciclo: avaliar cada artefacto antes de o dar como pronto.
3. ~~`[Ver PDF/MP4]`~~ — **feito**. `GET /api/artifact` com guarda contra
   `..`, botão no `PhaseStepper` só quando há ficheiro. Falta ver o botão
   aparecer no emulador com um artefacto real.
4. **Testes Kotlin novos** (14) escritos e nunca corridos.

---

## Como repetir as provas

```bash
# venv (não persiste entre sessões)
python3 -m venv .venv && .venv/bin/pip install fastapi==0.115.6 \
  uvicorn[standard]==0.34.0 pydantic==2.10.4 PyYAML httpx websockets \
  pytest pytest-asyncio numpy onnxruntime soundfile misaki phonemizer \
  paypal-server-sdk groq langfuse Pillow

# bateria completa
VAULT_DIR=$(mktemp -d) PYTHONPATH=$PWD .venv/bin/python -m pytest backend/tests -q

# o ciclo aguenta um kill?
PYTHONPATH=$PWD .venv/bin/python /tmp/t_kill2.py
```

**Aviso que já custou tempo:** `pip install -r backend/requirements.txt`
**não funciona** (`crewai==0.86.0` dá `ResolutionImpossible`). Instalar à mão,
como acima.

---

## Pesquisa em projectos vizinhos

Ver `docs/projectos_comparaveis.md`. Resumo honesto:

* Nenhum projecto comparável é uma holding que ganha dinheiro sozinha. Os mais
  próximos (MetaGPT, ChatDev) simulam uma empresa para escrever software; não
  têm tesouraria, aprovações humanas nem pagamentos.
* O que nos faltava não era funcionalidade de agentes: era **avaliação**.
  364 testes verificam o código; nenhum verificava o texto. `alucinacao.py`
  fecha essa lacuna.
* O que decidimos **não** copiar: grafos de estado do LangGraph (a nossa
  unidade é o ciclo com seis fases), AutoGPT e autogen (nenhum é MIT), e
  interfaces web (o utilizador não tem computador).

## 4. O teste profundo do APK — 20 de 21

Run `46684001768`, emulador Android real, APK instalado, backend a correr.

| # | O que se testou | Resultado |
|---|---|---|
| 0 | O backend responde antes de culpar a app | ✅ |
| 1 | O APK instalado tem a sub-aba Timeline | ✅ |
| 2 | As **seis fases** da timeline desenhadas | ✅ Caça, Validação, Produção, Qualidade, Aprovação, Pagamento |
| 3 | Um ciclo mexe na timeline | ✅ progresso `17 -> 50` |
| 4 | O Terminal antigo não desapareceu | ✅ abre e mostra eventos |
| 5 | Os números do ecrã batem com a API | ✅ património, e os **quatro cofres** |
| 5b | O endpoint de artefactos serve e recusa | ✅ `200` + `%PDF`; traversal `403` |
| 6 | A app não mente sobre o motor | ✅ diz **«SEM MODELO»** e «HEURISTIC-V1»; **17 agentes, igual à API** |
| 7 | Um agente real pelo backend | ⚪ não verificável — sem GGUF no CI, responde o stub, e a app não o disfarça |

**A única «falha» é a 7, e não é falha**: verifica-se que a app *não mente*
quando não há modelo. Isso foi provado na 6. O que não se pode provar aqui é
que o modelo responde, porque não há modelo.

### Como este número foi alcançado

De `3/14` a `20/21`. As duas últimas falhas eram do **instrumento**, não da
app — e vale a pena registá-las porque todas as seis da série se
parecem:

1. `adb shell cat` truncava o dump → `adb pull`;
2. o teste corria com o emulador desligado;
3. o teste começava no ecrã do PayPal, herdado do teste anterior;
4. nós Compose com `bounds="[0,0][0,0]"` → toque em (0,0);
5. o swipe atravessava a barra de navegação e **abria a aba Esquadrões**;
6. o `if` do motor era avaliado **antes** do scroll, e o diagnóstico vinha
   **depois**, dentro do ramo de falha — o relatório dizia ««SEM MODELO»: 1»
   e, na linha seguinte, «não avisa».

O sexto foi o mais instrutivo: o relatório contradizia-se a si próprio, e
foi essa contradição que o denunciou. **Um teste que se contradiz é mais
fácil de apanhar do que um teste que mente com coerência.**

## 5. O que continua a não estar provado

* Que a IA responde com um modelo real (não há GGUF no CI).
* Que o download do APK a partir do GitHub funciona no telemóvel do
  utilizador — o ficheiro existe no ramo, com soma de verificação, mas não o
  descarreguei.
* Que o Kokoro sintetiza **dentro do APK** (só foi provado em Python, no
  workspace, com amplitudes 16499/14686/20460).

## 6. O endereço do backend — o que ficou corrigido a 1 de Dezembro

A 29 de Novembro escrevi «eliminado de raiz». Não estava. Esta secção existe
para não voltar a acontecer a mesma coisa: uma afirmação de correção sem a
verificação que interessa.

**O erro:** verifiquei o texto do diálogo, a mensagem de erro e a existência
do botão «Descobrir» — três coisas que um `grep` confirma. Não verifiquei
**de onde vêm os candidatos**. O servidor publicava o seu URL no ramo
`estado-servidor`; o APK nunca lia esse ramo. O botão procurava num Gist
desligado, num endereço morto e em variantes que mudam a porta, não o nome
do túnel. Três greps verdes, zero ligações possíveis.

**O que mudou** (commit `d2536a3`):

| Antes | Depois |
|---|---|
| O servidor publicava, o APK não lia | `PublicacaoDeLigacao` lê o `ligacao.json` publicado |
| O ecrã pedia o endereço ao arrancar | A app **procura primeiro**; o ecrã é o último recurso |
| Aspas coladas entravam no endereço | `EndpointRules` limpa-as na entrada |
| As dicas falavam de PC e Wi-Fi | Falam de «Descobrir» e de https |

**Verificado:** 68 testes unitários Kotlin no CI (14 novos), incluindo um
que lê a publicação **real** do repositório e admite quando não há rede.
Compilação e testes: passo 16 do job «Compilar APK», `success`.

**Não verificado:** que a ligação se complete num run completo. O job
«Servir backend público» não correu, portanto a publicação não existia e a
secção 7b contou-se como **não verificável** — 20/22, 0 falhas, 2 não
verificáveis. Um verde por omissão aqui seria exactamente o erro que esta
secção documenta.

**O que continua a não estar resolvido:** o túnel morre com o processo. A
app encontra o endereço novo, mas o backend tem de estar a correr. Um
endereço permanente exige alojamento permanente.
