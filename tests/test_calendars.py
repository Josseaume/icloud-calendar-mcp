import json

import pytest

from icloud_calendar_mcp.events import EventInputError
from icloud_calendar_mcp.service import ServiceError, describe_color, parse_color


def test_creer_un_calendrier_puis_y_ecrire(service, backend, created):
    result = service.create_calendar("Sport", "vert", "séances de sport")
    assert result["created_calendar"] == {"name": "Sport", "color": "#63DA38FF", "usage": "séances de sport"}
    service.create_event("Sport", "Basic Fit", "2026-09-28T18:00", "2026-09-28T19:30")
    cals = {c["name"]: c for c in service.list_calendars()}
    assert cals["Sport"]["usage"] == "séances de sport"  # l'usage est retenu


def test_la_memoire_survit_au_redemarrage(service, created):
    service.create_calendar("Sport")
    data = json.loads(created.path.read_text())
    assert [v["name"] for v in data.values()] == ["Sport"]
    assert oct(created.path.stat().st_mode & 0o777) == "0o600"


def test_nom_existant_refuse(service, backend):
    """Deux calendriers du même nom ne pourraient plus être désignés par leur nom."""
    with pytest.raises(ServiceError, match="existe déjà"):
        service.create_calendar("cours esiee")
    assert backend.writes == []


def test_plus_de_limite_de_creation(service, backend):
    for i in range(12):
        service.create_calendar(f"Cal {i}")
    assert len([w for w in backend.writes if w[0] == "make_calendar"]) == 12


def test_couleur_calendrier_modifiable(service, backend):
    assert service.set_calendar_color("Perso", "violet") == {"calendar": "Perso", "color": "violet"}
    assert backend.writes == [("set_color", "Perso", "#CC73E1FF")]


@pytest.mark.parametrize("calendar", ["Cours ESIEE", "Autre"])
def test_couleur_modifiable_partout(service, backend, calendar):
    assert service.set_calendar_color(calendar, "rouge")["color"] == "rouge"
    assert backend.writes == [("set_color", calendar, "#FF2968FF")]


def test_couleur_visible_dans_la_liste(service, backend):
    """Bug remonté par Arthur : Claude ne pouvait pas savoir lequel est « le orange »."""
    autre = next(c for c in backend.calendars if c.name == "Autre")
    backend.colors[autre.url] = "#FF9500FF"
    cals = {c["name"]: c for c in service.list_calendars()}
    assert cals["Autre"]["color"] == "orange"
    assert cals["Perso"]["color"] == "bleu"


@pytest.mark.parametrize("code,expected", [
    ("#FF9500FF", "orange"),
    ("#EB512EFF", "#EB512E (proche de rouge)"),
    ("#83D754FF", "#83D754 (proche de vert)"),
])
def test_describe_color(code, expected):
    assert describe_color(code) == expected


@pytest.mark.parametrize("value,expected", [("Vert", "#63DA38FF"), ("#1badf8", "#1BADF8FF"), ("1BADF8", "#1BADF8FF")])
def test_parse_color(value, expected):
    assert parse_color(value) == expected


def test_couleur_inconnue():
    with pytest.raises(EventInputError, match="Couleur inconnue"):
        parse_color("fuchsia fluo")


def test_reconnu_meme_si_icloud_change_de_serveur(created):
    """Bug vu en vrai : même calendrier, adresse différente selon la session."""
    created.add("https://p130-caldav.icloud.com:443/123/calendars/abc/", "Sport", None)
    assert created.contains("https://caldav.icloud.com/123/calendars/abc/")
    assert not created.contains("https://caldav.icloud.com/123/calendars/autre/")
