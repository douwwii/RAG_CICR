"""Espace de travail de l’enquêteur : stockage, API, déplacement/suppression et export."""
import sqlite3
import unittest

from fastapi.testclient import TestClient

import test_web
from web.app import create_app
from web.service import WebService
from web.workspace import WorkspaceStore, export_markdown

TEXT = 'Lina a ete vue pres du hangar. Un second temoin confirme. Lina est repartie.'
QUOTE = 'Un second temoin confirme.'


class WorkspaceTests(unittest.TestCase):
    setUp = test_web.WebTests.setUp
    tearDown = test_web.WebTests.tearDown
    wait = test_web.WebTests.wait

    def import_text(self, dossier='A', text=TEXT, name='piece.txt'):
        response = self.client.post(f'/api/dossiers/{dossier}/imports', files={'file': (name, text.encode(), 'text/plain')})
        self.assertEqual(response.status_code, 202, response.text)
        job = self.wait(response.json()['job'])
        self.assertEqual(job['status'], 'done')
        return job['document_id']

    def pin(self, document, text=QUOTE, dossier='A', **extra):
        body = dict(document_id=document, document_name='piece.txt', text=text, origin='search', **extra)
        return self.client.post(f'/api/dossiers/{dossier}/workspace/items', json=body)

    def url(self, path='', dossier='A'):
        return f'/api/dossiers/{dossier}/workspace{path}'

    def state(self, dossier='A'):
        return self.client.get(self.url(dossier=dossier)).json()

    # --- Lot 1 ---

    def test_pin_exact_excerpt_computes_positions(self):
        document = self.import_text()
        response = self.pin(document)
        self.assertEqual(response.status_code, 201, response.text)
        item = response.json()
        self.assertEqual((item['start'], item['end']), (TEXT.index(QUOTE), TEXT.index(QUOTE) + len(QUOTE)))
        self.assertEqual(item['source_state'], 'present')
        self.assertEqual(item['status'], 'to_check')
        self.assertEqual(self.state()['items'], [item])
        # Un extrait qui apparaît plusieurs fois est conservé sans position.
        repeated = self.pin(document, 'Lina')
        self.assertEqual(repeated.status_code, 201)
        self.assertIsNone(repeated.json()['start'])

    def test_pin_rejects_unverified_excerpts(self):
        document = self.import_text()
        self.assertEqual(self.pin(document, 'Phrase inventée.').status_code, 422)
        self.assertEqual(self.pin(document, QUOTE, start=0, end=len(QUOTE)).status_code, 422)
        self.assertEqual(self.pin(document, QUOTE, dossier='B').status_code, 404)
        good = self.pin(document, QUOTE, start=TEXT.index(QUOTE), end=TEXT.index(QUOTE) + len(QUOTE))
        self.assertEqual(good.status_code, 201)
        self.assertEqual(self.state()['items'][0]['text'], QUOTE)

    def test_pin_twice_returns_existing_item(self):
        document = self.import_text()
        first = self.pin(document)
        second = self.pin(document)
        self.assertEqual((first.status_code, second.status_code), (201, 200))
        self.assertEqual(first.json()['item_id'], second.json()['item_id'])
        self.assertEqual(len(self.state()['items']), 1)

    def test_item_status_and_comment(self):
        item = self.pin(self.import_text()).json()
        patched = self.client.patch(self.url('/items/' + item['item_id']), json={'status': 'confirmed', 'comment': 'Vu.'})
        self.assertEqual(patched.status_code, 200)
        self.assertEqual((patched.json()['status'], patched.json()['comment']), ('confirmed', 'Vu.'))
        self.assertEqual(self.client.patch(self.url('/items/' + item['item_id']), json={'status': 'inconnu'}).status_code, 422)
        self.assertEqual(self.client.patch(self.url('/items/absent'), json={'comment': 'x'}).status_code, 404)

    def test_note_links_follow_item_deletion(self):
        document = self.import_text()
        one, two = self.pin(document).json(), self.pin(document, 'Lina a ete vue pres du hangar.').json()
        note = self.client.post(self.url('/notes'), json={'title': 'Hangar', 'body': '<b>brut</b>',
                                                          'item_ids': [one['item_id'], two['item_id']]})
        self.assertEqual(note.status_code, 201, note.text)
        self.assertEqual(note.json()['item_ids'], [one['item_id'], two['item_id']])
        self.assertEqual(note.json()['body'], '<b>brut</b>')
        self.assertEqual(self.client.delete(self.url('/items/' + one['item_id'])).json(), {'ok': True})
        notes = self.state()['notes']
        self.assertEqual([n['item_ids'] for n in notes], [[two['item_id']]])
        updated = self.client.patch(self.url('/notes/' + notes[0]['note_id']), json={'title': 'Autre', 'item_ids': []})
        self.assertEqual((updated.json()['title'], updated.json()['item_ids']), ('Autre', []))
        self.assertEqual(self.client.delete(self.url('/notes/' + notes[0]['note_id'])).status_code, 200)
        self.assertEqual(self.state()['notes'], [])

    def test_note_cannot_link_item_of_another_dossier(self):
        other = self.pin(self.import_text('B'), dossier='B').json()
        response = self.client.post(self.url('/notes'), json={'title': 'Piège', 'item_ids': [other['item_id']]})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.state()['notes'], [])

    def test_move_marks_item_moved_and_restores(self):
        document = self.import_text()
        item = self.pin(document).json()
        self.client.patch(self.url('/items/' + item['item_id']), json={'comment': 'À garder'})
        self.assertEqual(self.client.post(f'/api/dossiers/A/documents/{document}/move', json={'destination': 'B'}).status_code, 200)
        moved = self.state()['items'][0]
        self.assertEqual((moved['source_state'], moved['text'], moved['comment']), ('moved', QUOTE, 'À garder'))
        self.assertEqual(self.state('B')['items'], [])
        self.client.post(f'/api/dossiers/B/documents/{document}/move', json={'destination': 'A'})
        self.assertEqual(self.state()['items'][0]['source_state'], 'present')

    def test_delete_document_marks_item_deleted(self):
        document = self.import_text()
        item = self.pin(document).json()
        self.assertEqual(self.client.delete(f'/api/dossiers/A/documents/{document}?confirmed=true').status_code, 200)
        kept = self.state()['items']
        self.assertEqual([(i['item_id'], i['source_state'], i['text']) for i in kept], [(item['item_id'], 'deleted', QUOTE)])

    def test_delete_dossier_removes_every_row(self):
        document = self.import_text()
        item = self.pin(document).json()
        entity = self.client.post(self.url('/entities'), json={'kind': 'person', 'name': 'Lina'}).json()
        other = self.client.post(self.url('/entities'), json={'kind': 'person', 'name': 'Marc'}).json()
        self.client.post(self.url('/relations'), json={'source_entity': entity['entity_id'], 'target_entity': other['entity_id'],
                                                       'label': 'connaît', 'item_ids': [item['item_id']]})
        self.client.post(self.url('/notes'), json={'title': 'N', 'item_ids': [item['item_id']]})
        self.assertEqual(self.client.delete('/api/dossiers/A?confirmed=true').status_code, 200)
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        with sqlite3.connect(self.service.workspace.path) as db:
            for table in ('items', 'notes', 'entities', 'relations', 'events'):
                self.assertEqual(db.execute(f'SELECT COUNT(*) FROM {table} WHERE dossier_id = ?', ('A',)).fetchone()[0], 0, table)
            for table in ('note_items', 'aliases', 'relation_items'):
                self.assertEqual(db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], 0, table)

    def test_archived_dossier_is_read_only(self):
        document = self.import_text()
        self.client.patch('/api/dossiers/A', json={'archived': True})
        self.assertEqual(self.client.get(self.url()).status_code, 200)
        self.assertEqual(self.pin(document).status_code, 400)
        self.assertEqual(self.client.post(self.url('/notes'), json={'title': 'N'}).status_code, 400)

    def test_data_survives_reopening_and_unknown_version_is_refused(self):
        item = self.pin(self.import_text()).json()
        self.client_context.__exit__(None, None, None)
        self.service = WebService(catalog_path=self.catalog, data_path=self.root / 'files', embedder=self.encoder,
                                  llm=self.service.llm, qdrant=test_web.QdrantClient(':memory:'))
        self.client_context = TestClient(create_app(lambda: self.service))
        self.client = self.client_context.__enter__()
        self.assertEqual([i['item_id'] for i in self.state()['items']], [item['item_id']])
        path = self.root / 'futur.sqlite'
        with sqlite3.connect(path) as db:
            db.execute('PRAGMA user_version = 99')
        with self.assertRaises(ValueError):
            WorkspaceStore(path)
        with sqlite3.connect(path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM sqlite_master').fetchone()[0], 0)

    def test_technical_workspace_is_hidden(self):
        self.assertEqual(self.client.get(self.url(dossier='__ocr_workspace__')).status_code, 404)
        self.assertEqual(self.client.post(self.url('/notes', '__ocr_workspace__'), json={'title': 'N'}).status_code, 404)

    # --- Lot 2 ---

    def test_entities_aliases_and_duplicates(self):
        created = self.client.post(self.url('/entities'), json={'kind': 'person', 'name': ' Lina Durand ', 'description': 'Témoin',
                                                                'aliases': ['Mme Durand', 'Lina Durand', ' L. Durand ', 'Mme Durand']})
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual(created.json()['name'], 'Lina Durand')
        self.assertEqual(created.json()['aliases'], ['Mme Durand', 'L. Durand'])
        self.assertEqual(self.client.post(self.url('/entities'), json={'kind': 'person', 'name': 'Lina Durand'}).status_code, 409)
        self.assertEqual(self.client.post(self.url('/entities'), json={'kind': 'place', 'name': 'Lina Durand'}).status_code, 201)
        self.assertEqual(self.client.post(self.url('/entities'), json={'kind': 'person', 'name': '  '}).status_code, 422)

    def test_patch_aliases_replaces_the_list(self):
        entity = self.client.post(self.url('/entities'), json={'kind': 'person', 'name': 'Lina', 'aliases': ['L.', 'Mme L.']}).json()
        patched = self.client.patch(self.url('/entities/' + entity['entity_id']), json={'aliases': ['Lili']})
        self.assertEqual(patched.json()['aliases'], ['Lili'])
        self.assertEqual(self.state()['entities'][0]['aliases'], ['Lili'])

    def test_relation_rules(self):
        item = self.pin(self.import_text()).json()
        lina = self.client.post(self.url('/entities'), json={'kind': 'person', 'name': 'Lina'}).json()
        marc = self.client.post(self.url('/entities'), json={'kind': 'person', 'name': 'Marc'}).json()
        foreign = self.client.post(self.url('/entities', 'B'), json={'kind': 'person', 'name': 'Zoé'}).json()
        body = dict(source_entity=lina['entity_id'], target_entity=marc['entity_id'], label='frère de', item_ids=[item['item_id']])
        created = self.client.post(self.url('/relations'), json=body)
        self.assertEqual(created.status_code, 201, created.text)
        self.assertEqual((created.json()['item_ids'], created.json()['status']), ([item['item_id']], 'to_check'))
        self.assertEqual(self.client.post(self.url('/relations'), json=dict(body, target_entity=lina['entity_id'])).status_code, 422)
        self.assertEqual(self.client.post(self.url('/relations'), json=dict(body, target_entity=foreign['entity_id'])).status_code, 422)
        patched = self.client.patch(self.url('/relations/' + created.json()['relation_id']),
                                    json={'status': 'confirmed', 'label': 'cousin de', 'item_ids': []})
        self.assertEqual((patched.json()['status'], patched.json()['label'], patched.json()['item_ids']), ('confirmed', 'cousin de', []))

    def test_deleting_entity_removes_its_relations(self):
        lina = self.client.post(self.url('/entities'), json={'kind': 'person', 'name': 'Lina'}).json()
        marc = self.client.post(self.url('/entities'), json={'kind': 'person', 'name': 'Marc'}).json()
        self.client.post(self.url('/relations'), json=dict(source_entity=lina['entity_id'], target_entity=marc['entity_id'], label='voisin de'))
        self.assertEqual(len(self.state()['relations']), 1)
        self.assertEqual(self.client.delete(self.url('/entities/' + lina['entity_id'])).status_code, 200)
        state = self.state()
        self.assertEqual((state['relations'], [e['name'] for e in state['entities']], state['events']), ([], ['Marc'], []))

    # --- Lot 4 ---

    def test_export_markdown_content_and_escaping(self):
        item = dict(item_id='i1', text='Ligne *un*\n# titre', document_name='rapport_1.pdf', page=3, status='confirmed',
                    source_state='present', comment='')
        gone = dict(item, item_id='i2', text='Disparu', source_state='deleted', page=None, status='to_check')
        data = dict(items=[item, gone],
                    notes=[dict(note_id='n1', title='# [x]', body='> citation\nsuite', item_ids=['i1'])],
                    entities=[dict(entity_id='e1', kind='person', name='Lina', description='Témoin', aliases=['L.']),
                              dict(entity_id='e2', kind='place', name='Hangar', description='', aliases=[])],
                    relations=[dict(relation_id='r1', source_entity='e1', target_entity='e2', label='vue à', status='to_check',
                                    comment='', item_ids=['i2'])],
                    events=[])
        markdown = export_markdown('Dossier # [x]', data, exported_at='2026-01-02')
        self.assertIn('Dossier # \\[x\\]', markdown)
        self.assertIn('### \\# \\[x\\]', markdown)
        self.assertIn('\\> citation', markdown)
        self.assertIn('> Ligne \\*un\\*\n> \\# titre', markdown)
        self.assertIn('— rapport\\_1.pdf, p. 3 · Statut : Confirmé', markdown)
        self.assertIn('Pièce supprimée du dossier', markdown)
        self.assertIn('Passages : [1]', markdown)
        self.assertIn('(À vérifier) [2]', markdown)
        self.assertIn('Exporté le 2026-01-02', markdown)
        self.assertNotIn('## Événements', markdown)
        self.assertLess(markdown.index('## Protagonistes'), markdown.index('## Relations'))
        self.assertLess(markdown.index('## Notes'), markdown.index('## Passages épinglés'))

    def test_export_route(self):
        document = self.import_text()
        self.pin(document)
        response = self.client.get(self.url('/export'))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.headers['content-type'].startswith('text/markdown'))
        self.assertEqual(response.headers['content-disposition'], 'attachment; filename="carnet-A.md"')
        self.assertIn('> ' + QUOTE, response.text)
        self.assertIn('Dossier A', response.text)
        self.assertEqual(self.client.get(self.url('/export', '__ocr_workspace__')).status_code, 404)


if __name__ == '__main__':
    unittest.main()
