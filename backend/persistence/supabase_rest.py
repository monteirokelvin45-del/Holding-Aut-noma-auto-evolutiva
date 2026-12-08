"""Cliente mínimo do PostgREST do Supabase (sem SDK, sem dependência nova).

Porque não se usa o SDK oficial ``supabase-py``:

* traria dezenas de pacotes a um deploy que hoje tem 6 dependências;
* o que precisamos são três verbos HTTP: ``GET``, ``POST`` (upsert) e
  ``PATCH`` com filtro. O SDK faz o mesmo com mais superfície e mais
  breaking changes.

Segurança: a chave viaja no cabeçalho ``apikey``/``Authorization`` e **nunca**
aparece em excepções, logs ou respostas. ``ErroSupabase`` guarda apenas o
código HTTP e os primeiros 200 caracteres do corpo devolvido pelo servidor.

Este módulo não copia código de ninguém: é a documentação do PostgREST
traduzida em 90 linhas. Ver ``NOTICE.md``.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

import httpx

from ..core.logger import get_logger

log = get_logger("persistence.supabase")

#: Cabeçalho que faz o PostgREST devolver as linhas afetadas.
PREFER_REPRESENTATION = "return=representation"
#: Cabeçalho que transforma POST em upsert por chave primária.
PREFER_MERGE = "return=representation,resolution=merge-duplicates"


class ErroSupabase(Exception):
    """Falha de comunicação/persistência. Nunca contém a chave."""

    def __init__(self, mensagem: str, *, status: Optional[int] = None) -> None:
        super().__init__(mensagem)
        self.mensagem = mensagem
        self.status = status


class SupabaseRest:
    """Três verbos sobre uma tabela do Postgres do Supabase."""

    def __init__(
        self,
        url: str,
        chave: str,
        *,
        client: Optional[httpx.Client] = None,
        timeout_s: float = 15.0,
    ) -> None:
        self.url = (url or "").rstrip("/")
        self._chave = chave or ""
        self._client = client
        self.timeout_s = timeout_s

    @property
    def configurado(self) -> bool:
        return bool(self.url and self._chave)

    def _cliente(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=self.timeout_s)
        return self._client

    def _cabecalhos(self, prefer: Optional[str] = None) -> Dict[str, str]:
        headers = {
            "apikey": self._chave,
            "Authorization": f"Bearer {self._chave}",
            "Content-Type": "application/json",
        }
        if prefer:
            headers["Prefer"] = prefer
        return headers

    def _pedido(
        self,
        metodo: str,
        tabela: str,
        *,
        params: Optional[Dict[str, str]] = None,
        corpo: Optional[Any] = None,
        prefer: Optional[str] = None,
    ) -> Any:
        if not self.configurado:
            raise ErroSupabase("Supabase não configurado (SUPABASE_URL/CHAVE)")
        if not tabela or "/" in tabela:
            raise ErroSupabase(f"tabela inválida: {tabela!r}")
        alvo = f"{self.url}/rest/v1/{tabela}"
        try:
            resposta = self._cliente().request(
                metodo,
                alvo,
                params=params,
                json=corpo,
                headers=self._cabecalhos(prefer),
                timeout=self.timeout_s,
            )
        except httpx.TimeoutException as exc:
            raise ErroSupabase(f"timeout a falar com o Supabase: {exc}") from exc
        except httpx.HTTPError as exc:
            raise ErroSupabase(f"rede: {exc}") from exc
        if resposta.status_code >= 300:
            detalhe = (resposta.text or "")[:200].replace("\n", " ")
            raise ErroSupabase(
                f"HTTP {resposta.status_code}: {detalhe}",
                status=resposta.status_code,
            )
        if not resposta.content:
            return []
        try:
            return resposta.json()
        except ValueError as exc:
            raise ErroSupabase(f"resposta não-JSON: {exc}") from exc

    # ------------------------------------------------------------------ verbos
    def selecionar(
        self,
        tabela: str,
        *,
        filtros: Optional[Dict[str, str]] = None,
        colunas: str = "*",
        limite: int = 100,
    ) -> List[Dict[str, Any]]:
        params: Dict[str, str] = {"select": colunas, "limit": str(int(limite))}
        if filtros:
            params.update(filtros)
        dados = self._pedido("GET", tabela, params=params)
        if isinstance(dados, dict):  # PostgREST devolve lista; defender-nos.
            return [dados]
        return list(dados or [])

    def upsert(
        self,
        tabela: str,
        linha: Dict[str, Any],
        *,
        on_conflict: Sequence[str] = ("nome",),
    ) -> List[Dict[str, Any]]:
        """INSERT ... ON CONFLICT DO UPDATE, devolvendo as linhas gravadas."""
        params = {"on_conflict": ",".join(on_conflict)}
        dados = self._pedido("POST", tabela, params=params, corpo=[linha], prefer=PREFER_MERGE)
        return list(dados or []) if isinstance(dados, list) else [dados]

    def atualizar(
        self,
        tabela: str,
        *,
        filtros: Dict[str, str],
        valores: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """UPDATE ... WHERE <filtros>. Lista vazia = nada correspondeu."""
        if not filtros:
            # Um PATCH sem filtro reescrevia a tabela inteira. Nunca.
            raise ErroSupabase("atualizar() exige pelo menos um filtro")
        dados = self._pedido(
            "PATCH",
            tabela,
            params=filtros,
            corpo=valores,
            prefer=PREFER_REPRESENTATION,
        )
        return list(dados or []) if isinstance(dados, list) else [dados]


__all__ = ["PREFER_MERGE", "PREFER_REPRESENTATION", "ErroSupabase", "SupabaseRest"]
