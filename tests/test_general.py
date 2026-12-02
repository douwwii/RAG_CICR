"""Intégration du mode Général sur les stockages temporaires de la suite web."""
import time
import unittest
from unittest.mock import patch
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
            self.assertTrue(set(answer.json()['claims'][0]['source_ids']) <= overview['sources'].keys())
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
