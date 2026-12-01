# O que está provado e o que não está

Última revisão: 2026-11-27. Este documento existe porque a pergunta
«está tudo a funcionar?» merece uma resposta com provas, não com
optimismo. Cada linha diz **como** foi verificado — e quando não foi,
diz isso.

---

## 1. Provado, com o comando à vista

| O quê | Como foi verificado | Resultado |
|---|---|---|
| Testes Python | `pytest backend/tests -q` num venv **limpo** | **364 passaram, 0 falharam, 5 saltados** |
| Medir alucinação | `alucinacao.avaliar` com a resposta real do modelo | apanha a alucinação, isola o valor inventado, não acusa texto correcto |
| Cassettes de IA | `pytest test_llm_cassettes.py` | 7 passaram, incl. teste de que não guarda chaves |
| Kokoro fala português | `kokoro_local.sintetizar(...)` nas 3 vozes PT | amplitudes **16499 / 14686 / 20460** (0 seria silêncio) |
| Pesos do Kokoro íntegros | `sha256sum models/kokoro/kokoro-q8.onnx` | `fbae9257…1478`, igual ao instalador |
| Vozes portuguesas presentes | `ls models/kokoro/voices` | 54 ficheiros, com `pf_dora`, `pm_alex`, `pm_santa` |
| MCP arranca e lista ferramentas | `pytest test_mcp_e_guardas.py` | **30 passaram** com servidor real, sem mock |
| Ciclo sobrevive a morte súbita | SIGKILL a meio de `run_cycle` | cofre com `status: running`, ciclo identificado |
| Motor stub confessado | `/agents` devolve `tem_modelo`, `motor_real` | stub reporta `heuristic-v1`, não «ONLINE» |
| Progresso da timeline mexe | run `46294860995` no emulador | `17 -> 50` depois de um ciclo |

## 2. Não provado — não afirmar

| O quê | Porque não |
|---|---|
| A timeline no APK | **Provado no emulador** (run `46657158885`): sub-aba «Timeline» presente, **as seis fases desenhadas**, progresso `17 -> 50` depois de um ciclo, aba Terminal com eventos |
| O APK actual compila | Compilou no run `46643209053` (job ✅), mas o código mudou depois |
| A IA responde com um modelo | No CI não há GGUF; o teste reporta `provider: local` = stub. É o comportamento correcto, não uma falha |
| O APK no link serve | O ficheiro no workspace é antigo; só depois de run verde de compilação |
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
