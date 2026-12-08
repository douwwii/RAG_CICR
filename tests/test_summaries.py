"""Contrats des synthèses avec génération simulée, sans appel distant."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from summaries import SummaryStore, answer_question, build_node, build_themes, generate


class Model:
    def __init__(self):
        self.calls = 0

    def generate(self, prompt, text, schema):
        self.calls += 1
        payload = json.loads(text)
        if 'extraits' in payload:
            # Question générale : citer le premier extrait, sinon la première référence de synthèse.
            ids = [e['id'] for e in payload['extraits']] or [r for s in payload['synthese'] for r in s['sources']]
            return SimpleNamespace(content=json.dumps(dict(
                claims=[dict(text='Réponse attribuée à une pièce.', source_ids=ids[:1])], limits='Extraits partiels.')))
        items = payload['items']
        result = dict(claims=[dict(text='Déclaration attribuée à une pièce.',
                                   source_ids=items[0]['source_ids'][:1])], limits='Synthèse partielle.')
        if 'themes' in schema['properties']:
            refs = list(dict.fromkeys(ref for item in items for ref in item['source_ids']))
            result['claims'][0]['source_ids'] = refs[:4]
            result = dict(themes=[dict(result, title='Diligences documentées')])
        return SimpleNamespace(content=json.dumps(result))


class SummaryTests(unittest.TestCase):
    def test_hierarchy_checkpoint_and_changed_source(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SummaryStore(Path(directory) / 'summary.sqlite')
            model = Model()
            items = [dict(text='x'*4000, source_ids=[str(i)]) for i in range(40)]
            root = build_node(store, model, items, 'fr', 'model-v1', 'document', 'Pièce')
            self.assertTrue(root['children'])
            calls = model.calls
            self.assertEqual(root, build_node(store, model, items, 'fr', 'model-v1', 'document', 'Pièce'))
            self.assertEqual(model.calls, calls)
            items[0]['text'] = 'autre source'
            changed = build_node(store, model, items, 'fr', 'model-v1', 'document', 'Pièce')
            self.assertNotEqual(root['key'], changed['key'])
            self.assertGreater(model.calls, calls)

    def test_unknown_reference_rejected(self):
        class Invented(Model):
            def generate(self, *args):
                return SimpleNamespace(content=json.dumps(dict(claims=[dict(text='Affirmation', source_ids=['invented'])], limits='')))
        with self.assertRaisesRegex(ValueError, 'inconnue'):
            generate(Invented(), [dict(text='Source', source_ids=['known'])], 'fr')

    def test_oversized_context_rejected(self):
        with self.assertRaisesRegex(ValueError, 'volumineux'):
            generate(Model(), [dict(text='x'*25000, source_ids=['known'])], 'fr')

    def test_question_answer_maps_short_aliases_to_snapshot_references(self):
        seen = {}

        class Reader(Model):
            def generate(self, prompt, text, schema):
                seen.update(prompt=prompt, payload=json.loads(text), schema=schema)
                return SimpleNamespace(content=json.dumps(dict(claims=[
                    dict(text='Selon le témoin, la cellule était surpeuplée.', source_ids=['E2', 'S1']),
                    dict(text='Affirmation sans appui.', source_ids=['E9']),
                ], limits='Les extraits consultés ne mentionnent pas la date.')))

        extracts = [dict(ref='ref-a', name='rapport-01.pdf', page=1, title='Audience', text='Premier extrait.'),
                    dict(ref='ref-b', name='rapport-22.pdf', page=3, title='Témoin P24', text='Second extrait.')]
        synthesis = [dict(text='Synthèse du dossier.', source_ids=['window-1'])]
        result = answer_question(Reader(), 'Que disent les témoins ?', extracts, synthesis, 'fr')
        self.assertEqual(result['claims'], [dict(text='Selon le témoin, la cellule était surpeuplée.',
                                                 source_ids=['ref-b', 'window-1'])])
        self.assertEqual(result['rejected'], 1)
        self.assertEqual([e['id'] for e in seen['payload']['extraits']], ['E1', 'E2'])
        self.assertEqual(seen['payload']['extraits'][1]['texte'], 'Second extrait.')
        self.assertEqual(seen['payload']['synthese'][0]['sources'], ['S1'])
        enum = seen['schema']['$defs']['AnswerClaim']['properties']['source_ids']['items']['enum']
        self.assertEqual(enum, ['E1', 'E2', 'S1'])
        # Le prompt des questions interdit de conclure à une absence dans le dossier.
        self.assertIn('N\'écris jamais qu\'une information est absente', seen['prompt'])
        self.assertNotIn('Maximum 3 propositions', seen['prompt'])

    def test_theme_can_cite_multiple_pieces_with_original_references(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SummaryStore(Path(directory) / 'summary.sqlite')
            items = [dict(text='Compte rendu de la demande', source_ids=['original-a']),
                     dict(text='Réponse à la demande', source_ids=['original-b'])]
            themes = build_themes(store, Model(), items, 'fr', 'model-v1')
            self.assertEqual(themes[0]['claims'][0]['source_ids'], ['original-a', 'original-b'])
