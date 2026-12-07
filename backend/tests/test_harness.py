"""Testes do harness: verificar antes de declarar concluído.

O teste que dá sentido ao resto é
`test_artefacto_com_paytm_nao_passa_como_concluido` — antes, esse artefacto
chegava ao cofre com `status="completed"` e só era apanhado pelo Juiz duas
fases depois, quando já não havia nada a fazer.
"""

from __future__ import annotations

from backend.core import harness


ARTEFACTO_BOM = {
    "idea": "Guia prático de M-Pesa para lojas de Maputo",
    "hypothesis": "Lojas que aceitam M-Pesa poupam 3 horas por semana",
    "cta": "Entra na lista VIP",
    "risks": ["Precisa de validar com 5 lojas antes de publicar"],
    "price_anchor_usd": 20.0,
    "price_origin": "mercado",
}


class TestAprovacao:
    def test_artefacto_bom_passa(self):
        v = harness.verificar(status="completed", artefactos=[ARTEFACTO_BOM])
        assert v.aprovado, v.resumo()
        assert v.verificacoes >= 4

    def test_estado_bloqueado_nao_e_verificado(self):
        """Bloqueado é um estado honesto. Não tem de ser aprovado por ninguém."""
        v = harness.verificar(status="blocked", artefactos=[])
        assert v.aprovado
        assert v.verificacoes == 0

    def test_estado_falhado_nao_e_verificado(self):
        assert harness.verificar(status="failed").aprovado


class TestBloqueios:
    def test_sem_artefacto_nao_passa(self):
        v = harness.verificar(status="completed", artefactos=[])
        assert not v.aprovado
        assert any(a.regra == "artefacto_ausente" for a in v.bloqueantes)

    def test_artefacto_vazio_nao_passa(self):
        v = harness.verificar(status="completed", artefactos=[{"corpo": "   "}])
        assert not v.aprovado

    def test_placeholder_nao_passa(self):
        v = harness.verificar(
            status="completed",
            artefactos=["Título: {{titulo}}\n\nCorpo do guia sobre M-Pesa em Maputo."],
        )
        assert not v.aprovado
        assert any(a.regra == "placeholder_por_preencher" for a in v.bloqueantes)

    def test_artefacto_com_paytm_nao_passa_como_concluido(self):
        """O caso central: factos inventados sobre Moçambique.

        Um guião que diz «Paytm» é informação falsa dita com confiança a um
        cliente. Já era detectado por `grounding`, mas só DEPOIS de o trabalho
        estar feito. Agora é detectado antes de sair.
        """
        v = harness.verificar(
            status="completed",
            artefactos=["Aceite Paytm nas suas lojas de Maputo e venda mais."],
        )
        assert not v.aprovado
        assert any(a.regra == "alucinacao_de_factos" for a in v.bloqueantes)

    def test_campos_em_falta_bloqueiam(self):
        incompleto = {"idea": "Uma ideia qualquer sem os outros campos"}
        v = harness.verificar(
            status="completed",
            artefactos=[incompleto],
            campos_obrigatorios=harness.CAMPOS_OBRIGATORIOS_SCOUT,
        )
        assert not v.aprovado
        assert any(a.regra == "campos_em_falta" for a in v.bloqueantes)

    def test_preco_sem_origem_bloqueia(self):
        """O número disfarçado de dado — exactamente o que o 19.0 era."""
        artefacto = dict(ARTEFACTO_BOM)
        artefacto.pop("price_origin")
        v = harness.verificar(status="completed", artefactos=[artefacto])
        assert not v.aprovado
        assert any(a.regra == "preco_sem_proveniencia" for a in v.bloqueantes)

    def test_origem_sem_preco_tambem_bloqueia(self):
        artefacto = dict(ARTEFACTO_BOM)
        artefacto["price_anchor_usd"] = None
        artefacto["price_origin"] = "mercado"
        v = harness.verificar(status="completed", artefactos=[artefacto])
        assert not v.aprovado
        assert any(a.regra == "preco_incoerente" for a in v.bloqueantes)

    def test_preco_none_sem_origem_e_aceite(self):
        """«Não sei o preço» é uma resposta honesta e não bloqueia."""
        artefacto = dict(ARTEFACTO_BOM)
        artefacto["price_anchor_usd"] = None
        artefacto["price_origin"] = "desconhecido"
        v = harness.verificar(status="completed", artefactos=[artefacto])
        assert v.aprovado, v.resumo()


class TestAplicar:
    def test_reprovado_muda_o_estado(self):
        resultado = {
            "squad_id": "s1",
            "status": "completed",
            "summary": "produzido",
            "artifacts": ["Aceite Paytm na sua loja de Maputo, é fácil e rápido."],
            "blockers": [],
        }
        novo = harness.aplicar(resultado)
        assert novo["status"] == "awaiting_validation"
        assert novo["harness"]["aprovado"] is False
        assert "NÃO concluído" in novo["summary"]
        assert len(novo["blockers"]) >= 1

    def test_nao_muta_o_original(self):
        """Um harness com efeitos colaterais é impossível de testar."""
        resultado = {"status": "completed", "artifacts": [], "blockers": []}
        antes = dict(resultado)
        harness.aplicar(resultado)
        assert resultado == antes

    def test_aprovado_mantem_completed(self):
        resultado = {
            "squad_id": "s2",
            "status": "completed",
            "summary": "produzido",
            "artifacts": [ARTEFACTO_BOM],
            "blockers": [],
        }
        novo = harness.aplicar(resultado)
        assert novo["status"] == "completed"
        assert novo["harness"]["aprovado"] is True

    def test_sempre_acrescenta_o_veredicto(self):
        """Mesmo aprovado, o resultado diz que foi verificado — e quantas vezes."""
        novo = harness.aplicar({"status": "completed", "artifacts": [ARTEFACTO_BOM]})
        assert "harness" in novo
        assert novo["harness"]["verificacoes"] > 0

    def test_lista_de_artefactos_estranha_nao_rebenta(self):
        assert harness.aplicar({"status": "completed", "artifacts": [None, 0, ""]})


def test_tipo_de_conteudo_tecnico_nao_e_ancorado():
    """`tipo_de_conteudo` era aceito e ignorado — agora decide se há ancoragem.

    Código não tem nacionalidade. A verificação de factos de Moçambique só
    corre sobre conteúdo que uma pessoa vai ler como verdade.
    """
    from backend.core import harness as h

    assert "copy" in h.TIPOS_COM_ANCORAGEM
    assert "codigo" not in h.TIPOS_COM_ANCORAGEM

    artefacto = {"type": "proposal", "idea": "x", "cta": "y", "hypothesis": "z", "risks": ["r"]}
    como_copy = harness.verificar(
        status="completed", artefactos=[artefacto], tipo_de_conteudo="copy"
    )
    como_codigo = harness.verificar(
        status="completed", artefactos=[artefacto], tipo_de_conteudo="codigo"
    )
    # O tipo muda quantas verificações correm; não muda a aprovação deste caso.
    assert como_copy.verificacoes >= como_codigo.verificacoes
