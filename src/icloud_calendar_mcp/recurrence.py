"""Événements récurrents : viser une seule occurrence, ou toute la série.

Dans iCloud, une série (« Basic Fit tous les jeudis ») est UN fichier .ics qui
contient :
  - l'événement « maître » : la première date + la règle de répétition (RRULE) ;
  - des « exceptions » : une occurrence modifiée (déplacée, renommée...) est un
    second VEVENT, qui porte la date d'origine de l'occurrence (RECURRENCE-ID) ;
  - des dates exclues (EXDATE) : les occurrences supprimées.

Modifier une seule occurrence = ajouter ou modifier une exception.
Supprimer une seule occurrence = ajouter une date exclue.
"""

import copy
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import icalendar
import recurring_ical_events

from .events import EventInputError, to_local

RECURRENCE_KEYS = ("RRULE", "RDATE", "RECURRENCE-ID")
JOURS_ICAL = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]


def vevents(ical: icalendar.Calendar) -> list[icalendar.Component]:
    return list(ical.walk("VEVENT"))


def master_of(ical: icalendar.Calendar) -> icalendar.Component | None:
    """Le VEVENT qui porte la règle de répétition (celui sans RECURRENCE-ID)."""
    return next((v for v in vevents(ical) if "RECURRENCE-ID" not in v), None)


def is_recurring(ical: icalendar.Calendar) -> bool:
    found = vevents(ical)
    return len(found) > 1 or any(k in v for v in found for k in RECURRENCE_KEYS)


def has_attendees(ical: icalendar.Calendar) -> bool:
    return any(k in v for v in vevents(ical) for k in ("ATTENDEE", "ORGANIZER"))


def pick_scope(ical: icalendar.Calendar, occurrence, whole_series: bool) -> str:
    """« single » (événement simple), « occurrence » ou « series »."""
    if not is_recurring(ical):
        if occurrence is not None:
            raise EventInputError("Cet événement n'est pas récurrent : retire « occurrence ».")
        return "single"
    if whole_series:
        return "series"
    if occurrence is not None:
        return "occurrence"
    raise EventInputError(
        "Événement récurrent : précise « occurrence » (champ occurrence de list_events) "
        "pour une seule date, ou whole_series=true pour toute la série."
    )


# --- trouver une occurrence -------------------------------------------------------


def same_instance(value: datetime | date, wanted: datetime | date, tz: ZoneInfo) -> bool:
    """La date d'origine `value` d'une occurrence correspond-elle à `wanted` ?"""
    if isinstance(value, datetime):
        if isinstance(wanted, datetime):
            return to_local(value, tz) == to_local(wanted, tz)
        return to_local(value, tz).date() == wanted  # une date seule suffit à viser le jour
    wanted_day = to_local(wanted, tz).date() if isinstance(wanted, datetime) else wanted
    return value == wanted_day


def find_override(ical: icalendar.Calendar, occurrence, tz: ZoneInfo) -> icalendar.Component | None:
    """L'exception déjà enregistrée pour cette occurrence, s'il y en a une."""
    for v in vevents(ical):
        if "RECURRENCE-ID" in v and same_instance(v.decoded("RECURRENCE-ID"), occurrence, tz):
            return v
    return None


def instance_start(ical: icalendar.Calendar, occurrence, tz: ZoneInfo) -> datetime | date:
    """Date d'origine de l'occurrence visée, dans le format de la série.

    On déplie la série autour de la date demandée : une date exclue (EXDATE)
    ou hors de la règle n'est pas trouvée, et c'est une erreur.
    """
    day = to_local(occurrence, tz).date() if isinstance(occurrence, datetime) else occurrence
    window_start = datetime.combine(day - timedelta(days=1), time.min, tzinfo=tz)
    window_end = datetime.combine(day + timedelta(days=2), time.min, tzinfo=tz)
    for occ in recurring_ical_events.of(ical).between(window_start, window_end):
        original = occ.decoded("RECURRENCE-ID") if "RECURRENCE-ID" in occ else occ.decoded("DTSTART")
        if same_instance(original, occurrence, tz):
            return original
    raise EventInputError(
        "Aucune occurrence de cette série à cette date : vérifie le champ occurrence de list_events."
    )


def occurrence_vevent(ical: icalendar.Calendar, occurrence, tz: ZoneInfo) -> icalendar.Component:
    """Le VEVENT à modifier pour toucher UNE occurrence (créé s'il n'existe pas)."""
    existing = find_override(ical, occurrence, tz)
    if existing is not None:
        return existing
    master = master_of(ical)
    if master is None:
        raise EventInputError("Occurrence introuvable dans cet événement.")
    original = instance_start(ical, occurrence, tz)
    override = copy.deepcopy(master)  # copie complète, rappels compris
    for key in ("RRULE", "RDATE", "EXDATE", "EXRULE", "DTSTART", "DTEND", "DURATION"):
        override.pop(key, None)
    override.add("recurrence-id", original)
    override.add("dtstart", original)
    override.add("dtend", original + duration_of(master))
    ical.add_component(override)
    return override


def exclude_occurrence(ical: icalendar.Calendar, occurrence, tz: ZoneInfo) -> bool:
    """Retire UNE occurrence de la série. Renvoie False s'il ne reste plus rien."""
    override = find_override(ical, occurrence, tz)
    master = master_of(ical)
    if master is not None:
        original = override.decoded("RECURRENCE-ID") if override is not None else instance_start(ical, occurrence, tz)
        master.add("exdate", original)
    elif override is None:
        raise EventInputError("Occurrence introuvable dans cet événement.")
    if override is not None:
        ical.subcomponents.remove(override)
    return bool(vevents(ical))


# --- décaler toute la série ---------------------------------------------------------


def duration_of(vevent: icalendar.Component) -> timedelta:
    start = vevent.decoded("DTSTART")
    if "DTEND" in vevent:
        return vevent.decoded("DTEND") - start
    if "DURATION" in vevent:
        return vevent.decoded("DURATION")
    return timedelta(days=1) if not isinstance(start, datetime) else timedelta(0)


def shift(value: datetime | date, delta: timedelta) -> datetime | date:
    """Décale en heure « murale » : 18:00 + 1 h = 19:00, été comme hiver."""
    if isinstance(value, datetime) and value.tzinfo is not None:
        return (value.replace(tzinfo=None) + delta).replace(tzinfo=value.tzinfo)
    if isinstance(value, datetime):
        return value + delta
    return value + timedelta(days=delta.days)


def _in_frame(value: datetime, like: datetime, tz: ZoneInfo) -> datetime:
    """Exprime `value` comme `like` : dans son fuseau, ou en heure flottante (locale)."""
    if like.tzinfo is None:
        return to_local(value, tz).replace(tzinfo=None)
    return value.astimezone(like.tzinfo)


def _wall(value: datetime | date):
    """L'heure telle qu'affichée dans son fuseau (sans le fuseau)."""
    return value.replace(tzinfo=None) if isinstance(value, datetime) else value


def _day(value: datetime | date) -> date:
    return value.date() if isinstance(value, datetime) else value


def shift_series(ical: icalendar.Calendar, reference, new_start, new_end, tz: ZoneInfo) -> None:
    """Change les horaires de toute la série.

    `reference` = l'occurrence dont Arthur donne les nouveaux horaires (None =
    la première). Toutes les occurrences sont décalées d'autant, exceptions et
    dates exclues comprises, pour que rien ne « reste à l'ancienne heure ».
    """
    master = master_of(ical)
    if master is None:
        raise EventInputError("Série sans événement principal : modifie les occurrences une par une.")
    first = master.decoded("DTSTART")
    all_day = not isinstance(first, datetime)
    for value in (new_start, new_end):
        if value is not None and isinstance(value, datetime) == all_day:
            raise EventInputError(
                "Passer toute une série de journée entière à horaire (ou l'inverse) n'est pas géré : "
                "fais-le occurrence par occurrence."
            )
    ref = instance_start(ical, reference, tz) if reference is not None else first
    old_duration = duration_of(master)

    if all_day:
        start = new_start if new_start is not None else ref
        delta = start - ref
        new_duration = (new_end + timedelta(days=1) - start) if new_end is not None else old_duration
        if new_duration <= timedelta(0):
            raise EventInputError("Le dernier jour doit être le même jour ou après le premier.")
    else:
        start = _in_frame(new_start, first, tz) if new_start is not None else ref
        delta = _wall(start) - _wall(ref)
        if new_end is not None:
            new_duration = to_local(new_end, tz) - to_local(start, tz)
        else:
            new_duration = old_duration
        if new_duration <= timedelta(0):
            raise EventInputError("La fin doit être après le début.")

    _shift_rule(master, delta, (_day(shift(ref, delta)) - _day(ref)).days)

    new_first = shift(first, delta)
    master.pop("DURATION", None)
    _replace(master, "DTSTART", new_first)
    _replace(master, "DTEND", new_first + new_duration)
    _shift_dates(master, "EXDATE", delta)
    _shift_dates(master, "RDATE", delta)

    for v in vevents(ical):
        if v is master or "RECURRENCE-ID" not in v:
            continue
        _replace(v, "RECURRENCE-ID", shift(v.decoded("RECURRENCE-ID"), delta))
        own_start = v.decoded("DTSTART")
        own_duration = duration_of(v)
        if own_duration == old_duration:
            own_duration = new_duration  # exception qui avait la durée normale : elle suit
        v.pop("DURATION", None)
        _replace(v, "DTSTART", shift(own_start, delta))
        _replace(v, "DTEND", shift(own_start, delta) + own_duration)


def _shift_rule(master: icalendar.Component, delta: timedelta, day_shift: int) -> None:
    """Met la règle à jour : jour de la semaine (BYDAY) et date de fin (UNTIL)."""
    if "RRULE" not in master:
        return
    rule = master["RRULE"]
    if "UNTIL" in rule:
        rule["UNTIL"] = [shift(u, delta) for u in rule["UNTIL"]]
    if day_shift % 7 == 0:
        return
    if any(k in rule for k in ("BYMONTHDAY", "BYYEARDAY", "BYWEEKNO", "BYSETPOS")):
        raise EventInputError(
            "Cette série suit une règle par date du mois ou de l'année : changer son jour "
            "n'est pas géré ici. Change l'heure seulement, ou fais-le dans l'app Calendrier."
        )
    if "BYDAY" in rule:
        rule["BYDAY"] = [_shift_weekday(str(d), day_shift) for d in rule["BYDAY"]]


def _shift_weekday(code: str, days: int) -> str:
    """« TH » + 1 jour -> « FR » ; « 2TH » + 1 -> « 2FR » (l'ordinal est gardé)."""
    prefix, day = code[:-2], code[-2:].upper()
    return prefix + JOURS_ICAL[(JOURS_ICAL.index(day) + days) % 7]


def _shift_dates(vevent: icalendar.Component, key: str, delta: timedelta) -> None:
    if key not in vevent:
        return
    raw = vevent[key]
    lists = raw if isinstance(raw, list) else [raw]
    values = [d.dt for lst in lists for d in lst.dts]
    if any(isinstance(v, tuple) for v in values):
        raise EventInputError("Série avec des dates en période (RDATE) : à modifier dans l'app Calendrier.")
    vevent.pop(key)
    vevent.add(key.lower(), [shift(v, delta) for v in values])


def _replace(vevent: icalendar.Component, key: str, value) -> None:
    vevent.pop(key, None)
    vevent.add(key.lower(), value)
