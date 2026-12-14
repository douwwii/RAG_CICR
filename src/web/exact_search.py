"""Recherche mot pour mot dans les pièces publiées et fusion « sens + mot exact ».

Aucun modèle ni nouvel index : le texte source de chaque artefact est replié caractère pour
caractère (casse, accents, ligatures, guillemets et tirets typographiques, diacritiques et
tatweel arabes, formes de présentation arabes). Le texte replié a exactement la longueur de
la source : toute position trouvée est une position de la source, et chaque extrait renvoyé
en est un sous-texte exact.
"""
from bisect import bisect_left, bisect_right
from collections import OrderedDict
from functools import lru_cache
import json
import math
import re
from threading import Lock
from time import perf_counter
import unicodedata

from qdrant_client import models

from catalog import Catalog
from ollama_client import OllamaClient
from audio_transcription import search_metadata
from ingestion import ocr_unreviewed
from passage_index import passage_id as span_id
from query_rewriting import rewrite_question
from text_extraction import transcript_page_starts
from vector_store import VectorRecord

# Caractère ignoré (diacritique, tatweel, trait d'union conditionnel…) : il garde sa place
# dans le texte replié, et le motif recherché le tolère entre deux lettres.
IGNORED = ''
SINGLE_QUOTES = "'‘’‚‛′‵ʹʻʼʽ`´＇‹›"
DOUBLE_QUOTES = '"“”„‟″‶«»〝〞＂'
DASHES = '-‐‑‒–—―−﹘﹣－'
TATWEEL = 'ـ'
# Lettres barrées sans décomposition Unicode, et ligatures que la casse ne décompose pas.
STROKES = dict(zip('øđłħŧı', 'odlhti'))
LIGATURES = {'æ': 'ae', 'œ': 'oe'}
ARABIC = re.compile(r'[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]')
PROCLITICS = frozenset('وفبلك')
# Entre deux parties d'un terme, un blanc et un tiret se valent, retours à la ligne compris.
SEPARATOR = r'[\s]*[\s\-][\s]*'
TOKEN = re.compile(r'\w+(?:[-./:]\w+)*')
CONTEXT = 160
DEPTH = 100
MAX_TOKENS = 24
# Classement lexical BM25 (réglages usuels) et part du sens dans la combinaison des deux scores
# normalisés, calibrée sur le banc Koblenz (voir wiki/Sources.md).
BM25_K1 = 1.2
BM25_B = 0.75
SEMANTIC_WEIGHT = 0.5


def _mark(char):
    """Signe combinant de l'alphabet latin, grec, cyrillique, hébreu ou arabe."""
    code = ord(char)
    return unicodedata.category(char) == 'Mn' and (
        code < 0x0900 or 0x1AB0 <= code <= 0x1AFF or 0x1DC0 <= code <= 0x1DFF
        or 0x20D0 <= code <= 0x20FF or 0xFE20 <= code <= 0xFE2F)


def fold_char(char):
    """Forme comparée d'un caractère : vide s'il est ignoré, plusieurs lettres pour une ligature."""
    if char in SINGLE_QUOTES:
        return "'"
    if char in DOUBLE_QUOTES:
        return '"'
    if char in DASHES:
        return '-'
    if char == TATWEEL or _mark(char) or unicodedata.category(char) == 'Cf':
        return ''
    if char.isspace():
        return char
    folded = ''.join(c for c in unicodedata.normalize('NFKD', char) if not _mark(c)).casefold()
    folded = ''.join(LIGATURES.get(c, STROKES.get(c, c)) for c in folded)
    if not folded or any(c.isspace() for c in folded):
        return char
    return folded


@lru_cache(maxsize=1)
def _tables():
    """Table de repli à longueur constante, et lettres multiples représentées par un seul caractère."""
    table, expansions = {}, {}
    for code in range(0x10000):
        if 0xD800 <= code <= 0xDFFF:
            continue
        char = chr(code)
        folded = fold_char(char)
        if folded == char:
            continue
        if not folded:
            table[code] = IGNORED
        elif len(folded) == 1:
            table[code] = folded
        else:
            single = char.casefold() if len(char.casefold()) == 1 else char
            single = STROKES.get(single, single)
            if single != char:
                table[code] = single
            if folded.isalnum():
                expansions.setdefault(folded, set()).add(single)
    return table, {key: ''.join(sorted(chars)) for key, chars in expansions.items()}


def fold_text(text):
    """Texte replié de même longueur que la source."""
    return text.translate(_tables()[0])


def fold_query(term):
    """Terme replié, ligatures développées et blancs réduits."""
    return re.sub(r'\s+', ' ', ''.join(map(fold_char, term))).strip()


def _word(char):
    return char.isalnum() or char == '_'


def _piece(piece, expansions, join):
    tokens, index = [], 0
    while index < len(piece):
        best = max((key for key in expansions if piece.startswith(key, index)), key=len, default=None)
        if best and len(best) > 1:
            alternatives = ''.join(re.escape(c) for c in expansions[best])
            tokens.append('(?:' + join.join(map(re.escape, best)) + '|[' + alternatives + '])')
            index += len(best)
        else:
            tokens.append(re.escape(piece[index]))
            index += 1
    return join.join(tokens)


def _pattern(folded, ignored):
    expansions = _tables()[1]
    join = IGNORED + '*' if ignored else ''
    parts = re.split(r'(\s*-\s*|\s+)', folded)
    out = []
    for index, part in enumerate(parts):
        if index % 2 == 0:
            out.append(_piece(part, expansions, join))
        elif parts[index - 1] and parts[index + 1]:
            out.append(SEPARATOR)
        else:
            out.append(r'[\s]*-[\s]*' if '-' in part else r'\s+')
    return ''.join(out)


class Matcher:
    """Occurrences d'un mot ou d'une expression dans un texte replié, sans recherche approchée."""

    def __init__(self, term, *, prefix=False):
        self.term = term
        self.folded = fold_query(term)
        if not self.folded:
            raise ValueError('Le terme recherché est vide.')
        self.prefix = prefix
        self.left = _word(self.folded[0])
        self.right = _word(self.folded[-1]) and not prefix
        self.arabic = bool(ARABIC.match(self.folded[0]))
        self.patterns = {flag: re.compile(_pattern(self.folded, flag)) for flag in (False, True)}

    def _left_ok(self, text, start):
        if not self.left:
            return True
        index = start - 1
        while index >= 0 and text[index] == IGNORED:
            index -= 1
        if index < 0 or not _word(text[index]):
            return True
        if not self.arabic:
            return False
        # Proclitiques arabes accolés (و ف ب ل ك, deux au plus) : le mot reste entier.
        for _ in range(2):
            if text[index] not in PROCLITICS:
                return False
            index -= 1
            while index >= 0 and text[index] == IGNORED:
                index -= 1
            if index < 0 or not _word(text[index]):
                return True
        return False

    def _right_ok(self, text, end):
        if not self.right:
            return True
        while end < len(text) and text[end] == IGNORED:
            end += 1
        return end >= len(text) or not _word(text[end])

    def find(self, folded, ignored=True):
        """Positions (début, fin exclue), sans chevauchement, de gauche à droite."""
        pattern, spans, position, size = self.patterns[ignored], [], 0, len(folded)
        while True:
            match = pattern.search(folded, position)
            if match is None:
                return spans
            start, end = match.span()
            if self._left_ok(folded, start) and self._right_ok(folded, end):
                while end < size and folded[end] == IGNORED:
                    end += 1
                spans.append((start, end))
                position = end
            else:
                position = start + 1


def quoted(question):
    """Expressions entre guillemets droits, typographiques ou chevrons, et reste de la question."""
    normalized = question.translate({ord(c): '"' for c in DOUBLE_QUOTES})
    phrases = [phrase.strip() for phrase in re.findall(r'"([^"]*)"', normalized)]
    return [p for p in phrases if fold_query(p)], re.sub(r'"[^"]*"', ' ', normalized)


def exact_term(question):
    """Terme du mode exact : la saisie entière, guillemets englobants retirés."""
    term = question.strip()
    normalized = term.translate({ord(c): '"' for c in DOUBLE_QUOTES})
    if len(normalized) > 1 and normalized[0] == normalized[-1] == '"' and '"' not in normalized[1:-1]:
        term = term[1:-1].strip()
    return term


class Space:
    """Texte d'une pièce (ou de ses descriptions d'image) et ses passages publiés, triés."""

    def __init__(self, text, passages, kind=None):
        self.text, self.kind = text, kind
        self.folded = fold_text(text)
        self.ignored = IGNORED in self.folded
        self.passages = sorted(passages, key=lambda p: (p['start'], p['end']))
        self.starts = [p['start'] for p in self.passages]
        self._lengths = None

    def lengths(self):
        """Nombre de mots de chaque passage (normalisation BM25), calculé une fois par version du texte."""
        if self._lengths is None:
            self._lengths = [len(TOKEN.findall(self.folded, p['start'], p['end'])) for p in self.passages]
        return self._lengths

    def owner(self, start, end):
        index = bisect_right(self.starts, start) - 1
        if index >= 0 and self.passages[index]['end'] >= end:
            return index
        return None

    def overlapping(self, start, end):
        first = max(0, bisect_right(self.starts, start) - 1)
        last = bisect_left(self.starts, end)
        return [p for p in self.passages[first:last] if p['start'] < end and p['end'] > start]

    def window(self, start, end):
        """Extrait d'une occurrence hors d'un passage unique : sous-texte exact de la source."""
        around = self.overlapping(start, end)
        if around:
            return min(around[0]['start'], start), max(around[-1]['end'], end)
        text = self.text
        left, right = max(0, start - CONTEXT), min(len(text), end + CONTEXT)
        if left:
            cut = re.search(r'\s', text[left:start])
            left = left + cut.end() if cut else start
        if right < len(text):
            cuts = [m.start() for m in re.finditer(r'\s', text[end:right])]
            right = end + cuts[-1] if cuts else end
        while left < start and text[left].isspace():
            left += 1
        while right > end and text[right - 1].isspace():
            right -= 1
        return left, right


class Prepared:
    """Artefact publié prêt pour la recherche exacte ; reconstruit quand le fichier change."""

    def __init__(self, artifact):
        passages = artifact['passages']
        self.pages = artifact.get('pages') or []
        self.ocr = dict(ocr=artifact['ocr']) if artifact.get('ocr') else {}
        self.audio = artifact.get('audio')
        self.page_starts = [p['start'] for p in self.pages]
        self.spaces = [Space(artifact['text'], [p for p in passages if p.get('content_kind') != 'image_description'])]
        images = artifact.get('image_descriptions') or ''
        if images:
            self.spaces.append(Space(images, [p for p in passages if p.get('content_kind') == 'image_description'],
                                     'image_description'))
        self._transcript = None

    def transcript_starts(self):
        if self._transcript is None:
            self._transcript = transcript_page_starts(self.spaces[0].text)
        return self._transcript

    def page_of(self, position):
        index = bisect_right(self.page_starts, position) - 1
        return self.pages[index]['page'] if index >= 0 else None

    def page_range(self, start, end):
        text = self.spaces[0].text
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        pages = [p['page'] for p in self.pages if p['start'] < end and p['end'] > start]
        return (pages[0], pages[-1]) if pages else (None, None)


class ArtifactCache:
    """Artefacts lus une fois par version du fichier (inode, taille, date de modification).

    Les objets renvoyés sont partagés entre les requêtes : lecture seule.
    """

    def __init__(self, budget=256 * 1024 * 1024):
        self.lock = Lock()
        self.entries = OrderedDict()
        self.budget = budget

    def _entry(self, path):
        stat = path.stat()
        key = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
        with self.lock:
            entry = self.entries.get(path)
            if entry is not None and entry['key'] == key:
                self.entries.move_to_end(path)
                return entry
        entry = dict(key=key, size=stat.st_size, artifact=json.loads(path.read_text(encoding='utf-8')), prepared=None)
        with self.lock:
            self.entries[path] = entry
            self.entries.move_to_end(path)
            total = sum(item['size'] for item in self.entries.values())
            while total > self.budget and len(self.entries) > 1:
                total -= self.entries.popitem(last=False)[1]['size']
        return entry

    def load(self, path):
        return self._entry(path)['artifact']

    def prepared(self, path):
        entry = self._entry(path)
        if entry['prepared'] is None:
            entry['prepared'] = Prepared(entry['artifact'])
        return entry['prepared']


# --- Périmètre --------------------------------------------------------------------------

def _scope(service, dossier_id, document_ids):
    available = service.require_dossier(dossier_id)
    if document_ids is not None and not set(document_ids) <= {d.document_id for d in available}:
        raise ValueError('Document absent du dossier sélectionné.')
    documents = {d.document_id: d for d in available if document_ids is None or d.document_id in document_ids}
    jobs = service.jobs.documents(dossier_id)
    ready = {k: j for k, j in jobs.items() if k in documents and j['status'] == 'done'
             and (service.artifact_path / (k + '.json')).exists()}
    legacy = sorted(k for k in documents if k not in jobs)
    return documents, ready, legacy


def _legacy_records(service, dossier_id, document_ids):
    """Champs structurés des anciens dossiers, tels qu'ils sont indexés."""
    collection = service.index_config.fields.collection_name
    if not document_ids or not service.client.collection_exists(collection):
        return []
    scope = models.Filter(must=[
        models.FieldCondition(key='dossier_id', match=models.MatchValue(value=dossier_id)),
        models.FieldCondition(key='document_id', match=models.MatchAny(any=list(document_ids)))])
    records, offset = [], None
    while True:
        points, offset = service.client.scroll(collection, limit=256, scroll_filter=scope, offset=offset,
                                               with_payload=True, with_vectors=False)
        records.extend(VectorRecord.model_validate(p.payload) for p in points)
        if offset is None:
            return sorted(records, key=lambda r: (r.document_id, r.id))


class _Universe:
    """Unités recherchables du périmètre : passages publiés et champs structurés."""

    def __init__(self, service, dossier_id, document_ids):
        self.service, self.dossier_id = service, dossier_id
        self.documents, self.ready, legacy = _scope(service, dossier_id, document_ids)
        self.prepared = {doc: service.artifacts.prepared(service.artifact_path / (doc + '.json'))
                         for doc in sorted(self.ready)}
        self.records = _legacy_records(service, dossier_id, legacy)
        self._persons = None
        # Une entrée par texte recherché : (pièce, espace, champ structuré éventuel).
        self.spaces = [(doc, space, None) for doc, prepared in self.prepared.items() for space in prepared.spaces]
        self.spaces += [(record.document_id, Space(record.value, [dict(start=0, end=len(record.value))]), record)
                        for record in self.records]

    @property
    def persons(self):
        if self._persons is None:
            with Catalog(self.service.catalog_path, read_only=True) as catalog:
                self._persons = {p.person_id: p.display_name for p in catalog.list_persons(self.dossier_id)}
        return self._persons

    def unit_count(self):
        return sum(len(space.passages) for _, space, _ in self.spaces)

    def name(self, document_id, record=None):
        if record is not None:
            return f'{record.field_label} · {self.persons.get(record.person_id, record.person_id)}'
        return self.ready[document_id]['filename']

    def units_with(self, matcher, within=None):
        """Unités contenant au moins une occurrence entière du terme."""
        found = set()
        for index, (_, space, _) in enumerate(self.spaces):
            for start, end in matcher.find(space.folded, space.ignored):
                owner = space.owner(start, end)
                if owner is not None and (within is None or (index, owner) in within):
                    found.add((index, owner))
        return found

    def unit_id(self, unit):
        index, owner = unit
        _, space, record = self.spaces[index]
        return str(record.id) if record is not None else space.passages[owner]['passage_id']

    def hit(self, index, start, end, spans, *, passage=None, score=None):
        """Résultat au format de la recherche sémantique, avec positions et occurrences à surligner."""
        document_id, space, record = self.spaces[index]
        if record is not None:
            hit = self.service._field_candidate(record, score, self.dossier_id, self.persons)
            return dict(hit, start=start, end=end, matches=[list(s) for s in spans], page=None)
        prepared = self.prepared[document_id]
        image = space.kind == 'image_description'
        text = space.text[start:end]
        if passage is not None:
            if passage['text'] != text:
                raise ValueError('Le passage ne correspond plus au texte source.')
            identity = dict(passage_id=passage['passage_id'], parent_id=passage['parent_id'], title=passage['title'],
                            page_start=passage['page_start'], page_end=passage['page_end'])
        else:
            around = space.overlapping(start, end)
            first, last = (around[0]['page_start'], around[-1]['page_end']) if image and around else \
                (None, None) if image else prepared.page_range(start, end)
            identity = dict(passage_id=span_id(document_id, start, end, image_description=image),
                            title=around[0]['title'] if around else 'Extrait du document',
                            page_start=first, page_end=last)
            identity['parent_id'] = identity['passage_id']
        hit = dict(passage_id=identity['passage_id'], parent_id=identity['parent_id'], document_id=document_id,
                   dossier_id=self.dossier_id, title=identity['title'], text=text, score=score,
                   page_start=identity['page_start'], page_end=identity['page_end'],
                   name=self.name(document_id), kind=self.documents[document_id].source_kind)
        page = None
        if image:
            hit['content_kind'] = 'image_description'
            page = hit['page_start']
        elif self.pages_known(document_id):
            page = prepared.page_of(spans[0][0]) if spans else hit['page_start']
        if ocr_unreviewed(prepared.ocr, hit['page_start'], hit['page_end']):
            hit['ocr_unreviewed'] = True
        hit.update(search_metadata(prepared.audio, spans[0][0] if spans else start))
        if hit['kind'] == 'text' and self.service.original_pdf(document_id).is_file() and not image:
            starts = prepared.transcript_starts()
            last = bisect_right(starts, end - 1)
            if last:
                hit.update(has_original_pdf=True, page_start=max(1, bisect_right(starts, start)), page_end=last)
                page = max(1, bisect_right(starts, spans[0][0])) if spans else hit['page_start']
        return dict(hit, start=start, end=end, matches=[list(s) for s in spans], page=page)

    def pages_known(self, document_id):
        return bool(self.prepared[document_id].pages)


# --- Mode « Mot exact » ------------------------------------------------------------------

def exact_search(service, dossier_id, question, *, limit=20, offset=0, prefix=False, document_ids=None):
    """Toutes les occurrences d'un terme ; seuls les passages de la page demandée sont restitués."""
    started = perf_counter()
    if not 1 <= limit <= 100 or offset < 0:
        raise ValueError('Entre 1 et 100 résultats par page sont requis.')
    term = exact_term(question)
    matcher = Matcher(term, prefix=prefix)
    universe = _Universe(service, dossier_id, document_ids)
    documents = {}
    for index, (document_id, space, record) in enumerate(universe.spaces):
        groups = []
        for start, end in matcher.find(space.folded, space.ignored):
            owner = space.owner(start, end)
            if owner is not None:
                key = ('passage', owner)
                if groups and groups[-1][0] == key:
                    groups[-1][1].append((start, end))
                    continue
            elif groups and groups[-1][0][0] == 'window' and groups[-1][0][1] <= start and end <= groups[-1][0][2]:
                groups[-1][1].append((start, end))
                continue
            else:
                key = ('window', *space.window(start, end))
            groups.append((key, [(start, end)]))
        if groups:
            entry = documents.setdefault(document_id, dict(document_id=document_id, count=0, units=[],
                                                           name=universe.name(document_id, record)))
            entry['count'] += sum(len(spans) for _, spans in groups)
            entry['units'].extend((index, key, spans) for key, spans in groups)
    ordered = sorted(documents.values(), key=lambda d: (-d['count'], d['name'], d['document_id']))
    units = [unit for entry in ordered for unit in entry['units']]
    hits = []
    for index, key, spans in units[offset:offset + limit]:
        space = universe.spaces[index][1]
        if key[0] == 'passage':
            passage = space.passages[key[1]]
            if universe.spaces[index][2] is not None:
                hits.append(universe.hit(index, 0, len(space.text), spans))
            else:
                hits.append(universe.hit(index, passage['start'], passage['end'], spans, passage=passage))
        else:
            hits.append(universe.hit(index, key[1], key[2], spans))
    total_units = len(units)
    following = offset + limit if offset + limit < total_units else None
    return dict(
        results=hits, assessment=None,
        reranking=dict(status='skipped', candidate_count=len(hits), calls=0, duration_seconds=0.0,
                       warning=None, cached=False),
        retrieval=dict(mode='exact', document_ids=document_ids, diversify=False),
        exact=dict(term=term, normalized=matcher.folded, prefix=prefix,
                   total=sum(d['count'] for d in ordered), passage_total=total_units,
                   offset=offset, limit=limit, next_offset=following,
                   documents=[dict(document_id=d['document_id'], name=d['name'], count=d['count'],
                                   passages=len(d['units'])) for d in ordered],
                   duration_seconds=round(perf_counter() - started, 3)))


# --- Mode « Sens + mot exact » -----------------------------------------------------------

def _lexical(universe, texts, required, within):
    """Score BM25 de chaque unité pour les mots de la question, sans seuil ni liste de mots vides.

    Chaque mot pèse selon sa rareté dans le périmètre (idf) : un mot courant pèse peu sans disparaître.
    Sa fréquence dans le passage sature (k1) et se rapporte à la longueur du passage (b) : un passage
    qui réunit plusieurs mots de la question passe devant celui qui répète un seul mot rare.
    """
    total = universe.unit_count()
    # Les termes obligatoires figurent dans toutes les unités retenues : ils ne départagent rien.
    excluded = {m.folded for m in required} | {token for m in required for token in TOKEN.findall(m.folded)}
    tokens = []
    for text in texts:
        for token in TOKEN.findall(fold_query(text)):
            if len(token) > 1 and token not in excluded and token not in tokens:
                tokens.append(token)
    lengths = {(index, owner): length for index, (_, space, _) in enumerate(universe.spaces)
               for owner, length in enumerate(space.lengths())}
    average = max(1.0, sum(lengths.values()) / max(1, len(lengths)))
    terms, scores = [], {}
    for token in tokens[:MAX_TOKENS]:
        matcher = Matcher(token)
        counts = {}
        for index, (_, space, _) in enumerate(universe.spaces):
            for start, end in matcher.find(space.folded, space.ignored):
                owner = space.owner(start, end)
                if owner is not None:
                    counts[(index, owner)] = counts.get((index, owner), 0) + 1
        if not counts:
            continue
        frequency = len(counts)
        weight = math.log(1 + (total - frequency + .5) / (frequency + .5))
        terms.append(dict(term=token, matcher=matcher, frequency=frequency, weight=weight))
        for unit, count in counts.items():
            if within is None or unit in within:
                damping = BM25_K1 * (1 - BM25_B + BM25_B * lengths[unit] / average)
                scores[unit] = scores.get(unit, 0.0) + weight * count * (BM25_K1 + 1) / (count + damping)
    terms.sort(key=lambda t: (-t['weight'], t['term']))
    return terms, scores


def _dense(service, embedder, vector, universe, units, limit):
    """Similarité cosinus des unités désignées, vérifiée contre la source comme en recherche sémantique."""
    passages, fields = [], []
    for unit in units:
        (fields if universe.spaces[unit[0]][2] is not None else passages).append(universe.unit_id(unit))
    hits = []
    if passages:
        published = sorted(universe.ready)
        for passage, score in service.passages.search(vector, embedder, universe.dossier_id, published,
                                                      min(limit, len(passages)), passage_ids=passages):
            hits.append(service._pdf_candidate(passage, score, universe.dossier_id, universe.documents,
                                               universe.ready))
    collection = service.index_config.fields.collection_name
    if fields and service.client.collection_exists(collection):
        service.legacy.check_compatibility(embedder.profile, service.index_config.text_builder_version)
        points = service.client.query_points(
            collection, query=vector.tolist(), limit=min(limit, len(fields)), with_payload=True,
            query_filter=models.Filter(must=[
                models.FieldCondition(key='dossier_id', match=models.MatchValue(value=universe.dossier_id)),
                models.HasIdCondition(has_id=[int(i) for i in fields])])).points
        for point in points:
            record = VectorRecord.model_validate(point.payload)
            if record.dossier_id != universe.dossier_id or record.document_id not in universe.documents:
                raise ValueError('Résultat hors dossier ou identifiant incohérent.')
            hits.append(service._field_candidate(record, point.score, universe.dossier_id, universe.persons))
    return sorted(hits, key=lambda h: h['score'], reverse=True)[:limit]


def fused_candidates(service, dossier_id, question, candidate_k=30, *, document_ids=None, diversify=False,
                     rewrite=True):
    """Candidats sémantiques et lexicaux (BM25), classés par la moyenne pondérée de leurs scores normalisés.

    Une fusion par rangs (RRF) fait reculer le premier passage du sens dès que d'autres passages figurent
    dans les deux listes, ce qui arrive presque toujours puisque les mots courants de la question touchent
    la plupart des passages. Les scores gardent l'écart réel entre passages : cosinus ramené à [0, 1] sur
    le canal sémantique, BM25 rapporté au meilleur passage.
    """
    if not 1 <= candidate_k <= 100:
        raise ValueError('Entre 1 et 100 candidats sont requis.')
    required_terms, rest = quoted(question)
    required = [Matcher(term) for term in required_terms]
    info = dict(query=question, required=required_terms, terms=[], semantic_count=0, exact_count=0,
                fusion=dict(method='weighted_scores', semantic_weight=SEMANTIC_WEIGHT, lexical='bm25',
                            k1=BM25_K1, b=BM25_B, depth=DEPTH))
    universe = _Universe(service, dossier_id, document_ids)
    if document_ids == [] or not universe.spaces:
        return [], info
    with service.lock:
        embedder = service.encoder()
    query = question
    if rewrite:
        client = service.llm
        if isinstance(client, OllamaClient):
            client = OllamaClient(client.config.model_copy(update={'num_predict': 512, 'timeout_seconds': 45.0}))
        query = rewrite_question(client, question, embedder, validation_lock=service.lock,
                                 document_language=service.jobs.language(dossier_id))
    info['query'] = query
    within = None
    for matcher in required:
        within = universe.units_with(matcher, within)
        if not within:
            return [], info
    # Avec une langue de dossier, la reformulation est la question dans cette langue : un mot de la question
    # d'origine qu'elle a traduit n'appartient pas à la langue du dossier, et sa rareté n'y signifie rien.
    # Les noms et nombres de la question d'origine y restent (contrôle de la reformulation) ; sans
    # reformulation acceptée, la question d'origine sert seule.
    translated = query != question and service.jobs.language(dossier_id) is not None
    terms, scores = _lexical(universe, [query] if translated else [rest, query], required, within)
    info['terms'] = [dict(term=t['term'], passages=t['frequency'], weight=round(t['weight'], 3)) for t in terms]
    exact_units = sorted(scores, key=lambda u: (-scores[u], u))[:DEPTH]
    with service.lock:
        vector = embedder.embed_query(query)
        if within is not None:
            semantic = _dense(service, embedder, vector, universe, sorted(within), DEPTH)
        else:
            semantic = service.retrieve_candidates(dossier_id, query, DEPTH, document_ids=document_ids,
                                                   diversify=diversify, rewrite=False)
        known = {hit['passage_id'] for hit in semantic}
        missing = [u for u in exact_units if universe.unit_id(u) not in known]
        extra = {hit['passage_id']: hit for hit in _dense(service, embedder, vector, universe, missing, len(missing))} \
            if missing else {}
    pool = {hit['passage_id']: hit for hit in semantic}
    pool.update(extra)
    semantic_ids = {hit['passage_id'] for hit in semantic}
    lexical, unit_of = {}, {}
    best = scores[exact_units[0]] if exact_units else 1.0
    for unit in exact_units:
        identifier = universe.unit_id(unit)
        unit_of[identifier] = unit
        if identifier in pool:
            lexical[identifier] = scores[unit] / best
    # Cosinus ramené à [0, 1] sur le canal sémantique ; un passage venu du seul canal lexical peut
    # tomber sous 0, puisque son cosinus est inférieur à celui du dernier passage sémantique.
    cosines = [hit['score'] for hit in semantic] or [hit['score'] for hit in pool.values()]
    low = min(cosines, default=0.0)
    span = (max(cosines, default=1.0) - low) or 1.0

    def fused(identifier):
        cosine = pool[identifier]['score']
        value = SEMANTIC_WEIGHT * (cosine - low) / span + (1 - SEMANTIC_WEIGHT) * lexical.get(identifier, 0.0)
        return -value, -cosine

    chosen = sorted(pool, key=fused)[:candidate_k]
    info.update(semantic_count=len(semantic), exact_count=len(lexical))
    # Surlignage : mots que l'idf de Robertson-Spärck Jones juge informatifs (moins d'un passage sur deux).
    total = universe.unit_count()
    matchers = required + [t['matcher'] for t in terms if 2 * t['frequency'] < total]
    results = []
    for identifier in chosen:
        hit = dict(pool[identifier], channels=[name for name, present in (('semantic', identifier in semantic_ids),
                                                                           ('exact', identifier in lexical)) if present])
        unit = unit_of.get(identifier) or _locate(universe, hit)
        if unit is not None:
            document_id, space, record = universe.spaces[unit[0]]
            start, end = (0, len(space.text)) if record is not None else \
                (space.passages[unit[1]]['start'], space.passages[unit[1]]['end'])
            spans = sorted(span for m in matchers for span in m.find(space.folded[start:end], space.ignored))
            hit.update(start=start, end=end, matches=[[start + s, start + e] for s, e in _disjoint(spans)])
            if hit['matches'] and document_id in universe.prepared:
                hit.update(search_metadata(universe.prepared[document_id].audio, hit['matches'][0][0]))
        results.append(hit)
    return results, info


def _locate(universe, hit):
    for index, (document_id, space, record) in enumerate(universe.spaces):
        if document_id != hit['document_id'] or (space.kind == 'image_description') != \
                (hit.get('content_kind') == 'image_description'):
            continue
        if record is not None:
            if str(record.id) == hit['passage_id']:
                return index, 0
            continue
        for owner, passage in enumerate(space.passages):
            if passage['passage_id'] == hit['passage_id']:
                return index, owner
    return None


def _disjoint(spans):
    kept = []
    for start, end in spans:
        if not kept or start >= kept[-1][1]:
            kept.append((start, end))
    return kept
