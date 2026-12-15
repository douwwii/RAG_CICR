import json
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))

import qwen_priority
import reranking
from qwen_priority import Background, search, searching
from reranking import SUPERSEDED, rerank
from segmentation_schemas import Generation
from test_reranking import candidates, proposal


class SearchPriorityTests(unittest.TestCase):
    def test_preparation_waits_for_a_running_search_then_resumes(self):
        inner = Mock()
        inner.generate.return_value = Generation(content='{}')
        prepared = threading.Event()
        def prepare():
            Background(inner).generate('Consigne', 'Texte', {})
            prepared.set()
        with search():
            worker = threading.Thread(target=prepare)
            worker.start()
            self.assertFalse(prepared.wait(0.3))
            inner.generate.assert_not_called()
        self.assertTrue(prepared.wait(3))
        worker.join()
        inner.generate.assert_called_once_with('Consigne', 'Texte', {})
        self.assertFalse(searching())

    def test_preparation_is_not_delayed_without_search(self):
        inner = Mock()
        inner.generate.return_value = Generation(content='{}')
        started = time.monotonic()
        Background(inner).generate('Consigne', 'Texte', {})
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertIs(Background(inner).config, inner.config)

    def test_a_new_search_asks_the_previous_one_to_stop(self):
        with search() as first:
            self.assertFalse(first.is_set())
            with search() as second:
                self.assertTrue(first.is_set())
                self.assertFalse(second.is_set())
                self.assertTrue(searching())
        self.assertFalse(searching())
        self.assertIsNone(qwen_priority._latest)

    def test_superseded_reranking_stops_before_calling_qwen(self):
        client = Mock()
        result = rerank(client, 'Question ?', candidates(3), should_stop=lambda: True)
        client.generate.assert_not_called()
        self.assertEqual(result['reranking']['status'], 'fallback')
        self.assertEqual(result['reranking']['failure_reason'], SUPERSEDED)

    def test_search_waiting_for_the_reranker_leaves_when_superseded(self):
        client = Mock()
        reranking._GATE.acquire()
        try:
            stop = threading.Event()
            threading.Timer(0.2, stop.set).start()
            started = time.monotonic()
            result = rerank(client, 'Question ?', candidates(3), should_stop=stop.is_set)
            self.assertLess(time.monotonic() - started, 3)
        finally:
            reranking._GATE.release()
        client.generate.assert_not_called()
        self.assertEqual(result['reranking']['failure_reason'], SUPERSEDED)

    def test_search_waits_for_the_reranker_instead_of_giving_up_after_five_seconds(self):
        source = candidates(2)
        client = Mock()
        client.generate.return_value = Generation(content=json.dumps(proposal(source)))
        reranking._GATE.acquire()
        threading.Timer(1.5, reranking._GATE.release).start()
        result = rerank(client, 'Question ?', source)
        self.assertEqual(result['reranking']['status'], 'applied')


class ServicePriorityTests(unittest.TestCase):
    def test_analysed_search_holds_priority_and_quick_search_does_not(self):
        from web.service import WebService
        seen = []
        def fake_rerank(client, question, items, **options):
            seen.append((searching(), options['should_stop']()))
            return dict(results=[], assessment=None, reranking=dict(status='applied'))
        service = Mock(spec=WebService)
        service._search_analysis.side_effect = lambda *args, **options: (
            fake_rerank(None, None, [], should_stop=options['should_stop']) if 'should_stop' in options else
            seen.append((searching(), None)))
        WebService.search_analysis(service, 'A', 'Question ?')
        WebService.search_analysis(service, 'A', 'Question ?', analysis=False)
        WebService.search_analysis(service, 'A', 'Terme', mode='exact')
        self.assertEqual(seen, [(True, False), (False, None), (False, None)])
        self.assertNotIn('should_stop', service._search_analysis.call_args_list[1].kwargs)


if __name__ == '__main__':
    unittest.main()
