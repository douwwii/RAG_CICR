"""Ressources locales partagées : un encodeur, un client Qdrant, une file d’import."""
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict
from copy import deepcopy
from io import BytesIO
import json
import logging
import os
from pathlib import Path
from threading import RLock
from uuid import uuid4

from qdrant_client import QdrantClient, models

from catalog import Catalog
from common import CATALOG_FILE, DATA_FILE
from config import MAX_DOCUMENT_CHARACTERS, ROOT, OllamaConfig
from file_storage import sha256_stream, store_upload
from ingestion import ingest_pdf, ocr_unreviewed
from ollama_client import OllamaClient
from passage_index import PassageIndex
from qdrant_store import QdrantVectorStore
from schemas import DocumentMetadata
from text_extraction import InvalidUpload, inspect_upload, transcript_page_starts
from search import retrieve
from query_rewriting import rewrite_question
from reranking import rerank, cache_key as reranking_key
from web.jobs import JobRepository
from web.management import ImportInProgressError
from web.index_config import WebIndexConfig, create_embedder

OCR_WORKSPACE = '__ocr_workspace__'

log = logging.getLogger(__name__)


from web.management import Management


class WebService(Management):
    def __init__(self, *, catalog_path=CATALOG_FILE, data_path=None, vector_path=None,
                 embedder=None, llm=None, qdrant=None, index_config=None):
        self.catalog_path = Path(catalog_path)
        self.data_path = Path(data_path or os.environ.get('SPOC_WEB_DATA', ROOT / 'web_data')).resolve()
        self.data_path.mkdir(parents=True, exist_ok=True)
        self.index_config = index_config or (WebIndexConfig(artifact_path=self.data_path) if (qdrant is not None or vector_path is not None) else WebIndexConfig.load(self.data_path))
        self.artifact_path = self.index_config.artifact_path
        self.artifact_path.mkdir(parents=True, exist_ok=True)
        self.jobs = JobRepository(self.data_path / 'jobs.sqlite')
        self.lock = RLock()
        self.reranking_cache = OrderedDict()
        from web.exact_search import ArtifactCache
        self.artifacts = ArtifactCache()
        self.rerank_candidates = int(os.environ.get('SPOC_RERANK_CANDIDATES', '50'))
        if not 1 <= self.rerank_candidates <= 100:
            raise ValueError('SPOC_RERANK_CANDIDATES doit être compris entre 1 et 100.')
        self.embedder = embedder
        self.llm = llm or OllamaClient(OllamaConfig(
            base_url=os.environ.get('SPOC_OLLAMA_URL', 'http://127.0.0.1:11435'),
            model_name=os.environ.get('SPOC_OLLAMA_MODEL', 'qwen4:35b-a3b-nvfp4'),
            timeout_seconds=180.0, num_predict=16384,
        ))
        self.client = qdrant or QdrantClient(path=str(vector_path or self.index_config.fields.path))
        self.legacy = QdrantVectorStore(config=self.index_config.fields, client=self.client)
        self.passages = PassageIndex(self.client, collection=self.index_config.passage_collection)
        from schemas import Dossier
        with Catalog(self.catalog_path) as catalog:
            catalog.register(dossiers=[Dossier(dossier_id=OCR_WORKSPACE, title='OCR — préparation')])
        from web.general import GeneralService
        self.general = GeneralService(self)
        from web.chronology import ChronologyService
        self.chronology = ChronologyService(self)
        from web.names import NamesService
        self.names = NamesService(self)
        from web.workspace import WorkspaceStore
        self.workspace = WorkspaceStore(self.data_path / 'workspace.sqlite')
        self.recover_move()
        self.recover_delete()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='pdf-ingestion')
        # File OCR distincte : un long OCR ne retarde jamais l'indexation des pièces numériques.
        self.ocr_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='ocr')
        self.stop_requests = set()
        self.closing = False

    def close(self):
        # L'OCR en cours s'arrête après sa page : il reste repris au prochain démarrage.
        self.closing = True
        self.ocr_executor.shutdown(wait=True)
        self.executor.shutdown(wait=True)
        self.general.executor.shutdown(wait=True)
        self.client.close()

    def encoder(self):
        if self.embedder is None:
            self.embedder = create_embedder(self.index_config.embedding)
        return self.embedder

    def dossiers(self):
        with Catalog(self.catalog_path, read_only=True) as catalog:
            return [dict(d.model_dump(), archived=d.dossier_id in self.jobs.archived(),
                         document_language=self.jobs.language(d.dossier_id))
                    for d in catalog.list_dossiers() if d.dossier_id != OCR_WORKSPACE]

    def require_dossier(self, dossier_id, *, allow_archived=False):
        if not allow_archived and dossier_id in self.jobs.archived():
            raise ValueError('Ce dossier est archivé. Restaurez-le pour continuer.')
        with Catalog(self.catalog_path, read_only=True) as catalog:
            return catalog.list_documents(dossier_id)

    def legacy_ids(self, dossier_id):
        if not self.client.collection_exists(self.index_config.fields.collection_name):
            return set()
        ids, offset = set(), None
        scope = models.Filter(must=[models.FieldCondition(key='dossier_id', match=models.MatchValue(value=dossier_id))])
        while True:
            points, offset = self.client.scroll(self.index_config.fields.collection_name, limit=256,
                                               scroll_filter=scope, offset=offset,
                                               with_payload=['document_id'], with_vectors=False)
            ids.update(p.payload['document_id'] for p in points)
            if offset is None:
                return ids

    def documents(self, dossier_id):
        with self.lock, Catalog(self.catalog_path, read_only=True) as catalog:
            documents = catalog.list_documents(dossier_id)
            if not documents:
                return []
            jobs = self.jobs.documents(dossier_id)
            for document_id, job in jobs.items():
                if job['status'] == 'done' and not (self.artifact_path / (document_id + '.json')).exists():
                    job.update(status='not_indexed', stage='Non indexé dans cette version',
                               warning='Réimportez ce document pour l’indexer dans cette version.')
            # Un traitement en attente dit derrière quel traitement de sa file il patiente.
            running = self.jobs.running()
            for job in jobs.values():
                if job['status'] != 'queued':
                    continue
                ocr = job['stage'].startswith('OCR')
                ahead = next((r for r in running if r['stage'].startswith('OCR') == ocr
                              and r['job_id'] != job['job_id']), None)
                if ahead:
                    job['blocked_by'] = dict(filename=ahead['filename'], stage=ahead['stage'])
            legacy = [doc for doc in documents if doc.document_id not in jobs]
            indexed = self.legacy_ids(dossier_id) if legacy else set()
            from data_loader import load_field_records
            labels = {}
            if any(Path(doc.source_path).suffix == '.json' for doc in legacy):
                labels = {r.document_id: r for r in load_field_records(DATA_FILE)}
            persons = {p.person_id: p.display_name for p in catalog.list_persons(dossier_id)}
            def display_name(document):
                if document.document_id in jobs:
                    return jobs[document.document_id]['filename']
                record = labels.get(document.document_id)
                if record:
                    return f'{record.field_label} · {persons.get(record.person_id, record.person_id)}'
                return Path(document.source_path).name
            return [dict(document_id=d.document_id, dossier_id=d.dossier_id,
                         name=display_name(d),
                         kind=d.source_kind, person_ids=d.person_ids,
                         status=jobs[d.document_id]['status'] if d.document_id in jobs else
                         ('done' if d.document_id in indexed else 'not_indexed'),
                         job=self.jobs.public(jobs[d.document_id]) if d.document_id in jobs else None,
                         has_pdf=d.source_kind == 'pdf' and d.document_id in jobs,
                         folder=jobs[d.document_id]['folder'] if d.document_id in jobs else '',
                         has_source_file=d.document_id in jobs and self.converted_source(d.document_id) is not None,
                         ocr=d.source_kind == 'pdf' and Path(d.source_path).with_suffix('.ocr.json').exists())
                    for d in documents]

    def submit(self, dossier_id, filename, content, *, ocr=False, original=None, folder='', fmt=None):
        """Enregistre un fichier et le met en file. `fmt` force le circuit (sinon déduit du nom) :
        un courriel donne un document texte et un document par pièce jointe."""
        if ocr and dossier_id != OCR_WORKSPACE:
            raise ValueError('Lancez la transcription depuis l’espace OCR indépendant.')
        self.require_dossier(dossier_id)
        stream = BytesIO(content) if isinstance(content, bytes) else content
        from file_formats import classify, html_to_text
        fmt = fmt or ('pdf' if ocr else classify(filename))
        if original is not None and fmt != 'text':
            raise ValueError('Le rattachement requiert une transcription textuelle importée.')
        if fmt == 'email':
            return self.submit_email(dossier_id, filename, stream, folder)
        if fmt == 'html':
            stream, fmt = BytesIO(html_to_text(stream.read()).encode('utf-8')), 'text'
        # Bureautique et images : l'original est conservé et converti en PDF dans la file d'indexation.
        converted = Path(filename).suffix.lower() if fmt in {'office', 'image'} else None
        if converted:
            if not stream.read(1):
                raise InvalidUpload('Fichier vide.')
            stream.seek(0)
            kind, text = 'pdf', None
        else:
            kind, text = inspect_upload(filename, stream)
        if original is not None:
            if kind != 'text' or ocr:
                raise ValueError('Le rattachement requiert une transcription textuelle importée.')
            self.validate_original_pdf(text, original)
        digest = sha256_stream(stream)
        with self.lock:
            previous = self.jobs.duplicate(dossier_id, digest)
            if previous:
                if original is not None:
                    self.store_original_pdf(previous['document_id'], original)
                missing_artifact = previous['status'] == 'done' and not (self.artifact_path / (previous['document_id'] + '.json')).exists()
                if previous['status'] != 'error' and not missing_artifact:
                    return dict(job=self.jobs.public(previous), duplicate=True)
                self.jobs.update(previous['job_id'], status='queued', stage='En attente', error=None, warning=None)
                job_id, document_id = previous['job_id'], previous['document_id']
                with Catalog(self.catalog_path, read_only=True) as catalog:
                    source = catalog.get_document(dossier_id, document_id)
                if source is None:
                    raise ValueError('La source de cet import est absente du catalogue.')
            else:
                job_id, document_id = str(uuid4()), 'DOC-' + str(uuid4())
                path = self.data_path / (document_id + ('.pdf' if kind == 'pdf' else '.txt'))
                source = DocumentMetadata(document_id=document_id, dossier_id=dossier_id,
                                          source_kind=kind, source_path=str(path))
                try:
                    if original is not None:
                        self.store_original_pdf(document_id, original)
                    store_upload(self.data_path / f'{document_id}.source{converted}' if converted else path, stream)
                    with Catalog(self.catalog_path) as catalog:
                        catalog.register(documents=[source])
                    self.jobs.create(job_id, document_id, dossier_id, digest, filename, folder)
                except Exception:
                    if original is not None:
                        self.original_pdf(document_id).unlink(missing_ok=True)
                    raise
            from ocr import sidecar, save
            ocr_path = sidecar(Path(source.source_path))
            if ocr and not ocr_path.exists():
                save(ocr_path, dict(pages=[], revisions=[], approved=None))
            needs_ocr = ocr_path.exists() and (ocr or not json.loads(ocr_path.read_text()).get('approved'))
            if needs_ocr:
                self.queue_ocr(job_id, source)
            else:
                self.executor.submit(self.process, job_id, source)
            return dict(job=self.jobs.public(self.jobs.get(job_id)), duplicate=False)

    def folders(self, dossier_id):
        from web.folders import list_folders
        self.require_dossier(dossier_id, allow_archived=True)
        return list_folders(self.jobs, dossier_id)

    def create_folder(self, dossier_id, path):
        from web.folders import create_folder
        self.require_dossier(dossier_id)
        with self.lock:
            create_folder(self.jobs, dossier_id, path)
        return self.folders(dossier_id)

    def rename_folder(self, dossier_id, path, new_path):
        from web.folders import rename_folder
        self.require_dossier(dossier_id)
        with self.lock:
            rename_folder(self.jobs, dossier_id, path, new_path)
        return self.folders(dossier_id)

    def delete_folder(self, dossier_id, path):
        from web.folders import delete_folder
        self.require_dossier(dossier_id)
        with self.lock:
            delete_folder(self.jobs, dossier_id, path)
        return self.folders(dossier_id)

    def set_document_folder(self, dossier_id, document_id, folder):
        from web.folders import set_document_folder
        self.require_dossier(dossier_id)
        with self.lock:
            set_document_folder(self.jobs, dossier_id, document_id, folder)

    def submit_email(self, dossier_id, filename, stream, folder):
        """Courriel : son texte est un document ; chaque pièce jointe lisible en est un autre, dans
        le même sous-dossier. Une pièce jointe refusée est signalée sans bloquer le courriel."""
        from file_formats import email_parts
        text, attachments = email_parts(filename, stream.read())
        result = self.submit(dossier_id, filename, text.encode('utf-8'), folder=folder, fmt='text')
        result['attachments'] = []
        for attachment in attachments:
            name = ''.join(c for c in Path(attachment.name.replace('\\', '/')).name if c.isprintable())
            name = f'{filename} › {name or "piece-jointe"}'[-160:]
            try:
                child = self.submit(dossier_id, name, attachment.content, folder=folder)
                result['attachments'].append(dict(name=name, job=child['job'], duplicate=child['duplicate']))
            except ValueError as exc:
                result['attachments'].append(dict(name=name, error=str(exc)))
        return result

    def converted_source(self, document_id):
        """Fichier d'origine d'un document converti en PDF (bureautique, image), ou None."""
        return next(iter(sorted(self.data_path.glob(document_id + '.source.*'))), None)

    def queue_ocr(self, job_id, source):
        self.stop_requests.discard(job_id)
        self.jobs.update(job_id, status='queued', stage='OCR en attente', error=None)
        self.ocr_executor.submit(self.process_ocr, job_id, source)

    def queue_index(self, job_id, source):
        self.jobs.update(job_id, status='queued', stage='En attente', error=None)
        self.executor.submit(self.process, job_id, source)

    def ocr_job(self, job_id):
        job = self.jobs.get(job_id)
        if job is None:
            raise FileNotFoundError(job_id)
        self.require_dossier(job['dossier_id'])
        with Catalog(self.catalog_path, read_only=True) as catalog:
            source = catalog.get_document(job['dossier_id'], job['document_id'])
        from ocr import sidecar
        path = sidecar(Path(source.source_path)) if source and source.source_kind == 'pdf' else None
        if path is None or not path.exists():
            raise ImportInProgressError('Ce document n’a pas d’OCR.')
        return job, source, path

    def stop_ocr(self, job_id):
        """Arrête un OCR après la page en cours, ou avant son début s'il attend."""
        with self.lock:
            job, _, _ = self.ocr_job(job_id)
            if job['status'] not in {'queued', 'running'} or not job['stage'].startswith('OCR'):
                raise ImportInProgressError('Aucun OCR en cours pour ce document.')
            self.stop_requests.add(job_id)
            self.jobs.update(job_id, stage='OCR : arrêt demandé')
        return self.jobs.public(self.jobs.get(job_id))

    def resume_ocr(self, job_id):
        """Reprend un OCR arrêté ou en erreur à partir de la page suivante."""
        with self.lock:
            job, source, path = self.ocr_job(job_id)
            if job['status'] not in {'stopped', 'error'}:
                raise ImportInProgressError('Seul un OCR arrêté ou en erreur peut être repris.')
            state = json.loads(path.read_text(encoding='utf-8'))
            if state.get('approved'):
                raise ImportInProgressError('Ce document est déjà transcrit.')
            self.queue_ocr(job_id, source)
        return self.jobs.public(self.jobs.get(job_id))

    def index_partial(self, job_id):
        """Indexe un PDF dont l'OCR est arrêté ou en erreur avec les pages déjà transcrites ;
        les pages restantes sont signalées comme absentes."""
        from ocr import save
        with self.lock:
            job, source, path = self.ocr_job(job_id)
            state = json.loads(path.read_text(encoding='utf-8'))
            if job['status'] not in {'stopped', 'error'} or state.get('ocr_pages') is None:
                raise ImportInProgressError('Seul un OCR arrêté ou en erreur peut être indexé en l’état.')
            state['approved'] = state['pages']
            state['reviewed'] = False
            save(path, state)
            self.queue_index(job_id, source)
        return self.jobs.public(self.jobs.get(job_id))

    def process_ocr(self, job_id, source):
        from ocr import OCRStopped, save, sidecar, transcribe
        try:
            state = transcribe(Path(source.source_path), lambda stage:
                self.jobs.update(job_id, status='running', stage=stage),
                language=self.jobs.language(source.dossier_id),
                should_stop=lambda: self.closing or job_id in self.stop_requests)
        except OCRStopped:
            self.stop_requests.discard(job_id)
            self.jobs.update(job_id, status='stopped', error=None,
                             stage='OCR interrompu' if self.closing else 'OCR arrêté')
            return
        except Exception:
            log.warning('Échec OCR %s', job_id)
            self.jobs.update(job_id, status='error', stage='Erreur OCR',
                error='OCR interrompu. Vérifiez le modèle OCR, le tunnel et Poppler, puis reprenez l’OCR '
                      'ou indexez les pages déjà transcrites.')
            return
        if source.dossier_id == OCR_WORKSPACE:
            # Espace OCR indépendant : relecture puis publication explicite vers un dossier.
            self.jobs.update(job_id, status='review', stage='OCR à vérifier',
                             page_count=state['page_count'], error=None)
            return
        # Dossier d'enquête : indexation directe, signalée « OCR non relu » jusqu'à une relecture validée.
        with self.lock:
            state['approved'] = state['pages']
            state['reviewed'] = False
            save(sidecar(Path(source.source_path)), state)
            self.queue_index(job_id, source)

    def ocr_state(self, dossier_id, document_id):
        from ocr import sidecar
        source = self.source(dossier_id, document_id)
        return json.loads(sidecar(source['path']).read_text(encoding='utf-8'))

    def edit_ocr(self, dossier_id, document_id, pages=None, *, image_descriptions=None,
                 publish=False, retry=False, retry_page=None, destination=None):
        from ocr import MAX_IMAGE_DESCRIPTION_LENGTH, sidecar, save, targets
        self.require_dossier(dossier_id)
        if publish:
            if not destination or destination == OCR_WORKSPACE:
                raise ValueError('Choisissez explicitement un dossier de destination.')
            self.require_dossier(destination)
        if (publish and retry) or (retry_page is not None and not retry):
            raise ValueError('Actions OCR incompatibles.')
        if pages is not None and sum(map(len, pages)) > MAX_DOCUMENT_CHARACTERS:
            raise ValueError('Transcription trop longue.')
        if image_descriptions is not None and any(len(text) > MAX_IMAGE_DESCRIPTION_LENGTH for text in image_descriptions):
            raise ValueError('Description d’image trop longue.')
        with self.lock:
            job = self.jobs.documents(dossier_id).get(document_id)
            if not job or job['status'] in {'queued', 'running'}:
                raise ValueError('Document indisponible ou occupé.')
            path = Path(self.source(dossier_id, document_id)['path'])
            state = self.ocr_state(dossier_id, document_id)
            if retry:
                # Ne jamais remplacer une version déjà indexée par une reprise partielle.
                if job['status'] == 'done':
                    raise ValueError('Document déjà indexé.')
                if retry_page is not None and not 1 <= retry_page <= len(state['pages']):
                    raise ValueError('Page OCR inconnue.')
                if retry_page is not None:
                    state['retry_page'] = retry_page
                state['approved'] = None
            else:
                if len(state['pages']) != len(targets(state)):
                    raise ValueError('OCR incomplet.')
                edits = [('transcription', pages), ('image_description', image_descriptions)]
                edits = [(field, values) for field, values in edits if values is not None]
                if any(len(values) != len(state['pages']) for _, values in edits):
                    raise ValueError('Nombre de pages incorrect.')
                if edits:
                    state['revisions'].append([
                        {field: p.get(field, '') for field, _ in edits} for p in state['pages']
                    ])
                    for field, values in edits:
                        for page, value in zip(state['pages'], values, strict=True):
                            page[field] = value
                state['approved'] = state['pages'] if publish else None
                if publish:
                    state['reviewed'] = True
                if publish and not any(p['transcription'].strip() or p.get('image_description', '').strip()
                                       for p in state['pages']):
                    raise ValueError('Aucune transcription ni description d’image à indexer.')
            if publish and dossier_id != destination:
                self.move_document(dossier_id, document_id, destination)
                dossier_id = destination
            save(sidecar(path), state)
            self.jobs.update(job['job_id'], status='queued' if publish or retry else 'review',
                             stage='En attente' if publish or retry else 'OCR à vérifier', error=None)
            if publish or retry:
                with Catalog(self.catalog_path, read_only=True) as catalog:
                    source = catalog.get_document(dossier_id, document_id)
                if retry:
                    self.queue_ocr(job['job_id'], source)
                else:
                    self.executor.submit(self.process, job['job_id'], source)
        return {'ok': True, 'dossier_id': dossier_id}

    def process(self, job_id, source):
        def progress(stage):
            self.jobs.update(job_id, status='running', stage=stage)
        try:
            if source.source_kind == 'pdf' and not Path(source.source_path).exists():
                original = self.converted_source(source.document_id)
                if original is not None:
                    progress('Conversion en PDF')
                    from file_formats import convert_to_pdf
                    convert_to_pdf(original, Path(source.source_path))
            if source.source_kind == 'pdf' and source.dossier_id != OCR_WORKSPACE:
                from ocr import save, sidecar
                ocr_path = sidecar(Path(source.source_path))
                if not ocr_path.exists():
                    progress('Recherche des pages scannées')
                    from pdf_extraction import extract_pdf
                    empty = extract_pdf(Path(source.source_path), allow_empty=True).empty_pages
                    if empty:
                        with self.lock:
                            save(ocr_path, dict(pages=[], revisions=[], approved=None, ocr_pages=empty,
                                                reviewed=False))
                            self.queue_ocr(job_id, source)
                        return
            progress('Chargement du modèle d’embedding')
            with self.lock:
                embedder = self.encoder()
            # Qwen peut travailler pendant une recherche ; seul l’accès local au modèle/index est sérialisé.
            class LockedIndex:
                def add(_, passages, encoder):
                    with self.lock:
                        from qdrant_client import models
                        if self.client.collection_exists(self.passages.collection):
                            self.client.delete(self.passages.collection, points_selector=models.FilterSelector(
                                filter=models.Filter(must=[models.FieldCondition(key='document_id',
                                    match=models.MatchValue(value=source.document_id))])), wait=True)
                        self.passages.add(passages, encoder)
            pages, count, warning = ingest_pdf(
                Path(source.source_path), source, self.llm, embedder, LockedIndex(),
                self.artifact_path / (source.document_id + '.json'), progress, model_lock=self.lock,
                coherent=self.index_config.coherent,
                document_language=self.jobs.language(source.dossier_id),
            )
            self.jobs.update(job_id, status='done', stage='Terminé', page_count=pages,
                             passage_count=count, warning=warning)
            try:
                self.general.overview(source.dossier_id, prepare=True)
            except Exception:
                log.exception('Préparation de synthèse indisponible')
            try:
                self.chronology.overview(source.dossier_id, prepare=True)
            except Exception:
                log.exception('Préparation de chronologie indisponible')
            try:
                self.names.overview(source.dossier_id, prepare=True)
            except Exception:
                log.exception('Préparation du relevé des noms indisponible')
        except Exception as exc:
            log.exception('Échec de l’import %s', job_id)
            message = str(exc) if isinstance(exc, ValueError) else 'Le traitement a échoué. Consultez le journal du serveur.'
            # Les chemins internes ne font jamais partie des erreurs renvoyées au navigateur.
            if str(ROOT) in message or str(self.data_path) in message:
                message = 'Le traitement a échoué. Consultez le journal du serveur.'
            self.jobs.update(job_id, status='error', stage='Erreur', error=message)

    def artifact(self, dossier_id, document_id):
        job = self.jobs.documents(dossier_id).get(document_id)
        if not job or job['status'] != 'done':
            raise ValueError('Document pas encore indexé.')
        # Lu une fois par version du fichier : chaque candidat d'une recherche relisait tout l'artefact.
        # L'objet est partagé entre les requêtes, en lecture seule.
        return self.artifacts.load(self.artifact_path / (document_id + '.json'))

    def _pdf_candidate(self, p, score, dossier_id, documents, ready):
        if p.dossier_id != dossier_id or p.document_id not in documents or p.document_id not in ready:
            raise ValueError('Source absente du dossier ou non publiée.')
        artifact = self.artifact(dossier_id, p.document_id)
        saved = next((item for item in artifact['passages'] if item['passage_id'] == p.passage_id), None)
        image_description = p.content_kind == 'image_description'
        source_text = artifact.get('image_descriptions', '') if image_description else artifact['text']
        if saved != p.model_dump(exclude_defaults=True) or source_text[p.start:p.end] != p.text:
            raise ValueError('Le passage ne correspond plus au texte source.')
        hit = dict(passage_id=p.passage_id, parent_id=p.parent_id,
                    document_id=p.document_id, dossier_id=dossier_id, title=p.title,
                    text=p.text, score=score, page_start=p.page_start, page_end=p.page_end,
                    name=ready[p.document_id]['filename'], kind=documents[p.document_id].source_kind)
        if image_description:
            hit['content_kind'] = p.content_kind
        if ocr_unreviewed(artifact, p.page_start, p.page_end):
            hit['ocr_unreviewed'] = True
        if hit['kind'] == 'text' and self.original_pdf(p.document_id).is_file():
            starts = transcript_page_starts(source_text)
            last = bisect_right(starts, p.end - 1)
            if last:
                hit.update(has_original_pdf=True, page_start=max(1, bisect_right(starts, p.start)),
                           page_end=last)
        return hit

    @staticmethod
    def _field_candidate(p, score, dossier_id, persons):
        return dict(passage_id=str(p.id), document_id=p.document_id,
                    dossier_id=dossier_id, title=p.field_label, text=p.value,
                    score=score, page_start=None, page_end=None,
                    name=f'{p.field_label} · {persons.get(p.person_id, p.person_id)}', kind=p.source_kind)

    def retrieve_candidates(self, dossier_id, question, candidate_k=30, *, mode='semantic', document_ids=None, diversify=False,
                            rewrite=True):
        available = self.require_dossier(dossier_id)
        if mode == 'exact':
            from web.exact_search import exact_search
            return exact_search(self, dossier_id, question, limit=candidate_k, document_ids=document_ids)['results']
        if mode == 'semantic_exact':
            from web.exact_search import fused_candidates
            return fused_candidates(self, dossier_id, question, candidate_k, document_ids=document_ids,
                                    diversify=diversify, rewrite=rewrite)[0]
        if mode != 'semantic':
            raise ValueError('Mode de recherche inconnu : semantic, exact ou semantic_exact.')
        if not 1 <= candidate_k <= 100:
            raise ValueError('Entre 1 et 100 candidats sont requis.')
        if document_ids is not None and not set(document_ids) <= {doc.document_id for doc in available}:
            raise ValueError('Document absent du dossier sélectionné.')
        if not available or document_ids == []:
            return []
        with self.lock:
            embedder = self.encoder()
        if rewrite:
            client = self.llm
            if isinstance(client, OllamaClient):
                client = OllamaClient(client.config.model_copy(update={'num_predict': 512, 'timeout_seconds': 45.0}))
            question = rewrite_question(client, question, embedder, validation_lock=self.lock,
                                        document_language=self.jobs.language(dossier_id))
        with self.lock, Catalog(self.catalog_path, read_only=True) as catalog:
            documents = {d.document_id: d for d in catalog.list_documents(dossier_id)}
            if document_ids is not None:
                if not set(document_ids) <= documents.keys():
                    raise ValueError('Document absent du dossier sélectionné.')
                documents = {k: d for k, d in documents.items() if k in document_ids}
            if not documents:
                return []
            persons = {p.person_id: p.display_name for p in catalog.list_persons(dossier_id)}
            ready = {k: j for k, j in self.jobs.documents(dossier_id).items()
                     if k in documents and j['status'] == 'done' and (self.artifact_path / (k + '.json')).exists()}
            vector = embedder.embed_query(question)
            has_fields = self.client.collection_exists(self.index_config.fields.collection_name)

            def collect(ids, limit):
                hits = []
                if has_fields:
                    for hit in retrieve(self.legacy, embedder, question, catalog=catalog,
                                        dossier_id=dossier_id, top_k=limit, document_ids=ids,
                                        text_builder_version=self.index_config.text_builder_version):
                        hits.append(self._field_candidate(hit.payload, hit.score, dossier_id, persons))
                published = [doc_id for doc_id in ids if doc_id in ready]
                for passage, score in self.passages.search(vector, embedder, dossier_id, published, limit):
                    hits.append(self._pdf_candidate(passage, score, dossier_id, documents, ready))
                return sorted(hits, key=lambda r: r['score'], reverse=True)[:limit]

            dense = collect(list(documents), candidate_k)
            if not diversify or candidate_k == 1:
                return dense
            # Preserve the strongest global evidence, then explore other documents
            # before truncation: diversifying a global top-k alone cannot recover them.
            selected = dense[:(candidate_k + 1) // 2]
            represented = {hit['document_id'] for hit in selected}
            alternatives = []
            for doc_id in sorted(documents):
                if doc_id not in represented:
                    alternatives.extend(collect([doc_id], 1))
            alternatives.sort(key=lambda r: r['score'], reverse=True)
            seen = {hit['passage_id'] for hit in selected}
            for hit in alternatives + dense:
                if len(selected) >= candidate_k:
                    break
                if hit['passage_id'] not in seen:
                    selected.append(hit)
                    seen.add(hit['passage_id'])
            # Keep cosine order for the fallback; membership retains the diversity.
            return sorted(selected, key=lambda r: r['score'], reverse=True)

    def search_analysis(self, dossier_id, question, top_k=5, *, candidate_k=None, mode='semantic', document_ids=None, diversify=False,
                        analysis=True, offset=0, prefix=False, folder=None):
        if not 1 <= top_k <= 100:
            raise ValueError('Entre 1 et 100 résultats sont requis.')
        if folder:
            # Sous-dossier et descendants, en intersection avec une sélection explicite.
            from web.folders import folder_documents, normalize_folder
            self.require_dossier(dossier_id, allow_archived=True)
            scope = folder_documents(self.jobs, dossier_id, normalize_folder(folder))
            document_ids = sorted(scope if document_ids is None else scope & set(document_ids))
        if mode == 'exact':
            # Mot exact : toutes les occurrences, sans Qwen ni encodeur ; top_k est la taille de page.
            from web.exact_search import exact_search
            return exact_search(self, dossier_id, question, limit=top_k, offset=offset, prefix=prefix,
                                document_ids=document_ids)
        exact = None
        if mode == 'semantic_exact':
            from web.exact_search import fused_candidates
            candidates, exact = fused_candidates(self, dossier_id, question,
                                                 self.rerank_candidates if candidate_k is None else candidate_k,
                                                 document_ids=document_ids, diversify=diversify, rewrite=analysis)
        options = {} if mode == 'semantic' and document_ids is None else dict(mode=mode, document_ids=document_ids)
        if diversify:
            options['diversify'] = True
        if not analysis:
            # Recherche rapide : ni reformulation ni jugement Qwen, classement cosinus seul.
            if exact is None:
                candidates = self.retrieve_candidates(dossier_id, question,
                                                      self.rerank_candidates if candidate_k is None else candidate_k,
                                                      rewrite=False, **options)
            response = dict(results=candidates[:top_k], assessment=None,
                            reranking=dict(status='skipped', candidate_count=len(candidates), calls=0,
                                           duration_seconds=0.0, warning=None, cached=False),
                            retrieval=dict(mode=mode, document_ids=document_ids, diversify=diversify))
            return response if exact is None else dict(response, exact=exact)
        if exact is None:
            candidates = self.retrieve_candidates(dossier_id, question,
                                                  self.rerank_candidates if candidate_k is None else candidate_k, **options)
        model = self.llm.config.model_name if isinstance(self.llm, OllamaClient) else type(self.llm).__name__
        document_language = self.jobs.language(dossier_id)
        cache_key = reranking_key(question, candidates, top_k, model, document_language=document_language)
        with self.lock:
            cached = self.reranking_cache.get(cache_key)
            if cached is not None:
                self.reranking_cache.move_to_end(cache_key)
                response = deepcopy(cached)
                current = {p['passage_id']: p for p in candidates}
                response['results'] = [dict(current[p['passage_id']], relevance=p['relevance'],
                                            relevance_reason=p['relevance_reason']) for p in response['results']]
                response['reranking'].update(cached=True, calls=0, duration_seconds=0.0)
                response['retrieval'] = dict(mode=mode, document_ids=document_ids, diversify=diversify)
                if exact is not None:
                    response['exact'] = exact
                return response
        client = self.llm
        if isinstance(client, OllamaClient):
            client = OllamaClient(client.config.model_copy(update={'timeout_seconds': 600.0}))
        response = rerank(client, question, candidates, limit=top_k,
                          document_language=document_language, seconds_per_extra_candidate=15)
        response['reranking']['cached'] = False
        response['retrieval'] = dict(mode=mode, document_ids=document_ids, diversify=diversify)
        if response['reranking']['status'] == 'applied':
            with self.lock:
                self.reranking_cache[cache_key] = deepcopy(response)
                if len(self.reranking_cache) > 32:
                    self.reranking_cache.popitem(last=False)
        if exact is not None:
            response['exact'] = exact
        return response

    def search(self, dossier_id, question, top_k):
        return self.search_analysis(dossier_id, question, top_k)['results']

    def original_pdf(self, document_id):
        return self.data_path / (document_id + '.original.pdf')

    @staticmethod
    def validate_original_pdf(text, stream):
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError

        starts = transcript_page_starts(text)
        if not starts:
            raise ValueError('La transcription doit contenir des titres « ## Page N » consécutifs depuis 1.')
        try:
            page_count = len(PdfReader(stream).pages)
        except PdfReadError as exc:
            raise ValueError('Le PDF original est illisible ou chiffré.') from exc
        if page_count != len(starts):
            raise ValueError('Le nombre de pages du PDF diffère de celui de la transcription.')
        return page_count

    def store_original_pdf(self, document_id, stream):
        path = self.original_pdf(document_id)
        stream.seek(0)
        if path.exists():
            if path.resolve() == path:
                with path.open('rb') as existing:
                    blocks = iter(lambda: stream.read(1024 * 1024), b'')
                    if all(existing.read(len(block)) == block for block in blocks) and not existing.read(1):
                        return
            raise ValueError('Un autre PDF original est déjà rattaché à cette transcription.')
        store_upload(path, stream)

    def attach_original_pdf(self, dossier_id, document_id, stream):
        with self.lock:
            self.require_dossier(dossier_id)
            source = self.source(dossier_id, document_id)
            if source['kind'] != 'text' or document_id not in self.jobs.documents(dossier_id):
                raise ValueError('Le rattachement requiert une transcription textuelle importée.')
            page_count = self.validate_original_pdf(source['text'], stream)
            self.store_original_pdf(document_id, stream)
            return {'page_count': page_count}

    def source(self, dossier_id, document_id, *, prefer_pdf=False):
        with Catalog(self.catalog_path, read_only=True) as catalog:
            doc = catalog.get_document(dossier_id, document_id)
        if doc is None:
            raise FileNotFoundError('Document absent de ce dossier.')
        path = Path(doc.source_path).resolve()
        if not (path.is_relative_to(ROOT / 'data') or path.is_relative_to(self.data_path)):
            raise ValueError('Source non autorisée.')
        if doc.source_kind == 'pdf':
            job = self.jobs.documents(dossier_id).get(document_id)
            if not job or path != self.data_path / (document_id + '.pdf') or not path.is_file():
                raise FileNotFoundError('PDF indisponible.')
            name = job['filename']
            # Document converti (bureautique, image) : le lecteur reçoit le PDF produit.
            if not name.lower().endswith('.pdf'):
                name = Path(name).stem + '.pdf'
            return dict(kind='pdf', path=path, name=name)
        if doc.source_kind == 'text':
            job = self.jobs.documents(dossier_id).get(document_id)
            if not job or path != self.data_path / (document_id + '.txt'):
                raise FileNotFoundError('Texte importé indisponible.')
            if prefer_pdf:
                original = self.original_pdf(document_id)
                if original.resolve() == original and original.is_file():
                    name = Path(job['filename']).stem.removesuffix(' - transcription') + '.pdf'
                    return dict(kind='pdf', path=original, name=name)
                return dict(kind='text')
            from text_extraction import decode_text
            return dict(kind='text', text=decode_text(path.read_bytes()), name=job['filename'])
        if path.suffix == '.json':
            from data_loader import load_field_records
            records = load_field_records(path)
            record = next((r for r in records if r.document_id == document_id and doc.source_locator == f'id={r.id}'), None)
            if record is None:
                raise ValueError('Référence JSON introuvable.')
            return dict(kind='text', text=record.value, name=f'{record.field_label} · {document_id}')
        return dict(kind='text', text=path.read_text(encoding='utf-8'), name=document_id)
