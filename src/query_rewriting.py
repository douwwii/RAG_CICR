"""Préparation d’une requête dense, sans produire de réponse à l’enquête."""
import logging
from contextlib import nullcontext
from pathlib import Path
import re

from pydantic import BaseModel, ConfigDict, Field
from segmentation_schemas import GenerationError
from prompt_languages import prompts_for, validate_language

PROMPT = (Path(__file__).resolve().parents[1] / 'prompts/query_rewriting/v5-multilingual.txt').read_text(encoding='utf-8')
_COMMON_CAPITALS = set('Qui Que Quel Quelle Quels Quelles Où Quand Pourquoi Comment Dans Le La Les Un Une Est Qu Je Il Elle Ce Ces Peut À A Y On Et Bonjour Salut Pouvez Peux Pourriez J L Personne Lieu Date Déclarations Témoignage Raisons Informations Éléments Origine Confirmation Vérification Source Identité'.split())
_COMMON_CAPITALS.update('What Where When Who Which Why How Is Are Was Were Did Does Do Can Could The A An Has Have Qué Cuál Cuáles Quién Quiénes Dónde Cuándo Cómo Por El Los Las Se Puede Está Hay'.split())
_NEGATION = r"\b(?:ne|pas|sans|jamais|aucun|aucune|ni|not|no|never|without|neither|nunca|sin|ningún|ninguna|لا|لم|لن|ليس|بدون)\b|\bn[’']"
_MONTHS = r'\b(?:janvier|février|mars|avril|mai|juin|juillet|août|septembre|octobre|novembre|décembre|january|february|march|april|may|june|july|august|september|october|november|december|enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|octubre|noviembre|diciembre|يناير|فبراير|مارس|أبريل|ابريل|مايو|يونيو|يوليو|أغسطس|سبتمبر|أكتوبر|نوفمبر|ديسمبر)\b'
_MONTH_GROUPS = [
    'janvier january enero يناير', 'février february febrero فبراير',
    'mars march marzo مارس', 'avril april abril أبريل ابريل', 'mai may mayo مايو',
    'juin june junio يونيو', 'juillet july julio يوليو', 'août august agosto أغسطس',
    'septembre september septiembre سبتمبر', 'octobre october octubre أكتوبر',
    'novembre november noviembre نوفمبر', 'décembre december diciembre ديسمبر',
]
_MONTH_NUMBER = {name: index for index, group in enumerate(_MONTH_GROUPS) for name in group.split()}
_TRANSLATED_NEGATION = _NEGATION + r"|\b\w+n[’']t\b"
_UNCERTAINTY = r'\b(?:pense\w*|aurait|pourrait|peut-être|might|may have|may be|could|possibly|perhaps|thinks?|believes?|would have|habría|podría|quizás|tal vez|cree|piensa|ربما|قد|يعتقد|يظن)\b'


class SearchQuery(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    query: str = Field(min_length=1, max_length=800)


def validate_rewrite(question: str, query: str, *, document_language=None) -> None:
    """Garde-fous conservateurs ; ils ne remplacent pas une validation sémantique."""
    validate_language(document_language)
    if not query.strip():
        raise ValueError('Requête vide.')
    if document_language is not None:
        _validate_translation(question, query)
        return
    for pattern in [r'\d+(?:[-/.:]\d+)*', _MONTHS, _NEGATION]:
        if set(re.findall(pattern, question.lower())) != set(re.findall(pattern, query.lower())):
            raise ValueError('Nombre, mois ou négation modifié.')
    # shortcut: les mots capitalisés sont des ancres prudentes, pas une reconnaissance d’entités.
    capitals = lambda text: set(re.findall(r'\b[A-ZÀ-ÖØ-Þ][\w]*(?:-[\w]+)*', text)) - _COMMON_CAPITALS
    if capitals(question) != capitals(query):
        raise ValueError('Nom ou identifiant potentiellement modifié.')
    for marker in ['pense', 'aurait', 'pourrait', 'peut-être', 'might', 'may have', 'possibly', 'habría', 'podría', 'quizás', 'ربما']:
        if marker in question.lower() and marker not in query.lower():
            raise ValueError('Marqueur d’incertitude omis.')
    verification = re.search(r'confirm|vérifi|établi|certain|a-t-il|a-t-elle', question.lower())
    if verification and not query.endswith('?'):
        raise ValueError('Une vérification doit rester une question.')


def _validate_translation(question, query):
    # Les mots traduits ne sont plus comparables littéralement : comparer les
    # mois canoniques et la présence de négation/incertitude, sans prétendre
    # vérifier automatiquement le sens ou reconnaître toutes les entités.
    if set(re.findall(r'\d+(?:[-/.:]\d+)*', question)) != set(re.findall(r'\d+(?:[-/.:]\d+)*', query)):
        raise ValueError('Nombre ou référence numérique modifié.')
    def months(text):
        text = text.lower()
        return {_MONTH_NUMBER[m.group()] for m in re.finditer(_MONTHS, text)
                # « may have/be » exprime l'incertitude, pas une date.
                if not (m.group() == 'may' and re.match(r'\s+(?:have|be)\b', text[m.end():]))}
    if months(question) != months(query):
        raise ValueError('Mois modifié.')
    for pattern in (_TRANSLATED_NEGATION, _UNCERTAINTY):
        if bool(re.search(pattern, question.lower())) != bool(re.search(pattern, query.lower())):
            raise ValueError('Négation ou incertitude modifiée.')
    capitals = lambda text: set(re.findall(r'\b[A-ZÀ-ÖØ-Þ][\w]*(?:-[\w]+)*', text)) - _COMMON_CAPITALS - {
        word for word in re.findall(r'\b[A-ZÀ-ÖØ-Þ][\w]*', text) if word.lower() in _MONTH_NUMBER
    }
    # Le premier mot d'une phrase prend une majuscule dans chaque langue (« Sur » devient « During ») :
    # ce n'est pas un nom modifié. Limite assumée : un nom placé en tête et omis par la traduction passe.
    initial = lambda text: set(re.findall(r'(?:^|[.!?]\s+)[^\w]*([A-ZÀ-ÖØ-Þ][\w]*(?:-[\w]+)*)', text))
    asked, translated = capitals(question), capitals(query)
    if (asked - translated) - initial(question) or (translated - asked) - initial(query):
        raise ValueError('Nom ou identifiant potentiellement modifié.')
    if not query.endswith(('?', '؟')):
        raise ValueError('La traduction doit rester une question explicite.')


def rewrite_question(client, question, embedder, *, validation_lock=None, document_language=None):
    validate_language(document_language)
    prompt = PROMPT if document_language is None else prompts_for(document_language)['query_rewriting']
    try:
        generation = client.generate(prompt, question, SearchQuery.model_json_schema())
        query = SearchQuery.model_validate_json(generation.content).query.strip()
        validate_rewrite(question, query, document_language=document_language)
        # Compter les tokens sans calculer un embedding qui serait jeté.
        with (validation_lock if validation_lock is not None else nullcontext()):
            embedder.validate_query(query)
        return query
    except (GenerationError, ValueError) as exc:
        logging.getLogger(__name__).warning('Reformulation non utilisée (%s) ; question originale conservée.', type(exc).__name__)
        return question
