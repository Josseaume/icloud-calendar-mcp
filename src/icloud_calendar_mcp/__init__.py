"""Serveur MCP pour l'agenda iCloud (CalDAV).

Deux usages :
  icloud-calendar-mcp          lance le serveur (c'est Claude qui le fait)
  icloud-calendar-mcp check    vérifie config + Trousseau + connexion iCloud
"""

import sys

from .backend import BackendError, CaldavBackend
from .config import ConfigError, config_path, load_config, normalize
from .created import CreatedCalendars
from .keychain import KeychainError, read_password


def main() -> None:
    args = sys.argv[1:]
    if args == ["check"]:
        sys.exit(check())
    if args:
        print("Usage : icloud-calendar-mcp [check]", file=sys.stderr)
        sys.exit(2)
    from .server import run

    run()


def check() -> int:
    """Diagnostic lisible par un humain. N'affiche jamais le mot de passe."""
    try:
        config = load_config()
        print(f"Config    : {config_path()}")
        print(f"Apple ID  : {config.apple_id}")
        password = read_password()
        print("Trousseau : mot de passe trouvé (non affiché)")
        backend = CaldavBackend(config.caldav_url, config.apple_id, lambda: password)
        calendars = backend.list_calendars()
    except (ConfigError, KeychainError, BackendError) as exc:
        print(f"ÉCHEC : {exc}", file=sys.stderr)
        return 1

    print(f"iCloud    : connecté, {len(calendars)} calendrier(s) d'événements")
    created = CreatedCalendars(config_path().parent / "created_calendars.json")
    for cal in sorted(calendars, key=lambda c: normalize(c.name)):
        usage = config.usage(cal.name) or created.usage(cal.url) or "(usage non renseigné)"
        print(f"  - {cal.name:<32} {usage}")
    return 0
