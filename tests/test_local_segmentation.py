"""Couverture exacte et provenance du découpage texte indépendant du LLM."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from local_segmentation import segment_text
from schemas import DocumentMetadata


class LocalSegmentationTests(unittest.TestCase):
    def test_whitespace_unicode_and_long_unbroken_text_preserve_all_offsets(self):
        source = DocumentMetadata(document_id='D', dossier_id='A', source_kind='text', source_path='test.md')
        for text in ('\r\n' * 2000 + 'Élodie غير مؤكد。\r\n' * 300 + ' ' * 5000,
                     '字' * 20000, '# Titre\r\n\r\n' + 'Réserve importante.\r\n' * 3000):
            with self.subTest(length=len(text)):
                run = segment_text(text, source)
                passages = run.document.passages
                self.assertEqual(''.join(p.text for p in passages), text)
                self.assertEqual(passages[0].start, 0)
                self.assertEqual(passages[-1].end, len(text))
                self.assertTrue(all(a.end == b.start for a, b in zip(passages, passages[1:])))
                for passage in passages:
                    self.assertEqual(passage.text, text[passage.start:passage.end])
                    self.assertTrue(passage.text.strip())
                self.assertTrue(all(a.generation is None for a in run.attempts))
