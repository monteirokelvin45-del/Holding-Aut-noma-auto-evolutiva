"""Letreiro UDP: o backend anuncia-se, o telefone encontra-o sem escrever nada.

O problema real
---------------
O APK vem com `http://10.0.2.2:8000`, que só existe dentro do emulador
Android. Num telemóvel verdadeiro, o utilizador tem de escrever à mão o
endereço do computador. E há dois casos em que isso é impossível:

* o telemóvel está em **dados móveis** (medido no telemóvel do Presidente:
  MOVITEL 4G com o Wi-Fi desligado) — nenhum IP da LAN serve;
* o telemóvel está na mesma Wi-Fi mas o utilizador não sabe o IP do
  computador, e o DHCP muda-o.

A solução
---------
O backend emite um datagrama UDP em broadcast de 3 em 3 segundos, numa porta
fixa, com o endereço em que está alcançável. O APK escuta (sem enviar nada) e
pré-preenche o ecrã de ligação. É o mecanismo que os jogos de LAN usam para
listar servidores, e não precisa de DNS, de conta, nem de internet.

Porque é que isto só resolve metade dos casos
---------------------------------------------
Broadcast **não atravessa a internet**. Se o telemóvel está em 4G, o
datagrama não chega — e nenhum mecanismo local chega. Para esse caso o
backend anuncia o URL do túnel (Cloudflare, `https://...trycloudflare.com`),
que é público e por isso alcançável de qualquer rede. O letreiro transporta
os dois: o endereço local e o público.

Segurança
---------
O datagrama é emitido em **broadcast** com um **token público**, nunca o
token de escrita. Quem estiver na mesma Wi-Fi vê o endereço do backend — o
que já aconteceria com um `nmap` — mas não ganha acesso: o token de escrita
continua a ser um segredo que o utilizador copia do terminal. Um APK
malicioso que escute o letreiro fica a saber que existe um servidor; não
fica a poder decidir aprovações.

O formato é JSON de uma linha, com uma versão, para o APK poder ignorar
letreiros de versões futuras em vez de rebentar.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
from typing import Any, Callable, Dict, Optional

from .logger import get_logger

log = get_logger("core.letreiro")

#: Porta fixa do letreiro. O APK escuta nesta porta.
PORTA = 47823

#: Versão do formato. O APK ignora o que não conhece.
VERSAO = 1

#: De quanto em quanto tempo se anuncia.
INTERVALO = 3.0

#: Nome do serviço, para distinguir de outros projectos na mesma rede.
SERVICO = "automaton-holding"


def item_do_letreiro(url: str, token_publico: str = "", extra: Optional[Dict[str, Any]] = None) -> bytes:
    """Constrói o datagrama. Público para poder ser testado sem rede."""
    corpo = {
        "v": VERSAO,
        "servico": SERVICO,
        "url": url,
        "token_publico": token_publico,
        "ts": int(time.time()),
    }
    if extra:
        corpo.update(extra)
    return json.dumps(corpo, separators=(",", ":")).encode("utf-8")


def ler_token_publico() -> str:
    """Token **público** do letreiro, separado do token de escrita.

    Duas variáveis e não uma: se caíssem no mesmo valor por omissão, o
    letreiro distribuiria o token que decide pagamentos. Um erro de
    configuração não deve poder transformar-se numa fuga de credenciais.
    """
    return os.environ.get("LETREIRO_TOKEN_PUBLICO", "").strip()


def url_anunciado() -> str:
    """Que endereço anunciar.

    Ordem: `LETREIRO_URL` (explícita, ex.: o URL do túnel) > IP da LAN
    detectado + porta do ambiente. Uma URL explícita ganha sempre porque é a
    única que funciona quando o backend está atrás de um túnel.
    """
    explicita = os.environ.get("LETREIRO_URL", "").strip()
    if explicita:
        return explicita.rstrip("/")

    porta = os.environ.get("PORT", os.environ.get("UVICORN_PORT", "8000"))
    return f"http://{ip_local()}:{porta}"


def ip_local() -> str:
    """IP desta máquina na rota de saída. `127.0.0.1` se não houver rede.

    Não abre uma ligação: o `connect` num socket UDP só escolhe a interface.
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class Letreiro:
    """Emite o anúncio em broadcast, numa thread, até `parar()`."""

    def __init__(
        self,
        porta: int = PORTA,
        intervalo: float = INTERVALO,
        obter_url: Optional[Callable[[], str]] = None,
    ) -> None:
        self.porta = porta
        self.intervalo = max(0.5, intervalo)
        self._obter_url = obter_url or url_anunciado
        self._parar = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._socket: Optional[socket.socket] = None
        self.emissoes = 0
        self.ultimo_erro = ""

    # ------------------------------------------------------------------ ciclo
    def iniciar(self) -> bool:
        """Arranca. Devolve False (sem lançar) se não conseguir.

        Um letreiro que falha não pode impedir o backend de servir: é um
        extra de conveniência, não a espinha dorsal.
        """
        if self._thread is not None:
            return True
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        except OSError as exc:
            self.ultimo_erro = f"sem socket de broadcast: {exc}"
            log.warning("Letreiro não arrancou: %s", self.ultimo_erro)
            return False

        self._socket = s
        self._parar.clear()
        self._thread = threading.Thread(target=self._ciclo, name="letreiro-udp", daemon=True)
        self._thread.start()
        log.info("Letreiro UDP a anunciar %s na porta %d", self._obter_url(), self.porta)
        return True

    def parar(self) -> None:
        self._parar.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            self._thread = None
        if self._socket is not None:
            try:
                self._socket.close()
            except OSError:
                pass
            self._socket = None

    def _ciclo(self) -> None:
        while not self._parar.is_set():
            try:
                url = self._obter_url()
                payload = item_do_letreiro(url, ler_token_publico())
                # Broadcast da sub-rede local. `255.255.255.255` é aceite pelo
                # kernel e chega a todas as interfaces; em algumas redes só o
                # broadcast do segmento funciona, por isso emite-se também o
                # endereço derivado quando é possível.
                if self._socket is not None:
                    self._socket.sendto(payload, ("255.255.255.255", self.porta))
                    for alvo in self._broadcasts_da_rede(url):
                        try:
                            self._socket.sendto(payload, (alvo, self.porta))
                        except OSError:
                            pass
                    self.emissoes += 1
            except (OSError, ValueError) as exc:
                self.ultimo_erro = str(exc)
                log.debug("Letreiro: falha na emissão: %s", exc)
            self._parar.wait(self.intervalo)

    @staticmethod
    def _broadcasts_da_rede(url: str) -> list:
        """Broadcast /24 derivado do IP anunciado (best-effort).

        Não se descobre a máscara real: as redes domésticas são /24 e o
        `/24` é um palpite inofensivo — se estiver errado, o datagrama morre
        e o APK continua a ter o endereço escrito à mão.
        """
        try:
            anfitriao = url.split("://", 1)[-1].split(":")[0]
            partes = anfitriao.split(".")
            if len(partes) != 4 or anfitriao in ("127.0.0.1", "localhost"):
                return []
            return [".".join(partes[:3] + ["255"])]
        except (IndexError, AttributeError):
            return []

    def estado(self) -> Dict[str, Any]:
        return {
            "activo": self._thread is not None and self._thread.is_alive(),
            "porta": self.porta,
            "intervalo_s": self.intervalo,
            "emissoes": self.emissoes,
            "url_anunciada": self._obter_url() if self._thread else None,
            "ultimo_erro": self.ultimo_erro or None,
            "nota": (
                "Broadcast local: não atravessa a internet. Num telemóvel em "
                "dados móveis é preciso o URL do túnel (LETREIRO_URL)."
            ),
        }


#: Instância única, ligada no arranque do backend.
letreiro = Letreiro()
