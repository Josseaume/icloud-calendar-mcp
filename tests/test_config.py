import pytest

from icloud_calendar_mcp.config import ConfigError, parse_config

BASE = {
    "apple_id": "prenom.nom@exemple.com",
    "usages": {"Perso": "sport et vie perso"},
}


def test_config_valide():
    config = parse_config(BASE)
    assert config.apple_id == "prenom.nom@exemple.com"
    assert str(config.timezone) == "Europe/Paris"


def test_usage_insensible_a_la_casse_et_aux_espaces():
    assert parse_config(BASE).usage("  perso ") == "sport et vie perso"


def test_anciennes_listes_de_droits_ignorees():
    """Les clés de l'ancienne version (liste blanche, protégés) ne bloquent plus le démarrage."""
    config = parse_config({**BASE, "writable_calendars": ["Perso"], "protected_calendars": ["Cours ESIEE"]})
    assert config.apple_id == "prenom.nom@exemple.com"


@pytest.mark.parametrize("key", ["password", "app_password", "secret", "token", "mdp"])
def test_refuse_tout_secret_dans_la_config(key):
    with pytest.raises(ConfigError, match="Trousseau"):
        parse_config({**BASE, key: "quelque chose"})


def test_apple_id_obligatoire():
    with pytest.raises(ConfigError, match="apple_id"):
        parse_config({k: v for k, v in BASE.items() if k != "apple_id"})


def test_fuseau_inconnu():
    with pytest.raises(ConfigError, match="Fuseau"):
        parse_config({**BASE, "timezone": "Mars/Olympus"})
