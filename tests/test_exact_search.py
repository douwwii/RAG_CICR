"""Mot exact et « sens + mot exact » : normalisation, exhaustivité, positions, pagination et fusion.

Aucun vrai modèle : l'encodeur est simulé et Qwen remplacé ; les textes sont importés en local.
"""
import json
import random
import re
import unittest
from unittest.mock import patch

import numpy as np

import test_web
from test_embeddings import make_embedder
from test_reranking import proposal
from catalog import Catalog
from schemas import Dossier, DocumentMetadata, Person
from segmentation_schemas import Generation
from web.exact_search import Matcher, fold_query, fold_text, quoted, exact_term


def spans(term, text, **options):
    return [text[s:e] for s, e in Matcher(term, **options).find(fold_text(text))]


class NormalizationTests(unittest.TestCase):
    def test_folded_text_keeps_every_position(self):
        text = 'ÉTÉ café Straße ﬁn l’accusé « Al–Gharib » مُحَمَّد محـــمد ﻻ'
        self.assertEqual(len(fold_text(text)), len(text))

    def test_case_accents_and_decomposed_marks(self):
        text = 'Le Témoin, le TEMOIN, le témoin et un témoins.'
        self.assertEqual(spans('témoin', text), ['Témoin', 'TEMOIN', 'témoin'])
        self.assertEqual(spans('TEMOIN', text), ['Témoin', 'TEMOIN', 'témoin'])
        # Le signe combinant final appartient à l'occurrence surlignée.
        self.assertEqual(spans('cafe', 'un café noir'), ['café'])

    def test_name_cut_by_a_line_break_and_multiple_blanks(self):
        text = 'colonel Anwar\nRaslan, puis Anwar  \n  Raslan et AnwarRaslan.'
        self.assertEqual(spans('Anwar Raslan', text), ['Anwar\nRaslan', 'Anwar  \n  Raslan'])

    def test_typographic_quotes_dashes_and_separators(self):
        text = 'l’accusé, l\'accusé, « Al–Gharib », Al-\nGharib, AL GHARIB et le mot “Raslan”.'
        self.assertEqual(spans("l'accusé", text), ['l’accusé', "l'accusé"])
        self.assertEqual(spans('Al-Gharib', text), ['Al–Gharib', 'Al-\nGharib', 'AL GHARIB'])
        self.assertEqual(spans('Al Gharib', text), ['Al–Gharib', 'Al-\nGharib', 'AL GHARIB'])
        self.assertEqual(spans('"Raslan"', text), ['“Raslan”'])

    def test_ligatures_and_sharp_s(self):
        self.assertEqual(spans('strasse', 'Straße 3, Hauptstraße, STRASSE'), ['Straße', 'STRASSE'])
        self.assertEqual(spans('final', 'le ﬁnal'), ['ﬁnal'])
        self.assertEqual(spans('oeuvre', 'Œuvre et oeuvre'), ['Œuvre', 'oeuvre'])

    def test_arabic_with_and_without_diacritics_tatweel_and_presentation_forms(self):
        text = 'قال مُحَمَّد ثم محـــمد ومحمد وأحمد ثم اﻷﺳﺪ والأسد ومحمدين'
        self.assertEqual(spans('محمد', text), ['مُحَمَّد', 'محـــمد', 'محمد'])
        self.assertEqual(spans('مُحَمَّد', text), ['مُحَمَّد', 'محـــمد', 'محمد'])
        self.assertEqual(spans('احمد', text), ['أحمد'])
        self.assertEqual(spans('الأسد', text), ['اﻷﺳﺪ', 'الأسد'])

    def test_whole_word_by_default_prefix_on_request_never_fuzzy(self):
        text = 'Raslan, Raslanovic, Raslen, XRaslan, Raslan_2 et Raslan’s'
        self.assertEqual(spans('Raslan', text), ['Raslan', 'Raslan'])
        self.assertEqual(spans('Raslan', text, prefix=True), ['Raslan', 'Raslan', 'Raslan', 'Raslan'])
        self.assertEqual(spans('2011', '29.04.2011, 20112, 2011-2012'), ['2011', '2011'])
        self.assertEqual(spans('P17', 'P17’s P170 P17'), ['P17', 'P17'])

    def test_quoted_required_terms_and_exact_term(self):
        self.assertEqual(quoted('que dit-il sur la torture "Raslan"')[0], ['Raslan'])
        self.assertEqual(quoted('« Anwar Raslan » et “P17” mais pas "  "')[0], ['Anwar Raslan', 'P17'])
        self.assertEqual(exact_term(' “Anwar Raslan” '), 'Anwar Raslan')
        self.assertEqual(exact_term('dit "non"'), 'dit "non"')
        with self.assertRaises(ValueError):
            Matcher('ـَ')

    def test_total_equals_a_naive_count(self):
        rng = random.Random(7)
        words = ['Raslan', 'raslan', 'RASLAN', 'Raslans', 'xRaslan', 'Anwar', 'torture', 'le', 'témoin']
        separators = [' ', '  ', '\n', ' \n ', ', ', '. ', '\t']
        text = ''.join(rng.choice(words) + rng.choice(separators) for _ in range(20000))
        for term in ('Raslan', 'Anwar Raslan', 'torture'):
            body = r'\s+'.join(map(re.escape, term.split()))
            naive = [m.span() for m in re.finditer(rf'(?<!\w){body}(?!\w)', text, re.IGNORECASE)]
            self.assertEqual(Matcher(term).find(fold_text(text)), naive, term)


class TextModel(test_web.TestModel):
    """Encodeur simulé : proche de la requête si le passage parle du hangar, éloigné sinon."""

    def encode_document(self, texts, **kwargs):
        near, far = np.array([1., .2, 0.]), np.array([.1, 1., 0.])
        vectors = [near if 'hangar' in t.lower() else far for t in texts]
        return np.array([v / np.linalg.norm(v) for v in vectors], dtype=np.float32)


class ExactServiceTests(unittest.TestCase):
    setUp = test_web.WebTests.setUp
    tearDown = test_web.WebTests.tearDown
    wait = test_web.WebTests.wait

    def text(self, name, text, dossier='A'):
        job = self.wait(self.client.post(f'/api/dossiers/{dossier}/imports',
                                         files={'file': (name, text.encode('utf-8'))}).json()['job'])
        self.assertEqual(job['status'], 'done', job)
        return job['document_id']

    def exact(self, question, **body):
        response = self.client.post('/api/dossiers/A/search', json=dict(question=question, mode='exact', **body))
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_exact_mode_is_complete_paginated_exact_and_model_free(self):
        first = ('Note.\nLe colonel Anwar\nRaslan dirigeait la branche. RASLAN a nié. Raslanovic est un autre nom.\n'
                 'Le témoin cite Raslan, puis raslan encore ; Raslan’s office. ') * 3
        second = 'Pièce 2.\nAucun nom ici, sauf Raslan à la fin.\n'
        documents = {self.text('a.txt', first): first, self.text('b.txt', second): second}
        expected = sum(len(re.findall(r'(?<!\w)raslan(?!\w)', t, re.IGNORECASE)) for t in documents.values())
        with patch.object(self.service, 'encoder', side_effect=AssertionError('encodeur inattendu')), \
             patch.object(self.service.llm, 'generate', side_effect=AssertionError('Qwen inattendu')):
            page = self.exact('Raslan', top_k=2)
            self.assertEqual(page['exact']['total'], expected)
            counts = {d['document_id']: d['count'] for d in page['exact']['documents']}
            self.assertEqual(sum(counts.values()), expected)
            self.assertEqual([d['count'] for d in page['exact']['documents']], sorted(counts.values(), reverse=True))
            seen, offset, pages = [], 0, 0
            while offset is not None:
                body = self.exact('Raslan', top_k=2, offset=offset)
                pages += 1
                self.assertEqual(body['exact']['total'], expected)
                self.assertLessEqual(len(body['results']), 2)
                for hit in body['results']:
                    source = self.service.artifact('A', hit['document_id'])['text']
                    self.assertEqual(hit['text'], source[hit['start']:hit['end']])
                    self.assertIsNone(hit['score'])
                    for start, end in hit['matches']:
                        self.assertTrue(hit['start'] <= start < end <= hit['end'])
                        self.assertEqual(source[start:end].lower(), 'raslan')
                        seen.append((hit['document_id'], start, end))
                offset = body['exact']['next_offset']
            self.assertEqual(len(seen), expected)
            self.assertEqual(len(set(seen)), expected)
            self.assertEqual(pages, -(-page['exact']['passage_total'] // 2))
            phrase = self.exact('anwar raslan')
            self.assertEqual(phrase['exact']['total'], 3)
            for hit in phrase['results']:
                source = self.service.artifact('A', hit['document_id'])['text']
                self.assertTrue(all(source[s:e] == 'Anwar\nRaslan' for s, e in hit['matches']))
                self.assertEqual(hit['text'], source[hit['start']:hit['end']])
            prefix = self.exact('Raslan', prefix=True)
            self.assertEqual(prefix['exact']['total'], expected + 3)  # + « Raslanovic »
            beyond = self.exact('Raslan', offset=1000)
            self.assertEqual((beyond['results'], beyond['exact']['total']), ([], expected))
            self.assertEqual(self.exact('Raslen')['exact']['total'], 0)

    def test_exact_mode_reports_physical_pages_and_document_scope(self):
        job = self.wait(self.client.post('/api/dossiers/A/imports', files={'file': (
            'rapport.pdf', test_web.pdf_bytes('Premiere page sans nom.', 'Seconde page avec Lina Moreau.'),
            'application/pdf')}).json()['job'])
        other = self.text('autre.txt', 'Lina encore.')
        body = self.exact('lina', document_ids=[job['document_id']])
        self.assertEqual(body['exact']['total'], 1)
        hit = body['results'][0]
        self.assertEqual((hit['page'], hit['kind'], hit['document_id']), (2, 'pdf', job['document_id']))
        self.assertEqual(self.exact('lina')['exact']['total'], 2)
        self.assertEqual(self.exact('lina', document_ids=[])['results'], [])
        foreign = self.text('b.txt', 'Lina', dossier='B')
        response = self.client.post('/api/dossiers/A/search', json=dict(question='Lina', mode='exact',
                                                                       document_ids=[foreign]))
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.service.retrieve_candidates('A', 'Lina', 5, mode='exact', document_ids=[other])[0]
                         ['document_id'], other)

    def test_exact_mode_covers_structured_fields(self):
        from test_vector_store import make_record
        record = make_record().model_copy(update={'dossier_id': 'C', 'value': 'Référence ZX-0012 vue',
                                                  'embedding_text': 'Référence ZX-0012 vue'})
        with Catalog(self.catalog) as catalog:
            catalog.register(dossiers=[Dossier(dossier_id='C', title='C', person_ids=[record.person_id])],
                             persons=[Person(person_id=record.person_id, display_name='Élodie Martin')],
                             documents=[DocumentMetadata(document_id=record.document_id, dossier_id='C',
                                        source_kind=record.source_kind, source_path=record.source_path,
                                        source_locator=record.source_locator, person_ids=[record.person_id])])
        self.service.legacy.rebuild([record], self.encoder.embed_documents([record.embedding_text]),
                                   profile=self.encoder.profile,
                                   text_builder_version=self.service.index_config.text_builder_version)
        body = self.service.search_analysis('C', 'zx-0012', mode='exact')
        self.assertEqual(body['exact']['total'], 1)
        hit = body['results'][0]
        self.assertEqual((hit['passage_id'], hit['text'], hit['matches']), (str(record.id), record.value, [[10, 17]]))
        self.assertEqual(hit['name'], 'Lieu de décès · Élodie Martin')

    def test_http_contract_and_default_mode_unchanged(self):
        self.text('a.txt', 'Lina a été vue près du hangar.')
        for invalid in (dict(mode='hybrid'), dict(mode='semantic', offset=2), dict(mode='semantic_exact', prefix=True),
                        dict(mode='exact', offset=-1), dict(mode='exact', top_k=101), dict(mode='exact', prefix='oui')):
            response = self.client.post('/api/dossiers/A/search', json=dict(question='Lina', **invalid))
            self.assertEqual(response.status_code, 422, invalid)
        body = self.exact('Lina')
        self.assertEqual(set(body), {'results', 'assessment', 'reranking', 'retrieval', 'exact'})
        self.assertEqual(body['retrieval']['mode'], 'exact')
        self.assertEqual(body['reranking']['status'], 'skipped')
        self.assertEqual(set(body['exact']), {'term', 'normalized', 'prefix', 'total', 'passage_total', 'offset',
                                              'limit', 'next_offset', 'documents', 'duration_seconds'})
        hit = body['results'][0]
        self.assertTrue({'passage_id', 'document_id', 'dossier_id', 'title', 'text', 'page_start', 'page_end',
                         'name', 'kind', 'start', 'end', 'matches', 'page'} <= set(hit))
        # Mode par défaut : même appel qu'avant, sans aucun passage par la recherche exacte.
        with patch('web.exact_search.exact_search', side_effect=AssertionError), \
             patch('web.exact_search.fused_candidates', side_effect=AssertionError):
            quick = self.client.post('/api/dossiers/A/search', json=dict(question='Lina', analysis=False)).json()
        self.assertNotIn('exact', quick)
        self.assertEqual(quick['retrieval']['mode'], 'semantic')
        self.assertTrue(quick['results'])
        with patch.object(self.service, 'retrieve_candidates', return_value=[]) as retrieve:
            self.client.post('/api/dossiers/A/search', json=dict(question='Lina'))
        retrieve.assert_called_once_with('A', 'Lina', self.service.rerank_candidates)

    def test_artifact_is_read_once_per_file_version(self):
        document = self.text('a.txt', ' '.join(['Lina a été vue près du hangar.'] * 10))
        path = self.service.artifact_path / (document + '.json')
        with patch('web.exact_search.json.loads', side_effect=json.loads) as loads:
            hits = self.service.retrieve_candidates('A', 'Lina', 10, rewrite=False)
            self.service.artifact('A', document)
            self.assertGreater(len(hits), 3)
            self.assertLessEqual(loads.call_count, 1)
            artifact = json.loads(path.read_text(encoding='utf-8'))
            artifact['text'] = 'Texte remplacé.'
            path.write_text(json.dumps(artifact), encoding='utf-8')
            self.assertEqual(self.service.artifact('A', document)['text'], 'Texte remplacé.')
        with self.assertRaisesRegex(ValueError, 'texte source'):
            self.service.retrieve_candidates('A', 'Lina', 10, rewrite=False)


class FusionTests(unittest.TestCase):
    def setUp(self):
        test_web.WebTests.setUp(self)
        self.encoder, _ = make_embedder(model=TextModel())
        self.service.embedder = self.encoder
        hangar = ' '.join(f'Le hangar numéro {i} reste fermé.' for i in range(8))
        others = ' '.join(f'Une note sans rapport numéro {i}.' for i in range(8))
        rare = 'Le véhicule ZX-77 a quitté la ville.'
        job = self.wait(self.client.post('/api/dossiers/A/imports', files={'file': (
            'a.txt', f'{hangar}\n\n{others}\n\n{rare}\n\nLina parle du hangar. Lina se tait.'.encode())}).json()['job'])
        self.assertEqual(job['status'], 'done', job)
        self.document = job['document_id']

    tearDown = test_web.WebTests.tearDown
    wait = test_web.WebTests.wait

    def test_rare_term_from_the_rewrite_enters_the_candidates(self):
        from web.exact_search import fused_candidates
        semantic = self.service.retrieve_candidates('A', 'hangar ZX-77', 3, rewrite=False)
        self.assertFalse(any('ZX-77' in hit['text'] for hit in semantic))
        rewrite = 'Which hangar did ZX-77 leave?'
        with patch('web.exact_search.rewrite_question', return_value=rewrite):
            _, mixed = fused_candidates(self.service, 'A', 'Que sait-on du véhicule ?', 3)
            # Sans langue de dossier : termes rares de la question d'origine et de la reformulation.
            self.assertTrue({'zx-77', 'vehicule'} <= {t['term'] for t in mixed['terms']})
            self.assertEqual(self.client.patch('/api/dossiers/A', json={'document_language': 'en'}).status_code, 200)
            fused, info = fused_candidates(self.service, 'A', 'Que sait-on du véhicule ?', 3)
        self.assertEqual(info['query'], rewrite)
        # Langue du dossier définie : seuls comptent les termes de la reformulation ; « hangar » est trop courant.
        self.assertEqual([t['term'] for t in info['terms']], ['zx-77'])
        rare = [hit for hit in fused if 'ZX-77' in hit['text']]
        self.assertEqual(len(rare), 1)
        self.assertEqual(rare[0]['channels'], ['semantic', 'exact'])
        source = self.service.artifact('A', self.document)['text']
        self.assertEqual([source[s:e] for s, e in rare[0]['matches']], ['ZX-77'])
        self.assertEqual(len(fused), 3)
        self.assertEqual(len({hit['passage_id'] for hit in fused}), 3)
        # Le reranking existant reçoit la liste fusionnée, et la réponse expose les deux canaux.
        def generate(system, text, schema):
            payload = json.loads(text)
            if 'candidates' not in payload:
                raise AssertionError('reformulation inattendue')
            return Generation(content=json.dumps(proposal(payload['candidates'][:2])))
        with patch('web.exact_search.rewrite_question', return_value='Which hangar did ZX-77 leave?'), \
             patch.object(self.service.llm, 'generate', side_effect=generate):
            body = self.client.post('/api/dossiers/A/search', json=dict(
                question='Que sait-on du véhicule ?', mode='semantic_exact', candidate_k=3, top_k=2)).json()
        self.assertEqual(body['reranking']['status'], 'applied')
        self.assertEqual(body['retrieval']['mode'], 'semantic_exact')
        self.assertEqual([h['passage_id'] for h in body['results']], [h['passage_id'] for h in fused[:2]])
        self.assertEqual(body['exact']['fusion'], dict(method='rrf', k=60, depth=100))

    def test_quoted_term_is_mandatory_and_results_stay_ranked_by_meaning(self):
        question = 'que dit-on du hangar "Lina"'
        with patch('web.exact_search.rewrite_question', return_value=question):
            hits = self.service.retrieve_candidates('A', question, 30, mode='semantic_exact')
        self.assertTrue(hits)
        self.assertTrue(all('lina' in fold_query(hit['text']) for hit in hits))
        self.assertEqual([h['score'] for h in hits], sorted((h['score'] for h in hits), reverse=True))
        self.assertTrue(all(hit['matches'] for hit in hits))
        # Sans Qwen (recherche rapide), le terme obligatoire s'applique toujours.
        with patch.object(self.service.llm, 'generate', side_effect=AssertionError('Qwen inattendu')):
            quick = self.service.search_analysis('A', question, 30, mode='semantic_exact', analysis=False)
        self.assertEqual([h['passage_id'] for h in quick['results']], [h['passage_id'] for h in hits])
        self.assertEqual(quick['exact']['required'], ['Lina'])
        with patch('web.exact_search.rewrite_question', side_effect=lambda client, q, *a, **k: q):
            self.assertEqual(self.service.retrieve_candidates('A', 'le hangar "Raslan"', 30, mode='semantic_exact'), [])

    def test_qwen_fallback_keeps_the_fused_order(self):
        with patch('web.exact_search.rewrite_question', return_value='hangar ZX-77'), \
             patch.object(self.service.llm, 'generate', side_effect=ValueError('panne')):
            fused = self.service.retrieve_candidates('A', 'hangar ZX-77', 4, mode='semantic_exact')
            body = self.service.search_analysis('A', 'hangar ZX-77', 4, candidate_k=4, mode='semantic_exact')
        self.assertEqual(body['reranking']['status'], 'fallback')
        self.assertEqual([h['passage_id'] for h in body['results']], [h['passage_id'] for h in fused])


if __name__ == '__main__':
    unittest.main()
