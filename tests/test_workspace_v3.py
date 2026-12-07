"""Carnet v3 : migration, rôle, passages rattachés, origine « profile », fusion et noms ignorés."""
import sqlite3
import unittest

import test_web
import test_workspace
import test_workspace_v2
from web.workspace import HISTORY_INDEX, HISTORY_TABLE, ITEMS_INDEX, ITEMS_TABLE, WorkspaceStore, export_html

QUOTE = test_workspace.QUOTE
OTHER = 'Lina est repartie.'
V2_SCHEMA = (ITEMS_TABLE.format(name='items').replace(",'profile'", '') + ';\n' + ITEMS_INDEX + ';\n'
             + 'CREATE TABLE notes' + test_workspace_v2.V1_SCHEMA.split('CREATE TABLE notes', 1)[1]
             + HISTORY_TABLE + ';\n' + HISTORY_INDEX + ';\n')


class WorkspaceV3Tests(unittest.TestCase):
    setUp = test_web.WebTests.setUp
    tearDown = test_web.WebTests.tearDown
    wait = test_web.WebTests.wait
    import_text = test_workspace.WorkspaceTests.import_text
    pin = test_workspace_v2.WorkspaceV2Tests.pin
    url = test_workspace.WorkspaceTests.url
    state = test_workspace.WorkspaceTests.state

    def entity(self, name, dossier='A', **values):
        response = self.client.post(self.url('/entities', dossier), json=dict(kind='person', name=name, **values))
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    # --- Migration ---

    def test_v2_database_is_migrated_without_losing_links(self):
        path = self.root / 'v2.sqlite'
        with sqlite3.connect(path) as db:
            db.executescript(V2_SCHEMA)
            db.execute("INSERT INTO items (item_id, dossier_id, document_id, document_name, text, origin, status, comment,"
                       " created_at, updated_at) VALUES ('i1','A','d1','p.txt','Texte','reader','confirmed','Vu','t','t')")
            db.execute("INSERT INTO entities VALUES ('e1','A','person','Lina','Témoin','t','t')")
            db.execute("INSERT INTO entities VALUES ('e2','A','person','Marc','','t','t')")
            db.execute("INSERT INTO aliases VALUES ('e1','Lili')")
            db.execute("INSERT INTO relations (relation_id, dossier_id, source_entity, target_entity, label, created_at,"
                       " updated_at) VALUES ('r1','A','e1','e2','connaît','t','t')")
            db.execute("INSERT INTO relation_items VALUES ('r1','i1')")
            db.execute("INSERT INTO history VALUES ('h1','A','search','Question','{}',1,'t')")
            db.execute('PRAGMA user_version = 2')
        with sqlite3.connect(path) as db, self.assertRaises(sqlite3.IntegrityError):
            db.execute("INSERT INTO items (item_id, dossier_id, document_id, document_name, text, origin, created_at,"
                       " updated_at) VALUES ('i2','A','d1','p.txt','Autre','profile','t','t')")
        store = WorkspaceStore(path)
        with sqlite3.connect(path) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 3)
            self.assertEqual(db.execute('PRAGMA foreign_key_check').fetchall(), [])
        state = store.snapshot('A')
        self.assertEqual([(i['item_id'], i['text'], i['status'], i['comment']) for i in state['items']],
                         [('i1', 'Texte', 'confirmed', 'Vu')])
        lina = state['entities'][0]
        self.assertEqual((lina['name'], lina['description'], lina['aliases'], lina['role'], lina['item_ids']),
                         ('Lina', 'Témoin', ['Lili'], '', []))
        self.assertEqual(state['relations'][0]['item_ids'], ['i1'])
        self.assertEqual((len(state['history']), state['ignored_names']), (1, []))
        added = store.add_item('A', dict(document_id='d1', document_name='p.txt', text='Autre', origin='profile'))
        self.assertEqual(added['origin'], 'profile')
        # Une base déjà à jour est rouverte sans nouvelle migration.
        self.assertEqual(len(WorkspaceStore(path).snapshot('A')['items']), 2)

    def test_new_database_has_the_same_shape_as_a_migrated_one(self):
        path = self.root / 'v2.sqlite'
        with sqlite3.connect(path) as db:
            db.executescript(V2_SCHEMA)
            db.execute('PRAGMA user_version = 2')
        WorkspaceStore(path)

        def shape(target):
            with sqlite3.connect(target) as db:
                tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
                return {t: sorted(r[1] for r in db.execute(f'PRAGMA table_info({t})')) for t in tables}

        self.assertEqual(shape(path), shape(self.service.workspace.path))

    # --- Rôle et passages rattachés ---

    def test_role_is_validated_and_can_be_cleared(self):
        lina = self.entity('Lina', role='witness')
        self.assertEqual(lina['role'], 'witness')
        self.assertEqual(self.entity('Marc')['role'], '')
        url = self.url('/entities/' + lina['entity_id'])
        self.assertEqual(self.client.patch(url, json={'role': 'chef'}).status_code, 422)
        self.assertEqual(self.client.patch(url, json={'role': 'suspect'}).json()['role'], 'suspect')
        self.assertEqual(self.client.patch(url, json={'description': 'Vue au hangar'}).json()['role'], 'suspect')
        self.assertEqual(self.client.patch(url, json={'role': ''}).json()['role'], '')
        self.assertEqual(self.state()['entities'][0]['role'], '')

    def test_entity_items_follow_the_dossier_and_item_deletion(self):
        document = self.import_text()
        first, second = self.pin(document).json(), self.pin(document, OTHER).json()
        foreign = self.pin(self.import_text('B'), dossier='B').json()
        lina = self.entity('Lina', item_ids=[first['item_id'], second['item_id']])
        self.assertEqual(lina['item_ids'], [first['item_id'], second['item_id']])
        url = self.url('/entities/' + lina['entity_id'])
        self.assertEqual(self.client.patch(url, json={'item_ids': [foreign['item_id']]}).status_code, 422)
        self.assertEqual(self.client.post(self.url('/entities'), json={
            'kind': 'person', 'name': 'Marc', 'item_ids': [foreign['item_id']]}).status_code, 422)
        self.assertEqual(self.state()['entities'][0]['item_ids'], [first['item_id'], second['item_id']])
        self.assertEqual(self.client.patch(url, json={'item_ids': [second['item_id']]}).json()['item_ids'],
                         [second['item_id']])
        self.assertEqual(self.client.patch(url, json={'role': 'witness'}).json()['item_ids'], [second['item_id']])
        self.client.delete(self.url('/items/' + second['item_id']))
        self.assertEqual(self.state()['entities'][0]['item_ids'], [])

    def test_pin_from_a_profile_keeps_its_origin(self):
        pinned = self.pin(self.import_text(), origin='profile')
        self.assertEqual((pinned.status_code, pinned.json()['origin']), (201, 'profile'))

    # --- Fusion ---

    def test_merge_keeps_names_links_and_drops_the_self_relation(self):
        item = self.pin(self.import_text()).json()
        lina = self.entity('Lina Durand', description='Témoin', aliases=['L. Durand'])
        double = self.entity('Mme Durand', description='Vue au hangar', aliases=['Lina', 'L. Durand'],
                             role='witness', item_ids=[item['item_id']])
        marc = self.entity('Marc')

        def relation(source, target, label):
            body = dict(source_entity=source['entity_id'], target_entity=target['entity_id'], label=label)
            return self.client.post(self.url('/relations'), json=body).json()

        relation(lina, double, 'serait')
        relation(double, marc, 'connaît')
        relation(marc, double, 'héberge')
        event = self.client.post(self.url('/events'), json=dict(
            title='Passage au hangar', entity_ids=[double['entity_id'], marc['entity_id']])).json()
        merged = self.client.post(self.url(f"/entities/{lina['entity_id']}/merge"), json={'source_id': double['entity_id']})
        self.assertEqual(merged.status_code, 200, merged.text)
        body = merged.json()
        self.assertEqual(body['aliases'], ['L. Durand', 'Mme Durand', 'Lina'])
        self.assertEqual((body['description'], body['role'], body['item_ids']),
                         ('Témoin\n\nVue au hangar', 'witness', [item['item_id']]))
        state = self.state()
        self.assertEqual([e['name'] for e in state['entities']], ['Lina Durand', 'Marc'])
        self.assertEqual(sorted((r['source_entity'], r['label'], r['target_entity']) for r in state['relations']),
                         sorted([(lina['entity_id'], 'connaît', marc['entity_id']),
                                 (marc['entity_id'], 'héberge', lina['entity_id'])]))
        self.assertEqual(next(e for e in state['events'] if e['event_id'] == event['event_id'])['entity_ids'],
                         [lina['entity_id'], marc['entity_id']])

    def test_merge_is_refused_with_itself_or_across_dossiers(self):
        lina, foreign = self.entity('Lina'), self.entity('Zoé', 'B')
        url = self.url(f"/entities/{lina['entity_id']}/merge")
        self.assertEqual(self.client.post(url, json={'source_id': lina['entity_id']}).status_code, 422)
        self.assertEqual(self.client.post(url, json={'source_id': foreign['entity_id']}).status_code, 404)
        self.assertEqual(len(self.state('B')['entities']), 1)

    # --- Noms relevés ignorés ---

    def test_ignored_names_are_kept_restored_and_removed_with_the_dossier(self):
        body = dict(name_id='n' * 32, kind='place', name='Formulaire 12')
        self.assertEqual(self.client.post(self.url('/ignored-names'), json=body).status_code, 200)
        self.assertEqual(self.client.post(self.url('/ignored-names'), json=body).status_code, 200)
        self.assertEqual(self.client.post(self.url('/ignored-names'), json=dict(body, kind='other')).status_code, 422)
        ignored = self.state()['ignored_names']
        self.assertEqual([(n['name_id'], n['kind'], n['name']) for n in ignored], [('n' * 32, 'place', 'Formulaire 12')])
        self.assertEqual(self.state('B')['ignored_names'], [])
        self.assertEqual(self.client.delete(self.url('/ignored-names/' + 'n' * 32)).status_code, 200)
        self.assertEqual(self.state()['ignored_names'], [])
        self.client.post(self.url('/ignored-names'), json=body)
        self.assertEqual(self.client.delete('/api/dossiers/A?confirmed=true').status_code, 200)
        with sqlite3.connect(self.service.workspace.path) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ignored_names').fetchone()[0], 0)

    def test_archived_dossier_refuses_merge_and_ignored_names(self):
        lina, marc = self.entity('Lina'), self.entity('Marc')
        self.client.patch('/api/dossiers/A', json={'archived': True})
        self.assertEqual(self.client.post(self.url(f"/entities/{lina['entity_id']}/merge"),
                                          json={'source_id': marc['entity_id']}).status_code, 400)
        self.assertEqual(self.client.post(self.url('/ignored-names'), json=dict(
            name_id='n', kind='person', name='X')).status_code, 400)
        self.assertEqual(len(self.state()['entities']), 2)

    # --- Exports ---

    def test_exports_carry_role_and_supporting_passages(self):
        item = self.pin(self.import_text()).json()
        self.entity('Lina', role='witness', item_ids=[item['item_id']])
        self.entity('Marc')
        self.client.post(self.url('/ignored-names'), json=dict(name_id='n', kind='person', name='Formulaire'))
        markdown = self.client.get(self.url('/export')).text
        self.assertIn('- **Lina** (personne, témoin) [1]', markdown)
        self.assertIn('- **Marc** (personne)', markdown)
        report = export_html('Dossier A', self.state())
        self.assertIn('<strong>Lina</strong> (personne, témoin) <a class="ref" href="#passage-1">[1]</a>', report)
        backup = self.client.get(self.url('/backup')).json()
        self.assertEqual((backup['version'], backup['entities'][0]['role'], backup['entities'][0]['item_ids']),
                         (3, 'witness', [item['item_id']]))
        self.assertEqual([n['name'] for n in backup['ignored_names']], ['Formulaire'])


if __name__ == '__main__':
    unittest.main()
