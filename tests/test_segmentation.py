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
