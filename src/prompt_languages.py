"""Consignes Qwen versionnées et langues de sortie.

Toutes les consignes sont rédigées en anglais. La langue du dossier ne change que ce qu'elles
demandent d'écrire dans cette langue (requête de recherche, résumés, libellés) ; les réponses à
l'utilisateur suivent la langue de l'interface. Sans langue connue, la sortie est en anglais.
"""
from functools import lru_cache
import json
from pathlib import Path
from typing import Literal

DocumentLanguage = Literal['fr', 'en', 'es', 'ar']
LANGUAGES = ('fr', 'en', 'es', 'ar')
DEFAULT_LANGUAGE = 'en'
# Un code de langue seul (« es ») ne suffit pas au modèle : il lui faut le nom de la langue.
LANGUAGE_NAMES = dict(fr='French', en='English', es='Spanish', ar='Arabic')
PROMPT_SET = 'v2'


def validate_language(language):
    if language is not None and language not in LANGUAGES:
        raise ValueError('Langue de dossier non prise en charge.')
    return language


def language_name(language):
    """Nom anglais de la langue de sortie ; anglais si elle n'est pas définie."""
    return LANGUAGE_NAMES[validate_language(language) or DEFAULT_LANGUAGE]


def output_rule(language, what):
    """Consigne de langue de sortie, à placer en fin de prompt système."""
    name = language_name(language)
    return (f'\nOutput language: {name}. Write {what} in {name}, even if the supplied texts are in another '
            'language. Keep in the original language only proper names, titles of documents or acts, and short '
            'quotations in quotation marks.')


@lru_cache(maxsize=4)
def prompts_for(language):
    validate_language(language)
    if language is None:
        raise ValueError('Une langue explicite est requise pour les consignes localisées.')
    path = Path(__file__).resolve().parents[1] / 'prompts' / 'case_languages' / PROMPT_SET / 'case.json'
    template = json.loads(path.read_text(encoding='utf-8'))
    # replace plutôt que format : la consigne de reprise contient le champ {kind}, rempli plus tard.
    return {key: text.replace('{language}', LANGUAGE_NAMES[language]) for key, text in template.items()}
