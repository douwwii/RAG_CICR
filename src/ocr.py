"""OCR par modèle vision (Qwen 4 par défaut) : sources durables indépendantes de la génération d'index."""
import base64
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import time
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import Request, urlopen

from pydantic import BaseModel, ConfigDict, Field, StrictStr
from pypdf import PdfReader
from config import MAX_DOCUMENT_CHARACTERS, MAX_DOCUMENT_PAGES, ROOT, OllamaConfig
from file_storage import sha256_stream
from ollama_client import OllamaClient
from pdf_extraction import ExtractedPDF, PageSpan, extract_pdf
from prompt_languages import language_name


MAX_IMAGE_DESCRIPTION_LENGTH = 2000
DEFAULT_OCR_MODEL = 'qwen4:35b-a3b-nvfp4'
# Pas de durée maximale pour une réponse, seulement pour un silence du serveur OCR (attente du GPU
# partagé et chargement du modèle compris) : au-delà, la connexion est tenue pour perdue et la page
# redemandée une fois, au lieu d'attendre sans fin.
SILENCE_SECONDS = 600
# Une page dense fait quelques milliers de caractères : au-delà, la réponse est tenue pour une boucle.
MAX_PAGE_CHARACTERS = 40_000
# Image de page au-delà de laquelle le JPEG remplace le PNG (mesure du 15 déc. 2026, wiki/Sources.md).
JPEG_ABOVE_BYTES = 1_000_000
# Pages envoyées ensemble au serveur OCR (mesure du 15 déc. 2026 : environ 1,6 fois plus de pages à
# l'heure à deux ; à trois, pas de gain).
PARALLEL_PAGES = int(os.environ.get('SPOC_OCR_PARALLEL', '2'))
SECTIONS = ['Transcription', 'Observations', 'Image descriptions']


class OCRStopped(Exception):
    """Arrêt demandé entre deux pages ; les pages terminées restent dans le sidecar."""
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
        expected = SECTIONS[:2]
        # Qwen recopie parfois toute sa réponse : garder la première série complète si la suite
        # ne fait que reprendre les mêmes intitulés dans le même ordre.
        repeated = len(headings) > 3 and all(h == SECTIONS[i % 3] for i, h in enumerate(headings))
        if repeated:
            headings = SECTIONS
        if sections[0].strip() or headings not in (expected, SECTIONS):
            raise ValueError('Réponse OCR invalide : sections absentes ou dans le mauvais ordre.')
        fields = dict(zip(
            ('transcription', 'observations', 'image_description'),
            (section.strip() for section in sections[2::2][:len(headings)]),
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
        model_name=os.environ.get('SPOC_OCR_MODEL', DEFAULT_OCR_MODEL),
        timeout_seconds=SILENCE_SECONDS, num_predict=-1, think=False))


def pages_to_transcribe(extraction):
    """Pages d’un PDF à passer à l’OCR : toutes dès qu’une page n’a pas de texte numérique, aucune sinon.

    Une page numérique d’un document en partie scanné est souvent elle-même une image avec une couche
    de texte partielle : la transcrire évite d’indexer un document à moitié lu.
    """
    return list(range(1, len(extraction.pages) + 1)) if extraction.empty_pages else []


def extended_selection(selected, page_count):
    """Sélection d’une version antérieure (pages sans texte seules) étendue à tout le document."""
    return list(range(1, page_count + 1)) if selected is not None and len(selected) < page_count else selected


def targets(state):
    """Pages physiques à transcrire : `ocr_pages` s’il est noté (PDF numérique en partie scanné), toutes sinon."""
    return state.get('ocr_pages') or list(range(1, state['page_count'] + 1))


def session(transport=None, language=None):
    """Client, empreinte du modèle et consigne OCR ; refuse un modèle absent du serveur."""
    llm = transport or client()
    digest = llm.installed_models().get(llm.config.model_name)
    if not digest:
        raise ValueError('Modèle OCR absent. Vérifiez le tunnel et SPOC_OCR_MODEL.')
    prompt = (ROOT / PROMPT_FILE).read_text(encoding='utf-8').replace('{language}', language_name(language))
    return llm, digest, prompt


def render(pdf, number, renderer=None):
    """Image d'une page physique, rendue par Poppler à 200 DPI (2400 px au plus) : PNG sans perte, sauf
    au-delà de `JPEG_ABOVE_BYTES` (page scannée au grain ou aux photos) où le JPEG qualité 90, même
    résolution, est 3 à 4 fois plus léger à transmettre par le tunnel."""
    if renderer:
        return renderer(pdf, number)
    with TemporaryDirectory(prefix='sillage-ocr-') as directory:
        target = Path(directory) / 'page'
        def page(*options):
            subprocess.run(['pdftoppm', '-f', str(number), '-l', str(number), '-r', '200',
                '-scale-to', '2400', '-singlefile', *options, str(pdf), str(target)],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return target.with_suffix('.png' if options[0] == '-png' else '.jpg').read_bytes()
        image = page('-png')
        return image if len(image) <= JPEG_ABOVE_BYTES else page('-jpeg', '-jpegopt', 'quality=90')


def transcribe_page(pdf, page, *, transport=None, renderer=None, language=None, should_stop=None):
    """Nouvelle lecture d'une seule page, sans toucher au sidecar : le résultat devient un brouillon."""
    llm, _, prompt = session(transport, language)
    result, raw = read_page(llm, prompt, page, render(Path(pdf), page, renderer), should_stop=should_stop)
    return dict(result.model_dump(), raw=raw)


def transcribe(pdf, progress, *, transport=None, renderer=None, language=None, should_stop=None):
    """Transcrit les pages ciblées du PDF une à une ; les descriptions d'image sont rédigées dans
    `language` (langue du dossier), en anglais si elle n'est pas définie. `should_stop` est consulté
    avant chaque page : un arrêt lève `OCRStopped` et garde les pages terminées."""
    pdf = Path(pdf)
    path = sidecar(pdf)
    state = json.loads(path.read_text(encoding='utf-8'))
    llm, digest, prompt = session(transport, language)
    with pdf.open('rb') as stream:
        reader = PdfReader(stream)
        if reader.is_encrypted or not 1 <= len(reader.pages) <= MAX_DOCUMENT_PAGES:
            raise ValueError('PDF protégé ou nombre de pages invalide.')
        page_count = len(reader.pages)
        pdf_digest = sha256_stream(stream)
    selected = state.get('ocr_pages')
    if selected is not None and (not selected or selected != sorted(set(selected))
                                 or not 1 <= selected[0] <= selected[-1] <= page_count):
        raise ValueError('Pages OCR invalides.')

    def fingerprint_of(pages, capped=False):
        # Le délai réseau ne change pas ce qui est lu : il reste hors de l'empreinte (valeur historique
        # None), sinon le modifier relancerait toutes les transcriptions à zéro.
        config = dict(llm.config.model_dump(), timeout_seconds=None)
        if capped:
            config = dict(config, num_predict=16384)
        # Étiquette de rendu inchangée par le passage au JPEG des pages lourdes : les pages déjà lues
        # restent valables et une reprise ne repart pas de zéro.
        inputs = [pdf_digest, digest, prompt, config, 'pdftoppm-200dpi-scale2400-v1']
        # Les transcriptions complètes antérieures gardent leur empreinte ; une sélection y ajoute ses pages.
        if pages is not None:
            inputs.append(pages)
        return sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()

    # Sélection d’une version antérieure (pages sans texte seules) : tout le document est transcrit,
    # les pages déjà lues sont gardées.
    extended = extended_selection(selected, page_count)
    previous = [selected] if extended != selected else []
    if previous:
        selected = state['ocr_pages'] = extended
    fingerprint = fingerprint_of(selected)
    # Retirer le plafond ne change pas les pages déjà terminées. Vérifier aussi
    # l'ancienne empreinte pour conserver les contrôles du PDF, modèle et prompt.
    accepted = {fingerprint_of(pages, capped) for pages in [selected, *previous]
                for capped in ([False, True] if llm.config.num_predict == -1 else [False])}
    if state.get('fingerprint') in accepted:
        state['fingerprint'] = fingerprint
    if state.get('fingerprint') != fingerprint:
        if state.get('pages'):
            state.setdefault('previous_runs', []).append({k: v for k, v in state.items() if k != 'previous_runs'})
        state.update(pages=[], fingerprint=fingerprint, revisions=[], approved=None)
        state.pop('retry_page', None)
    state.update(model=llm.config.model_name, model_digest=digest, prompt=prompt,
                 page_count=page_count, config=llm.config.model_dump())
    wanted = targets(state)
    done = [page.get('page') for page in state['pages']]
    if len(set(done)) != len(done) or not set(done) <= set(wanted):
        raise ValueError('Checkpoint OCR incohérent.')
    if done != sorted(done):
        raise ValueError('Ordre des pages OCR invalide.')
    for page in state['pages']:
        # Hors du contenu lu : durée, brouillon de correction et sa provenance (onglet Pièces).
        OCRPage.model_validate({k: v for k, v in page.items()
                                if k not in ('page', 'raw', 'seconds', 'draft', 'draft_source')})
    save(path, state)
    # `retry_page` désigne le rang de la page dans la transcription (1 pour la première page transcrite).
    if state.get('retry_page'):
        index = state['retry_page'] - 1
        todo = [(index, state['pages'][index]['page'])]
    else:
        todo = [(None, number) for number in wanted if number not in set(done)]

    def read(number):
        return read_page(llm, prompt, number, render(pdf, number, renderer), should_stop=should_stop)

    # PARALLEL_PAGES pages en cours à la fois : l'envoi d'une image et la lecture de l'autre se
    # recouvrent, et le serveur écrit deux transcriptions ensemble. Les résultats sont enregistrés
    # ici seulement, dans l'ordre des pages, quel que soit l'ordre d'arrivée.
    queue, pending, failure = iter(todo), {}, None
    last = time.perf_counter()
    with ThreadPoolExecutor(max_workers=PARALLEL_PAGES) as pool:
        def submit():
            nonlocal failure
            if failure is not None or (should_stop and should_stop()):
                failure = failure or OCRStopped()
                return
            for index, number in queue:
                rank = index + 1 if index is not None else len(state['pages']) + len(pending) + 1
                progress(f'OCR : {rank}/{len(wanted)}')
                pending[pool.submit(read, number)] = (index, number)
                return
        for _ in range(PARALLEL_PAGES):
            submit()
        while pending:
            finished, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in finished:
                index, number = pending.pop(future)
                try:
                    page, raw = future.result()
                except BaseException as error:
                    # Une page en échec n'efface pas celle lue à côté : on attend sa fin.
                    failure = failure or error
                    continue
                # Durée depuis la page précédente terminée : le débit réel, pour estimer le temps restant.
                now = time.perf_counter()
                result = dict(page=number, **page.model_dump(), raw=raw, seconds=round(now - last, 3))
                last = now
                if index is not None:
                    state['revisions'].append(dict(page=number, previous=state['pages'][index]))
                    state['pages'][index] = result
                else:
                    state['pages'] = sorted([*state['pages'], result], key=lambda item: item['page'])
                state.pop('retry_page', None)
                save(path, state)
                submit()
    if failure is not None:
        raise failure
    return state


def repeated_series(text):
    """Texte jusqu'au début d'une seconde série de sections, ou None : Qwen 4 peut recopier
    toute sa réponse sans fin, et la génération n'a pas de plafond."""
    end = re.search(r'^##[ \t]+Image descriptions[ \t]*\r?$', text, flags=re.MULTILINE)
    if end is None:
        return None
    again = re.compile(r'^##[ \t]+Transcription[ \t]*\r?$', flags=re.MULTILINE).search(text, end.end())
    return text[:again.start()] if again else None


def endless_repetition(text, longest=200, minimum=600, times=20):
    """(fin de la première occurrence, motif) si le texte finit par un motif court répété sans fin,
    sinon None. Qwen 4 peut écrire « [illegible] » à l'infini sur une page difficile."""
    for size in range(1, longest + 1):
        count = max(times, -(-minimum // size))
        unit = text[-size:]
        if len(text) < count * size or not text.endswith(unit * count):
            continue
        # Remonter caractère par caractère tant que le texte reste périodique : la coupure du flux
        # tombe n'importe où dans le motif, la première occurrence gardée doit être entière.
        start = len(text) - count * size
        while start > 0 and text[start - 1] == text[start - 1 + size]:
            start -= 1
        return start + size, text[start:start + size]
    return None


def closed_answer(text, note):
    """Réponse coupée par Sillage : sections manquantes ajoutées, la coupure signalée en observation."""
    text = text.rstrip()
    heading = re.compile(r'^##[ \t]+Observations[ \t]*\r?$', flags=re.MULTILINE)
    if heading.search(text):
        text = heading.sub(lambda match: f'{match.group(0)}\n\n{note}', text, count=1)
    else:
        text += f'\n\n## Observations\n\n{note}'
    if not re.search(r'^##[ \t]+Image descriptions[ \t]*\r?$', text, flags=re.MULTILINE):
        text += '\n\n## Image descriptions\n'
    return dict(done=True, done_reason='stop', message=dict(role='assistant', content=text))


def stream_chat(llm, payload, should_stop):
    """Appel en flux : coupe une réponse qui se répète et interrompt la page en cours si l'arrêt est
    demandé (la connexion fermée, Ollama abandonne la génération)."""
    request = Request(llm.config.base_url.rstrip('/') + '/api/chat',
                      data=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                      headers={'Content-Type': 'application/json'})
    text, checked = '', 0
    with urlopen(request, timeout=llm.config.timeout_seconds) as response:
        for line in response:
            if should_stop and should_stop():
                raise OCRStopped()
            if not line.strip():
                continue
            chunk = json.loads(line)
            if chunk.get('error'):
                raise ValueError('Le serveur OCR a renvoyé une erreur.')
            piece = chunk.get('message', {}).get('content', '')
            text += piece
            if chunk.get('done'):
                return dict(chunk, message=dict(role='assistant', content=text))
            if '#' in piece and (cut := repeated_series(text)) is not None:
                return dict(done=True, done_reason='stop', message=dict(role='assistant', content=cut))
            if len(text) - checked >= 200:
                checked = len(text)
                if (loop := endless_repetition(text)) is not None:
                    end, unit = loop
                    return closed_answer(text[:end], 'Answer cut by Sillage: the model kept repeating '
                                         f'“{unit.strip()[:80]}”. Check this page against the original.')
            if len(text) > MAX_PAGE_CHARACTERS:
                return closed_answer(text[:MAX_PAGE_CHARACTERS], 'Answer cut by Sillage: too long for one '
                                     'page. Check this page against the original.')
    raise ValueError('Réponse OCR interrompue.')


def read_page(llm, prompt, number, image, attempts=2, should_stop=None):
    """Lit une page ; une réponse incomplète ou hors format est redemandée une fois."""
    streamed = isinstance(llm, OllamaClient)
    payload = dict(model=llm.config.model_name,
        # Laisser le modèle produire du texte libre : le JSON peut
        # déclencher une boucle d'espaces avec Inkling/MLX.
        stream=streamed, think=False,
        options=dict(temperature=0, num_predict=llm.config.num_predict), messages=[
            dict(role='system', content=prompt),
            dict(role='user', content=f'Physical page {number}.',
                 images=[base64.b64encode(image).decode()])])
    for attempt in range(attempts):
        try:
            response = (stream_chat(llm, payload, should_stop) if streamed
                        else llm._request('/api/chat', payload))
        except (TimeoutError, ConnectionError, URLError):
            if not streamed or attempt == attempts - 1:
                if streamed:
                    raise ValueError('Le serveur OCR ne répond plus. Reprenez l’OCR de cette pièce.')
                raise
            continue
        try:
            if response.get('done') is not True or response.get('done_reason') == 'length':
                raise ValueError('Réponse OCR incomplète. Réessayez cette page.')
            raw = response.get('message', {}).get('content')
            return parse_page(raw, require_description=True), raw
        except ValueError:
            if attempt == attempts - 1:
                raise


def extracted(pdf):
    state = json.loads(sidecar(pdf).read_text(encoding='utf-8'))
    approved = state.get('approved')
    selected = state.get('ocr_pages')
    if selected is None:
        if not approved or len(approved) != state['page_count']:
            raise ValueError('Transcription OCR non approuvée.')
        texts = {number: page['transcription'] for number, page in enumerate(approved, 1)}
        pages = list(enumerate(approved, 1))
        digital = None
        page_count = state['page_count']
    else:
        # Pages choisies pour l’OCR : la transcription remplace le texte numérique ; une approbation
        # partielle (OCR arrêté) garde le texte numérique des autres pages, les pages vides restent signalées.
        if approved is None or any(page.get('page') not in selected for page in approved):
            raise ValueError('Transcription OCR non approuvée.')
        pages = [(page['page'], page) for page in approved]
        texts = {number: page['transcription'] for number, page in pages}
        digital = extract_pdf(Path(pdf), allow_empty=True)
        # Un OCR en échec avant sa première page n'a pas encore noté le nombre de pages.
        page_count = len(digital.pages)
    parts, spans, descriptions, cursor = [], [], [], 0
    for number in range(1, page_count + 1):
        if digital is None:
            part = texts[number] + '\n\n'
        elif number in texts:
            part = texts[number]
            part = part + '\n\n' if part.strip() else ''
        else:
            # Page numérique, ou page à transcrire pas encore lue (OCR arrêté) : son texte numérique.
            span = digital.pages[number - 1]
            part = digital.text[span.start:span.end]
            part = part if not part or part.endswith('\n\n') else part + '\n\n'
        spans.append(PageSpan(number, cursor, cursor + len(part)))
        cursor += len(part)
        parts.append(part)
    for number, page in pages:
        for paragraph in re.split(r'\n[ \t\r]*\n', page.get('image_description', '')):
            if description := paragraph.strip():
                descriptions.append((number, description))
    text = ''.join(parts)
    if len(text) > MAX_DOCUMENT_CHARACTERS:
        raise ValueError('Transcription trop longue.')
    if not text.strip() and not descriptions:
        raise ValueError('Aucune transcription ni description d’image à indexer.')
    return ExtractedOCR(text, spans, descriptions)
