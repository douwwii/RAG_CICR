"""Sous-dossiers d'un dossier d'enquête : rangement, import et filtre de recherche."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import test_web
from test_web import pdf_bytes
from web.folders import normalize_folder


class FolderNameTests(unittest.TestCase):
    def test_paths_are_normalized_and_unsafe_names_refused(self):
        self.assertEqual(normalize_folder(' Auditions / 2024 '), 'Auditions/2024')
        self.assertEqual(normalize_folder('Auditions\\2024'), 'Auditions/2024')
        self.assertEqual(normalize_folder(''), '')
        self.assertEqual(normalize_folder('/Auditions/'), 'Auditions')
        for bad in ('..', 'Auditions/../x', 'A//B', 'x' * 121, 'a\x00b', '.'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                normalize_folder(bad)


class FolderWebTests(unittest.TestCase):
    setUp = test_web.WebTests.setUp
    tearDown = test_web.WebTests.tearDown
    wait = test_web.WebTests.wait

    def upload(self, text, folder='', name='piece.pdf', dossier='A'):
        response = self.client.post(f'/api/dossiers/{dossier}/imports', data={'folder': folder},
                                    files={'file': (name, pdf_bytes(text), 'application/pdf')})
        self.assertEqual(response.status_code, 202, response.text)
        return self.wait(response.json()['job'])

    def folders(self, dossier='A'):
        return self.client.get(f'/api/dossiers/{dossier}/folders').json()['folders']

    def documents(self, dossier='A'):
        return {d['name']: d['folder'] for d in self.client.get(f'/api/dossiers/{dossier}/documents').json()}

    def test_import_into_a_subfolder_creates_it_with_its_parents(self):
        self.upload('Lina a ete vue pres du hangar.', 'Auditions/2024', 'audition.pdf')
        self.upload('Rapport de police sur le vol.', '', 'rapport.pdf')
        self.assertEqual(self.folders(), ['Auditions', 'Auditions/2024'])
        self.assertEqual(self.documents(), {'audition.pdf': 'Auditions/2024', 'rapport.pdf': ''})

    def test_create_rename_move_and_delete_folders(self):
        job = self.upload('Lina a ete vue pres du hangar.', 'Auditions', 'audition.pdf')
        self.assertEqual(self.client.post('/api/dossiers/A/folders', json={'path': 'Photos/Hangar'}).status_code, 201)
        self.assertEqual(self.client.post('/api/dossiers/A/folders', json={'path': '../x'}).status_code, 422)
        self.assertEqual(self.folders(), ['Auditions', 'Photos', 'Photos/Hangar'])
        # Renommer déplace aussi les documents et les sous-dossiers.
        renamed = self.client.patch('/api/dossiers/A/folders', json={'path': 'Auditions', 'new_path': 'Pièces/Auditions'})
        self.assertEqual(renamed.status_code, 200, renamed.text)
        self.assertEqual(self.documents(), {'audition.pdf': 'Pièces/Auditions'})
        self.assertEqual(self.folders(), ['Photos', 'Photos/Hangar', 'Pièces', 'Pièces/Auditions'])
        # Un sous-dossier ne peut entrer ni dans lui-même ni sur un nom existant.
        self.assertEqual(self.client.patch('/api/dossiers/A/folders', json={
            'path': 'Pièces', 'new_path': 'Pièces/Auditions/x'}).status_code, 409)
        self.assertEqual(self.client.patch('/api/dossiers/A/folders', json={
            'path': 'Photos', 'new_path': 'Pièces'}).status_code, 409)
        # Un sous-dossier non vide n'est pas supprimé ; un sous-dossier vide l'est avec ses descendants vides.
        self.assertEqual(self.client.request('DELETE', '/api/dossiers/A/folders', params={'path': 'Pièces'}).status_code, 409)
        self.assertEqual(self.client.request('DELETE', '/api/dossiers/A/folders', params={'path': 'Photos'}).status_code, 200)
        self.assertEqual(self.folders(), ['Pièces', 'Pièces/Auditions'])
        moved = self.client.post(f'/api/dossiers/A/documents/{job["document_id"]}/folder', json={'folder': 'Classement'})
        self.assertEqual(moved.status_code, 200, moved.text)
        self.assertEqual(self.documents(), {'audition.pdf': 'Classement'})
        self.assertEqual(self.client.post('/api/dossiers/B/folders', json={'path': 'Autre'}).status_code, 201)
        self.assertNotIn('Autre', self.folders())

    def test_search_can_be_limited_to_a_folder_and_its_descendants(self):
        inside = self.upload('Lina a ete vue pres du hangar.', 'Auditions/2024', 'audition.pdf')
        outside = self.upload('Lina a quitte la ville en train.', 'Rapports', 'rapport.pdf')
        def found(**scope):
            body = dict(question='Lina', top_k=10, analysis=False, **scope)
            response = self.client.post('/api/dossiers/A/search', json=body)
            self.assertEqual(response.status_code, 200, response.text)
            return {hit['document_id'] for hit in response.json()['results']}
        self.assertEqual(found(), {inside['document_id'], outside['document_id']})
        self.assertEqual(found(folder='Auditions'), {inside['document_id']})
        self.assertEqual(found(folder='Rapports', document_ids=[inside['document_id']]), set())
        self.assertEqual(found(folder='Inconnu'), set())

    def test_moving_a_document_to_another_dossier_puts_it_at_the_root(self):
        job = self.upload('Lina a ete vue pres du hangar.', 'Auditions', 'audition.pdf')
        self.assertEqual(self.client.post(f'/api/dossiers/A/documents/{job["document_id"]}/move',
                                          json={'destination': 'B'}).status_code, 200)
        self.assertEqual(self.documents('B'), {'audition.pdf': ''})


if __name__ == '__main__':
    unittest.main()
