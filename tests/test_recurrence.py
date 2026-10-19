"""Événements récurrents : une seule occurrence, ou toute la série."""

from datetime import date, datetime

import icalendar
import pytest
import recurring_ical_events
from mcp import Client
from mcp_types import ElicitResult

from conftest import at, make_ics
from icloud_calendar_mcp.backend import BackendError
from icloud_calendar_mcp.events import EventInputError, from_component
from icloud_calendar_mcp.server import build_server


def series(backend, paris, **extra):
    """Basic Fit tous les jeudis 18:00-19:30, à partir du 1er octobre 2026."""
    ics = make_ics("bf", "Basic Fit", at(paris, 2026, 10, 1, 18), at(paris, 2026, 10, 1, 19, 30),
                   rrule={"freq": "weekly", "byday": "TH"}, **extra)
    backend.add("Perso", "bf.ics", ics)
    return "bf.ics"


def occurrences(backend, paris, start=date(2026, 10, 1), end=date(2026, 11, 30)):
    """Ce que l'iPhone afficherait : [(début local, fin local, titre)]."""
    cal = icalendar.Calendar.from_ical(backend.ics("Perso", "bf.ics"))
    found = recurring_ical_events.of(cal).between(start, end)
    return sorted((o.decoded("DTSTART").astimezone(paris).strftime("%a %d/%m %H:%M"),
                   o.decoded("DTEND").astimezone(paris).strftime("%H:%M"),
                   str(o["SUMMARY"])) for o in found)


def vevents(backend):
    return icalendar.Calendar.from_ical(backend.ics("Perso", "bf.ics")).walk("VEVENT")


# --- portée ------------------------------------------------------------------------


def test_serie_sans_portee_refusee(service, backend, paris):
    event_id = series(backend, paris)
    with pytest.raises(EventInputError, match="whole_series"):
        service.update_event("Perso", event_id, title="x")
    assert backend.writes == []


def test_occurrence_sur_evenement_simple_refusee(service, backend, paris):
    backend.add("Perso", "s.ics", make_ics("s", "RDV", at(paris, 2026, 10, 1, 9), at(paris, 2026, 10, 1, 10)))
    with pytest.raises(EventInputError, match="pas récurrent"):
        service.update_event("Perso", "s.ics", title="x", occurrence="2026-10-01T09:00")


def test_occurrence_inexistante(service, backend, paris):
    event_id = series(backend, paris)
    with pytest.raises(EventInputError, match="Aucune occurrence"):
        service.update_event("Perso", event_id, title="x", occurrence="2026-10-09T18:00")  # un vendredi


# --- une seule occurrence --------------------------------------------------------------


def test_renommer_une_seule_occurrence(service, backend, paris):
    event_id = series(backend, paris)
    result = service.update_event("Perso", event_id, title="Basic Fit jambes", occurrence="2026-10-15T18:00")
    assert result["scope"] == "cette occurrence seulement"
    assert result["updated"]["occurrence"] == "2026-10-15T18:00:00+02:00"
    shown = occurrences(backend, paris)
    assert ("Thu 15/10 18:00", "19:30", "Basic Fit jambes") in shown
    assert ("Thu 08/10 18:00", "19:30", "Basic Fit") in shown  # les autres ne bougent pas
    assert len(vevents(backend)) == 2  # le maître + une exception


def test_deplacer_une_seule_occurrence_puis_la_modifier_encore(service, backend, paris):
    event_id = series(backend, paris)
    service.update_event("Perso", event_id, start="2026-10-16T12:00", occurrence="2026-10-15T18:00")
    # Deuxième modification de la même occurrence : on vise toujours sa date d'ORIGINE.
    service.update_event("Perso", event_id, title="Basic Fit midi", occurrence="2026-10-15T18:00")
    shown = occurrences(backend, paris)
    assert ("Fri 16/10 12:00", "13:30", "Basic Fit midi") in shown  # durée gardée
    assert not any(s[0] == "Thu 15/10 18:00" for s in shown)
    assert len(vevents(backend)) == 2  # pas de doublon d'exception


def test_occurrence_visee_par_sa_date_seule(service, backend, paris):
    event_id = series(backend, paris)
    service.update_event("Perso", event_id, location="Salle B", occurrence="2026-10-22")
    override = [v for v in vevents(backend) if "RECURRENCE-ID" in v][0]
    assert str(override["LOCATION"]) == "Salle B"


# --- toute la série --------------------------------------------------------------------


def test_renommer_toute_la_serie_exceptions_comprises(service, backend, paris):
    event_id = series(backend, paris)
    service.update_event("Perso", event_id, start="2026-10-16T12:00", occurrence="2026-10-15T18:00")
    result = service.update_event("Perso", event_id, title="Salle de sport", whole_series=True)
    assert result["scope"].startswith("toute la série")
    assert {s[2] for s in occurrences(backend, paris)} == {"Salle de sport"}


def test_decaler_toute_la_serie_d_une_heure_ete_comme_hiver(service, backend, paris):
    """Repère pris en novembre (heure d'hiver) : toutes les dates passent à 19:00
    heure locale, y compris celles d'octobre (heure d'été)."""
    event_id = series(backend, paris, exdate=at(paris, 2026, 10, 8, 18))
    service.update_event("Perso", event_id, start="2026-11-05T19:00", end="2026-11-05T21:00",
                         occurrence="2026-11-05T18:00", whole_series=True)
    shown = occurrences(backend, paris)
    assert {s[0][-5:] for s in shown} == {"19:00"}
    assert {s[1] for s in shown} == {"21:00"}
    assert not any(s[0].startswith("Thu 08/10") for s in shown)  # la date exclue le reste


def test_decaler_toute_la_serie_au_vendredi(service, backend, paris):
    event_id = series(backend, paris)
    service.update_event("Perso", event_id, start="2026-10-16T18:00", occurrence="2026-10-15T18:00",
                         whole_series=True)
    shown = occurrences(backend, paris)
    assert {s[0][:3] for s in shown} == {"Fri"}
    assert str(vevents(backend)[0]["RRULE"].to_ical().decode()) == "FREQ=WEEKLY;BYDAY=FR"


def test_decalage_de_serie_deplace_aussi_les_exceptions(service, backend, paris):
    event_id = series(backend, paris)
    service.update_event("Perso", event_id, title="Jambes", occurrence="2026-10-15T18:00")
    service.update_event("Perso", event_id, start="2026-10-01T19:00", whole_series=True)
    assert ("Thu 15/10 19:00", "20:30", "Jambes") in occurrences(backend, paris)


# --- suppression -----------------------------------------------------------------------

pytestmark_anyio = pytest.mark.anyio


@pytest.fixture
def anyio_backend():
    return "asyncio"


async def delete(service, args, questions):
    async def callback(context, params):
        questions.append(params.message)
        return ElicitResult(action="accept", content={"garder": False})
    async with Client(build_server(service), elicitation_callback=callback) as client:
        return await client.call_tool("delete_event", args)


@pytestmark_anyio
async def test_supprimer_une_seule_occurrence(service, backend, paris):
    event_id = series(backend, paris)
    questions = []
    result = await delete(service, {"calendar": "Perso", "event_id": event_id,
                                    "occurrence": "2026-10-15T18:00"}, questions)
    assert '"deleted": true' in result.content[0].text
    assert "cette occurrence (les autres dates de la série sont gardées)" in questions[0]
    assert "jeudi 15 octobre 2026, 18:00 – 19:30" in questions[0]
    shown = occurrences(backend, paris)
    assert not any(s[0].startswith("Thu 15/10") for s in shown)
    assert any(s[0].startswith("Thu 22/10") for s in shown)
    assert backend.writes == [("replace", "Perso", event_id)]


@pytestmark_anyio
async def test_supprimer_une_occurrence_deplacee(service, backend, paris):
    event_id = series(backend, paris)
    service.update_event("Perso", event_id, start="2026-10-16T12:00", occurrence="2026-10-15T18:00")
    await delete(service, {"calendar": "Perso", "event_id": event_id, "occurrence": "2026-10-15T18:00"}, [])
    shown = occurrences(backend, paris)
    assert not any("16/10" in s[0] or "15/10" in s[0] for s in shown)
    assert len(vevents(backend)) == 1  # l'exception a disparu avec l'occurrence


@pytestmark_anyio
async def test_supprimer_toute_la_serie(service, backend, paris):
    event_id = series(backend, paris)
    questions = []
    result = await delete(service, {"calendar": "Perso", "event_id": event_id, "whole_series": True}, questions)
    assert '"deleted": true' in result.content[0].text
    assert "toute cette série" in questions[0]
    assert backend.writes == [("delete", "Perso", event_id)]


@pytestmark_anyio
async def test_suppression_avec_invites_previent_arthur(service, backend, paris):
    backend.add("Perso", "i.ics", make_ics("i", "Réunion", at(paris, 2026, 10, 1, 8), at(paris, 2026, 10, 1, 9),
                                         attendee="mailto:collegue@exemple.com"))
    questions = []
    await delete(service, {"calendar": "Perso", "event_id": "i.ics"}, questions)
    assert "invités" in questions[0]


def test_occurrence_modifiee_pendant_la_confirmation(service, backend, paris):
    """La série change sur l'iPhone entre la question et la réponse : rien n'est retiré."""
    event_id = series(backend, paris)
    target = service.prepare_deletion("Perso", event_id, occurrence="2026-10-15T18:00")
    backend.add("Perso", event_id, make_ics("bf", "Basic Fit (modifié)", at(paris, 2026, 10, 1, 18),
                                            at(paris, 2026, 10, 1, 19), rrule={"freq": "weekly"}))
    with pytest.raises(BackendError, match="modifié ailleurs"):
        service.delete_event(target)


# --- lecture -----------------------------------------------------------------------------


def test_occurrence_donnee_dans_list_events(paris):
    """Une occurrence déplacée garde sa date d'origine comme identifiant."""
    comp = icalendar.Event()
    comp.add("summary", "Basic Fit")
    comp.add("dtstart", datetime(2026, 10, 16, 12, 0, tzinfo=paris))
    comp.add("dtend", datetime(2026, 10, 16, 13, 30, tzinfo=paris))
    comp.add("recurrence-id", datetime(2026, 10, 15, 18, 0, tzinfo=paris))
    data = from_component(comp, "Perso", "bf.ics", paris).to_dict()
    assert data["occurrence"] == "2026-10-15T18:00:00+02:00"
    assert data["when"] == "vendredi 16 octobre 2026, 12:00 – 13:30"
