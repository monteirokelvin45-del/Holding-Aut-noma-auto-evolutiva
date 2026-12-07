"""Ponte entre as duas travas de governança que existem neste repositório.

Porque é que isto é preciso
===========================

O repositório passou a ter **duas** camadas de governança, escritas em momentos
diferentes e para públicos diferentes:

1. ``backend.core.security_guard.KillSwitch`` — a trava do **produto**. É a que o
   widget do Android lê (``kill_switch.engaged``) e a que o ``/system/status``
   publica. Persiste em disco (``vault_data/emergency_stop.json``), tem
   contagem de versão e sobrevive a reinícios.

2. ``backend.core.governance.GovernanceState`` — a trava da **cloud**. É a que o
   ``CloudComputeGrid`` consulta antes de despachar um trabalho para o GitHub
   Actions e a que as rotas ``/api/v1/cloud/*`` traduzem em HTTP 423 / 428.

Duas travas independentes são pior do que uma: o dono carrega em «Congelar» no
telefone, a primeira trava fecha, e a cloud continua a despachar porque a
segunda nunca soube. Um sistema de emergência que se pode contornar por ter
duas cópias não é um sistema de emergência.

O que esta ponte garante
========================

* ``kill_switch_active`` da cloud **é** ``kill_switch.engaged`` do produto. Não é
  uma cópia: é leitura em cada acesso, por isso nunca ficam dessincronizadas.
* Congelar pela cloud congela o produto (e o widget mostra «CONGELADO»).
* O portão biométrico continua a viver na cloud — o produto não tem equivalente
  e não é meu papel inventar uma biometria que ninguém testou.

Sem esta ponte os testes da cloud passariam à mesma. É precisamente por isso
que ela existe e que tem teste próprio: o defeito que previne é silencioso.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from backend.core.governance import GovernanceState

if TYPE_CHECKING:  # pragma: no cover - só para tipagem
    from backend.core.security_guard import KillSwitch

__all__ = ["BridgedGovernanceState"]


class BridgedGovernanceState(GovernanceState):
    """``GovernanceState`` que delega o kill switch no ``KillSwitch`` do produto.

    Herda tudo o resto (portão biométrico, auditoria, ``to_dict``) sem alterar
    uma linha do original, para que o dia em que a cloud for actualizada a
    ponte continue a ser só isto: uma sobreposição de duas propriedades.
    """

    def __init__(self, kill_switch: "KillSwitch") -> None:
        # NÃO se chama ``super().__init__()`` de propósito.
        #
        # ``GovernanceState`` é um ``@dataclass``: o ``__init__`` gerado faz
        # ``self.kill_switch_active = False``, e aqui esse atributo é uma
        # *property* derivada do produto — que recusa ser escrita. O resultado
        # era um ``AttributeError`` a nascer dentro do ``__init__``, a primeira
        # vez que se tentava montar a cloud.
        #
        # Os restantes campos são inicializados à mão, um a um, para que não
        # haja dúvida sobre o que é estado local desta classe e o que é lido do
        # produto. Se um dia a ``GovernanceState`` ganhar um campo novo, este
        # construtor tem de o acompanhar — e o teste de ``to_dict`` apanha-o.
        self._product_kill_switch = kill_switch
        self._biometric_token_hash = None
        self._biometric_gate_open = False
        self.events = []
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ leitura
    @property  # type: ignore[override]
    def kill_switch_active(self) -> bool:
        """Estado real, lido do produto a cada acesso (nunca uma cópia)."""
        return bool(self._product_kill_switch.status().get("engaged", False))

    @kill_switch_active.setter
    def kill_switch_active(self, value: bool) -> None:  # pragma: no cover
        # O atributo é derivado: escrevê-lo directamente seria criar uma segunda
        # verdade. Quem quiser mudar o estado usa activate/deactivate abaixo.
        raise AttributeError(
            "kill_switch_active é derivado do KillSwitch do produto; "
            "usa activate_kill_switch() ou deactivate_kill_switch()."
        )

    @property  # type: ignore[override]
    def kill_switch_reason(self) -> Optional[str]:  # type: ignore[override]
        return self._product_kill_switch.status().get("reason") or None

    @kill_switch_reason.setter
    def kill_switch_reason(self, value: Optional[str]) -> None:  # pragma: no cover
        raise AttributeError("kill_switch_reason é derivado do KillSwitch do produto.")

    @property  # type: ignore[override]
    def kill_switch_activated_at(self) -> Optional[str]:  # type: ignore[override]
        return self._product_kill_switch.status().get("engaged_at") or None

    @kill_switch_activated_at.setter  # pragma: no cover
    def kill_switch_activated_at(self, value: Optional[str]) -> None:
        raise AttributeError(
            "kill_switch_activated_at é derivado do KillSwitch do produto."
        )

    # ------------------------------------------------------------------ escrita
    def activate_kill_switch(self, reason: str = "manual emergency stop") -> None:
        """Congela o produto **e** a cloud, pela mesma chamada."""
        self._product_kill_switch.engage(reason=reason, actor="cloud")
        self._record_event("kill_switch_activated", {"reason": reason})

    def deactivate_kill_switch(self, reason: str = "manual release") -> None:
        """Levanta a trava no produto **e** na cloud, pela mesma chamada."""
        self._product_kill_switch.release(actor="cloud")
        self._record_event("kill_switch_deactivated", {"reason": reason})

    def ensure_cloud_dispatch_allowed(self) -> None:
        """Levanta ``KillSwitchActiveError`` se o produto estiver congelado."""
        from backend.core.governance import KillSwitchActiveError

        if self.kill_switch_active:
            raise KillSwitchActiveError(
                "Kill Switch ativo: despacho para a nuvem bloqueado (HTTP 423 Locked). "
                f"Motivo registrado: {self.kill_switch_reason}"
            )

    # ---------------------------------------------------------------- telemetria
    def to_dict(self) -> Dict[str, Any]:
        """Estado para a API — com a fonte do kill switch dita em voz alta."""
        base = super().to_dict()
        base["kill_switch_source"] = "product:KillSwitch(vault_data/emergency_stop.json)"
        return base

    def recent_events(self, limit: int = 10) -> List[Dict[str, Any]]:  # pragma: no cover
        with self._lock:
            return list(self.events[-limit:])
