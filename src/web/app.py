"""API locale. Démarrage : uvicorn web.app:app --app-dir src --host 127.0.0.1."""
from contextlib import asynccontextmanager
import logging
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from catalog import DossierNotFoundError
from excerpt_translation import translate_excerpt
from segmentation_schemas import GenerationError
from web.service import WebService
from web.management import ImportInProgressError
from prompt_languages import DocumentLanguage

MAX_UPLOAD = 20 * 1024 * 1024
import os
MAX_OCR_UPLOAD = int(os.environ.get('SPOC_OCR_MAX_MIB', '100')) * 1024 * 1024


async def validate_original_upload(file):
    if file.size is None or file.size > MAX_OCR_UPLOAD:
        raise HTTPException(413, 'PDF original trop volumineux.')
    if await file.read(5) != b'%PDF-':
        raise HTTPException(415, 'Sélectionnez un véritable fichier PDF.')
    await file.seek(0)


class OCREdit(BaseModel):
    destination: str | None = Field(default=None, min_length=1, max_length=100)
    pages: list[str] | None = Field(default=None, max_length=1000)
    image_descriptions: list[str] | None = Field(default=None, max_length=1000)
    publish: bool = False
    retry: bool = False
    retry_page: int | None = Field(default=None, ge=1, le=1000)


class SearchRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=100, strict=True)
    candidate_k: int | None = Field(default=None, ge=1, le=100, strict=True)
    diversify: bool = Field(default=False, strict=True)
    mode: Literal['semantic'] = 'semantic'
    document_ids: list[str] | None = Field(default=None, max_length=200)

    @field_validator('question')
    @classmethod
    def question_not_blank(cls, value):
        if not value.strip():
            raise ValueError('La question est vide.')
        return value


class GeneralQuestion(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    language: DocumentLanguage = 'fr'


class ExcerptTranslationRequest(BaseModel):
    text: str = Field(min_length=1, max_length=60_000)
    language: DocumentLanguage

    @field_validator('text')
    @classmethod
    def text_not_blank(cls, value):
        if not value.strip():
            raise ValueError('L’extrait est vide.')
        return value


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
        if request.method == 'POST' and request.url.path.endswith(('/imports', '/ocr-imports', '/original-pdf')):
            size = request.headers.get('content-length', '')
            limit = MAX_OCR_UPLOAD + (MAX_UPLOAD if request.url.path.endswith('/imports') else 0)
            if not size.isdigit() or int(size) > limit + 1024 * 1024:
                return JSONResponse(status_code=413, content={'detail': 'Fichier trop volumineux ou taille de requête absente.'})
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

    @app.post('/api/dossiers/{dossier_id}/general/questions')
    def general_question(dossier_id: str, body: GeneralQuestion, request: Request):
        return request.app.state.service.general.answer(dossier_id, body.question, body.language)

    @app.post('/api/dossiers/{dossier_id}/search')
    def search(dossier_id: str, body: SearchRequest, request: Request):
        return request.app.state.service.search_analysis(dossier_id, body.question, body.top_k,
                                                         candidate_k=body.candidate_k,
                                                         mode=body.mode, document_ids=body.document_ids,
                                                         diversify=body.diversify)

    @app.post('/api/dossiers/{dossier_id}/excerpt-translation')
    def excerpt_translation(dossier_id: str, body: ExcerptTranslationRequest, request: Request):
        service = request.app.state.service
        service.require_dossier(dossier_id, allow_archived=True)
        try:
            return translate_excerpt(service.llm, body.text, body.language)
        except (GenerationError, ValueError):
            raise HTTPException(502, 'Traduction de l’extrait indisponible.') from None

    @app.post('/api/dossiers/{dossier_id}/ocr-imports', status_code=202)
    async def ocr_upload(dossier_id: str, request: Request, file: UploadFile = File(...)):
        try:
            content = await file.read(MAX_OCR_UPLOAD + 1)
            name = Path((file.filename or '').replace('\\', '/')).name[:160]
            if not name.lower().endswith('.pdf') or not content.startswith(b'%PDF-'):
                raise HTTPException(415, 'Sélectionnez un véritable fichier PDF.')
            if len(content) > MAX_OCR_UPLOAD:
                raise HTTPException(413, 'PDF trop volumineux pour OCR.')
            from starlette.concurrency import run_in_threadpool
            return await run_in_threadpool(request.app.state.service.submit,
                                          dossier_id, name, content, ocr=True)
        finally:
            await file.close()

    @app.get('/api/dossiers/{dossier_id}/documents/{document_id}/ocr')
    def ocr_get(dossier_id: str, document_id: str, request: Request):
        return request.app.state.service.ocr_state(dossier_id, document_id)

    @app.put('/api/dossiers/{dossier_id}/documents/{document_id}/ocr')
    def ocr_edit(dossier_id: str, document_id: str, body: OCREdit, request: Request):
        return request.app.state.service.edit_ocr(dossier_id, document_id, **body.model_dump())

    @app.post('/api/dossiers/{dossier_id}/imports', status_code=202)
    async def upload(dossier_id: str, request: Request, response: Response, file: UploadFile = File(...),
                     original_pdf: UploadFile | None = File(None)):
        try:
            content = await file.read(MAX_UPLOAD + 1)
            name = Path((file.filename or '').replace('\\', '/')).name
            name = ''.join(c for c in name if c.isprintable())[:160]
            if len(content) > MAX_UPLOAD:
                raise HTTPException(413, 'Le fichier dépasse la limite de 20 Mo.')
            from text_extraction import import_kind
            try:
                import_kind(name, content)
            except ValueError as exc:
                raise HTTPException(415, str(exc)) from exc
            # L’écriture et l’enregistrement ne bloquent pas la boucle HTTP.
            from starlette.concurrency import run_in_threadpool
            if original_pdf is not None:
                await validate_original_upload(original_pdf)
            try:
                result = await run_in_threadpool(request.app.state.service.submit, dossier_id, name, content,
                                               original=original_pdf.file if original_pdf is not None else None)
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
        service.require_dossier(dossier_id)
        source = service.source(dossier_id, document_id)
        from catalog import Catalog
        with Catalog(service.catalog_path, read_only=True) as catalog:
            document = catalog.get_document(dossier_id, document_id)
        if document_id not in service.jobs.documents(dossier_id):
            raise HTTPException(415, 'Seuls les documents importés peuvent être retraités.')
        return service.submit(dossier_id, source['name'], Path(document.source_path).read_bytes())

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
            await validate_original_upload(file)
            from starlette.concurrency import run_in_threadpool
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

    return app


app = create_app()
