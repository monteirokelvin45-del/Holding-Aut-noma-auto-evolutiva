# Sub-aba ✨ Timeline — o que foi feito e o que ficou provado

## O formato real (não um exemplo inventado)

Resposta de `GET /api/timeline/current`, gerada pelo backend a correr:

```json
{
  "mission_id": "m-1795972181",
  "titulo": "Ciclo de teste",
  "comecou_em": "2026-11-29T17:09:41+00:00",
  "actualizado_em": "2026-11-29T17:09:41+00:00",
  "activa": true,
  "progresso": 42,
  "fases": [
    { "id": "scout",     "nome": "Caça",      "agente": "scout_hunter",
      "icone": "🔍", "cor": "#38BDF8", "status": "done",
      "progress": 100, "eventos": 1 },
    { "id": "validator", "nome": "Validação", "agente": "demand_validator",
      "icone": "🧪", "cor": "#A78BFA", "status": "done",
      "progress": 100, "eventos": 1 },
    { "id": "factory",   "nome": "Produção",  "agente": "infoproducts_affiliate",
      "icone": "🏭", "cor": "#F59E0B", "status": "running",
      "progress": 60,  "eventos": 1 },
    { "id": "eval",      "nome": "Qualidade", "agente": "eval_judge",
      "icone": "⚖️", "cor": "#22C55E", "status": "waiting",
      "progress": 0,   "eventos": 0 },
    { "id": "approval",  "nome": "Aprovação", "agente": "approval_gate",
      "icone": "✋", "cor": "#F472B6", "status": "waiting",
      "progress": 0,   "eventos": 0 },
    { "id": "payout",    "nome": "Pagamento", "agente": "cfo_treasury",
      "icone": "💸", "cor": "#22D3EE", "status": "waiting",
      "progress": 0,   "eventos": 0 }
  ],
  "eventos": [
    { "mission_id": "m-1795972181", "phase_id": "scout",
      "agent": "scout_hunter", "icon": "🔍", "status": "done",
      "progress": 100, "summary": "Encontrei 3 nichos", "detail": "",
      "tokens": 100, "cost_usd": 0.0, "duration_ms": 0,
      "timestamp": "2026-11-29T17:09:41+00:00", "sequence": 0 }
  ],
  "tokens_total": 300,
  "custo_total_usd": 0.0,
  "ultima_sequence": 0
}
```

O `progresso: 42` não é arbitrário: duas fases feitas valem 2, uma a correr
vale 0,5, sobre 6 fases → `2,5/6 = 41,7 %`. Uma barra que inventa números é
pior do que não ter barra.

## Ficheiros criados

| Ficheiro | Papel |
|---|---|
| `backend/core/mission_timeline.py` | Converte eventos do bus em fases |
| `backend/tests/test_mission_timeline.py` | 32 testes |
| `android_apk/.../data/TimelineModels.kt` | Mission, Phase, TimelineEvent |
| `android_apk/.../data/TimelineViewModel.kt` | WS + polling + cache |
| `android_apk/.../ui/components/AgentAvatar.kt` | Círculo com emoji e pulso |
| `android_apk/.../ui/components/PhaseStepper.kt` | Seis bolinhas + barra |
| `android_apk/.../ui/components/TimelineCard.kt` | Card expansível |
| `android_apk/.../ui/screens/AgentsTimelineScreen.kt` | Ecrã principal |
| `android_apk/.../test/.../TimelineModelsTest.kt` | 7 testes |

## O que ficou provado, e como

| Afirmação | Prova |
|---|---|
| As seis fases e a ordem | `test_seis_fases_na_ordem_certa` |
| Progresso não inventa | `test_fase_sem_evento_fica_waiting` |
| WS não duplica backlog | `test_sequencia_repetida_nao_duplica` |
| Nenhum segredo vaza | `test_token_nao_aparece_no_snapshot` |
| Cache sobrevive o offline | `test_offline_fallback_rele_a_ultima_missao` |
| `/ws/live` continua vivo | `test_ws_live_continua_a_existir` |
| O APK compila e os testes passam | run `46289279877`, **success** |

**Suíte Python: 309 passed** (eram 277).

## Um bug que não era da timeline

O teste do segredo falhou à primeira e revelou algo maior: o `redact()` do
`runtime_bus` **não limpava `{'api_key': 'segredo'}`**. O padrão exigia a
chave sem aspas, e um `dict` impresso com `str()` traz sempre aspas. Todo o
produto — não só a timeline — deixava passar segredos nesse formato.

Corrigido. Verificado com seis formatos e sem falsos positivos.

## O que ainda não sei

Não vi a timeline **no telemóvel**. O APK compilou e os testes correram,
mas o sandbox não tem Android. A prova visual tem de ser tua: instalar e
olhar para o separador «Ao Vivo».
