"""O localizador de botões tem de encontrar «⌨ Terminal» ao procurar «Terminal».

Um teste que falha ao ENCONTRAR um botão que existe é indistinguível, no
relatório, de uma app que não tem o botão. Já custou uma ronda de CI: o
teste profundo dizia «não encontrei o botão «Terminal»» enquanto o dump
mostrava «⌨ Terminal» na mesma linha.

Reproduzido com este dump sintético antes de mexer no script.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent.parent / "scripts" / "tocar_botao.py"

DUMP = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node class="android.widget.FrameLayout" text="" clickable="false" bounds="[0,0][1080,2280]">
    <node class="android.widget.TextView" text="✨ Timeline" clickable="false" bounds="[300,750][560,790]" />
    <node class="android.view.ViewGroup" text="" clickable="true" bounds="[30,730][530,820]">
      <node class="android.widget.TextView" text="✨ Timeline" clickable="false" bounds="[300,750][560,790]" />
    </node>
    <node class="android.view.ViewGroup" text="" clickable="true" bounds="[550,730][1050,820]">
      <node class="android.widget.TextView" text="⌨ Terminal" clickable="false" bounds="[700,750][900,790]" />
    </node>
  </node>
</hierarchy>
"""


def _correr(alvo: str, tmp_path: Path) -> str:
    ficha = tmp_path / "ui.xml"
    ficha.write_text(DUMP, encoding="utf-8")
    res = subprocess.run(
        [sys.executable, str(SCRIPT), str(ficha), alvo],
        capture_output=True, text=True, timeout=30,
    )
    return res.stdout.strip()


def test_encontra_pelo_texto_exacto_com_emoji(tmp_path):
    """Com o texto completo, o toque vai para o nó de texto (850 770).

    O centro do texto está dentro da área clicável [550,730][1050,820], por
    isso o toque funciona. É o caminho mais seguro e o preferido: só se não
    houver correspondência exacta é que se cai para a busca por conteúdo.
    """
    x, y = map(int, _correr("⌨ Terminal", tmp_path).split())
    assert (x, y) == (850, 770)


def test_encontra_sem_o_emoji(tmp_path):
    """O caso que falhava: o relatório procura «Terminal», o ecrã diz «⌨ Terminal»."""
    xy = _correr("Terminal", tmp_path)
    assert xy, "não encontrou «Terminal» num ecrã que o mostra"


def test_o_toque_cai_dentro_do_botao(tmp_path):
    """O toque tem de cair na área clicável, não numa etiqueta solta."""
    x, y = map(int, _correr("Terminal", tmp_path).split())
    # Área clicável do botão Terminal neste dump: [550,730][1050,820]
    assert 550 <= x <= 1050
    assert 730 <= y <= 820


def test_texto_que_nao_existe_devolve_vazio(tmp_path):
    """Não inventa coordenadas: ausência tem de ser distinguível de presença."""
    assert _correr("Ao Vivo", tmp_path) == ""


def test_prefere_o_menor_candidato(tmp_path):
    """Se houver dois nós com o texto, escolhe o mais pequeno.

    O nó exterior é o cartão inteiro; o interior é o texto. Tocar no centro
    do cartão pode cair numa zona morta entre a Row e o Button — foi o que
    aconteceu com «PARAR TUDO» num AlertDialog do Material3.
    """
    dump = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node class="android.view.ViewGroup" text="Confirmar" clickable="true" bounds="[0,0][1080,1000]" />
  <node class="android.widget.TextView" text="Confirmar" clickable="false" bounds="[400,400][680,460]" />
</hierarchy>
"""
    ficha = tmp_path / "dois.xml"
    ficha.write_text(dump, encoding="utf-8")
    res = subprocess.run(
        [sys.executable, str(SCRIPT), str(ficha), "Confirmar"],
        capture_output=True, text=True, timeout=30,
    )
    assert res.stdout.strip() == "610 430"


def test_ignora_nos_de_area_nula(tmp_path):
    """Um nó invisível não pode ganhar por ser o «mais pequeno».

    O Compose emite `bounds="[0,0][0,0]"` para elementos não medidos. Como o
    escolhedor prefere a menor área, um nó de área zero vencia sempre e o
    toque ia para (0,0) — o canto do ecrã. Visto em produção: «toque em
    «Tesouro» @ 0 0», e a aba nunca abriu.
    """
    dump = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node class="android.view.ViewGroup" text="" clickable="true" bounds="[0,0][0,0]">
    <node class="android.widget.TextView" text="Tesouro" clickable="false" bounds="[0,0][0,0]" />
  </node>
  <node class="android.view.ViewGroup" text="" clickable="true" bounds="[440,1986][660,2074]">
    <node class="android.widget.TextView" text="Tesouro" clickable="false" bounds="[470,2010][630,2050]" />
  </node>
</hierarchy>
"""
    ficha = tmp_path / "nulo.xml"
    ficha.write_text(dump, encoding="utf-8")
    res = subprocess.run(
        [sys.executable, str(SCRIPT), str(ficha), "Tesouro"],
        capture_output=True, text=True, timeout=30,
    )
    xy = res.stdout.strip()
    assert xy, "não encontrou o Tesouro que existe"
    x, y = map(int, xy.split())
    assert (x, y) != (0, 0), "tocou no canto do ecrã em vez do botão"
    assert 440 <= x <= 660 and 1986 <= y <= 2074
