"""O link estável do APK não pode servir um build de teste.

Medido em 2026-12-09. O passo «Publicar release» corria em qualquer
`workflow_dispatch`. Os runs de emulador — que existem para provar que a app
aguenta o ecrã desligado — criaram releases, e a «latest» passou a ser a de um
deles.

Esses APKs levam `http://10.0.2.2:8000` gravado, porque o ramo do emulador
resolve o endereço primeiro (tem de ser: o smoke fala com o backend local na
8000, e sem endereço a app não prova nada). Mas `10.0.2.2` só existe dentro de
um emulador: no telefone do utilizador aquilo não responde nunca.

O requisito permanente é «o link do APK é estável», e um link estável que serve
um APK inútil é pior do que não haver link — a pessoa instala e conclui que a
app está avariada.

Estes testes guardam a regra no sítio onde ela pode ser quebrada outra vez.
"""

from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
WORKFLOW = RAIZ / ".github" / "workflows" / "02_build_android_apk.yml"


@pytest.fixture(scope="module")
def texto_do_workflow() -> str:
    return WORKFLOW.read_text(encoding="utf-8")


def _passo(texto: str, nome: str) -> str:
    """O bloco de um passo, do nome até ao passo seguinte."""
    inicio = texto.index(nome)
    seguinte = texto.find("- name:", inicio)
    return texto[inicio:seguinte] if seguinte != -1 else texto[inicio:]


def test_release_nao_publica_o_endereco_do_emulador(texto_do_workflow: str):
    """A condição da release tem de olhar o endereço REAL gravado no APK."""
    passo = _passo(texto_do_workflow, "name: Publicar release com o APK")

    assert "steps.backend.outputs.url" in passo, (
        "A release tem de decidir pelo endereço real gravado no APK "
        "(`steps.backend.outputs.url`) e não pelos inputs do dispatch: é o "
        "endereço que o APK leva dentro que decide se serve o utilizador."
    )
    assert "10.0.2.2" in passo, (
        "O endereço do emulador tem de ser recusado explicitamente."
    )


def test_endereco_resolvido_e_publicado_como_output(texto_do_workflow: str):
    """Sem este output, a guarda da release não tem o que ler."""
    passo = _passo(texto_do_workflow, "name: Resolver URL do backend")
    assert "url=" in passo, (
        "O passo do endereço tem de escrever `url=` em $GITHUB_OUTPUT."
    )


def test_emulador_continua_a_receber_o_alias_local(texto_do_workflow: str):
    """A correcção não pode partir o emulador.

    O smoke precisa que a app fale com o backend local na 8000. Se o ramo do
    emulador desaparecer, o build sai sem endereço e o teste do emulador passa
    a provar apenas que a app abre.
    """
    passo = _passo(texto_do_workflow, "name: Resolver URL do backend")
    assert 'BASE_URL="http://10.0.2.2:8000"' in passo, (
        "O APK de emulador tem de continuar a apontar para 10.0.2.2:8000, "
        "senão o smoke corre contra uma app sem servidor."
    )


# ---------------------------------------------------------------------------
# PR B: o APK de entrega não pode levar endereço de máquina local, nem o token
# que esteve público. As duas coisas produzem o mesmo sintoma — uma app que
# abre, se liga em leitura e falha todas as escritas — e nenhuma delas se vê
# olhando para o APK.
# ---------------------------------------------------------------------------


def test_build_do_emulador_pode_apontar_ao_endereco_publico(texto_do_workflow: str):
    """O emulador tem de poder testar a URL de produção, não só 10.0.2.2.

    Sem `url_publica`, o teste do emulador corre sempre contra o backend local
    e passar nele não diz nada sobre o endereço que o utilizador vai usar.
    """
    assert "url_publica" in texto_do_workflow, (
        "Falta o input `url_publica`: sem ele o emulador só sabe testar "
        "10.0.2.2, e um teste que nunca toca no servidor real não prova que a "
        "app fala com produção."
    )
    assert "URL_ESPERADA" in texto_do_workflow, (
        "O smoke tem de receber a URL esperada para comparar com o endereço "
        "que a app guardou."
    )


def test_release_recusa_endereco_de_maquina_local(texto_do_workflow: str):
    """Impede instalar um APK morto por engano — a regra do PR B."""
    passo = _passo(texto_do_workflow, "name: Publicar release com o APK")
    assert "10.0.2.2" in passo
    assert "steps.backend.outputs.url" in passo


def test_build_falha_com_o_token_revogado(texto_do_workflow: str):
    """Um APK compilado com o token revogado abria e não escrevia nada.

    O token esteve em `ligacao.json`, portanto é público e o backend recusa-o
    (`TOKENS_REVOGADOS`). A guarda é explícita porque o recuo antigo do build
    era exactamente esse valor.
    """
    assert 'if [ "$TOKEN" = "apk-token-publico" ]' in texto_do_workflow, (
        "O build tem de falhar (e não apenas avisar) quando o token escolhido "
        "é o revogado."
    )
