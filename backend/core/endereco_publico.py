"""O backend publica onde está — para o telefone não ter de adivinhar.

O problema que isto resolve, dito sem rodeios: o Presidente só tem telemóvel.
O backend corre num sítio cujo endereço muda em cada arranque (um túnel
trycloudflare dá um nome novo, um contentor reiniciado muda de IP público).
Pedir-lhe para escrever o endereço à mão a cada hora não é uma solução — é
o problema.

Aqui o servidor **diz** onde está, e o telemóvel **lê**. Três destinos, por
ordem de utilidade:

1. **Gist do GitHub** (`ENDERECO_GIST_ID` + `ENDERECO_GIST_TOKEN`) — público,
   versionado, sem custo. É o que sobrevive a um reinício do servidor: o
   endereço novo aparece no mesmo sítio e o telefone apanha-o no arranque.
2. **`/health`** — o telefone que já saiba um endereço qualquer descobre o
   resto na primeira chamada. Sem isto, cada mudança de porta obrigava a
   editar tudo à mão.
3. **`/endereco`** — a mesma informação, explícita, para humanos e scripts.

**Nunca transporta o `API_ACCESS_TOKEN`.** O que vai para o Gist é público.
Há um token separado (`ENDERECO_TOKEN_PUBLICO`) cujo único poder é o de
identificar leitura; se o serviço não estiver configurado para o aceitar,
vai vazio — e é melhor vazio do que a chave de escrita exposta num Gist.
"""

from __future__ import annotations

import json
import threading
from typing import Any, Dict, Optional

from .clock import utcnow_iso
from .logger import get_logger

log = get_logger("core.endereco")

# IPv4 privadas (RFC 1918) + link-local 169.254 (interface sem DHCP).
_PREFIXOS_PRIVADOS = ("10.", "192.168.", "127.", "169.254.")
_GIST_URL = "https://api.github.com/gists/{id}"


def ip_e_privado(ip: str) -> bool:
    """`True` para endereços que não se alcançam de fora.

    172.16.0.0/12 é o caso chato: 172.16–172.31 é privado, 172.32 já não.
    """
    if not ip:
        return True
    if ip.startswith(_PREFIXOS_PRIVADOS):
        return True
    if ip.startswith("172."):
        try:
            segundo = int(ip.split(".")[1])
        except (IndexError, ValueError):
            return True
        return 16 <= segundo <= 31
    return False


def escolher_origem(urls: Dict[str, str]) -> Optional[str]:
    """Escolhe o URL a publicar: HTTPS público primeiro, LAN depois.

    Um telemóvel em dados móveis não alcança um IP de LAN; um túnel https
    é alcançável de qualquer lado. Publicar o IP de casa quando existe um
    túnel seria publicar o endereço errado.
    """
    publicos = [u for h, u in urls.items() if u and u.startswith("https://")]
    if publicos:
        return publicos[0].rstrip("/")
    for host, url in urls.items():
        if url and not ip_e_privado(host):
            return url.rstrip("/")
    return None


class EnderecoPublico:
    """Publica o endereço do servidor num Gist e nas rotas públicas."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._url: str = ""
        self._origem: str = ""
        self._ultimo_envio: str = ""
        self._erro: str = ""

    # ------------------------------------------------------------- estado
    def definir(self, url: str, origem: str = "config") -> None:
        with self._lock:
            self._url = (url or "").rstrip("/")
            self._origem = origem
            log.info("Endereço público definido: %s (%s)", self._url, origem)

    def estado(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "url": self._url,
                "origem": self._origem,
                "ultimo_envio": self._ultimo_envio,
                "erro": self._erro,
                "nota": (
                    "Este endereço não é secreto. O token de escrita nunca "
                    "aparece aqui nem no Gist."
                ),
            }

    def url(self) -> str:
        with self._lock:
            return self._url

    # -------------------------------------------------------------- gist
    def publicar_no_gist(
        self, gist_id: str, token_github: str, token_publico: str = "",
    ) -> bool:
        """Cria/actualiza o Gist com `{"url": …, "token_publico": …}`.

        Devolve `False` sem lançar: um Gist inacessível não pode impedir o
        backend de servir. O erro fica visível em `/endereco`.
        """
        alvo = self.url()
        if not gist_id or not token_github:
            with self._lock:
                self._erro = "gist_nao_configurado"
            return False
        if not alvo:
            with self._lock:
                self._erro = "sem_endereco_para_publicar"
            return False

        corpo = json.dumps(
            {"url": alvo, "token_publico": token_publico, "ts": utcnow_iso()},
            ensure_ascii=False,
        )
        payload = {
            "description": "Endereco do backend Automaton Holding (publico)",
            "public": True,
            "files": {"endereco.json": {"content": corpo}},
        }
        try:
            from .llm_router import _http_post_json  # já existe e trata erros

            _http_post_json(
                _GIST_URL.format(id=gist_id.strip().split("/")[-1]),
                payload,
                {
                    "Authorization": f"Bearer {token_github}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
                timeout=15,
            )
            with self._lock:
                self._ultimo_envio = utcnow_iso()
                self._erro = ""
            log.info("Endereço publicado no Gist %s", gist_id)
            return True
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._erro = f"{type(exc).__name__}: {str(exc)[:160]}"
            log.warning("Não consegui publicar o endereço no Gist: %s", exc)
            return False


endereco_publico = EnderecoPublico()
