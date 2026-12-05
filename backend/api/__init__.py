"""Pacote ``backend.api`` — superfície HTTP da Automaton Cloud.

Este ``__init__`` estava a importar ``backend.api.main``, que por sua vez
importa ``backend.main``, que importa ``backend.api.cloud_routes``. Fechar o
ciclo assim faz com que qualquer ``import backend.main`` rebente com
``No module named 'backend.api.main'`` — e foi exactamente o que aconteceu na
primeira tentativa de montar a cloud.

Um ``__init__`` de pacote não deve importar os seus sub-módulos: quem precisa de
um símbolo importa-o de onde ele vive.
"""

__all__: list[str] = []
