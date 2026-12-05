"""O raciocínio do modelo não é resposta.

Medido em POST /llm/chat com o Qwen3-0.6B local: o texto devolvido chegava
como "<think>Okay, the user is asking…</think>A capital de Moçambique é
Maputo." — dezenas de linhas em inglês antes da frase pedida.

Isto importa mais do que parece: o `<think>` também entrava nos prompts de
avaliação do juiz e no texto que o esquadrão publicaria. Um e-book com o
raciocínio do modelo à frente não se vende.
"""

from __future__ import annotations

import pytest

from backend.core.llm_router import LLMRouter


@pytest.mark.parametrize(
    "entrada,esperado",
    [
        ("<think>penso muito</think>A resposta.", "A resposta."),
        ("<think>penso</think>\n\nA resposta.", "A resposta."),
        ("  <think>penso</think>  A resposta.  ", "A resposta."),
        ("A resposta.", "A resposta."),
        ("", ""),
        ("<THINK>maiúsculas</THINK>resposta", "resposta"),
        # bloco aberto = o modelo esgotou os tokens a pensar: não é resposta
        ("<think>ficou a meio", ""),
        ("<think>a</think><think>b</think>fim", "fim"),
    ],
)
def test_limpeza(entrada, esperado):
    assert LLMRouter.limpar_raciocinio(entrada) == esperado


def test_nao_come_texto_que_apenas_menciona_think():
    """`think` numa frase normal não é um bloco de raciocínio."""
    texto = "I think this is a good idea."
    assert LLMRouter.limpar_raciocinio(texto) == texto


def test_json_com_raciocinio_a_frente_continua_a_funcionar():
    """A limpeza e o extrair_json têm de concordar."""
    bruto = '<think>a pensar</think>{"ok": true}'
    assert LLMRouter.extrair_json(bruto) == '{"ok": true}'
    assert LLMRouter.limpar_raciocinio(bruto) == '{"ok": true}'
