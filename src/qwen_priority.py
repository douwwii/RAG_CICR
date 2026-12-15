"""Priorité des recherches sur la préparation des dossiers pour l'accès à Qwen.

Qwen traite une demande à la fois. Pendant une recherche analysée (reformulation et jugement de
pertinence), la préparation (synthèse, chronologie, noms) attend avant chacun de ses appels ; un
appel déjà envoyé va à son terme. Une nouvelle recherche demande à la précédente de s'arrêter.
"""
from contextlib import contextmanager
from threading import Condition, Event

_turn = Condition()
_searches = 0
_latest: Event | None = None


@contextmanager
def search():
    """Marquer une recherche en cours. Rend son signal d'arrêt, levé quand une recherche plus récente démarre."""
    global _searches, _latest
    stop = Event()
    with _turn:
        if _latest is not None:
            _latest.set()
        _latest = stop
        _searches += 1
    try:
        yield stop
    finally:
        with _turn:
            _searches -= 1
            if _latest is stop:
                _latest = None
            _turn.notify_all()


def searching() -> bool:
    with _turn:
        return _searches > 0


def wait_for_searches(poll: float = 1.0) -> None:
    """Attendre qu'aucune recherche ne soit en cours."""
    with _turn:
        while _searches:
            _turn.wait(poll)


class Background:
    """Client de préparation : cède la place aux recherches avant chaque appel à Qwen."""

    def __init__(self, client):
        self.client = client

    def generate(self, system_prompt, text, schema):
        wait_for_searches()
        return self.client.generate(system_prompt, text, schema)

    def __getattr__(self, name):
        return getattr(self.client, name)
