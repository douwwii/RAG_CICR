"""OCR simulé : reprise, absence de publication prématurée et provenance."""
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from config import OllamaConfig
from ocr import client as ocr_client, transcribe, save, sidecar, extracted, parse_page
import test_web
from test_summaries import Model as SummaryModel
from test_web import pdf_bytes

# Les tests de reprise et d'arrêt comptent les appels page après page : une page à la fois ici ;
# les tests du parallélisme fixent eux-mêmes deux pages.
_one_page = patch('ocr.PARALLEL_PAGES', 1)
def setUpModule():
    _one_page.start()
def tearDownModule():
    _one_page.stop()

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
        # Le délai du client borne le silence entre deux morceaux du flux, pas la durée de la réponse.
        self.assertEqual(llm.config.num_predict, -1)
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'scan.pdf'
            pdf.write_bytes(pdf_bytes('one'))
            save(sidecar(pdf), dict(pages=[], revisions=[], approved=None))
            raw = '## Transcription\n\nTexte complet.\n\n## Observations\n\n## Image descriptions\n'
            response = dict(done=True, done_reason='stop', message=dict(content=raw))
            with patch.object(llm, 'installed_models', return_value={llm.config.model_name: 'digest'}), \
                    patch('ocr.stream_chat', return_value=response) as request:
                state = transcribe(pdf, lambda _: None, transport=llm, renderer=lambda *_: b'image')
            self.assertEqual(request.call_args.args[1]['options']['num_predict'], -1)
            self.assertTrue(request.call_args.args[1]['stream'])
            self.assertNotIn('format', request.call_args.args[1])
            self.assertEqual(state['pages'][0]['transcription'], 'Texte complet.')
            self.assertEqual(state['pages'][0]['observations'], '')
            self.assertEqual(state['pages'][0]['image_description'], '')
            self.assertEqual(state['pages'][0]['raw'], raw)
            # Consigne en anglais ; les descriptions d'image suivent la langue du dossier, anglais par défaut.
            system = request.call_args.args[1]['messages'][0]['content']
            self.assertIn('briefly describe in English', system)
            with patch.object(llm, 'installed_models', return_value={llm.config.model_name: 'digest'}), \
                    patch('ocr.stream_chat', return_value=response) as request:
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

    def test_two_pages_are_read_at_once_and_saved_in_order(self):
        # Mesure du 15 déc. 2026 : deux pages à la fois, environ 1,6 fois plus de pages à l'heure.
        import threading
        class Parallel(FakeInkling):
            def __init__(self):
                super().__init__()
                self.lock, self.running, self.most = threading.Lock(), 0, 0
            def _request(self, path, payload):
                with self.lock:
                    self.running += 1
                    self.most = max(self.most, self.running)
                time.sleep(0.15)
                with self.lock:
                    self.running -= 1
                    self.calls += 1
                page = payload['messages'][1]['content']
                return dict(done=True, done_reason='stop', message=dict(content=json.dumps(dict(
                    transcription='Texte. ' + page, observations='', image_description=''))))
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'scan.pdf'
            pdf.write_bytes(pdf_bytes('a', 'b', 'c', 'd', 'e'))
            save(sidecar(pdf), dict(pages=[], revisions=[], approved=None))
            transport = Parallel()
            with patch('ocr.PARALLEL_PAGES', 2):
                state = transcribe(pdf, lambda _: None, transport=transport, renderer=lambda *_: b'image')
            self.assertEqual(transport.most, 2)
            self.assertEqual([page['page'] for page in state['pages']], [1, 2, 3, 4, 5])
            saved = json.loads(sidecar(pdf).read_text())
            self.assertEqual([page['page'] for page in saved['pages']], [1, 2, 3, 4, 5])

    def test_a_failed_page_keeps_the_page_read_alongside(self):
        import threading
        class OneFails(FakeInkling):
            def _request(self, path, payload):
                page = payload['messages'][1]['content']
                if page == 'Physical page 2.':
                    raise TimeoutError()
                time.sleep(0.1)
                return super()._request(path, payload)
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'scan.pdf'
            pdf.write_bytes(pdf_bytes('a', 'b', 'c'))
            save(sidecar(pdf), dict(pages=[], revisions=[], approved=None))
            with patch('ocr.PARALLEL_PAGES', 2), self.assertRaises(TimeoutError):
                transcribe(pdf, lambda _: None, transport=OneFails(), renderer=lambda *_: b'image')
            saved = json.loads(sidecar(pdf).read_text())
            self.assertIn(1, [page['page'] for page in saved['pages']])
            self.assertNotIn(2, [page['page'] for page in saved['pages']])

    def test_a_stop_with_two_pages_in_progress_keeps_finished_pages_and_starts_no_other(self):
        from ocr import OCRStopped
        class Steady(FakeInkling):
            def _request(self, path, payload):
                time.sleep(0.1)
                return super()._request(path, payload)
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'scan.pdf'
            pdf.write_bytes(pdf_bytes('a', 'b', 'c', 'd', 'e', 'f'))
            save(sidecar(pdf), dict(pages=[], revisions=[], approved=None))
            transport = Steady()
            stop = lambda: bool(json.loads(sidecar(pdf).read_text())['pages'])  # arrêt dès la 1re page finie
            with patch('ocr.PARALLEL_PAGES', 2), self.assertRaises(OCRStopped):
                transcribe(pdf, lambda _: None, transport=transport, renderer=lambda *_: b'image', should_stop=stop)
            saved = [page['page'] for page in json.loads(sidecar(pdf).read_text())['pages']]
            self.assertEqual(saved, sorted(saved))
            self.assertLessEqual(transport.calls, 2)
            self.assertIn(1, saved)

    def test_a_light_page_stays_png_and_a_heavy_page_is_sent_as_jpeg(self):
        # Une page scannée pèse 3 Mo en PNG : le tunnel vers Qwen mettait 10 à 30 s à la transmettre.
        from ocr import render
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'page.pdf'
            pdf.write_bytes(pdf_bytes('Texte court.'))
            self.assertTrue(render(pdf, 1).startswith(b'\x89PNG'))
            with patch('ocr.JPEG_ABOVE_BYTES', 0):
                self.assertTrue(render(pdf, 1).startswith(b'\xff\xd8'))

    def test_a_new_network_timeout_keeps_the_pages_already_transcribed(self):
        # Le délai réseau ne change pas le contenu lu : le modifier ne doit pas relancer l'OCR à zéro.
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'scan.pdf'
            pdf.write_bytes(pdf_bytes('one', 'two', 'three'))
            save(sidecar(pdf), dict(pages=[], revisions=[], approved=None))
            failing = FakeInkling(fail=2)
            failing.config = failing.config.model_copy(update={'timeout_seconds': None})
            with self.assertRaises(TimeoutError):
                transcribe(pdf, lambda _: None, transport=failing, renderer=lambda *_: b'image')
            resumed = FakeInkling()
            resumed.config = resumed.config.model_copy(update={'timeout_seconds': 600})
            state = transcribe(pdf, lambda _: None, transport=resumed, renderer=lambda *_: b'image')
            self.assertEqual(resumed.calls, 2)
            self.assertEqual([page['page'] for page in state['pages']], [1, 2, 3])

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

    def test_streamed_answer_is_cut_when_the_model_starts_repeating_itself(self):
        from ocr import stream_chat
        series = '## Transcription\nTexte.\n\n## Observations\nRien.\n\n## Image descriptions\n\n'
        consumed = []
        class Endless:
            # Qwen 4 peut recopier sa réponse sans fin : la lecture doit s'interrompre d'elle-même.
            def __iter__(self):
                for index in range(10_000):
                    consumed.append(index)
                    yield json.dumps(dict(message=dict(content=series[index % len(series)]), done=False)).encode()
            def __enter__(self): return self
            def __exit__(self, *_): return False
        with patch('ocr.urlopen', return_value=Endless()):
            response = stream_chat(ocr_client(), dict(stream=True), None)
        self.assertEqual(response['done_reason'], 'stop')
        self.assertEqual(parse_page(response['message']['content'], require_description=True).transcription, 'Texte.')
        self.assertLess(len(consumed), 3 * len(series))

    def endless(self, head, chunk):
        consumed = []
        class Endless:
            def __iter__(self):
                yield json.dumps(dict(message=dict(content=head), done=False)).encode()
                for index in range(100_000):
                    consumed.append(index)
                    yield json.dumps(dict(message=dict(content=chunk(index)), done=False)).encode()
            def __enter__(self): return self
            def __exit__(self, *_): return False
        return Endless(), consumed

    def test_a_line_repeated_without_end_is_cut_and_the_page_kept(self):
        # Mancha 1, page 47 : Qwen 4 écrivait « [illegible] » à l'infini et bloquait l'OCR des heures.
        from ocr import stream_chat
        # Flux caractère par caractère : la coupure tombe n'importe où dans le motif.
        stream, consumed = self.endless('## Transcription\n\nLigne lisible.', lambda index: '\n[illegible]'[index % 12])
        with patch('ocr.urlopen', return_value=stream):
            response = stream_chat(ocr_client(), dict(stream=True), None)
        self.assertLess(len(consumed), 1500)
        self.assertEqual(response['done_reason'], 'stop')
        page = parse_page(response['message']['content'], require_description=True)
        self.assertEqual(page.transcription, 'Ligne lisible.\n[illegible]')
        self.assertIn('[illegible]', page.observations)
        self.assertEqual(page.image_description, '')

    def test_a_repetition_cut_mid_pattern_keeps_one_whole_occurrence(self):
        from ocr import endless_repetition
        text = 'MARTÍNEZ MANCHA' + '\n[illegible]' * 80 + '\n[ill'
        end, unit = endless_repetition(text)
        self.assertEqual(text[:end], 'MARTÍNEZ MANCHA\n[illegible]')
        self.assertEqual(unit.strip(), '[illegible]')
        self.assertIsNone(endless_repetition('Texte ordinaire, ' * 3 + '-' * 30))

    def test_an_endless_answer_without_repetition_is_cut_at_the_length_limit(self):
        from ocr import MAX_PAGE_CHARACTERS, stream_chat
        stream, consumed = self.endless('## Transcription\n\n', lambda index: f'mot{index} ')
        with patch('ocr.urlopen', return_value=stream):
            response = stream_chat(ocr_client(), dict(stream=True), None)
        page = parse_page(response['message']['content'], require_description=True)
        self.assertLessEqual(len(page.transcription), MAX_PAGE_CHARACTERS)
        self.assertTrue(page.observations)
        self.assertLess(len(consumed), 20_000)

    def test_stop_request_interrupts_the_page_in_progress(self):
        from ocr import OCRStopped, stream_chat
        chunks = [json.dumps(dict(message=dict(content='mot '), done=False)).encode()] * 50
        class Slow:
            def __iter__(self): return iter(chunks)
            def __enter__(self): return self
            def __exit__(self, *_): return False
        calls = []
        with patch('ocr.urlopen', return_value=Slow()), self.assertRaises(OCRStopped):
            stream_chat(ocr_client(), dict(stream=True), lambda: calls.append(1) or len(calls) > 3)

    def test_a_silent_ocr_server_fails_the_page_instead_of_blocking_forever(self):
        # Connexion perdue pendant une page : Sillage attendait sans fin, OCR bloqué pendant des heures.
        import socket, threading
        from ocr import read_page
        from ollama_client import OllamaClient
        server = socket.socket()
        server.bind(('127.0.0.1', 0))
        server.listen()
        held = []
        def accept():
            while True:
                try:
                    held.append(server.accept()[0])  # connexion acceptée, aucune réponse
                except OSError:
                    return
        threading.Thread(target=accept, daemon=True).start()
        llm = OllamaClient(OllamaConfig(base_url=f'http://127.0.0.1:{server.getsockname()[1]}',
                                        model_name='qwen-test', timeout_seconds=0.3, num_predict=-1))
        started = time.monotonic()
        try:
            with self.assertRaisesRegex(ValueError, 'ne répond plus'):
                read_page(llm, 'prompt', 1, b'image')
        finally:
            server.close()
            for connection in held:
                connection.close()
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(len(held), 2)  # la page est redemandée une fois

    def test_qwen4_is_the_default_ocr_model(self):
        with patch.dict('os.environ', {}, clear=False) as env:
            env.pop('SPOC_OCR_MODEL', None)
            self.assertEqual(ocr_client().config.model_name, 'qwen4:35b-a3b-nvfp4')

    def test_repeated_answer_keeps_its_first_complete_series(self):
        series = '## Transcription\nTexte {n}.\n## Observations\nRien.\n## Image descriptions\nPhoto {n}.\n'
        raw = ''.join(series.format(n=n) for n in (1, 2, 3))
        page = parse_page(raw, require_description=True)
        self.assertEqual((page.transcription, page.image_description), ('Texte 1.', 'Photo 1.'))
        # Une répétition interrompue après une série complète reste lisible.
        self.assertEqual(parse_page(series.format(n=1) + '## Transcription\nTexte 2.\n').transcription, 'Texte 1.')

    def test_invalid_answer_is_requested_again_once(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'scan.pdf'
            pdf.write_bytes(pdf_bytes('one'))
            save(sidecar(pdf), dict(pages=[], revisions=[], approved=None))
            valid = '## Transcription\nTexte.\n## Observations\n\n## Image descriptions\n'
            answers = [dict(done=True, done_reason='stop', message=dict(content=content))
                       for content in ('Réponse hors format.', valid)]
            llm = FakeInkling()
            with patch.object(llm, '_request', side_effect=answers) as request:
                state = transcribe(pdf, lambda _: None, transport=llm, renderer=lambda *_: b'image')
            self.assertEqual(request.call_count, 2)
            self.assertEqual(state['pages'][0]['transcription'], 'Texte.')

    def test_older_partial_selection_is_extended_to_the_whole_document(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'mixte.pdf'
            pdf.write_bytes(pdf_bytes('Texte numerique un.', '', 'Texte numerique trois.'))
            save(sidecar(pdf), dict(pages=[], revisions=[], approved=None, ocr_pages=[2]))
            llm = FakeInkling()
            stages = []
            state = transcribe(pdf, stages.append, transport=llm, renderer=lambda *_: b'image')
            self.assertEqual(llm.calls, 3)
            self.assertEqual(stages, ['OCR : 1/3', 'OCR : 2/3', 'OCR : 3/3'])
            self.assertEqual(state['ocr_pages'], [1, 2, 3])
            self.assertEqual([p['page'] for p in state['pages']], [1, 2, 3])

    def test_older_partial_transcription_is_merged_with_digital_text(self):
        """Pièce transcrite avant l’OCR du document entier : seule sa page 2 vient de l’OCR."""
        from ocr import transcribe_page
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'mixte.pdf'
            pdf.write_bytes(pdf_bytes('Texte numerique un.', '', 'Texte numerique trois.'))
            page = dict(page=2, **transcribe_page(pdf, 2, transport=FakeInkling(), renderer=lambda *_: b'image'))
            save(sidecar(pdf), dict(pages=[page], revisions=[], approved=[page], ocr_pages=[2]))
            result = extracted(pdf)
            order = [result.text.index(part) for part in
                     ('Texte numerique un.', 'Lina au hangar. Physical page 2.', 'Texte numerique trois.')]
            self.assertEqual(order, sorted(order))
            start = result.text.index('Lina au hangar')
            self.assertEqual(result.page_range(start, start + 10), (2, 2))
            start = result.text.index('Texte numerique trois')
            self.assertEqual(result.page_range(start, start + 10), (3, 3))
            self.assertEqual(result.image_descriptions, [(2, 'Un utilitaire blanc.')])
            self.assertEqual(result.empty_pages, [])

    def test_partial_approval_leaves_untranscribed_pages_empty(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'scan.pdf'
            pdf.write_bytes(pdf_bytes('', '', ''))
            save(sidecar(pdf), dict(pages=[], revisions=[], approved=None, ocr_pages=[1, 2, 3]))
            with self.assertRaises(TimeoutError):
                transcribe(pdf, lambda _: None, transport=FakeInkling(fail=2), renderer=lambda *_: b'image')
            state = json.loads(sidecar(pdf).read_text())
            state['approved'] = state['pages']
            save(sidecar(pdf), state)
            result = extracted(pdf)
            self.assertIn('Physical page 1.', result.text)
            self.assertEqual(result.empty_pages, [2, 3])

    def test_stop_request_ends_between_pages_and_keeps_completed_ones(self):
        from ocr import OCRStopped
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'scan.pdf'
            pdf.write_bytes(pdf_bytes('one', 'two', 'three'))
            save(sidecar(pdf), dict(pages=[], revisions=[], approved=None))
            llm = FakeInkling()
            with self.assertRaises(OCRStopped):
                transcribe(pdf, lambda _: None, transport=llm, renderer=lambda *_: b'image',
                           should_stop=lambda: llm.calls >= 1)
            self.assertEqual(llm.calls, 1)
            self.assertEqual(len(json.loads(sidecar(pdf).read_text())['pages']), 1)
            resumed = FakeInkling()
            state = transcribe(pdf, lambda _: None, transport=resumed, renderer=lambda *_: b'image')
            self.assertEqual(resumed.calls, 2)
            self.assertEqual([p['page'] for p in state['pages']], [1, 2, 3])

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
            self.service.ocr_executor.submit(lambda: None).result(timeout=5)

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


def fake_transcribe(transport=None):
    """`ocr.transcribe` branché sur un modèle simulé, sans rendu Poppler."""
    def run(pdf, progress, **options):
        return transcribe(pdf, progress, transport=transport or FakeInkling(), renderer=lambda *_: b'image', **options)
    return run


class PageDurationTests(unittest.TestCase):
    def test_page_duration_is_recorded(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'scan.pdf'
            pdf.write_bytes(pdf_bytes('', ''))
            save(sidecar(pdf), dict(pages=[], revisions=[], approved=None))
            state = transcribe(pdf, lambda _: None, transport=FakeInkling(), renderer=lambda *_: b'image')
        self.assertEqual(len(state['pages']), 2)
        for page in state['pages']:
            self.assertIsInstance(page['seconds'], float)
            self.assertGreaterEqual(page['seconds'], 0)


class ReviewFlagTests(unittest.TestCase):
    def test_reviewed_pages_flag_only_the_unreviewed_page(self):
        from ingestion import ocr_unreviewed
        artifact = dict(ocr=dict(pages=[2, 3], reviewed_pages=[2]))
        self.assertFalse(ocr_unreviewed(artifact, 1, 1))
        self.assertFalse(ocr_unreviewed(artifact, 2, 2))
        self.assertTrue(ocr_unreviewed(artifact, 3, 3))
        self.assertTrue(ocr_unreviewed(artifact, 1, 3))
        self.assertFalse(ocr_unreviewed(artifact, None, None))

    def test_legacy_reviewed_boolean_is_read(self):
        from ingestion import ocr_unreviewed, reviewed_pages
        self.assertEqual(reviewed_pages(dict(pages=[1, 2], reviewed=True)), {1, 2})
        self.assertEqual(reviewed_pages(dict(pages=[1, 2], reviewed=False)), set())
        self.assertFalse(ocr_unreviewed(dict(ocr=dict(pages=[1], reviewed=True)), 1, 1))
        self.assertTrue(ocr_unreviewed(dict(ocr=dict(pages=[1], reviewed=False)), 1, 1))


class SlowInkling(FakeInkling):
    """Bloque chaque page jusqu'à `release` : laisse le temps de demander l'arrêt."""
    def __init__(self):
        super().__init__()
        import threading
        self.release = threading.Event()
        self.started = threading.Event()
    def _request(self, path, payload):
        self.started.set()
        self.release.wait(5)
        return super()._request(path, payload)


class AutomaticOCRTests(unittest.TestCase):
    setUp = test_web.WebTests.setUp
    tearDown = test_web.WebTests.tearDown
    wait = test_web.WebTests.wait

    def wait_for(self, job, *statuses):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            current = self.service.jobs.get(job['job_id'])
            if current['status'] in statuses:
                return current
            time.sleep(.01)
        self.fail(f'État {statuses} non atteint : {current}')

    def upload(self, content):
        return self.client.post('/api/dossiers/A/imports', files={
            'file': ('pieces.pdf', content, 'application/pdf')}).json()['job']

    def test_a_pdf_with_one_scanned_page_is_transcribed_entirely(self):
        content = pdf_bytes('Lina a ete vue pres du hangar.', '', 'Elle portait un sac rouge.')
        with patch('ocr.transcribe', fake_transcribe()):
            job = self.wait(self.upload(content))
        self.assertEqual(job['status'], 'done', job)
        self.assertIsNone(job['warning'])
        doc = job['document_id']
        artifact = self.service.artifact('A', doc)
        self.assertEqual(artifact['ocr'], dict(pages=[1, 2, 3], reviewed_pages=[]))
        for number in (1, 2, 3):
            self.assertIn(f'Physical page {number}.', artifact['text'])
        # Le texte numérique d'origine est remplacé par la transcription.
        self.assertNotIn('sac rouge', artifact['text'])
        flags = {hit['page_start']: hit.get('ocr_unreviewed', False)
                 for hit in self.service.retrieve_candidates('A', 'Lina', candidate_k=10)}
        self.assertTrue(all(flags.values()))
        # La relecture validée dans le dossier lève la mention.
        route = f'/api/dossiers/A/documents/{doc}/ocr'
        self.assertEqual([p['page'] for p in self.client.get(route).json()['pages']], [1, 2, 3])
        response = self.client.put(route, json={'pages': ['Un.', 'Deux.', 'Trois.'], 'publish': True,
                                                'destination': 'A'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.wait(job)['status'], 'done')
        self.assertEqual(self.service.artifact('A', doc)['ocr'], dict(pages=[1, 2, 3], reviewed_pages=[1, 2, 3]))

    def test_a_fully_digital_pdf_is_not_transcribed(self):
        transcribe = Mock()
        with patch('ocr.transcribe', transcribe):
            job = self.wait(self.upload(pdf_bytes('Page une.', 'Page deux.')))
        self.assertEqual(job['status'], 'done', job)
        transcribe.assert_not_called()
        self.assertNotIn('ocr', self.service.artifact('A', job['document_id']))

    def test_fully_scanned_pdf_is_transcribed_without_the_ocr_workspace(self):
        with patch('ocr.transcribe', fake_transcribe()):
            job = self.wait(self.upload(pdf_bytes('', '')))
        self.assertEqual(job['status'], 'done', job)
        self.assertEqual(self.service.artifact('A', job['document_id'])['ocr'], dict(pages=[1, 2], reviewed_pages=[]))

    def test_stop_then_resume_an_ocr(self):
        slow = SlowInkling()
        with patch('ocr.transcribe', fake_transcribe(slow)):
            job = self.upload(pdf_bytes('', '', ''))
            self.assertTrue(slow.started.wait(5))
            stopped = self.client.post(f'/api/jobs/{job["job_id"]}/stop')
            self.assertEqual(stopped.status_code, 200, stopped.text)
            slow.release.set()
            current = self.wait_for(job, 'stopped')
            self.assertEqual(current['stage'], 'OCR arrêté')
            self.assertEqual(slow.calls, 1)
            # Un document arrêté n'est plus occupé : sa suppression serait possible.
            self.assertEqual(self.client.post(f'/api/jobs/{job["job_id"]}/stop').status_code, 409)
            self.assertEqual(self.client.post(f'/api/jobs/{job["job_id"]}/resume').status_code, 202)
            done = self.wait(job)
        self.assertEqual(done['status'], 'done', done)
        self.assertEqual(slow.calls, 3)

    def test_resuming_an_older_partial_selection_transcribes_the_whole_document(self):
        """Pièce enregistrée avant l’OCR du document entier : la reprise étend la sélection."""
        slow = SlowInkling()
        with patch('ocr.transcribe', fake_transcribe(slow)):
            with patch('ocr.pages_to_transcribe', lambda extraction: extraction.empty_pages):
                job = self.upload(pdf_bytes('Texte un.', '', '', 'Texte quatre.'))
                self.assertTrue(slow.started.wait(5))
                self.client.post(f'/api/jobs/{job["job_id"]}/stop')
                slow.release.set()
                self.wait_for(job, 'stopped')
            self.assertEqual(slow.calls, 1)
            self.assertEqual(self.client.post(f'/api/jobs/{job["job_id"]}/resume').status_code, 202)
            done = self.wait(job)
        self.assertEqual(done['status'], 'done', done)
        self.assertEqual(slow.calls, 4)  # la page 2 déjà lue n’est pas relue
        artifact = self.service.artifact('A', job['document_id'])
        self.assertEqual(artifact['ocr']['pages'], [1, 2, 3, 4])
        for number in (1, 2, 3, 4):
            self.assertIn(f'Physical page {number}.', artifact['text'])

    def test_index_the_pages_already_transcribed(self):
        slow = SlowInkling()
        with patch('ocr.transcribe', fake_transcribe(slow)):
            job = self.upload(pdf_bytes('Page numerique.', '', 'Page numerique trois.'))
            self.assertTrue(slow.started.wait(5))
            self.client.post(f'/api/jobs/{job["job_id"]}/stop')
            slow.release.set()
            self.wait_for(job, 'stopped')
            self.assertEqual(self.client.post(f'/api/jobs/{job["job_id"]}/index-partial').status_code, 202)
            done = self.wait(job)
        self.assertEqual(done['status'], 'done', done)
        # Page 1 transcrite ; page 2 sans texte et pas encore transcrite ; page 3 garde son texte numérique.
        self.assertIn('1 page(s) sans texte (2)', done['warning'])
        text = self.service.artifact('A', job['document_id'])['text']
        self.assertIn('Physical page 1.', text)
        self.assertIn('Page numerique trois.', text)

    def test_restart_during_ocr_leaves_a_resumable_document(self):
        from web.jobs import JobRepository
        path = self.root / 'restart.sqlite'
        jobs = JobRepository(path)
        jobs.create('ocr', 'DOC-ocr', 'A', 'd1', 'scan.pdf')
        jobs.update('ocr', status='running', stage='OCR : 5/1337')
        jobs.create('index', 'DOC-index', 'A', 'd2', 'texte.pdf')
        jobs.update('index', status='running', stage='Découpage thématique par Qwen')
        jobs = JobRepository(path)
        self.assertEqual((jobs.get('ocr')['status'], jobs.get('ocr')['stage']), ('stopped', 'OCR interrompu'))
        self.assertEqual(jobs.get('index')['status'], 'error')
