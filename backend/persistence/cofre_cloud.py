"""Espelho durável do cofre no Postgres do Supabase.

O cofre local (``vault_store``) continua a ser o caminho rápido: ficheiros JSON
com ``flock`` e escrita atómica. Este módulo acrescenta o que o host gratuito
não tem — **disco que sobrevive a reinícios** — sem mudar a API que 740 testes
já usam.

Contrato:

* **espelhar(nome, dados)** — chamado em cada escrita do cofre. Best-effort:
  falha não derruba o ciclo (a holding não pode parar por causa do backup), mas
  fica registada em ``estado()["ultimo_erro"]`` e no ``/health``. Silêncio
  seria pior: um espelho que falha em silêncio é um backup que não existe.
* **restaurar(nome)** — chamado quando o ficheiro local não existe (host
  acabado de acordar, disco efémero limpo). Se o Postgres tiver o documento,
  ele volta ao disco local e o ciclo continua de onde estava.
* **listar()** — todos os documentos (usado pela migração e por auditoria).

O que **não** faz: não escreve no Postgres a partir do APK, não expõe a chave, e
não decide conflitos entre duas instâncias a escrever ao mesmo tempo — a última
escrita ganha, e o ``updated_at`` do Postgres mostra quem foi. Multi-instância
não existe no plano gratuito (um host, um processo), por isso a dívida está
registada em ``docs/BLUEPRINT_V2.md`` em vez de resolvida com código que
ninguém usa.
"""

from __future__ import annotations

import threading
from typing import Any, Dict, Optional

from ..config.settings import settings
from ..core.clock import utcnow_iso
from ..core.logger import get_logger
from .supabase_rest import ErroSupabase, SupabaseRest

log = get_logger("persistence.cofre")


class CofreCloud:
    """Documentos do cofre no Postgres, acedidos por PostgREST."""

    TABELA = "cofre_documentos"

    def __init__(
        self,
        rest: Optional[SupabaseRest] = None,
        *,
        enabled: Optional[bool] = None,
    ) -> None:
        self._rest = rest
        self._enabled = enabled
        self._lock = threading.Lock()
        self._ultimo_erro: str = ""
        self._ultimo_erro_em: str = ""
        self._espelhados: int = 0
        self._falhas: int = 0
        self._restaurados: int = 0

    # ------------------------------------------------------------------ estado
    @property
    def rest(self) -> SupabaseRest:
        if self._rest is None:
            self._rest = SupabaseRest(settings.supabase_url, settings.supabase_service_key)
        return self._rest

    @property
    def ativo(self) -> bool:
        """True só quando está ligado E configurado. Nada de meias-verdades."""
        if self._enabled is not None:
            return bool(self._enabled) and self.rest.configurado
        return bool(settings.supabase_cofre_ativo) and self.rest.configurado

    def _registar_erro(self, exc: Exception) -> None:
        with self._lock:
            self._falhas += 1
            self._ultimo_erro = f"{type(exc).__name__}: {exc}"[:300]
            self._ultimo_erro_em = utcnow_iso()
        log.warning("Cofre cloud falhou: %s", exc)

    def estado(self) -> Dict[str, Any]:
        """Para o ``/health``: sem chave, sem URL completa, sem conteúdo."""
        with self._lock:
            return {
                "ativo": self.ativo,
                "configurado": self.rest.configurado,
                "tabela": self.TABELA,
                "espelhados": self._espelhados,
                "restaurados": self._restaurados,
                "falhas": self._falhas,
                "ultimo_erro": self._ultimo_erro or None,
                "ultimo_erro_em": self._ultimo_erro_em or None,
            }

    # ------------------------------------------------------------------ leitura
    def restaurar(self, nome: str) -> Optional[Dict[str, Any]]:
        """Devolve o documento do Postgres, ou ``None`` se não existir/falhar."""
        if not self.ativo:
            return None
        try:
            linhas = self.rest.selecionar(self.TABELA, filtros={"nome": f"eq.{nome}"}, limite=1)
        except ErroSupabase as exc:
            self._registar_erro(exc)
            return None
        if not linhas:
            return None
        conteudo = linhas[0].get("conteudo")
        if not isinstance(conteudo, dict):
            log.warning("Documento %s no Postgres não é um objecto JSON.", nome)
            return None
        with self._lock:
            self._restaurados += 1
        return conteudo

    def listar(self, limite: int = 50) -> Dict[str, Dict[str, Any]]:
        """Todos os documentos conhecidos, por nome. Falha => dicionário vazio."""
        if not self.ativo:
            return {}
        try:
            linhas = self.rest.selecionar(self.TABELA, limite=limite)
        except ErroSupabase as exc:
            self._registar_erro(exc)
            return {}
        documentos: Dict[str, Dict[str, Any]] = {}
        for linha in linhas:
            nome = linha.get("nome")
            conteudo = linha.get("conteudo")
            if isinstance(nome, str) and isinstance(conteudo, dict):
                documentos[nome] = conteudo
        return documentos

    # ------------------------------------------------------------------ escrita
    def espelhar(self, nome: str, dados: Dict[str, Any]) -> bool:
        """Upsert do documento. Nunca levanta: devolve ``True`` se gravou."""
        if not self.ativo:
            return False
        linha = {
            "nome": nome,
            "conteudo": dados,
            "versao": int(dados.get("schema_version", 1) or 1),
            "atualizado_em": utcnow_iso(),
        }
        try:
            self.rest.upsert(self.TABELA, linha, on_conflict=("nome",))
        except ErroSupabase as exc:
            self._registar_erro(exc)
            return False
        with self._lock:
            self._espelhados += 1
        return True


#: Instância partilhada. Construir não faz I/O nenhum — o cliente HTTP só nasce
#: no primeiro pedido, e o pedido só existe quando há URL e chave.
cofre_cloud = CofreCloud()

__all__ = ["CofreCloud", "cofre_cloud"]
