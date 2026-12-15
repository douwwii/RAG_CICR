"""Langue par dossier : consignes et fidélité, sans modèle distant."""
import json
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ingestion import ingest_pdf
from long_segmentation import segment_long_document
from prompt_languages import LANGUAGES, output_rule, prompts_for
from query_rewriting import rewrite_question, validate_rewrite
from reranking import cache_key, rerank
from schemas import DocumentMetadata
from segmentation import segment_document
from segmentation_schemas import Generation, GenerationError
from web.jobs import JobRepository
from test_reranking import candidates, proposal


class CaseLanguageTests(unittest.TestCase):
    def test_legacy_settings_migrate_and_preserve_archive_and_language_independently(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'jobs.sqlite'
            with closing(sqlite3.connect(path)) as db, db:
                db.execute('CREATE TABLE dossier_settings (dossier_id TEXT PRIMARY KEY, archived INTEGER NOT NULL DEFAULT 0)')
                db.execute("INSERT INTO dossier_settings VALUES ('A', 1)")
            jobs = JobRepository(path)
            self.assertEqual(jobs.archived(), {'A'})
            self.assertIsNone(jobs.language('A'))
            self.assertIsNone(jobs.language('B'))
            jobs.set_language('A', 'en')
            self.assertEqual(jobs.archived(), {'A'})
            jobs.archive('A', False)
            jobs.archive('B', True)
            reopened = JobRepository(path)
            self.assertEqual(reopened.language('A'), 'en')
            self.assertEqual(reopened.archived(), {'B'})
            self.assertIsNone(reopened.language('B'))
            reopened.set_language('A', None)
            self.assertIsNone(reopened.language('A'))
            with self.assertRaises(ValueError):
                reopened.set_language('A', '../../other')

    def test_instructions_are_in_english_and_name_the_case_language(self):
        names = dict(fr='French', en='English', es='Spanish', ar='Arabic')
        for language in LANGUAGES:
            with self.subTest(language=language):
                bundle = prompts_for(language)
                self.assertTrue(bundle['query_rewriting'].startswith('You prepare a semantic document search'))
                self.assertIn(f'Rephrase the question in {names[language]}', bundle['query_rewriting'])
                self.assertNotIn('{language}', json.dumps(bundle))
                # La consigne de reprise garde son champ, rempli au moment de l'échec.
                self.assertIn('{kind}', bundle['segmentation_retry'])
        self.assertEqual(output_rule(None, 'every label')[:48], '\nOutput language: English. Write every label in ')
        self.assertIn('Write every label in Arabic', output_rule('ar', 'every label'))

    def test_question_is_rewritten_in_each_selected_language(self):
        source = 'Où Lina a-t-elle été vue le 8 mai ?'
        translations = {
            'fr': source,
            'en': 'Where was Lina seen on 8 May?',
            'es': '¿Dónde fue vista Lina el 8 de mayo?',
            'ar': 'أين شوهدت Lina في 8 مايو؟',
        }
        for language, query in translations.items():
            with self.subTest(language=language):
                client, encoder = Mock(), Mock()
                client.generate.return_value = Generation(content=json.dumps({'query': query}))
                self.assertEqual(rewrite_question(client, source, encoder, document_language=language), query)
                self.assertEqual(client.generate.call_args.args[:2],
                                 (prompts_for(language)['query_rewriting'], source))
                encoder.validate_query.assert_called_once_with(query)

    def test_translated_negations_uncertainty_and_dates_keep_their_meaning(self):
        source = 'Qui pourrait ne pas avoir vu Lina le 8 mai ?'
        for language, query in [
            ('en', 'Who might not have seen Lina on 8 May?'),
            ('es', '¿Quién podría no haber visto a Lina el 8 de mayo?'),
            ('ar', 'من ربما لم ير Lina في 8 مايو؟'),
        ]:
            with self.subTest(language=language):
                validate_rewrite(source, query, document_language=language)
        for query in [
            'Who might have seen Lina on 8 May?',
            'Who did not see Lina on 8 May?',
            'Who might not have seen Nora on 8 May?',
            'Who might not have seen Lina on 9 May?',
            'Who might not have seen Lina on 8 June?',
            'Who might not have seen Lina on 8 May.',
        ]:
            with self.subTest(query=query), self.assertRaises(ValueError):
                validate_rewrite(source, query, document_language='en')

    def test_reverse_translation_and_modal_may_are_not_date_changes(self):
        for source, query, language in [
            ('Who may have seen Lina?', 'Qui pourrait avoir vu Lina ?', 'fr'),
            ('Qui aurait vu Lina ?', 'Who may have seen Lina?', 'en'),
            ('هل تم تأكيد وفاة Adam؟', 'Is the death of Adam confirmed?', 'en'),
            ('¿Dónde fue vista Lina el 8 de mayo?', 'Où Lina a-t-elle été vue le 8 mai ?', 'fr'),
        ]:
            with self.subTest(source=source):
                validate_rewrite(source, query, document_language=language)

    def test_translated_sentence_opening_is_not_a_changed_name(self):
        # Banc Coblence : ces traductions correctes étaient refusées pour leur seul premier mot.
        for source, query in [
            ('Sur quelle période l\'accusation reproche-t-elle à Raslan les crimes commis dans la branche ?',
             'During what time period does the prosecution allege that Raslan committed the crimes in the branch?'),
            ('Selon P24, qui commandait la Division 40, et l\'a-t-elle rencontré ?',
             'According to P24, who commanded Division 40, and did P24 meet this commander?'),
            ('Raslan a-t-il nié ? Selon qui ?', 'Did Raslan deny it? According to whom?'),
        ]:
            with self.subTest(source=source):
                validate_rewrite(source, query, document_language='en')
        for query in ['During what time period does the prosecution allege that Younes committed the crimes?',
                      'During what time period does the prosecution allege that Raslan and Younes committed the crimes?']:
            with self.subTest(query=query), self.assertRaises(ValueError):
                validate_rewrite('Sur quelle période l\'accusation reproche-t-elle à Raslan les crimes ?', query,
                                 document_language='en')

    def test_failed_or_overlong_translation_uses_original_question(self):
        source = 'Où Lina a-t-elle été vue ?'
        client, encoder = Mock(), Mock()
        client.generate.return_value = Generation(content='{"query":"Where was Nora seen?"}')
        self.assertEqual(rewrite_question(client, source, encoder, document_language='en'), source)
        client.generate.return_value = Generation(content='{"query":"Where was Lina seen?"}')
        encoder.validate_query.side_effect = ValueError('Trop long')
        self.assertEqual(rewrite_question(client, source, encoder, document_language='en'), source)
        client.generate.side_effect = GenerationError('connection', 'Indisponible')
        self.assertEqual(rewrite_question(client, source, encoder, document_language='en'), source)

    def test_import_selects_prompt_and_retry_for_short_and_long_pdf(self):
        source = DocumentMetadata(document_id='DOC', dossier_id='A', source_kind='pdf', source_path='source.pdf')
        for language in LANGUAGES:
            for size, target in [(100, 'ingestion.segment_document'), (9000, 'long_segmentation.segment_long_document')]:
                with self.subTest(language=language, size=size), \
                     patch('ingestion.extract_pdf', return_value=Mock(text='a' * size)), \
                     patch(target, side_effect=RuntimeError('stop')) as segment:
                    with self.assertRaisesRegex(RuntimeError, 'stop'):
                        ingest_pdf(Path('/unused/source.pdf'), source, Mock(), Mock(), Mock(),
                                   Path('/unused/artifact.json'), lambda _: None, coherent=True,
                                   document_language=language)
                    self.assertEqual(segment.call_args.kwargs['prompt'], prompts_for(language)['segmentation'])
                    self.assertEqual(segment.call_args.kwargs['retry_prompt'], prompts_for(language)['segmentation_retry'])
                    self.assertEqual(segment.call_args.kwargs['cut_prompt'], prompts_for(language)['segmentation_cuts'])
                    self.assertEqual(segment.call_args.kwargs['method'], 'cuts')
                    self.assertEqual(segment.call_args.kwargs['prompt_version'], f'case-v2-{language}+cuts-v2')

    def test_localized_segmentation_repair_keeps_exact_source(self):
        source = DocumentMetadata(document_id='DOC', dossier_id='A', source_kind='pdf', source_path='source.pdf')
        text = 'Lina was seen near the station. No confirmation is available.'
        for language in LANGUAGES:
            with self.subTest(language=language):
                bundle = prompts_for(language)
                client = Mock()
                client.generate.side_effect = [Generation(content='{}'), Generation(content=json.dumps({
                    'passages': [{'title': 'Source', 'text': text}]}))]
                run = segment_document(text, source, client, prompt=bundle['segmentation'],
                                       prompt_version='test', retry_prompt=bundle['segmentation_retry'])
                self.assertEqual(run.document.status, 'validated')
                self.assertEqual(run.document.passages[0].text, text)
                self.assertEqual(client.generate.call_args_list[1].args[0],
                                 bundle['segmentation'] + '\n\n' + bundle['segmentation_retry'].format(kind='structure'))

    def test_long_segmentation_checkpoints_depend_on_language(self):
        source = DocumentMetadata(document_id='DOC', dossier_id='A', source_kind='pdf', source_path='source.pdf')
        text = 'Lina was seen. No confirmation.\n' * 400
        def generate(prompt, chunk, schema):
            return Generation(content=json.dumps({'passages': [{'title': 'Source', 'text': chunk}]}))
        with tempfile.TemporaryDirectory() as directory:
            for language, cached in [('en', False), ('en', True), ('es', False)]:
                bundle = prompts_for(language)
                client = Mock(spec=['generate'])
                client.generate.side_effect = generate
                run = segment_long_document(text, source, client, prompt=bundle['segmentation'],
                    prompt_version=f'case-v2-{language}', retry_prompt=bundle['segmentation_retry'],
                    checkpoint_dir=Path(directory), progress=lambda _: None, coherent=True)
                self.assertEqual(''.join(p.text for p in run.document.passages), text)
                if cached:
                    client.generate.assert_not_called()
                else:
                    self.assertGreater(client.generate.call_count, 1)

    def test_reranking_localizes_initial_batch_and_repair_instructions(self):
        source = candidates(8)
        for item in source:
            item['text'] *= 60
        for language in LANGUAGES:
            with self.subTest(language=language):
                bundle = prompts_for(language)
                client = Mock()
                def generate(prompt, payload, schema):
                    if client.generate.call_count == 1:
                        return Generation(content='{}')
                    data = json.loads(payload)
                    chosen = data['candidates'][:data['select_count']]
                    if 'text' not in chosen[0]:
                        return Generation(content=json.dumps(dict(selected=[item['passage_id'] for item in chosen],
                                                                  coverage='direct')))
                    return Generation(content=json.dumps(proposal(chosen)))
                client.generate.side_effect = generate
                result = rerank(client, 'Où est Lina ?', source, limit=2, input_budget=4300,
                                document_language=language)
                self.assertEqual(result['reranking']['status'], 'applied')
                calls = client.generate.call_args_list
                self.assertGreater(len(calls), 3)
                for call in calls:
                    self.assertTrue(call.args[0].startswith(bundle['reranking']))
                    self.assertEqual(json.loads(call.args[1])['question'], 'Où est Lina ?')
                self.assertTrue(calls[1].args[0].endswith(bundle['reranking_retry']))
                self.assertTrue(calls[-1].args[0].endswith(bundle['reranking_batch']))
                self.assertEqual([p['text'] for p in result['results']], [p['text'] for p in source[:2]])
        keys = {cache_key('Où est Lina ?', source, 2, 'qwen', document_language=language)
                for language in (None, *LANGUAGES)}
        self.assertEqual(len(keys), 5)
