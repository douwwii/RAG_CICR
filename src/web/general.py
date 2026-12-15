"""Mode Général : instantanés de sources publiées et travail LLM hors requête GET."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import logging
from datetime import datetime, timezone
from threading import RLock, Event, BoundedSemaphore
import time
from urllib.request import urlopen

from ollama_client import OllamaClient
from qwen_priority import Background
from prompt_languages import output_rule
from segmentation_schemas import GenerationError
from summaries import (PROMPT, QUESTION_PROMPT, SummaryStore, answer_question, build_node, fingerprint,
                       summary_items, build_themes, THEME_PROMPT, ANSWER_SUBJECT)

# Questions générales : passages trouvés par la recherche du mode Recherche, puis synthèse.
QUESTION_CANDIDATES = 20
PASSAGE_BUDGET = 24000
SYNTHESIS_BUDGET = 6000
# Attente totale d'une question (reformulation comprise) quand Qwen traite déjà une autre demande.
QUESTION_DEADLINE_SECONDS = 150.0
MIN_GENERATION_SECONDS = 60.0
# Sonde avant une question : un serveur injoignable se voit tout de suite, sans attendre ce délai.
PROBE_SECONDS = 3

QWEN_BUSY = 'Qwen est occupé par une autre tâche et n’a pas répondu à temps. Réessayez dans quelques instants.'
QUESTION_BUSY = 'Qwen traite déjà une autre question générale. Réessayez dans quelques instants.'
QWEN_UNREACHABLE = 'Qwen ne répond pas. Réessayez plus tard ou vérifiez la connexion au serveur distant.'
ANSWER_UNUSABLE = 'La réponse de Qwen est inexploitable. Réessayez ou utilisez la recherche.'
SUMMARY_MISSING = 'Préparez la synthèse du dossier avant de poser une question générale.'
DOSSIER_CHANGED = 'Le dossier a changé pendant la réponse. Reposez la question.'


class GeneralQuestionError(ValueError):
    """Échec d'une question générale, avec un message destiné à l'utilisateur."""

    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


def qwen_reachable(client):
    """Ollama répond-il ? La liste des modèles reste servie pendant une génération : occupé n'est pas injoignable."""
    if not isinstance(client, OllamaClient):
        return True
    try:
        with urlopen(client.config.base_url.rstrip('/') + '/api/tags', timeout=PROBE_SECONDS) as response:
            return response.status == 200
    except Exception:
        return False


class GeneralService:
    def __init__(self, service):
        self.service = service
        self.store = SummaryStore(service.data_path / 'summaries.sqlite')
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='summaries')
        self.lock = RLock()
        self.states = {}
        self.answers = {}
        self.cancelled = {}
        self.snapshots = {}
        self.question_gate = BoundedSemaphore(1)

    def client(self, *, background=False, timeout=None, num_predict=1800):
        client = self.service.llm
        if isinstance(client, OllamaClient):
            timeout = timeout or (90.0 if background else 30.0)
            return OllamaClient(client.config.model_copy(update={'timeout_seconds': timeout, 'num_predict': num_predict}))
        return client

    def snapshot(self, dossier):
        s = self.service
        with s.lock:
            s.require_dossier(dossier)
            docs = s.documents(dossier)
            language = s.jobs.language(dossier)
            profile = (s.llm.config.model_dump(mode='json') if isinstance(s.llm, OllamaClient)
                       else type(s.llm).__name__)
            signature = fingerprint([PROMPT, dossier, language, profile, str(s.artifact_path), [
                [doc, [(s.artifact_path / (doc['document_id']+'.json')).stat().st_mtime_ns,
                       (s.artifact_path / (doc['document_id']+'.json')).stat().st_ctime_ns,
                       (s.artifact_path / (doc['document_id']+'.json')).stat().st_size]
                 if (s.artifact_path / (doc['document_id']+'.json')).exists() else None] for doc in docs]])
            cached = self.snapshots.get(dossier)
            if cached and cached[0] == signature:
                return cached[1]
            sources, documents, excluded = {}, [], []
            passage_refs, passage_sources = {}, {}
            for doc in docs:
                path = s.artifact_path / (doc['document_id'] + '.json')
                if doc['status'] != 'done' or not path.exists():
                    excluded.append(doc['document_id'])
                    continue
                artifact = json.loads(path.read_text(encoding='utf-8'))
                text = artifact['text']
                source_digest = fingerprint(text)
                sections = []
                segmentation = artifact['segmentation']
                for parent in segmentation['document']['passages'] if segmentation else ():
                    start, end = parent['start'], parent['end']
                    if text[start:end] != parent['text']:
                        raise ValueError('La section ne correspond plus à la source.')
                    items = []
                    for left in range(start, end, 4500):
                        right = min(end, left+4500)
                        ref = fingerprint([dossier, doc['document_id'], source_digest, left, right])
                        pages = [p['page'] for p in artifact['pages'] if p['start'] < right and p['end'] > left]
                        sources[ref] = dict(document_id=doc['document_id'], name=doc['name'],
                                            start=left, end=right, text=text[left:right],
                                            page=min(pages, default=None))
                        items.append(dict(text=text[left:right], source_ids=[ref]))
                    if items:
                        sections.append(dict(title=parent['title'], items=items))
                if artifact['extraction_kind'] == 'text':
                    groups = []
                    for offset in range(0, len(sections), 4):
                        neighbors = sections[offset:offset + 4]
                        items = [item for section in neighbors for item in section['items']]
                        groups.append(dict(title=neighbors[0]['title'], items=items))
                    sections = groups
                image_text = artifact.get('image_descriptions', '')
                image_digest = fingerprint(image_text) if image_text else None
                for passage in artifact['passages'] if image_text else ():
                    if passage.get('content_kind') != 'image_description':
                        continue
                    start, end = passage['start'], passage['end']
                    description = image_text[start:end]
                    if description != passage['text']:
                        raise ValueError('La description d’image ne correspond plus à la source.')
                    ref = fingerprint([dossier, doc['document_id'], 'image_description', image_digest, start, end])
                    sources[ref] = dict(document_id=doc['document_id'], name=doc['name'], text=description,
                                        page=passage['page_start'], start=start, end=end,
                                        content_kind='image_description')
                    sections.append(dict(title=passage['title'], items=[
                        dict(text=f"{passage['title']}\n{description}", source_ids=[ref])
                    ]))
                # Passages indexés pour la recherche : sources de l'instantané à plage exacte, citables
                # par les questions générales. Hors révision : les synthèses existantes restent valides.
                for passage in artifact['passages']:
                    image = passage.get('content_kind') == 'image_description'
                    origin = image_text if image else text
                    start, end = passage['start'], passage['end']
                    if origin[start:end] != passage['text']:
                        continue
                    ref = fingerprint([dossier, doc['document_id'], 'passage', image_digest if image else source_digest,
                                       'image_description' if image else 'text', start, end])
                    pages = [p['page'] for p in artifact['pages'] if p['start'] < end and p['end'] > start]
                    passage_refs[passage['passage_id']] = ref
                    passage_sources[ref] = dict(document_id=doc['document_id'], name=doc['name'], start=start, end=end,
                                                text=passage['text'], title=passage['title'],
                                                page=passage['page_start'] if image else min(pages, default=None),
                                                **(dict(content_kind='image_description') if image else {}))
                documents.append(dict(id=doc['document_id'], title=doc['name'], sections=sections))
            legacy_revision = fingerprint([PROMPT, dossier, documents, excluded, language, profile])
            revision = fingerprint([THEME_PROMPT, legacy_revision])
            snapshot = dict(dossier=dossier, revision=revision, legacy_revision=legacy_revision, documents=documents, sources=sources, excluded=excluded,
                            language=language, profile=profile)
            snapshot.update(passage_refs=passage_refs, passage_sources=passage_sources,
                            index_revision=fingerprint([s.index_config.model_dump(mode='json'), sorted(passage_sources)]))
            if len(self.snapshots) >= 16:
                self.snapshots.pop(next(iter(self.snapshots)))
            self.snapshots[dossier] = (signature, snapshot)
            return snapshot

    def overview(self, dossier, prepare=False):
        snapshot = self.snapshot(dossier)
        revision = snapshot['revision']
        with self.lock:
            node = self.scoped(dossier).get('dossier:'+revision)
            state, error = self.states.get(revision, ('missing', None))
            if prepare and not node and state != 'preparing' and snapshot['documents']:
                if len(self.states) > 128:
                    self.states = {k: v for k, v in self.states.items() if v[0] == 'preparing'}
                state, error = self.states[revision] = ('preparing', None)
                cancel = self.cancelled.setdefault(dossier, Event())
                self.executor.submit(self.build, snapshot, cancel)
            legacy = None if node else self.scoped(dossier).get('dossier:'+snapshot['legacy_revision'])
            tree = node or legacy
            return dict(revision=revision if node else snapshot['legacy_revision'] if legacy else revision,
                        generated_at=tree.get('generated_at') if tree else None, status='ready' if node else state,
                        error=None if node else error, tree=tree,
                        sources={ref: {k: v for k, v in source.items() if k != 'text'}
                                 for ref, source in snapshot['sources'].items()} if tree else {},
                        included=len(snapshot['documents']), excluded=snapshot['excluded'])

    def source(self, dossier, reference):
        snapshot = self.snapshot(dossier)
        source = snapshot['sources'].get(reference) or snapshot['passage_sources'].get(reference)
        if source is None:
            raise ValueError('Référence absente de la version actuelle du dossier.')
        return source

    def scoped(self, dossier):
        return SummaryStore(self.store.path, fingerprint(dossier)+':')

    def invalidate(self, dossier):
        # Les travailleurs annulés purgent leurs écritures résiduelles en quittant.
        with self.lock:
            previous = self.cancelled.pop(dossier, None)
            if previous:
                previous.set()
            self.scoped(dossier).clear()
            self.answers.clear()
            self.snapshots.pop(dossier, None)

    def build(self, snapshot, cancel):
        revision = snapshot['revision']
        try:
            # Les thèmes peuvent dépasser 1 800 jetons (Qwen 4 sur le banc Mancha, 10 décembre 2026).
            # La préparation cède la place aux recherches avant chacun de ses appels à Qwen.
            client = Background(self.client(background=True, timeout=180.0, num_predict=4096))
            store = self.scoped(snapshot['dossier'])
            args = (store, client)
            language, profile = snapshot['language'], snapshot['profile']
            documents = []
            for doc in snapshot['documents']:
                if cancel.is_set():
                    return
                sections = [build_node(*args, section['items'], language, profile, 'section', section['title'])
                            for section in doc['sections']]
                items = summary_items(sections)
                node = build_node(*args, items, language, profile, 'document', doc['title'])
                node = dict(node, children=sections)
                documents.append(dict(node, document_id=doc['id']))
            theme_inputs = documents if len(documents) != 1 else documents[0]['children']
            themes = build_themes(*args, summary_items(theme_inputs), language, profile)
            covered = set()
            for theme in themes:
                document_ids = list(dict.fromkeys(
                    snapshot['sources'][ref]['document_id']
                    for claim in theme['claims'] for ref in claim['source_ids']))
                theme['document_ids'] = document_ids
                covered.update(document_ids)
            remaining = [doc for doc in documents if doc['document_id'] not in covered]
            root = build_node(*args, summary_items(themes + remaining),
                              language, profile, 'dossier', 'Synthèse du dossier')
            if cancel.is_set():
                return
            store.put('dossier:'+revision, dict(root, children=documents, themes=themes, generated_at=datetime.now(timezone.utc).isoformat()))
            with self.lock:
                self.states.pop(revision, None)
        except Exception as exc:
            reason = exc.kind if isinstance(exc, GenerationError) else type(exc).__name__
            logging.getLogger(__name__).warning('Préparation de synthèse interrompue (%s) : %s', reason, exc)
            with self.lock:
                error = 'qwen_unreachable' if reason in {'connection', 'timeout'} else None
                self.states[revision] = ('error', error)
        finally:
            if cancel.is_set():
                self.scoped(snapshot['dossier']).clear()
                with self.lock:
                    self.states.pop(revision, None)

    def answer(self, dossier, question, language):
        if not question.strip():
            raise GeneralQuestionError('La question est vide.', 422)
        snapshot = self.snapshot(dossier)
        root = self.scoped(dossier).get('dossier:'+snapshot['revision'])
        revision = snapshot['revision']
        if not root:
            revision = snapshot['legacy_revision']
            root = self.scoped(dossier).get('dossier:'+revision)
        if not root:
            raise GeneralQuestionError(SUMMARY_MISSING, 409)
        # La réponse dépend de la synthèse, des passages indexés et du prompt : la clé couvre les trois,
        # et une question répétée ne relance ni la recherche ni le modèle.
        key = fingerprint([revision, snapshot['index_revision'], QUESTION_PROMPT, output_rule(language, ANSWER_SUBJECT), QUESTION_CANDIDATES,
                           PASSAGE_BUDGET, SYNTHESIS_BUDGET, question, language])
        with self.lock:
            cached = self.answers.get(key)
        if cached:
            return deepcopy(cached)
        if not qwen_reachable(self.service.llm):
            raise GeneralQuestionError(QWEN_UNREACHABLE, 503)
        if not self.question_gate.acquire(blocking=False):
            raise GeneralQuestionError(QUESTION_BUSY, 503)
        try:
            started = time.monotonic()
            try:
                # Même recherche que le mode Recherche (reformulation comprise), diversifiée entre pièces.
                hits = self.service.retrieve_candidates(dossier, question, QUESTION_CANDIDATES, diversify=True)
            except Exception:
                logging.getLogger(__name__).exception('Recherche indisponible pour une question générale')
                hits = []
            extracts = select_passages(hits, snapshot)
            synthesis = select_synthesis(root, question, {e['document_id'] for e in extracts})
            # Ollama traite une demande à la fois : l'attente dans sa file compte dans ce délai.
            timeout = max(MIN_GENERATION_SECONDS, QUESTION_DEADLINE_SECONDS - (time.monotonic() - started))
            try:
                result = answer_question(self.client(timeout=timeout, num_predict=3000),
                                         question, extracts, synthesis, language)
            except GenerationError as exc:
                logging.getLogger(__name__).warning('Question générale interrompue (%s)', exc.kind)
                if exc.kind == 'timeout':
                    raise GeneralQuestionError(QWEN_BUSY, 503) from exc
                if exc.kind == 'connection':
                    raise GeneralQuestionError(QWEN_UNREACHABLE, 503) from exc
                raise GeneralQuestionError(ANSWER_UNUSABLE, 502) from exc
            except ValueError as exc:
                logging.getLogger(__name__).warning('Réponse générale refusée (%s)', type(exc).__name__)
                raise GeneralQuestionError(ANSWER_UNUSABLE, 502) from exc
        finally:
            self.question_gate.release()
        if result['rejected'] and not result['claims']:
            raise GeneralQuestionError(ANSWER_UNUSABLE, 502)
        current = self.snapshot(dossier)
        if (current['revision'], current['index_revision']) != (snapshot['revision'], snapshot['index_revision']):
            raise GeneralQuestionError(DOSSIER_CHANGED, 409)
        cited = list(dict.fromkeys(ref for claim in result['claims'] for ref in claim['source_ids']))
        # Portée calculée par le programme, indépendamment du texte du modèle.
        scope = dict(passages=len(extracts), documents=len({e['document_id'] for e in extracts}),
                     dossier_documents=len(snapshot['documents']), synthesis=bool(synthesis),
                     rejected=result.pop('rejected'))
        result.update(revision=revision, scope=scope,
                      sources={ref: snapshot['sources'].get(ref) or snapshot['passage_sources'].get(ref) for ref in cited})
        with self.lock:
            if len(self.answers) >= 32:
                self.answers.pop(next(iter(self.answers)))
            self.answers[key] = result
        return deepcopy(result)


def select_passages(hits, snapshot):
    """Passages trouvés par la recherche et rattachés à une source exacte de l'instantané.

    Le meilleur passage de chaque pièce passe d'abord, pour qu'une question large couvre plusieurs
    pièces ; les suivants sont pris par score tant que le budget le permet. L'ordre final est
    celui de lecture (pièce, position), pour qu'un déroulement reste lisible.
    """
    candidates, seen = [], set()
    for hit in hits:
        ref = snapshot['passage_refs'].get(hit.get('passage_id'))
        source = snapshot['passage_sources'].get(ref)
        # Un passage dont la pièce ou le texte diffère de l'instantané n'est jamais citable.
        if source is None or ref in seen or source['document_id'] != hit['document_id'] or source['text'] != hit['text']:
            continue
        seen.add(ref)
        candidates.append(dict(source, ref=ref))
    leaders, others, documents = [], [], set()
    for candidate in candidates:
        (others if candidate['document_id'] in documents else leaders).append(candidate)
        documents.add(candidate['document_id'])
    selected, size = [], 0
    for candidate in leaders + others:
        length = len(json.dumps(candidate['text'], ensure_ascii=False))
        if size + length <= PASSAGE_BUDGET:
            selected.append(candidate)
            size += length
    return sorted(selected, key=lambda e: (e['name'], e['document_id'], e.get('content_kind') or '', e['start']))


def select_synthesis(root, question, represented):
    """Synthèse racine, thèmes, puis résumés des pièces représentées dans les extraits, sous budget."""
    words = set(question.lower().split())

    def relevance(node):
        text = ' '.join([node['title'], *(claim['text'] for claim in node['claims'])]).lower()
        return sum(word in text for word in words)

    themes = sorted(root.get('themes', []), key=relevance, reverse=True)
    documents = sorted(root['children'], key=lambda node: (node.get('document_id') not in represented, -relevance(node)))
    items, size = [], 0
    for title, claims in [(None, root['claims'])] + [(node['title'], node['claims']) for node in themes + documents]:
        for claim in claims:
            item = dict(text=f"{title} : {claim['text']}" if title else claim['text'], source_ids=claim['source_ids'])
            length = len(json.dumps(item, ensure_ascii=False))
            if size + length <= SYNTHESIS_BUDGET:
                items.append(item)
                size += length
    return items
