import niquests
import pytest
from caldav.lib import error as caldav_error

from icloud_calendar_mcp import backend as backend_module
from icloud_calendar_mcp.backend import BackendError, CaldavBackend


class FakeDAVClient:
    def __init__(self, **kwargs):
        self.session = None

    def principal(self):
        return object()


def test_pas_de_http3(monkeypatch):
    """Bug vu en vrai : en HTTP/3 (UDP), une connexion inactive coupée par le
    réseau faisait attendre 30 s puis échouer. On force une session TCP."""
    monkeypatch.setattr(backend_module.caldav, "DAVClient", FakeDAVClient)
    backend = CaldavBackend("https://exemple.invalid/", "moi@exemple.com", lambda: "FAUX-MDP")
    backend._get_principal()
    assert isinstance(backend._client.session, niquests.Session)
    assert backend._client.session._disable_http3 is True


def test_refus_d_ecriture_icloud_explique(monkeypatch):
    """Un 403 d'iCloud peut venir d'un calendrier partagé en lecture seule,
    pas seulement d'un mauvais mot de passe : le message doit le dire."""
    backend = CaldavBackend("https://exemple.invalid/", "moi@exemple.com", lambda: "FAUX-MDP")
    with pytest.raises(BackendError, match="partagé en lecture seule"):
        with backend._errors():
            raise caldav_error.AuthorizationError("403 Forbidden")
