"""Mode Général : instantanés de sources publiées et travail LLM hors requête GET."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import logging
from datetime import datetime, timezone
from threading import RLock, Event, BoundedSemaphore

from ollama_client import OllamaClient
from segmentation_schemas import GenerationError
from summaries import PROMPT, SummaryStore, build_node, fingerprint, generate, summary_items, build_themes, THEME_PROMPT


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

    def client(self, *, background=False):
        client = self.service.llm
        if isinstance(client, OllamaClient):
            timeout = 90.0 if background else 30.0
            return OllamaClient(client.config.model_copy(update={'timeout_seconds': timeout, 'num_predict': 1800}))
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
                documents.append(dict(id=doc['document_id'], title=doc['name'], sections=sections))
            legacy_revision = fingerprint([PROMPT, dossier, documents, excluded, language, profile])
            revision = fingerprint([THEME_PROMPT, legacy_revision])
            snapshot = dict(dossier=dossier, revision=revision, legacy_revision=legacy_revision, documents=documents, sources=sources, excluded=excluded,
                            language=language, profile=profile)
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
        source = self.snapshot(dossier)['sources'].get(reference)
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
            client = self.client(background=True)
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
            logging.getLogger(__name__).warning('Préparation de synthèse interrompue (%s)', reason)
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
            raise ValueError('La question est vide.')
        snapshot = self.snapshot(dossier)
        root = self.scoped(dossier).get('dossier:'+snapshot['revision'])
        revision = snapshot['revision']
        if not root:
            revision = snapshot['legacy_revision']
            root = self.scoped(dossier).get('dossier:'+revision)
        if not root:
            raise ValueError('Préparez la synthèse du dossier avant de poser une question générale.')
        key = fingerprint([revision, question, language])
        with self.lock:
            cached = self.answers.get(key)
        if cached:
            return deepcopy(cached)
        # Le résumé racine représente tous les documents ; les citations restent résolues sur les originaux.
        items = list(root['claims'])
        # Exploration bornée des documents pertinents sans reformulation ni reranking distant.
        words = set(question.lower().split())
        def relevance(node):
            text = ' '.join([node['title'], *(claim['text'] for claim in node['claims'])]).lower()
            return sum(word in text for word in words)

        themes = sorted(root.get('themes', []), key=relevance, reverse=True)
        documents = sorted(root['children'], key=relevance, reverse=True)
        for node in themes[:2] + documents[:2]:
            for claim in node['claims']:
                candidate = items + [claim]
                if len(json.dumps(dict(items=candidate, question=question), ensure_ascii=False)) < 10000:
                    items = candidate
        # Donner aussi les extraits originaux entiers qui tiennent dans le budget.
        refs = list(dict.fromkeys(ref for item in items for ref in item['source_ids']))
        for ref in refs:
            source = snapshot['sources'].get(ref)
            if source:
                text = source['text']
                if source.get('content_kind') == 'image_description':
                    text = f'Description d’image\n{text}'
                candidate = items + [dict(text=text, source_ids=[ref])]
                if len(json.dumps(dict(items=candidate, question=question), ensure_ascii=False)) < 22000:
                    items = candidate
        if not self.question_gate.acquire(blocking=False):
            raise ValueError('Une réponse générale est déjà en cours. Réessayez dans un instant.')
        try:
            result = generate(self.client(), items, language, question)
        except Exception as exc:
            raise ValueError('Réponse générale indisponible. Réessayez ou utilisez la recherche.') from exc
        finally:
            self.question_gate.release()
        if self.snapshot(dossier)['revision'] != snapshot['revision']:
            raise ValueError('Le dossier a changé. Rechargez sa synthèse.')
        result.update(revision=revision)
        with self.lock:
            if len(self.answers) >= 32:
                self.answers.pop(next(iter(self.answers)))
            self.answers[key] = result
        return deepcopy(result)
