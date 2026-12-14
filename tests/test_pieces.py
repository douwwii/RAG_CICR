"""Onglet Pièces : pages d'une pièce, brouillons de correction OCR, relecture page par page."""
import json
import time
import unittest
from unittest.mock import patch

import test_web
from test_ocr import fake_transcribe
from test_web import pdf_bytes


class PieceTests(unittest.TestCase):
    setUp = test_web.WebTests.setUp
    tearDown = test_web.WebTests.tearDown
    wait = test_web.WebTests.wait

    def upload(self, content, name='pieces.pdf'):
        return self.client.post('/api/dossiers/A/imports', files={
            'file': (name, content, 'application/pdf')}).json()['job']

    def mixed(self):
        """Pièce importée avant l’OCR du document entier : seule sa page scannée (la 2e) a été
        transcrite, indexée avec son OCR non relu. Ces pièces restent dans les dossiers existants."""
        with patch('ocr.transcribe', fake_transcribe()), \
                patch('ocr.pages_to_transcribe', lambda extraction: extraction.empty_pages), \
                patch('ocr.extended_selection', lambda selected, page_count: selected):
            job = self.wait(self.upload(pdf_bytes('Lina a ete vue pres du hangar.', '',
                                                  'Elle portait un sac rouge.')))
        self.assertEqual(job['status'], 'done', job)
        return job

    def route(self, doc, suffix=''):
        return f'/api/dossiers/A/documents/{doc}{suffix}'

    def exact_flags(self, term):
        hits = self.client.post('/api/dossiers/A/search', json={
            'question': term, 'mode': 'exact', 'analysis': False}).json()['results']
        return [hit.get('ocr_unreviewed', False) for hit in hits]

    def test_pages_mix_digital_and_ocr_text(self):
        doc = self.mixed()['document_id']
        pages = self.client.get(self.route(doc, '/pages')).json()
        self.assertEqual([(p['page'], p['origin'], p['reviewed']) for p in pages],
                         [(1, 'digital', None), (2, 'ocr', False), (3, 'digital', None)])
        self.assertIn('Lina a ete vue', pages[0]['text'])
        self.assertIn('Lina au hangar. Physical page 2.', pages[1]['text'])
        self.assertEqual(pages[1]['observations'], 'Photo floue dans la marge.')
        self.assertEqual(pages[1]['image_description'], 'Un utilitaire blanc.')
        self.assertNotIn('draft', pages[1])
        # Transcription publiée seule, sans la description d'image ajoutée au texte indexé.
        published = self.service.ocr_state('A', doc)['pages'][0]['transcription']
        self.assertEqual(pages[1]['transcription'], published)
        self.assertNotIn('transcription', pages[0])

    def test_reviewing_a_page_updates_search_flag_without_reindexing(self):
        job = self.mixed()
        doc = job['document_id']
        before = self.service.artifact('A', doc)
        self.assertIn(True, self.exact_flags('Physical'))
        response = self.client.put(self.route(doc, '/ocr/pages/2'), json={'reviewed': True})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['reviewed'])
        after = self.service.artifact('A', doc)
        self.assertEqual(after['ocr'], dict(pages=[2], reviewed_pages=[2]))
        self.assertEqual({k: v for k, v in after.items() if k != 'ocr'},
                         {k: v for k, v in before.items() if k != 'ocr'})
        self.assertEqual(self.service.jobs.get(job['job_id'])['status'], 'done')
        self.assertEqual(self.exact_flags('Physical'), [False])
        # Une page numérique n'a pas de relecture OCR.
        self.assertEqual(self.client.put(self.route(doc, '/ocr/pages/1'), json={'reviewed': True}).status_code, 400)

    def test_draft_survives_and_publish_reindexes(self):
        job = self.mixed()
        doc = job['document_id']
        response = self.client.put(self.route(doc, '/ocr/pages/2'), json={
            'transcription': 'Lina au garage du port.', 'image_description': 'Une camionnette blanche.'})
        self.assertEqual(response.status_code, 200, response.text)
        page = self.client.get(self.route(doc, '/pages')).json()[1]
        self.assertEqual(page['draft'], dict(transcription='Lina au garage du port.',
                                             image_description='Une camionnette blanche.'))
        self.assertIn('Lina au hangar', page['text'])  # le texte publié ne change pas avant publication
        response = self.client.post(self.route(doc, '/ocr/publish'))
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(self.wait(job)['status'], 'done')
        page = self.client.get(self.route(doc, '/pages')).json()[1]
        self.assertIn('Lina au garage du port.', page['text'])
        self.assertEqual(page['image_description'], 'Une camionnette blanche.')
        self.assertTrue(page['reviewed'])
        self.assertNotIn('draft', page)
        self.assertEqual(self.exact_flags('garage'), [False])
        # Sans brouillon, rien à publier.
        self.assertEqual(self.client.post(self.route(doc, '/ocr/publish')).status_code, 400)

    def test_draft_equal_to_text_is_dropped(self):
        doc = self.mixed()['document_id']
        self.client.put(self.route(doc, '/ocr/pages/2'), json={'transcription': 'Autre texte.'})
        original = self.service.ocr_state('A', doc)['pages'][0]['transcription']
        response = self.client.put(self.route(doc, '/ocr/pages/2'), json={'transcription': original})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn('draft', response.json())

    def test_page_edit_refused_while_busy(self):
        job = self.mixed()
        doc = job['document_id']
        self.service.jobs.update(job['job_id'], status='running', stage='Découpage')
        state = self.service.ocr_state('A', doc)
        for body in ({'reviewed': True}, {'transcription': 'X'}):
            self.assertEqual(self.client.put(self.route(doc, '/ocr/pages/2'), json=body).status_code, 409)
        self.assertEqual(self.client.post(self.route(doc, '/ocr/publish')).status_code, 409)
        self.assertEqual(self.service.ocr_state('A', doc), state)

    def test_retry_page_result_becomes_draft(self):
        job = self.mixed()
        doc = job['document_id']
        self.client.put(self.route(doc, '/ocr/pages/2'), json={'reviewed': True})
        done = []
        def fake_page(pdf, page, **options):
            done.append(page)
            return dict(transcription='Relu : Lina au port.', observations='Plus net.',
                        image_description='Un fourgon.')
        with patch('ocr.transcribe_page', fake_page):
            response = self.client.post(self.route(doc, '/ocr/pages/2/retry'))
            self.assertEqual(response.status_code, 202, response.text)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                page = self.client.get(self.route(doc, '/pages')).json()[1]
                if not page.get('retrying') and 'draft' in page:
                    break
                time.sleep(.01)
        self.assertEqual(done, [2])
        self.assertEqual(page['draft'], dict(transcription='Relu : Lina au port.', image_description='Un fourgon.'))
        self.assertIn('Lina au hangar', page['text'])
        self.assertFalse(page['reviewed'])
        self.assertEqual(self.service.jobs.get(job['job_id'])['status'], 'done')
        # Relire une page numérique est refusé.
        self.assertEqual(self.client.post(self.route(doc, '/ocr/pages/1/retry')).status_code, 400)

    def test_draft_follows_document_move(self):
        doc = self.mixed()['document_id']
        self.client.put(self.route(doc, '/ocr/pages/2'), json={'transcription': 'Brouillon conservé.'})
        response = self.client.post(self.route(doc, '/move'), json={'destination': 'B'})
        self.assertEqual(response.status_code, 200, response.text)
        page = self.client.get(f'/api/dossiers/B/documents/{doc}/pages').json()[1]
        self.assertEqual(page['draft']['transcription'], 'Brouillon conservé.')

    def test_text_piece_has_no_pages(self):
        response = self.client.post('/api/dossiers/A/imports', files={
            'file': ('note.txt', 'Une note.'.encode(), 'text/plain')})
        doc = self.wait(response.json()['job'])['document_id']
        self.assertEqual(self.client.get(self.route(doc, '/pages')).json(), [])



class IngestionTests(unittest.TestCase):
    setUp = test_web.WebTests.setUp
    tearDown = test_web.WebTests.tearDown
    wait = test_web.WebTests.wait
    upload = PieceTests.upload
    mixed = PieceTests.mixed

    def documents(self):
        return {d['document_id']: d for d in self.client.get('/api/dossiers/A/documents').json()}

    def test_documents_count_unreviewed_pages(self):
        doc = self.mixed()['document_id']
        listed = self.documents()[doc]
        self.assertEqual(listed['unreviewed_pages'], 1)
        self.assertIsNone(listed['parent_document_id'])
        self.assertRegex(listed['created_at'], r'^\d{4}-\d\d-\d\dT')
        self.client.put(f'/api/dossiers/A/documents/{doc}/ocr/pages/2', json={'reviewed': True})
        self.assertEqual(self.documents()[doc]['unreviewed_pages'], 0)

    def test_ingestion_counts_and_eta(self):
        from ocr import save, sidecar
        ready = self.mixed()['document_id']
        path = sidecar(self.service.data_path / (ready + '.pdf'))
        state = json.loads(path.read_text(encoding='utf-8'))
        state['pages'][0]['seconds'] = 10.0
        save(path, state)
        with patch('ocr.transcribe', side_effect=ConnectionError('tunnel absent')):
            failed = self.wait(self.upload(pdf_bytes('', '', ''), 'scan.pdf'))
        self.assertEqual(failed['status'], 'error', failed)
        summary = self.client.get('/api/dossiers/A/ingestion').json()
        self.assertEqual((summary['ready'], summary['attention'], summary['waiting_ocr']), (1, 1, 0))
        self.assertIsNone(summary['ocr'])
        # OCR en cours : une page sur trois faite en 30 s ; moyenne du dossier 20 s.
        path = sidecar(self.service.data_path / (failed['document_id'] + '.pdf'))
        state = json.loads(path.read_text(encoding='utf-8'))
        state['pages'] = [dict(page=1, transcription='Texte.', observations='', image_description='',
                               raw='', seconds=30.0)]
        save(path, state)
        self.service.jobs.update(failed['job_id'], status='running', stage='OCR : 2/3')
        summary = self.client.get('/api/dossiers/A/ingestion').json()
        self.assertEqual(summary['ocr'], dict(document_id=failed['document_id'], name='scan.pdf', page=2, pages=3))
        self.assertEqual((summary['attention'], summary['ocr_pages_left'], summary['eta_seconds']), (0, 2, 40))

    def test_import_reports_keep_last_twenty(self):
        for index in range(22):
            response = self.client.post('/api/dossiers/A/import-reports', json=dict(
                root=f'Affaire {index}', ignored=[dict(path=f'Affaire {index}/son.mp3', reason='Audio')],
                duplicates=[]))
            self.assertEqual(response.status_code, 201, response.text)
        reports = self.client.get('/api/dossiers/A/import-reports').json()
        self.assertEqual([r['root'] for r in reports[:2]], ['Affaire 21', 'Affaire 20'])
        self.assertEqual(len(reports), 20)
        self.assertEqual(reports[0]['ignored'], [dict(path='Affaire 21/son.mp3', reason='Audio')])
        self.assertEqual(self.client.get('/api/dossiers/B/import-reports').json(), [])
        too_long = dict(root='X', ignored=[dict(path='p' * 1001, reason='r')], duplicates=[])
        self.assertEqual(self.client.post('/api/dossiers/A/import-reports', json=too_long).status_code, 422)

    def test_email_attachments_know_their_parent(self):
        from test_file_formats import eml
        content = eml([('pv.pdf', pdf_bytes('Proces-verbal du hangar.'), 'application', 'pdf')])
        body = self.client.post('/api/dossiers/A/imports', files={
            'file': ('mail.eml', content, 'message/rfc822')}).json()
        mail = self.wait(body['job'])['document_id']
        child = self.wait(body['attachments'][0]['job'])['document_id']
        documents = self.documents()
        self.assertEqual(documents[child]['parent_document_id'], mail)
        self.assertIsNone(documents[mail]['parent_document_id'])


if __name__ == '__main__':
    unittest.main()
