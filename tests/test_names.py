"""Relevé des noms du dossier : vérifications pures, puis cycle complet avec un modèle simulé."""
import json
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import test_web
from segmentation_schemas import GenerationError
from web.names import (ExtractedName, NamesService, assemble, close, excerpt_bounds, find_occurrences,
                       form_pattern, name_id, name_key, split_point, strip_titles, verify, written)

TEXT = ('Samir Aboud, etudiant de 22 ans, a ete arrete au Checkpoint 7. '
        'M. Aboud a ete transfere a la prison de Ramla.')
QUOTE = 'Samir Aboud, etudiant de 22 ans, a ete arrete au Checkpoint 7.'
SOURCE = dict(document_id='doc', name='piece.txt', start=100, end=100 + len(TEXT), text=TEXT)
BROTHER = 'Omar Aboud declare que son frere Samir Aboud a disparu. Aboud vit a Tal Sarrin.'
SIGHTING = 'Aboud a ete vu a Sarrin.'


def detail(**changes):
    return dict(category='identity', label='Etudiant de 22 ans', quote=QUOTE) | changes


def person(**changes):
    return dict(name='Samir Aboud', kind='person', variants=['Aboud'], details=[detail()]) | changes


def place(name):
    return dict(name=name, kind='place', variants=[], details=[])


PAYLOADS = {
    TEXT: [person(), place('Checkpoint 7')],
    BROTHER: [person(name='Omar Aboud', details=[]), person(variants=[], details=[]), place('Tal Sarrin')],
    SIGHTING: [person(name='Aboud', variants=[], details=[]), place('Sarrin')],
}


class FakeModel:
    """Répond selon le texte de l'unité reçue ; `payload` impose une réponse unique."""

    def __init__(self, payload=None):
        self.payload = payload
        self.calls = 0
        self.error = None

    def generate(self, prompt, text, schema):
        self.calls += 1
        if self.error:
            raise self.error
        payload = self.payload
        if payload is None:
            payload = {'names': PAYLOADS[json.loads(text)['text']]}
        return SimpleNamespace(content=payload if isinstance(payload, str) else json.dumps(payload))


class TruncatedModel:
    """Réponse tronquée au-delà de `limit` caractères ; sinon répond selon le début du texte reçu."""

    def __init__(self, limit):
        self.limit = limit
        self.calls = 0

    def generate(self, prompt, text, schema):
        self.calls += 1
        text = json.loads(text)['text']
        if len(text) > self.limit:
            raise GenerationError('truncated', 'Génération interrompue avant la fin.')
        names = [person()] if text.startswith(TEXT) else [person(name='Omar Aboud', variants=[], details=[detail(
            category='link', label='Frere de Samir Aboud', quote='Omar Aboud declare que son frere Samir Aboud a disparu.')])]
        return SimpleNamespace(content=json.dumps({'names': names}))


class SplitTests(unittest.TestCase):
    FILLER = ' Rien a signaler.' * 8
    LONG = TEXT + FILLER + '\n' + BROTHER + FILLER

    def extract(self, model, text):
        source = dict(document_id='doc', name='piece.txt', start=100, end=100 + len(text), text=text)
        return NamesService.extract(NamesService.__new__(NamesService), model, source, 'fr')

    def test_split_point_prefers_line_break_then_space(self):
        self.assertEqual(split_point(self.LONG), self.LONG.index('\n') + 1)
        self.assertEqual(split_point('aaaa bbbb cccc dddd'), 10)
        self.assertEqual(split_point('abcdefgh'), 4)

    def test_truncated_unit_is_read_in_two_halves_with_absolute_positions(self):
        model = TruncatedModel(len(self.LONG) - 1)
        result = self.extract(model, self.LONG)
        self.assertEqual(model.calls, 3)
        names = {name['name']: name for name in result['names']}
        self.assertEqual(set(names), {'Samir Aboud', 'Omar Aboud'})
        self.assertEqual(names['Samir Aboud']['details'][0]['start'], 100)
        found = names['Omar Aboud']['details'][0]
        self.assertEqual(found['start'], 100 + self.LONG.index('Omar Aboud'))
        self.assertEqual(self.LONG[found['start'] - 100:found['end'] - 100], found['quote'])

    def test_short_truncated_unit_stays_an_error(self):
        with self.assertRaises(GenerationError):
            self.extract(TruncatedModel(10), TEXT)


class VerifyTests(unittest.TestCase):
    def check(self, **changes):
        return verify(ExtractedName(**person(**changes)), SOURCE)

    def test_name_absent_from_the_unit_is_rejected(self):
        self.assertEqual(self.check(name='Paul Martin'), (None, 1))

    def test_variants_must_be_written_in_the_unit_and_differ_from_the_name(self):
        name, rejected = self.check(variants=['Aboud', 'aboud', 'S. Aboud', 'SAMIR  ABOUD'])
        self.assertEqual((name['variants'], rejected), (['Aboud'], 0))

    def test_kept_quote_comes_from_the_source_with_absolute_positions(self):
        loose = QUOTE.replace(' de 22 ans', '  de 22\nans')
        name, rejected = self.check(details=[detail(quote=loose)])
        kept = name['details'][0]
        self.assertEqual((kept['quote'], kept['start'], kept['end'], rejected), (QUOTE, 100, 100 + len(QUOTE), 0))
        self.assertEqual((kept['document_id'], kept['document_name']), ('doc', 'piece.txt'))
        self.assertEqual(len(kept['detail_id']), 32)

    def test_detail_without_located_quote_or_without_the_name_is_rejected(self):
        name, rejected = self.check(variants=[], details=[
            detail(quote='Une phrase qui ne figure pas dans la source.'),
            detail(quote='a ete transfere a la prison de Ramla.', label='Transfert'),
            detail(quote=QUOTE, category='other', label='Arrestation'),
        ])
        self.assertEqual(rejected, 2)
        self.assertEqual([d['label'] for d in name['details']], ['Arrestation'])

    def test_quote_without_the_name_is_widened_to_its_sentence(self):
        name, rejected = self.check(details=[detail(quote='a ete arrete au Checkpoint 7.')])
        kept = name['details'][0]
        self.assertEqual((kept['quote'], kept['start'], rejected), (QUOTE, 100, 0))

    def test_titles_are_removed_from_a_person_only(self):
        self.assertEqual(strip_titles('C. LIC. Ana Ruiz'), 'Ana Ruiz')
        self.assertEqual(strip_titles('Mme Dumas'), 'Dumas')
        self.assertEqual(strip_titles('M Aboud'), 'M Aboud')
        self.assertEqual(strip_titles('Licenciada'), '')
        self.assertEqual(written('Gral. Cesar Lopez de Lara', 'place'), 'Gral. Cesar Lopez de Lara')
        self.assertEqual(self.check(name='M. Aboud', variants=[], details=[])[0]['name'], 'Aboud')
        name, rejected = self.check(variants=['M. Aboud'], details=[])
        self.assertEqual((name['variants'], rejected), (['Aboud'], 0))

    def test_addresses_and_identifiers_are_not_names(self):
        self.assertEqual(written('ana.ruiz@exemple.org', 'person'), '')
        self.assertEqual(written('www.exemple.org', 'organization'), '')
        self.assertEqual(written('RZAH541017MTSZHR00', 'person'), '')
        self.assertEqual(written('Agence 2 Tampico', 'organization'), 'Agence 2 Tampico')
        self.assertEqual(written('Colonia 1 de Mayo', 'place'), 'Colonia 1 de Mayo')

    def test_postal_addresses_and_legal_texts_are_not_names(self):
        for address in ('calle Sonora 214', 'Av. Hidalgo', 'Blvd. Fidel Velazquez #1875', 'Edificio 1309 Norte'):
            self.assertEqual(written(address, 'place'), '', address)
        self.assertEqual(written('Sonora', 'place'), 'Sonora')
        for law in ('Código Nacional de Procedimientos Penales', 'LEY GENERAL DE VICTIMAS', 'Constitución Política'):
            self.assertEqual(written(law, 'organization'), '', law)
        self.assertEqual(written('Fiscalía General', 'organization'), 'Fiscalía General')

    def test_redundant_variants_are_dropped(self):
        text = 'Joana Beatriz Lopez depose a Tampico. JOANA BE signe. atriz Lopez signe. Tampico, Tamaulipas.'
        source = dict(SOURCE, text=text, end=100 + len(text))
        name = verify(ExtractedName(name='Joana Beatriz Lopez', kind='person',
                                    variants=['JOANA BE', 'atriz Lopez', 'Lopez']), source)[0]
        self.assertEqual(name['variants'], ['Lopez'])
        place = verify(ExtractedName(name='Tampico', kind='place', variants=['Tampico, Tamaulipas']), source)[0]
        self.assertEqual(place['variants'], [])

    def test_quote_inside_a_layout_annotation_is_rejected(self):
        text = '[En-tete : logo et « Samir Aboud, directeur »] Samir Aboud signe la lettre.'
        source = dict(SOURCE, text=text, end=100 + len(text))
        name, rejected = verify(ExtractedName(**person(variants=[], details=[
            detail(quote='Samir Aboud, directeur', label='Directeur'),
            detail(quote='Samir Aboud signe la lettre.', label='Signataire')])), source)
        self.assertEqual(([d['label'] for d in name['details']], rejected), (['Signataire'], 1))
        source = dict(SOURCE, text=TEXT + ' Contact : samir@exemple.org, matricule 20240312.')
        name, rejected = verify(ExtractedName(**person(variants=['samir@exemple.org', '20240312', 'Aboud'])), source)
        self.assertEqual(name['variants'], ['Aboud'])
        self.assertEqual(verify(ExtractedName(name='samir@exemple.org', kind='person'), source), (None, 1))

    def test_detail_identifier_ignores_the_document_name(self):
        other = verify(ExtractedName(**person()), dict(SOURCE, name='renomme.txt'))[0]
        self.assertEqual(self.check()[0]['details'][0]['detail_id'], other['details'][0]['detail_id'])

    def test_name_key_ignores_case_accents_and_separators_only(self):
        self.assertEqual(name_key('Saeed al-Halabi'), name_key('SAEED  AL HALABI'))
        self.assertEqual(name_key('Hélène O’Brien'), name_key("helene o'brien"))
        self.assertNotEqual(name_key('Mohammed'), name_key('Muhammad'))
        arabic = 'مريم سعيد الحلبي'
        self.assertEqual(name_key(arabic), arabic)
        self.assertEqual(name_key('مَريم سعيد الحلبي'), arabic)
        self.assertEqual(name_key(' - '), '')
        self.assertEqual(name_key('Cd. Madero, Tamps.'), name_key('CD MADERO TAMPS'))
        self.assertEqual(name_key('Cd. Madero'), name_key('CIUDAD MADERO'))

    def test_close_spellings(self):
        def near(first, second):
            return close(name_key(first), name_key(second))
        self.assertTrue(near('Valentina Soto Arce', 'Valetina Soto Arce'))
        self.assertTrue(near('Emanuel Salvador Hernández', 'Emanuel Salvadori Hemández'))
        self.assertTrue(near('Soto Arce Valentina', 'Valentina Soto Arce'))
        self.assertTrue(near('Atriz Lopez Navarro', 'Joana Beatriz Lopez Navarro'))
        self.assertTrue(near('Valentina Soto A.', 'Valentina Soto Arce'))
        # Un nom en moins, un prénom en -a ou -o, un numéro ou un nom court ne suffisent pas.
        self.assertFalse(near('Ruth Bazarte', 'Ruth Bazarte Dominguez'))
        self.assertFalse(near('Mario Soto Arce', 'Maria Soto Arce'))
        self.assertFalse(near('Agence 2 Tampico', 'Agence 3 Tampico'))
        self.assertFalse(near('Wendy', 'Windy'))
        self.assertFalse(near('Ruth Bazarte Dominguez', 'Ruth Bazarte Hernandez'))
        self.assertFalse(near('Samir Aboud', 'Samir Aboud'))


class AssembleTests(unittest.TestCase):
    def test_groups_by_spelling_and_only_suggests_merges(self):
        units = []
        for index, (text, payload) in enumerate(PAYLOADS.items()):
            source = dict(document_id=f'd{index}', name=f'p{index}.txt', start=0, end=len(text), text=text)
            units.append((f'u{index}', source, [verify(ExtractedName(**item), source)[0] for item in payload]))
        names, suggestions = assemble(units)
        by_name = {n['name']: n for n in names}
        self.assertEqual(set(by_name), {'Samir Aboud', 'Omar Aboud', 'Aboud', 'Checkpoint 7', 'Tal Sarrin', 'Sarrin'})
        samir = by_name['Samir Aboud']
        self.assertEqual(names[0], samir)
        self.assertEqual((samir['unit_count'], samir['document_count'], len(samir['details'])), (2, 2, 1))
        self.assertEqual(samir['name_id'], name_id('person', 'samir aboud'))
        # « Aboud » est revendiqué par deux personnes : jamais attribué d'office.
        self.assertEqual(samir['variants'], [dict(text='Aboud', count=1, ambiguous=True)])
        self.assertEqual({o['name']: o['count'] for o in samir['cooccurring']},
                         {'Checkpoint 7': 1, 'Omar Aboud': 1, 'Tal Sarrin': 1})
        found = {(frozenset(by_id(names, s['name_ids'])), s['reason']) for s in suggestions}
        self.assertEqual(found, {
            (frozenset({'Samir Aboud', 'Aboud'}), 'variant'),
            (frozenset({'Omar Aboud', 'Aboud'}), 'variant'),
            (frozenset({'Tal Sarrin', 'Sarrin'}), 'partial'),
        })

    def test_name_summary_lists_documents(self):
        from web.names import summary
        units = []
        for index, (text, payload) in enumerate(PAYLOADS.items()):
            source = dict(document_id=f'd{index}', name=f'p{index}.txt', start=0, end=len(text), text=text)
            units.append((f'u{index}', source, [verify(ExtractedName(**item), source)[0] for item in payload]))
        names, _ = assemble(units)
        samir = summary(next(n for n in names if n['name'] == 'Samir Aboud'))
        self.assertNotIn('documents', samir)
        self.assertEqual(sorted(samir['document_ids']), ['d0', 'd1'])

    def test_spellings_of_the_same_key_share_one_name(self):
        text = 'SAMIR ABOUD est cite. Samir Aboud est cite. Samir Aboud revient.'
        units = []
        for index, written in enumerate(['SAMIR ABOUD', 'Samir Aboud', 'Samir Aboud']):
            source = dict(document_id='d', name='p.txt', start=0, end=len(text), text=text)
            item = verify(ExtractedName(name=written, kind='person'), source)[0]
            units.append((f'u{index}', source, [item]))
        names, suggestions = assemble(units)
        self.assertEqual(len(names), 1)
        self.assertEqual(names[0]['name'], 'Samir Aboud')
        self.assertEqual(names[0]['variants'], [dict(text='SAMIR ABOUD', count=1, ambiguous=False)])
        self.assertEqual((names[0]['unit_count'], names[0]['document_count'], suggestions), (3, 1, []))


class CloseSpellingTests(unittest.TestCase):
    TEXT = ('Valentina Soto Arce depose. Valetina Soto Arce signe. Tito Brandon attend. '
            'Mateo Vidal, dit Tito Brandan, est absent.')

    def names(self, *units):
        collected = []
        for index, items in enumerate(units):
            source = dict(document_id='d', name='p.txt', start=0, end=len(self.TEXT), text=self.TEXT)
            collected.append((f'u{index}', source, [verify(ExtractedName(**item), source)[0] for item in items]))
        return assemble(collected)

    def test_close_spellings_share_a_group_led_by_the_most_cited_and_stay_distinct_names(self):
        full = dict(name='Valentina Soto Arce', kind='person')
        names, suggestions = self.names([full], [full], [dict(name='Valetina Soto Arce', kind='person')])
        by_name = {n['name']: n for n in names}
        self.assertEqual(len(names), 2)
        head = by_name['Valentina Soto Arce']['name_id']
        self.assertEqual({n['group'] for n in names}, {head})
        self.assertEqual(suggestions, [dict(name_ids=[head, by_name['Valetina Soto Arce']['name_id']],
                                            reason='close')])

    def test_variant_close_to_another_name_is_ambiguous(self):
        names, _ = self.names([dict(name='Mateo Vidal', kind='person', variants=['Tito Brandan']),
                               dict(name='Tito Brandon', kind='person')])
        mateo = next(n for n in names if n['name'] == 'Mateo Vidal')
        self.assertEqual(mateo['variants'], [dict(text='Tito Brandan', count=1, ambiguous=True)])
        self.assertEqual(mateo['group'], mateo['name_id'])

    def test_establishment_keeps_its_most_frequent_kind(self):
        hotel = lambda kind: dict(name='Valentina Soto Arce', kind=kind)  # noqa: E731
        names, _ = self.names([hotel('organization')], [hotel('place')], [hotel('place')])
        self.assertEqual([(n['kind'], n['unit_count']) for n in names], [('place', 3)])
        names, _ = self.names([hotel('person')], [hotel('place')])
        self.assertEqual(sorted(n['kind'] for n in names), ['person', 'place'])

    def test_near_identical_labels_are_kept_once_unless_a_number_differs(self):
        text = 'Ana Ruiz, perito de la fiscalia, 28 anos. Ana Ruiz, perito en la fiscalia, 29 anos. Ana Ruiz signe.'
        quotes = ['Ana Ruiz, perito de la fiscalia, 28 anos.', 'Ana Ruiz, perito en la fiscalia, 29 anos.', 'Ana Ruiz signe.']
        labels = [['Perito de la fiscalia', 'Edad de 28 anos'], ['Perito en la fiscalia', 'Edad de 29 anos'], []]
        units = []
        for index, quote in enumerate(quotes):
            source = dict(document_id='d', name='p.txt', start=0, end=len(text), text=text)
            item = dict(name='Ana Ruiz', kind='person',
                        details=[dict(category='identity', label=label, quote=quote) for label in labels[index]])
            units.append((f'u{index}', source, [verify(ExtractedName(**item), source)[0]]))
        names, _ = assemble(units)
        self.assertEqual(sorted(d['label'] for d in names[0]['details']),
                         ['Edad de 28 anos', 'Edad de 29 anos', 'Perito de la fiscalia'])

    def test_repeated_label_is_kept_once(self):
        text = 'Ana Ruiz, perito, signe. Plus loin : Ana Ruiz, perito, confirme.'
        units = []
        for index, quote in enumerate(['Ana Ruiz, perito, signe.', 'Plus loin : Ana Ruiz, perito, confirme.']):
            source = dict(document_id='d', name='p.txt', start=0, end=len(text), text=text)
            item = dict(name='Ana Ruiz', kind='person', details=[dict(category='role', label='Perito', quote=quote)])
            units.append((f'u{index}', source, [verify(ExtractedName(**item), source)[0]]))
        names, _ = assemble(units)
        self.assertEqual([d['quote'] for d in names[0]['details']], ['Ana Ruiz, perito, signe.'])


class OccurrenceTests(unittest.TestCase):
    def spans(self, text, *forms):
        return [text[a:b] for a, b in find_occurrences(text, [form_pattern(form) for form in forms])]

    def test_whole_words_whatever_the_case_and_separators(self):
        text = 'Alice a vu ALI. Saeed Al Halabi et Saeed al-Halabi, puis Saeed\nal Halabi; pas Halabiya.'
        self.assertEqual(self.spans(text, 'Ali'), ['ALI'])
        self.assertEqual(self.spans(text, 'Saeed al-Halabi'), ['Saeed Al Halabi', 'Saeed al-Halabi', 'Saeed\nal Halabi'])
        self.assertEqual(self.spans(text, 'Halabi'), ['Halabi'] * 3)

    def test_longest_form_wins_and_short_forms_are_ignored(self):
        text = 'Samir Aboud est venu. Aboud est reparti.'
        self.assertEqual(self.spans(text, 'Aboud', 'Samir Aboud'), ['Samir Aboud', 'Aboud'])
        self.assertIsNone(form_pattern('A.'))
        self.assertIsNone(form_pattern(' - '))

    def test_arabic_name_is_found_behind_a_proclitic(self):
        text = 'حضر سمير عبود وسمير عبود ثم بسمير عبود. بلال هنا.'
        self.assertEqual(self.spans(text, 'سمير عبود'), ['سمير عبود'] * 3)
        self.assertEqual(self.spans(text, 'بلال'), ['بلال'])

    def test_excerpt_is_an_exact_slice_cut_on_whitespace(self):
        text = ('mot ' * 60) + 'Samir Aboud' + (' mot' * 60)
        start = text.index('Samir')
        left, right = excerpt_bounds(text, start, start + 11)
        excerpt = text[left:right]
        self.assertIn('Samir Aboud', excerpt)
        self.assertTrue(excerpt.startswith('mot') and excerpt.endswith('mot'))
        self.assertLessEqual(len(excerpt), 11 + 2 * 160)
        self.assertEqual(excerpt_bounds('Samir Aboud', 0, 11), (0, 11))


def by_id(names, identifiers):
    return [n['name'] for n in names if n['name_id'] in identifiers]


class NamesTests(unittest.TestCase):
    setUp = test_web.WebTests.setUp
    tearDown = test_web.WebTests.tearDown

    def settle(self):
        self.service.executor.submit(lambda: None).result(timeout=5)
        self.service.general.executor.submit(lambda: None).result(timeout=5)

    def import_text(self, model, text=TEXT, name='piece.txt'):
        with patch.object(self.service.names, 'client', return_value=model):
            response = self.client.post('/api/dossiers/A/imports', files={'file': (name, text.encode(), 'text/plain')})
            job = response.json()['job']['job_id']
            for _ in range(200):
                if self.service.jobs.get(job)['status'] in {'done', 'error'}:
                    break
                time.sleep(.01)
            self.settle()
        self.assertEqual(self.service.jobs.get(job)['status'], 'done')
        return self.service.jobs.get(job)['document_id']

    def post(self, model, dossier='A'):
        with patch.object(self.service.names, 'client', return_value=model):
            response = self.client.post(f'/api/dossiers/{dossier}/names')
            self.assertEqual(response.status_code, 200)
            self.settle()
        return self.client.get(f'/api/dossiers/{dossier}/names').json()

    def test_full_cycle_groups_across_documents_and_does_not_recall_the_model(self):
        model = FakeModel()
        self.import_text(model)
        self.import_text(model, BROTHER, 'frere.txt')
        data = self.client.get('/api/dossiers/A/names').json()
        self.assertEqual(data['status'], 'ready')
        self.assertEqual(data['coverage'], dict(units=2, errors=0, rejected=0))
        self.assertEqual((data['included'], data['excluded'], data['progress']), (2, [], None))
        first = data['names'][0]
        self.assertEqual((first['name'], first['kind'], first['document_count'], first['detail_count']),
                         ('Samir Aboud', 'person', 2, 1))
        self.assertNotIn('details', first)
        self.assertNotIn('key', first)
        self.assertEqual({n['name'] for n in data['names']}, {'Samir Aboud', 'Omar Aboud', 'Checkpoint 7', 'Tal Sarrin'})
        calls = model.calls
        self.assertEqual(self.post(model)['status'], 'ready')
        self.assertEqual(model.calls, calls)
        # Une racine absente est reconstruite à partir du cache d'unités, sans nouvel appel.
        self.service.general.scoped('A').clear()
        self.assertEqual(self.client.get('/api/dossiers/A/names').json()['status'], 'missing')

    def test_get_never_calls_the_model(self):
        model = FakeModel()
        self.import_text(model)
        calls = model.calls
        self.client.get('/api/dossiers/A/names')
        self.assertEqual(model.calls, calls)

    def test_rejected_names_and_details_are_counted(self):
        model = FakeModel({'names': [person(details=[detail(), detail(quote='Phrase inventee sur Samir Aboud.')]),
                                     place('Lyon')]})
        self.import_text(model)
        data = self.client.get('/api/dossiers/A/names').json()
        self.assertEqual([n['name'] for n in data['names']], ['Samir Aboud'])
        self.assertEqual(data['coverage']['rejected'], 2)

    def test_failed_unit_is_retried_alone(self):
        model = FakeModel('pas du json')
        self.import_text(model)
        data = self.client.get('/api/dossiers/A/names').json()
        self.assertEqual((data['status'], data['coverage']['errors'], data['names']), ('ready', 1, []))
        calls = model.calls
        model.payload = None
        data = self.post(model)
        self.assertEqual(model.calls, calls + 1)
        self.assertEqual((data['coverage']['errors'], len(data['names'])), (0, 2))
        self.assertEqual(self.post(model)['status'], 'ready')
        self.assertEqual(model.calls, calls + 1)

    def test_unreachable_qwen_ends_in_error_without_root(self):
        model = FakeModel()
        model.error = GenerationError('timeout', 'Délai dépassé.')
        self.import_text(model)
        data = self.post(model)
        self.assertEqual((data['status'], data['error']), ('error', 'qwen_unreachable'))
        self.assertIsNone(data['coverage'])
        self.assertEqual(data['names'], [])

    def test_move_invalidates_and_keeps_identifiers(self):
        model = FakeModel()
        document = self.import_text(model)
        before = [n['name_id'] for n in self.client.get('/api/dossiers/A/names').json()['names']]
        self.assertEqual(len(before), 2)
        self.client.post(f'/api/dossiers/A/documents/{document}/move', json={'destination': 'B'})
        self.assertEqual(self.client.get('/api/dossiers/A/names').json()['status'], 'missing')
        data = self.post(model, 'B')
        self.assertEqual(data['status'], 'ready')
        self.assertEqual([n['name_id'] for n in data['names']], before)

    def test_dossier_without_document_is_missing_without_model_call(self):
        model = FakeModel()
        with patch.object(self.service.names, 'client', return_value=model):
            data = self.client.post('/api/dossiers/A/names').json()
        self.assertEqual((data['status'], data['included'], data['names']), ('missing', 0, []))
        self.assertEqual(model.calls, 0)


    # --- Occurrences, profils et jointure avec le carnet ---

    def entity(self, name, kind='person', **values):
        response = self.client.post('/api/dossiers/A/workspace/entities', json=dict(kind=kind, name=name, **values))
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def test_occurrences_are_exact_pinnable_and_need_no_model(self):
        model = FakeModel()
        first = self.import_text(model)
        self.import_text(model, BROTHER, 'frere.txt')
        calls = model.calls
        with patch.object(self.service.names, 'client', side_effect=AssertionError('modèle appelé')):
            data = self.client.post('/api/dossiers/A/names/occurrences',
                                    json={'forms': ['Samir Aboud', 'Aboud', 'samir  aboud', 'A.']}).json()
        self.assertEqual(model.calls, calls)
        self.assertEqual((data['total'], [(d['name'], d['count']) for d in data['documents']]),
                         (5, [('frere.txt', 3), ('piece.txt', 2)]))
        document = next(d for d in data['documents'] if d['document_id'] == first)
        excerpt = document['excerpts'][0]
        self.assertEqual(excerpt['text'], TEXT[excerpt['start']:excerpt['end']])
        self.assertEqual(TEXT[excerpt['match_start']:excerpt['match_end']], 'Samir Aboud')
        # Les occurrences voisines sont signalées dans le même extrait, sans extrait redondant.
        self.assertEqual([TEXT[a:b] for a, b in excerpt['matches']], ['Samir Aboud', 'Aboud'])
        self.assertEqual((document['count'], document['shown'], len(document['excerpts'])), (2, 2, 1))
        self.assertEqual((excerpt['page'], excerpt['has_original_pdf'], excerpt['content_kind']), (None, False, None))
        pinned = self.client.post('/api/dossiers/A/workspace/items', json=dict(
            document_id=first, document_name='piece.txt', origin='profile',
            text=excerpt['text'], start=excerpt['start'], end=excerpt['end']))
        self.assertEqual((pinned.status_code, pinned.json()['start']), (201, excerpt['start']))
        self.assertEqual(self.client.post('/api/dossiers/A/names/occurrences', json={'forms': ['A.']}).json(),
                         dict(total=0, documents=[]))
        self.assertEqual(self.client.post('/api/dossiers/A/names/occurrences', json={'forms': []}).status_code, 422)

    def test_occurrences_cover_image_descriptions_with_their_page(self):
        description = 'Photo de Samir Aboud devant le hangar.'
        artifact = dict(text='Rien ici.', pages=[], image_descriptions=description, passages=[
            dict(content_kind='image_description', start=0, end=len(description), page_start=3)])
        (self.service.artifact_path / 'img.json').write_text(json.dumps(artifact), encoding='utf-8')
        snapshot = dict(legacy_revision='r', documents=[dict(id='img', title='scan.pdf')])
        with patch.object(self.service.general, 'snapshot', return_value=snapshot):
            data = self.service.names.occurrences('A', ['Samir Aboud'])
        excerpt = data['documents'][0]['excerpts'][0]
        self.assertEqual((data['total'], excerpt['content_kind'], excerpt['page'], excerpt['text']),
                         (1, 'image_description', 3, description))

    def test_listing_joins_notebook_entities_by_validated_spellings_only(self):
        model = FakeModel()
        self.import_text(model)
        self.import_text(model, BROTHER, 'frere.txt')

        def listed():
            return {n['name']: n for n in self.client.get('/api/dossiers/A/names').json()['names']}

        self.assertEqual({n['entity_id'] for n in listed().values()}, {None})
        samir = self.entity('SAMIR  ABOUD')
        place = self.entity('Lieu de contrôle', 'other', aliases=['checkpoint 7'])
        self.entity('Tal Sarrin', 'organization')
        names = listed()
        self.assertEqual(names['Samir Aboud']['entity_id'], samir['entity_id'])
        self.assertEqual(names['Checkpoint 7']['entity_id'], place['entity_id'])
        # Même écriture, autre type : pas de rattachement. La variante proposée « Aboud » ne rattache rien.
        self.assertIsNone(names['Tal Sarrin']['entity_id'])
        self.assertIsNone(names['Omar Aboud']['entity_id'])
        self.assertFalse(names['Omar Aboud']['ignored'])
        self.client.post('/api/dossiers/A/workspace/ignored-names', json=dict(
            name_id=names['Omar Aboud']['name_id'], kind='person', name='Omar Aboud'))
        self.assertTrue(listed()['Omar Aboud']['ignored'])

    def test_name_profile_carries_quotes_neighbours_suggestions_and_dated_mentions(self):
        model = FakeModel()
        self.import_text(model)
        self.import_text(model, BROTHER, 'frere.txt')
        self.import_text(model, SIGHTING, 'vu.txt')
        names = {n['name']: n for n in self.client.get('/api/dossiers/A/names').json()['names']}
        snapshot = self.service.general.snapshot('A')
        self.service.general.scoped('A').put('chronology:' + self.service.chronology.revision(snapshot), dict(
            mentions=[dict(mention_id='m1', persons=['samir aboud'], places=[]),
                      dict(mention_id='m2', persons=['Omar Aboud'], places=['Tal Sarrin'])],
            coverage=dict(units=3, errors=0, rejected=0), generated_at='t'))
        profile = self.client.get('/api/dossiers/A/names/' + names['Samir Aboud']['name_id']).json()
        self.assertEqual((profile['name'], profile['kind'], profile['entity_id'], profile['ignored']),
                         ('Samir Aboud', 'person', None, False))
        self.assertNotIn('key', profile)
        detail = profile['details'][0]
        self.assertEqual((detail['quote'], detail['start'], detail['page'], detail['has_original_pdf'], detail['category']),
                         (QUOTE, 0, None, False, 'identity'))
        self.assertNotIn('page_hint', detail)
        self.assertEqual([(d['name'], d['units']) for d in profile['documents']], [('frere.txt', 1), ('piece.txt', 1)])
        self.assertEqual({o['name'] for o in profile['cooccurring']}, {'Checkpoint 7', 'Omar Aboud', 'Tal Sarrin'})
        self.assertEqual([(s['name'], s['reason'], s['entity_id']) for s in profile['suggestions']],
                         [('Aboud', 'variant', None)])
        self.assertEqual([m['mention_id'] for m in profile['chronology']], ['m1'])
        self.assertEqual(self.client.get('/api/dossiers/A/names/' + 'x' * 32).status_code, 404)

    def test_entity_profile_follows_the_spellings_the_investigator_validated(self):
        model = FakeModel()
        self.import_text(model)
        self.import_text(model, BROTHER, 'frere.txt')
        self.import_text(model, SIGHTING, 'vu.txt')
        entity = self.entity('Samir Aboud')
        url = f"/api/dossiers/A/workspace/entities/{entity['entity_id']}"
        data = self.client.get(url + '/profile').json()
        self.assertEqual((data['entity']['entity_id'], data['forms']), (entity['entity_id'], ['Samir Aboud']))
        automatic = data['automatic']
        self.assertEqual((automatic['status'], [n['name'] for n in automatic['names']]), ('ready', ['Samir Aboud']))
        self.assertEqual(len(automatic['details']), 1)
        self.assertEqual([s['name'] for s in automatic['suggestions']], ['Aboud'])
        # Une variante ajoutée par l'enquêteur réunit aussitôt les deux relevés.
        self.client.patch(url, json={'aliases': ['Aboud']})
        automatic = self.client.get(url + '/profile').json()['automatic']
        self.assertEqual({n['name'] for n in automatic['names']}, {'Samir Aboud', 'Aboud'})
        self.assertEqual({d['name'] for d in automatic['documents']}, {'piece.txt', 'frere.txt', 'vu.txt'})
        self.assertNotIn('Aboud', {o['name'] for o in automatic['cooccurring']})
        self.assertEqual([s['name'] for s in automatic['suggestions']], ['Omar Aboud'])
        self.assertEqual(self.client.get('/api/dossiers/A/workspace/entities/inconnu/profile').status_code, 404)
        self.assertEqual(self.client.get('/api/dossiers/B/workspace/entities/' + entity['entity_id'] + '/profile').status_code, 404)

    def test_entity_profile_without_a_ready_index_stays_readable(self):
        entity = self.entity('Lina')
        url = f"/api/dossiers/A/workspace/entities/{entity['entity_id']}/profile"
        automatic = self.client.get(url).json()['automatic']
        self.assertEqual((automatic['status'], automatic['names'], automatic['details']), ('missing', [], []))
        self.client.patch('/api/dossiers/A', json={'archived': True})
        self.assertEqual(self.client.get(url).json()['automatic']['status'], 'unavailable')


if __name__ == '__main__':
    unittest.main()
