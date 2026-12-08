"""Agenda da holding em iCalendar — sem Google Calendar, sem Notion, sem OAuth.

## Porquê

Calendário e Notion não se ligaram. O pedido não era «insistir até ligar», era
resolver sem eles. Olhando para o que se queria de facto:

* **Calendário** — «quero ver o que a holding vai fazer, no meu telemóvel».
* **Notion** — «quero um sítio onde o plano vive e não se perde».

Nenhuma das duas exige uma integração autenticada. Um calendário em RFC 5545
(ficheiro `.ics`) é lido nativamente por Google Calendar, Apple Calendar e
Outlook: o utilizador subscreve um URL e o trabalho aparece-lhe no telefone.
Sem conta de serviço, sem token, sem ecrã de consentimento, sem nada que possa
«não ligar».

Isto é o oposto de uma integração: é um **formato**. Um formato não expira,
não pede permissões e não se desliga quando muda a política de um fornecedor.

## O que isto não é

Não é um cliente de calendário. Não escreve em calendários alheios nem lê os
do utilizador. Publica a agenda da holding, só de leitura. Quem quiser o
contrário continua a precisar de OAuth, e isso não está aqui — está dito, não
escondido.

## Cuidados do formato (onde se erra sempre)

1. **CRLF** em todas as linhas (RFC 5545 §3.1). Um `\n` sozinho faz alguns
   clientes recusarem o ficheiro inteiro.
2. **Dobragem a 75 octetos**, não caracteres. Um nome em português tem
   acentos de dois bytes em UTF-8: cortar a meio parte o caracter e o cliente
   mostra um losango com um ponto de interrogação.
3. **Escape** de `\\`, `;`, `,` e mudanças de linha dentro dos valores
   (§3.3.11). Uma vírgula não escapada num título parte o evento em dois.
4. **UID estável**. Se o UID mudar a cada pedido, o cliente duplica o evento a
   cada actualização da subscrição.

Nada disto foi copiado de uma biblioteca: são 60 linhas de aritmética e o
`icalendar` do PyPI traria uma dependência para isto. Fica registado para que
quem venha depois saiba que a decisão foi consciente (ver
`docs/SUBSTITUTOS_SEM_INTEGRACOES.md`).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import Iterable, List, Sequence

__all__ = ["EventoAgenda", "dobrar_linha", "escapar_texto", "montar_ics"]

# RFC 5545 §3.1: as linhas de conteúdo não passam de 75 octetos, excluindo CRLF.
LIMITE_OCTETOS = 75

# Fuso fixo da holding. Maputo é UTC+2 e **não** tem horário de verão — um
# `VTIMEZONE` completo seria 20 linhas de cerimónia para um deslocamento
# constante. Se um dia a holding tiver operações noutro fuso, isto passa a
# precisar de `VTIMEZONE` a sério.
FUSO_MAPUTO = timezone(timedelta(hours=2))


@dataclass(frozen=True)
class EventoAgenda:
    """Um compromisso da holding, pronto a virar `VEVENT`."""

    uid: str
    titulo: str
    inicio: datetime
    duracao_minutos: int = 30
    descricao: str = ""
    local: str = "Holding Autónoma"

    def __post_init__(self) -> None:
        if not self.uid.strip():
            # Um UID vazio faz o cliente inventar um novo a cada leitura; o
            # `montar_ics` também protege, mas falhar aqui é mais cedo e mais
            # claro.
            raise ValueError("uid obrigatório: sem ele o evento duplica em cada actualização")
        if self.duracao_minutos <= 0:
            raise ValueError("duracao_minutos tem de ser positiva")

    @property
    def fim(self) -> datetime:
        return self.inicio + timedelta(minutes=self.duracao_minutos)


def escapar_texto(valor: str) -> str:
    """Escapa um valor de texto segundo a RFC 5545 §3.3.11.

    A ordem importa: a barra invertida tem de ser escapada **primeiro**, senão
    as barras que introduzimos ao escapar as vírgulas passam a ser escapadas
    outra vez e o texto fica com barras a mais.
    """
    return (
        valor.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "\\n")
    )


def dobrar_linha(linha: str) -> str:
    """Dobra uma linha de conteúdo a 75 octetos, sem partir caracteres.

    Uma continuação começa por um espaço (RFC 5545 §3.1), e esse espaço conta
    para o limite da linha seguinte — por isso a segunda fatia leva 74 octetos
    de conteúdo.
    """
    bruto = linha.encode("utf-8")
    if len(bruto) <= LIMITE_OCTETOS:
        return linha

    partes: List[str] = []
    resto = bruto
    limite = LIMITE_OCTETOS
    while resto:
        corte = min(limite, len(resto))
        # Recuar até uma fronteira de caracter: um byte de continuação UTF-8
        # começa por 10xxxxxx. Se o byte que ficou de fora fôr de continuação,
        # o caracter foi partido — recua-se.
        while corte > 0 and corte < len(resto) and (resto[corte] & 0xC0) == 0x80:
            corte -= 1
        if corte == 0:  # pragma: no cover - só com entrada patológica
            corte = min(limite, len(resto))
        partes.append(resto[:corte].decode("utf-8"))
        resto = resto[corte:]
        limite = LIMITE_OCTETOS - 1  # o espaço da continuação ocupa um octeto
    return "\r\n ".join(partes)


def _stamp(momento: datetime) -> str:
    """Data-hora UTC no formato `YYYYMMDDTHHMMSSZ`."""
    return momento.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")


def _uid_estavel(semente: str) -> str:
    """UID determinístico: a mesma semente dá sempre o mesmo UID."""
    resumo = hashlib.sha256(semente.encode("utf-8")).hexdigest()[:24]
    return f"{resumo}@holding.autonoma"


def montar_ics(
    eventos: Iterable[EventoAgenda],
    *,
    nome_calendario: str = "Holding Autónoma",
    agora: datetime | None = None,
) -> str:
    """Devolve o feed iCalendar completo, com CRLF e sem BOM.

    Um feed vazio é válido e é o resultado certo quando não há nada marcado:
    um calendário vazio diz «não há nada», que é uma resposta; inventar um
    evento para não ficar vazio seria mentir ao utilizador.
    """
    momento = agora or datetime.now(UTC)

    linhas: List[str] = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Holding Autonoma//Agenda//PT",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{escapar_texto(nome_calendario)}",
        # Diz ao cliente de quanto em quanto tempo voltar a pedir. Sem isto, o
        # Google Calendar pode levar um dia a mostrar alterações.
        "REFRESH-INTERVAL;VALUE=DURATION:PT30M",
        "X-PUBLISHED-TTL:PT30M",
    ]

    for evento in eventos:
        linhas.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{evento.uid}",
                f"DTSTAMP:{_stamp(momento)}",
                f"DTSTART:{_stamp(evento.inicio)}",
                f"DTEND:{_stamp(evento.fim)}",
                f"SUMMARY:{escapar_texto(evento.titulo)}",
                f"DESCRIPTION:{escapar_texto(evento.descricao)}",
                f"LOCATION:{escapar_texto(evento.local)}",
                "STATUS:CONFIRMED",
                "TRANSP:TRANSPARENT",
                "END:VEVENT",
            ]
        )

    linhas.append("END:VCALENDAR")
    return "".join(dobrar_linha(linha) + "\r\n" for linha in linhas)


def agenda_de_aprovacoes(
    aprovacoes: Sequence[dict],
    *,
    inicio_do_dia: datetime | None = None,
    intervalo_minutos: int = 30,
) -> List[EventoAgenda]:
    """Converte aprovações pendentes em compromissos da agenda.

    O Notion servia, na prática, para isto: um sítio onde as coisas por decidir
    se vêem. A agenda faz o mesmo com uma vantagem — aparece no calendário que
    a pessoa já abre todos os dias, em vez de num site que é preciso visitar.

    Cada aprovação ocupa [intervalo_minutos] a partir de [inicio_do_dia], pela
    ordem em que vem. Não é uma reunião real: é um bloco de atenção para que
    nada fique esquecido. As críticas vão primeiro.
    """
    base = inicio_do_dia or (datetime.now(FUSO_MAPUTO).replace(hour=9, minute=0, second=0, microsecond=0))

    ordenadas = sorted(
        aprovacoes,
        key=lambda a: (0 if a.get("critico") or a.get("critical") else 1, str(a.get("id", ""))),
    )

    eventos: List[EventoAgenda] = []
    for indice, aprovacao in enumerate(ordenadas):
        identificador = str(aprovacao.get("id") or f"aprovacao-{indice}")
        critico = bool(aprovacao.get("critico") or aprovacao.get("critical"))
        titulo = str(aprovacao.get("titulo") or aprovacao.get("title") or "Aprovação pendente")
        eventos.append(
            EventoAgenda(
                uid=_uid_estavel(f"aprovacao:{identificador}"),
                titulo=("⚠ " if critico else "") + f"Decidir: {titulo}",
                inicio=base + timedelta(minutes=indice * intervalo_minutos),
                duracao_minutos=intervalo_minutos,
                descricao=str(
                    aprovacao.get("descricao")
                    or aprovacao.get("description")
                    or "Aprovação à espera de decisão no APK."
                ),
                local="APK - Aprovar",
            )
        )
    return eventos


def agenda_do_ciclo(
    *,
    proximo_ciclo: datetime | None = None,
    duracao_minutos: int = 15,
) -> EventoAgenda:
    """O ciclo autónomo como compromisso recorrente visível.

    Serve para uma coisa concreta: quem olha para o telefone vê quando o
    próximo ciclo corre, em vez de descobrir depois que a holding esteve
    parada três dias.
    """
    quando = proximo_ciclo or (datetime.now(FUSO_MAPUTO) + timedelta(hours=1)).replace(
        second=0, microsecond=0
    )
    return EventoAgenda(
        uid=_uid_estavel(f"ciclo:{quando.strftime('%Y%m%d')}"),
        titulo="Ciclo autónomo da holding",
        inicio=quando,
        duracao_minutos=duracao_minutos,
        descricao="Scout → validação → produção → qualidade → aprovação → pagamento.",
        local="Automático",
    )
