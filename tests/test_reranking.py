import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from config import OllamaConfig
from ollama_client import OllamaClient
from reranking import rerank, validate_proposal
from segmentation_schemas import Generation, GenerationError


def candidates(count=25):
    return [dict(passage_id=str(i),dossier_id='D',document_id='DOC'+str(i),title='Titre',text=f'Information exacte numéro {i}.',name='Source',score=1-i/100,page_start=1,page_end=1) for i in range(count)]


def proposal(items):
    return dict(selected=[dict(passage_id=p['passage_id'],label='direct',reason='Répond à la question.') for p in items],coverage='direct')


class RerankingTests(unittest.TestCase):
    def test_reorders_existing_sources_without_rewriting(self):
        source=candidates()
        chosen=list(reversed(source[-5:]))
        client=Mock();client.generate.return_value=Generation(content=json.dumps(proposal(chosen)))
        result=rerank(client,'Question originale ?',source)
        self.assertEqual(result['reranking']['status'],'applied')
        self.assertEqual([p['passage_id'] for p in result['results']],[p['passage_id'] for p in chosen])
        self.assertEqual([p['text'] for p in result['results']],[p['text'] for p in chosen])
        payload=json.loads(client.generate.call_args.args[1])
        self.assertEqual(payload['question'],'Question originale ?')
        self.assertEqual(len(payload['candidates']),25)
        self.assertNotIn('score',payload['candidates'][0])

    def test_partial_response_preserves_valid_choices_without_retry(self):
        source = candidates()
        response = dict(selected=[
            dict(passage_id='inconnu', label='direct'),
            dict(passage_id='4', label='direct', quote='Texte inventé'),
            dict(passage_id='4', label='context'),
            dict(passage_id='2', label='partial'),
        ], coverage='none', summary='Texte inventé')
        client = Mock()
        client.generate.return_value = Generation(content=json.dumps(response))
        result = rerank(client, 'Question ?', source, limit=5)
        self.assertEqual(result['reranking']['status'], 'applied')
        client.generate.assert_called_once()
        schema = client.generate.call_args.args[2]
        self.assertEqual(schema['properties']['selected']['minItems'], 1)
        self.assertEqual(schema['properties']['selected']['maxItems'], 5)
        self.assertEqual([item['passage_id'] for item in result['results']], ['4', '2'])
        self.assertEqual([item['text'] for item in result['results']], [source[4]['text'], source[2]['text']])
        self.assertEqual(result['assessment']['coverage'], 'direct')
        self.assertNotIn('Texte inventé', json.dumps(result))

    def test_truncated_response_keeps_completed_judgments_without_retry(self):
        client = Mock()
        generation = Generation(content='{"selected":[{"passage_id":"4","label":"context"},{"passage_id":"5"',
                                done_reason='length')
        client.generate.side_effect = GenerationError('truncated', 'Génération tronquée', generation)
        result = rerank(client, 'Question ?', candidates())
        client.generate.assert_called_once()
        self.assertEqual(result['reranking']['status'], 'applied')
        self.assertEqual([item['passage_id'] for item in result['results']], ['4'])
        self.assertEqual(result['assessment']['coverage'], 'context')

    def test_truncated_output_retries_with_more_tokens_and_no_justifications(self):
        client = OllamaClient(OllamaConfig(num_predict=16384))
        budgets = []

        def generate(current, prompt, payload, schema):
            budgets.append(current.config.num_predict)
            properties = schema['$defs']['Choice']['properties']
            if 'reason' in properties or current.config.num_predict <= 4096:
                generation = Generation(content='{"selected":[{"passage_id":"4"',
                                        done_reason='length')
                raise GenerationError('truncated', 'Génération tronquée', generation)
            return Generation(content='{"selected":[{"passage_id":"4","label":"context"}]}')

        with patch.object(OllamaClient, 'generate', generate):
            result = rerank(client, 'Question ?', candidates(6), limit=6)
        self.assertEqual(result['reranking']['status'], 'applied')
        self.assertEqual(result['reranking']['calls'], 2)
        self.assertLess(budgets[0], budgets[1])
        self.assertEqual([item['passage_id'] for item in result['results']], ['4'])
        self.assertEqual(result['assessment']['coverage'], 'context')

    def test_unusable_output_falls_back_without_summary(self):
        source = candidates()
        for content in ('{', json.dumps(proposal([dict(passage_id='unknown')]))):
            client = Mock()
            client.generate.return_value = Generation(content=content)
            with self.subTest(content=content), self.assertLogs('reranking', level='WARNING'):
                result = rerank(client, 'Question ?', source)
            self.assertEqual(result['results'], source[:5])
            self.assertIsNone(result['assessment'])
            self.assertEqual(result['reranking']['status'], 'fallback')

    def test_network_budget_empty_and_scope(self):
        client=Mock();client.generate.side_effect=GenerationError('timeout','Timeout')
        with self.assertLogs('reranking',level='WARNING'):
            result=rerank(client,'Question ?',candidates())
        self.assertEqual(result['reranking']['status'],'fallback')
        self.assertEqual(result['reranking']['failure_reason'], 'timeout')
        client.reset_mock()
        self.assertEqual(rerank(client,'Question ?',[])['reranking']['status'],'empty')
        client.generate.assert_not_called()
        with self.assertLogs('reranking',level='WARNING'):
            result=rerank(client,'Question ?',candidates(),input_budget=10)
        self.assertEqual(result['reranking']['calls'],0)
        bad=candidates();bad[0]['dossier_id']='OTHER'
        with self.assertRaises(ValueError):rerank(client,'Question ?',bad)

    def test_fewer_candidates_and_no_answer_are_honest(self):
        source=candidates(2);response=proposal(source)
        for p in response['selected']:p.update(label='unrelated')
        response.update(coverage='none')
        client=Mock();client.generate.return_value=Generation(content=json.dumps(response))
        result=rerank(client,'Question sans réponse ?',source)
        self.assertEqual(result['assessment']['coverage'],'none')
        self.assertEqual(len(result['results']),2)

    def test_displayed_assessment_never_repeats_free_factual_summary(self):
        source=candidates(2);response=proposal(source)
        response['selected'][0]['reason']='Un fait inventé et non établi par les sources.'
        client=Mock();client.generate.return_value=Generation(content=json.dumps(response))
        result=rerank(client,'Question ?',source)
        self.assertNotIn('inventé',json.dumps(result['assessment']))
        self.assertEqual(result['assessment']['summary_mode'],'relevance_only')

    def test_budget_batches_keep_whole_passages_and_reselect_five(self):
        source=candidates(20)
        seen = []
        def generate(system,text,schema):
            data=json.loads(text)
            seen.append([item['text'] for item in data['candidates']])
            return Generation(content=json.dumps(proposal(data['candidates'][:5])))
        client=Mock();client.generate.side_effect=generate
        result=rerank(client,'Question ?',source,input_budget=2200)
        self.assertEqual(result['reranking']['status'],'applied')
        self.assertEqual(result['reranking']['calls'],3)
        self.assertEqual(len(result['results']),5)
        self.assertEqual(seen[0] + seen[1], [item['text'] for item in source])

    def test_invalid_identifier_retries_with_candidate_enum(self):
        source=candidates();bad=proposal([dict(passage_id='inventé')])
        client=Mock();client.generate.side_effect=[Generation(content=json.dumps(bad)),Generation(content=json.dumps(proposal(source[:5])))]
        result=rerank(client,'Question ?',source)
        self.assertEqual(result['reranking']['status'],'applied')
        self.assertEqual(result['reranking']['calls'],2)
        for call in client.generate.call_args_list:
            schema = call.args[2]
            self.assertEqual(schema['$defs']['Choice']['properties']['passage_id']['enum'],
                             [p['passage_id'] for p in source])

    def test_short_model_ids_restore_original_source_ids(self):
        source = candidates(55)
        for item in source:
            item['passage_id'] = 'document-passage-with-a-long-key-' + item['passage_id']

        seen = []

        def generate(system, text, schema):
            payload = json.loads(text)
            model_items = payload['candidates']
            aliases = [item['passage_id'] for item in model_items]
            self.assertEqual(aliases, [str(index) for index in range(len(model_items))])
            if 'text' in model_items[0]:
                self.assertLessEqual(len(model_items), 12)
                seen.extend(item['text'] for item in model_items)
                self.assertEqual(schema['$defs']['Choice']['properties']['passage_id']['enum'], aliases)
                return Generation(content=json.dumps(proposal(model_items)))
            self.assertEqual(schema['properties']['selected']['items']['enum'], aliases)
            return Generation(content=json.dumps(dict(selected=aliases[::-1][:47], coverage='direct')))

        client = Mock()
        client.generate.side_effect = generate
        result = rerank(client, 'Question ?', source, limit=47)
        self.assertEqual(result['reranking']['status'], 'applied')
        self.assertEqual(seen, [item['text'] for item in source])
        expected_ids = [item['passage_id'] for item in source[::-1][:47]]
        self.assertEqual([item['passage_id'] for item in result['results']], expected_ids)
        self.assertEqual(result['assessment']['summary'][0]['passage_ids'], expected_ids)

    def test_selects_up_to_one_hundred_and_caps_at_available_candidates(self):
        for count, limit in [(100, 100), (100, 1), (1, 100)]:
            with self.subTest(count=count, limit=limit):
                source = candidates(count)
                client = Mock()
                def generate(system, text, schema):
                    data = json.loads(text)
                    chosen = data['candidates'][:data['select_count']]
                    if 'text' not in chosen[0]:
                        return Generation(content=json.dumps(dict(selected=[item['passage_id'] for item in chosen],
                                                                  coverage='direct')))
                    return Generation(content=json.dumps(proposal(chosen)))
                client.generate.side_effect = generate
                result = rerank(client, 'Question ?', source, limit=limit)
                self.assertEqual(result['reranking']['status'], 'applied')
                self.assertEqual(len(result['results']), min(count, limit))
                schema = client.generate.call_args.args[2]
                self.assertEqual(schema['properties']['selected']['maxItems'], min(count, limit))

    def test_large_batches_rank_judgments_and_restore_exact_sources(self):
        source = candidates(100)
        for item in source:
            item['text'] *= 100
        seen = []
        def generate(system, text, schema):
            self.assertLessEqual(len(text.encode('utf-8')), 60000)
            data = json.loads(text)
            items = data['candidates']
            if 'text' in items[0]:
                seen.extend(item['text'] for item in items)
                return Generation(content=json.dumps(proposal(items[:data['select_count']])))
            self.assertTrue(all('reason' in item and 'label' in item for item in items))
            identifiers = [item['passage_id'] for item in items]
            self.assertEqual(schema['properties']['selected']['items']['enum'], identifiers)
            return Generation(content=json.dumps(dict(selected=['inconnu', *identifiers[:0:-1]])))
        client = Mock()
        client.generate.side_effect = generate
        result = rerank(client, 'Question ?', source, limit=100)
        self.assertEqual(result['reranking']['status'], 'applied')
        self.assertEqual(len(result['results']), 99)
        self.assertEqual(result['assessment']['coverage'], 'direct')
        self.assertEqual(seen, [item['text'] for item in source])
        self.assertGreater(result['reranking']['calls'], 5)
        self.assertIsNotNone(result['reranking']['warning'])
        self.assertEqual([item['text'] for item in result['results']], [item['text'] for item in source[:0:-1]])
        self.assertTrue(all(item['relevance_reason'] == 'Répond à la question.' for item in result['results']))

    def test_rejects_out_of_range_limits(self):
        for limit in (0, 101):
            with self.assertRaises(ValueError):
                rerank(Mock(), 'Question ?', candidates(), limit=limit)
        with self.assertRaises(ValueError):
            rerank(Mock(), 'Question ?', candidates(101))
