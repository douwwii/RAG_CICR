"""Conservation, chevauchement, reprise et ingestion PDF longue sans LLM distant."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from qdrant_client import QdrantClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from passage_index import PassageIndex
from long_segmentation import segment_long_document
from schemas import DocumentMetadata
from segmentation_schemas import Generation, GenerationError
from ingestion import ingest_pdf
from pdf_extraction import extract_pdf
from test_web import pdf_bytes, TestModel
from test_embeddings import make_embedder
from config import MAX_DOCUMENT_CHARACTERS, MAX_DOCUMENT_PAGES
from text_extraction import InvalidUpload, decode_text, inspect_upload
from unittest.mock import patch


class Client:
    def __init__(self, fail=None, truncate=None):
        self.inputs = []
        self.fail = fail
        self.truncate = truncate

    def generate(self, prompt, text, schema):
        self.inputs.append(text)
        if len(self.inputs) == self.fail:
            raise GenerationError('connection', 'Coupure simulée')
        if len(self.inputs) == self.truncate:
            raise GenerationError('truncated', 'Génération interrompue avant la fin.',
                                  Generation(content='{"passages":[{"title":"Sujet","text":"Information'))
        return Generation(content=json.dumps({'passages': [
            {'title': 'Sujet', 'text': line} for line in text.splitlines(keepends=True) if line]}))


class LongDocumentTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = DocumentMetadata(document_id='LONG', dossier_id='A', source_kind='pdf', source_path='test.pdf')
        self.text = ''.join(f'Information {i} : identité incertaine, pas de confirmation.\n' for i in range(700))

    def run_document(self, client, text=None, prompt='Découper'):
        return segment_long_document(text or self.text, self.source, client, prompt=prompt,
            prompt_version='test', checkpoint_dir=self.root/'checkpoints', progress=lambda _: None)

    def assert_exact(self, run, text):
        self.assertEqual(''.join(p.text for p in run.document.passages), text)
        for p in run.document.passages:
            self.assertEqual(p.text, text[p.start:p.end])
        self.assertTrue(all(a.end == b.start for a,b in zip(run.document.passages,run.document.passages[1:])))

    def test_overlap_complete_coverage_and_cache_invalidation(self):
        client = Client()
        run = self.run_document(client)
        self.assert_exact(run, self.text)
        self.assertGreater(len(client.inputs), 4)
        self.assertTrue(all(len(t) <= 8000 for t in client.inputs))
        self.assertIn(client.inputs[0][-500:], client.inputs[1])
        cached = Client()
        self.assert_exact(self.run_document(cached), self.text)
        self.assertEqual(cached.inputs, [])
        changed = Client()
        self.run_document(changed, prompt='Autre prompt')
        self.assertGreater(len(changed.inputs), 4)

    def test_resume_after_transport_failure_and_corrupt_checkpoint(self):
        client = Client(fail=3)
        with self.assertRaisesRegex(ValueError, 'reprendre'):
            self.run_document(client)
        resumed = Client()
        self.assert_exact(self.run_document(resumed), self.text)
        self.assertNotIn(client.inputs[0], resumed.inputs)
        checkpoint = next((self.root/'checkpoints').rglob('0.json'))
        checkpoint.write_text('invalide')
        repaired = Client()
        self.assert_exact(self.run_document(repaired), self.text)
        self.assertEqual(len(repaired.inputs), 1)

    def test_truncated_window_falls_back_alone_and_is_not_a_transport_failure(self):
        client = Client(truncate=2)
        run = self.run_document(client)
        self.assert_exact(run, self.text)
        self.assertEqual(run.document.status, 'fallback')
        self.assertIn('truncated', [a.error for a in run.attempts])
        titles = [p.title for p in run.document.passages]
        self.assertIn('Extrait du document', titles)
        self.assertGreater(titles.count('Sujet'), len(titles) // 2)
        # Le repli est conservé : un réimport ne relance pas une génération qui échouerait pareil.
        resumed = Client()
        self.assertEqual(self.run_document(resumed), run)
        self.assertEqual(resumed.inputs, [])

    def test_truncated_window_gives_an_exact_import_warning(self):
        path = self.root/'long.pdf'
        path.write_bytes(pdf_bytes(*[('Page %s. ' % i) + 'Identite incertaine. '*20 for i in range(40)]))
        encoder, _ = make_embedder(model=TestModel())
        database = QdrantClient(':memory:')
        self.addCleanup(database.close)
        artifact = self.root/'artifact.json'
        # Troncature d'une recopie : la méthode par recopie doit être demandée explicitement.
        with patch.dict(os.environ, {'SPOC_SEGMENTATION': 'copy'}):
            pages, count, warning = ingest_pdf(path, self.source, Client(truncate=2), encoder,
                                               PassageIndex(database), artifact, lambda _: None)
        self.assertEqual(pages, 40)
        self.assertIn('limite de génération', warning)
        self.assertNotIn('tunnel', warning)
        saved = json.loads(artifact.read_text())
        self.assertEqual(''.join(p['text'] for p in saved['segmentation']['document']['passages']), saved['text'])
        self.assertTrue({'Sujet', 'Extrait du document'} <= {p['title'] for p in saved['passages']})

    def test_no_sentence_separator_or_multilingual_text_is_lost(self):
        for text in ['字'*28000, ('مرحبا. Identité non confirmée。\n'*1200)]:
            self.assert_exact(self.run_document(Client(), text), text)

    def test_long_pdf_ingestion_retains_pages_and_token_safe_spans(self):
        path = self.root/'long.pdf'
        path.write_bytes(pdf_bytes(*[('Page %s. ' % i) + 'Identite incertaine. '*20 for i in range(120)]))
        extracted = extract_pdf(path)
        self.assertGreater(len(extracted.text), 24000)
        encoder, _ = make_embedder(model=TestModel())
        database = QdrantClient(':memory:')
        self.addCleanup(database.close)
        store = PassageIndex(database)
        batches = []
        original_encode = encoder.embed_documents
        def encode(texts):
            batches.append(len(texts))
            return original_encode(texts)
        encoder.embed_documents = encode
        class Index:
            def add(_, passages, embedder):
                for p in passages:
                    self.assertEqual(p.text, extracted.text[p.start:p.end])
                    self.assertEqual((p.page_start,p.page_end), extracted.page_range(p.start,p.end))
                    embedder._check_texts([p.text], embedder.profile.document_prompt)
                store.add(passages, embedder)
        artifact = self.root/'artifact.json'
        pages, count, warning = ingest_pdf(path, self.source, Client(), encoder, Index(), artifact, lambda _:None, coherent=True)
        self.assertEqual(pages, 120)
        self.assertGreater(count, 100)
        self.assertEqual(database.count(store.collection).count, count)
        self.assertGreater(len(batches), 1)
        self.assertLessEqual(max(batches), 16)
        saved = json.loads(artifact.read_text())
        self.assertEqual(saved['text'], extracted.text)
        self.assertEqual(''.join(p['text'] for p in saved['segmentation']['document']['passages']), extracted.text)
        with self.assertRaises(ValueError):
            extract_pdf(path, max_pages=100)
        with self.assertRaises(ValueError):
            extract_pdf(path, max_characters=24000)

    def test_document_limits_exceed_a_1337_page_4_million_character_source(self):
        self.assertGreaterEqual(MAX_DOCUMENT_PAGES, 100_000)
        self.assertGreaterEqual(MAX_DOCUMENT_CHARACTERS, 10 * 4_350_512)
        path = self.root/'pages.pdf'
        path.write_bytes(pdf_bytes(*[f'Page {i}' for i in range(1001)]))
        self.assertEqual(len(extract_pdf(path).pages), 1001)
        with path.open('rb') as stream:
            self.assertEqual(inspect_upload('pages.pdf', stream), ('pdf', None))
        dense = self.root/'dense.pdf'
        dense.write_bytes(pdf_bytes(*['Identite incertaine. ' * 1000] * 100))
        self.assertGreater(len(extract_pdf(dense).text), 2_000_000)
        self.assertEqual(decode_text(('é' * 2_000_001).encode()), 'é' * 2_000_001)

    def test_unusable_pdf_is_refused_before_queueing(self):
        from pypdf import PdfReader, PdfWriter
        from io import BytesIO
        writer = PdfWriter(clone_from=PdfReader(BytesIO(pdf_bytes('Secret'))))
        writer.encrypt('motdepasse')
        encrypted = BytesIO()
        writer.write(encrypted)
        for content, message in [(encrypted.getvalue(), 'mot de passe'), (b'%PDF-1.4 tronque', 'illisible'),
                                 (pdf_bytes('Un', 'Deux', 'Trois'), 'entre 1 et 2 pages')]:
            with self.subTest(message=message), patch('text_extraction.MAX_DOCUMENT_PAGES', 2):
                with self.assertRaisesRegex(InvalidUpload, message):
                    inspect_upload('piece.pdf', BytesIO(content))
