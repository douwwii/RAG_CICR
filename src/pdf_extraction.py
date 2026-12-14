"""Extraction numérique uniquement ; positions dans un texte conservé intégralement.

Une page sans texte numérique (scan non transcrit) garde sa place avec une plage vide : les autres
pages sont indexées et `empty_pages` la signale. Un PDF sans aucune page de texte est refusé.
"""
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from pypdf import PdfReader

from config import MAX_DOCUMENT_CHARACTERS, MAX_DOCUMENT_PAGES


@dataclass(frozen=True)
class PageSpan:
    page: int
    start: int
    end: int


@dataclass(frozen=True)
class ExtractedPDF:
    text: str
    pages: list[PageSpan]

    def page_range(self, start: int, end: int) -> tuple[int, int]:
        while start < end and self.text[start].isspace():
            start += 1
        while end > start and self.text[end - 1].isspace():
            end -= 1
        pages = [p.page for p in self.pages if p.start < end and p.end > start]
        if not pages:
            raise ValueError('Extrait sans page source.')
        return pages[0], pages[-1]

    @property
    def empty_pages(self) -> list[int]:
        """Pages physiques sans texte extrait : leur contenu n'est pas dans `text`."""
        return [p.page for p in self.pages if p.start == p.end]


def extract_pdf(path: Path | BinaryIO, *, max_pages: int = MAX_DOCUMENT_PAGES,
                max_characters: int = MAX_DOCUMENT_CHARACTERS, allow_empty: bool = False) -> ExtractedPDF:
    """`allow_empty` accepte un PDF sans aucune page de texte (repérage des pages à océriser)."""
    if isinstance(path, Path):
        with path.open('rb') as stream:
            return extract_pdf(stream, max_pages=max_pages, max_characters=max_characters,
                               allow_empty=allow_empty)
    reader = PdfReader(path)
    if reader.is_encrypted:
        raise ValueError('Les PDF protégés par un mot de passe ne sont pas pris en charge.')
    if not 1 <= len(reader.pages) <= max_pages:
        raise ValueError(f'Le PDF doit contenir entre 1 et {max_pages} pages.')
    parts, spans = [], []
    cursor = 0
    for number, page in enumerate(reader.pages, 1):
        stream = page.get_contents()
        if stream is not None and len(stream.get_data()) > 10_000_000:
            raise ValueError('Page trop complexe pour cette version locale.')
        text = page.extract_text() or ''
        # Page vide ou numérisée : plage vide, signalée par `empty_pages`, jamais présentée comme lue.
        part = '' if not text.strip() else text + ('\n\n' if number < len(reader.pages) else '')
        parts.append(part)
        spans.append(PageSpan(number, cursor, cursor + len(part)))
        cursor += len(part)
        if cursor > max_characters:
            raise ValueError(f'Document trop long ({max_characters} caractères maximum).')
    if not allow_empty and not any(span.end > span.start for span in spans):
        raise ValueError('PDF sans texte numérique exploitable sur aucune page : il semble numérisé. '
                         'Transcrivez-le depuis l’onglet OCR.')
    return ExtractedPDF(''.join(parts), spans)


def empty_pages_warning(pages: list[int]) -> str | None:
    """Avertissement d'import pour les pages sans texte numérique, ou None."""
    if not pages:
        return None
    shown = ', '.join(map(str, pages[:20])) + (f' et {len(pages) - 20} autres' if len(pages) > 20 else '')
    return (f'{len(pages)} page(s) sans texte ({shown}) : leur contenu n’est ni indexé ni recherchable. '
            'Reprenez l’OCR du document pour les inclure.')
