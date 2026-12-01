# O que está provado e o que não está

Última revisão: 2026-11-27. Este documento existe porque a pergunta
«está tudo a funcionar?» merece uma resposta com provas, não com
optimismo. Cada linha diz **como** foi verificado — e quando não foi,
diz isso.

---

## 1. Provado, com o comando à vista

| O quê | Como foi verificado | Resultado |
|---|---|---|
| Testes Python | `pytest backend/tests -q` num venv **limpo** | **335 passaram, 0 falharam, 5 saltados** |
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
| As abas do APK abrem no emulador | O dump do ecrã saía com 0 bytes. Corrigido (`adb pull`), **à espera de run verde** |
| O APK actual compila | Compilou no run `46643209053` (job ✅), mas o código mudou depois |
| A IA responde com um modelo | No CI não há GGUF; o teste reporta `provider: local` = stub. É o comportamento correcto, não uma falha |
| O APK no link serve | O ficheiro no workspace é antigo; só depois de run verde de compilação |
| 336 -> agora 335 | Um dos testes antigos foi substituído por 4 novos; o total mudou de composição, não de saúde |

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
   Quatro rondas de CI a culpar o `tocar_aba`, que estava correcto. O script
   de botões, no mesmo emulador, abre as mesmas abas com `adb pull`.

## 4. O que ainda falta, por ordem de importância

1. **Verde no emulador** — saber que as 14 verificações passam, não 3.
2. **Cassettes de LLM** — comparar com crewAI (242 cassettes) mostrou que os
   testes de LLM deles não tocam na rede. Nós não temos nenhuma: cada teste de
   IA depende de haver modelo. Sem isto, a IA nunca é testada no CI.
3. **`[Ver PDF/MP4]` por `artifact_path`** na sub-aba Timeline — o artefacto é
   produzido e o caminho existe, mas o APK não dá para o abrir.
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
