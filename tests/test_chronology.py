"""Chronologie du dossier : vérifications pures, puis cycle complet avec un modèle simulé."""
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_web
from segmentation_schemas import GenerationError
from web.chronology import ExtractedMention, timeless, verify

TEXT = 'Le 3 mars 1987, Jean Dupont a vu Marie pres de Lyon. Le rapport est clos.'
QUOTE = 'Le 3 mars 1987, Jean Dupont a vu Marie pres de Lyon.'
SOURCE = dict(document_id='doc', name='piece.txt', start=100, end=100 + len(TEXT), text=TEXT)


def mention(**changes):
    values = dict(quote=QUOTE, date_text='3 mars 1987', date_start='1987-03-03', date_end=None,
                  derivation='explicit', inference_note='', date_role='event', label='Jean Dupont vu pres de Lyon',
                  persons=['Jean Dupont'], places=['Lyon'], speaker='', modality='stated')
    return values | changes


class FakeModel:
    def __init__(self, payload=None):
        self.payload = {'mentions': [mention()]} if payload is None else payload
        self.calls = 0
        self.error = None

    def generate(self, prompt, text, schema):
        self.calls += 1
        if self.error:
            raise self.error
        content = self.payload if isinstance(self.payload, str) else json.dumps(self.payload)
        return SimpleNamespace(content=content)


class VerifyTests(unittest.TestCase):
    def check(self, **changes):
        return verify(ExtractedMention(**mention(**changes)), SOURCE)

    def test_exact_quote_is_located_with_absolute_positions(self):
        result = self.check()
        self.assertEqual((result['start'], result['end']), (100, 100 + len(QUOTE)))
        self.assertEqual(result['quote'], QUOTE)
        self.assertEqual(result['precision'], 'day')
        self.assertEqual(len(result['mention_id']), 32)

    def test_kept_quote_comes_from_the_source(self):
        result = self.check(quote='Le 3 mars 1987,  Jean Dupont a vu Marie pres de Lyon.')
        self.assertEqual(result['quote'], QUOTE)

    def test_missing_quote_or_date_is_rejected(self):
        self.assertIsNone(self.check(quote='Une phrase qui ne figure pas dans la source.'))
        self.assertIsNone(self.check(date_text='4 avril 1990'))

    def test_invalid_dates_are_cleared(self):
        for start, end in [('1987-02-30', None), ('1987-13', None), ('0999', None),
                           ('1987-03', '1987-02'), ('1987-03-03', 'abc')]:
            result = self.check(date_start=start, date_end=end)
            self.assertIsNone(result['date_start'], (start, end))
            self.assertIsNone(result['date_end'])
            self.assertEqual(result['precision'], 'unknown')
        self.assertIsNone(self.check(date_start=None, date_end='1987-05')['date_end'])
        self.assertEqual(self.check(date_start='1987-03', date_end='1987-05')['precision'], 'month')

    def test_derivation_is_checked_by_code(self):
        short = self.check(quote=QUOTE, date_text='3 mars', date_start='1987-03-03')
        self.assertEqual(short['derivation'], 'inferred')
        full = self.check()
        self.assertEqual(full['derivation'], 'explicit')
        undated = self.check(date_start=None, derivation='inferred', inference_note='En-tete')
        self.assertEqual((undated['derivation'], undated['inference_note']), ('explicit', ''))

    def test_names_absent_from_the_quote_are_dropped(self):
        result = self.check(persons=['Jean Dupont', 'Paul Martin', 'jean  dupont'], places=['Lyon', 'Paris'])
        self.assertEqual(result['persons'], ['Jean Dupont'])
        self.assertEqual(result['places'], ['Lyon'])

    def test_identifier_ignores_position_in_dossier(self):
        other = dict(SOURCE, name='renomme.txt')
        self.assertEqual(self.check()['mention_id'], verify(ExtractedMention(**mention()), other)['mention_id'])


class TimelessTests(unittest.TestCase):
    def test_bare_durations_and_clock_times_are_timeless(self):
        for text in ('three days', 'for 14 years', 'a week', 'five days or a week', 'every 15-30 minutes', '24-hours',
                     'around 10:00 a.m.', 'from 12:45-1:45 pm', '11:33AM', 'trois jours', 'pendant deux semaines',
                     'vers 10 h 30', 'à 14h15', 'durante tres días', 'a las 9:30', 'لمدة يومين', 'ثلاثة أيام',
                     'الساعة 10:30'):
            self.assertTrue(timeless(text), text)

    def test_dates_and_relative_markers_are_kept(self):
        for text in ('3 mars 1987', '2011', 'April 2020', 'before 2011', 'de 2011 à 2012', 'Monday April 27', 'Day 1',
                     'jour 3', 'the following day', 'two days before his arrest', 'after three days', 'ten years ago',
                     'thirty minutes later', 'on the second day', 'la veille', 'trois jours plus tard',
                     'il y a dix ans', 'hace tres días', 'بعد ثلاثة أيام', '15 March 2011 at 10:00', 'clos'):
            self.assertFalse(timeless(text), text)


class ChronologyTests(unittest.TestCase):
    setUp = test_web.WebTests.setUp
    tearDown = test_web.WebTests.tearDown

    def settle(self):
        self.service.executor.submit(lambda: None).result(timeout=5)
        self.service.general.executor.submit(lambda: None).result(timeout=5)

    def import_text(self, model, text=TEXT):
        with patch.object(self.service.chronology, 'client', return_value=model):
            response = self.client.post('/api/dossiers/A/imports', files={'file': ('piece.txt', text.encode(), 'text/plain')})
            job = response.json()['job']['job_id']
            for _ in range(200):
                if self.service.jobs.get(job)['status'] in {'done', 'error'}:
                    break
                time.sleep(.01)
            self.settle()
        self.assertEqual(self.service.jobs.get(job)['status'], 'done')
        return self.service.jobs.get(job)['document_id']

    def post(self, model, dossier='A'):
        with patch.object(self.service.chronology, 'client', return_value=model):
            response = self.client.post(f'/api/dossiers/{dossier}/chronology')
            self.assertEqual(response.status_code, 200)
            self.settle()
        return self.client.get(f'/api/dossiers/{dossier}/chronology').json()

    def test_full_cycle_sorts_and_does_not_recall_the_model(self):
        model = FakeModel({'mentions': [
            mention(quote='Le rapport est clos.', date_text='clos', date_start=None, label='Rapport clos',
                    persons=[], places=[]),
            mention(),
        ]})
        self.import_text(model)
        data = self.client.get('/api/dossiers/A/chronology').json()
        self.assertEqual(data['status'], 'ready')
        self.assertEqual([m['date_start'] for m in data['mentions']], ['1987-03-03', None])
        self.assertEqual(data['coverage'], dict(units=1, errors=0, rejected=0))
        self.assertEqual((data['included'], data['excluded']), (1, []))
        self.assertIsNone(data['progress'])
        first = data['mentions'][0]
        self.assertEqual((first['start'], first['end'], first['page']), (0, len(QUOTE), None))
        self.assertFalse(first['has_original_pdf'])
        calls = model.calls
        self.assertEqual(self.post(model)['status'], 'ready')
        self.assertEqual(model.calls, calls)
        # Une racine absente est reconstruite à partir du cache d'unités, sans nouvel appel.
        self.service.general.scoped('A').clear()
        self.assertEqual(self.client.get('/api/dossiers/A/chronology').json()['status'], 'missing')
        self.assertEqual(self.post(model)['status'], 'ready')

    def test_get_never_calls_the_model(self):
        model = FakeModel()
        self.import_text(model)
        calls = model.calls
        self.client.get('/api/dossiers/A/chronology')
        self.assertEqual(model.calls, calls)

    def test_rejected_citations_are_counted(self):
        model = FakeModel({'mentions': [mention(), mention(quote='Phrase inventee du 4 avril 1990.',
                                                            date_text='4 avril 1990')]})
        self.import_text(model)
        data = self.client.get('/api/dossiers/A/chronology').json()
        self.assertEqual(len(data['mentions']), 1)
        self.assertEqual(data['coverage']['rejected'], 1)

    def test_failed_unit_is_retried_alone(self):
        model = FakeModel('pas du json')
        self.import_text(model)
        data = self.client.get('/api/dossiers/A/chronology').json()
        self.assertEqual((data['status'], data['coverage']['errors'], data['mentions']), ('ready', 1, []))
        calls = model.calls
        model.payload = {'mentions': [mention()]}
        data = self.post(model)
        self.assertEqual(model.calls, calls + 1)
        self.assertEqual((data['coverage']['errors'], len(data['mentions'])), (0, 1))
        self.assertEqual(self.post(model)['status'], 'ready')
        self.assertEqual(model.calls, calls + 1)

    def test_undated_durations_and_clock_times_are_not_served(self):
        text = TEXT + ' Il est reste trois jours. Il est sorti vers 10 h 30. Il est revenu trois jours plus tard.'
        undated = dict(date_start=None, persons=[], places=[])
        model = FakeModel({'mentions': [
            mention(),
            mention(quote='Il est reste trois jours.', date_text='trois jours', label='Duree du sejour', **undated),
            mention(quote='Il est sorti vers 10 h 30.', date_text='vers 10 h 30', label='Heure de sortie', **undated),
            mention(quote='Il est revenu trois jours plus tard.', date_text='trois jours plus tard', label='Retour',
                    **undated),
        ]})
        self.import_text(model, text)
        data = self.client.get('/api/dossiers/A/chronology').json()
        self.assertEqual([m['date_text'] for m in data['mentions']], ['3 mars 1987', 'trois jours plus tard'])
        self.assertEqual(data['ignored'], 2)
        self.assertEqual(data['coverage'], dict(units=1, errors=0, rejected=0))

    def test_unreachable_qwen_ends_in_error_without_root(self):
        model = FakeModel()
        model.error = GenerationError('timeout', 'Délai dépassé.')
        self.import_text(model)
        data = self.post(model)
        self.assertEqual((data['status'], data['error']), ('error', 'qwen_unreachable'))
        self.assertIsNone(data['coverage'])
        self.assertEqual(data['mentions'], [])

    def test_move_invalidates_and_keeps_identifiers(self):
        model = FakeModel()
        document = self.import_text(model)
        before = [m['mention_id'] for m in self.client.get('/api/dossiers/A/chronology').json()['mentions']]
        self.assertEqual(len(before), 1)
        self.client.post(f'/api/dossiers/A/documents/{document}/move', json={'destination': 'B'})
        self.assertEqual(self.client.get('/api/dossiers/A/chronology').json()['status'], 'missing')
        data = self.post(model, 'B')
        self.assertEqual(data['status'], 'ready')
        self.assertEqual([m['mention_id'] for m in data['mentions']], before)

    def test_dossier_without_document_is_missing_without_model_call(self):
        model = FakeModel()
        with patch.object(self.service.chronology, 'client', return_value=model):
            data = self.client.post('/api/dossiers/A/chronology').json()
        self.assertEqual((data['status'], data['included'], data['mentions']), ('missing', 0, []))
        self.assertEqual(model.calls, 0)


if __name__ == '__main__':
    unittest.main()
