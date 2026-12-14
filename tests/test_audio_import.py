"""Import audio et corrections dans le même index que les pièces numériques."""
from threading import Event
import unittest
from unittest.mock import patch

import test_web
from audio_transcription import read_segments, render


def fake_transcribe(original, playback, language, stage, stopping):
    stage('Audio : transcription Cohere')
    playback.write_bytes(b'0123456789')
    return dict(model='Cohere de test', reviewed=False, segments=[
        dict(text='A las nueve salió.', start_ms=1000, end_ms=2500, words=[[0, 1000], [5, 1250]]),
        dict(text='Lina tomó el tren para Narbona.', start_ms=6000, end_ms=9500,
             words=[[0, 6000], [5, 6800], [13, 7520], [23, 8900]]),
    ])


class AudioAlignmentTests(unittest.TestCase):
    def test_cut_for_review_keeps_verbatim_text_and_unicode_offsets(self):
        state = dict(model='test', reviewed=False, revision='1',
                     segments=read_segments({'transcription': [{
                         'text': '¿Lina?  Sí, Narbona.',
                         'words': [{'text': word, 'offsets': {'from': ms, 'to': ms + 100}}
                                   for word, ms in [('Lina', 100), ('Sí', 6800), ('Narbona', 7500)]],
                     }]}))
        content, metadata = render(state)
        lyrics = content.decode('utf-8')
        self.assertEqual(lyrics, '¿Lina?  Sí, Narbona.')
        self.assertEqual([(x['start'], x['end'], x['start_ms']) for x in metadata['cues']],
                         [(0, 6, 100), (8, 20, 6800)])
        self.assertEqual(metadata['cues'][1]['words'][1], [12, 7500])


class AudioImportTests(unittest.TestCase):
    setUp = test_web.WebTests.setUp
    tearDown = test_web.WebTests.tearDown
    wait = test_web.WebTests.wait
    base = '/api/dossiers/A'

    def upload_audio(self):
        return self.client.post(self.base + '/imports', files={'file': ('appel.WAV', b'original', 'audio/wav')},
                                data={'folder': 'Import/Auditions'})

    def search(self, word, mode='exact', dossier='A'):
        response = self.client.post(f'/api/dossiers/{dossier}/search', json={
            'question': word, 'mode': mode, 'analysis': False})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['results']

    def test_mixed_import_search_original_range_and_review(self):
        running, release = Event(), Event()

        def delayed(*args):
            running.set()
            if not release.wait(5):
                raise TimeoutError
            return fake_transcribe(*args)

        with patch('audio_transcription.transcribe', side_effect=delayed) as asr:
            job = self.upload_audio().json()['job']
            try:
                self.assertTrue(running.wait(2))
                note = self.client.post(self.base + '/imports', files={
                    'file': ('notes.txt', b'Mot de recherche dossier', 'text/plain')},
                    data={'folder': 'Import/Notes'}).json()['job']
                self.assertEqual(self.wait(note)['status'], 'done')
                self.assertEqual(self.search('Narbona'), [])
            finally:
                release.set()
            self.assertEqual(self.wait(job)['status'], 'done')
            self.assertEqual(self.upload_audio().status_code, 200)
            self.assertEqual(asr.call_count, 1)

        doc = job['document_id']
        url = f'{self.base}/documents/{doc}'
        listing = self.client.get(self.base + '/documents').json()
        item = next(document for document in listing if document['document_id'] == doc)
        self.assertEqual(item['folder'], 'Import/Auditions')
        self.assertTrue(item['audio'] and item['audio_unreviewed'])
        self.assertEqual(self.client.get(url + '/source-file').content, b'original')
        response = self.client.get(url + '/audio', headers={'Range': 'bytes=3-5'})
        self.assertEqual((response.status_code, response.content), (206, b'345'))
        self.assertEqual(self.client.get(url.replace('/A/', '/B/') + '/audio').status_code, 404)
        hit, = self.search('Narbona')
        self.assertEqual((hit['document_id'], hit['audio_ms'], hit['audio_unreviewed']), (doc, 8900, True))
        self.assertTrue(any(hit.get('audio_unreviewed') for hit in self.search('Narbona', 'semantic')))
        fused, = self.search('"Narbona"', 'semantic_exact')
        self.assertEqual(fused['audio_ms'], 8900)
        self.assertFalse(self.search('Narbona', dossier='B'))

        source = self.client.get(url + '/source').json()
        self.assertEqual(source['text'][hit['start']:hit['end']], hit['text'])
        self.assertEqual(source['audio']['cues'][1]['start_ms'], 6000)
        export = self.client.get(url + '/audio/transcript.txt')
        self.assertIn('[00:00:06.000 → 00:00:09.500] Lina tomó el tren para Narbona.', export.text)
        edit = dict(revision=source['audio']['revision'], edits={1: 'Lina tomó el tren para Barcelona.'}, reviewed=True)
        response = self.client.post(url + '/audio/publish', json=edit)
        self.assertEqual(response.status_code, 202, response.text)
        self.assertEqual(self.wait(response.json())['status'], 'done')
        self.assertFalse(self.search('Narbona'))
        hit, = self.search('Barcelona')
        self.assertEqual((hit['audio_ms'], hit['audio_unreviewed']), (6000, False))
        self.assertEqual(self.client.post(url + '/audio/publish', json=edit).status_code, 409)

    def test_retry_uses_the_original_for_a_job_without_any_transcript(self):
        with patch('audio_transcription.transcribe', side_effect=ValueError('Erreur simulée.')), \
                self.assertLogs('web.audio', level='ERROR'):
            job = self.wait(self.upload_audio().json()['job'])
        self.assertEqual(job['status'], 'error')
        url = f"{self.base}/documents/{job['document_id']}"
        self.assertEqual(self.client.get(url + '/source').status_code, 404)
        with patch('audio_transcription.transcribe', side_effect=fake_transcribe):
            retry = self.client.post(url + '/retry').json()['job']
            self.assertEqual(self.wait(retry)['status'], 'done')
        self.assertEqual(retry['document_id'], job['document_id'])
