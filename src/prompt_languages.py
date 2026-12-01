"""Consignes Qwen versionnées, choisies explicitement par dossier."""
from functools import lru_cache
import json
from pathlib import Path
from typing import Literal

DocumentLanguage = Literal['fr', 'en', 'es', 'ar']
LANGUAGES = ('fr', 'en', 'es', 'ar')


def validate_language(language):
    if language is not None and language not in LANGUAGES:
        raise ValueError('Langue de dossier non prise en charge.')
    return language


@lru_cache(maxsize=4)
def prompts_for(language):
    validate_language(language)
    if language is None:
        raise ValueError('Une langue explicite est requise pour les consignes localisées.')
    path = Path(__file__).resolve().parents[1] / 'prompts' / 'case_languages' / 'v1' / f'{language}.json'
    return json.loads(path.read_text(encoding='utf-8'))
