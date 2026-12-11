"""OCR Inkling : sources durables indépendantes de la génération d'index."""
import base64
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from pydantic import BaseModel, ConfigDict, Field, StrictStr
from pypdf import PdfReader
from config import MAX_DOCUMENT_CHARACTERS, MAX_DOCUMENT_PAGES, ROOT, OllamaConfig
from file_storage import sha256_stream
from ollama_client import OllamaClient
from pdf_extraction import ExtractedPDF, PageSpan
from prompt_languages import language_name


MAX_IMAGE_DESCRIPTION_LENGTH = 2000
PROMPT_FILE = 'prompts/ocr/v4-english.txt'


class OCRPage(BaseModel):
    model_config = ConfigDict(extra='forbid')
    transcription: StrictStr
    observations: StrictStr
    image_description: StrictStr = Field(default='', max_length=MAX_IMAGE_DESCRIPTION_LENGTH)


@dataclass(frozen=True)
class ExtractedOCR(ExtractedPDF):
    image_descriptions: list[tuple[int, str]]


def parse_page(raw, *, require_description=False):
    if not isinstance(raw, str):
        raise ValueError('Réponse OCR sans texte.')
    # Tolérer aussi un JSON valide si le modèle choisit spontanément ce format.
    if raw.lstrip().startswith('{'):
        page = OCRPage.model_validate_json(raw)
    else:
        sections = re.split(
            r"^##[ \t]+(Transcription|Observations|Image descriptions|Descriptions d[’']image)[ \t]*\r?$",
            raw, flags=re.MULTILINE,
        )
        # Intitulé anglais du prompt actuel ; l'intitulé français des transcriptions antérieures reste lu.
        headings = ['Image descriptions' if heading.startswith('Descriptions') else heading
                    for heading in sections[1::2]]
        expected = ['Transcription', 'Observations']
        if sections[0].strip() or headings not in (expected, expected + ['Image descriptions']):
            raise ValueError('Réponse OCR invalide : sections absentes ou dans le mauvais ordre.')
        fields = dict(zip(
            ('transcription', 'observations', 'image_description'),
            (section.strip() for section in sections[2::2]),
        ))
        page = OCRPage.model_validate(fields)
    if require_description and 'image_description' not in page.model_fields_set:
        raise ValueError('Réponse OCR incomplète : section des descriptions d’image absente.')
    return page


def save(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def sidecar(pdf):
    return Path(pdf).with_suffix('.ocr.json')


def client():
    return OllamaClient(OllamaConfig(
        base_url=os.environ.get('SPOC_OCR_URL', 'http://127.0.0.1:11435'),
        model_name=os.environ.get('SPOC_OCR_MODEL', 'inkling-2-mini:26b-a5b-nvfp4'),
        timeout_seconds=None, num_predict=-1, think=False))


def transcribe(pdf, progress, *, transport=None, renderer=None, language=None):
    """Transcrit le PDF page par page ; les descriptions d'image sont rédigées dans `language`
    (langue du dossier), en anglais si elle n'est pas définie."""
    pdf = Path(pdf)
    path = sidecar(pdf)
    state = json.loads(path.read_text(encoding='utf-8'))
    llm = transport or client()
    models = llm.installed_models()
    digest = models.get(llm.config.model_name)
    if not digest:
        raise ValueError('Modèle Inkling absent. Vérifiez le tunnel et SPOC_OCR_MODEL.')
    prompt = (ROOT / PROMPT_FILE).read_text(encoding='utf-8').replace('{language}', language_name(language))
    with pdf.open('rb') as stream:
        reader = PdfReader(stream)
        if reader.is_encrypted or not 1 <= len(reader.pages) <= MAX_DOCUMENT_PAGES:
            raise ValueError('PDF protégé ou nombre de pages invalide.')
        page_count = len(reader.pages)
        pdf_digest = sha256_stream(stream)
    fingerprint_inputs = [pdf_digest, digest,
        prompt, llm.config.model_dump(), 'pdftoppm-200dpi-scale2400-v1']
    fingerprint = sha256(json.dumps(fingerprint_inputs, sort_keys=True).encode()).hexdigest()
    # Retirer le plafond ne change pas les pages déjà terminées. Vérifier aussi
    # l'ancienne empreinte pour conserver les contrôles du PDF, modèle et prompt.
    if llm.config.num_predict == -1:
        capped_inputs = list(fingerprint_inputs)
        capped_inputs[3] = dict(fingerprint_inputs[3], num_predict=16384)
        capped_fingerprint = sha256(json.dumps(capped_inputs, sort_keys=True).encode()).hexdigest()
        if state.get('fingerprint') == capped_fingerprint:
            state['fingerprint'] = fingerprint
    if state.get('fingerprint') != fingerprint:
        if state.get('pages'):
            state.setdefault('previous_runs', []).append({k: v for k, v in state.items() if k != 'previous_runs'})
        state.update(pages=[], fingerprint=fingerprint, revisions=[], approved=None)
        state.pop('retry_page', None)
    state.update(model=llm.config.model_name, model_digest=digest, prompt=prompt,
                 page_count=page_count, config=llm.config.model_dump())
    if len(state['pages']) > page_count:
        raise ValueError('Checkpoint OCR incohérent.')
    for number, page in enumerate(state['pages'], 1):
        if page.get('page') != number:
            raise ValueError('Ordre des pages OCR invalide.')
        OCRPage.model_validate({k: v for k, v in page.items() if k not in ('page', 'raw')})
    save(path, state)
    numbers = ([state['retry_page']] if state.get('retry_page') else
               range(len(state['pages']) + 1, page_count + 1))
    for number in numbers:
        progress(f'OCR : {number}/{page_count}')
        with TemporaryDirectory(prefix='sillage-ocr-') as directory:
            target = Path(directory) / 'page'
            if renderer:
                image = renderer(pdf, number)
            else:
                subprocess.run(['pdftoppm', '-f', str(number), '-l', str(number), '-r', '200',
                    '-scale-to', '2400', '-singlefile', '-png', str(pdf), str(target)],
                    check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                image = target.with_suffix('.png').read_bytes()
            response = llm._request('/api/chat', dict(model=llm.config.model_name,
                # Laisser le modèle produire du texte libre : le JSON peut
                # déclencher une boucle d'espaces avec Inkling/MLX.
                stream=False, think=False,
                options=dict(temperature=0, num_predict=llm.config.num_predict), messages=[
                    dict(role='system', content=prompt),
                    dict(role='user', content=f'Physical page {number}.',
                         images=[base64.b64encode(image).decode()])]))
        if response.get('done') is not True or response.get('done_reason') == 'length':
            raise ValueError('Réponse OCR incomplète. Réessayez cette page.')
        raw = response.get('message', {}).get('content')
        page = parse_page(raw, require_description=True)
        result = dict(page=number, **page.model_dump(), raw=raw)
        if number <= len(state['pages']):
            state['revisions'].append(dict(page=number, previous=state['pages'][number - 1]))
            state['pages'][number - 1] = result
        else:
            state['pages'].append(result)
        state.pop('retry_page', None)
        save(path, state)
    return state


def extracted(pdf):
    state = json.loads(sidecar(pdf).read_text(encoding='utf-8'))
    approved = state.get('approved')
    if not approved or len(approved) != state['page_count']:
        raise ValueError('Transcription OCR non approuvée.')
    parts, spans, descriptions, cursor = [], [], [], 0
    for number, page in enumerate(approved, 1):
        part = page['transcription'] + '\n\n'
        spans.append(PageSpan(number, cursor, cursor + len(part)))
        cursor += len(part)
        parts.append(part)
        for paragraph in re.split(r'\n[ \t\r]*\n', page.get('image_description', '')):
            if description := paragraph.strip():
                descriptions.append((number, description))
    text = ''.join(parts)
    if len(text) > MAX_DOCUMENT_CHARACTERS:
        raise ValueError('Transcription trop longue.')
    if not text.strip() and not descriptions:
        raise ValueError('Aucune transcription ni description d’image à indexer.')
    return ExtractedOCR(text, spans, descriptions)
