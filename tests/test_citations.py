import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'src'), str(ROOT / 'src' / 'web')]

from segmentation_schemas import Generation, GenerationError  # noqa: E402
from web.document_analysis import FIDELITY_PROMPT, approximate_span, check_fidelity, citation_span  # noqa: E402

OCR = ('Me presento a denunciar la desaparición de mi hijo. El dia 14 de marzo del afio 2021, '
       'siendo aproximadamente las 10:00 de lamañane; mi hijo llego:a casa:de mi madre la cual se úbica en la '
       'calle de los Olivos- - número 12, y la familla le esfuvimos marcando a mi iljo. ' + 'contexto ' * 40)


class CitationTests(unittest.TestCase):
    def test_a_quote_cleaned_from_ocr_noise_is_located_in_the_source(self):
        quote = ('El dia 14 de marzo del año 2021, siendo aproximadamente las 10:00 de lamañane; mi hijo llego a '
                 'casa de mi madre la cual se úbica en la calle de los Olivos número 12')
        span = citation_span(OCR, quote)
        self.assertIsNotNone(span)
        located = OCR[span[0]:span[1]]
        self.assertTrue(located.startswith('El dia 14 de marzo del afio 2021'))
        self.assertTrue(located.endswith('número 12'))

    def test_a_paraphrase_or_another_passage_is_rejected(self):
        self.assertIsNone(citation_span(OCR, 'El 14 de marzo, mi hijo visitó a su abuela en la calle de los Olivos.'))
        self.assertIsNone(citation_span(OCR, 'El dia 15 de abril del año 2021 mi hijo salió de Puebla hacia Orizaba con su pareja'))

    def test_a_short_or_repeated_quote_is_not_approximated(self):
        self.assertIsNone(approximate_span(OCR, 'del año 2022'))
        twice = 'la familia le estuvimos marcando a mi hijo sin respuesta. ' * 2 + 'otro texto ' * 10
        self.assertIsNone(approximate_span(twice, 'la familla le estuvimos marcando a mi hijo sin respuesta'))



class FidelityTests(unittest.TestCase):
    def client(self, content=None, error=None):
        calls = []

        class Client:
            def generate(self, prompt, payload, schema):
                calls.append((prompt, json.loads(payload), schema))
                if error:
                    raise error
                return Generation(content=json.dumps(content))
        return Client(), calls

    def test_a_wrong_attribution_is_corrected_and_an_unfounded_finding_removed(self):
        client, calls = self.client({'verdicts': [
            dict(candidate=0, error='', verdict='faithful', description=''),
            dict(candidate=1, error="La déclarante est la mère, pas le père.", verdict='corrected',
                 description="La mère d'Mateo déclare qu'il est parti de Puebla."),
            dict(candidate=2, error='Aucun registre de ce fait.', verdict='unfounded', description='')]})
        findings = {0: ('La grand-mère a reçu une photo.', 'mi madre recibió una foto'),
                    1: ("Le père d'Mateo déclare qu'il est parti de Puebla.", 'mi hijo salió de Puebla'),
                    2: ('Mateo a été arrêté.', 'mi hijo salió de Puebla')}
        kept = check_fidelity(client, 'Comparece la C. ROSA, madre…', 'fr', findings)
        self.assertEqual(kept, {0: 'La grand-mère a reçu une photo.', 1: "La mère d'Mateo déclare qu'il est parti de Puebla."})
        prompt, payload, schema = calls[0]
        self.assertTrue(prompt.startswith(FIDELITY_PROMPT))
        self.assertIn('Output language: French. Write every finding description in French', prompt)
        self.assertEqual(payload['text'], 'Comparece la C. ROSA, madre…')
        self.assertEqual(schema['$defs']['FidelityVerdict']['properties']['candidate']['enum'], [0, 1, 2])

    def test_a_refused_check_keeps_every_description(self):
        findings = {3: ('Constat.', 'cita')}
        client, _ = self.client(error=GenerationError('timeout', 'délai dépassé'))
        self.assertEqual(check_fidelity(client, 'texte', 'fr', findings), {3: 'Constat.'})
        client, _ = self.client({'verdicts': 'illisible'})
        self.assertEqual(check_fidelity(client, 'texte', 'fr', findings), {3: 'Constat.'})
        self.assertEqual(check_fidelity(client, 'texte', 'fr', {}), {})


if __name__ == '__main__':
    unittest.main()
