"""Intégration HTTP réelle avec SQLite/Qdrant temporaires ; modèles simulés explicitement."""
from io import BytesIO
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest

from fastapi.testclient import TestClient
from qdrant_client import QdrantClient
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from catalog import Catalog
from pdf_extraction import extract_pdf
from schemas import Dossier
from segmentation_schemas import Generation, GenerationError
from unittest.mock import patch
from segmentation_validation import validate_source_alignment, SegmentationValidationError
from web.app import create_app
from web.document_analysis import (FIDELITY_PROMPT, SUMMARY_BATCH_BYTES, SUMMARY_PROMPT, SUMMARY_UPDATE_PROMPT, VERIFY_BATCH,
                                   VERIFY_PROMPT, AnalysisSource, all_sections, window_absence)
from web.service import WebService
from test_embeddings import FakeModel, make_embedder


def pdf_bytes(*pages):
    output = BytesIO()
    pdf = canvas.Canvas(output, invariant=1)
    for text in pages:
        pdf.drawString(50, 780, text)
        pdf.showPage()
    pdf.save()
    return output.getvalue()


def reading(generate, related=(), submitted=None):
    """Lecture simulée par `generate` ; la relecture finale relègue seulement les numéros `related`.

    Le contrôle de fidélité juge chaque description fidèle.
    """
    def answer(prompt, payload, schema):
        if prompt.startswith(FIDELITY_PROMPT):
            return Generation(content=json.dumps({'verdicts': [
                dict(candidate=item['candidate'], error='', verdict='faithful', description='')
                for item in json.loads(payload)['findings']]}))
        if prompt != VERIFY_PROMPT:
            return generate(prompt, payload, schema)
        data = json.loads(payload)
        if submitted is not None:
            submitted.append((data, schema))
        return Generation(content=json.dumps({'conditions': ['Condition'], 'verdicts': [
            dict(candidate=item['candidate'], missing='', relevance='related' if item['candidate'] in related else 'direct')
            for item in data['findings']]}))
    return answer


def flow(response):
    """Événements de lecture d'un flux d'analyse, sans ceux de la relecture finale."""
    return [event for event in map(json.loads, response.iter_lines()) if event['event'] != 'review']


class TestModel(FakeModel):
    def tokenizer(self, texts, **kwargs):
        def ids(text):
            return [0] * (len(text.split()) + 2)
        return {'input_ids': ids(texts) if isinstance(texts, str) else [ids(t) for t in texts]}


class ExactLLM:
    def generate(self, system_prompt, text, schema):
        if 'Cut' in schema.get('$defs', {}):  # points de coupe : un seul passage dès l'unité 1
            return Generation(content=json.dumps({'passages': [{'start': 1, 'title': 'Information du document'}]}))
        return Generation(content=json.dumps({'passages': [{'title': 'Information du document', 'text': text.strip()}]}))


class WebTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.catalog = self.root / 'catalog.sqlite'
        with Catalog(self.catalog) as catalog:
            catalog.initialize()
            catalog.register(dossiers=[Dossier(dossier_id='A', title='Dossier A'), Dossier(dossier_id='B', title='Dossier B')])
        self.encoder, _ = make_embedder(model=TestModel())
        self.service = WebService(catalog_path=self.catalog, data_path=self.root / 'files',
                                  embedder=self.encoder, llm=ExactLLM(), qdrant=QdrantClient(':memory:'))
        self.client_context = TestClient(create_app(lambda: self.service))
        self.client = self.client_context.__enter__()
        # Jamais de serveur OCR réel dans les tests : un test qui océrise simule `ocr.transcribe`.
        self.ocr_guard = patch('ocr.transcribe', side_effect=ConnectionError('OCR non simulé dans ce test.'))
        self.ocr_guard.start()

    def tearDown(self):
        self.ocr_guard.stop()
        self.client_context.__exit__(None, None, None)
        self.temp.cleanup()

    def upload(self, dossier='A', content=None):
        return self.client.post(f'/api/dossiers/{dossier}/imports', files={'file': ('rapport.pdf', content or pdf_bytes('Lina a ete vue pres du hangar.'), 'application/pdf')})

    def wait(self, job):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            job = self.client.get('/api/jobs/' + job['job_id']).json()
            if job['status'] in {'done', 'error'}:
                # Synthèse, chronologie et relevé des noms se préparent après l'import avec le même
                # modèle simulé : les laisser finir, pour qu'ils n'atteignent pas un modèle remplacé ensuite.
                self.service.executor.submit(lambda: None).result(timeout=5)
                self.service.general.executor.submit(lambda: None).result(timeout=5)
                return job
            time.sleep(.02)
        self.fail('Import non terminé dans le délai de test.')

    def test_upload_and_analysis_accept_a_pdf_over_the_previous_byte_limit(self):
        quote = 'La pompe de secours est hors service.'
        content = pdf_bytes(quote)
        path = self.root / 'volumineux.pdf'
        with path.open('wb') as stream:
            stream.write(content)
            # Une ligne de commentaire PDF d'un Mio, puis répéter la fin du PDF
            # en conservant la position de la table des références d'origine.
            comment = b'%' + b' ' * (1024 * 1024 - 2) + b'\n'
            for _ in range(21):
                stream.write(comment)
            stream.write(content[content.rindex(b'startxref'):])

        with path.open('rb') as stream:
            imported = self.client.post('/api/dossiers/A/imports', files={'file': (path.name, stream)})
        self.assertEqual(imported.status_code, 202, imported.text)
        job = self.wait(imported.json()['job'])
        self.assertEqual(job['status'], 'done')
        self.assertEqual((self.service.data_path / (job['document_id'] + '.pdf')).stat().st_size,
                         path.stat().st_size)
        answer = Generation(content=json.dumps({'findings': [{'description': 'Panne', 'quote': quote}]}))
        with path.open('rb') as stream, patch.object(self.service.llm, 'generate', side_effect=reading(lambda *args: answer)):
            analyzed = self.client.post('/api/document-analysis', data={'question': 'Quel équipement est en panne ?'},
                                        files={'file': (path.name, stream)})
        self.assertEqual(analyzed.status_code, 200, analyzed.text)
        events = [json.loads(line) for line in analyzed.iter_lines()]
        self.assertEqual(events[1]['findings'][0]['page'], 1)
        self.assertEqual(events[1]['findings'][0]['text'], quote)

    def test_analysis_keeps_locatable_citations_when_another_is_rejected(self):
        quote = 'Le devis a été refusé faute de financement.'
        original = "La décision \n a été refusée — ' faute de financement."
        text = original + '\n' + 'un contexte sans lien ' * 140 + quote + '\n' + 'autre contexte ' * 250
        calls = []

        def generate(prompt, payload, schema):
            data = json.loads(payload)
            self.assertEqual(data['question'], 'Quels motifs de refus sont mentionnés ?')
            if 'candidates' in data:
                self.assertEqual(data['candidates'], {'0': 'Citation inventée'})
                return Generation(content='{"findings": []}')
            self.assertIn('Apply all the conditions stated in the question', prompt)
            calls.append(data['text'])
            if len(calls) == 1:
                findings = [
                    {'description': 'Citation inventée', 'quote': "La décision n'a pas été refusée."},
                    {'description': 'Refus pour manque de financement',
                     'quote': 'La décision a été refusée - faute de financement.'},
                ]
            else:
                findings = [{'description': 'Refus pour manque de financement',
                             'quote': quote}] if quote in data['text'] else []
            return Generation(content=json.dumps({'findings': findings}))

        with patch.object(self.service.llm, 'generate', side_effect=reading(generate)):
            response = self.client.post('/api/document-analysis',
                data={'question': 'Quels motifs de refus sont mentionnés ?'},
                files={'file': ('rapport.txt', text.encode())})
        self.assertEqual(response.status_code, 200, response.text)
        events = [json.loads(line) for line in response.iter_lines()]
        self.assertEqual(events[0]['local_source'], {'kind': 'text', 'text': text})
        self.assertEqual(events[0]['total'], len(calls))
        self.assertEqual(events[-1], {'event': 'end'})
        sections = [event for event in events if event['event'] == 'section']
        self.assertTrue(all(section['findings'] is not None for section in sections))
        self.assertEqual(sum(section['rejected_citations'] for section in sections), 1)
        findings = [item for section in sections for item in section['findings']]
        self.assertEqual([item['text'] for item in findings], [original, quote])
        for item in findings:
            self.assertEqual(text[item['start']:item['end']], item['text'])
        self.assertEqual(self.client.get('/api/dossiers/A/documents').json(), [])
        self.assertEqual(self.client.get('/api/dossiers/B/documents').json(), [])

    def test_analysis_rejects_overlapping_occurrences_even_after_normalization(self):
        for quote in ('mot mot', 'mot  mot'):
            with self.subTest(quote=quote):
                findings = {'findings': [{'description': 'Répétition', 'quote': quote}]}
                with patch.object(self.service.llm, 'generate', return_value=Generation(content=json.dumps(findings))):
                    response = self.client.post('/api/document-analysis', data={'question': 'Quel motif ?'},
                                                files={'file': ('mots.txt', b'mot mot mot')})
                self.assertEqual(response.status_code, 200)
                events = [json.loads(line) for line in response.iter_lines()]
                self.assertEqual(events[1], {'event': 'section', 'findings': [], 'rejected_citations': 1, 'section': 0})

    def test_analysis_semantic_priority_preserves_coverage_and_deduplicates_overlap(self):
        quote = 'Le témoin conteste la version du rapport.'
        priority = 'Information prioritaire près de la fin.'
        text = 'contexte ' * 315 + quote + '\n' + 'contexte ' * 300 + priority
        imported = self.client.post('/api/dossiers/A/imports', files={'file': ('long.txt', text.encode())})
        job = self.wait(imported.json()['job'])
        self.assertEqual(job['status'], 'done')
        windows = []

        def generate(prompt, payload, schema):
            passage = json.loads(payload)['text']
            windows.append(passage)
            findings = [{'description': 'Le témoin conteste le rapport', 'quote': quote}] if quote in passage else []
            return Generation(content=json.dumps({'findings': findings}))

        with patch.object(self.service, 'retrieve_candidates', return_value=[{'text': priority}]) as retrieve:
            with patch.object(self.service.llm, 'generate', side_effect=reading(generate)):
                response = self.client.post('/api/document-analysis',
                    data=dict(question='Quels désaccords sont rapportés ?', dossier_id='A', document_id=job['document_id']))
        self.assertEqual(response.status_code, 200, response.text)
        retrieve.assert_called_once_with('A', 'Quels désaccords sont rapportés ?', document_ids=[job['document_id']])
        self.assertIn(priority, windows[0])
        self.assertEqual(sum(quote in window for window in windows), 2)
        events = [json.loads(line) for line in response.iter_lines()]
        self.assertEqual(events[0]['total'], len(windows))
        sections = [event['findings'] for event in events if event['event'] == 'section']
        self.assertEqual(len(sections), len(windows))
        self.assertEqual(sum(map(len, sections)), 1)

    def test_analysis_recovers_a_citation_with_context_and_reuses_the_finding_id(self):
        lost = 'Le technicien confirme le remplacement du filtre.'
        anchor = 'Le contrôle du moteur confirme une panne après remplacement.'
        full = anchor + ' Le moteur doit être démonté avant la remise en service.'
        text = lost + '\n' + 'contexte ' * 343 + full + '\n' + 'autre contexte ' * 100
        reviews = []
        windows = []

        def generate(prompt, payload, schema):
            data = json.loads(payload)
            section = data['text']
            if 'candidates' in data:
                reviews.append(data)
                self.assertIn(full, section)
                self.assertEqual(set(data['candidates']), {'0', '1'})
                findings = [
                    {'candidate': 0, 'description': 'Remplacement du filtre', 'quote': lost},
                    {'candidate': 1, 'description': 'Le contrôle du moteur confirme une panne après remplacement', 'quote': anchor},
                    {'candidate': 42, 'description': 'Réponse non sollicitée', 'quote': full},
                ]
            elif not windows:
                self.assertIn('Le contrôle', section)
                cut = section[section.index('Le contrôle'):].strip()
                self.assertLess(len(cut), len(full))
                findings = [
                    {'description': 'Le technicien confirme le remplacement du filtre', 'quote': 'Citation absente'},
                    {'description': 'Le contrôle confirme une panne du moteur après remplacement', 'quote': cut},
                ]
                windows.append(section)
            else:
                findings = [
                    {'description': 'Une panne du moteur après remplacement est confirmée par le contrôle', 'quote': full},
                    {'description': 'La remise en service exige le démontage préalable', 'quote': full},
                ] if full in section else []
                windows.append(section)
            return Generation(content=json.dumps({'findings': findings}))

        with patch.object(self.service.llm, 'generate', side_effect=reading(generate)):
            response = self.client.post('/api/document-analysis', data={'question': 'Que rapporte le contrôle ?'},
                                        files={'file': ('rapport.txt', text.encode())})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(reviews), 1)
        events = [json.loads(line) for line in response.iter_lines()]
        sections = [event for event in events if event['event'] == 'section']
        self.assertEqual(sum(event['rejected_citations'] for event in sections), 0)
        first, second = [event['findings'] for event in sections]
        self.assertEqual([item['text'] for item in first], [lost, anchor])
        self.assertEqual(first[1]['description'], 'Le contrôle du moteur confirme une panne après remplacement')
        self.assertEqual([item['text'] for item in second], [full, full])
        self.assertEqual(first[1]['finding_id'], second[0]['finding_id'])
        self.assertNotEqual(second[0]['finding_id'], second[1]['finding_id'])

    def test_analysis_cites_physical_pages_for_direct_and_catalog_pdf(self):
        quote = 'La pompe de secours est hors service.'
        content = pdf_bytes('Page sans constat.', quote)
        job = self.wait(self.upload(content=content).json()['job'])
        self.assertEqual(job['status'], 'done')
        request = {'question': 'Quels équipements sont indisponibles ?', 'language': 'en'}
        answer = Generation(content=json.dumps({'findings': [{'description': 'Backup pump unavailable', 'quote': quote.replace(' est ', '\n est ')}]}))
        with patch.object(self.service.llm, 'generate', side_effect=reading(lambda *args: answer)) as generate:
            direct = self.client.post('/api/document-analysis', data=request, files={'file': ('rapport.pdf', content)})
            registered = self.client.post('/api/document-analysis',
                data=dict(request, dossier_id='A', document_id=job['document_id']))
            wrong_scope = self.client.post('/api/document-analysis',
                data=dict(request, dossier_id='B', document_id=job['document_id']))
            mixed = self.client.post('/api/document-analysis',
                data=dict(request, dossier_id='A', document_id=job['document_id']),
                files={'file': ('rapport.pdf', content)})
        reads = [call.args[0] for call in generate.call_args_list
                 if call.args[0] != VERIFY_PROMPT and not call.args[0].startswith(FIDELITY_PROMPT)]
        self.assertEqual((len(reads), generate.call_count), (2, 6))  # lecture, contrôle de fidélité et relecture finale par pièce
        self.assertTrue(all('Output language: English.' in prompt for prompt in reads))
        self.assertEqual(wrong_scope.status_code, 404)
        self.assertEqual(mixed.status_code, 422)
        for response in (direct, registered):
            self.assertEqual(response.status_code, 200, response.text)
            start, section, end = flow(response)
            self.assertEqual(start['total'], 1)
            self.assertEqual(section['findings'][0]['page'], 2)
            self.assertEqual(section['findings'][0]['text'], quote)
            self.assertEqual(end['event'], 'end')

    # Pièce longue aux mots tous distincts : chaque repère « motN motN+1 » est localisable.
    LANDMARKS = range(0, 3500, 250)
    PRIORITY = (3000, 600, 2200, 1400, 100, 2600, 1800)

    def import_landmarks(self):
        text = ' '.join(f'mot{i}' for i in range(3500))
        job = self.wait(self.client.post('/api/dossiers/A/imports', files={'file': ('long.txt', text.encode())}).json()['job'])
        self.assertEqual(job['status'], 'done')
        self.assertEqual(self.service.artifact('A', job['document_id'])['text'], text)
        return job['document_id'], all_sections([AnalysisSource(text)])

    def landmark_analysis(self, document, read, related=(), submitted=None, **form):
        """Analyse simulée : un constat par repère entier présent dans la section lue."""
        def generate(prompt, payload, schema):
            passage = json.loads(payload)['text']
            read.append(passage)
            findings = [{'description': f'Repère {i}', 'quote': f'mot{i} mot{i + 1}', 'relevance': 'direct'}
                        for i in self.LANDMARKS if f' mot{i} mot{i + 1} ' in f' {passage} ']
            return Generation(content=json.dumps({'findings': findings}))

        candidates = [{'text': f'mot{i} mot{i + 1}'} for i in self.PRIORITY]
        with patch.object(self.service, 'retrieve_candidates', return_value=candidates) as retrieve, \
                patch.object(self.service.llm, 'generate', side_effect=reading(generate, related, submitted)):
            response = self.client.post('/api/document-analysis', data=dict(
                question='Quels repères ?', dossier_id='A', document_id=document, **form))
        self.assertEqual(response.status_code, 200, response.text)
        return [json.loads(line) for line in response.iter_lines()], retrieve

    def test_analysis_default_mode_reads_every_section_and_announces_the_count(self):
        document, sections = self.import_landmarks()
        read = []
        events, retrieve = self.landmark_analysis(document, read)
        retrieve.assert_called_once()
        start = events[0]
        self.assertEqual((start['total'], start['document_sections'], start['skipped_sections']),
                         (len(sections), len(sections), 0))
        self.assertNotIn('mode', start)
        self.assertGreater(len(sections), 5)
        self.assertEqual(len(read), len(sections))
        self.assertIn('mot3000 mot3001', read[0])
        numbers = [event['section'] for event in events if event['event'] == 'section']
        self.assertEqual(sorted(numbers), list(range(len(sections))))
        self.assertEqual(events[-1], {'event': 'end'})

    def test_resume_reads_only_remaining_sections(self):
        document, sections = self.import_landmarks()
        first_read, rest_read = [], []
        first, _ = self.landmark_analysis(document, first_read)
        start = first[0]
        order = [event['section'] for event in first if event['event'] == 'section']
        self.assertEqual(sorted(order), list(range(len(sections))))
        # Les lectures suivent l'ordre des sections annoncées : on reprend après les cinq premières.
        kept = 5
        done_sections, done_read = order[:kept], first_read[:kept]
        shown = {}
        for event in first:
            if event['event'] == 'section' and event['section'] in done_sections:
                for item in event['findings'] or []:
                    shown[item['finding_id']] = dict(item, section=event['section'])
        resume = dict(revision=start['revision'], sections=done_sections, findings=list(shown.values()))
        stale = dict(resume, revision='0' * 16)
        for form in ({'resume': json.dumps(stale)},
                     {'resume': '{"sections": "toutes"}'},
                     {'resume': json.dumps(dict(resume, sections=[len(sections)]))}):
            with self.subTest(form=list(form)):
                rejected = self.client.post('/api/document-analysis', data=dict(
                    question='Quels repères ?', dossier_id='A', document_id=document, **form))
                self.assertEqual(rejected.status_code, 422)

        second, _ = self.landmark_analysis(document, rest_read, resume=json.dumps(resume))
        start = second[0]
        self.assertEqual((start['total'], start['document_sections'], start['skipped_sections']),
                         (len(sections) - kept, len(sections), kept))
        self.assertEqual(len(rest_read), len(sections) - kept)
        self.assertFalse(set(rest_read) & set(done_read))
        rest_sections = [event['section'] for event in second if event['event'] == 'section']
        self.assertEqual(sorted(done_sections + rest_sections), list(range(len(sections))))
        # Les constats affichés restent valables : un repère déjà vu garde son identifiant,
        # un repère nouveau reçoit un identifiant libre.
        for event in second:
            for item in (event.get('findings') or []) if event['event'] == 'section' else ():
                previous = next((old for old in shown.values() if old['description'] == item['description']), None)
                if previous is None:
                    self.assertGreater(item['finding_id'], max(shown))
                else:
                    self.assertEqual(item['finding_id'], previous['finding_id'])
                shown[item['finding_id']] = item
        self.assertEqual(sorted(item['description'] for item in shown.values()),
                         sorted(f'Repère {i}' for i in self.LANDMARKS))
        # Le scénario couvre bien un repère situé dans le chevauchement d'une section déjà lue.
        overlaps = [i for i in self.LANDMARKS
                    if any(f' mot{i} mot{i + 1} ' in f' {p} ' for p in done_read)
                    and any(f' mot{i} mot{i + 1} ' in f' {p} ' for p in rest_read)]
        self.assertTrue(overlaps)

    SUMMARY_FINDINGS = [
        dict(ref=1, document='A.pdf', relevance='direct', description='Un véhicule blanc', quote='une camionnette blanche'),
        dict(ref=2, document='B.pdf', relevance='related', description='Un véhicule gris', quote='une fourgonnette grise'),
    ]

    def summary(self, content=None, error=None, **body):
        payload = dict(question='Quel véhicule ?', language='fr', findings=self.SUMMARY_FINDINGS, **body)
        with patch.object(self.service.llm, 'generate',
                          **(dict(side_effect=error) if error else dict(return_value=Generation(content=content)))) as generate:
            return self.client.post('/api/document-analysis/summary', json=payload), generate

    def test_summary_keeps_valid_refs_and_sends_the_language_rule(self):
        content = json.dumps({'sentences': [{'text': 'Deux véhicules diffèrent.', 'refs': [1, 2, 2]}]})
        response, generate = self.summary(content)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), dict(sentences=[dict(text='Deux véhicules diffèrent.', refs=[1, 2])],
                                               total=2, steps=1))
        prompt, payload, schema = generate.call_args.args
        self.assertTrue(prompt.startswith(SUMMARY_PROMPT))
        self.assertIn('Output language: French', prompt)
        self.assertEqual(json.loads(payload)['question'], 'Quel véhicule ?')
        self.assertNotIn('summary', json.loads(payload))
        self.assertEqual([item['relevance'] for item in json.loads(payload)['findings']], ['direct', 'related'])
        self.assertEqual(schema['$defs']['SummarySentence']['properties']['refs']['items']['enum'], [1, 2])

    def test_summary_drops_unknown_refs_and_sentences_left_without_any(self):
        content = json.dumps({'sentences': [{'text': 'Fondée.', 'refs': [2, 9]},
                                            {'text': 'Inventée.', 'refs': [9]},
                                            {'text': 'Sans renvoi.', 'refs': []}]})
        response, _ = self.summary(content)
        self.assertEqual(response.json()['sentences'], [dict(text='Fondée.', refs=[2])])
        only_unknown, _ = self.summary(json.dumps({'sentences': [{'text': 'Inventée.', 'refs': [9]}]}))
        self.assertEqual(only_unknown.status_code, 502)

    def test_summary_failures_answer_502(self):
        for content, error in (('pas du JSON', None), (json.dumps({'sentences': []}), None),
                               (None, GenerationError('connection', 'coupé'))):
            with self.subTest(content=content):
                response, _ = self.summary(content, error)
                self.assertEqual(response.status_code, 502)
                self.assertIn('Synthèse indisponible', response.json()['detail'])

    def test_summary_rejects_invalid_input_before_calling_the_model(self):
        finding = self.SUMMARY_FINDINGS[0]
        with patch.object(self.service.llm, 'generate') as generate:
            for body in (dict(question='Q ?', findings=[]),
                         dict(question='  ', findings=[finding]),
                         dict(question='Q ?', findings=[finding, finding]),
                         dict(question='Q ?', language='de', findings=[finding]),
                         dict(question='Q ?', findings=[dict(finding, ref=0)]),
                         dict(question='Q ?', findings=[dict(finding, relevance='autre')]),
                         dict(question='Q ?', findings=[dict(finding, ref=n) for n in range(1, 2002)])):
                with self.subTest(body=body['findings'][:1] and body['question']):
                    self.assertEqual(self.client.post('/api/document-analysis/summary', json=body).status_code, 422)
        generate.assert_not_called()

    def test_summary_is_cumulative_over_successive_batches_and_covers_every_finding(self):
        findings = [dict(ref=n, document=f'P{n % 7}.pdf', relevance='direct' if n % 3 else 'related',
                         description='é' * 450, quote='y' * 900) for n in range(1, 201)]
        calls = []

        def answer(prompt, payload, schema):
            data = json.loads(payload)
            calls.append((prompt, data, schema))
            batch = [item['ref'] for item in data['findings']]
            earlier = [ref for sentence in data.get('summary', ()) for ref in sentence['refs']]
            # Le modèle garde la synthèse précédente, cite le lot et tente un renvoi hors de portée :
            # le constat 2, lu au premier lot, ne figure pas dans la synthèse transmise ensuite.
            sentences = [{'text': f'Étape {len(calls)}.', 'refs': [batch[0], batch[-1]]}]
            if earlier:
                sentences[:0] = [{'text': 'Acquis.', 'refs': earlier[:1]}, {'text': 'Hors portée.', 'refs': [2]}]
            return Generation(content=json.dumps({'sentences': sentences}))

        with patch.object(self.service.llm, 'generate', side_effect=answer):
            response = self.client.post('/api/document-analysis/summary', json=dict(question='Q ?', findings=findings))
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertGreater(len(calls), 2)
        self.assertEqual((body['total'], body['steps']), (200, len(calls)))
        # Tous les constats sont transmis une seule fois, dans l'ordre, par lots bornés.
        sent = [item['ref'] for _, data, _ in calls for item in data['findings']]
        self.assertEqual(sent, list(range(1, 201)))
        for _, data, _ in calls:
            self.assertLessEqual(len(json.dumps(data['findings'], ensure_ascii=False).encode()), SUMMARY_BATCH_BYTES)
        # Le premier appel part du premier lot seul ; les suivants complètent la synthèse précédente.
        self.assertTrue(calls[0][0].startswith(SUMMARY_PROMPT))
        self.assertNotIn('summary', calls[0][1])
        for previous, (prompt, data, schema) in zip(calls, calls[1:]):
            self.assertTrue(prompt.startswith(SUMMARY_UPDATE_PROMPT))
            self.assertIn('Output language: English', prompt)
            batch = [item['ref'] for item in data['findings']]
            earlier = list(dict.fromkeys(ref for sentence in data['summary'] for ref in sentence['refs']))
            self.assertEqual(schema['$defs']['SummarySentence']['properties']['refs']['items']['enum'],
                             list(dict.fromkeys(earlier + batch)))
        # Un renvoi absent de la synthèse précédente et du lot courant est écarté.
        last_batch = [item['ref'] for item in calls[-1][1]['findings']]
        self.assertEqual(body['sentences'][-1], dict(text=f'Étape {len(calls)}.', refs=[last_batch[0], last_batch[-1]]))
        self.assertEqual([sentence['text'] for sentence in body['sentences']], ['Acquis.', f'Étape {len(calls)}.'])
        for _, data, _ in calls[1:]:
            self.assertNotIn('Hors portée.', [sentence['text'] for sentence in data['summary']])

    def test_summary_stops_between_steps_when_the_client_is_gone(self):
        from web.document_analysis import summarize_findings
        findings = [dict(ref=n, document='A.pdf', relevance='direct', description='x' * 900, quote='y' * 700)
                    for n in range(1, 101)]
        content = json.dumps({'sentences': [{'text': 'Résumé.', 'refs': [1]}]})
        gone = iter([False, True])

        async def stopped():
            return next(gone)

        with patch.object(self.service.llm, 'generate', return_value=Generation(content=content)) as generate:
            result = asyncio.run(summarize_findings(self.service.llm, 'Q ?', 'fr', findings, stopped))
        self.assertIsNone(result)
        generate.assert_called_once()

    def test_analysis_marks_relevance_and_demotes_window_absence(self):
        text = 'P53 dit avoir été arrêté en 2012. Il nie avoir parlé de Raslan. Le juge ouvre la séance.'
        answer = {'findings': [
            {'description': 'P53 a été arrêté en 2012', 'quote': 'P53 dit avoir été arrêté en 2012.'},
            {'description': 'P53 nie avoir parlé de Raslan', 'quote': 'Il nie avoir parlé de Raslan.', 'relevance': 'direct'},
            {'description': 'Ouverture de la séance', 'quote': 'Le juge ouvre la séance.', 'relevance': 'related'},
            {'description': 'Le texte ne contient aucune information sur les liens entre P53 et Raslan',
             'quote': 'Le juge ouvre la séance.', 'relevance': 'direct'},
        ]}
        read = reading(lambda *args: Generation(content=json.dumps(answer)))
        with patch.object(self.service.llm, 'generate', side_effect=read) as generate:
            response = self.client.post('/api/document-analysis', data={'question': 'Que dit P53 ?'},
                                        files={'file': ('p53.txt', text.encode())})
        self.assertEqual(response.status_code, 200, response.text)
        prompt, _, schema = generate.call_args_list[0].args
        self.assertIn('relevance', schema['$defs']['Finding']['required'])
        self.assertEqual(schema['$defs']['Finding']['properties']['relevance']['enum'], ['direct', 'related'])
        self.assertIn('never report that a piece of information\nis absent from it', prompt)
        # Sans langue d'interface transmise, les constats sont rédigés en anglais.
        self.assertIn('Output language: English. Write every finding description in English', prompt)
        start, section, _ = flow(response)
        self.assertEqual((start['total'], start['document_sections']), (1, 1))
        self.assertEqual([item['relevance'] for item in section['findings']], ['direct', 'direct', 'related', 'related'])

    def test_final_review_demotes_direct_findings_that_miss_a_condition(self):
        text = 'P53 dit avoir été arrêté en 2012. P12 dit avoir été arrêté en 2013. Le juge ouvre la séance.'
        answer = Generation(content=json.dumps({'findings': [
            {'description': 'P53 a été arrêté en 2012', 'quote': 'P53 dit avoir été arrêté en 2012.', 'relevance': 'direct'},
            {'description': 'P12 a été arrêté en 2013', 'quote': 'P12 dit   avoir été arrêté en 2013.', 'relevance': 'direct'},
            {'description': 'Ouverture de la séance', 'quote': 'Le juge ouvre la séance.', 'relevance': 'related'},
        ]}))
        submitted = []
        with patch.object(self.service.llm, 'generate', side_effect=reading(lambda *args: answer, {2}, submitted)):
            response = self.client.post('/api/document-analysis', data={'question': 'Que dit P53 de son arrestation ?'},
                                        files={'file': ('p53.txt', text.encode())})
        _, section, started, reviewed, end = [json.loads(line) for line in response.iter_lines()]
        self.assertEqual([(item['finding_id'], item['relevance']) for item in section['findings']],
                         [(1, 'direct'), (2, 'direct'), (3, 'related')])
        # Seuls les constats directs sont relus, avec la citation exacte de la source.
        (data, schema), = submitted
        self.assertEqual(data, {'question': 'Que dit P53 de son arrestation ?', 'findings': [
            {'candidate': 1, 'description': 'P53 a été arrêté en 2012', 'quote': 'P53 dit avoir été arrêté en 2012.'},
            {'candidate': 2, 'description': 'P12 a été arrêté en 2013', 'quote': 'P12 dit avoir été arrêté en 2013.'}]})
        self.assertEqual(schema['$defs']['Verdict']['properties']['candidate']['enum'], [1, 2])
        self.assertEqual(started, {'event': 'review', 'total': 2, 'checked': 0, 'related': []})
        self.assertEqual(reviewed, {'event': 'review', 'total': 2, 'checked': 2, 'related': [2]})
        self.assertEqual(end, {'event': 'end'})

    def test_final_review_works_by_batches_and_never_demotes_on_failure(self):
        document, _ = self.import_landmarks()
        submitted = []
        events, _ = self.landmark_analysis(document, [], related={3, 13}, submitted=submitted)
        reviews = [event for event in events if event['event'] == 'review']
        total = len(self.LANDMARKS)
        self.assertGreater(total, VERIFY_BATCH)
        self.assertEqual([len(data['findings']) for data, _ in submitted], [VERIFY_BATCH, total - VERIFY_BATCH])
        self.assertEqual([(event['checked'], event['related']) for event in reviews],
                         [(0, []), (VERIFY_BATCH, [3]), (total, [13])])
        self.assertEqual(events[-1], {'event': 'end'})

        def read(prompt, payload, schema):
            passage = json.loads(payload)['text']
            return Generation(content=json.dumps({'findings': [
                {'description': f'Repère {i}', 'quote': f'mot{i} mot{i + 1}', 'relevance': 'direct'}
                for i in self.LANDMARKS if f' mot{i} mot{i + 1} ' in f' {passage} ']}))

        # Réponse inexploitable : le lot reste direct et la relecture continue. Panne : elle s'arrête.
        for failure, checked in ((Generation(content='{"verdicts": "aucun"}'), [0, VERIFY_BATCH, total]),
                                 (GenerationError('timeout', 'Délai dépassé.'), [0])):
            def generate(prompt, payload, schema):
                if prompt != VERIFY_PROMPT:
                    return read(prompt, payload, schema)
                if isinstance(failure, Exception):
                    raise failure
                return failure
            with self.subTest(failure=type(failure).__name__), \
                    patch.object(self.service.llm, 'generate', side_effect=generate):
                response = self.client.post('/api/document-analysis', data=dict(
                    question='Quels repères ?', dossier_id='A', document_id=document))
                events = [json.loads(line) for line in response.iter_lines()]
                reviews = [event for event in events if event['event'] == 'review']
                self.assertEqual([event['checked'] for event in reviews], checked)
                self.assertFalse(any(event['related'] for event in reviews))
                self.assertEqual(events[-1], {'event': 'end'})

    def test_window_absence_detects_statements_about_the_excerpt_only(self):
        for description in ('Le texte ne contient aucune information concernant P53.',
                            'L’extrait ne mentionne pas Raslan.',
                            'Aucune information sur P53 dans ce passage.',
                            "Il n'y a aucune mention de l'arrestation.",
                            'The text does not mention P53.',
                            'No information about the arrest.',
                            'El texto no contiene información sobre P53.',
                            'النص لا يحتوي على أي معلومات عن P53'):
            with self.subTest(description=description):
                self.assertTrue(window_absence(description))
        for description in ('P53 nie avoir parlé de Raslan.',
                            'Le témoin ne mentionne pas Raslan dans sa déposition.',
                            'Aucun témoin ne confirme la présence de Raslan.',
                            'Le procès-verbal ne mentionne pas les soldats.',
                            'P53 declares that the text of the warrant does not mention him.'):
            with self.subTest(description=description):
                self.assertFalse(window_absence(description))

    def test_excerpt_translation_uses_interface_language_and_full_text(self):
        self.service.jobs.set_language('A', 'en')
        original = '  Witness 42 said: “Maybe.”\n\nNo one confirmed it.  '
        translated = 'الشاهد 42 قال: «ربما».\n\nلم يؤكد أحد ذلك.'
        body = {'text': original, 'language': 'ar'}
        with patch.object(self.service.llm, 'generate', return_value=Generation(
            content=json.dumps({'translation': translated})
        )) as generate:
            response = self.client.post('/api/dossiers/A/excerpt-translation', json=body)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'translation': translated})
        prompt, text, schema = generate.call_args.args
        self.assertIn('Arabic', prompt)
        self.assertEqual(json.loads(text), {'excerpt': original})
        self.assertEqual(schema['required'], ['translation'])

    def test_local_excerpt_translation_without_a_dossier(self):
        with patch.object(self.service, 'require_dossier', side_effect=AssertionError('Dossier superflu')), \
                patch.object(self.service.llm, 'generate', return_value=Generation(
                    content='{"translation":"Un extrait local."}')) as generate:
            response = self.client.post('/api/excerpt-translation',
                                        json={'text': 'A local excerpt.', 'language': 'fr'})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json(), {'translation': 'Un extrait local.'})
            invalid = self.client.post('/api/excerpt-translation', json={'text': ' ', 'language': 'fr'})
            self.assertEqual(invalid.status_code, 422)
            generate.assert_called_once()

    def test_excerpt_translation_rejects_invalid_input_before_model_call(self):
        with patch.object(self.service.llm, 'generate') as generate:
            for dossier, text, language, status in (
                ('A', ' \n ', 'fr', 422),
                ('A', 'A passage.', 'de', 422),
                ('absent', 'A passage.', 'fr', 404),
            ):
                with self.subTest(dossier=dossier, text=text, language=language):
                    response = self.client.post(f'/api/dossiers/{dossier}/excerpt-translation',
                                                json={'text': text, 'language': language})
                    self.assertEqual(response.status_code, status, response.text)
            generate.assert_not_called()

    def test_excerpt_translation_is_available_for_archived_sources(self):
        response = self.client.patch('/api/dossiers/A', json={'archived': True})
        self.assertEqual(response.status_code, 200, response.text)
        with patch.object(self.service.llm, 'generate', return_value=Generation(
            content='{"translation":"Un extrait du dossier."}'
        )):
            response = self.client.post('/api/dossiers/A/excerpt-translation',
                                        json={'text': 'A case excerpt.', 'language': 'fr'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'translation': 'Un extrait du dossier.'})

    def test_excerpt_translation_fails_cleanly_on_invalid_or_truncated_output(self):
        url = '/api/dossiers/A/excerpt-translation'
        body = {'text': 'A passage.', 'language': 'fr'}
        with patch.object(self.service.llm, 'generate', side_effect=[
            Generation(content='{"translation":"  "}'),
            GenerationError('truncated', 'Génération incomplète.'),
        ]):
            for _ in range(2):
                response = self.client.post(url, json=body)
                self.assertEqual(response.status_code, 502, response.text)
                self.assertEqual(response.json(), {'detail': 'Traduction de l’extrait indisponible.'})

    def test_case_language_creation_update_validation_and_legacy_default(self):
        from web.jobs import JobRepository
        created = self.client.post('/api/dossiers', json={'title': 'Test langue', 'document_language': 'en'})
        self.assertEqual(created.status_code, 201, created.text)
        dossier = created.json()['dossier_id']
        self.assertEqual(created.json()['document_language'], 'en')
        self.assertEqual(JobRepository(self.service.jobs.path).language(dossier), 'en')
        listed = {d['dossier_id']: d for d in self.client.get('/api/dossiers').json()}
        self.assertEqual(listed[dossier]['document_language'], 'en')
        self.assertIsNone(listed['A']['document_language'])
        for data in ({'title': 'Renommé'}, {'archived': True}, {'archived': False}):
            self.assertEqual(self.client.patch(f'/api/dossiers/{dossier}', json=data).status_code, 200)
            self.assertEqual(self.service.jobs.language(dossier), 'en')
        for language in ('es', 'ar', 'fr', None):
            self.assertEqual(self.client.patch(f'/api/dossiers/{dossier}', json={'document_language': language}).status_code, 200)
            self.assertEqual(self.service.jobs.language(dossier), language)
        for language in ('de', '', 42, True, '../../other'):
            for url, method, body in [('/api/dossiers', self.client.post, {'title': 'Invalide'}),
                                      (f'/api/dossiers/{dossier}', self.client.patch, {})]:
                response = method(url, json=dict(body, document_language=language))
                self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.client.patch('/api/dossiers/unknown', json={'document_language': 'en'}).status_code, 404)
        self.assertIsNone(self.service.jobs.language('unknown'))

    def test_case_language_reaches_pdf_rewrite_embedding_and_reranker(self):
        from prompt_languages import prompts_for
        from test_reranking import proposal
        self.client.patch('/api/dossiers/A', json={'document_language': 'en'})
        question, translated = 'Où est Lina ?', 'Where is Lina?'
        def generate(prompt, text, schema):
            if 'query' in schema['properties']:
                self.assertEqual(prompt, prompts_for('en')['query_rewriting'])
                self.assertEqual(text, question)
                return Generation(content=json.dumps({'query': translated}))
            if 'selected' in schema['properties']:
                self.assertEqual(prompt, prompts_for('en')['reranking'])
                data = json.loads(text)
                self.assertEqual(data['question'], question)
                return Generation(content=json.dumps(proposal(data['candidates'][:data['select_count']])))
            self.assertEqual(prompt, prompts_for('en')['segmentation_cuts'])
            return Generation(content=json.dumps({'passages': [{'start': 1, 'title': 'Source'}]}))
        with patch.object(self.service.llm, 'generate', side_effect=generate):
            job = self.wait(self.upload().json()['job'])
            self.assertEqual(job['status'], 'done', job)
            artifact = self.service.artifact('A', job['document_id'])
            self.assertEqual(artifact['segmentation']['prompt_version'], 'case-v2-en+cuts-v2')
            with patch.object(self.encoder, 'embed_query', wraps=self.encoder.embed_query) as encode:
                response = self.client.post('/api/dossiers/A/search', json={'question': question})
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()['reranking']['status'], 'applied')
                encode.assert_called_with(translated)

    def test_language_change_invalidates_reranking_cache_for_identical_candidates(self):
        from prompt_languages import prompts_for
        from test_reranking import candidates, proposal
        source = candidates(2)
        for item in source:
            item['dossier_id'] = 'A'
        with patch.object(self.service, 'retrieve_candidates', return_value=source), \
             patch.object(self.service.llm, 'generate', return_value=Generation(content=json.dumps(proposal(source)))) as generate:
            for language in ('en', 'es'):
                self.client.patch('/api/dossiers/A', json={'document_language': language})
                first = self.service.search_analysis('A', 'Où est Lina ?')
                self.assertFalse(first['reranking']['cached'])
                self.assertEqual(generate.call_args.args[0], prompts_for(language)['reranking'])
                self.assertTrue(self.service.search_analysis('A', 'Où est Lina ?')['reranking']['cached'])
            self.assertEqual(generate.call_count, 2)

    def test_import_only_dossiers_are_independent_of_legacy_corpus(self):
        job = self.wait(self.upload().json()['job'])
        self.assertEqual(job['status'], 'done')
        with patch('web.service.DATA_FILE', self.root / 'absent.json'):
            documents = self.client.get('/api/dossiers/A/documents')
            self.assertEqual(documents.status_code, 200, documents.text)
            self.assertEqual(documents.json()[0]['name'], 'rapport.pdf')
            self.assertEqual(self.client.get('/api/dossiers/B/documents').json(), [])

    def test_empty_search_scope_does_not_load_models(self):
        with patch.object(self.service, 'encoder', side_effect=AssertionError('Chargement inattendu')):
            self.assertEqual(self.service.retrieve_candidates('A', 'Qui ?'), [])
            with self.assertRaisesRegex(ValueError, 'absent'):
                self.service.retrieve_candidates('A', 'Qui ?', document_ids=['inconnu'])

    def test_search_rejects_removed_modes(self):
        # « exact » et « semantic_exact » sont les nouveaux modes (voir test_exact_search).
        for mode in ('hybrid', 'other', 'fuzzy'):
            response = self.client.post('/api/dossiers/A/search', json=dict(question='Lina', mode=mode))
            self.assertEqual(response.status_code, 422)
            with self.assertRaises(ValueError):
                self.service.retrieve_candidates('A', 'Lina', mode=mode)

    def test_import_transcript_with_its_original_pdf(self):
        text = '## Page 1\n\nLina au hangar.\n\n## Page 2\n\nUn véhicule.\n'
        pdf = pdf_bytes('première page', 'deuxième page')

        def upload(original):
            return self.client.post('/api/dossiers/A/imports', files={
                'file': ('scan - transcription.md', text),
                'original_pdf': ('scan.pdf', original),
            })

        self.assertEqual(upload(pdf_bytes('page unique')).status_code, 400)
        self.assertEqual(self.client.get('/api/dossiers/A/documents').json(), [])
        imported = upload(pdf)
        self.assertEqual(imported.status_code, 202, imported.text)
        job = self.wait(imported.json()['job'])
        self.assertEqual(job['status'], 'done')
        doc = job['document_id']
        duplicate = upload(pdf)
        self.assertEqual(duplicate.status_code, 200)
        self.assertEqual(duplicate.json()['job']['document_id'], doc)
        self.assertEqual(upload(pdf_bytes('autre page 1', 'autre page 2')).status_code, 400)
        hits = self.client.post('/api/dossiers/A/search', json={
            'question': 'Lina', 'document_ids': [doc],
        }).json()['results']
        self.assertTrue(hits)
        self.assertTrue(all(hit['has_original_pdf'] for hit in hits))
        self.assertEqual((min(hit['page_start'] for hit in hits), max(hit['page_end'] for hit in hits)), (1, 2))
        self.assertEqual(self.client.get(f'/api/dossiers/A/documents/{doc}/file').content, pdf)

    def test_search_links_transcription_to_original_physical_pages(self):
        text = '# Transcription\n\n## Page 1\n\nLina au hangar.\n\n## Page 2\n\nUn véhicule.\n'
        imported = self.client.post('/api/dossiers/A/imports', files={'file': ('scan - transcription.md', text)})
        job = self.wait(imported.json()['job'])
        self.assertEqual(job['status'], 'done')
        doc = job['document_id']
        url = f'/api/dossiers/A/documents/{doc}'
        search = {'question': 'Lina', 'document_ids': [doc]}
        initial = self.client.post('/api/dossiers/A/search', json=search).json()['results']
        self.assertEqual(self.client.get(url + '/file').status_code, 415)
        self.assertEqual(self.client.get(url + '/source?original_pdf=true').status_code, 404)
        self.assertTrue(initial)
        self.assertTrue(all(hit['page_start'] is None for hit in initial))

        def attach(pdf):
            return self.client.post(url + '/original-pdf', files={'file': ('scan.pdf', pdf)})

        self.assertEqual(attach(pdf_bytes('scan incomplet')).status_code, 400)
        original = pdf_bytes('scan première page', 'scan deuxième page')
        self.assertEqual(attach(original).status_code, 201)
        self.assertEqual(attach(original).status_code, 201)
        self.assertEqual(attach(pdf_bytes('autre page 1', 'autre page 2')).status_code, 400)
        hits = self.client.post('/api/dossiers/A/search', json=search).json()['results']
        self.assertEqual([hit['passage_id'] for hit in hits], [hit['passage_id'] for hit in initial])
        self.assertTrue(all(hit['kind'] == 'text' and hit['has_original_pdf'] for hit in hits))
        self.assertEqual((min(hit['page_start'] for hit in hits), max(hit['page_end'] for hit in hits)), (1, 2))
        source = self.client.get(url + '/file')
        self.assertEqual(source.content, original)
        self.assertEqual(source.headers['content-type'], 'application/pdf')
        self.assertEqual(self.client.get(url.replace('/A/', '/B/') + '/file').status_code, 404)
        self.assertEqual(self.client.get(url + '/source').json()['text'], text)
        self.assertEqual(self.client.get(url + '/source?original_pdf=true').json(),
                         {'kind': 'pdf', 'name': 'scan.pdf'})
        self.assertTrue(self.service.original_pdf(doc).exists())
        self.assertEqual(self.client.delete(url + '?confirmed=true').status_code, 200)
        self.assertFalse(self.service.original_pdf(doc).exists())

    def test_text_import_search_source_retry_move_and_delete(self):
        text = '# Témoignage\r\n\r\nLina a été vue près du hangar. هو نص أصلي.\n'
        for extension in ('txt', 'md', 'csv', 'json', 'py', 'custom', ''):
            with self.subTest(extension=extension):
                name = 'rapport' + ('.' + extension if extension else '')
                content = (text + extension).encode('utf-8')
                response = self.client.post('/api/dossiers/A/imports', files={'file': (name, content)})
                self.assertEqual(response.status_code, 202, response.text)
                job = self.wait(response.json()['job'])
                self.assertEqual(job['status'], 'done', job)
                self.assertEqual(job['page_count'], 0)
                doc = job['document_id']
                url = f'/api/dossiers/A/documents/{doc}'
                source = self.client.get(url + '/source').json()
                self.assertEqual(source, dict(kind='text', name=name, text=text + extension))
                artifact = self.service.artifact('A', doc)
                self.assertEqual(artifact['pages'], [])
                for mode in ('semantic',):
                    hits = self.service.retrieve_candidates('A', 'Lina', mode=mode, document_ids=[doc])
                    self.assertTrue(hits)
                    self.assertEqual(hits[0]['kind'], 'text')
                    self.assertIsNone(hits[0]['page_start'])
                    self.assertIn(hits[0]['text'], text + extension)
                duplicate = self.client.post('/api/dossiers/A/imports', files={'file': (name, content)})
                self.assertTrue(duplicate.json()['duplicate'])
                self.service.jobs.update(job['job_id'], status='error')
                retried = self.wait(self.client.post(url + '/retry').json()['job'])
                self.assertEqual(retried['status'], 'done', retried)
                self.assertEqual(self.client.post(url + '/move', json={'destination': 'B'}).status_code, 200)
                self.assertEqual(self.client.get(url + '/source').status_code, 404)
                url = f'/api/dossiers/B/documents/{doc}'
                self.assertEqual(self.client.get(url + '/source').json(), source)
                self.assertEqual(self.client.delete(url + '?confirmed=true').status_code, 200)
                self.assertFalse((self.service.data_path / (doc + '.txt')).exists())

    def test_text_upload_does_not_depend_on_qwen(self):
        for text in ('# Note\nUn témoignage exact.', ('# Note\nUn témoignage exact.\n\n' * 3000)):
            with self.subTest(length=len(text)):
                with patch.object(self.service.llm, 'generate', side_effect=AssertionError('Qwen ne doit pas être appelé')):
                    response = self.client.post('/api/dossiers/A/imports',
                        files={'file': ('transcription.md', text.encode('utf-8'), 'text/markdown')})
                    job = self.wait(response.json()['job'])
                self.assertEqual(job['status'], 'done', job)
                artifact = self.service.artifact('A', job['document_id'])
                self.assertEqual(artifact['pipeline'], 'local_text_v1')
                parents = artifact['segmentation']['document']['passages']
                self.assertEqual(''.join(p['text'] for p in parents), text)
                self.assertEqual(artifact['segmentation']['prompt_version'], 'local-paragraph-v1')
                for passage in artifact['passages']:
                    self.assertEqual(passage['text'], text[passage['start']:passage['end']])
                hits = self.service.retrieve_candidates('A', 'témoignage', mode='semantic',
                    document_ids=[job['document_id']])
                self.assertTrue(hits)

    def test_text_import_encodings_and_rejections(self):
        from text_extraction import decode_text
        text = 'Élodie — témoignage عربي\r\n'
        for encoding in ('utf-8', 'utf-8-sig', 'utf-16', 'utf-32'):
            with self.subTest(encoding=encoding):
                content = text.encode(encoding)
                self.assertEqual(decode_text(content), text)
                response = self.client.post('/api/dossiers/A/imports', files={'file': ('note.md', content)})
                job = self.wait(response.json()['job'])
                self.assertEqual(job['status'], 'done', job)
                source = self.client.get(f"/api/dossiers/A/documents/{job['document_id']}/source").json()
                self.assertEqual(source['text'], text)
        for content in (b'', b' \n', b'PK\x03\x04binary', b'abc\x00def', b'\xff', b'abc\x7f'):
            with self.subTest(content=content):
                response = self.client.post('/api/dossiers/A/imports', files={'file': ('note.txt', content)})
                self.assertEqual(response.status_code, 415, response.text)
        with self.assertRaises(ValueError):
            decode_text(b'abcdef', max_characters=5)

    def test_move_person_references_and_rollback_do_not_leak_associations(self):
        from schemas import Person, DocumentMetadata
        job=self.wait(self.upload().json()['job'])
        text=self.service.data_path/'note.txt';text.write_text('Note sur une personne.')
        with Catalog(self.catalog) as catalog:
            catalog.register(persons=[Person(person_id='P-X',display_name='Personne test')])
            catalog._connection.execute('INSERT INTO dossier_persons VALUES (?,?)',('A','P-X'))
            catalog.register(documents=[DocumentMetadata(document_id='NOTE',dossier_id='A',source_kind='txt',source_path=str(text),person_ids=['P-X'])])
        original=self.service.client.set_payload
        calls=[]
        def fail_once(*args,**kwargs):
            calls.append(1)
            if len(calls)==1:raise ValueError('Panne simulée')
            return original(*args,**kwargs)
        with patch.object(self.service.client,'set_payload',side_effect=fail_once):
            self.assertEqual(self.client.post('/api/dossiers/A/documents/NOTE/move',json={'destination':'B'}).status_code,400)
        with Catalog(self.catalog,read_only=True) as catalog:
            self.assertEqual(catalog.list_persons('B'),[])
            self.assertEqual(catalog.get_document('A','NOTE').person_ids,['P-X'])
        self.assertEqual(self.client.post('/api/dossiers/A/documents/NOTE/move',json={'destination':'B'}).status_code,200)
        with Catalog(self.catalog,read_only=True) as catalog:
            self.assertEqual(catalog.get_document('B','NOTE').person_ids,['P-X'])
            self.assertEqual(catalog.list_persons('B')[0].person_id,'P-X')

    def test_delete_document_requires_confirmation_and_removes_search_and_files(self):
        job=self.wait(self.upload().json()['job']);doc=job['document_id']
        url=f'/api/dossiers/A/documents/{doc}'
        self.assertEqual(self.client.delete(url).status_code,400)
        self.assertEqual(self.client.get(url+'/file').status_code,200)
        self.assertEqual(self.client.delete(f'/api/dossiers/B/documents/{doc}?confirmed=true').status_code,404)
        self.assertEqual(self.client.delete(url+'?confirmed=true').status_code,200)
        self.assertEqual(self.client.get(url+'/file').status_code,404)
        self.assertFalse((self.service.data_path/(doc+'.pdf')).exists())
        self.assertFalse((self.service.artifact_path/(doc+'.json')).exists())
        self.assertEqual(self.client.post('/api/dossiers/A/search',json={'question':'Lina'}).json()['results'],[])
        self.assertIsNone(self.service.jobs.get(job['job_id']))
        self.assertEqual(self.client.get('/api/dossiers/A/documents').status_code,200)

    def test_delete_dossier_includes_documents_and_rejects_busy_import(self):
        job=self.wait(self.upload().json()['job']);doc=job['document_id']
        self.assertEqual(self.client.delete('/api/dossiers/A').status_code,400)
        self.service.jobs.update(job['job_id'],status='running')
        response=self.client.delete('/api/dossiers/A?confirmed=true')
        self.assertEqual(response.status_code,409)
        self.assertIn('traitement de document',response.json()['detail'])
        self.service.jobs.update(job['job_id'],status='done')
        self.assertEqual(self.client.delete('/api/dossiers/A?confirmed=true').status_code,200)
        self.assertEqual(self.client.get('/api/dossiers/A/documents').status_code,404)
        self.assertEqual(self.client.get('/api/dossiers/B/documents').status_code,200)
        self.assertFalse((self.service.data_path/(doc+'.pdf')).exists())

    def test_queued_import_names_the_import_it_waits_behind(self):
        first=self.wait(self.upload().json()['job'])
        second=self.wait(self.upload('B').json()['job'])
        state=lambda dossier,job:next(d['job'] for d in self.client.get(f'/api/dossiers/{dossier}/documents').json()
                                      if d['job'] and d['job']['job_id']==job['job_id'])
        self.assertNotIn('blocked_by',state('B',second))
        self.service.jobs.update(first['job_id'],status='running',stage='Découpage du texte')
        self.service.jobs.update(second['job_id'],status='queued',stage='En attente')
        self.assertEqual(state('B',second)['blocked_by'],dict(filename=first['filename'],stage='Découpage du texte'))
        self.assertNotIn('blocked_by',state('A',first))
        self.service.jobs.update(first['job_id'],status='done',stage='Terminé')
        self.assertNotIn('blocked_by',state('B',second))
        self.service.jobs.update(second['job_id'],status='done',stage='Terminé')

    def test_delete_interruption_can_be_recovered(self):
        job=self.wait(self.upload().json()['job']);doc=job['document_id']
        with patch.object(self.service.client,'delete',side_effect=ValueError('Panne simulée')):
            self.assertEqual(self.client.delete(f'/api/dossiers/A/documents/{doc}?confirmed=true').status_code,400)
        self.assertTrue((self.service.data_path/'document-delete.json').exists())
        self.service.recover_delete()
        self.assertFalse((self.service.data_path/'document-delete.json').exists())
        self.assertEqual(self.client.get(f'/api/dossiers/A/documents/{doc}/file').status_code,404)

    def test_retry_import_uses_original_pdf_without_upload(self):
        job=self.wait(self.upload().json()['job']);self.service.jobs.update(job['job_id'],status='error')
        doc=job['document_id']
        response=self.client.post(f'/api/dossiers/A/documents/{doc}/retry')
        self.assertEqual(response.status_code,202)
        self.assertEqual(response.json()['job']['document_id'],doc)
        self.assertEqual(self.wait(response.json()['job'])['status'],'done')
        self.assertEqual(self.client.post(f'/api/dossiers/B/documents/{doc}/retry').status_code,404)

    def test_manage_dossiers_create_rename_archive_restore(self):
        for title in ['', '  ', 'x'*161]:
            self.assertEqual(self.client.post('/api/dossiers', json={'title':title}).status_code, 422)
        response = self.client.post('/api/dossiers', json={'title':' Nouvelle enquête '})
        self.assertEqual(response.status_code,201)
        dossier = response.json()['dossier_id']
        self.assertEqual(response.json()['title'],'Nouvelle enquête')
        self.assertEqual(self.client.patch('/api/dossiers/'+dossier,json={'title':'Renommé'}).status_code,200)
        self.assertEqual(self.client.patch('/api/dossiers/'+dossier,json={'archived':True}).status_code,200)
        row=next(d for d in self.client.get('/api/dossiers').json() if d['dossier_id']==dossier)
        self.assertEqual(row['title'],'Renommé');self.assertTrue(row['archived'])
        self.assertEqual(self.client.post('/api/dossiers/'+dossier+'/search',json={'question':'Où ?'}).status_code,400)
        self.assertEqual(self.client.patch('/api/dossiers/'+dossier,json={'archived':False}).status_code,200)
        self.assertEqual(self.client.post('/api/dossiers/'+dossier+'/search',json={'question':'Où ?'}).status_code,200)

    def test_move_pdf_updates_index_source_jobs_and_duplicate_detection(self):
        content=pdf_bytes('Lina reste au centre. Son identite est incertaine.')
        job=self.wait(self.upload(content=content).json()['job']);self.assertEqual(job['status'],'done')
        doc=job['document_id'];path=f'/api/dossiers/A/documents/{doc}/move'
        self.assertEqual(self.client.post(path,json={'destination':'B'}).status_code,200)
        self.assertEqual(self.client.get(f'/api/dossiers/A/documents/{doc}/file').status_code,404)
        self.assertEqual(self.client.get(f'/api/dossiers/B/documents/{doc}/file').content,content)
        self.assertEqual(self.client.post('/api/dossiers/A/search',json={'question':'Lina'}).json()['results'],[])
        hits=self.client.post('/api/dossiers/B/search',json={'question':'Lina'}).json()['results']
        self.assertTrue(hits);self.assertTrue(all(h['dossier_id']=='B' for h in hits))
        self.assertTrue(self.upload(dossier='B',content=content).json()['duplicate'])
        self.assertEqual(self.service.artifact('B',doc)['segmentation']['document']['source']['dossier_id'],'B')
        self.assertFalse((self.service.data_path/'document-move.json').exists())
        self.assertEqual(self.client.post(path,json={'destination':'B'}).status_code,404)

    def test_move_failure_restores_original_scope(self):
        job=self.wait(self.upload().json()['job']);doc=job['document_id']
        original=self.service.client.set_payload
        calls=[]
        def fail_once(*args,**kwargs):
            calls.append(1)
            if len(calls)==1:raise ValueError('Panne simulée')
            return original(*args,**kwargs)
        with patch.object(self.service.client,'set_payload',side_effect=fail_once):
            self.assertEqual(self.client.post(f'/api/dossiers/A/documents/{doc}/move',json={'destination':'B'}).status_code,400)
        self.assertEqual(self.client.get(f'/api/dossiers/A/documents/{doc}/file').status_code,200)
        self.assertEqual(self.service.artifact('A',doc)['passages'][0]['dossier_id'],'A')
        self.assertFalse((self.service.data_path/'document-move.json').exists())

    def test_recover_interrupted_move_and_forbid_busy_move(self):
        job=self.wait(self.upload().json()['job']);doc=job['document_id']
        self.service.jobs.update(job['job_id'],status='running')
        self.assertEqual(self.client.post(f'/api/dossiers/A/documents/{doc}/move',json={'destination':'B'}).status_code,400)
        self.assertEqual(self.client.patch('/api/dossiers/A',json={'archived':True}).status_code,400)
        self.service.jobs.update(job['job_id'],status='done')
        artifact=self.service.artifact('A',doc)
        journal=self.service.data_path/'document-move.json'
        journal.write_text(json.dumps(dict(document_id=doc,origin='A',artifact=artifact)))
        self.service._set_document_scope(doc,'B',artifact)
        self.service.recover_move()
        self.assertEqual(self.client.get(f'/api/dossiers/A/documents/{doc}/file').status_code,200)
        self.assertEqual(self.service.artifact('A',doc)['passages'][0]['dossier_id'],'A')

    def test_import_search_source_duplicate_and_dossier_isolation(self):
        data = pdf_bytes('Lina a ete vue pres du hangar.', 'Son identite reste incertaine.')
        response = self.upload(content=data)
        self.assertEqual(response.status_code, 202, response.text)
        job = self.wait(response.json()['job'])
        self.assertEqual(job['status'], 'done', job)
        self.assertEqual(job['page_count'], 2)
        document_id = job['document_id']
        hits = self.client.post('/api/dossiers/A/search', json={'question': 'Ou est Lina ?'}).json()['results']
        self.assertTrue(hits)
        self.assertTrue(all(h['dossier_id'] == 'A' and h['document_id'] == document_id for h in hits))
        artifact = self.service.artifact('A', document_id)
        for hit in hits:
            saved = next(p for p in artifact['passages'] if p['passage_id'] == hit['passage_id'])
            self.assertEqual(hit['text'], artifact['text'][saved['start']:saved['end']])
        self.assertEqual(self.client.post('/api/dossiers/B/search', json={'question': 'Lina'}).json()['results'], [])
        self.assertEqual(self.client.get(f'/api/dossiers/B/documents/{document_id}/file').status_code, 404)
        source = self.client.get(f'/api/dossiers/A/documents/{document_id}/file')
        self.assertEqual(source.content, data)
        self.assertEqual(source.headers['content-type'], 'application/pdf')
        duplicate = self.upload(content=data)
        self.assertTrue(duplicate.json()['duplicate'])
        self.assertEqual(duplicate.json()['job']['document_id'], document_id)
        # Le même PDF dans un autre dossier reçoit sa propre référence, jamais un rattachement implicite.
        other = self.wait(self.upload('B', data).json()['job'])
        self.assertEqual(other['status'], 'done')
        self.assertNotEqual(other['document_id'], document_id)
        self.assertNotIn(str(self.root), json.dumps(self.client.get('/api/dossiers/A/documents').json()))

    def test_semantic_search_preserves_document_scope_and_original_question(self):
        from test_reranking import proposal
        first = self.wait(self.upload(content=pdf_bytes('Elodie Martin reference AB-2026/0012.')).json()['job'])
        second = self.wait(self.upload(content=pdf_bytes('Un autre temoignage sur le hangar.')).json()['job'])
        foreign = self.wait(self.upload('B', pdf_bytes('Autre dossier.')).json()['job'])
        selected = first['document_id']
        with patch('web.service.rewrite_question', return_value='Le hangar') as rewrite:
            hits = self.service.retrieve_candidates('A', 'AB-2026/0012', document_ids=[selected])
        rewrite.assert_called_once()
        self.assertEqual({c['document_id'] for c in hits}, {selected})
        self.assertEqual(self.service.retrieve_candidates('A', 'Lina', document_ids=[]), [])
        response = self.client.post('/api/dossiers/A/search', json=dict(question='Lina', document_ids=[foreign['document_id']]))
        self.assertEqual(response.status_code, 400)
        def generate(system, text, schema):
            payload = json.loads(text)
            self.assertEqual(payload['question'], 'AB-2026/0012')
            self.assertEqual([c['text'] for c in payload['candidates']], [c['text'] for c in hits])
            return Generation(content=json.dumps(proposal(payload['candidates'])))
        with patch('web.service.rewrite_question', return_value='Le hangar'), patch.object(self.service.llm, 'generate', side_effect=generate):
            response = self.client.post('/api/dossiers/A/search', json=dict(question='AB-2026/0012', document_ids=[selected]))
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['retrieval']['mode'], 'semantic')
        self.assertEqual(response.json()['reranking']['status'], 'applied')
        self.assertEqual([c['passage_id'] for c in response.json()['results']],
                         [c['passage_id'] for c in hits])

    def test_semantic_fields_preserve_person_context_and_scope(self):
        from test_vector_store import make_record
        from schemas import Person, DocumentMetadata
        record = make_record().model_copy(update={'dossier_id': 'C', 'value': 'Reference ZX-0012', 'embedding_text': 'Reference ZX-0012'})
        with Catalog(self.catalog) as catalog:
            catalog.register(dossiers=[Dossier(dossier_id='C', title='Dossier C', person_ids=[record.person_id])],
                             persons=[Person(person_id=record.person_id, display_name='Élodie Martin')],
                             documents=[DocumentMetadata(document_id=record.document_id, dossier_id='C',
                                        source_kind=record.source_kind, source_path=record.source_path,
                                        source_locator=record.source_locator, person_ids=[record.person_id])])
        self.service.legacy.rebuild([record], self.encoder.embed_documents([record.embedding_text]),
                                   profile=self.encoder.profile,
                                   text_builder_version=self.service.index_config.text_builder_version)
        for question in ('ZX-0012', 'ELODIE MARTIN', record.document_id):
            hits = self.service.retrieve_candidates('C', question, mode='semantic')
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]['text'], record.value)
            self.assertEqual(hits[0]['passage_id'], str(record.id))
        self.assertEqual(self.service.retrieve_candidates('B', 'ZX-0012', mode='semantic'), [])
        # Le filtre s'applique également au stockage dense avant sa limite.
        hits = self.service.retrieve_candidates('C', 'Reference', mode='semantic', document_ids=[record.document_id])
        self.assertEqual(len(hits), 1)

    def test_semantic_excludes_unpublished_and_checks_source_before_reranking(self):
        job = self.wait(self.upload(content=pdf_bytes('Reference AB-0012.')).json()['job'])
        path = self.service.artifact_path / (job['document_id'] + '.json')
        artifact = json.loads(path.read_text())
        artifact['text'] = 'Texte remplace.'
        path.write_text(json.dumps(artifact))
        with patch('web.service.rewrite_question', return_value='AB-0012'), patch.object(self.service.llm, 'generate') as generate:
            with self.assertRaisesRegex(ValueError, 'texte source'):
                self.service.search_analysis('A', 'AB-0012', mode='semantic')
            generate.assert_not_called()
        path.unlink()
        self.assertEqual(self.service.retrieve_candidates('A', 'AB-0012', mode='semantic'), [])
        self.service.jobs.update(job['job_id'], status='review')
        path.write_text(json.dumps(artifact))
        self.assertEqual(self.service.retrieve_candidates('A', 'AB-0012', mode='semantic'), [])

    def test_http_returns_qwen_ranking_and_assessment(self):
        from test_reranking import candidates, proposal
        from reranking import PROMPT
        source=candidates()
        for item in source:item['dossier_id']='A'
        chosen=list(reversed(source[-5:]))
        self.service.llm.generate=lambda system,text,schema: Generation(content=json.dumps(proposal(chosen)))
        with patch.object(self.service,'retrieve_candidates',return_value=source) as retrieve:
            response=self.client.post('/api/dossiers/A/search',json={'question':'Question originale ?'})
        self.assertEqual(response.status_code,200,response.text)
        body=response.json()
        self.assertEqual(body['reranking']['status'],'applied')
        self.assertEqual(body['reranking']['candidate_count'],25)
        self.assertEqual(len(body['results']),5)
        self.assertEqual(body['results'][0]['passage_id'],'24')
        self.assertIsNotNone(body['assessment'])
        retrieve.assert_called_once_with('A','Question originale ?',self.service.rerank_candidates)

    def test_qwen_timeout_scales_with_candidates_sent_in_each_call(self):
        from config import OllamaConfig
        from ollama_client import OllamaClient
        from test_reranking import candidates, proposal

        self.service.llm = OllamaClient(OllamaConfig())
        for count, top_k, expected_timeouts in (
            (1, 1, [600.0]),
            (30, 1, [1035.0]),
            (30, 30, [765.0, 765.0, 675.0, 1035.0]),
        ):
            with self.subTest(count=count, top_k=top_k):
                timeouts = []

                def generate(client, system, text, schema):
                    timeouts.append(client.config.timeout_seconds)
                    data = json.loads(text)
                    chosen = data['candidates'][:data['select_count']]
                    if 'text' in chosen[0]:
                        result = proposal(chosen)
                    else:
                        result = {'selected': [item['passage_id'] for item in chosen]}
                    return Generation(content=json.dumps(result))

                with (patch.object(self.service, 'retrieve_candidates', return_value=candidates(count)),
                      patch.object(OllamaClient, 'generate', generate)):
                    response = self.client.post('/api/dossiers/A/search', json={
                        'question': 'Question ?', 'candidate_k': count, 'top_k': top_k,
                    })
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['reranking']['status'], 'applied')
                self.assertEqual(timeouts, expected_timeouts)

    def test_reranking_cache_requires_identical_verified_candidates(self):
        from test_reranking import candidates, proposal
        source=candidates()
        for item in source:item['dossier_id']='A'
        with patch.object(self.service,'retrieve_candidates',return_value=source), patch.object(self.service.llm,'generate',return_value=Generation(content=json.dumps(proposal(source[:5])))) as generate:
            first=self.service.search_analysis('A','Question ?')
            source[0]['score']-=.01
            second=self.service.search_analysis('A','Question ?')
            self.assertFalse(first['reranking']['cached'])
            self.assertTrue(second['reranking']['cached'])
            self.assertEqual(second['results'][0]['score'],source[0]['score'])
            self.assertEqual(generate.call_count,1)
            source[0]['text']+=' Source modifiée.'
            self.service.search_analysis('A','Question ?')
            self.assertEqual(generate.call_count,2)

    def test_http_search_limits_and_cache_vary_with_selection(self):
        from test_reranking import candidates, proposal
        source = candidates(100)
        def retrieve(dossier, question, count, **options):
            return source[:count]
        def generate(system, text, schema):
            data = json.loads(text)
            chosen = data['candidates'][:data['select_count']]
            if 'text' not in chosen[0]:
                return Generation(content=json.dumps(dict(selected=[item['passage_id'] for item in chosen],
                                                          coverage='direct')))
            return Generation(content=json.dumps(proposal(chosen)))
        with patch.object(self.service, 'retrieve_candidates', side_effect=retrieve) as retrieval, \
             patch.object(self.service.llm, 'generate', side_effect=generate):
            for count, limit in [(100, 100), (100, 1), (1, 100)]:
                with self.subTest(count=count, limit=limit):
                    response = self.client.post('/api/dossiers/A/search', json={
                        'question': 'Question ?', 'candidate_k': count, 'top_k': limit})
                    self.assertEqual(response.status_code, 200, response.text)
                    body = response.json()
                    self.assertEqual(body['reranking']['status'], 'applied')
                    self.assertFalse(body['reranking']['cached'])
                    self.assertEqual(len(body['results']), min(count, limit))
                    self.assertEqual(body['reranking']['candidate_count'], count)
                    retrieval.assert_called_with('A', 'Question ?', count)
            cached = self.client.post('/api/dossiers/A/search', json={
                'question': 'Question ?', 'candidate_k': 1, 'top_k': 100})
            self.assertTrue(cached.json()['reranking']['cached'])

    def test_http_search_rejects_invalid_counts(self):
        for field in ('candidate_k', 'top_k'):
            for value in (0, 101, 2.5, True):
                with self.subTest(field=field, value=value):
                    response = self.client.post('/api/dossiers/A/search', json={
                        'question': 'Question ?', field: value})
                    self.assertEqual(response.status_code, 422, response.text)

    def test_upload_validation_and_no_text_pdf(self):
        bad = self.client.post('/api/dossiers/A/imports', files={'file': ('bad.pdf', b'not a pdf')})
        self.assertEqual(bad.status_code, 415)
        missing = self.upload('UNKNOWN')
        self.assertEqual(missing.status_code, 404)
        # Un PDF sans texte part à l'OCR ; ici le serveur OCR est injoignable.
        with self.assertLogs('web.service', level='WARNING'):
            blank = self.wait(self.upload(content=pdf_bytes('')).json()['job'])
        self.assertEqual(blank['status'], 'error')
        self.assertIn('OCR', blank['error'])
        self.assertEqual(self.client.post('/api/dossiers/A/search', json={'question': 'Lina'}).json()['results'], [])
        self.assertEqual(self.client.post('/api/dossiers/A/search', json={'question': '  '}).status_code, 422)
        self.assertEqual(self.client.post('/api/dossiers/A/search', json={'question': 'x'}, headers={'Origin': 'https://example.org'}).status_code, 403)
        self.assertEqual(self.client.get('/api/dossiers/A/documents/..%2F..%2Fetc%2Fpasswd/file').status_code, 404)

    def test_pdf_with_a_page_without_text_can_be_indexed_without_its_ocr(self):
        content = pdf_bytes('Lina a ete vue pres du hangar.', '', 'Elle portait un sac rouge.')
        extracted = extract_pdf(BytesIO(content))
        self.assertEqual(extracted.empty_pages, [2])
        start = extracted.text.index('Elle portait')
        self.assertEqual(extracted.page_range(start, start + 10), (3, 3))
        self.assertEqual([p.start == p.end for p in extracted.pages], [False, True, False])
        # L'OCR de la page 2 échoue (serveur injoignable) : les pages numériques restent indexables.
        with self.assertLogs('web.service', level='WARNING'):
            job = self.wait(self.upload(content=content).json()['job'])
        self.assertEqual(job['status'], 'error', job)
        self.assertEqual(self.client.post(f'/api/jobs/{job["job_id"]}/index-partial').status_code, 202)
        job = self.wait(job)
        self.assertEqual(job['status'], 'done', job)
        self.assertEqual(job['page_count'], 3)
        self.assertIn('1 page(s) sans texte (2)', job['warning'])

    def test_pdf_over_the_page_limit_is_refused_before_queueing(self):
        with patch('text_extraction.MAX_DOCUMENT_PAGES', 1):
            response = self.upload(content=pdf_bytes('Un', 'Deux'))
        self.assertEqual(response.status_code, 415, response.text)
        self.assertIn('entre 1 et 1 pages', response.json()['detail'])
        self.assertEqual(self.service.jobs.documents('A'), {})

    def test_truncated_segmentation_is_indexed_with_an_exact_warning(self):
        class Truncated:
            def generate(self, system_prompt, text, schema):
                raise GenerationError('truncated', 'Génération interrompue avant la fin.')
        self.service.llm = Truncated()
        job = self.wait(self.upload().json()['job'])
        self.assertEqual(job['status'], 'done', job)
        self.assertIn('limite de génération', job['warning'])
        self.assertNotIn('tunnel', job['warning'])

    def test_interrupted_tasks_survive_restart_and_can_retry(self):
        self.service.jobs.create('interrupted', 'doc-unused', 'A', 'digest-unused', 'test.pdf')
        from web.jobs import JobRepository
        repository = JobRepository(self.service.jobs.path)
        self.assertEqual(repository.get('interrupted')['status'], 'error')

    def test_document_absent_from_active_generation_can_be_reimported(self):
        job = self.wait(self.upload().json()['job'])
        artifact = self.service.artifact_path / (job['document_id'] + '.json')
        artifact.rename(artifact.with_suffix('.backup'))
        document = self.client.get('/api/dossiers/A/documents').json()[0]
        self.assertEqual(document['status'], 'not_indexed')
        self.assertEqual(self.client.post('/api/dossiers/A/search', json={'question': 'Lina'}).json()['results'], [])
        retried = self.wait(self.upload().json()['job'])
        self.assertEqual(retried['document_id'], job['document_id'])
        self.assertEqual(retried['status'], 'done')

    def test_partial_index_never_becomes_searchable(self):
        add = self.service.passages.add
        def fail_after_write(passages, encoder):
            add(passages, encoder)
            raise ValueError('Publication interrompue.')
        with patch.object(self.service.passages, 'add', side_effect=fail_after_write):
            with self.assertLogs('web.service', level='ERROR'):
                job = self.wait(self.upload().json()['job'])
        self.assertEqual(job['status'], 'error')
        self.assertEqual(self.client.post('/api/dossiers/A/search', json={'question': 'Lina'}).json()['results'], [])
        retried = self.wait(self.upload().json()['job'])
        self.assertEqual(retried['job_id'], job['job_id'])
        self.assertEqual(retried['document_id'], job['document_id'])
        self.assertEqual(retried['status'], 'done')

    def test_persistent_passages_survive_service_restart(self):
        options = dict(catalog_path=self.catalog, data_path=self.root / 'persistent',
                       vector_path=self.root / 'vectors', embedder=self.encoder, llm=ExactLLM())
        service = WebService(**options)
        try:
            job = service.submit('A', 'persistant.pdf', pdf_bytes('Texte conserve apres redemarrage.'))['job']
            service.executor.shutdown(wait=True)
            self.assertEqual(service.jobs.get(job['job_id'])['status'], 'done')
        finally:
            service.close()
        service = WebService(**options)
        try:
            hits = service.search('A', 'Texte conserve', 5)
            self.assertTrue(hits)
            self.assertEqual(hits[0]['document_id'], job['document_id'])
            self.assertEqual(service.jobs.get(job['job_id'])['status'], 'done')
        finally:
            service.close()

    def test_invalid_segmentation_has_visible_exact_fallback(self):
        with patch.object(self.service.llm, 'generate', return_value=Generation(content='{"passages":[{"title":"Inventé","text":"Ce texte ne vient pas de la source."}]}')):
            job = self.wait(self.upload().json()['job'])
        self.assertEqual(job['status'], 'done')
        self.assertIn('indisponible', job['warning'])
        artifact = self.service.artifact('A', job['document_id'])
        self.assertEqual(artifact['segmentation']['document']['status'], 'fallback')
        for p in artifact['passages']:
            self.assertEqual(p['text'], artifact['text'][p['start']:p['end']])

    def test_page_provenance_and_token_splitting(self):
        path = self.root / 'pages.pdf'
        path.write_bytes(pdf_bytes('Premier temoignage.', 'Rectification de la date.'))
        extracted = extract_pdf(path)
        second = extracted.text.index('Rectification')
        self.assertEqual(extracted.page_range(second, len(extracted.text)), (2, 2))
        self.assertEqual(extracted.page_range(second - 2, len(extracted.text)), (2, 2))
        self.assertEqual(extracted.page_range(0, len(extracted.text)), (1, 2))
        text = ' '.join(['mot'] * 35)
        spans = self.encoder.document_spans(text)
        self.assertGreater(len(spans), 1)
        self.assertEqual(''.join(text[a:b] for a, b in spans), text)
        self.encoder.embed_documents([text[a:b] for a, b in spans])

    def test_source_alignment_restores_separators_but_never_rewrites(self):
        source = 'Titre\nTexte original.\n\nAutre sujet.\n'
        response = json.dumps({'passages': [{'title': 'Sujet', 'text': 'Titre\nTexte original.'}, {'title': 'Autre', 'text': 'Autre sujet.'}]})
        passages = validate_source_alignment(source, response)
        self.assertEqual(''.join(p.text for p in passages), source)
        for text in ['Texte inventé.', 'Titre\nTexte original.']:
            with self.assertRaises(SegmentationValidationError):
                validate_source_alignment(source, json.dumps({'passages': [{'title': 'Sujet', 'text': text}]}))


if __name__ == '__main__':
    unittest.main()
