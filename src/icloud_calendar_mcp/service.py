"""La logique de l'agenda, sans aucun accès réseau direct.

Toute demande de Claude passe par ici avant d'atteindre iCloud : on y valide
les données (dates, textes) et on y fabrique les modifications. Il parle à un
« backend » (le vrai iCloud, ou un faux en mémoire pendant les tests).
Tous les calendriers sont modifiables ; seule la suppression demande l'accord
d'Arthur (voir server.py).
"""

import copy
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import icalendar

from .backend import CalendarRef, calendar_key, validate_event_id
from .config import Config, normalize
from .created import CreatedCalendars
from .events import (
    EventInfo,
    EventInputError,
    build_ical,
    check_duration,
    clean_text,
    describe_period,
    event_times,
    from_component,
    parse_when,
    range_bounds,
    replace_prop,
    to_local,
)
from .recurrence import (
    duration_of,
    exclude_occurrence,
    has_attendees,
    master_of,
    occurrence_vevent,
    pick_scope,
    shift_series,
    vevents,
)

# Une recherche couvre au plus ~3 mois : au-delà, Claude doit découper.
MAX_RANGE = timedelta(days=92)

# Palette de l'app Calendrier d'Apple.
COLORS = {"rouge": "#FF2968", "orange": "#FF9500", "jaune": "#FFCC00", "vert": "#63DA38",
          "bleu": "#1BADF8", "violet": "#CC73E1", "marron": "#A2845E"}
_HEX_COLOR = re.compile(r"#?([0-9A-Fa-f]{6})")


def describe_color(code: str) -> str:
    """« #FF9500FF » -> « orange » ; couleur hors palette -> « #EB512E (proche de rouge) »."""
    hex6 = code.strip().upper()[:7]
    for name, palette_hex in COLORS.items():
        if palette_hex == hex6:
            return name
    try:
        rgb = [int(hex6[i:i + 2], 16) for i in (1, 3, 5)]
    except ValueError:
        return code
    def distance(palette_hex: str) -> int:
        other = [int(palette_hex[i:i + 2], 16) for i in (1, 3, 5)]
        return sum((a - b) ** 2 for a, b in zip(rgb, other))
    nearest = min(COLORS, key=lambda name: distance(COLORS[name]))
    return f"{hex6} (proche de {nearest})"


def parse_color(value: str) -> str:
    """« vert » ou « #63DA38 » -> « #63DA38FF » (format Apple, opacité incluse)."""
    named = COLORS.get(normalize(value))
    if named:
        return named + "FF"
    match = _HEX_COLOR.fullmatch(value.strip())
    if match:
        return "#" + match.group(1).upper() + "FF"
    raise EventInputError(f"Couleur inconnue. Au choix : {', '.join(COLORS)}, ou un code #RRGGBB.")


class ServiceError(RuntimeError):
    """Refus ou erreur à expliquer à Claude (message sûr, en français)."""


@dataclass(frozen=True)
class DeletionTarget:
    """Ce qui sera supprimé si Arthur confirme : l'événement ET sa version (etag).

    `replacement` : pour une seule occurrence d'une série, le nouveau contenu
    de la série (sans cette date), enregistré à la place d'une suppression.
    """

    calendar: CalendarRef
    event_id: str
    etag: str | None
    summary: dict
    question: str
    replacement: str | None = None


@dataclass(frozen=True)
class CalendarDeletionTarget:
    """Le calendrier qui sera supprimé si Arthur confirme."""

    calendar: CalendarRef
    question: str


class CalendarService:
    def __init__(self, backend, config: Config, created: CreatedCalendars,
                 clock: Callable[[], datetime] | None = None):
        self.backend = backend
        self.config = config
        self.created = created
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    # --- lecture ------------------------------------------------------------

    def list_calendars(self) -> list[dict]:
        colors = self.backend.calendar_colors()
        result = []
        for cal in sorted(self.backend.list_calendars(), key=lambda c: normalize(c.name)):
            entry = {"name": cal.name}
            color = colors.get(calendar_key(cal.url))
            if color:
                entry["color"] = describe_color(color)
            usage = self.config.usage(cal.name) or self.created.usage(cal.url)
            if usage:
                entry["usage"] = usage
            result.append(entry)
        return result

    def list_events(self, start: str, end: str, calendar: str | None = None) -> dict:
        tz = self.config.timezone
        start_dt, end_dt = range_bounds(start, end, tz)
        if end_dt - start_dt > MAX_RANGE:
            raise ServiceError("Période trop longue (3 mois maximum) : découpe la recherche.")

        calendars = [self._find_calendar(calendar)] if calendar else self.backend.list_calendars()
        events = [
            from_component(comp, cal.name, event_id, tz)
            for cal in calendars
            for event_id, comp in self.backend.search(cal, start_dt, end_dt)
        ]
        events.sort(key=lambda e: e.sort_key())
        return {
            "period": describe_period(start_dt, end_dt),
            "count": len(events),
            "events": [e.to_dict() for e in events],
        }

    # --- écriture -------------------------------------------------------------

    def create_event(self, calendar: str | None, title: str, start: str, end: str | None = None,
                     all_day: bool = False, location: str | None = None, notes: str | None = None,
                     alert_minutes_before: int | None = None) -> dict:
        target = self._target_calendar(calendar)
        # Les données sont nettoyées et validées avant d'aller sur iCloud.
        tz = self.config.timezone
        title = clean_text(title)
        if not title:
            raise EventInputError("Le titre est obligatoire.")
        location = clean_text(location)
        notes = clean_text(notes, multiline=True)
        start_value, end_value = event_times(start, end, all_day, tz)

        # Les chevauchements, cherchés AVANT de créer (sinon on se trouverait soi-même).
        conflicts = [] if all_day else self._conflicts(start_value, end_value)

        now = self.clock()
        ical = build_ical(uid=str(uuid.uuid4()).upper(), title=title, start=start_value, end=end_value,
                          all_day=all_day, location=location, notes=notes,
                          alert_minutes=alert_minutes_before, now=now)
        event_id = self.backend.create(target, ical)

        created = EventInfo(calendar=target.name, event_id=event_id, title=title, start=start_value,
                            end=end_value, all_day=all_day, location=location, notes=notes)
        result = {"created": created.to_dict()}
        if conflicts:
            result["conflicts"] = conflicts
        if self._is_past(start_value, now):
            result["warning"] = "Attention : cet événement est dans le passé."
        return result

    def update_event(self, calendar: str | None, event_id: str, title: str | None = None,
                     start: str | None = None, end: str | None = None,
                     location: str | None = None, notes: str | None = None,
                     occurrence: str | None = None, whole_series: bool = False) -> dict:
        target = self._target_calendar(calendar)
        validate_event_id(event_id)
        if all(v is None for v in (title, start, end, location, notes)):
            raise EventInputError("Rien à modifier : donne au moins un champ.")
        tz = self.config.timezone
        title = clean_text(title)
        if title == "":
            raise EventInputError("Le titre ne peut pas être vide.")
        location = clean_text(location)
        notes = clean_text(notes, multiline=True)
        new_start = parse_when(start, tz) if start else None
        new_end = parse_when(end, tz) if end else None
        occ = parse_when(occurrence, tz) if occurrence else None
        now = self.clock()

        def mutate(ical: icalendar.Calendar) -> dict:
            # Tout est décidé sur la version FRAÎCHEMENT relue, celle qui sera
            # enregistrée : pas de décalage possible entre contrôle et écriture.
            scope = pick_scope(ical, occ, whole_series)
            if scope == "occurrence":
                touched = [occurrence_vevent(ical, occ, tz)]
            elif scope == "series":
                touched = vevents(ical)  # le maître et toutes ses exceptions
            else:
                touched = vevents(ical)[:1]
            for vevent in touched:
                if title is not None:
                    replace_prop(vevent, "SUMMARY", title)
                if location is not None:
                    replace_prop(vevent, "LOCATION", location)  # "" = supprimer le lieu
                if notes is not None:
                    replace_prop(vevent, "DESCRIPTION", notes)  # "" = supprimer les notes
                replace_prop(vevent, "DTSTAMP", now)
                replace_prop(vevent, "LAST-MODIFIED", now)
            if new_start is not None or new_end is not None:
                if scope == "series":
                    shift_series(ical, occ, new_start, new_end, tz)
                else:
                    self._move(touched[0], new_start, new_end)
            ical.add_missing_timezones()
            shown = (master_of(ical) if scope == "series" else None) or touched[0]
            return {"info": from_component(shown, target.name, event_id, tz),
                    "scope": scope, "attendees": has_attendees(ical)}

        outcome = self.backend.update(target, event_id, mutate)
        result = {"updated": outcome["info"].to_dict()}
        if outcome["scope"] == "series":
            result["scope"] = "toute la série (« when » = première occurrence)"
        elif outcome["scope"] == "occurrence":
            result["scope"] = "cette occurrence seulement"
        if outcome["attendees"]:
            result["warning"] = "Événement avec invités : iCloud peut leur envoyer la modification."
        return result

    def _move(self, vevent: icalendar.Component, new_start, new_end) -> None:
        """Change les horaires. Si seul le début change, la durée est conservée.

        Passer d'une journée entière à un horaire (ou l'inverse) se fait en
        donnant des dates seules (2026-10-02) ou des heures (2026-10-02T10:00).
        """
        old_start = vevent.decoded("DTSTART")
        was_all_day = not isinstance(old_start, datetime)
        old_end = old_start + duration_of(vevent)
        kinds = {isinstance(v, datetime) for v in (new_start, new_end) if v is not None}
        if len(kinds) > 1:
            raise EventInputError("Début et fin : deux dates (journée entière) ou deux heures, pas un mélange.")
        all_day = not kinds.pop()

        if all_day == was_all_day:
            start = new_start if new_start is not None else old_start
            if new_end is not None:
                end = new_end + timedelta(days=1) if all_day else new_end  # fin de journée entière : lendemain
            else:
                end = start + (old_end - old_start)
        elif all_day:  # horaire -> journée entière
            start = new_start if new_start is not None else to_local(old_start, self.config.timezone).date()
            end = (new_end if new_end is not None else start) + timedelta(days=1)
        else:  # journée entière -> horaire
            if new_start is None or new_end is None:
                raise EventInputError(
                    "Pour passer d'une journée entière à un horaire, donne le début ET la fin "
                    "avec l'heure (2026-10-02T10:00)."
                )
            start, end = new_start, new_end
        if all_day:
            if end <= start:
                raise EventInputError("Le dernier jour doit être le même jour ou après le premier.")
        else:
            check_duration(start, end)
        vevent.pop("DURATION", None)
        replace_prop(vevent, "DTSTART", start)
        replace_prop(vevent, "DTEND", end)

    def _conflicts(self, start: datetime, end: datetime) -> list[dict]:
        """Événements à horaire qui chevauchent le créneau, dans tous les calendriers."""
        found = []
        for cal in self.backend.list_calendars():
            for event_id, comp in self.backend.search(cal, start, end):
                info = from_component(comp, cal.name, event_id, self.config.timezone)
                if not info.all_day:
                    found.append({"calendar": info.calendar, "title": info.title,
                                  "when": info.to_dict()["when"]})
        return found

    @staticmethod
    def _is_past(start: datetime | date, now: datetime) -> bool:
        if isinstance(start, datetime):
            return start < now
        return start < now.date()

    def _target_calendar(self, name: str | None) -> CalendarRef:
        """Le calendrier visé par une écriture : il doit être nommé, pas deviné."""
        if not name or not name.strip():
            raise ServiceError("Précise le calendrier : choisis-le d'après son usage (list_calendars).")
        return self._find_calendar(name)

    # --- suppression ------------------------------------------------------------

    def prepare_deletion(self, calendar: str | None, event_id: str, occurrence: str | None = None,
                         whole_series: bool = False) -> DeletionTarget:
        """Lit l'événement et prépare la question de confirmation. Ne supprime rien."""
        target = self._target_calendar(calendar)
        validate_event_id(event_id)
        tz = self.config.timezone
        occ = parse_when(occurrence, tz) if occurrence else None
        ical, etag = self.backend.get(target, event_id)
        scope = pick_scope(ical, occ, whole_series)
        attendees = has_attendees(ical)
        replacement = None

        if scope == "occurrence":
            # L'occurrence telle qu'elle apparaît (calculée sur une copie, pour la question).
            shown = occurrence_vevent(copy.deepcopy(ical), occ, tz)
            if exclude_occurrence(ical, occ, tz):
                master = master_of(ical)
                if master is not None:
                    replace_prop(master, "SEQUENCE", int(master.get("SEQUENCE", 0)) + 1)
                    replace_prop(master, "LAST-MODIFIED", self.clock())
                replacement = ical.to_ical().decode()
            what = "cette occurrence (les autres dates de la série sont gardées)"
        elif scope == "series":
            shown = master_of(ical) or vevents(ical)[0]
            what = "toute cette série (toutes ses dates)"
        else:
            shown = vevents(ical)[0]
            what = "cet événement"

        info = from_component(shown, target.name, event_id, tz).to_dict()
        if scope != "single":
            info["scope"] = what
        # Titre ramené sur une ligne et raccourci : il vient d'iCloud, peut-être
        # d'un tiers, et ne doit pas pouvoir « réécrire » la question affichée.
        title = " ".join(info["title"].split())[:120]
        when = f"Série qui commence le {info['when']}" if scope == "series" else info["when"]
        question = (
            f"Claude demande à supprimer {what} de ton agenda iCloud :\n\n"
            f"« {title} »\n{when}\nCalendrier : {target.name}\n\n"
            + ("Il y a des invités : iCloud peut les prévenir.\n" if attendees else "")
            + "La suppression est définitive (Mac et iPhone)."
        )
        return DeletionTarget(calendar=target, event_id=event_id, etag=etag, summary=info,
                              question=question, replacement=replacement)

    def delete_event(self, target: DeletionTarget) -> dict:
        """À n'appeler qu'APRÈS la confirmation d'Arthur (voir server.py)."""
        if target.replacement is not None:
            # Une occurrence : on réenregistre la série sans elle, si elle n'a pas changé.
            self.backend.replace(target.calendar, target.event_id, target.replacement, target.etag)
        else:
            self.backend.delete(target.calendar, target.event_id, target.etag)
        return {"deleted": True, "event": target.summary}

    # --- gestion des calendriers ----------------------------------------------

    def create_calendar(self, name: str, color: str | None = None, usage: str | None = None) -> dict:
        name = clean_text(name)
        if not name:
            raise EventInputError("Le nom du calendrier est obligatoire.")
        self._check_name_free(name)
        color_code = parse_color(color) if color else None
        usage = clean_text(usage)

        ref = self.backend.make_calendar(name, color_code)
        self.created.add(ref.url, ref.name, usage)
        result = {"name": ref.name}
        if color_code:
            result["color"] = color_code
        if usage:
            result["usage"] = usage
        return {"created_calendar": result}

    def rename_calendar(self, calendar: str, new_name: str) -> dict:
        ref = self._target_calendar(calendar)
        new_name = clean_text(new_name)
        if not new_name:
            raise EventInputError("Le nouveau nom est obligatoire.")
        if normalize(new_name) != normalize(ref.name):
            self._check_name_free(new_name)
        usage = self.config.usage(ref.name) or self.created.usage(ref.url)
        self.backend.rename_calendar(ref, new_name)
        # L'usage de config.toml est rangé par nom : on le recopie dans la mémoire
        # (rangée par adresse) pour qu'il suive le calendrier sous son nouveau nom.
        self.created.add(ref.url, new_name, usage)
        result = {"calendar": new_name, "previous_name": ref.name}
        if usage:
            result["usage"] = usage
        return {"renamed": result}

    def prepare_calendar_deletion(self, calendar: str) -> CalendarDeletionTarget:
        """Prépare la question de confirmation. Ne supprime rien."""
        ref = self._target_calendar(calendar)
        name = " ".join(ref.name.split())[:120]  # nom venu d'iCloud : sur une ligne, raccourci
        question = (
            f"Claude demande à supprimer le calendrier entier « {name} » de ton iCloud, "
            "avec TOUS ses événements.\n\n"
            "C'est définitif sur Mac et iPhone (seule issue ensuite : la restauration "
            "des calendriers sur icloud.com, qui remet tout l'agenda à une date passée)."
        )
        return CalendarDeletionTarget(calendar=ref, question=question)

    def delete_calendar(self, target: CalendarDeletionTarget) -> dict:
        """À n'appeler qu'APRÈS la confirmation d'Arthur (voir server.py)."""
        self.backend.delete_calendar(target.calendar)
        self.created.remove(target.calendar.url)
        return {"deleted": True, "calendar": target.calendar.name}

    def set_calendar_color(self, calendar: str, color: str) -> dict:
        ref = self._target_calendar(calendar)
        color_code = parse_color(color)
        self.backend.set_color(ref, color_code)
        return {"calendar": ref.name, "color": describe_color(color_code)}

    # --- outils internes ----------------------------------------------------

    def _find_calendar(self, name: str) -> CalendarRef:
        calendars = self.backend.list_calendars()
        matches = [c for c in calendars if normalize(c.name) == normalize(name)]
        if not matches:
            names = ", ".join(sorted(c.name for c in calendars))
            raise ServiceError(f"Calendrier « {name} » introuvable. Calendriers : {names}.")
        if len(matches) > 1:
            # Deux calendriers de même nom : impossible de savoir lequel est
            # visé, donc on refuse plutôt que de deviner.
            raise ServiceError(
                f"Plusieurs calendriers s'appellent « {name} » : renomme-en un dans l'app Calendrier."
            )
        return matches[0]

    def _check_name_free(self, name: str) -> None:
        """Deux calendriers du même nom ne pourraient plus être désignés par leur nom."""
        if any(normalize(c.name) == normalize(name) for c in self.backend.list_calendars()):
            raise ServiceError(f"Un calendrier « {name} » existe déjà : choisis un autre nom.")
