"""Découpage thématique : ancrer les propositions, conserver toute la source."""
import json
import re

from difflib import SequenceMatcher

from segmentation_schemas import SegmentationProposal
from segmentation_validation import SegmentationValidationError, validate_segmentation

# Têtes de passage cherchées dans la source quand la recopie n'est pas exacte.
HEADS = (48, 24, 12)
# Part maximale de la recopie introuvable dans la source (coquille, note déplacée, mot ajouté).
MAX_COPY_DRIFT = 0.05


def exact_starts(compact, texts):
    starts, cursor, gaps = [], 0, 0
    for text in texts:
        at = compact.find(text, cursor)
        if at < 0:
            return None
        gaps += at - cursor
        starts.append(at)
        cursor = at + len(text)
    return starts, gaps + len(compact) - cursor


def tolerant_starts(compact, texts):
    """Réancrer chaque passage par sa tête, au plus près de la position attendue."""
    starts, cursor, expected = [], 0, 0
    for text in texts:
        for size in HEADS:
            head = text[:size]
            hits, at = [], compact.find(head, cursor)
            while at >= 0:
                hits.append(at)
                at = compact.find(head, at + 1)
            if hits:
                break
        else:
            raise ValueError('Texte modifié ou ordre incohérent.')
        at = min(hits, key=lambda hit: abs(hit - expected))
        starts.append(at)
        cursor, expected = at + len(head), at + len(text)
    # Les frontières viennent toujours de la source ; la recopie doit seulement lui rester fidèle.
    ends = [*starts[1:], len(compact)]
    matched = sum(block.size for text, a, b in zip(texts, starts, ends, strict=True)
                  for block in SequenceMatcher(None, compact[a:b], text, autojunk=False).get_matching_blocks())
    if sum(map(len, texts)) - matched > MAX_COPY_DRIFT * sum(map(len, texts)):
        raise ValueError('Recopie trop éloignée de la source.')
    return starts, len(compact) - matched


def aligned_starts(compact, texts):
    """Dernier recours : aligner toute la recopie sur la source et y reporter les frontières.

    Couvre un en-tête de page que le modèle déplace en tête de passage : la tête du passage
    n'existe alors pas à cet endroit de la source.
    """
    copy = ''.join(texts)
    blocks = [b for b in SequenceMatcher(None, compact, copy, autojunk=False).get_matching_blocks() if b.size]
    matched = sum(b.size for b in blocks)
    if len(copy) - matched > MAX_COPY_DRIFT * len(copy):
        raise ValueError('Recopie trop éloignée de la source.')
    starts, offset = [], 0
    for text in texts:
        # Premier bloc commun qui couvre le début du passage dans la recopie, ou qui le suit.
        block = next((b for b in blocks if b.b + b.size > offset), None)
        if block is None:
            raise ValueError('Texte modifié ou ordre incohérent.')
        starts.append(block.a + max(0, offset - block.b))
        offset += len(text)
    if any(right <= left for left, right in zip([0, *starts[1:]], starts[1:])):
        raise ValueError('Texte modifié ou ordre incohérent.')
    return starts, len(compact) - matched


def anchored_starts(compact, texts):
    exact = exact_starts(compact, texts)
    if exact:
        return exact
    try:
        return tolerant_starts(compact, texts)
    except ValueError:
        return aligned_starts(compact, texts)


def attach_short_headings(source, items):
    """Rattacher au passage suivant un intertitre court isolé (même règle que dans le benchmark)."""
    result, pending = [], None
    for p in items:
        if pending:
            p = dict(p, start=pending['start'], text=source[pending['start']:p['end']])
            pending = None
        if len(p['text'].strip()) < 120 and not re.search(r'[.!?][\s]*$', p['text']):
            pending = p
        else:
            result.append(p)
    if pending:
        if result:
            result[-1] = dict(result[-1], end=pending['end'], text=source[result[-1]['start']:pending['end']])
        else:
            result.append(pending)
    return result


def recover_boundaries(source, response):
    proposal = SegmentationProposal.model_validate_json(response)
    positions = [i for i, char in enumerate(source) if not char.isspace()]
    compact = ''.join(source[i] for i in positions)
    texts = [''.join(p.text.split()) for p in proposal.passages]
    if not all(texts):
        raise ValueError('Proposition vide.')
    anchored, omitted = anchored_starts(compact, texts)
    starts = [positions[at] for at in anchored]
    bounds = [0, *starts[1:], len(source)]
    items = [dict(title=p.title, text=source[a:b], start=a, end=b)
             for p, a, b in zip(proposal.passages, bounds[:-1], bounds[1:], strict=True)]
    result = attach_short_headings(source, items)
    if ''.join(p['text'] for p in result) != source:
        raise ValueError('Couverture source incomplète.')
    return result, omitted


def validate_coherent_segmentation(source, response):
    try:
        passages, _ = recover_boundaries(source, response)
    except ValueError as exc:
        raise SegmentationValidationError('fidelity', 'Les propositions ne peuvent pas être ancrées à la source.') from exc
    return validate_segmentation(source, json.dumps({'passages': [dict(title=p['title'], text=p['text']) for p in passages]}))
