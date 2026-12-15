import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

from config import OllamaConfig
from ollama_client import OllamaClient
from schemas import DocumentMetadata
from segmentation import segment_document
from segmentation_schemas import Generation, GenerationError, SegmentationRun


SOURCE = DocumentMetadata(
    dossier_id='DOS-TEST', document_id='TEST', source_kind='text', source_path='fixture.txt',
)
TEXT = 'Observation incertaine.\nDeuxième sujet.\t\n'


def proposal(text):
    return Generation(content=json.dumps({'passages': [{'title': 'Sujet', 'text': text}]}))


class ServiceTests(unittest.TestCase):
    def run_with(self, client, **kwargs):
        return segment_document(TEXT, SOURCE, client, prompt='Découpe', prompt_version='v1', **kwargs)

    def test_good_output_and_document_round_trip(self):
        client = Mock()
        client.generate.return_value = proposal(TEXT)
        result = self.run_with(client)
        self.assertEqual(result.document.status, 'validated')
        self.assertEqual(result.document.source, SOURCE)
        self.assertEqual(result.document.passages[0].text, TEXT)
        self.assertEqual(SegmentationRun.model_validate_json(result.model_dump_json()), result)
        self.assertEqual(client.generate.call_count, 1)

    def test_retry_preserves_input_and_records_first_failure(self):
        client = Mock()
        client.generate.side_effect = [proposal(TEXT.rstrip()), proposal(TEXT)]
        result = self.run_with(client)
        self.assertEqual(result.document.status, 'validated')
        self.assertEqual([attempt.error for attempt in result.attempts], ['coverage', None])
        first, second = (call.args for call in client.generate.call_args_list)
        self.assertEqual(first[1:], second[1:])
        self.assertIn('coverage', second[0])

    def test_invalid_attempts_return_unmodified_fallback(self):
        client = Mock()
        client.generate.return_value = Generation(content='{"passages":[]}')
        result = self.run_with(client)
        self.assertEqual([attempt.error for attempt in result.attempts], ['structure', 'structure'])
        self.assertEqual(result.document.status, 'fallback')
        item, = result.document.passages
        self.assertEqual((item.text, item.start, item.end), (TEXT, 0, len(TEXT)))

    def test_transport_timeout_does_not_submit_another_request(self):
        client = Mock()
        client.generate.side_effect = GenerationError('timeout', 'Délai dépassé.')
        result = self.run_with(client)
        self.assertEqual(result.document.status, 'fallback')
        self.assertEqual(result.attempts[0].error, 'timeout')
        self.assertEqual(client.generate.call_count, 1)


class OllamaClientTests(unittest.TestCase):
    def test_unlimited_timeout_is_forwarded_to_http(self):
        self.assertEqual(OllamaConfig().timeout_seconds, 90.0)
        with patch('ollama_client.urlopen', return_value=io.BytesIO(b'{}')) as request:
            OllamaClient(OllamaConfig(timeout_seconds=None))._request('/api/tags')
        self.assertIsNone(request.call_args.kwargs['timeout'])

    def test_http_request_preserves_raw_text_and_config(self):
        config = OllamaConfig(model_name='autre-modele', think=None, timeout_seconds=5.0)
        schema = {'type': 'object'}
        response = io.BytesIO(json.dumps({
            'message': {'content': '{}'}, 'done': True, 'total_duration': 2_000_000_000,
            'eval_duration': 1_000_000_000, 'eval_count': 12,
        }).encode())
        with patch('ollama_client.urlopen', return_value=response) as request:
            result = OllamaClient(config).generate('Consigne', TEXT, schema)
        payload = json.loads(request.call_args.args[0].data)
        self.assertEqual(payload['messages'][1]['content'], TEXT)
        self.assertEqual(payload['model'], 'autre-modele')
        self.assertEqual(payload['format'], schema)
        self.assertNotIn('think', payload)
        self.assertEqual(request.call_args.kwargs['timeout'], 5.0)
        self.assertEqual((result.server_seconds, result.generation_seconds, result.output_tokens), (2, 1, 12))

    def test_length_limits_get_a_grammar_margin_then_cut_at_a_boundary(self):
        schema = {'type': 'object', 'properties': {
            'claims': {'type': 'array', 'items': {'$ref': '#/$defs/Claim'}},
            'note': {'anyOf': [{'type': 'string', 'maxLength': 10}, {'type': 'null'}]}},
            '$defs': {'Claim': {'type': 'object', 'properties': {'text': {'type': 'string', 'maxLength': 40}}}}}
        long_claim = 'Premier fait bien établi ici. Second fait qui dépasse la limite'
        content = json.dumps({'claims': [{'text': long_claim}, {'text': 'court'}], 'note': 'un mot de trop'})
        response = io.BytesIO(json.dumps({'message': {'content': content}, 'done': True}).encode())
        with patch('ollama_client.urlopen', return_value=response) as request:
            result = OllamaClient(OllamaConfig()).generate('Consigne', TEXT, schema)
        sent = json.loads(request.call_args.args[0].data)['format']
        self.assertEqual(sent['$defs']['Claim']['properties']['text']['maxLength'], 60)
        self.assertEqual(schema['$defs']['Claim']['properties']['text']['maxLength'], 40)
        value = json.loads(result.content)
        self.assertEqual(value['claims'], [{'text': 'Premier fait bien établi ici.'}, {'text': 'court'}])
        self.assertEqual(value['note'], 'un mot de')
        self.assertTrue(long_claim.startswith(value['claims'][0]['text']))

    def test_content_within_limits_is_kept_verbatim(self):
        schema = {'type': 'object', 'properties': {'text': {'type': 'string', 'maxLength': 40}}}
        content = '{ "text" :  "court" }'
        response = io.BytesIO(json.dumps({'message': {'content': content}, 'done': True}).encode())
        with patch('ollama_client.urlopen', return_value=response):
            result = OllamaClient(OllamaConfig()).generate('Consigne', TEXT, schema)
        self.assertEqual(result.content, content)

    def test_truncated_attempt_keeps_partial_model_response(self):
        client = OllamaClient(OllamaConfig())
        with patch.object(client, '_request', return_value={
            'message': {'content': '{"passages":'}, 'done': True, 'done_reason': 'length',
        }):
            result = segment_document(TEXT, SOURCE, client, prompt='Découpe', prompt_version='v1')
        self.assertEqual(result.document.status, 'fallback')
        self.assertEqual(result.attempts[0].error, 'truncated')
        self.assertEqual(result.attempts[0].generation.content, '{"passages":')

    def test_distinguishes_network_and_protocol_errors(self):
        client = OllamaClient(OllamaConfig())
        for error, kind in [
            (URLError(TimeoutError()), 'timeout'),
            (URLError(ConnectionRefusedError()), 'connection'),
            (HTTPError('http://localhost', 503, 'busy', {}, None), 'http'),
        ]:
            with self.subTest(kind=kind), patch('ollama_client.urlopen', side_effect=error):
                with self.assertRaises(GenerationError) as caught:
                    client.generate('Prompt', TEXT, {})
                self.assertEqual(caught.exception.kind, kind)
        with patch('ollama_client.urlopen', return_value=io.BytesIO(b'not json')):
            with self.assertRaises(GenerationError) as caught:
                client.generate('Prompt', TEXT, {})
            self.assertEqual(caught.exception.kind, 'protocol')


class NaiveCopy:
    """Recopie comme Qwen : sans échapper ni guillemet droit ni barre oblique inverse."""
    def __init__(self, *parts):
        self.parts, self.inputs = parts, []

    def generate(self, prompt, text, schema):
        self.inputs.append(text)
        cuts = [0, *(text.index(part) for part in self.parts[1:]), len(text)]
        items = [f'{{"title":"Sujet","text":"{text[a:b]}"}}'.replace('\n', '\\n')
                 for a, b in zip(cuts, cuts[1:])]
        return Generation(content='{"passages":[' + ','.join(items) + ']}')


class StraightQuoteTests(unittest.TestCase):
    TEXT = 'Il a déclaré « contre Al-Assad." Raslan était en contact.\nChemin C:\\dossier "final".\n'

    def test_model_never_receives_characters_it_would_not_escape(self):
        for options in ({}, {'restore_separators': True}, {'coherent': True, 'restore_separators': True}):
            with self.subTest(**options):
                client = NaiveCopy('Il a', 'Chemin')
                result = segment_document(self.TEXT, SOURCE, client, prompt='Découpe', prompt_version='v1', **options)
                self.assertEqual(result.document.status, 'validated')
                self.assertEqual(''.join(p.text for p in result.document.passages), self.TEXT)
                for p in result.document.passages:
                    self.assertEqual(p.text, self.TEXT[p.start:p.end])
                self.assertFalse(any(char in sent for sent in client.inputs for char in '"\\'))

    def test_escaped_copy_of_the_original_characters_is_still_anchored(self):
        client = Mock()
        client.generate.return_value = proposal(self.TEXT)
        result = segment_document(self.TEXT, SOURCE, client, prompt='Découpe', prompt_version='v1')
        self.assertEqual(result.document.status, 'validated')
        self.assertEqual(result.document.passages[0].text, self.TEXT)


class CopyDriftTests(unittest.TestCase):
    HEADER = 'International Research and Documentation Center\n1\n'
    FIRST = 'Day 1 of Trial. Judge Wiedner opened the hearing and read the indictment to the court. ' * 3
    SECOND = 'Testimony of P10. The witness described the branch, the guards and the cells in detail. ' * 3
    TEXT = HEADER + FIRST + '\n' + SECOND + '\n'

    def run_with(self, first, second):
        client = Mock()
        client.generate.return_value = Generation(content=json.dumps({'passages': [
            {'title': 'Ouverture', 'text': first}, {'title': 'Témoin', 'text': second}]}))
        return segment_document(self.TEXT, SOURCE, client, prompt='Découpe', prompt_version='v1',
                                restore_separators=True, coherent=True)

    def test_small_copy_drift_keeps_thematic_boundaries_on_the_exact_source(self):
        # Rapport 1 : le « 1 » isolé de l'en-tête est omis ; ailleurs une coquille corrigée.
        first = self.HEADER.replace('\n1\n', '\n') + self.FIRST.replace('Judge', 'Jude', 1)
        result = self.run_with(first, self.SECOND)
        self.assertEqual(result.document.status, 'validated')
        self.assertEqual([p.title for p in result.document.passages], ['Ouverture', 'Témoin'])
        self.assertEqual(result.document.passages[1].text, self.SECOND + '\n')
        self.assertEqual(''.join(p.text for p in result.document.passages), self.TEXT)

    def test_page_header_moved_to_a_passage_start_keeps_thematic_boundaries(self):
        # Rapport 29 : Qwen déplace l'en-tête de page courant du milieu d'un passage vers son début.
        header = 'International Research and Documentation Center 4 '
        first = ' '.join(f'Question {i}: Judge Wiedner asked how checkpoint {i} in Harasta was set up.'
                         for i in range(1, 9)) + ' '
        before = ' '.join(f'Answer {i}: P28 said the forces at checkpoint {i} detained anyone in their way.'
                          for i in range(1, 9)) + ' '
        after = ' '.join(f'Detail {i}: officers searched house {i} for demonstrators that week.'
                         for i in range(1, 9)) + '\n'
        text = first + before + header + after
        client = Mock()
        client.generate.return_value = Generation(content=json.dumps({'passages': [
            {'title': 'Barrages', 'text': first}, {'title': 'Arrestations', 'text': header + before + after}]}))
        result = segment_document(text, SOURCE, client, prompt='Découpe', prompt_version='v1',
                                  restore_separators=True, coherent=True)
        self.assertEqual(result.document.status, 'validated')
        self.assertEqual([p.title for p in result.document.passages], ['Barrages', 'Arrestations'])
        self.assertEqual(result.document.passages[1].text, before + header + after)
        self.assertEqual(''.join(p.text for p in result.document.passages), text)

    def test_rewritten_copy_still_falls_back(self):
        result = self.run_with(self.HEADER + self.FIRST, 'Testimony of P10. A summary of what the witness said.')
        self.assertEqual(result.document.status, 'fallback')
        self.assertEqual([a.error for a in result.attempts], ['fidelity', 'fidelity'])
        self.assertEqual(result.document.passages[0].text, self.TEXT)


class Scripted:
    """Client qui rejoue des réponses et garde ce qu'il a reçu."""
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def generate(self, prompt, text, schema):
        self.calls.append((prompt, text, schema))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return Generation(content=answer if isinstance(answer, str) else json.dumps(answer))


def cuts(*items):
    return {'passages': [{'start': start, 'title': title} for start, title in items]}


class CutSegmentationTests(unittest.TestCase):
    TEXT = ('Trial Day 5 - May 18, 2020\n\n'
            'Mr. Wiedner opened the hearing at 9:30 a.m. and the court heard two witnesses that day.\n'
            'The first witness described "the branch" and its cells.\n'
            'He said the guards beat detainees. He named two of them.\n\n'
            'Testimony of P10\n\n'
            'The second witness spoke about her arrest. She was held for three days.\n')
    # Une reformulation, pas une recopie : aucun ancrage possible sur la source.
    REWRITTEN = {'passages': [{'title': 'Résumé', 'text': 'Deux témoins ont été entendus par la cour ce jour-là, '
                                                          'selon le compte rendu de la séance.'}]}

    def units(self):
        from cut_segmentation import numbered, units
        bounds = units(self.TEXT)
        return bounds, numbered(self.TEXT, bounds).split('\n')

    def test_units_cover_the_text_and_never_split_after_an_abbreviation(self):
        bounds, lines = self.units()
        self.assertEqual(''.join(self.TEXT[a:b] for a, b in bounds), self.TEXT)
        self.assertTrue(all(left[1] == right[0] for left, right in zip(bounds, bounds[1:])))
        self.assertTrue(any(line.endswith('] Mr. Wiedner opened the hearing at 9:30 a.m. and the court heard two '
                                          'witnesses that day.') for line in lines))
        self.assertEqual([line.split('] ')[0] for line in lines], [f'[{n}' for n in range(1, len(lines) + 1)])

    def test_long_unit_without_sentence_end_is_split_at_line_breaks(self):
        from cut_segmentation import MAX_UNIT, units
        table = ''.join(f'ligne {n} | valeur {n} | sans point final\n' for n in range(60))
        bounds = units(table)
        self.assertGreater(len(bounds), 1)
        self.assertEqual(''.join(table[a:b] for a, b in bounds), table)
        self.assertTrue(all(b - a <= MAX_UNIT for a, b in bounds))
        self.assertTrue(all(table[b - 1] == '\n' for a, b in bounds))

    def test_cuts_as_main_method_take_exact_passages_from_the_source(self):
        _, lines = self.units()
        second = next(n for n, line in enumerate(lines, 1) if 'Testimony of P10' in line)
        # Coupes rendues dans le désordre, en double, et sans l'unité 1 : le texte reste couvert.
        client = Scripted(cuts((second, 'Témoignage "P10"'.replace('"', '＂')), (2, 'Audience'), (second, 'Doublon')))
        result = segment_document(self.TEXT, SOURCE, client, prompt='Découpe', prompt_version='v1',
                                  cut_prompt='Coupe', method='cuts')
        self.assertEqual(result.document.status, 'validated')
        self.assertEqual([p.title for p in result.document.passages], ['Audience', 'Témoignage "P10"'])
        self.assertEqual(''.join(p.text for p in result.document.passages), self.TEXT)
        self.assertTrue(result.document.passages[1].text.startswith('Testimony of P10'))
        for p in result.document.passages:
            self.assertEqual(p.text, self.TEXT[p.start:p.end])
        (prompt, shown, schema), = client.calls
        self.assertEqual(prompt, 'Coupe')
        self.assertNotIn('"', shown)
        self.assertEqual(schema['$defs']['Cut']['properties']['start']['enum'], list(range(1, len(lines) + 1)))
        self.assertEqual([a.method for a in result.attempts], ['cuts'])

    def test_cuts_rescue_a_text_whose_copy_was_refused_twice(self):
        _, lines = self.units()
        second = next(n for n, line in enumerate(lines, 1) if 'Testimony of P10' in line)
        client = Scripted(self.REWRITTEN, self.REWRITTEN, cuts((1, 'Audience'), (second, 'Témoin')))
        result = segment_document(self.TEXT, SOURCE, client, prompt='Découpe', prompt_version='v1',
                                  restore_separators=True, coherent=True, cut_prompt='Coupe')
        self.assertEqual(result.document.status, 'validated')
        self.assertEqual([(a.error, a.method) for a in result.attempts],
                         [('fidelity', None), ('fidelity', None), (None, 'cuts')])
        self.assertEqual([p.title for p in result.document.passages], ['Audience', 'Témoin'])
        self.assertEqual(''.join(p.text for p in result.document.passages), self.TEXT)
        self.assertEqual([call[0] == 'Coupe' for call in client.calls], [False, False, True])

    def test_rescue_is_skipped_without_cut_prompt_and_after_a_transport_failure(self):
        client = Scripted(self.REWRITTEN, self.REWRITTEN)
        result = segment_document(self.TEXT, SOURCE, client, prompt='Découpe', prompt_version='v1', coherent=True)
        self.assertEqual((result.document.status, len(client.calls)), ('fallback', 2))
        client = Scripted(GenerationError('timeout', 'Délai dépassé.'))
        result = segment_document(self.TEXT, SOURCE, client, prompt='Découpe', prompt_version='v1',
                                  coherent=True, cut_prompt='Coupe')
        self.assertEqual((result.document.status, len(client.calls)), ('fallback', 1))

    def test_truncated_copy_is_rescued_and_an_unreadable_cut_answer_falls_back(self):
        client = Scripted(GenerationError('truncated', 'Sortie interrompue.'), cuts((1, 'Tout')))
        result = segment_document(self.TEXT, SOURCE, client, prompt='Découpe', prompt_version='v1',
                                  coherent=True, cut_prompt='Coupe')
        self.assertEqual(result.document.status, 'validated')
        self.assertEqual(result.document.passages[0].text, self.TEXT)
        # Coupes illisibles puis recopie refusée : repli sur le document intégral.
        client = Scripted('{"passages":[]}', '{"passages":[]}', self.REWRITTEN, self.REWRITTEN)
        result = segment_document(self.TEXT, SOURCE, client, prompt='Découpe', prompt_version='v1',
                                  coherent=True, cut_prompt='Coupe', method='cuts')
        self.assertEqual(result.document.status, 'fallback')
        self.assertEqual([(a.error, a.method) for a in result.attempts],
                         [('structure', 'cuts')] * 2 + [('fidelity', None)] * 2)
        self.assertEqual(result.document.passages[0].text, self.TEXT)

    def test_copy_rescues_cuts_that_were_refused_or_truncated(self):
        copied = {'passages': [{'title': 'Audience', 'text': self.TEXT}]}
        for failure in (['{"passages":[]}', '{"passages":[]}'], [GenerationError('truncated', 'Sortie interrompue.')]):
            with self.subTest(failure=failure):
                client = Scripted(*failure, copied)
                result = segment_document(self.TEXT, SOURCE, client, prompt='Découpe', prompt_version='v1',
                                          restore_separators=True, coherent=True, cut_prompt='Coupe', method='cuts')
                self.assertEqual(result.document.status, 'validated')
                self.assertEqual([p.title for p in result.document.passages], ['Audience'])
                self.assertEqual(result.document.passages[0].text, self.TEXT)
                self.assertEqual([call[0] for call in client.calls], ['Coupe'] * len(failure) + ['Découpe'])
                self.assertEqual(result.attempts[-1].method, None)

    def test_copy_does_not_rescue_cuts_after_a_transport_failure(self):
        client = Scripted(GenerationError('timeout', 'Délai dépassé.'))
        result = segment_document(self.TEXT, SOURCE, client, prompt='Découpe', prompt_version='v1',
                                  coherent=True, cut_prompt='Coupe', method='cuts')
        self.assertEqual((result.document.status, len(client.calls)), ('fallback', 1))

    def test_window_whose_cuts_failed_is_rescued_by_copy_on_the_next_import(self):
        import tempfile
        from long_segmentation import segment_long_document
        text = self.TEXT * 3
        with tempfile.TemporaryDirectory() as directory:
            options = dict(prompt='Découpe', prompt_version='v1', checkpoint_dir=Path(directory),
                           progress=lambda message: None, coherent=True, cut_prompt='Coupe', method='cuts')
            failed = Scripted('{"passages":[]}', '{"passages":[]}', self.REWRITTEN, self.REWRITTEN)
            first = segment_long_document(text, SOURCE, failed, **options)
            self.assertEqual(first.document.status, 'fallback')
            client = Scripted({'passages': [{'title': 'Audience', 'text': text}]})
            second = segment_long_document(text, SOURCE, client, **options)
            self.assertEqual(second.document.status, 'validated')
            self.assertEqual([call[0] for call in client.calls], ['Découpe'])
            self.assertEqual(''.join(p.text for p in second.document.passages), text)

    def test_window_left_in_fallback_is_rescued_on_the_next_import_without_copying_again(self):
        import tempfile
        from long_segmentation import segment_long_document
        text = self.TEXT * 3
        with tempfile.TemporaryDirectory() as directory:
            options = dict(prompt='Découpe', prompt_version='v1', checkpoint_dir=Path(directory),
                           progress=lambda message: None, coherent=True)
            first = segment_long_document(text, SOURCE, Scripted(self.REWRITTEN, self.REWRITTEN), **options)
            self.assertEqual(first.document.status, 'fallback')
            client = Scripted(cuts((1, 'Audience'), (5, 'Suite')))
            second = segment_long_document(text, SOURCE, client, cut_prompt='Coupe', **options)
            self.assertEqual(second.document.status, 'validated')
            self.assertEqual([call[0] for call in client.calls], ['Coupe'])
            self.assertEqual(''.join(p.text for p in second.document.passages), text)
            self.assertNotIn('Extrait du document', [p.title for p in second.document.passages])
            # Le point de reprise garde le résultat rattrapé : aucun appel au troisième import.
            third = segment_long_document(text, SOURCE, Scripted(), cut_prompt='Coupe', **options)
            self.assertEqual(third.document.passages, second.document.passages)
