"""Configuration du serveur. Elle ne contient aucun secret.

Elle vit hors du dépôt Git, dans ~/.config/icloud-calendar-mcp/config.toml
(chemin modifiable avec la variable d'environnement ICLOUD_CALENDAR_MCP_CONFIG).
"""

import os
import tomllib
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_PATH = Path.home() / ".config" / "icloud-calendar-mcp" / "config.toml"
ICLOUD_CALDAV_URL = "https://caldav.icloud.com/"

# Si une clé de la config contient un de ces mots, on refuse de démarrer :
# un secret n'a rien à faire dans un fichier texte.
_SECRET_WORDS = ("pass", "secret", "token", "mdp")


class ConfigError(ValueError):
    """La configuration est absente ou incohérente."""


def normalize(name: str) -> str:
    """Forme canonique d'un nom de calendrier, pour comparer sans piège.

    NFC : un « é » peut s'écrire de deux façons en Unicode, on les unifie.
    casefold : « Cours ESIEE » et « cours esiee » désignent le même calendrier.
    """
    return unicodedata.normalize("NFC", name).strip().casefold()


@dataclass(frozen=True)
class Config:
    apple_id: str
    timezone: ZoneInfo
    usages: dict[str, str] = field(default_factory=dict)  # nom normalisé -> à quoi il sert
    caldav_url: str = ICLOUD_CALDAV_URL

    def usage(self, calendar_name: str) -> str | None:
        return self.usages.get(normalize(calendar_name))


def config_path() -> Path:
    return Path(os.environ.get("ICLOUD_CALENDAR_MCP_CONFIG", DEFAULT_PATH)).expanduser()


def load_config(path: Path | None = None) -> Config:
    path = path or config_path()
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(
            f"Config introuvable : {path}. Copie config.example.toml à cet endroit."
        ) from None
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Config illisible ({path}) : {exc}") from None
    return parse_config(raw)


def parse_config(raw: dict) -> Config:
    for key in raw:
        if any(word in key.lower() for word in _SECRET_WORDS):
            raise ConfigError(
                f"Clé « {key} » refusée : aucun secret dans la config, "
                "le mot de passe va dans le Trousseau."
            )

    apple_id = raw.get("apple_id")
    if not isinstance(apple_id, str) or "@" not in apple_id:
        raise ConfigError("apple_id manquant ou invalide (attendu : l'email du compte Apple).")

    tz_name = raw.get("timezone", "Europe/Paris")
    try:
        timezone = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        raise ConfigError(f"Fuseau horaire inconnu : {tz_name!r}") from None

    usages = raw.get("usages", {})
    if not isinstance(usages, dict) or not all(
        isinstance(v, str) and len(v) <= 200 for v in usages.values()
    ):
        raise ConfigError("usages doit associer un nom de calendrier à une phrase courte.")

    return Config(
        apple_id=apple_id.strip(),
        timezone=timezone,
        usages={normalize(k): v.strip() for k, v in usages.items()},
    )

