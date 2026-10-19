"""Mémoire des calendriers créés ou renommés par Claude, et de leur usage.

Quand Claude crée un calendrier, il note à quoi il sert (« séances de sport »),
pour savoir plus tard où ranger un événement. On le reconnaît au chemin de
son adresse CalDAV (qui ne change pas quand on le renomme), noté dans :
    ~/.config/icloud-calendar-mcp/created_calendars.json
"""

import json
import os
import tempfile
from pathlib import Path

from .backend import calendar_key


class CreatedCalendars:
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> dict[str, dict]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            return {}  # fichier illisible : on repart de zéro
        if not isinstance(data, dict):
            return {}
        return {calendar_key(url): info for url, info in data.items()}

    def contains(self, url: str) -> bool:
        return calendar_key(url) in self.load()

    def usage(self, url: str) -> str | None:
        return self.load().get(calendar_key(url), {}).get("usage")

    def add(self, url: str, name: str, usage: str | None) -> None:
        data = self.load()
        data[calendar_key(url)] = {"name": name, "usage": usage}
        self._save(data)

    def remove(self, url: str) -> None:
        data = self.load()
        if data.pop(calendar_key(url), None) is not None:
            self._save(data)

    def _save(self, data: dict[str, dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # Écriture atomique : on écrit un fichier temporaire puis on le renomme,
        # pour ne jamais laisser un fichier à moitié écrit.
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".created-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)
