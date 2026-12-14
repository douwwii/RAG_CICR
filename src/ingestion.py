"""Orchestration documentaire : extraction, segmentation existante, provenance et indexation."""
from dataclasses import asdict
from contextlib import nullcontext
import json
import os
from pathlib import Path

from pdf_extraction import empty_pages_warning, extract_pdf
from passage_index import IndexedPassage, passage_id
from segmentation import segment_document
from prompt_languages import PROMPT_SET, prompts_for, validate_language


def reviewed_pages(ocr):
    """Pages OCR relues d'un artefact ou d'un sidecar. Un ancien drapeau `reviewed` vaut pour
    toutes les pages (vrai) ou aucune (faux) ; absent, la version approuvée compte comme relue."""
    if 'reviewed_pages' in ocr:
        return set(ocr['reviewed_pages'])
    return set(ocr.get('pages') or ()) if ocr.get('reviewed', True) else set()


def ocr_unreviewed(artifact, first, last):
    """Vrai si le passage couvre une page issue d'un OCR non relu."""
    ocr = artifact.get('ocr')
    if not ocr or first is None:
        return False
    done = reviewed_pages(ocr)
    return any(page in ocr['pages'] and page not in done for page in range(first, (last or first) + 1))


def ingest_pdf(path, source, client, embedder, index, artifact_path: Path, progress, *, model_lock=None, coherent=False,
               document_language=None, audio=None):
    validate_language(document_language)
    # Les imports, y compris les reconstructions, n’ont pas de délai de réponse LLM.
    from ollama_client import OllamaClient
    if isinstance(client, OllamaClient):
        client = OllamaClient(client.config.model_copy(update={'timeout_seconds': None}))
    progress('Extraction du texte')
    from ocr import sidecar, extracted as extract_ocr
    from text_extraction import ExtractedText, decode_text
    is_text = source.source_kind == 'text'
    is_ocr = not is_text and sidecar(path).exists()
    extracted = (ExtractedText(decode_text(Path(path).read_bytes())) if is_text else
                 extract_ocr(path) if is_ocr else extract_pdf(path))
    run = None
    windowed = not is_text and len(extracted.text) > 8000
    if is_text:
        from local_segmentation import segment_text
        progress('Découpage local du texte')
        run = segment_text(extracted.text, source)
    elif extracted.text.strip():
        progress('Découpage thématique par Qwen')
        root = Path(__file__).resolve().parents[1]
        prompt_version = 'v5-english' if coherent else 'v2-exemples'
        prompt = (root / f'prompts/segmentation/{prompt_version}.txt').read_text(encoding='utf-8')
        retry_prompt = None
        cut_prompt = (root / 'prompts/segmentation/cuts-v2-english.txt').read_text(encoding='utf-8')
        if document_language is not None:
            bundle = prompts_for(document_language)
            prompt = bundle['segmentation']
            retry_prompt = bundle['segmentation_retry']
            cut_prompt = bundle['segmentation_cuts']
            prompt_version = f'case-{PROMPT_SET}-{document_language}'
        # « copy » : Qwen recopie le texte, les points de coupe servent de secours. « cuts » : points de coupe d'emblée.
        method = os.environ.get('SPOC_SEGMENTATION', 'copy')
        if method not in ('copy', 'cuts'):
            raise ValueError('SPOC_SEGMENTATION doit valoir « copy » ou « cuts ».')
        if method == 'cuts':
            prompt_version += '+cuts-v2'
        if windowed:
            from long_segmentation import segment_long_document
            run = segment_long_document(
                extracted.text, source, client, prompt=prompt, prompt_version=prompt_version,
                checkpoint_dir=artifact_path.parent / 'checkpoints' / source.document_id,
                progress=progress, coherent=coherent, retry_prompt=retry_prompt,
                cut_prompt=cut_prompt, method=method,
            )
        else:
            run = segment_document(
                extracted.text, source, client, prompt=prompt, prompt_version=prompt_version,
                restore_separators=True, coherent=coherent, retry_prompt=retry_prompt,
                cut_prompt=cut_prompt, method=method,
            )
        if any(a.error in {'connection', 'timeout', 'http', 'protocol'} for a in run.attempts):
            raise ValueError('Qwen est indisponible ou sa réponse est incomplète. Vérifiez le tunnel SSH puis réessayez.')
    progress('Préparation des extraits indexables')
    passages = []
    for parent in run.document.passages if run else ():
        parent_id = passage_id(source.document_id, parent.start, parent.end)
        with (model_lock if model_lock is not None else nullcontext()):
            spans = embedder.document_spans(parent.text)
        for left, right in spans:
            start, end = parent.start + left, parent.start + right
            first, last = extracted.page_range(start, end)
            passages.append(IndexedPassage(
                passage_id=passage_id(source.document_id, start, end), parent_id=parent_id,
                document_id=source.document_id, dossier_id=source.dossier_id,
                title=parent.title if run.document.status == 'validated' or windowed else 'Extrait du document',
                text=extracted.text[start:end], start=start, end=end, page_start=first, page_end=last,
            ))
    image_descriptions = []
    image_offset = 0
    for page, description in extracted.image_descriptions if is_ocr else ():
        image_descriptions.append(description + '\n\n')
        parent_id = passage_id(source.document_id, image_offset, image_offset + len(description),
                               image_description=True)
        with (model_lock if model_lock is not None else nullcontext()):
            spans = embedder.document_spans(description)
        for left, right in spans:
            start, end = image_offset + left, image_offset + right
            passages.append(IndexedPassage(
                passage_id=passage_id(source.document_id, start, end, image_description=True),
                parent_id=parent_id, document_id=source.document_id, dossier_id=source.dossier_id,
                title='Description d’image', text=description[left:right], start=start, end=end,
                page_start=page, page_end=page, content_kind='image_description',
            ))
        image_offset += len(description) + 2
    if not passages:
        raise ValueError('Aucun extrait indexable dans ce document.')
    # Source extraite et journal complet conservés avant publication dans l’index.
    pipeline = ('local_text_v1' if is_text else
                ('context_coherent_v1' if coherent else 'strict_v1') +
                ('+windows-v1' if windowed else '') +
                ('+cuts-v2' if run and any(a.method == 'cuts' for a in run.attempts) else ''))
    artifact = dict(pipeline=pipeline,
                    extraction_kind='text' if is_text else 'ocr' if is_ocr else 'digital',
                    text=extracted.text, pages=[asdict(p) for p in extracted.pages],
                    segmentation=run.model_dump() if run else None,
                    passages=[p.model_dump(exclude_defaults=True) for p in passages])
    if audio is not None:
        artifact['audio'] = audio
    if is_ocr:
        from hashlib import sha256
        ocr_state = json.loads(sidecar(path).read_text(encoding='utf-8'))
        # Un OCR en échec dès sa première page n'a ni empreinte ni modèle : seules les pages numériques sont indexées.
        artifact['ocr_provenance'] = dict(
            fingerprint=ocr_state.get('fingerprint'), model=ocr_state.get('model'),
            model_digest=ocr_state.get('model_digest'),
            transcription_sha256=sha256(extracted.text.encode('utf-8')).hexdigest())
        # Pages issues de l'OCR et relecture : les résultats signalent un texte OCR non relu.
        from ocr import targets
        pages = targets(ocr_state)
        done = reviewed_pages(dict(ocr_state, pages=pages))
        artifact['ocr'] = dict(pages=pages, reviewed_pages=[page for page in pages if page in done])
        if image_descriptions:
            artifact['image_descriptions'] = ''.join(image_descriptions)
    temporary = artifact_path.with_suffix('.tmp')
    temporary.write_text(json.dumps(artifact, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(artifact_path)
    progress('Embeddings et indexation')
    index.add(passages, embedder)
    warning = None
    if run and run.document.status == 'fallback':
        if any(a.error == 'truncated' for a in run.attempts):
            warning = ('Qwen a atteint sa limite de génération sans terminer le découpage : les parties concernées '
                       'sont indexées en extraits techniques du texte original. Réimporter ne changerait rien.')
        elif windowed:
            warning = ('Découpage thématique partiel : les parties que Qwen n’a pas pu découper sont indexées '
                       'en extraits techniques du texte original.')
        else:
            warning = 'Découpage thématique indisponible : extraits techniques du texte original.'
    if not is_text:
        empty = empty_pages_warning(extracted.empty_pages)
        warning = ' '.join(filter(None, (empty, warning))) or None
    return len(extracted.pages), len(passages), warning
