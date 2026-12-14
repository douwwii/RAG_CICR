"""Formats d'import : classement, conversions en PDF ou en texte, courriels et pièces jointes."""
from email.message import EmailMessage
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from PIL import Image
from pypdf import PdfReader

from file_formats import classify, email_parts, html_to_text, image_to_pdf, office_to_pdf, soffice
from text_extraction import InvalidUpload
import test_web
from test_ocr import fake_transcribe
from test_web import pdf_bytes


def png(color='red', size=(40, 30)):
    output = BytesIO()
    Image.new('RGB', size, color).save(output, 'PNG')
    return output.getvalue()


def eml(attachments=()):
    message = EmailMessage()
    message['From'] = 'Sami <sami@example.org>'
    message['To'] = 'Lina <lina@example.org>'
    message['Subject'] = 'Rendez-vous au hangar'
    message['Date'] = 'Mon, 02 Dec 2024 10:00:00 +0100'
    message.set_content('Je te retrouve au hangar a 18 h.')
    for name, content, maintype, subtype in attachments:
        message.add_attachment(content, maintype=maintype, subtype=subtype, filename=name)
    return message.as_bytes()


class ClassificationTests(unittest.TestCase):
    def test_each_family_has_its_circuit_and_refusals_give_a_reason(self):
        expected = {'scan.PDF': 'pdf', 'notes.txt': 'text', 'sans-extension': 'text', 'page.html': 'html',
                    'audition.docx': 'office', 'tableau.xlsx': 'office', 'lettre.rtf': 'office',
                    'photo.JPG': 'image', 'iphone.heic': 'image', 'mail.eml': 'email', 'outlook.msg': 'email',
                    'appel.MP3': 'audio', 'audition.opus': 'audio'}
        for name, kind in expected.items():
            with self.subTest(name=name):
                self.assertEqual(classify(name), kind)
        for name, reason in (('video.mov', 'vidéo'), ('pieces.zip', 'Archive'),
                             ('.DS_Store', 'système'), ('Thumbs.db', 'système'), ('~$audition.docx', 'système')):
            with self.subTest(name=name), self.assertRaisesRegex(InvalidUpload, reason):
                classify(name)


class ConversionTests(unittest.TestCase):
    def test_html_keeps_text_and_paragraphs_without_scripts(self):
        text = html_to_text(b'<html><head><title>PV</title><style>p{}</style></head><body>'
                            b'<p>Lina&nbsp;a vu</p><script>alert(1)</script><p>le camion.</p></body></html>')
        self.assertEqual(text, 'PV\n\nLina a vu\n\nle camion.')

    def test_email_text_and_attachments(self):
        text, attachments = email_parts('mail.eml', eml([('pv.pdf', pdf_bytes('Proces-verbal'), 'application', 'pdf')]))
        self.assertIn('From: Sami <sami@example.org>', text)
        self.assertIn('Subject: Rendez-vous au hangar', text)
        self.assertIn('Je te retrouve au hangar a 18 h.', text)
        self.assertEqual([(a.name, a.content[:5]) for a in attachments], [('pv.pdf', b'%PDF-')])

    def test_images_become_one_pdf_page_each(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'photo.png').write_bytes(png())
            image_to_pdf(root / 'photo.png', root / 'photo.pdf')
            self.assertEqual(len(PdfReader(root / 'photo.pdf').pages), 1)
            frames = [Image.new('RGB', (20, 20), color) for color in ('red', 'blue')]
            frames[0].save(root / 'scan.tiff', save_all=True, append_images=frames[1:])
            image_to_pdf(root / 'scan.tiff', root / 'scan.pdf')
            self.assertEqual(len(PdfReader(root / 'scan.pdf').pages), 2)
            (root / 'faux.jpg').write_bytes(b'pas une image')
            with self.assertRaisesRegex(ValueError, 'Image illisible'):
                image_to_pdf(root / 'faux.jpg', root / 'faux.pdf')

    def test_missing_libreoffice_is_reported(self):
        with tempfile.TemporaryDirectory() as directory, patch('file_formats.soffice', return_value=None):
            with self.assertRaisesRegex(ValueError, 'LibreOffice est absent'):
                office_to_pdf(Path(directory) / 'a.docx', Path(directory) / 'a.pdf')

    @unittest.skipUnless(soffice(), 'LibreOffice absent')
    def test_libreoffice_converts_a_document(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'lettre.source.rtf').write_text(r'{\rtf1\ansi Lina a vu le camion blanc.\par}')
            office_to_pdf(root / 'lettre.source.rtf', root / 'lettre.pdf')
            self.assertIn('Lina a vu le camion blanc.', PdfReader(root / 'lettre.pdf').pages[0].extract_text())


class FormatImportTests(unittest.TestCase):
    setUp = test_web.WebTests.setUp
    tearDown = test_web.WebTests.tearDown
    wait = test_web.WebTests.wait

    def post(self, name, content, folder=''):
        return self.client.post('/api/dossiers/A/imports', data={'folder': folder}, files={'file': (name, content)})

    def test_unsupported_files_are_refused_with_their_reason(self):
        response = self.post('video.mov', b'video')
        self.assertEqual(response.status_code, 415)
        self.assertIn('vidéo', response.json()['detail'])

    def test_html_is_indexed_as_text(self):
        job = self.wait(self.post('page.html', b'<p>Lina a vu le camion.</p><script>x()</script>').json()['job'])
        self.assertEqual(job['status'], 'done', job)
        self.assertEqual(self.service.artifact('A', job['document_id'])['text'], 'Lina a vu le camion.')

    def test_photo_is_converted_then_transcribed_and_described(self):
        with patch('ocr.transcribe', fake_transcribe()):
            job = self.wait(self.post('photo.jpg', png()).json()['job'])
        self.assertEqual(job['status'], 'done', job)
        doc = job['document_id']
        self.assertEqual(self.service.artifact('A', doc)['ocr'], dict(pages=[1], reviewed_pages=[]))
        documents = {d['document_id']: d for d in self.client.get('/api/dossiers/A/documents').json()}
        self.assertTrue(documents[doc]['has_source_file'])
        original = self.client.get(f'/api/dossiers/A/documents/{doc}/source-file')
        self.assertEqual(original.content, png())
        self.assertEqual(self.client.get(f'/api/dossiers/A/documents/{doc}/file').content[:5], b'%PDF-')
        # Le PDF produit et l'original disparaissent avec le document.
        self.assertEqual(self.client.delete(f'/api/dossiers/A/documents/{doc}', params={'confirmed': True}).status_code, 200)
        self.assertEqual(list(self.service.data_path.glob(doc + '*')), [])

    def test_unreadable_photo_ends_in_a_visible_error(self):
        with self.assertLogs('web.service', level='ERROR'):
            job = self.wait(self.post('photo.jpg', b'pas une image').json()['job'])
        self.assertEqual(job['status'], 'error')
        self.assertIn('Image illisible', job['error'])

    def test_email_body_and_attachments_become_documents_in_the_same_folder(self):
        content = eml([('pv.pdf', pdf_bytes('Proces-verbal du hangar.'), 'application', 'pdf'),
                       ('appel.mp3', b'ID3', 'audio', 'mpeg')])
        with patch('audio_transcription.transcribe', side_effect=ValueError('Audio de test illisible.')), \
                self.assertLogs('web.audio', level='ERROR'):
            response = self.post('mail.eml', content, folder='Courriels')
            self.assertEqual(response.status_code, 202, response.text)
            body = response.json()
            self.assertEqual(self.wait(body['job'])['status'], 'done')
            pdf, audio = body['attachments']
            self.assertEqual(pdf['name'], 'mail.eml › pv.pdf')
            self.assertEqual(self.wait(pdf['job'])['status'], 'done')
            self.assertEqual(self.wait(audio['job'])['status'], 'error')
        documents = {d['name']: d['folder'] for d in self.client.get('/api/dossiers/A/documents').json()}
        self.assertEqual(documents, {'mail.eml': 'Courriels', 'mail.eml › pv.pdf': 'Courriels',
                                     'mail.eml › appel.mp3': 'Courriels'})


if __name__ == '__main__':
    unittest.main()
