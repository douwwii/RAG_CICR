"""Découpage thématique avec validation exacte et repli explicite."""
from hashlib import sha256
import json
from time import monotonic
from typing import Protocol

from schemas import DocumentMetadata
from segmentation_schemas import (
    Generation, GenerationError, Passage, SegmentationAttempt, SegmentationProposal, SegmentationRun,
    SegmentedDocument,
)
from segmentation_validation import SegmentationValidationError, validate_segmentation, validate_source_alignment


class SegmentationClient(Protocol):
    def generate(self, system_prompt: str, text: str, schema: dict) -> Generation: ...


# Qwen recopie le texte dans des chaînes JSON sans échapper le guillemet droit, qui ferme
# alors la chaîne. Il reçoit des équivalents de même longueur ; les passages sont restitués
# par position depuis la source exacte.
JSON_SAFE = str.maketrans({'"': '\uff02', '\\': '\uff3c'})
JSON_RESTORE = str.maketrans({'\uff02': '"', '\uff3c': '\\'})


def _masked_proposal(content: str) -> str:
    """Rendre comparable au texte montré une recopie qui aurait rétabli les caractères échappés."""
    try:
        data = json.loads(content)
        for item in data['passages']:
            item['text'] = item['text'].translate(JSON_SAFE)
    except (ValueError, TypeError, KeyError, AttributeError):
        return content  # Le validateur signale la structure invalide.
    return json.dumps(data)


TRANSPORT = {'connection', 'timeout', 'http', 'protocol'}


def cut_attempt(text: str, client: SegmentationClient, cut_prompt: str):
    """Un essai de découpage par points de coupe : passages exacts ou None, et l'essai à journaliser."""
    from cut_segmentation import cut_passages, cuts_schema, numbered, units
    bounds = units(text)
    started = monotonic()
    try:
        generation = client.generate(cut_prompt, numbered(text.translate(JSON_SAFE), bounds), cuts_schema(len(bounds)))
    except GenerationError as exc:
        return None, SegmentationAttempt(elapsed_seconds=monotonic() - started, generation=exc.generation,
                                         error=exc.kind, detail=str(exc), method='cuts')
    elapsed = monotonic() - started
    try:
        passages = [Passage(title=p.title.translate(JSON_RESTORE), text=p.text, start=p.start, end=p.end)
                    for p in cut_passages(text, bounds, generation.content)]
    except SegmentationValidationError as exc:
        return None, SegmentationAttempt(elapsed_seconds=elapsed, generation=generation, error=exc.kind,
                                         detail=str(exc), method='cuts')
    return passages, SegmentationAttempt(elapsed_seconds=elapsed, generation=generation, method='cuts')


def rescue_with_cuts(run: SegmentationRun, text: str, client: SegmentationClient, cut_prompt: str | None) -> SegmentationRun:
    """Redemander seulement les points de coupe quand la recopie a été refusée ou tronquée.

    Une panne de transport n'est pas rattrapée ici : l'import échoue et reprendra.
    """
    if not cut_prompt or run.document.status != 'fallback' or any(a.error in TRANSPORT for a in run.attempts):
        return run
    passages, attempt = cut_attempt(text, client, cut_prompt)
    attempts = [*run.attempts, attempt]
    if passages is None:
        return run.model_copy(update={'attempts': attempts})
    document = SegmentedDocument(source=run.document.source, status='validated', passages=passages)
    return run.model_copy(update={'document': document, 'attempts': attempts})


def segment_document(
    text: str,
    source: DocumentMetadata,
    client: SegmentationClient,
    *,
    prompt: str,
    prompt_version: str,
    retry_invalid: bool = True,
    restore_separators: bool = False,
    coherent: bool = False,
    retry_prompt: str | None = None,
    cut_prompt: str | None = None,
    method: str = 'copy',
) -> SegmentationRun:
    """Découper un texte. `method='copy'` : Qwen recopie le texte, avec les points de coupe en secours
    si `cut_prompt` est fourni. `method='cuts'` : points de coupe d'emblée, sans recopie."""
    if not text or not prompt.strip() or not prompt_version.strip():
        raise ValueError('Le texte, le prompt et sa version sont requis.')
    if method not in ('copy', 'cuts') or (method == 'cuts' and not cut_prompt):
        raise ValueError('Méthode de découpage inconnue ou consigne de coupe absente.')
    source_digest = sha256(text.encode('utf-8')).hexdigest()
    prompt_digest = sha256((cut_prompt if method == 'cuts' else prompt).encode('utf-8')).hexdigest()
    schema = SegmentationProposal.model_json_schema()
    attempts = []
    passages = None
    system_prompt = prompt
    shown = text.translate(JSON_SAFE)
    for _ in range(2 if retry_invalid else 1):
        if method == 'cuts':
            passages, attempt = cut_attempt(text, client, cut_prompt)
            attempts.append(attempt)
            if passages is not None or attempt.error != 'structure':
                break
            continue
        started = monotonic()
        try:
            generation = client.generate(system_prompt, shown, schema)
        except GenerationError as exc:
            attempts.append(SegmentationAttempt(
                elapsed_seconds=monotonic() - started, generation=exc.generation,
                error=exc.kind, detail=str(exc),
            ))
            break
        elapsed = monotonic() - started
        try:
            if coherent:
                from coherent_segmentation import validate_coherent_segmentation
                validator = validate_coherent_segmentation
            else:
                validator = validate_source_alignment if restore_separators else validate_segmentation
            passages = [Passage(title=p.title.translate(JSON_RESTORE), text=text[p.start:p.end],
                                start=p.start, end=p.end)
                        for p in validator(shown, _masked_proposal(generation.content))]
        except SegmentationValidationError as exc:
            attempts.append(SegmentationAttempt(
                elapsed_seconds=elapsed, generation=generation,
                error=exc.kind, detail=str(exc), offset=exc.offset,
            ))
            if retry_prompt:
                system_prompt = f'{prompt}\n\n{retry_prompt.format(kind=exc.kind)}'
            else:
                system_prompt = (
                    f'{prompt}\n\nLa proposition précédente a échoué au contrôle {exc.kind}. {exc} '
                    'Repars du document complet et recopie tous les caractères, séparateurs compris.'
                )
        else:
            attempts.append(SegmentationAttempt(elapsed_seconds=elapsed, generation=generation))
            break

    status = 'validated' if passages is not None else 'fallback'
    document = SegmentedDocument(
        source=source, status=status,
        passages=passages if passages is not None else [
            Passage(title='Document intégral', text=text, start=0, end=len(text)),
        ],
    )
    run = SegmentationRun(
        document=document, prompt_version=prompt_version, prompt_sha256=prompt_digest,
        source_sha256=source_digest, attempts=attempts,
    )
    return rescue_with_cuts(run, text, client, cut_prompt) if method == 'copy' else run
