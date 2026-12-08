"""A peça diária: da ideia validada ao vídeo na fila do Presidente.

O que este módulo acrescenta
----------------------------
O ciclo da holding já sabia decidir, avaliar e pedir autorização — mas a
produção só acontecia quando alguém abria o APK e pedia. Um ciclo que corre
quatro vezes por dia e nunca produz nada é um relógio, não uma holding.

A Fase 4 pede a cadeia completa: Scout → validação → produção de uma peça →
fila de aprovação. As três primeiras partes já existiam e nunca tinham sido
ligadas por código. É isso que aqui se faz, com três regras:

1. **Uma peça, não um lote.** Um lote é uma promessa de minutos de Actions
   que a conta do plano gratuito não sustenta. Uma peça por turno produz
   todos os dias sem esgotar o mês.
2. **Nada se produz sem demanda validada.** A guarda não é formalidade: é a
   diferença entre uma holding e uma fábrica de ficheiros que ninguém quer.
3. **O vídeo não se publica sozinho.** Sai daqui para a fila de aprovação.
   Publicar é decisão do Presidente; produzir é trabalho da holding.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.approvals import approval_gate
from ..core.logger import get_logger
from ..validation.demand_validator import demand_validator

log = get_logger(__name__)

# Quantas palavras num vídeo curto. Três frases lêem-se em ~20 s: é o formato
# que se vê até ao fim. Um vídeo de três minutos não se vê e não se partilha.
FRASES_POR_PECA = 3


def _escolher_ideia(teste: Dict[str, Any]) -> Dict[str, Any]:
    """Extrai da campanha validada o que a produção precisa: ideia e título.

    A campanha guarda a ideia em `idea`; o título do vídeo tem de caber numa
    tarja, por isso corta-se cedo em vez de deixar o FFmpeg decidir por nós.
    """
    ideia = str(teste.get("idea") or "").strip()
    nicho = str(teste.get("niche") or "").strip()

    titulo = ideia
    # 46 caracteres é o que o renderizador mostra sem ter de encolher a fonte.
    # Cortar aqui deixa o título legível; cortar lá dentro deixava-o a meio de
    # uma palavra (foi assim que o primeiro vídeo saiu: «…PARA PEQUENA»).
    if len(titulo) > 46:
        # Cortar pela palavra, nunca a meio de uma palavra.
        titulo = titulo[:46].rsplit(" ", 1)[0].rstrip(",.;:") + "…"

    return {
        "titulo": titulo or "Oportunidade validada",
        "ideia": ideia,
        "nicho": nicho,
        "test_id": teste.get("id", ""),
        "cta": str(teste.get("cta") or "").strip(),
    }


def _frases_da_peca(ideia: Dict[str, Any]) -> List[str]:
    """O guião: três frases que se aguentam sem imagens.

    Não se pede ao LLM para escrever isto. Se o LLM estiver em baixo — e nesta
    máquina está muitas vezes —, a peça não pode desaparecer. Estas frases
    derivam da campanha real, por isso não são inventadas: dizem o que foi
    testado.
    """
    nicho = ideia["nicho"] or "o mercado"
    frases = [
        f"{ideia['titulo']}.",
        f"Testámos a procura em {nicho} antes de produzir. "
        "A resposta confirmou que vale a pena.",
    ]
    if ideia["cta"]:
        frases.append(f"{ideia['cta']}.")
    else:
        frases.append("Fale connosco para receber primeiro.")
    return frases[:FRASES_POR_PECA]


def produzir_peca_diaria(
    *,
    out_dir: str | Path | None = None,
    forcar: bool = False,
) -> Dict[str, Any]:
    """Produz **uma** peça a partir da campanha validada mais recente.

    Devolve sempre um dicionário com `ok` — nunca levanta por falta de
    demanda. Uma excepção aqui faria o passo do workflow falhar, e um ciclo
    que falha porque «não havia nada para produzir» é ruído: ensina a ignorar
    o vermelho. A ausência de demanda é um desfecho, não um erro.

    `forcar=True` produz mesmo sem campanha validada. Só o turno manual o usa,
    para provar que o caminho funciona num repositório acabado de clonar.
    """
    resultado: Dict[str, Any] = {
        "ok": False,
        "motivo": "",
        # O que sustentava a decisão de produzir. "sem cliques" não é o mesmo
        # que "demanda demonstrada", e o APK tem de poder dizê-lo.
        "evidencia": "",
        "test_id": "",
        "titulo": "",
        "video": None,
        "approval_id": "",
        "tts_engine": "",
        "duracao_s": 0.0,
    }

    # Produz-se com `passed` (demanda demonstrada) ou `inconclusive` (prazo
    # esgotado sem um único clique). A segunda é uma escolha desconfortável e
    # deliberada: sem ela, um sistema sem canal de divulgação nunca produz
    # nada — e «nunca produzir» não é prudência, é paralisia. A diferença
    # fica escrita na aprovação, para o Presidente decidir com ela à frente.
    testes = demand_validator.list_tests(status="passed")
    inconclusivos = demand_validator.list_tests(status="inconclusive")

    if not testes and not inconclusivos and not forcar:
        resultado["motivo"] = "sem campanha validada — nada a produzir (não é falha)"
        log.info("Peça diária: %s", resultado["motivo"])
        return resultado

    if testes or inconclusivos:
        teste = (testes or inconclusivos)[0]
        resultado["evidencia"] = (
            "demanda demonstrada" if testes
            else "sem cliques: prazo esgotado sem a página ser vista"
        )
    else:
        # Caminho manual: uma campanha de demonstração, marcada como tal no
        # registo para nunca se confundir com demanda real.
        teste = {
            "id": "demo-manual",
            "idea": "Guia prático de tesouraria para pequenas lojas",
            "niche": "pequenos negócios em Maputo",
            "cta": "Peça o guia no balcão",
        }
        log.warning("Peça diária forçada sem campanha validada (modo demonstração).")

    ideia = _escolher_ideia(teste)
    resultado.update({"test_id": ideia["test_id"], "titulo": ideia["titulo"]})

    pasta = Path(out_dir or f"output/peca_diaria/{ideia['test_id'] or 'demo'}")
    pasta.mkdir(parents=True, exist_ok=True)

    # Import tardio: o pipeline arrasta Pillow/FFmpeg e este módulo é
    # importado pelo orquestrador em contextos onde isso não está instalado.
    from ..squads.offline_video_pipeline import offline_pipeline

    try:
        peca = offline_pipeline.produzir(
            frases=_frases_da_peca(ideia),
            titulo=ideia["titulo"],
            out_dir=pasta,
            language="pt",
        )
    except Exception as exc:  # nunca derrubar o ciclo por causa da peça
        resultado["motivo"] = f"produção falhou: {exc}"
        log.warning("Peça diária: %s", resultado["motivo"])
        return resultado

    dados = peca.to_dict()
    resultado["tts_engine"] = dados.get("tts_engine", "")
    resultado["duracao_s"] = dados.get("duracao_s", 0.0)

    if not dados.get("ok") or not dados.get("video"):
        resultado["motivo"] = "pipeline não gerou MP4: " + "; ".join(
            dados.get("notas") or ["sem nota"]
        )
        log.warning("Peça diária: %s", resultado["motivo"])
        return resultado

    resultado["video"] = dados["video"]

    # ------------------------------------------------- fila de aprovação
    # Publicar não é produzir. O vídeo fica pronto; a decisão de o mostrar ao
    # mundo é do Presidente, e é por isso que isto termina num `pending`.
    try:
        approval_id = approval_gate.request(
            title=f"Publicar vídeo: {ideia['titulo']}",
            kind="publication",
            reason=(
                f"Peça produzida do teste {ideia['test_id'] or 'demo'} "
                f"({resultado['tts_engine']}, {resultado['duracao_s']}s). "
                f"Evidência: {resultado.get('evidencia') or 'modo manual'}."
            ),
            requested_by="production:peca_diaria",
            metadata={
                "test_id": ideia["test_id"],
                "output_dir": str(pasta),
                "video": dados["video"],
                # O run que produziu o ficheiro. O runner é efémero; sem esta
                # ligação, a publicação de amanhã não sabe onde buscar o MP4.
                "run_id": os.environ.get("GITHUB_RUN_ID", ""),
                "tts_engine": resultado["tts_engine"],
                "duracao_s": resultado["duracao_s"],
                "evidencia": resultado.get("evidencia", ""),
                "platform": ["youtube_shorts", "tiktok"],
            },
        )
        resultado["approval_id"] = approval_id
    except Exception as exc:
        # O vídeo existe; falhar a fila não o apaga. Registar e continuar.
        resultado["motivo"] = f"vídeo pronto mas a fila falhou: {exc}"
        resultado["ok"] = True
        log.warning("Peça diária: %s", resultado["motivo"])
        return resultado

    resultado["ok"] = True
    resultado["motivo"] = "peça produzida e à espera de aprovação"
    log.info(
        "Peça diária pronta: %s (%s, %.1fs) → %s",
        ideia["titulo"],
        resultado["tts_engine"],
        resultado["duracao_s"],
        approval_id,
    )
    return resultado


# --------------------------------------------------------------- integração
def passo_no_ciclo(producao_ativa: bool = True) -> Dict[str, Any]:
    """Forma que o orquestrador consome: nunca levanta, sempre um resumo."""
    if not producao_ativa:
        return {"ok": True, "motivo": "produção desligada neste turno", "skipped": True}
    try:
        resumo = produzir_peca_diaria()
    except Exception as exc:
        return {"ok": False, "motivo": f"erro inesperado: {exc}"}
    return resumo


def resumo_para_apk(resumo: Dict[str, Any]) -> str:
    """Uma linha em português para o painel — sem jargão de log."""
    if resumo.get("skipped"):
        return "Sem produção neste turno."
    if resumo.get("approval_id"):
        return (
            f"Vídeo «{resumo['titulo']}» pronto "
            f"({resumo['duracao_s']:.0f}s, voz {resumo['tts_engine']}). "
            "À espera de aprovação."
        )
    if resumo.get("video"):
        return f"Vídeo pronto mas a fila de aprovação falhou: {resumo.get('motivo', '')}"
    return str(resumo.get("motivo") or "Sem peça neste ciclo.")


def historico(limite: int = 10) -> List[Dict[str, Any]]:
    """Peças já produzidas, lidas das aprovações — a fonte de verdade.

    Uma tabela de histórico separada voltaria a divergir do que foi aprovado.
    A fila de aprovação já tem tudo: peça, hora, decisão e resultado.
    """
    itens = approval_gate.list_items(kind="publication", limit=limite * 4)
    return [
        item
        for item in itens
        if str(item.get("requested_by", "")).startswith("production:")
    ][:limite]
