"""Diversité avant troncature, périmètre et propagation HTTP (modèles simulés)."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_web
from test_vector_store import make_record
from catalog import Catalog
from schemas import DocumentMetadata, Person, Dossier


class DiversityTests(unittest.TestCase):
    setUp = test_web.WebTests.setUp
    tearDown = test_web.WebTests.tearDown

    def test_diversity_recovers_documents_outside_global_candidates(self):
        records = [make_record(i).model_copy(update={
            'dossier_id': 'C', 'document_id': 'MAIN' if i < 7 else f'OTHER{i}'
        }) for i in range(1, 9)]
        with Catalog(self.catalog) as catalog:
            catalog.register(dossiers=[Dossier(dossier_id='C', title='Dossier A', person_ids=['P001'])],
                             persons=[Person(person_id='P001', display_name='Test')], documents=[
                DocumentMetadata(document_id=r.document_id, dossier_id='C', source_kind=r.source_kind,
                                 source_path=r.source_path, source_locator=r.source_locator,
                                 person_ids=['P001'])
                for r in (records[0], records[6], records[7])])

        def retrieve(*args, document_ids, top_k, **kwargs):
            return [SimpleNamespace(payload=r, score=1 - i / 100)
                    for i, r in enumerate(records) if r.document_id in document_ids][:top_k]

        with patch('web.service.rewrite_question', return_value='Question') as rewrite, \
             patch.object(self.service.client, 'collection_exists', return_value=True), \
             patch('web.service.retrieve', side_effect=retrieve):
            regular = self.service.retrieve_candidates('C', 'Question', 4)
            self.assertEqual({h['document_id'] for h in regular}, {'MAIN'})
            diverse = self.service.retrieve_candidates('C', 'Question', 4, diversify=True)
            self.assertEqual({h['document_id'] for h in diverse}, {'MAIN', 'OTHER7', 'OTHER8'})
            self.assertEqual(len(diverse), 4)
            self.assertEqual(len({h['passage_id'] for h in diverse}), 4)
            self.assertEqual([h['passage_id'] for h in diverse[:2]], ['1', '2'])
            self.assertEqual(rewrite.call_count, 2)  # One reformulation per search.
            self.assertEqual(self.service.retrieve_candidates('C', 'Question', 1, diversify=True), regular[:1])
            scoped = self.service.retrieve_candidates('C', 'Question', 4, diversify=True, document_ids=['MAIN'])
            self.assertEqual(scoped, regular)
            self.assertEqual(self.service.retrieve_candidates('B', 'Question', 4, diversify=True), [])
            with self.assertRaises(ValueError):
                self.service.retrieve_candidates('B', 'Question', 4, diversify=True, document_ids=['MAIN'])

    def test_cache_can_be_shared_but_reports_current_diversity_option(self):
        import json
        from test_reranking import candidates, proposal
        from segmentation_schemas import Generation
        source = candidates(3)
        with patch.object(self.service, 'retrieve_candidates', return_value=source), \
             patch.object(self.service.llm, 'generate', return_value=Generation(
                 content=json.dumps(proposal(source)))):
            first = self.service.search_analysis('A', 'Question', diversify=True)
            second = self.service.search_analysis('A', 'Question', diversify=False)
        self.assertEqual(first['reranking']['status'], 'applied')
        self.assertTrue(second['reranking']['cached'])
        self.assertFalse(second['retrieval']['diversify'])

    def test_http_option_is_strict_and_cache_reports_current_setting(self):
        with patch.object(self.service, 'retrieve_candidates', return_value=[]) as retrieve:
            for enabled in (False, True, False):
                response = self.client.post('/api/dossiers/A/search', json={
                    'question': 'Question', 'diversify': enabled})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()['retrieval']['diversify'], enabled)
                options = {'diversify': True} if enabled else {}
                retrieve.assert_called_with('A', 'Question', self.service.rerank_candidates, **options)
            for invalid in ('true', 1, None):
                self.assertEqual(self.client.post('/api/dossiers/A/search', json={
                    'question': 'Question', 'diversify': invalid}).status_code, 422)
