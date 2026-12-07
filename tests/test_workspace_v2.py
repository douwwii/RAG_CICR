"""Carnet v2 : migration, origines, sélection aux blancs près, journal, événements, rapport,
sauvegarde, état des services et recherche rapide."""
import json
import sqlite3
import unittest
from unittest import mock

import test_web
import test_workspace
from web import app as web_app
from web.workspace import ITEMS_TABLE, WorkspaceStore, export_html

TEXT = test_workspace.TEXT
QUOTE = test_workspace.QUOTE

V1_SCHEMA = (ITEMS_TABLE.format(name='items').replace(",'reader','summary','profile'", '') + ';\n'
             "CREATE UNIQUE INDEX items_unique ON items (dossier_id, document_id, text, COALESCE(mention_id, ''));\n"
             'CREATE TABLE notes (note_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL, title TEXT NOT NULL,'
             " body TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);\n"
             'CREATE TABLE note_items (note_id TEXT NOT NULL REFERENCES notes ON DELETE CASCADE,'
             ' item_id TEXT NOT NULL REFERENCES items ON DELETE CASCADE, PRIMARY KEY (note_id, item_id));\n'
             'CREATE TABLE entities (entity_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL, kind TEXT NOT NULL,'
             " name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,"
             ' updated_at TEXT NOT NULL, UNIQUE (dossier_id, kind, name));\n'
             'CREATE TABLE aliases (entity_id TEXT NOT NULL REFERENCES entities ON DELETE CASCADE,'
             ' alias TEXT NOT NULL, PRIMARY KEY (entity_id, alias));\n'
             'CREATE TABLE relations (relation_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL,'
             ' source_entity TEXT NOT NULL REFERENCES entities ON DELETE CASCADE,'
             ' target_entity TEXT NOT NULL REFERENCES entities ON DELETE CASCADE, label TEXT NOT NULL,'
             " status TEXT NOT NULL DEFAULT 'to_check', comment TEXT NOT NULL DEFAULT '',"
             ' created_at TEXT NOT NULL, updated_at TEXT NOT NULL);\n'
             'CREATE TABLE relation_items (relation_id TEXT NOT NULL REFERENCES relations ON DELETE CASCADE,'
             ' item_id TEXT NOT NULL REFERENCES items ON DELETE CASCADE, PRIMARY KEY (relation_id, item_id));\n'
             'CREATE TABLE events (event_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL, title TEXT NOT NULL,'
             " date_start TEXT, date_end TEXT, comment TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'to_check',"
             ' created_at TEXT NOT NULL, updated_at TEXT NOT NULL);\n'
             'CREATE TABLE event_entities (event_id TEXT NOT NULL REFERENCES events ON DELETE CASCADE,'
             ' entity_id TEXT NOT NULL REFERENCES entities ON DELETE CASCADE, PRIMARY KEY (event_id, entity_id));\n'
             'CREATE TABLE event_items (event_id TEXT NOT NULL REFERENCES events ON DELETE CASCADE,'
             ' item_id TEXT NOT NULL REFERENCES items ON DELETE CASCADE, PRIMARY KEY (event_id, item_id));\n')


class NoLLM:
    """Échoue si Qwen est sollicité."""

    def generate(self, *args, **kwargs):
        raise AssertionError('Qwen ne doit pas être appelé.')


class WorkspaceV2Tests(test_workspace.WorkspaceTests):
    """Réutilise l’infrastructure de WorkspaceTests ; ses tests sont neutralisés en fin de module."""

    def pin(self, document, text=QUOTE, dossier='A', origin='search', **extra):
        body = dict(document_id=document, document_name='piece.txt', text=text, origin=origin, **extra)
        return self.client.post(f'/api/dossiers/{dossier}/workspace/items', json=body)

    # --- Migration ---

    def test_v1_database_is_migrated_without_losing_links(self):
        path = self.root / 'ancien.sqlite'
        with sqlite3.connect(path) as db:
            db.executescript(V1_SCHEMA)
            db.execute("INSERT INTO items (item_id, dossier_id, document_id, document_name, text, origin, status, comment,"
                       " created_at, updated_at) VALUES ('i1','A','d1','p.txt','Texte','search','confirmed','Vu','t','t')")
            db.execute("INSERT INTO notes VALUES ('n1','A','Note','',  't','t')")
            db.execute("INSERT INTO note_items VALUES ('n1','i1')")
            db.execute('PRAGMA user_version = 1')
        with sqlite3.connect(path) as db, self.assertRaises(sqlite3.IntegrityError):
            db.execute("INSERT INTO items (item_id, dossier_id, document_id, document_name, text, origin, created_at,"
                       " updated_at) VALUES ('i2','A','d1','p.txt','Autre','reader','t','t')")
        store = WorkspaceStore(path)
        with sqlite3.connect(path) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 3)
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
        state = store.snapshot('A')
        self.assertEqual([(i['item_id'], i['text'], i['status'], i['comment']) for i in state['items']],
                         [('i1', 'Texte', 'confirmed', 'Vu')])
        self.assertEqual(state['notes'][0]['item_ids'], ['i1'])
        self.assertEqual(state['history'], [])
        added = store.add_item('A', dict(document_id='d1', document_name='p.txt', text='Autre', origin='reader'))
        self.assertEqual(added['origin'], 'reader')
        # Les liens restent appliqués après migration.
        store.delete('A', 'items', 'item_id', 'i1')
        self.assertEqual(store.snapshot('A')['notes'][0]['item_ids'], [])
        WorkspaceStore(path)  # réouverture d’une base déjà en v2

    # --- Origines et sélection tolérante ---

    def test_reader_selection_is_matched_ignoring_whitespace(self):
        text = 'Lina a ete vue\npres du   hangar. Un second temoin\nconfirme.'
        document = self.import_text(text=text)
        selection = 'vue pres du hangar. Un second temoin confirme.'
        response = self.pin(document, selection, origin='reader')
        self.assertEqual(response.status_code, 201, response.text)
        item = response.json()
        exact = 'vue\npres du   hangar. Un second temoin\nconfirme.'
        self.assertEqual((item['text'], item['origin']), (exact, 'reader'))
        self.assertEqual((item['start'], item['end']), (text.index(exact), text.index(exact) + len(exact)))
        # Le doublon se détecte sur le texte exact résolu.
        again = self.pin(document, 'vue pres du hangar.  Un second temoin confirme.', origin='reader')
        self.assertEqual((again.status_code, again.json()['item_id']), (200, item['item_id']))
        self.assertEqual(self.pin(document, 'vue pres du garage.', origin='reader').status_code, 422)

    def test_whitespace_match_with_several_occurrences_has_no_positions(self):
        document = self.import_text(text='le  sac rouge. Puis le sac\nrouge encore.')
        # Une occurrence exacte prime sur les correspondances aux blancs près.
        item = self.pin(document, 'sac rouge', origin='summary').json()
        self.assertEqual((item['text'], item['start'], item['origin']), ('sac rouge', 4, 'summary'))
        tolerant = self.pin(document, 'le sac rouge', origin='reader').json()
        self.assertEqual((tolerant['text'], tolerant['start'], tolerant['end']), ('le  sac rouge', None, None))

    # --- Journal ---

    def test_history_lifecycle(self):
        first = self.client.post(self.url('/history'), json={'kind': 'search', 'question': 'Qui ?',
                                                             'details': {'results': [{'name': 'p', 'page': 2}]},
                                                             'result_count': 1})
        self.assertEqual(first.status_code, 201, first.text)
        entry = first.json()
        self.assertEqual((entry['kind'], entry['question'], entry['details'], entry['result_count']),
                         ('search', 'Qui ?', {'results': [{'name': 'p', 'page': 2}]}, 1))
        second = self.client.post(self.url('/history'), json={'kind': 'general', 'question': 'Enjeux ?'}).json()
        self.assertEqual([h['entry_id'] for h in self.state()['history']], [second['entry_id'], entry['entry_id']])
        self.assertEqual(self.client.post(self.url('/history'), json={'kind': 'autre', 'question': 'x'}).status_code, 422)
        self.assertEqual(self.client.post(self.url('/history'), json={'kind': 'search', 'question': ' '}).status_code, 422)
        self.assertEqual(self.client.post(self.url('/history'), json={'kind': 'search', 'question': 'x',
                                                                      'details': {'t': 'x' * 200_001}}).status_code, 422)
        self.assertEqual(self.client.post(self.url('/history'), json={'kind': 'search', 'question': 'x',
                                                                      'result_count': 1001}).status_code, 422)
        self.assertEqual(self.client.post(self.url('/history', 'B'), json={'kind': 'search', 'question': 'B ?'}).status_code, 201)
        self.assertEqual(self.client.delete(self.url('/history/' + entry['entry_id'], 'B')).status_code, 404)
        self.assertEqual(self.client.delete(self.url('/history/' + entry['entry_id'])).json(), {'ok': True})
        self.assertEqual([h['entry_id'] for h in self.state()['history']], [second['entry_id']])
        self.assertEqual(self.client.delete(self.url('/history')).json(), {'ok': True})
        self.assertEqual(self.state()['history'], [])
        self.assertEqual(len(self.state('B')['history']), 1)
        self.client.patch('/api/dossiers/B', json={'archived': True})
        self.assertEqual(self.client.post(self.url('/history', 'B'), json={'kind': 'search', 'question': 'x'}).status_code, 400)

    def test_deleting_dossier_removes_history(self):
        self.client.post(self.url('/history'), json={'kind': 'analysis', 'question': 'Relevé'})
        self.assertEqual(self.client.delete('/api/dossiers/A?confirmed=true').status_code, 200)
        with sqlite3.connect(self.service.workspace.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM history WHERE dossier_id = 'A'").fetchone()[0], 0)

    # --- Événements ---

    def event(self, dossier='A', **body):
        return self.client.post(self.url('/events', dossier), json=dict({'title': 'Disparition'}, **body))

    def test_events_are_sorted_and_linked(self):
        item = self.pin(self.import_text()).json()
        lina = self.client.post(self.url('/entities'), json={'kind': 'person', 'name': 'Lina'}).json()
        late = self.event(title='Retour', date_start='2023-06').json()
        undated = self.event(title='Sans date').json()
        early = self.event(title='Départ', date_start='2022-12-27', date_end='2023-01-02', status='confirmed',
                           comment='Vue au hangar', entity_ids=[lina['entity_id']], item_ids=[item['item_id']])
        self.assertEqual(early.status_code, 201, early.text)
        self.assertEqual((early.json()['entity_ids'], early.json()['item_ids'], early.json()['status']),
                         ([lina['entity_id']], [item['item_id']], 'confirmed'))
        self.assertEqual([e['title'] for e in self.state()['events']], ['Départ', 'Retour', 'Sans date'])
        patched = self.client.patch(self.url('/events/' + late['event_id']), json={'date_start': None, 'title': 'Retour ?'})
        self.assertEqual((patched.status_code, patched.json()['date_start'], patched.json()['title']), (200, None, 'Retour ?'))
        self.assertEqual(self.client.delete(self.url('/entities/' + lina['entity_id'])).status_code, 200)
        self.assertEqual(self.state()['events'][0]['entity_ids'], [])
        self.assertEqual(self.client.delete(self.url('/events/' + undated['event_id'])).json(), {'ok': True})
        self.assertEqual(len(self.state()['events']), 2)

    def test_event_dates_are_validated(self):
        for body in ({'date_start': '2023-13'}, {'date_start': '2023-02-30'}, {'date_start': '0999'},
                     {'date_start': '23-01-01'}, {'date_end': '2023'},
                     {'date_start': '2023-05', 'date_end': '2023-04'}):
            self.assertEqual(self.event(**body).status_code, 422, body)
        created = self.event(date_start='2023-05-02').json()
        self.assertEqual(self.client.patch(self.url('/events/' + created['event_id']), json={'date_end': '2023-05-01'}).status_code, 422)
        self.assertEqual(self.client.patch(self.url('/events/' + created['event_id']), json={'date_start': None}).status_code, 200)
        self.assertEqual(self.client.patch(self.url('/events/' + created['event_id']), json={'date_end': '2024'}).status_code, 422)

    def test_event_links_must_belong_to_dossier(self):
        foreign = self.client.post(self.url('/entities', 'B'), json={'kind': 'person', 'name': 'Zoé'}).json()
        self.assertEqual(self.event(entity_ids=[foreign['entity_id']]).status_code, 422)
        self.assertEqual(self.event(item_ids=['absent']).status_code, 422)
        self.assertEqual(self.state()['events'], [])

    def test_pinning_a_mention_twice_keeps_one_item(self):
        document = self.import_text()
        mention = {'mention_id': 'm1', 'label': 'Témoin', 'date_start': '2023-01-01', 'persons': ['Lina']}
        first = self.pin(document, origin='chronology', mention_id='m1', mention=mention)
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual((first.json()['mention_id'], first.json()['mention']), ('m1', mention))
        second = self.pin(document, origin='chronology', mention_id='m1', mention=mention)
        self.assertEqual((second.status_code, second.json()['item_id']), (200, first.json()['item_id']))
        # La même citation venue d’une autre mention reste un élément distinct.
        other = self.pin(document, origin='chronology', mention_id='m2', mention=dict(mention, mention_id='m2'))
        self.assertEqual(other.status_code, 201)
        self.assertEqual(len(self.state()['items']), 2)
        self.assertEqual(self.pin(document, origin='search', mention_id='m3').status_code, 422)
        self.assertEqual(self.pin(document, origin='chronology', mention_id='m4',
                                  mention={'x': 'y' * 10_001}).status_code, 422)

    # --- Rapport et sauvegarde ---

    def test_export_html_escapes_and_flags_deleted_sources(self):
        item = dict(item_id='i1', text='<img src=x onerror=alert(1)>', document_name='rapport.pdf', page=3,
                    status='confirmed', source_state='present', comment='', origin='search', question='Qui <b>?</b>')
        gone = dict(item, item_id='i2', text='Disparu', source_state='deleted', page=None, status='to_check')
        data = dict(items=[item, gone], notes=[dict(note_id='n1', title='<i>N</i>', body='a\nb', item_ids=['i2'])],
                    entities=[], relations=[], events=[dict(event_id='e1', title='Fait', date_start='2023', date_end=None,
                                                            comment='', status='contradicted', entity_ids=[], item_ids=['i1'])],
                    history=[dict(entry_id='h1', kind='search', question='<script>', result_count=4,
                                  created_at='2026-12-01T10:00:00.000000Z', details={})])
        page = export_html('<script>alert(1)</script>', data, exported_at='2026-12-06')
        self.assertTrue(page.startswith('<!DOCTYPE html>'))
        self.assertNotIn('<script>', page)
        self.assertNotIn('<img', page)
        self.assertIn('&lt;script&gt;alert(1)&lt;/script&gt;', page)
        self.assertIn('Pièce supprimée du dossier', page)
        self.assertIn('href="#passage-1">[1]</a>', page)
        self.assertIn('Journal des recherches', page)
        self.assertIn('onclick="window.print()"', page)
        self.assertIn('@media print', page)
        self.assertIn('Contredit', page)
        self.assertLess(page.index('Événements'), page.index('Notes'))
        self.assertLess(page.index('Notes'), page.index('Passages épinglés'))

    def test_report_and_backup_routes(self):
        document = self.import_text()
        self.pin(document)
        self.client.post(self.url('/history'), json={'kind': 'search', 'question': 'Qui ?'})
        report = self.client.get(self.url('/report'))
        self.assertEqual(report.status_code, 200)
        self.assertTrue(report.headers['content-type'].startswith('text/html'))
        self.assertNotIn('content-disposition', report.headers)
        self.assertIn(QUOTE, report.text)
        self.assertIn('Dossier A', report.text)
        backup = self.client.get(self.url('/backup'))
        self.assertEqual(backup.status_code, 200)
        self.assertEqual(backup.headers['content-disposition'], 'attachment; filename="carnet-A.json"')
        data = backup.json()
        self.assertEqual((data['format'], data['version'], data['dossier_id'], data['title']),
                         ('sillage-carnet', 3, 'A', 'Dossier A'))
        self.assertEqual(data['items'][0]['text'], QUOTE)
        self.assertEqual(len(data['history']), 1)
        for path in ('/report', '/backup'):
            self.assertEqual(self.client.get(self.url(path, '__ocr_workspace__')).status_code, 404)


# Les tests hérités de WorkspaceTests tournent déjà dans test_workspace.
for _name in [n for n in vars(test_workspace.WorkspaceTests) if n.startswith('test_')]:
    setattr(WorkspaceV2Tests, _name, None)


class ServicesAndQuickSearchTests(unittest.TestCase):
    setUp = test_web.WebTests.setUp
    tearDown = test_web.WebTests.tearDown
    wait = test_web.WebTests.wait

    def test_services_status_is_cached_and_unknown_without_ollama(self):
        with mock.patch.object(web_app, 'ollama_reachable', return_value=True) as probe:
            first = self.client.get('/api/health/services')
            second = self.client.get('/api/health/services')
        self.assertEqual(first.status_code, 200)
        body = first.json()
        self.assertEqual(body['analysis'], {'status': 'unknown', 'model': None})
        self.assertEqual(body['transcription']['status'], 'ok')
        self.assertTrue(body['transcription']['model'])
        self.assertEqual(second.json(), body)
        self.assertEqual(probe.call_count, 1)

    def test_services_status_reports_unreachable_ollama(self):
        from config import OllamaConfig
        from ollama_client import OllamaClient
        self.service.llm = OllamaClient(OllamaConfig(base_url='http://127.0.0.1:9', model_name='qwen-test'))
        with mock.patch.object(web_app, 'ollama_reachable', return_value=False) as probe, \
                mock.patch.dict('os.environ', {'SPOC_OCR_URL': 'http://127.0.0.1:9'}):
            body = self.client.get('/api/health/services').json()
        self.assertEqual(body['analysis'], {'status': 'unreachable', 'model': 'qwen-test'})
        self.assertEqual(body['transcription']['status'], 'unreachable')
        self.assertEqual(probe.call_count, 1)  # même URL : une seule sonde

    def test_quick_search_never_calls_qwen(self):
        response = self.client.post('/api/dossiers/A/imports', files={'file': ('piece.txt', TEXT.encode(), 'text/plain')})
        self.assertEqual(self.wait(response.json()['job'])['status'], 'done')
        self.service.llm = NoLLM()
        result = self.client.post('/api/dossiers/A/search', json={'question': 'second temoin', 'analysis': False, 'top_k': 1})
        self.assertEqual(result.status_code, 200, result.text)
        data = result.json()
        self.assertEqual(data['reranking']['status'], 'skipped')
        self.assertIsNone(data['reranking']['warning'])
        self.assertIsNone(data['assessment'])
        self.assertEqual(len(data['results']), 1)
        self.assertGreaterEqual(data['reranking']['candidate_count'], 1)
        self.assertNotIn('relevance', data['results'][0])
        self.assertEqual(self.client.post('/api/dossiers/A/search',
                                          json={'question': 'x', 'analysis': 'non'}).status_code, 422)


if __name__ == '__main__':
    unittest.main()
