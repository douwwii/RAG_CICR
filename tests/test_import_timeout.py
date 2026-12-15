"""Les imports attendent les modèles sans délai local, indépendamment de la recherche."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from config import OllamaConfig
from ollama_client import OllamaClient
from ingestion import ingest_pdf
from schemas import DocumentMetadata
import ocr

class ImportTimeoutTests(unittest.TestCase):
    def test_short_and_long_import_override_only_their_client_timeout(self):
        client = OllamaClient(OllamaConfig(timeout_seconds=1.0))
        source = DocumentMetadata(document_id='DOC', dossier_id='A', source_kind='pdf', source_path='source.pdf')
        for size, target in [(100, 'ingestion.segment_document'), (9000, 'long_segmentation.segment_long_document')]:
            with self.subTest(size=size), patch('ingestion.extract_pdf', return_value=Mock(text='a'*size)), patch(target, side_effect=RuntimeError('stop')) as segment:
                with self.assertRaisesRegex(RuntimeError, 'stop'):
                    ingest_pdf(Path('/unused/source.pdf'), source, client, Mock(), Mock(), Path('/unused/artifact.json'), lambda stage: None)
                self.assertIsNone(segment.call_args.args[2].config.timeout_seconds)
                self.assertEqual(client.config.timeout_seconds, 1.0)

    def test_ocr_client_only_bounds_the_server_silence(self):
        # Flux OCR : le délai porte sur l'attente de chaque morceau, jamais sur la durée de la réponse.
        self.assertEqual(ocr.client().config.timeout_seconds, ocr.SILENCE_SECONDS)
        self.assertEqual(ocr.client().config.num_predict, -1)
