"""Contrats des synthèses avec génération simulée, sans appel distant."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from summaries import SummaryStore, build_node, build_themes, generate


class Model:
    def __init__(self):
        self.calls = 0

    def generate(self, prompt, text, schema):
        self.calls += 1
        items = json.loads(text)['items']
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

    def test_theme_can_cite_multiple_pieces_with_original_references(self):
        with tempfile.TemporaryDirectory() as directory:
            store = SummaryStore(Path(directory) / 'summary.sqlite')
            items = [dict(text='Compte rendu de la demande', source_ids=['original-a']),
                     dict(text='Réponse à la demande', source_ids=['original-b'])]
            themes = build_themes(store, Model(), items, 'fr', 'model-v1')
            self.assertEqual(themes[0]['claims'][0]['source_ids'], ['original-a', 'original-b'])
