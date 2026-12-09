"""Découpage par points de coupe : Qwen choisit où couper, sans recopier le texte.

Le texte est partagé en unités numérotées (phrases, à défaut lignes). Qwen rend le numéro de
la première unité de chaque passage et un titre. Les passages sont pris dans la source entre
deux coupes : ils la couvrent entièrement par construction et ne peuvent pas la déformer.
"""
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from coherent_segmentation import attach_short_headings
from segmentation_schemas import Passage
from segmentation_validation import SegmentationValidationError

# Fin de phrase suivie de blancs, ou ligne vide. Les blancs restent avec l'unité qui précède.
UNIT_END = re.compile(r'(?:[.!?。！？؟…]["”»’)\]]*\s+|\n\s*\n)')
# Sous cette taille, une unité est rattachée à la suivante (« Mr. », « 1. », « a.m. »).
MIN_UNIT = 20
# Au-delà, une unité sans fin de phrase (tableau, liste) est recoupée aux retours à la ligne.
MAX_UNIT = 600


class Cut(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    start: int = Field(ge=1, strict=True)
    title: str = Field(min_length=1, max_length=300)


class Cuts(BaseModel):
    model_config = ConfigDict(extra='forbid')
    passages: list[Cut] = Field(min_length=1)


def _lines(text, start, end):
    """Recouper une unité trop longue aux retours à la ligne, par paquets d'au plus MAX_UNIT."""
    cuts, last = [], start
    for match in re.finditer(r'\n+', text[start:end]):
        at = start + match.end()
        if at - last >= MAX_UNIT // 2 and at < end:
            cuts.append(at)
            last = at
    return [*cuts, end]


def units(text):
    """Positions (début, fin) des unités : elles se suivent et couvrent tout le texte."""
    ends = []
    for match in UNIT_END.finditer(text):
        at = match.end()
        # Une minuscule après le point signale une abréviation, pas une fin de phrase.
        if at < len(text) and not text[at].islower():
            ends.append(at)
    if not ends or ends[-1] != len(text):
        ends.append(len(text))
    bounds, start = [], 0
    for end in ends:
        if end - start < MIN_UNIT and end != len(text):
            continue
        for stop in (_lines(text, start, end) if end - start > MAX_UNIT else [end]):
            bounds.append((start, stop))
            start = stop
    if len(bounds) > 1 and bounds[-1][1] - bounds[-1][0] < MIN_UNIT:
        bounds[-2:] = [(bounds[-2][0], bounds[-1][1])]
    return bounds


def numbered(text, bounds):
    """Texte montré au modèle : une unité par ligne, précédée de son numéro."""
    return '\n'.join(f'[{number}] {" ".join(text[a:b].split())}' for number, (a, b) in enumerate(bounds, 1))


def cuts_schema(count):
    schema = Cuts.model_json_schema()
    schema['$defs']['Cut']['properties']['start'] = {'type': 'integer', 'enum': list(range(1, count + 1))}
    return schema


def cut_passages(text, bounds, response):
    """Passages exacts de la source d'après les numéros d'unité rendus par le modèle."""
    try:
        proposal = Cuts.model_validate_json(response)
    except ValidationError as exc:
        issue = exc.errors(include_input=False, include_url=False, include_context=False)[0]
        location = '.'.join(map(str, issue['loc'])) or 'réponse'
        raise SegmentationValidationError('structure', f'{location} — {issue["msg"]}') from exc
    titles = {}
    for cut in proposal.passages:
        if cut.start > len(bounds):
            raise SegmentationValidationError('structure', f'Unité {cut.start} inconnue ({len(bounds)} unités).')
        titles.setdefault(cut.start, cut.title)
    starts = sorted(titles)
    # Tout le texte est couvert : ce qui précède la première coupe rejoint le premier passage.
    first = titles.pop(starts[0])
    starts[0] = 1
    titles[1] = first
    edges = [bounds[number - 1][0] for number in starts] + [len(text)]
    items = [dict(title=titles[number], text=text[a:b], start=a, end=b)
             for number, a, b in zip(starts, edges, edges[1:])]
    return [Passage(**item) for item in attach_short_headings(text, items)]
