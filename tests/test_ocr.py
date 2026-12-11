"""OCR simulé : reprise, absence de publication prématurée et provenance."""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from config import OllamaConfig
from ocr import client as ocr_client, transcribe, save, sidecar, extracted, parse_page
import test_web
from test_summaries import Model as SummaryModel
from test_web import pdf_bytes

class FakeInkling:
    config = OllamaConfig(model_name='inkling-test')
    def __init__(self, fail=None):
        self.calls = 0
        self.fail = fail
    def installed_models(self):
        return {'inkling-test': 'sha256-test'}
    def _request(self, path, payload):
        self.calls += 1
        if self.calls == self.fail:
            raise TimeoutError()
        page = payload['messages'][1]['content']
        return dict(done=True, done_reason='stop', message=dict(content=json.dumps(dict(
            transcription='Lina au hangar. ' + page, observations='Photo floue dans la marge.',
            image_description='Un utilitaire blanc.' if page == 'Physical page 2.' else ''))))

class OCRTests(unittest.TestCase):
    def test_unlimited_generation_reaches_the_transport(self):
        llm = ocr_client()
        self.assertIsNone(llm.config.timeout_seconds)
        self.assertEqual(llm.config.num_predict, -1)
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'scan.pdf'
            pdf.write_bytes(pdf_bytes('one'))
            save(sidecar(pdf), dict(pages=[], revisions=[], approved=None))
            raw = '## Transcription\n\nTexte complet.\n\n## Observations\n\n## Image descriptions\n'
            response = dict(done=True, done_reason='stop', message=dict(content=raw))
            with patch.object(llm, 'installed_models', return_value={llm.config.model_name: 'digest'}), \
                    patch.object(llm, '_request', return_value=response) as request:
                state = transcribe(pdf, lambda _: None, transport=llm, renderer=lambda *_: b'image')
            self.assertEqual(request.call_args.args[1]['options']['num_predict'], -1)
            self.assertNotIn('format', request.call_args.args[1])
            self.assertEqual(state['pages'][0]['transcription'], 'Texte complet.')
            self.assertEqual(state['pages'][0]['observations'], '')
            self.assertEqual(state['pages'][0]['image_description'], '')
            self.assertEqual(state['pages'][0]['raw'], raw)
            # Consigne en anglais ; les descriptions d'image suivent la langue du dossier, anglais par défaut.
            system = request.call_args.args[1]['messages'][0]['content']
            self.assertIn('briefly describe in English', system)
            with patch.object(llm, 'installed_models', return_value={llm.config.model_name: 'digest'}), \
                    patch.object(llm, '_request', return_value=response) as request:
                transcribe(pdf, lambda _: None, transport=llm, renderer=lambda *_: b'image', language='es')
            self.assertIn('briefly describe in Spanish', request.call_args.args[1]['messages'][0]['content'])

    def test_sections_keep_observations_out_of_indexed_text(self):
        raw = '## Transcription\r\n\r\nLigne 1\r\nLigne 2\r\n\r\n## Observations\r\n\r\nPhoto floue.'
        page = parse_page(raw)
        self.assertEqual(page.transcription, 'Ligne 1\r\nLigne 2')
        self.assertEqual(page.observations, 'Photo floue.')
        with self.assertRaises(ValueError):
            parse_page(raw, require_description=True)
        described = parse_page(raw + "\r\n## Image descriptions\r\nUn utilitaire blanc.",
                               require_description=True)
        self.assertEqual(described.image_description, 'Un utilitaire blanc.')
        # L'intitulé français des transcriptions antérieures reste lu.
        legacy = parse_page(raw + "\r\n## Descriptions d'image\r\nUn utilitaire blanc.", require_description=True)
        self.assertEqual(legacy.image_description, 'Un utilitaire blanc.')
        for invalid in ('## Transcription\nTexte sans observations.',
                        'Préambule\n' + raw,
                        raw + '\n## Transcription\nSection répétée.',
                        '## Observations\nRemarque\n## Transcription\nTexte'):
            with self.subTest(raw=invalid), self.assertRaises(ValueError):
                parse_page(invalid)

    def test_invalid_unconstrained_output_never_checkpoints(self):
        for raw in ('Texte hors JSON.', '{"transcription":"inachevée',
                    '{"transcription":42,"observations":""}'):
            with self.subTest(raw=raw), tempfile.TemporaryDirectory() as directory:
                pdf = Path(directory) / 'scan.pdf'
                pdf.write_bytes(pdf_bytes('one'))
                save(sidecar(pdf), dict(pages=[], revisions=[], approved=None))
                llm = FakeInkling()
                response = dict(done=True, done_reason='stop', message=dict(content=raw))
                with patch.object(llm, '_request', return_value=response):
                    with self.assertRaises(ValueError):
                        transcribe(pdf, lambda _: None, transport=llm, renderer=lambda *_: b'image')
                state = json.loads(sidecar(pdf).read_text())
                self.assertEqual(state['pages'], [])
                self.assertIsNone(state['approved'])

    def test_prompt_change_preserves_the_previous_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            prompt = root / 'prompts/ocr/v4-english.txt'
            prompt.parent.mkdir(parents=True)
            prompt.write_text('Anciennes consignes.')
            pdf = root / 'scan.pdf'
            pdf.write_bytes(pdf_bytes('one', 'two'))
            save(sidecar(pdf), dict(pages=[], revisions=[], approved=None))
            with patch('ocr.ROOT', root):
                with self.assertRaises(TimeoutError):
                    transcribe(pdf, lambda _: None, transport=FakeInkling(fail=2), renderer=lambda *_: b'image')
                previous = json.loads(sidecar(pdf).read_text())
                save(sidecar(pdf), dict(previous, retry_page=1))
                prompt.write_text('Nouvelles consignes.')
                state = transcribe(pdf, lambda _: None, transport=FakeInkling(), renderer=lambda *_: b'image')
            self.assertEqual(len(state['pages']), 2)
            self.assertEqual(state['previous_runs'][0]['pages'], previous['pages'])
            self.assertEqual(state['previous_runs'][0]['prompt'], 'Anciennes consignes.')

    def test_removing_token_cap_preserves_completed_pages(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'scan.pdf'
            pdf.write_bytes(pdf_bytes('one', 'two', 'three'))
            save(sidecar(pdf), dict(pages=[], revisions=[], approved=None))
            capped = FakeInkling(fail=2)
            capped.config = capped.config.model_copy(update={'num_predict': 16384, 'timeout_seconds': None})
            with self.assertRaises(TimeoutError):
                transcribe(pdf, lambda _: None, transport=capped, renderer=lambda *_: b'image')
            completed = json.loads(sidecar(pdf).read_text())['pages'][0]
            unlimited = FakeInkling()
            unlimited.config = capped.config.model_copy(update={'num_predict': -1})
            state = transcribe(pdf, lambda _: None, transport=unlimited, renderer=lambda *_: b'image')
            self.assertEqual(unlimited.calls, 2)
            self.assertEqual(state['pages'][0], completed)
            self.assertEqual(state['config']['num_predict'], -1)

    def test_checkpoint_resume_and_approved_pages(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'scan.pdf'
            pdf.write_bytes(pdf_bytes('one','two','three'))
            save(sidecar(pdf), dict(pages=[], revisions=[], approved=None))
            failing = FakeInkling(fail=2)
            with self.assertRaises(TimeoutError):
                transcribe(pdf, lambda _: None, transport=failing, renderer=lambda *_: b'image')
            self.assertEqual(len(json.loads(sidecar(pdf).read_text())['pages']), 1)
            resumed = FakeInkling()
            state = transcribe(pdf, lambda _: None, transport=resumed, renderer=lambda *_: b'image')
            self.assertEqual(resumed.calls, 2)
            with self.assertRaises(ValueError): extracted(pdf)
            state['approved'] = state['pages']; save(sidecar(pdf), state)
            result = extracted(pdf)
            self.assertEqual(result.page_range(result.pages[2].start, result.pages[2].end), (3, 3))
            self.assertNotIn('Description', result.text)
            self.assertEqual(result.image_descriptions, [(2, 'Un utilitaire blanc.')])
            state['retry_page'] = 2; state['approved'] = None; save(sidecar(pdf), state)
            before = resumed.calls
            state = transcribe(pdf, lambda _: None, transport=resumed, renderer=lambda *_: b'image')
            self.assertEqual(resumed.calls - before, 1)
            self.assertEqual(len(state['pages']), 3)
            self.assertEqual(len(state['revisions']), 1)

    def test_truncated_output_never_checkpoints_or_publishes(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'scan.pdf'; pdf.write_bytes(pdf_bytes('one'))
            save(sidecar(pdf), dict(pages=[], revisions=[], approved=None))
            llm = FakeInkling()
            with patch.object(llm, '_request', return_value={'done': True, 'done_reason': 'length'}):
                with self.assertRaises(ValueError):
                    transcribe(pdf, lambda _: None, transport=llm, renderer=lambda *_: b'image')
            self.assertEqual(json.loads(sidecar(pdf).read_text())['pages'], [])


class OCRWebTests(unittest.TestCase):
    setUp = test_web.WebTests.setUp
    tearDown = test_web.WebTests.tearDown
    wait = test_web.WebTests.wait
    def test_review_edit_publish_and_scope(self):
        real = transcribe
        def fake(pdf, progress, **options):
            return real(pdf, progress, transport=FakeInkling(), renderer=lambda *_: b'image', **options)
        with patch('ocr.transcribe', fake):
            refused=self.client.post('/api/dossiers/A/ocr-imports',files={'file':('scan.pdf',pdf_bytes('one'),'application/pdf')})
            self.assertEqual(refused.status_code,400)
            self.assertEqual(self.client.get('/api/dossiers/A/documents').json(),[])
            response = self.client.post('/api/dossiers/__ocr_workspace__/ocr-imports', files={
                'file': ('scan.pdf', pdf_bytes('one', 'two'), 'application/pdf')})
            self.assertEqual(response.status_code, 202)
            job = response.json()['job']; doc = job['document_id']
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                current = self.service.jobs.get(job['job_id'])
                if current['status'] in {'review', 'error'}: break
                time.sleep(.01)
            self.assertEqual(current['status'], 'review')
            self.assertEqual(self.service.retrieve_candidates('A', 'Lina'), [])
            route = f'/api/dossiers/__ocr_workspace__/documents/{doc}/ocr'
            self.assertEqual(self.client.get(route.replace('/__ocr_workspace__/', '/B/')).status_code, 404)
            state = self.client.get(route).json()
            texts = [p['transcription'] for p in state['pages']]
            self.assertEqual(self.client.put(route, json={'pages':texts, 'publish':True}).status_code, 400)
            self.assertEqual(self.client.get('/api/dossiers/A/documents').json(),[])
            self.assertNotIn('__ocr_workspace__',[d['dossier_id'] for d in self.client.get('/api/dossiers').json()])
            descriptions = ['', 'Un utilitaire blanc au portail.\n\nUne moto rouge.']
            self.assertEqual(self.client.put(route, json={'image_descriptions': descriptions[:1]}).status_code, 400)
            self.assertEqual(self.client.put(route, json={
                'pages': texts, 'image_descriptions': descriptions, 'publish': True, 'destination': 'A',
            }).status_code, 200)
            route=f'/api/dossiers/A/documents/{doc}/ocr'
            self.assertEqual(self.wait(job)['status'], 'done')
            artifact = self.service.artifact('A', doc)
            self.assertEqual(artifact['extraction_kind'], 'ocr')
            self.assertNotIn('utilitaire', artifact['text'])
            self.assertNotIn('Photo floue', artifact['image_descriptions'])
            hits = self.client.post('/api/dossiers/A/search', json={
                'question': 'Quel véhicule voit-on ?', 'top_k': 5,
            }).json()['results']
            passages = [hit for hit in hits if hit.get('content_kind') != 'image_description']
            self.assertTrue(passages)
            self.assertTrue(all(hit['document_id'] == doc and hit['kind'] == 'pdf'
                                and 1 <= hit['page_start'] <= hit['page_end'] <= 2 for hit in passages))
            images = [hit for hit in hits if hit.get('content_kind') == 'image_description']
            descriptions_page_two = descriptions[1].split('\n\n')
            self.assertCountEqual([(hit['text'], hit['page_start'], hit['page_end']) for hit in images],
                                  [(description, 2, 2) for description in descriptions_page_two])
            self.assertEqual(self.client.get(f'/api/dossiers/A/documents/{doc}/file').content,
                             pdf_bytes('one', 'two'))
            sources = self.service.general.snapshot('A')['sources']
            ref, = (ref for ref, source in sources.items() if source['text'] == descriptions_page_two[0])
            citation = self.client.get(f'/api/dossiers/A/overview/sources/{ref}').json()
            self.assertEqual((citation['text'], citation['page'], citation['content_kind']),
                             (descriptions_page_two[0], 2, 'image_description'))
            self.assertEqual(self.client.get(f'/api/dossiers/B/overview/sources/{ref}').status_code, 400)
            texts[0] = 'Texte corrigé.'
            self.assertEqual(self.client.put(route, json={'pages':texts}).status_code, 200)
            self.assertEqual(self.service.jobs.get(job['job_id'])['status'], 'review')
            self.assertEqual(self.service.retrieve_candidates('A', 'Lina'), [])

    def test_publish_visual_only_document_and_move_it(self):
        pdf = pdf_bytes('')
        with patch.object(FakeInkling, '_request', return_value=dict(
            done=True, message=dict(content='## Transcription\n\n## Observations\n\n'
                                    '## Descriptions d’image\nUn utilitaire blanc.'),
        )), patch('ocr.transcribe', wraps=lambda path, progress, **options: transcribe(
            path, progress, transport=FakeInkling(), renderer=lambda *_: b'image', **options,
        )):
            response = self.client.post('/api/dossiers/__ocr_workspace__/ocr-imports',
                                        files={'file': ('photo.pdf', pdf, 'application/pdf')})
            job = response.json()['job']
            self.service.executor.submit(lambda: None).result(timeout=5)

        doc = job['document_id']
        self.assertEqual(self.service.jobs.get(job['job_id'])['status'], 'review')
        route = f'/api/dossiers/__ocr_workspace__/documents/{doc}/ocr'
        self.assertEqual(self.client.put(route, json={
            'image_descriptions': [''], 'publish': True, 'destination': 'A',
        }).status_code, 400)
        with patch.object(self.service.general, 'client', return_value=SummaryModel()):
            self.assertEqual(self.client.put(route, json={'publish': True, 'destination': 'A'}).status_code, 200)
            self.assertEqual(self.wait(job)['status'], 'done')
            self.service.executor.submit(lambda: None).result(timeout=5)
            self.service.general.executor.submit(lambda: None).result(timeout=5)
            answer = self.client.post('/api/dossiers/A/general/questions',
                                      json={'question': 'Quel véhicule voit-on ?', 'language': 'fr'})
            self.assertEqual(answer.status_code, 200, answer.text)
            ref, = answer.json()['claims'][0]['source_ids']
            citation = self.client.get(f'/api/dossiers/A/overview/sources/{ref}').json()
            self.assertEqual((citation['text'], citation['page']), ('Un utilitaire blanc.', 1))
        self.assertIsNone(self.service.artifact('A', doc)['segmentation'])
        self.assertEqual(self.client.post(f'/api/dossiers/A/documents/{doc}/move',
                                          json={'destination': 'B'}).status_code, 200)
        self.assertEqual(self.service.retrieve_candidates('A', 'Utilitaire'), [])
        hit, = self.service.retrieve_candidates('B', 'Utilitaire')
        self.assertEqual((hit['text'], hit['page_start']), ('Un utilitaire blanc.', 1))
