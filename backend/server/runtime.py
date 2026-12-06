"""Composição do servidor dedicado: fila + réplica + batimento + rotas.

Este ficheiro é o único sítio onde as peças se ligam umas às outras. As peças
(``autonomous_server.py``) não sabem umas das outras, e as rotas
(``server_routes.py``) não sabem construir nada — recebem um ``ServidorRuntime``
pronto em ``app.state.servidor``.

## Porque não montar noutro processo

O APK fala com **um** endereço. Um processo separado só para a fila obrigaria a
dois túneis, dois health checks e um mecanismo para os ligar. Uma holding com um
Presidente e um telefone não precisa dessa topologia.

## Arranque preguiçoso

``montar()`` só corre quando ``settings.servidor_autonomo_ativo`` é verdadeiro.
Um import de ``backend.main`` nos testes não deve criar um ``estado.db`` nem
lançar threads: efeitos colaterais no import são a razão pela qual metade dos
testes deste projecto precisou de fixtures ``autouse`` a limpar cofres.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from backend.api.server_routes import _LivroDeEventos, servidor_router
from backend.config.settings import settings
from backend.server.autonomous_server import (
    LitestreamGitSync,
    ServerHeartbeatDaemon,
    SQLiteTaskQueue,
    TaskWorker,
)

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Handlers de trabalho
# ---------------------------------------------------------------------------
def _handler_replicar(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Trabalho ``replicar``: corre um backup assinado.

    O runtime é resolvido no momento da chamada, não fechado no handler: o
    handler tem de sobreviver a um runtime reconstruído.
    """
    runtime = ServidorRuntime.actual()
    if runtime is None:
        raise RuntimeError("Sem runtime de servidor: não há o que replicar.")
    return runtime.sincronizador.replicar()


def _handler_verificar_ledger(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Trabalho ``verificar_ledger``: corre a auditoria aritmética do CFO.

    Não corrige nada. Um trabalho que «corrige» finanças sozinho é um trabalho
    que ninguém consegue explicar depois.
    """
    from backend.finance.cfo_treasury import cfo

    return cfo.audit()


def _handler_varrer_tunel(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Trabalho ``varrer_tunel``: diz se o túnel público responde, e onde.

    Só faz sentido quando existe ``url_tunel``; sem túnel devolve
    ``{"tunel": None}`` em vez de falhar — não haver túnel é o estado normal de
    um servidor local.
    """
    import urllib.error
    import urllib.request

    runtime = ServidorRuntime.actual()
    url = runtime.url_tunel() if runtime else ""
    if not url:
        return {"tunel": None, "motivo": "sem túnel público"}
    try:
        with urllib.request.urlopen(f"{url.rstrip('/')}/health", timeout=10) as resposta:
            return {"tunel": url, "status": resposta.status}
    except urllib.error.URLError as exc:
        raise RuntimeError(f"túnel {url} não responde: {exc}") from exc


#: Mapa nome->função. ``/tasks/enqueue`` valida contra estas chaves: um nome
#: desconhecido devolve 422 em vez de ir parar à dead-letter.
HANDLERS: Dict[str, Callable[[Dict[str, Any]], Any]] = {
    "replicar": _handler_replicar,
    "verificar_ledger": _handler_verificar_ledger,
    "varrer_tunel": _handler_varrer_tunel,
}


# ---------------------------------------------------------------------------
# Runtime
# ---------------------------------------------------------------------------
class ServidorRuntime:
    """Tudo o que o servidor dedicado precisa, num objecto.

    ``actual()`` é um singleton de processo usado pelos handlers. Existe porque
    um handler corre numa thread e não recebe o ``app`` — a alternativa seria
    passar o app por todo o lado.
    """

    _instancia: Optional["ServidorRuntime"] = None

    def __init__(
        self,
        raiz: Path,
        *,
        url_tunel: Optional[Callable[[], str]] = None,
        estados_de_agentes: Optional[Callable[[], Dict[str, Any]]] = None,
    ) -> None:
        self.raiz = Path(raiz).resolve()
        self.raiz.mkdir(parents=True, exist_ok=True)

        self.fila = SQLiteTaskQueue(self.raiz / "estado.db")
        self.sincronizador = LitestreamGitSync(
            banco=self.raiz / "estado.db",
            # Callable: o livro vive no cofre, cujo root vem de settings e pode
            # ser trocado por uma fixture sem reconstruir o runtime.
            ledger=lambda: Path(settings.vault_path) / "ledger.json",
            chave=self._chave_hmac(self.raiz),
            dono_repo=settings.servidor_replica_repo,
            ramo=settings.servidor_replica_ramo,
            token=self._token(),
        )
        self.livro_eventos = _LivroDeEventos(self.raiz / "eventos_pagamento.jsonl")
        self.batimento = ServerHeartbeatDaemon(
            fila=self.fila,
            sincronizador=self.sincronizador,
            estados_de_agentes=estados_de_agentes,
            url_tunel=url_tunel,
        )
        self.url_tunel = url_tunel or (lambda: "")
        self.handlers = dict(HANDLERS)
        self.worker = TaskWorker(self.fila, self.handlers, batimento=self.batimento)

    # -------------------------------------------------------------- segredos
    @staticmethod
    def _token() -> str:
        """Token da réplica: env var própria, nunca o token do APK."""
        import os

        return os.environ.get("SERVIDOR_REPLICA_TOKEN", "") or os.environ.get(
            "GITHUB_TOKEN", ""
        )

    @staticmethod
    def _chave_hmac(base: Path) -> bytes:
        """Chave HMAC das réplicas.

        Derivada do segredo do webhook quando existe, senão de um ficheiro
        local persistente **dentro do directório de estado** (``base``).

        O ficheiro tem de viver em ``base`` e não no cwd: a primeira versão
        disto escrevia ``storage/.servidor_hmac`` relativo ao directório de
        onde o processo arrancou, e um ``import backend.main`` na raiz do
        repositório deixava lá uma chave. O teste
        ``test_importar_a_app_nao_escreve_na_raiz_do_repositorio`` apanhou-o —
        é exactamente para isso que ele existe.

        **Nunca** uma constante no código: uma chave no repositório assina
        qualquer coisa e não prova nada.
        """
        import hashlib
        import os
        import secrets

        segredo = os.environ.get("SERVIDOR_HMAC_KEY", "") or os.environ.get(
            "PAYMENT_WEBHOOK_SECRET", ""
        )
        if segredo:
            return hashlib.sha256(segredo.encode()).digest()

        indicado = os.environ.get("SERVIDOR_HMAC_KEY_FILE", "")
        ficheiro = Path(indicado) if indicado else base / ".servidor_hmac"
        if not ficheiro.exists():
            ficheiro.parent.mkdir(parents=True, exist_ok=True)
            ficheiro.write_bytes(secrets.token_bytes(32))
            ficheiro.chmod(0o600)  # só o dono lê: é uma chave de assinatura
        return ficheiro.read_bytes()

    # ---------------------------------------------------------------- ciclo
    def arrancar(self) -> Dict[str, Any]:
        """Recupera trabalho interrompido, restaura o que falta, e liga as threads.

        A ordem importa: ``auto_heal_on_boot`` **antes** do worker, para a fila
        não arrancar sobre um banco vazio enquanto a réplica ainda vem a caminho.
        """
        recuperados = self.fila.recuperar_em_curso()
        cura = self.sincronizador.auto_heal_on_boot()
        self.batimento.arrancar()
        self.worker.arrancar()
        log.info(
            "Servidor dedicado no ar: %s trabalho(s) recuperado(s), cura: %s",
            recuperados,
            cura["acoes"],
        )
        return {"recuperados": recuperados, "cura": cura}

    def parar(self) -> None:
        self.worker.parar()
        self.batimento.parar()
        self.fila.fechar()

    @classmethod
    def actual(cls) -> Optional["ServidorRuntime"]:
        return cls._instancia

    def __enter__(self) -> "ServidorRuntime":
        ServidorRuntime._instancia = self
        return self

    def __exit__(self, *exc: Any) -> None:
        self.parar()
        if ServidorRuntime._instancia is self:
            ServidorRuntime._instancia = None


def montar(app: Any, raiz: Optional[Path] = None) -> Optional[ServidorRuntime]:
    """Monta o servidor na app, se estiver ligado nas configurações.

    Devolve ``None`` quando desligado — e o ``/health`` responde 503 com o
    motivo, em vez de o APK ficar a olhar para um ecrã vazio.
    """
    if not settings.servidor_autonomo_ativo:
        log.info("Servidor dedicado desligado (SERVIDOR_AUTONOMO_ATIVO=false).")
        return None

    try:
        runtime = ServidorRuntime(
            raiz or (Path(settings.vault_path) / "servidor"),
            url_tunel=_url_do_tunel,
            estados_de_agentes=_estados_dos_agentes,
        )
        runtime.arrancar()
        app.state.servidor = runtime
        ServidorRuntime._instancia = runtime
        app.include_router(servidor_router)
        log.info("Servidor dedicado montado em /api/v1/server.")
        return runtime
    except Exception as exc:  # noqa: BLE001 - nunca derrubar a app por isto
        log.error("Servidor dedicado NÃO montado: %s", exc, exc_info=True)
        app.state.servidor_erro = f"{type(exc).__name__}: {exc}"
        return None


def _url_do_tunel() -> str:
    """URL pública, se o processo a souber. Vazio = sem túnel."""
    import os

    return (os.environ.get("SERVIDOR_URL_PUBLICA", "") or "").strip()


def _estados_dos_agentes() -> Dict[str, Any]:
    """Resumo dos agentes do registo, se existir.

    Lê o que houver. Sem registo devolve ``disponivel: False`` — o painel
    mostra «—», nunca ``0`` (zero agentes e agentes por medir não são a mesma
    coisa).
    """
    try:
        from backend.core import agent_registry  # type: ignore[attr-defined]

        agentes = getattr(agent_registry, "AGENTES", None) or getattr(
            agent_registry, "registry", None
        )
        if agentes is None:
            return {"disponivel": False, "motivo": "registo sem lista de agentes"}
        return {"disponivel": True, "total": len(agentes)}
    except Exception:  # noqa: BLE001 - um painel não depende de um módulo opcional
        return {"disponivel": False, "motivo": "sem registo de agentes"}
