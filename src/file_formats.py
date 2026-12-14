"""Formats acceptés à l'import et conversions vers les deux circuits existants (PDF et texte).

- PDF : circuit PDF ; OCR de tout le document dès qu’une page n’a pas de texte numérique.
- Texte (TXT, MD, CSV…) et extension inconnue : décodés comme texte (refus si binaire).
- HTML : texte extrait, indexé comme texte.
- Bureautique : converti en PDF par LibreOffice sans interface.
- Images : converties en PDF (une page par image), puis océrisées et décrites.
- Courriels EML et MSG : en-têtes et corps en texte ; chaque pièce jointe est un document à part.
- Audio : transcrit localement puis indexé comme texte.
- Vidéo, archives et fichiers système : refusés avec leur raison.
"""
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from io import BytesIO
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory

from text_extraction import InvalidUpload, decode_text

TEXT = {'.txt', '.md', '.markdown', '.csv', '.tsv', '.json', '.xml', '.log', '.srt', '.vtt', '.yaml', '.yml'}
HTML = {'.html', '.htm', '.xhtml'}
OFFICE = {'.doc', '.docx', '.docm', '.odt', '.rtf', '.wpd', '.pages', '.ppt', '.pptx', '.odp', '.key',
          '.xls', '.xlsx', '.xlsm', '.ods', '.numbers'}
IMAGE = {'.jpg', '.jpeg', '.png', '.tif', '.tiff', '.bmp', '.gif', '.webp', '.heic', '.heif'}
EMAIL = {'.eml', '.msg'}
AUDIO = {'.mp3', '.wav', '.m4a', '.aac', '.ogg', '.oga', '.opus', '.flac', '.wma', '.amr'}
IGNORED = {
    **dict.fromkeys(('.mp4', '.mov', '.avi', '.mkv', '.webm', '.wmv', '.m4v', '.3gp', '.mpg', '.mpeg'),
                    'Fichier vidéo : la transcription vidéo n’est pas prise en charge.'),
    **dict.fromkeys(('.zip', '.rar', '.7z', '.tar', '.gz', '.tgz', '.bz2', '.xz'),
                    'Archive : extrayez-la puis importez son contenu.'),
    **dict.fromkeys(('.exe', '.dll', '.so', '.dylib', '.app', '.msi', '.dmg', '.iso', '.bin'),
                    'Programme ou image disque : non pris en charge.'),
}
SYSTEM_FILES = {'.ds_store', 'thumbs.db', 'desktop.ini', '.localized'}
OFFICE_TIMEOUT = 600


@dataclass(frozen=True)
class Attachment:
    name: str
    content: bytes


def classify(filename):
    """Circuit d'un fichier selon son nom : pdf, text, html, office, image, email ou audio.
    Un fichier refusé lève InvalidUpload avec sa raison."""
    name = Path(filename.replace('\\', '/')).name
    suffix = Path(name).suffix.lower()
    if name.lower() in SYSTEM_FILES or name.startswith('._') or name.startswith('~$'):
        raise InvalidUpload('Fichier système ou temporaire ignoré.')
    if suffix in IGNORED:
        raise InvalidUpload(IGNORED[suffix])
    if suffix == '.pdf':
        return 'pdf'
    for kind, suffixes in (('html', HTML), ('office', OFFICE), ('image', IMAGE), ('email', EMAIL), ('audio', AUDIO)):
        if suffix in suffixes:
            return kind
    # Texte connu ou extension inconnue : décodé comme texte, refusé s'il est binaire.
    return 'text'


class _Text(HTMLParser):
    BLOCKS = {'p', 'div', 'br', 'li', 'tr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'section', 'article',
              'header', 'footer', 'blockquote', 'pre', 'table', 'ul', 'ol', 'hr', 'title'}
    HIDDEN = {'script', 'style', 'noscript', 'template'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.HIDDEN:
            self.skip += 1
        if tag in self.BLOCKS:
            self.parts.append('\n')

    def handle_endtag(self, tag):
        if tag in self.HIDDEN and self.skip:
            self.skip -= 1
        if tag in self.BLOCKS or tag in {'td', 'th'}:
            self.parts.append('\n' if tag in self.BLOCKS else '\t')

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_to_text(html):
    """Texte lisible d'une page HTML : sans balises, scripts ni styles, paragraphes conservés."""
    parser = _Text()
    parser.feed(html if isinstance(html, str) else decode_text(html))
    parser.close()
    text = ''.join(parser.parts)
    lines = [re.sub(r'[ \t\xa0]+', ' ', line).strip() for line in text.splitlines()]
    return re.sub(r'\n{3,}', '\n\n', '\n'.join(lines)).strip()


def email_parts(filename, content):
    """Texte d'un courriel (en-têtes puis corps) et ses pièces jointes."""
    if Path(filename).suffix.lower() == '.msg':
        return _msg_parts(content)
    message = BytesParser(policy=policy.default).parsebytes(content)
    headers = [(label, message.get(label)) for label in ('From', 'To', 'Cc', 'Date', 'Subject')]
    body = message.get_body(preferencelist=('plain', 'html'))
    text = ''
    if body is not None:
        text = body.get_content()
        if body.get_content_type() == 'text/html':
            text = html_to_text(text)
    attachments = []
    for part in message.iter_attachments():
        data = part.get_payload(decode=True)
        if data:
            attachments.append(Attachment(part.get_filename() or 'piece-jointe', data))
    return _email_text(headers, text), attachments


def _msg_parts(content):
    try:
        import extract_msg
    except ImportError:
        raise InvalidUpload('Courriel Outlook (.msg) : installez extract-msg pour le lire.') from None
    with TemporaryDirectory(prefix='sillage-msg-') as directory:
        path = Path(directory) / 'message.msg'
        path.write_bytes(content)
        message = extract_msg.openMsg(str(path))
        try:
            headers = [('From', message.sender), ('To', message.to), ('Cc', message.cc),
                       ('Date', message.date), ('Subject', message.subject)]
            text = message.body or ''
            if not text.strip() and message.htmlBody:
                text = html_to_text(message.htmlBody)
            attachments = [Attachment(a.longFilename or a.shortFilename or 'piece-jointe', a.data)
                           for a in message.attachments if isinstance(getattr(a, 'data', None), bytes)]
        finally:
            message.close()
    return _email_text(headers, text), attachments


def _email_text(headers, body):
    lines = [f'{label}: {value}' for label, value in headers if value not in (None, '')]
    return '\n'.join(lines) + '\n\n' + (body or '').strip() + '\n'


def soffice():
    return os.environ.get('SPOC_SOFFICE') or shutil.which('soffice') or shutil.which('libreoffice')


def office_to_pdf(source: Path, target: Path, timeout=OFFICE_TIMEOUT):
    """Conversion LibreOffice, avec un profil temporaire pour ne pas gêner une session ouverte."""
    binary = soffice()
    if not binary:
        raise ValueError('LibreOffice est absent du serveur : ce document bureautique ne peut pas être converti.')
    with TemporaryDirectory(prefix='sillage-office-') as directory:
        directory = Path(directory)
        try:
            subprocess.run([binary, f'-env:UserInstallation={(directory / "profile").as_uri()}', '--headless',
                            '--norestore', '--nolockcheck', '--convert-to', 'pdf', '--outdir', str(directory / 'out'),
                            str(source)], check=True, timeout=timeout, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise ValueError('Conversion LibreOffice trop longue (plus de 10 minutes).') from None
        except subprocess.CalledProcessError:
            raise ValueError('LibreOffice n’a pas pu convertir ce document.') from None
        produced = directory / 'out' / (source.stem + '.pdf')
        if not produced.is_file() or produced.stat().st_size == 0:
            raise ValueError('LibreOffice n’a pas pu convertir ce document.')
        temporary = target.with_suffix('.tmp')
        shutil.move(produced, temporary)
        temporary.replace(target)


def image_to_pdf(source: Path, target: Path):
    """Une page de PDF par image (toutes les pages d'un TIFF), orientation EXIF appliquée."""
    from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError
    try:
        from pillow_heif import register_heif_opener
        register_heif_opener()
    except ImportError:
        pass
    try:
        with Image.open(source) as image:
            frames = (ImageSequence.Iterator(image) if image.format == 'TIFF' else [image])
            pages = [ImageOps.exif_transpose(frame).convert('RGB') for frame in frames]
    except (UnidentifiedImageError, OSError):
        raise ValueError('Image illisible ou format d’image non pris en charge.') from None
    if not pages:
        raise ValueError('Image vide.')
    output = BytesIO()
    pages[0].save(output, 'PDF', resolution=200.0, save_all=True, append_images=pages[1:])
    temporary = target.with_suffix('.tmp')
    temporary.write_bytes(output.getvalue())
    temporary.replace(target)


def convert_to_pdf(source: Path, target: Path):
    kind = classify(source.name)
    if kind == 'office':
        office_to_pdf(source, target)
    elif kind == 'image':
        image_to_pdf(source, target)
    else:
        raise ValueError('Conversion en PDF non prévue pour ce format.')
