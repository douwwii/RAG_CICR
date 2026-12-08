"""Prépare le corpus d'un banc fonctionnel : découpage, manifeste et pièces auxiliaires.

Usage, depuis la racine du dépôt :

    .venv/bin/python -B experiments/fonctionnel/prepare.py experiments/fonctionnel/<banc>/corpus.config.json

Le script ne contacte aucun service. Il lit le PDF source désigné par la
configuration, écrit les pièces dans le répertoire de sortie (ignoré par Git) et
le manifeste `corpus.json` à côté de la configuration. Il est déterministe :
deux exécutions sur la même source donnent les mêmes textes et les mêmes bornes.
"""
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image
from pypdf import PdfReader, PdfWriter

ROOT = Path(__file__).resolve().parents[2]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def find_parts(texts: list[str], pattern: str) -> list[dict]:
    """Repère le début de chaque partie : numéros strictement consécutifs, première occurrence."""
    regex = re.compile(pattern)
    parts, expected = [], 1
    for page, text in enumerate(texts, 1):
        flat = ' '.join(text.split())
        for match in regex.finditer(flat):
            if int(match.group(1)) == expected:
                parts.append({'number': expected, 'first_page': page})
                expected += 1
                break
    for part, following in zip(parts, parts[1:] + [None]):
        part['last_page'] = (following['first_page'] - 1) if following else len(texts)
    return parts


def write_pdf(reader: PdfReader, first: int, last: int, dest: Path) -> None:
    writer = PdfWriter()
    for index in range(first - 1, last):
        writer.add_page(reader.pages[index])
    with dest.open('wb') as stream:
        writer.write(stream)


def main() -> None:
    config_path = Path(sys.argv[1]).resolve()
    config = json.loads(config_path.read_text(encoding='utf-8'))
    source = ROOT / config['source']
    out = ROOT / config['output_dir']
    corpus_dir = out / 'corpus'
    aux_dir = out / 'auxiliaires'
    corpus_dir.mkdir(parents=True, exist_ok=True)
    aux_dir.mkdir(parents=True, exist_ok=True)

    source_hash = sha256(source)
    if config.get('source_sha256') and config['source_sha256'] != source_hash:
        raise SystemExit('Le PDF source ne correspond pas à l’empreinte de la configuration.')

    reader = PdfReader(str(source))
    texts = [page.extract_text() or '' for page in reader.pages]
    parts = find_parts(texts, config['part_pattern'])
    if len(parts) != config['expected_parts']:
        raise SystemExit(f'{len(parts)} parties repérées, {config["expected_parts"]} attendues.')
    by_number = {part['number']: part for part in parts}

    documents = []
    for number in config['selection']:
        part = by_number[number]
        name = config['file_template'].format(number=number)
        dest = corpus_dir / name
        write_pdf(reader, part['first_page'], part['last_page'], dest)
        check = PdfReader(str(dest))
        page_texts = [page.extract_text() or '' for page in check.pages]
        if any(not text.strip() for text in page_texts):
            raise SystemExit(f'{name} contient une page sans texte extractible.')
        documents.append({
            'part': number,
            'file': name,
            'source_first_page': part['first_page'],
            'source_last_page': part['last_page'],
            'pages': len(page_texts),
            'characters': sum(len(text) for text in page_texts),
            'sha256': sha256(dest),
            'role': 'pilote' if number in config.get('pilot', []) else 'reference',
        })

    auxiliaries = {}
    text_part = config.get('text_fixture_part')
    if text_part:
        part = by_number[text_part]
        body = '\n\n'.join(texts[part['first_page'] - 1:part['last_page']])
        dest = aux_dir / f'partie-{text_part:02d}.txt'
        dest.write_text(body, encoding='utf-8')
        auxiliaries['text_fixture'] = {
            'part': text_part, 'file': dest.name, 'characters': len(body), 'sha256': sha256(dest),
            'source_first_page': part['first_page'], 'source_last_page': part['last_page'],
        }

    scan_pages = config.get('scan_fixture_pages') or []
    if scan_pages:
        dpi = config.get('scan_fixture_dpi', 200)
        images = []
        with tempfile.TemporaryDirectory() as tmp:
            for page in scan_pages:
                prefix = Path(tmp) / f'p{page}'
                subprocess.run(
                    ['pdftoppm', '-r', str(dpi), '-f', str(page), '-l', str(page), '-png', '-singlefile',
                     str(source), str(prefix)],
                    check=True,
                )
                images.append(Image.open(f'{prefix}.png').convert('RGB'))
            dest = aux_dir / 'scan-sans-texte.pdf'
            images[0].save(dest, 'PDF', resolution=dpi, save_all=True, append_images=images[1:])
        if any((page.extract_text() or '').strip() for page in PdfReader(str(dest)).pages):
            raise SystemExit('Le scan de contrôle contient encore une couche de texte.')
        reference = aux_dir / 'scan-sans-texte.reference.json'
        reference.write_text(json.dumps(
            {'pages': [{'source_page': page, 'text': texts[page - 1]} for page in scan_pages]},
            ensure_ascii=False, indent=2), encoding='utf-8')
        auxiliaries['scan_fixture'] = {
            'file': dest.name, 'reference': reference.name, 'source_pages': scan_pages, 'dpi': dpi,
            'sha256': sha256(dest),
        }

    manifest = {
        'bench': config['bench'],
        'source': {
            'path': config['source'], 'sha256': source_hash, 'pages': len(texts),
            'characters': sum(len(text) for text in texts), 'bytes': source.stat().st_size,
        },
        'extraction': 'pypdf ' + __import__('pypdf').__version__,
        'selection_rule': config['selection_rule'],
        'parts_found': len(parts),
        'all_parts': parts,
        'documents': documents,
        'auxiliaries': auxiliaries,
        'totals': {
            'documents': len(documents),
            'pages': sum(doc['pages'] for doc in documents),
            'characters': sum(doc['characters'] for doc in documents),
        },
    }
    dest = config_path.parent / 'corpus.json'
    dest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'manifest': str(dest.relative_to(ROOT)), **manifest['totals']}, ensure_ascii=False))


if __name__ == '__main__':
    main()
