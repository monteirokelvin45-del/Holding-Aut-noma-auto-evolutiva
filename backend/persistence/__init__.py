"""Persistência da holding.

Fase 2 do BLUEPRINT_V2: o estado deixa de viver só no disco efémero do host e
passa a ter uma cópia durável no Postgres do Supabase, acedida por REST
(PostgREST) com ``httpx`` — **sem dependência nova**.

Porquê REST e não um driver Postgres:

* o host gratuito (Render free) tem sistema de ficheiros efémero e pode
  reiniciar a qualquer momento; um pool de ligações Postgres em serverless é
  ainda pior;
* ``httpx`` já está em ``requirements-deploy.txt`` e já é o que o cérebro usa,
  portanto testa-se com o mesmo ``httpx.MockTransport``;
* uma chave de serviço Supabase é o único segredo, e nunca chega ao APK.
"""

from __future__ import annotations

__all__: list[str] = []
