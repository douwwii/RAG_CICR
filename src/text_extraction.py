"""Lecture stricte des sources textuelles, sans conversion ni pages artificielles."""
from dataclasses import dataclass
import re

MAX_TEXT_CHARACTERS = 2_000_000


def transcript_page_starts(text):
    """Repères de pages physiques numérotés depuis 1 dans une transcription."""
    headings = list(re.finditer(r'(?m)^##[ \t]+Page[ \t]+([1-9][0-9]*)[ \t]*\r?$', text))
    if any(heading[1] != str(page) for page, heading in enumerate(headings, 1)):
        return []
    return [heading.start() for heading in headings]


@dataclass(frozen=True)
class ExtractedText:
    text: str
    pages: tuple = ()

    def page_range(self, start, end):
        return None, None


def decode_text(content: bytes, *, max_characters=MAX_TEXT_CHARACTERS) -> str:
    if content.startswith((b'\xff\xfe\x00\x00', b'\x00\x00\xfe\xff')):
        encoding = 'utf-32'
    elif content.startswith((b'\xff\xfe', b'\xfe\xff')):
        encoding = 'utf-16'
    else:
        encoding = 'utf-8-sig'
    try:
        text = content.decode(encoding)
    except UnicodeError as exc:
        raise ValueError('Fichier binaire ou encodage non pris en charge. Exportez le texte en UTF-8.') from exc
    if any((ord(c) < 32 and c not in '\t\n\r\f') or 127 <= ord(c) <= 159 for c in text):
        raise ValueError('Le fichier contient des données binaires ou des caractères de contrôle.')
    if not text.strip():
        raise ValueError('Le document ne contient aucun texte exploitable.')
    if len(text) > max_characters:
        raise ValueError(f'Document trop long ({max_characters} caractères maximum).')
    return text


class InvalidUpload(ValueError):
    """Le contenu reçu ne correspond pas à un format d’import pris en charge."""


def inspect_upload(filename, stream):
    """Identifie le PDF ou décode le texte dans la limite de traitement."""
    stream.seek(0)
    try:
        if filename.lower().endswith('.pdf'):
            if stream.read(5) != b'%PDF-':
                raise ValueError('Sélectionnez un véritable fichier PDF.')
            return 'pdf', None
        # Quatre octets par caractère et quatre pour le BOM UTF-32.
        max_bytes = 4 * MAX_TEXT_CHARACTERS + 4
        content = stream.read(max_bytes + 1)
        if len(content) > max_bytes:
            raise ValueError(f'Document trop long ({MAX_TEXT_CHARACTERS} caractères maximum).')
        return 'text', decode_text(content)
    except ValueError as exc:
        raise InvalidUpload(str(exc)) from exc
    finally:
        stream.seek(0)
