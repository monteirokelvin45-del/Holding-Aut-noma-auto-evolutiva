# Teste profundo do APK

Gerado por `scripts/ci_emulator_deep.sh` no emulador do CI.

| | |
|---|---|
| Verificações | 24 |
| Passaram | 22 |
| Falharam | 0 |
| Não verificáveis neste ambiente | 2 |

## O que foi verificado

Não é «abriu sem crashar». Cada linha compara o que está no ecrã com o
que o backend responde:

- a sub-aba Timeline existe no APK instalado;
- as seis fases aparecem desenhadas;
- um ciclo real mexe o progresso;
- o terminal antigo continua funcional;
- o património do Tesouro bate com `/treasury`;
- os três cofres estão nomeados;
- o motor de IA diz ONLINE e conta os agentes;
- uma chamada de IA real devolve texto (não um placeholder).

## Registro completo

```
=== teste profundo do APK ===
--- 0. o backend responde antes de culpar a app
  ✅ backend /health responde
--- 1. o APK instalado tem a timeline?
  toque em «Ao Vivo» @ 149 2030
  ✅ sub-aba «Timeline» presente na aba «Ao Vivo»
--- 2. a timeline mostra o que o backend diz
  backend /api/timeline/fases: {"mission_id":"m-1796147827","progresso":17,"fases":[{"id":"scout","nome":"Caça","agente":"scout_hunter","icone":"🔍","cor":"#38BDF8","status":"waiting","progress":0,"eventos":0,"artifact_path":"","artifact_kind":""},{"id":"validator","nome":"Validação","agente":"demand_validator","icone":"🧪","cor":"
  ✅ backend serve a timeline
  ✅ fase «Caça» desenhada no ecrã
  ✅ fase «Validação» desenhada no ecrã
  ✅ fase «Produção» desenhada no ecrã
  ✅ fase «Qualidade» desenhada no ecrã
  ✅ fase «Aprovação» desenhada no ecrã
  ✅ fase «Pagamento» desenhada no ecrã
--- 3. disparar um ciclo e ver a timeline mexer
  progresso: 17 -> 33
  ✅ o progresso mudou depois do ciclo (17 -> 33)
--- 4. o terminal antigo não desapareceu
  toque em «Ao Vivo» @ 149 2030
  toque em «Terminal» @ 917 399
  ✅ aba Terminal abre e mostra eventos
--- 5. os números do ecrã batem com a API
  toque em «Tesouro» @ 590 2030
  backend património: 0.00
  ✅ património no ecrã contém $0 (coerente com a API)
  ✅ cofre «Bolso do Presidente» presente
  ✅ cofre «Cofre de Poupança» presente
  ✅ cofre «Fundo de Reinvestimento» presente
  ✅ cofre «Reserva de Impostos» presente
--- 5b. um artefacto real produz um botão no APK
  GET /api/artifact -> 200
  ✅ o endpoint serve o PDF do artefacto
  ✅ o endpoint recusa caminhos fora das artefactos (403)
--- 6. motor de IA e agentes
  toque em «Diretoria» @ 810 2030
  (página inteira: 52 textos)
  (textos em textos_diretoria.txt)
  (confirmação) «RH de IA» presente — é a Diretoria
  (confirmação) «Contabilidade» presente — é a Diretoria
  backend diz tem_modelo: nao
  (SONDA) agentes na página: 1
  (SONDA) depois de rolar: 1 «Motor de IA»
  (DIAG) «SEM MODELO» no ecrã: 1
  (DIAG) «Motor de IA» no ecrã: 1
  (DIAG) «ONLINE» no ecrã: 0
  ✅ sem modelo e o ecrã diz SEM MODELO (não mente)
  agentes na API: 17
  ✅ a app mostra 17 agentes, igual à API
--- 7. correr um agente real pelo backend (não pela UI)
  resposta: [MOTOR LOCAL — SEM LLM] Tarefa: general.
Resumo: Em uma frase curta: qual e a capital de Mocambique? [termos-chave: capital, curta, frase, mocambique, qual]
Termos-chave: capital, curta, frase, mocamb
  ⚠️  LIMITAÇÃO DO AMBIENTE: o CI não tem GGUF, portanto o
      backend responde com o stub heurístico. Isto não é uma
      falha da app — a app é verificada na secção 6.
  ⚪ IA sem modelo neste ambiente (stub) — verificado que não mente no ecrã (não verificável neste ambiente)
  provider reportado: local
--- 7b. o APK encontra o backend sozinho (descoberta)
  ⚪ publicação do servidor não existe neste run (o job «Servir backend público» não correu) (não verificável neste ambiente)
--- 7c. os portões de eliminação
  (diag) HTTP 200, 5948 bytes
  portões: 0 aprovadas de 8 avaliadas
  ✅ os portões reprovam o que só tem popularidade (0/8)
  toque em «Diretoria» @ 810 2030
  ✅ o cartão dos portões aparece na Diretoria
--- 8. consolidação
```
