"""Intégration du mode Général sur les stockages temporaires de la suite web."""
import json
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import test_web
from test_summaries import Model
from segmentation_schemas import GenerationError


class GeneralTests(unittest.TestCase):
    setUp = test_web.WebTests.setUp
    tearDown = test_web.WebTests.tearDown

    def test_general_lifecycle(self):
        response = self.client.post('/api/dossiers/A/imports', files={'file': ('piece.txt', b'Une declaration dans une piece.', 'text/plain')})
        job = response.json()['job']['job_id']
        for _ in range(200):
            if self.service.jobs.get(job)['status'] in {'done', 'error'}:
                break
            time.sleep(.01)
        self.assertEqual(self.service.jobs.get(job)['status'], 'done')
        self.service.general.executor.submit(lambda: None).result(timeout=5)
        model = Model()
        with patch.object(self.service.general, 'client', return_value=model):
            response = self.client.post('/api/dossiers/A/overview')
            self.assertEqual(response.status_code, 200)
            self.service.general.executor.submit(lambda: None).result(timeout=5)
            overview = self.client.get('/api/dossiers/A/overview').json()
            self.assertEqual(overview['status'], 'ready')
            self.assertEqual(overview['included'], 1)
            node = overview['tree']['children'][0]
            theme = overview['tree']['themes'][0]
            self.assertEqual(theme['document_ids'], [node['document_id']])
            ref = next(iter(overview['sources']))
            original = self.client.get('/api/dossiers/A/overview/sources/'+ref)
            self.assertEqual(original.status_code, 200)
            self.assertEqual(original.json()['text'], 'Une declaration dans une piece.')
            self.assertEqual(self.client.get('/api/dossiers/B/overview/sources/'+ref).status_code, 400)
            self.assertEqual(self.client.get('/api/dossiers/B/overview').json()['sources'], {})
            answer = self.client.post('/api/dossiers/A/general/questions', json={'question': 'Quels enjeux ?', 'language': 'fr'})
            self.assertEqual(answer.status_code, 200, answer.text)
            # Les citations d'une réponse sont des sources de l'instantané, décrites dans la réponse.
            cited = answer.json()['claims'][0]['source_ids']
            self.assertTrue(set(cited) <= answer.json()['sources'].keys())
            for ref in cited:
                self.assertEqual(self.client.get('/api/dossiers/A/overview/sources/'+ref).json()['text'],
                                 answer.json()['sources'][ref]['text'])
            calls = model.calls
            self.client.post('/api/dossiers/A/general/questions', json={'question': 'Quels enjeux ?', 'language': 'fr'})
            self.assertEqual(model.calls, calls)
            # La lecture chaude ne reparcourt pas les artefacts et n'appelle pas le modèle.
            calls = model.calls
            self.assertIs(self.service.general.snapshot('A'), self.service.general.snapshot('A'))
            self.assertEqual(model.calls, calls)
            doc = self.service.jobs.get(job)['document_id']
            self.client.post(f'/api/dossiers/A/documents/{doc}/move', json={'destination': 'B'})
            changed = self.client.get('/api/dossiers/A/overview').json()
            self.assertNotEqual(changed['revision'], overview['revision'])
            self.assertIsNone(changed['tree'])
            self.assertEqual(changed['sources'], {})
            self.client.post('/api/dossiers/B/overview')
            self.service.general.executor.submit(lambda: None).result(timeout=5)
            self.assertEqual(self.client.get('/api/dossiers/B/overview').json()['status'], 'ready')
            self.assertEqual(self.client.delete(f'/api/dossiers/B/documents/{doc}?confirmed=true').status_code, 200)
            self.assertIsNone(self.client.get('/api/dossiers/B/overview').json()['tree'])
            from web.general import GeneralService
            restarted = GeneralService(self.service)
            try:
                self.assertIsNone(restarted.overview('B')['tree'])
            finally:
                restarted.executor.shutdown(wait=True)

    def prepare_dossier(self, *contents):
        """Publie des pièces texte dans A et prépare leur synthèse avec le modèle simulé."""
        jobs = [self.client.post('/api/dossiers/A/imports', files={
            'file': (f'piece-{i}.txt', content, 'text/plain')}).json()['job']['job_id']
            for i, content in enumerate(contents)]
        for job in jobs:
            for _ in range(300):
                if self.service.jobs.get(job)['status'] in {'done', 'error'}:
                    break
                time.sleep(.01)
            self.assertEqual(self.service.jobs.get(job)['status'], 'done')
        self.service.executor.submit(lambda: None).result(timeout=5)
        self.service.general.executor.submit(lambda: None).result(timeout=5)
        with patch.object(self.service.general, 'client', return_value=Model()):
            self.client.post('/api/dossiers/A/overview')
            self.service.general.executor.submit(lambda: None).result(timeout=5)
        self.assertEqual(self.client.get('/api/dossiers/A/overview').json()['status'], 'ready')

    def ask(self, question='Ligne de défense ?'):
        return self.client.post('/api/dossiers/A/general/questions', json={'question': question, 'language': 'fr'})

    def test_question_reads_retrieved_passages_and_cites_them_exactly(self):
        defense = 'Defense demande acquittement Raslan.'
        witness = 'Temoin decrit cellule sombre.'
        self.prepare_dossier(witness.encode(), defense.encode())
        seen = []

        class Reader(Model):
            def generate(self, prompt, text, schema):
                payload = json.loads(text)
                if 'excerpts' not in payload:
                    return super().generate(prompt, text, schema)
                seen.append((prompt, payload))
                alias = next(e['id'] for e in payload['excerpts'] if 'acquittement' in e['text'])
                return SimpleNamespace(content=json.dumps(dict(claims=[
                    dict(text='La défense demande l’acquittement.', source_ids=[alias])], limits='')))

        with patch.object(self.service.general, 'client', return_value=Reader()), \
                patch.object(self.service, 'retrieve_candidates', wraps=self.service.retrieve_candidates) as search:
            response = self.ask()
        self.assertEqual(response.status_code, 200, response.text)
        # Contexte : les passages trouvés par la recherche du mode Recherche, mode par défaut.
        search.assert_called_once()
        self.assertNotIn('mode', search.call_args.kwargs)
        prompt, payload = seen[0]
        self.assertEqual({e['text'] for e in payload['excerpts']}, {defense, witness})
        self.assertTrue(payload['summary'])
        self.assertIn('Never ascribe to one party what another says', prompt)
        # Citation : une plage exacte de la pièce, résolue par la route des sources de l'instantané.
        body = response.json()
        ref = body['claims'][0]['source_ids'][0]
        original = self.client.get('/api/dossiers/A/overview/sources/' + ref).json()
        self.assertEqual(original['text'], defense)
        self.assertEqual(body['sources'][ref]['text'], defense)
        artifact = self.service.artifact('A', original['document_id'])
        self.assertEqual(artifact['text'][original['start']:original['end']], defense)
        self.assertEqual(self.client.get('/api/dossiers/B/overview/sources/' + ref).status_code, 400)
        # Portée : calculée par le programme, pas par le modèle.
        self.assertEqual(body['scope'], dict(passages=2, documents=2, dossier_documents=2, synthesis=True, rejected=0))

    def test_question_reports_busy_qwen_explicitly(self):
        self.prepare_dossier(b'Une piece disponible.')
        busy = Model()
        busy.generate = Mock(side_effect=GenerationError('timeout', 'Délai de réponse Ollama dépassé.'))
        with patch.object(self.service.general, 'client', return_value=busy) as client:
            response = self.ask()
        self.assertEqual(response.status_code, 503)
        self.assertIn('Qwen est occupé', response.json()['detail'])
        self.assertNotIn('configuration', response.json()['detail'])
        # L'attente couvre la file d'Ollama : bien plus que les 30 s qui échouaient sous charge.
        self.assertGreaterEqual(client.call_args.kwargs['timeout'], 60)
        from config import OllamaConfig
        from ollama_client import OllamaClient
        with patch.object(self.service, 'llm', OllamaClient(OllamaConfig())):
            self.assertEqual(self.service.general.client(timeout=120.0).config.timeout_seconds, 120.0)
        self.service.general.question_gate.acquire()
        try:
            response = self.ask()
        finally:
            self.service.general.question_gate.release()
        self.assertEqual(response.status_code, 503)
        self.assertIn('Qwen traite déjà', response.json()['detail'])
        empty = self.client.post('/api/dossiers/B/general/questions', json={'question': 'Quels enjeux ?', 'language': 'fr'})
        self.assertEqual(empty.status_code, 409)
        self.assertIn('Préparez la synthèse', empty.json()['detail'])

    def test_question_reports_unreachable_qwen_at_once(self):
        self.prepare_dossier(b'Une piece disponible.')
        from config import OllamaConfig
        from ollama_client import OllamaClient
        from web.general import qwen_reachable
        # Port fermé : la sonde échoue aussitôt ; un modèle simulé n'est jamais sondé.
        started = time.monotonic()
        self.assertFalse(qwen_reachable(OllamaClient(OllamaConfig(base_url='http://127.0.0.1:9'))))
        self.assertLess(time.monotonic() - started, 10)
        self.assertTrue(qwen_reachable(Model()))
        # Injoignable : message exact tout de suite, sans recherche ni attente du délai de génération.
        with patch('web.general.qwen_reachable', return_value=False), \
                patch.object(self.service, 'retrieve_candidates') as search:
            response = self.ask()
        self.assertEqual(response.status_code, 503)
        self.assertIn('Qwen ne répond pas', response.json()['detail'])
        search.assert_not_called()

    def test_question_cache_follows_index_and_reads_never_call_model(self):
        self.prepare_dossier(b'Une declaration dans une piece.')
        model = Model()
        with patch.object(self.service.general, 'client', return_value=model), \
                patch.object(self.service, 'retrieve_candidates', wraps=self.service.retrieve_candidates) as search:
            first = self.ask()
            calls = model.calls
            self.assertEqual(self.ask().json(), first.json())
            self.assertEqual((model.calls, search.call_count), (calls, 1))
            self.client.get('/api/dossiers/A/overview')
            for ref in first.json()['sources']:
                self.client.get('/api/dossiers/A/overview/sources/' + ref)
            self.assertEqual(model.calls, calls)
            # Un index redécoupé sans changer le texte garde la synthèse mais pas la réponse.
            document = first.json()['sources'][first.json()['claims'][0]['source_ids'][0]]['document_id']
            path = self.service.artifact_path / (document + '.json')
            artifact = json.loads(path.read_text(encoding='utf-8'))
            passage = artifact['passages'][0]
            middle = passage['start'] + len(passage['text']) // 2
            artifact['passages'] = [dict(passage, passage_id='moitie-1', end=middle,
                                         text=artifact['text'][passage['start']:middle]),
                                    dict(passage, passage_id='moitie-2', start=middle,
                                         text=artifact['text'][middle:passage['end']])]
            path.write_text(json.dumps(artifact), encoding='utf-8')
            again = self.ask()
            self.assertEqual(again.status_code, 200, again.text)
            self.assertEqual(again.json()['revision'], first.json()['revision'])
            self.assertEqual(model.calls, calls + 1)

    def test_summary_failure_preserves_search_publication(self):
        response = self.client.post('/api/dossiers/A/imports', files={'file': ('piece.txt', b'Une piece disponible.', 'text/plain')})
        job = response.json()['job']['job_id']
        for _ in range(200):
            if self.service.jobs.get(job)['status'] in {'done', 'error'}:
                break
            time.sleep(.01)
        self.service.general.executor.submit(lambda: None).result(timeout=5)
        self.assertEqual(self.service.jobs.get(job)['status'], 'done')
        self.assertEqual(self.client.get('/api/dossiers/A/overview').json()['status'], 'error')
        from web.general import GeneralService
        restarted = GeneralService(self.service)
        try:
            self.assertEqual(restarted.overview('A')['status'], 'missing')
        finally:
            restarted.executor.shutdown(wait=True)

    def test_summary_reports_qwen_timeout_and_retries(self):
        timeout = GenerationError('timeout', 'Délai de réponse Ollama dépassé.')
        with patch.object(self.service.llm, 'generate', side_effect=timeout):
            response = self.client.post('/api/dossiers/A/imports', files={
                'file': ('piece.txt', b'Une piece disponible.', 'text/plain'),
            })
            job = response.json()['job']['job_id']
            self.service.executor.submit(lambda: None).result(timeout=5)
            self.service.general.executor.submit(lambda: None).result(timeout=5)
        self.assertEqual(self.service.jobs.get(job)['status'], 'done')
        overview = self.client.get('/api/dossiers/A/overview').json()
        self.assertEqual(overview['status'], 'error')
        self.assertEqual(overview['error'], 'qwen_unreachable')

        model = Model()
        with patch.object(self.service.general, 'client', return_value=model):
            response = self.client.post('/api/dossiers/A/overview').json()
            self.assertEqual(response['status'], 'preparing')
            self.assertIsNone(response['error'])
            self.service.general.executor.submit(lambda: None).result(timeout=5)
        overview = self.client.get('/api/dossiers/A/overview').json()
        self.assertEqual(overview['status'], 'ready')
        self.assertIsNone(overview['error'])
        self.assertIsNotNone(overview['tree'])
