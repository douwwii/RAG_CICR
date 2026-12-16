"""API locale. Démarrage : uvicorn web.app:app --app-dir src --host 127.0.0.1."""
from contextlib import asynccontextmanager
import logging
from pathlib import Path
from threading import Lock
from time import monotonic
from urllib.request import urlopen
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi import Path as PathParam
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator, model_validator
from pypdf.errors import PyPdfError
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from catalog import DossierNotFoundError
from config import MAX_DOCUMENT_CHARACTERS, MAX_DOCUMENT_PAGES
from excerpt_translation import translate_excerpt
from segmentation_schemas import GenerationError
from text_extraction import InvalidUpload
from web.audio import is_audio
from web.folders import normalize_folder
from web.service import WebService
from web.chronology import register_routes as register_chronology_routes
from web.names import register_routes as register_names_routes
from web.document_analysis import (Resume, analysis_client, check_resume, dossier_sources, stream_analysis,
                                   summarize_findings, uploaded_source)
from web.management import ImportInProgressError
from web.general import GeneralQuestionError
from prompt_languages import DocumentLanguage
from web.workspace import register_routes as register_workspace_routes
from ollama_client import OllamaClient

SERVICE_PROBE_SECONDS = 15
SERVICE_PROBE_TIMEOUT = 3


def ollama_reachable(base_url):
    """Le serveur Ollama répond-il à la liste des modèles en moins de trois secondes ?"""
    try:
        with urlopen(base_url.rstrip('/') + '/api/tags', timeout=SERVICE_PROBE_TIMEOUT) as response:
            return response.status == 200
    except Exception:
        return False


class ServiceProbe:
    """État des services distants, au plus un appel réseau par URL et par période de cache.

    Indépendant du verrou du service : une sonde lente ne bloque ni recherche ni import.
    """

    def __init__(self):
        self.lock = Lock()
        self.cache = None

    def status(self, service):
        with self.lock:
            if self.cache and monotonic() - self.cache[0] < SERVICE_PROBE_SECONDS:
                return self.cache[1]
            from ocr import client as ocr_client
            targets = {}
            if isinstance(service.llm, OllamaClient):
                targets['analysis'] = service.llm.config
            targets['transcription'] = ocr_client().config
            reached = {}
            value = {}
            for name in ('analysis', 'transcription'):
                config = targets.get(name)
                if config is None:
                    value[name] = {'status': 'unknown', 'model': None}
                    continue
                if config.base_url not in reached:
                    reached[config.base_url] = ollama_reachable(config.base_url)
                value[name] = {'status': 'ok' if reached[config.base_url] else 'unreachable', 'model': config.model_name}
            self.cache = (monotonic(), value)
            return value


async def validate_pdf_upload(file):
    if await file.read(5) != b'%PDF-':
        raise HTTPException(415, 'Sélectionnez un véritable fichier PDF.')
    await file.seek(0)


class OCREdit(BaseModel):
    destination: str | None = Field(default=None, min_length=1, max_length=100)
    pages: list[str] | None = Field(default=None, max_length=MAX_DOCUMENT_PAGES)
    image_descriptions: list[str] | None = Field(default=None, max_length=MAX_DOCUMENT_PAGES)
    publish: bool = False
    retry: bool = False
    retry_page: int | None = Field(default=None, ge=1, le=MAX_DOCUMENT_PAGES)


class AudioEdition(BaseModel):
    revision: str = Field(min_length=1, max_length=50)
    edits: dict[int, str] = Field(default_factory=dict, max_length=20000)
    reviewed: bool


class IgnoredFile(BaseModel):
    path: str = Field(min_length=1, max_length=1000)
    reason: str = Field(min_length=1, max_length=300)


class DuplicateFile(BaseModel):
    path: str = Field(min_length=1, max_length=1000)
    document_id: str = Field(min_length=1, max_length=100)


class ImportReport(BaseModel):
    root: str = Field(min_length=1, max_length=1000)
    ignored: list[IgnoredFile] = Field(default_factory=list, max_length=2000)
    duplicates: list[DuplicateFile] = Field(default_factory=list, max_length=2000)


class PageEdit(BaseModel):
    transcription: str | None = Field(default=None, max_length=MAX_DOCUMENT_CHARACTERS)
    image_description: str | None = Field(default=None, max_length=2000)  # ocr.MAX_IMAGE_DESCRIPTION_LENGTH
    reviewed: bool | None = None


class SearchRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=100, strict=True)
    candidate_k: int | None = Field(default=None, ge=1, le=100, strict=True)
    diversify: bool = Field(default=False, strict=True)
    analysis: bool = Field(default=True, strict=True)
    mode: Literal['semantic', 'exact', 'semantic_exact'] = 'semantic'
    document_ids: list[str] | None = Field(default=None, max_length=200)
    # Sous-dossier et descendants ; vide ou absent : tout le dossier.
    folder: str | None = Field(default=None, max_length=3000)
    # Mot exact seulement : pagination des passages (top_k par page) et recherche en début de mot.
    offset: int = Field(default=0, ge=0, le=10_000_000, strict=True)
    prefix: bool = Field(default=False, strict=True)

    @field_validator('question')
    @classmethod
    def question_not_blank(cls, value):
        if not value.strip():
            raise ValueError('La question est vide.')
        return value

    @model_validator(mode='after')
    def exact_options(self):
        if self.mode != 'exact' and (self.offset or self.prefix):
            raise ValueError('offset et prefix ne valent que pour le mode exact.')
        return self


class GeneralQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    language: DocumentLanguage = 'en'


class ExcerptTranslationRequest(BaseModel):
    text: str = Field(min_length=1, max_length=60_000)
    language: DocumentLanguage

    @field_validator('text')
    @classmethod
    def text_not_blank(cls, value):
        if not value.strip():
            raise ValueError('L’extrait est vide.')
        return value


class SummaryFinding(BaseModel):
    ref: int = Field(ge=1)
    document: str = Field(max_length=300)
    relevance: Literal['direct', 'related']
    description: str = Field(min_length=1, max_length=1000)
    quote: str = Field(max_length=5000)


class SummaryRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    language: DocumentLanguage = 'en'
    findings: list[SummaryFinding] = Field(min_length=1, max_length=2000)

    @model_validator(mode='after')
    def refs_unique(self):
        if len({item.ref for item in self.findings}) != len(self.findings):
            raise ValueError('Les renvois des constats doivent être uniques.')
        if not self.question.strip():
            raise ValueError('La question est vide.')
        return self


class DossierName(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    document_language: DocumentLanguage | None = None

    @field_validator('title')
    @classmethod
    def clean_title(cls, value):
        if not value.strip():
            raise ValueError('Nom vide.')
        return value.strip()


class DossierUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    archived: bool | None = None
    document_language: DocumentLanguage | None = None


class DocumentMove(BaseModel):
    destination: str = Field(min_length=1, max_length=100)


def folder_path(value, *, root=True):
    path = normalize_folder(value)
    if not root and not path:
        raise ValueError('Nommez le sous-dossier.')
    return path


class FolderCreate(BaseModel):
    path: str = Field(max_length=3000)

    @field_validator('path')
    @classmethod
    def valid_path(cls, value):
        return folder_path(value, root=False)


class FolderRename(FolderCreate):
    new_path: str = Field(max_length=3000)

    @field_validator('new_path')
    @classmethod
    def valid_new_path(cls, value):
        return folder_path(value, root=False)


class DocumentFolder(BaseModel):
    folder: str = Field(max_length=3000)

    @field_validator('folder')
    @classmethod
    def valid_folder(cls, value):
        return folder_path(value)


def create_app(factory=WebService):
    @asynccontextmanager
    async def lifespan(app):
        app.state.service = factory()
        try:
            yield
        finally:
            app.state.service.close()

    app = FastAPI(title='SPOC · Recherche documentaire', version='0.1.0', lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', 'testserver'])

    @app.middleware('http')
    async def local_requests(request, call_next):
        origin = request.headers.get('origin')
        if request.method not in {'GET', 'HEAD', 'OPTIONS'} and origin and origin not in {
            'http://127.0.0.1:5173', 'http://localhost:5173', 'http://127.0.0.1:8000', 'http://localhost:8000',
        }:
            return JSONResponse(status_code=403, content={'detail': 'Origine non autorisée.'})
        response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Cache-Control'] = 'no-store'
        response.headers['Referrer-Policy'] = 'no-referrer'
        return response

    @app.exception_handler(DossierNotFoundError)
    async def unknown_dossier(request, exc):
        return JSONResponse(status_code=404, content={'detail': 'Dossier introuvable.'})

    @app.exception_handler(FileNotFoundError)
    async def unknown_file(request, exc):
        return JSONResponse(status_code=404, content={'detail': 'Source introuvable dans ce dossier.'})

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request, exc):
        return JSONResponse(status_code=422, content={'detail': 'Données invalides : vérifiez la question, le fichier et les paramètres.'})

    @app.exception_handler(ImportInProgressError)
    async def busy_document(request, exc):
        return JSONResponse(status_code=409, content={'detail': str(exc)})

    @app.exception_handler(GeneralQuestionError)
    async def general_question_failed(request, exc):
        # Message explicite (Qwen occupé, synthèse absente…), jamais le 400 générique ci-dessous.
        return JSONResponse(status_code=exc.status, content={'detail': str(exc)})

    @app.exception_handler(ValueError)
    async def invalid_operation(request, exc):
        logging.getLogger(__name__).warning('Opération refusée : %s', exc)
        return JSONResponse(status_code=400, content={'detail': 'Opération impossible. Vérifiez les données et la configuration du serveur.'})

    @app.exception_handler(Exception)
    async def unexpected(request, exc):
        logging.getLogger(__name__).exception('Erreur API', exc_info=exc)
        return JSONResponse(status_code=500, content={'detail': 'Le serveur a rencontré une erreur. Consultez son journal.'})

    @app.get('/api/health')
    def health(request: Request):
        config = request.app.state.service.index_config
        return {'status': 'ok', 'prototype': True,
                'retrieval': {'model': config.embedding.model_name,
                              'preparation': 'contexte_coherent' if config.coherent else 'historique'},
                'reranking': {'enabled': True, 'candidate_limit': request.app.state.service.rerank_candidates}}

    probe = ServiceProbe()

    @app.get('/api/health/services')
    def health_services(request: Request):
        return probe.status(request.app.state.service)

    @app.get('/api/dossiers')
    def dossiers(request: Request):
        return request.app.state.service.dossiers()

    @app.delete('/api/dossiers/{dossier_id}')
    def delete_dossier(dossier_id: str, request: Request, confirmed: bool = False):
        if not confirmed:
            raise HTTPException(400, 'Confirmez explicitement la suppression.')
        request.app.state.service.delete(dossier_id)
        return {'ok': True}

    @app.delete('/api/dossiers/{dossier_id}/documents/{document_id}')
    def delete_document(dossier_id: str, document_id: str, request: Request, confirmed: bool = False):
        if not confirmed:
            raise HTTPException(400, 'Confirmez explicitement la suppression.')
        request.app.state.service.delete(dossier_id, document_id)
        return {'ok': True}

    @app.post('/api/dossiers', status_code=201)
    def create_dossier(body: DossierName, request: Request):
        return request.app.state.service.create_dossier(body.title, body.document_language)

    @app.patch('/api/dossiers/{dossier_id}')
    def update_dossier(dossier_id: str, body: DossierUpdate, request: Request):
        request.app.state.service.update_dossier(dossier_id, **body.model_dump(exclude_unset=True))
        return {'ok': True}

    @app.get('/api/dossiers/{dossier_id}/folders')
    def folders(dossier_id: str, request: Request):
        return {'folders': request.app.state.service.folders(dossier_id)}

    @app.post('/api/dossiers/{dossier_id}/folders', status_code=201)
    def create_folder(dossier_id: str, body: FolderCreate, request: Request):
        return {'folders': request.app.state.service.create_folder(dossier_id, body.path)}

    @app.patch('/api/dossiers/{dossier_id}/folders')
    def rename_folder(dossier_id: str, body: FolderRename, request: Request):
        return {'folders': request.app.state.service.rename_folder(dossier_id, body.path, body.new_path)}

    @app.delete('/api/dossiers/{dossier_id}/folders')
    def delete_folder(dossier_id: str, path: str, request: Request):
        try:
            path = folder_path(path, root=False)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {'folders': request.app.state.service.delete_folder(dossier_id, path)}

    @app.post('/api/dossiers/{dossier_id}/documents/{document_id}/folder')
    def document_folder(dossier_id: str, document_id: str, body: DocumentFolder, request: Request):
        request.app.state.service.set_document_folder(dossier_id, document_id, body.folder)
        return {'ok': True}

    @app.post('/api/dossiers/{dossier_id}/documents/{document_id}/move')
    def move_document(dossier_id: str, document_id: str, body: DocumentMove, request: Request):
        request.app.state.service.move_document(dossier_id, document_id, body.destination)
        return {'ok': True}

    @app.get('/api/dossiers/{dossier_id}/documents')
    def documents(dossier_id: str, request: Request):
        return request.app.state.service.documents(dossier_id)

    @app.get('/api/dossiers/{dossier_id}/overview')
    def overview(dossier_id: str, request: Request):
        return request.app.state.service.general.overview(dossier_id)

    @app.get('/api/dossiers/{dossier_id}/overview/sources/{reference}')
    def overview_source(dossier_id: str, reference: str, request: Request):
        return request.app.state.service.general.source(dossier_id, reference)

    @app.post('/api/dossiers/{dossier_id}/overview')
    def prepare_overview(dossier_id: str, request: Request):
        return request.app.state.service.general.overview(dossier_id, prepare=True)

    @app.post('/api/document-analysis')
    async def document_analysis(
        request: Request,
        question: str = Form(min_length=1, max_length=2000),
        language: DocumentLanguage = Form('en'),
        dossier_id: str | None = Form(None),
        document_id: str | None = Form(None),
        file: UploadFile | None = File(None),
        resume: str | None = Form(None, max_length=1_000_000),
    ):
        service = request.app.state.service
        local_source = None
        try:
            if not question.strip() or (file is None and not (dossier_id and document_id)) or (
                file is not None and (dossier_id is not None or document_id is not None)
            ):
                raise HTTPException(422, 'Indiquez une question et une seule source.')
            # Sans index, aucune section ne peut être choisie : un dépôt direct est lu en entier.
            try:
                resumed = Resume.model_validate_json(resume) if resume is not None else None
            except ValueError as exc:
                raise HTTPException(422, 'Reprise invalide.') from exc
            if file is not None:
                try:
                    source, kind = await run_in_threadpool(uploaded_source, file.filename or '', file.file)
                except (ValueError, PyPdfError) as exc:
                    detail = str(exc) if isinstance(exc, ValueError) else 'PDF illisible.'
                    raise HTTPException(422, detail) from exc
                sources, original, indexed = [source], False, False
                local_source = {'kind': kind, 'text': source.text if kind == 'text' else None}
            else:
                try:
                    sources, original, indexed = await run_in_threadpool(
                        dossier_sources, service, dossier_id, document_id)
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from exc
        finally:
            if file is not None:
                await file.close()
        if not sources:
            raise HTTPException(422, 'La pièce ne contient aucun texte exploitable.')
        if resumed is not None:
            try:
                check_resume(sources, resumed)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc

        stream = stream_analysis(service, dossier_id if indexed else None, document_id, sources,
                                 question, language, local_source, original, resumed)
        return StreamingResponse(stream, media_type='application/x-ndjson',
                                 headers={'X-Accel-Buffering': 'no'})

    @app.post('/api/document-analysis/summary')
    async def document_analysis_summary(body: SummaryRequest, request: Request):
        # Requête interactive, comme la lecture : elle ne cède pas la place à la préparation du dossier.
        client = analysis_client(request.app.state.service.llm)
        try:
            summary = await summarize_findings(client, body.question, body.language,
                                               [item.model_dump() for item in body.findings],
                                               stopped=request.is_disconnected)
        except (GenerationError, ValueError):
            raise HTTPException(502, 'Synthèse indisponible.') from None
        # Client parti entre deux étapes : personne ne lira la réponse.
        return summary if summary is not None else Response(status_code=204)

    @app.post('/api/dossiers/{dossier_id}/general/questions')
    def general_question(dossier_id: str, body: GeneralQuestion, request: Request):
        return request.app.state.service.general.answer(dossier_id, body.question, body.language)

    @app.post('/api/dossiers/{dossier_id}/search')
    def search(dossier_id: str, body: SearchRequest, request: Request):
        return request.app.state.service.search_analysis(dossier_id, body.question, body.top_k,
                                                         candidate_k=body.candidate_k,
                                                         mode=body.mode, document_ids=body.document_ids,
                                                         diversify=body.diversify, analysis=body.analysis,
                                                         folder=body.folder,
                                                         **(dict(offset=body.offset, prefix=body.prefix)
                                                            if body.mode == 'exact' else {}))

    @app.post('/api/excerpt-translation')
    def excerpt_translation(body: ExcerptTranslationRequest, request: Request):
        service = request.app.state.service
        try:
            return translate_excerpt(service.llm, body.text, body.language)
        except (GenerationError, ValueError):
            raise HTTPException(502, 'Traduction de l’extrait indisponible.') from None

    @app.post('/api/dossiers/{dossier_id}/excerpt-translation')
    def dossier_excerpt_translation(dossier_id: str, body: ExcerptTranslationRequest, request: Request):
        request.app.state.service.require_dossier(dossier_id, allow_archived=True)
        return excerpt_translation(body, request)

    @app.post('/api/dossiers/{dossier_id}/ocr-imports', status_code=202)
    async def ocr_upload(dossier_id: str, request: Request, file: UploadFile = File(...)):
        try:
            name = Path((file.filename or '').replace('\\', '/')).name[:160]
            if not name.lower().endswith('.pdf'):
                raise HTTPException(415, 'Sélectionnez un véritable fichier PDF.')
            await validate_pdf_upload(file)
            return await run_in_threadpool(request.app.state.service.submit,
                                          dossier_id, name, file.file, ocr=True)
        finally:
            await file.close()

    @app.get('/api/dossiers/{dossier_id}/documents/{document_id}/ocr')
    def ocr_get(dossier_id: str, document_id: str, request: Request):
        return request.app.state.service.ocr_state(dossier_id, document_id)

    @app.put('/api/dossiers/{dossier_id}/documents/{document_id}/ocr')
    def ocr_edit(dossier_id: str, document_id: str, body: OCREdit, request: Request):
        return request.app.state.service.edit_ocr(dossier_id, document_id, **body.model_dump())

    @app.get('/api/dossiers/{dossier_id}/ingestion')
    def ingestion(dossier_id: str, request: Request):
        return request.app.state.service.ingestion(dossier_id)

    @app.get('/api/dossiers/{dossier_id}/import-reports')
    def import_reports(dossier_id: str, request: Request):
        return request.app.state.service.import_reports(dossier_id)

    @app.post('/api/dossiers/{dossier_id}/import-reports', status_code=201)
    def save_import_report(dossier_id: str, body: ImportReport, request: Request):
        report = body.model_dump()
        return request.app.state.service.save_import_report(dossier_id, report['root'], report['ignored'],
                                                            report['duplicates'])

    @app.get('/api/dossiers/{dossier_id}/documents/{document_id}/pages')
    def piece_pages(dossier_id: str, document_id: str, request: Request):
        return request.app.state.service.pages(dossier_id, document_id)

    @app.put('/api/dossiers/{dossier_id}/documents/{document_id}/ocr/pages/{page}')
    def piece_page_edit(dossier_id: str, document_id: str, body: PageEdit, request: Request,
                        page: int = PathParam(ge=1, le=MAX_DOCUMENT_PAGES)):
        return request.app.state.service.edit_page(dossier_id, document_id, page, **body.model_dump())

    @app.post('/api/dossiers/{dossier_id}/documents/{document_id}/ocr/publish', status_code=202)
    def piece_publish(dossier_id: str, document_id: str, request: Request):
        return request.app.state.service.publish_drafts(dossier_id, document_id)

    @app.post('/api/dossiers/{dossier_id}/documents/{document_id}/audio/publish', status_code=202)
    def audio_publish(dossier_id: str, document_id: str, body: AudioEdition, request: Request):
        return request.app.state.service.publish_audio(dossier_id, document_id, **body.model_dump())

    @app.post('/api/dossiers/{dossier_id}/documents/{document_id}/ocr/pages/{page}/retry', status_code=202)
    def piece_page_retry(dossier_id: str, document_id: str, request: Request,
                         page: int = PathParam(ge=1, le=MAX_DOCUMENT_PAGES)):
        return request.app.state.service.retry_page(dossier_id, document_id, page)

    @app.post('/api/dossiers/{dossier_id}/imports', status_code=202)
    async def upload(dossier_id: str, request: Request, response: Response, file: UploadFile = File(...),
                     original_pdf: UploadFile | None = File(None), folder: str = Form('', max_length=3000)):
        try:
            try:
                folder = folder_path(folder)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
            name = Path((file.filename or '').replace('\\', '/')).name
            name = ''.join(c for c in name if c.isprintable())[:160]
            if original_pdf is not None:
                await validate_pdf_upload(original_pdf)
            try:
                result = await run_in_threadpool(request.app.state.service.submit, dossier_id, name, file.file,
                                               original=original_pdf.file if original_pdf is not None else None,
                                               folder=folder)
            except InvalidUpload as exc:
                raise HTTPException(415, str(exc)) from exc
            except ValueError as exc:
                if original_pdf is None:
                    raise
                raise HTTPException(400, str(exc)) from exc
            if result['duplicate']:
                response.status_code = 200
            return result
        finally:
            await file.close()
            if original_pdf is not None:
                await original_pdf.close()

    @app.post('/api/dossiers/{dossier_id}/documents/{document_id}/retry', status_code=202)
    def retry_import(dossier_id: str, document_id: str, request: Request):
        service = request.app.state.service
        document = next((doc for doc in service.require_dossier(dossier_id)
                         if doc.document_id == document_id), None)
        if document is None:
            raise FileNotFoundError('Document absent de ce dossier.')
        job = service.jobs.documents(dossier_id).get(document_id)
        if not job:
            raise HTTPException(415, 'Seuls les documents importés peuvent être retraités.')
        if is_audio(job['filename']):
            original = service.converted_source(document_id)
            if original is None:
                raise FileNotFoundError('Enregistrement original indisponible.')
            with original.open('rb') as stream:
                return service.submit(dossier_id, job['filename'], stream)
        source = service.source(dossier_id, document_id)
        with Path(document.source_path).open('rb') as stream:
            return service.submit(dossier_id, source['name'], stream)

    @app.post('/api/jobs/{job_id}/stop')
    def stop_ocr(job_id: str, request: Request):
        return request.app.state.service.stop_ocr(job_id)

    @app.post('/api/jobs/{job_id}/resume', status_code=202)
    def resume_ocr(job_id: str, request: Request):
        return request.app.state.service.resume_ocr(job_id)

    @app.post('/api/jobs/{job_id}/index-partial', status_code=202)
    def index_partial(job_id: str, request: Request):
        return request.app.state.service.index_partial(job_id)

    @app.get('/api/jobs/{job_id}')
    def job(job_id: str, request: Request):
        service = request.app.state.service
        result = service.jobs.get(job_id)
        if result is None:
            raise HTTPException(404, 'Traitement introuvable.')
        service.require_dossier(result['dossier_id'])
        return service.jobs.public(result)

    @app.get('/api/dossiers/{dossier_id}/documents/{document_id}/source')
    def source(dossier_id: str, document_id: str, request: Request, original_pdf: bool = False):
        result = request.app.state.service.source(dossier_id, document_id, prefer_pdf=original_pdf)
        if result['kind'] == 'pdf':
            return {'kind': 'pdf', 'name': result['name']}
        if original_pdf:
            raise HTTPException(404, 'PDF indisponible.')
        return result

    @app.post('/api/dossiers/{dossier_id}/documents/{document_id}/original-pdf', status_code=201)
    async def attach_original_pdf(dossier_id: str, document_id: str, request: Request,
                                  file: UploadFile = File(...)):
        try:
            await validate_pdf_upload(file)
            try:
                return await run_in_threadpool(request.app.state.service.attach_original_pdf,
                                               dossier_id, document_id, file.file)
            except ValueError as exc:
                raise HTTPException(400, str(exc)) from exc
        finally:
            await file.close()

    @app.get('/api/dossiers/{dossier_id}/documents/{document_id}/file')
    def file(dossier_id: str, document_id: str, request: Request):
        result = request.app.state.service.source(dossier_id, document_id, prefer_pdf=True)
        if result['kind'] != 'pdf':
            raise HTTPException(415, 'Cette source est un document texte.')
        return FileResponse(result['path'], media_type='application/pdf', filename=result['name'], content_disposition_type='inline')

    @app.get('/api/dossiers/{dossier_id}/documents/{document_id}/source-file')
    def source_file(dossier_id: str, document_id: str, request: Request):
        """Fichier d'origine d'une pièce convertie (bureautique, image ou audio)."""
        service = request.app.state.service
        service.require_dossier(dossier_id, allow_archived=True)
        job = service.jobs.documents(dossier_id).get(document_id)
        original = service.converted_source(document_id) if job else None
        if original is None:
            raise HTTPException(404, 'Fichier d’origine indisponible.')
        name = Path(job['filename']).name
        return FileResponse(original, filename=name if name.lower().endswith(original.suffix) else name + original.suffix)

    @app.get('/api/dossiers/{dossier_id}/documents/{document_id}/audio')
    def audio_playback(dossier_id: str, document_id: str, request: Request):
        path = request.app.state.service.audio_playback(dossier_id, document_id)
        return FileResponse(path, media_type='audio/mpeg')

    @app.get('/api/dossiers/{dossier_id}/documents/{document_id}/audio/transcript.txt')
    def audio_text(dossier_id: str, document_id: str, request: Request):
        source = request.app.state.service.source(dossier_id, document_id)
        if not source.get('audio'):
            raise FileNotFoundError('Transcription audio indisponible.')

        def timestamp(ms):
            hours, remaining = divmod(ms, 3600000)
            minutes, remaining = divmod(remaining, 60000)
            seconds, fraction = divmod(remaining, 1000)
            return f'{hours:02}:{minutes:02}:{seconds:02}.{fraction:03}'

        text = '\n\n'.join(f"[{timestamp(cue['start_ms'])} → {timestamp(cue['end_ms'])}] {cue['text']}"
                           for cue in source['audio']['cues'] if cue['text'])
        return PlainTextResponse(text + '\n')

    register_chronology_routes(app)
    register_names_routes(app)
    register_workspace_routes(app)
    return app


app = create_app()
