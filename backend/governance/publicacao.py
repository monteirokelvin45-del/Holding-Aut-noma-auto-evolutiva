"""Executar as publicações que o Presidente aprovou (Fase 4, ponto 2).

## O que faltava, exactamente

A Fase 4 pede que «toda a decisão de gasto/postagem crie um `pending` para o
APK». A parte de **criar** o `pending` está feita: o esquadrão de infoprodutos
cria uma aprovação de tipo `publication` quando acaba uma peça.

Faltava o outro lado. Uma aprovação que fica `approved` num ficheiro e não
faz nada é pior do que não existir: o Presidente carrega em «Aprovar», a app
diz «aprovado», e a loja continua igual. Ele conclui que o botão não funciona
— e tem razão.

Este módulo fecha o ciclo: lê as aprovações de publicação já aprovadas e
publica-as na loja, uma única vez cada.

## As três regras que fazem isto ser seguro

1. **Só `approved`.** Um `pending` não se publica. Um `rejected` nunca.
2. **Uma vez só.** Depois de publicar, a aprovação leva `execution_result`
   (com `executed_at`). Sem isto, cada ciclo republicaria a mesma peça, e o
   catálogo encheria de duplicados. A primeira versão lia a marca em
   `metadata` — campo que ninguém escreve — e republicava tudo.
3. **Um erro numa peça não pára as outras.** Cada publicação aprovada é
   independente; a falha de uma fica registada nela própria e as seguintes
   seguem.

## Dois tipos de peça, dois destinos

Um infoproduto é HTML: vai para a loja. Um vídeo é um MP4 de 1-2 MB: não cabe
na loja nem faz sentido lá. Publicar um vídeo é pô-lo onde o Presidente o
possa ver e descarregar — o ramo `media/pecas` do repositório, servido pelo
GitHub. É o mesmo mecanismo que já guarda o APK (`apk-artifact`): um ramo
público com um ficheiro, sem integração nenhuma, sem chave nenhuma.

Não se publica em TikTok/YouTube. Isso exigiria credenciais que não existem
e uma API que este ambiente não alcança; fingir que se publicou seria o pior
desfecho possível. O que aqui se entrega é verificável: um URL que abre o
vídeo.

## Porque é que isto não decide nada

Não é este módulo que decide publicar: ele **obedece** a uma aprovação que já
existe. Toda a autoridade está no portão humano do `approval_gate`; aqui só há
execução e registo. Se o ficheiro de aprovações estiver vazio, não acontece
nada — e é isso que se espera.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from ..core.logger import get_logger

log = get_logger("governance.publicacao")

__all__ = ["executar_publicacoes_aprovadas"]


def _produto_da_aprovacao(item: Dict[str, Any]) -> Optional[Any]:
    """Reconstrói o ``Produto`` a partir do que a aprovação guardou.

    Devolve ``None`` quando falta o essencial. Publicar um produto sem
    ficheiro de entrega criaria uma página de loja que não entrega nada — pior
    do que não publicar.
    """
    from ..squads.storefront_publisher import Produto

    meta = item.get("metadata") or {}
    output_dir = str(meta.get("output_dir") or "")
    if not output_dir:
        return None

    # O ficheiro de entrega é o HTML do pacote, que o esquadrão escreveu ao
    # lado do pacote.json. Procura-se em vez de se adivinhar o nome: o slug
    # muda com o título da peça.
    from pathlib import Path

    directoria = Path(output_dir)
    if not directoria.is_dir():
        return None
    candidatos = sorted(directoria.glob("*.html"))
    if not candidatos:
        return None

    titulo = str(item.get("title") or "").removeprefix("Publicar: ").strip()
    return Produto(
        id=str(meta.get("squad_id") or item.get("requested_by") or "produto"),
        titulo=titulo[:120] or "Produto sem título",
        resumo=str(item.get("reason") or "")[:240],
        descricao=str(item.get("reason") or "")[:2000],
        preco_usd=round(float(meta.get("price_usd") or 0.0), 2),
        ficheiro_entrega=str(candidatos[0]),
        tags=[str(t)[:40] for t in (meta.get("platform") or [])][:8],
        sqad_id=str(meta.get("squad_id") or ""),
    )


def executar_publicacoes_aprovadas(
    *,
    limite: int = 3,
    aprovo_por: str = "ciclo_automatico",
) -> Dict[str, Any]:
    """Publica na loja o que já foi aprovado e ainda não foi publicado.

    Devolve um resumo com o que foi publicado, o que falhou e o que foi
    saltado — os três, não só o sucesso. Um resumo que só conta os sucessos
    esconde exactamente a informação que interessa quando algo corre mal.
    """
    from ..core.approvals import approval_gate
    from ..squads.storefront_publisher import storefront

    resumo: Dict[str, Any] = {
        "publicados": [],
        "falhados": [],
        "saltados": [],
        "total_aprovadas": 0,
    }

    try:
        aprovadas = approval_gate.list_items(status="approved", kind="publication", limit=100)
    except Exception as exc:  # o cofre pode não existir ainda
        log.warning("Não foi possível ler as aprovações de publicação: %s", exc)
        return resumo

    resumo["total_aprovadas"] = len(aprovadas)

    pendentes_de_execucao: List[Dict[str, Any]] = []
    for item in aprovadas:
        # O registo da execução vive em `execution_result`, não em `metadata`.
        #
        # A primeira versão deste módulo lia `metadata["executed_at"]` — campo
        # que ninguém escreve. O resultado era o pior possível: a publicação
        # corria, era marcada, e **no ciclo seguinte voltava a correr**, porque
        # a marca estava num sítio e a leitura noutro. Apanhado por um teste de
        # duas passagens, não por leitura de código.
        execucao = item.get("execution_result") or {}
        if execucao.get("executed_at"):
            resumo["saltados"].append(
                {
                    "id": item.get("id"),
                    "motivo": "já publicado em " + str(execucao["executed_at"]),
                }
            )
            continue
        pendentes_de_execucao.append(item)
        if len(pendentes_de_execucao) >= limite:
            break

    for item in pendentes_de_execucao:
        approval_id = str(item.get("id") or "")
        meta = item.get("metadata") or {}

        # ---- vídeo: vai para o arquivo de mídia, não para a loja ----------
        if str(meta.get("video") or "").strip():
            # Um vídeo aprovado num ciclo anterior já foi arquivado quando a
            # aprovação foi executada; o URL fica no resultado e não se
            # republica. (Chegámos aqui porque `executed_at` está vazio.)
            video = Path(str(meta["video"]))
            if not video.is_file():
                # O ficheiro vive no runner que o produziu. Se o passo de
                # mídia do workflow não o tiver buscado, dizê-lo é o único
                # desfecho honesto — não se marca como publicado.
                resumo["saltados"].append({
                    "id": approval_id,
                    "motivo": (
                        "vídeo fora deste runner e sem artefacto acessível "
                        "(run_id ausente ou artefacto expirado)"
                    ),
                })
                continue
            from .arquivo_midia import publicar_video_aprovado

            url = publicar_video_aprovado(
                approval_id=approval_id,
                titulo=str(item.get("title") or ""),
                video_local=meta.get("video"),
                run_id=str(meta.get("run_id") or ""),
            )
            if not url:
                resumo["falhados"].append({
                    "id": approval_id, "erro": "não foi possível arquivar o vídeo",
                })
                continue
            approval_gate.marcar_executada(
                approval_id,
                executed_by=aprovo_por,
                resultado={"url_publica": url, "tipo": "video",
                           "bytes": video.stat().st_size},
            )
            resumo["publicados"].append({
                "id": approval_id, "tipo": "video",
                "titulo": str(item.get("title") or "")[:80], "url_publica": url,
            })
            log.info("Vídeo %s publicado: %s", approval_id, url)
            continue

        # ---- infoproduto: vai para a loja --------------------------------
        produto = _produto_da_aprovacao(item)
        if produto is None:
            resumo["saltados"].append(
                {"id": approval_id, "motivo": "sem ficheiro de entrega no cofre"}
            )
            continue
        try:
            publicado = storefront.publicar([produto])
            # Marcar DEPOIS de publicar, nunca antes: se o processo morrer a
            # meio, é melhor republicar (idempotente por id) do que marcar
            # como feito algo que não aconteceu.
            approval_gate.marcar_executada(
                approval_id,
                executed_by=aprovo_por,
                resultado={
                    "url_publica": publicado.get("url_publica"),
                    "produto_id": produto.id,
                },
            )
            resumo["publicados"].append(
                {
                    "id": approval_id,
                    "produto_id": produto.id,
                    "titulo": produto.titulo,
                    "url_publica": publicado.get("url_publica"),
                }
            )
            log.info("Publicação %s executada: %s", approval_id, produto.titulo[:60])
        except Exception as exc:
            log.warning("Publicação %s falhou: %s", approval_id, exc)
            resumo["falhados"].append({"id": approval_id, "erro": str(exc)[:200]})

    return resumo


def executar_publicacao(approval_id: str, *, aprovo_por: str = "apk") -> Dict[str, Any]:
    """Publica **uma** aprovação concreta, a que o Presidente acabou de aprovar.

    Existe porque o ciclo corre de 6 em 6 horas (agora de 4 em 4): sem isto,
    o Presidente carrega em «Aprovar» no APK, a app responde «aprovado», e a
    peça só aparece horas depois — ou nunca, se a aprovação for executada por
    um caminho que não conhece este tipo. Era exactamente isso que acontecia:
    `execute_approved` não tinha ramo para `publication` e respondia «item
    aprovado sem efeito automático». O botão parecia avariado porque estava.
    """
    from ..core.approvals import approval_gate

    item = approval_gate.get(approval_id)
    if item.status != "approved":
        return {"ok": False, "motivo": f"estado '{item.status}', não 'approved'"}

    execucao = item.execution_result or {}
    if execucao.get("executed_at"):
        return {
            "ok": True,
            "ja_publicado": True,
            "url_publica": execucao.get("url_publica"),
        }

    resumo = executar_publicacoes_aprovadas(limite=1, aprovo_por=aprovo_por)
    for publicado in resumo["publicados"]:
        if publicado["id"] == approval_id:
            return {"ok": True, "url_publica": publicado.get("url_publica"),
                    "tipo": publicado.get("tipo", "produto")}
    for falhado in resumo["falhados"]:
        if falhado["id"] == approval_id:
            return {"ok": False, "motivo": falhado.get("erro", "falha desconhecida")}
    for saltado in resumo["saltados"]:
        if saltado["id"] == approval_id:
            return {"ok": False, "motivo": saltado.get("motivo", "saltado")}
    return {"ok": False, "motivo": "não estava na fila (limite de 1 por chamada)"}
