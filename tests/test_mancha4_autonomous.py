"""Cycle de vie autonome et métriques, sans modèle ni accès distant."""
from pathlib import Path
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1]/'experiments/mancha4'
sys.path.insert(0, str(HERE))
import autonomous as runner
import autonomous_report as report


class AutonomousTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_exclusive_lock_and_stale_state(self):
        runner.write(self.directory/'status.json', dict(status='running',pid=123))
        self.assertEqual(runner.status(self.directory)['status'],'interrupted')
        with runner.run_lock(self.directory):
            self.assertTrue(runner.active(self.directory))
            with self.assertRaises(BlockingIOError):
                with runner.run_lock(self.directory):
                    pass
        self.assertFalse(runner.active(self.directory))

    def test_refuse_mixed_code_and_stages(self):
        with patch.object(runner,'fingerprint',return_value='first'), patch.object(runner,'model_identity',return_value={'qwen':'same'}):
            runner.prepare(self.directory,['reference'])
            runner.prepare(self.directory,['reference'])
            with self.assertRaises(ValueError):
                runner.prepare(self.directory,['ocr','reference'])
        with patch.object(runner,'fingerprint',return_value='changed'), patch.object(runner,'model_identity',return_value={'qwen':'same'}):
            with self.assertRaises(ValueError):
                runner.prepare(self.directory,['reference'])
        with patch.object(runner,'fingerprint',return_value='first'), patch.object(runner,'model_identity',return_value={'qwen':'changed'}):
            with self.assertRaises(ValueError):
                runner.prepare(self.directory,['reference'])

    def test_failed_ocr_does_not_skip_reference_or_final_report(self):
        with patch.object(runner,'preflight'), patch.object(runner,'prepare'), patch.object(runner,'execute',side_effect=[1,0,1]) as execute, patch.object(runner,'make_report') as generate:
            self.assertEqual(runner.run(self.directory,['ocr','reference','comparison']),1)
        state=runner.read(self.directory/'status.json')
        self.assertEqual(state['status'],'complete_with_errors')
        self.assertEqual(state['outcomes'],dict(ocr=1,reference=0,comparison=1))
        self.assertEqual(execute.call_count,3)
        self.assertEqual(generate.call_args.args[1]['status'],'complete_with_errors')
        self.assertFalse(runner.active(self.directory))

    def test_resume_skips_successful_stage(self):
        runner.write(self.directory/'status.json',dict(status='stopped',outcomes=dict(reference=0)))
        with patch.object(runner,'preflight'), patch.object(runner,'prepare'), patch.object(runner,'execute') as execute, patch.object(runner,'make_report'):
            self.assertEqual(runner.run(self.directory,['reference']),0)
        execute.assert_not_called()

    def test_stop_terminates_worker(self):
        children=[]
        popen=subprocess.Popen
        def track(*args,**kwargs):
            child=popen(*args,**kwargs);children.append(child);return child
        old=signal.signal(signal.SIGTERM,lambda signum,frame: (_ for _ in ()).throw(runner.Stopped()))
        timer=threading.Timer(.3,lambda: os.kill(os.getpid(),signal.SIGTERM))
        try:
            with (self.directory/'worker.log').open('w') as log, patch.object(runner.subprocess,'Popen',side_effect=track):
                timer.start()
                with self.assertRaises(runner.Stopped):
                    runner.execute([sys.executable,'-c','import time; time.sleep(20)'],log,os.environ.copy())
            self.assertIsNotNone(children[0].poll())
        finally:
            timer.cancel();timer.join();signal.signal(signal.SIGTERM,old)

    def test_detached_worker_survives_launcher_exit(self):
        marker=self.directory/'finished'
        code='import subprocess,sys; subprocess.Popen([sys.executable,"-c",sys.argv[1]],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)'
        worker=f'import time; from pathlib import Path; time.sleep(.1); Path({str(marker)!r}).write_text("done")'
        subprocess.run([sys.executable,'-c',code,worker],check=True)
        for _ in range(50):
            if marker.exists():break
            __import__('time').sleep(.02)
        self.assertEqual(marker.read_text(),'done')

    def test_report_empty_and_no_hardcoded_claims(self):
        report.generate(self.directory,dict(status='stopped'))
        data=runner.read(self.directory/'report/summary.json')
        self.assertEqual(data['branches']['reference']['completed'],0)
        text=(self.directory/'report/benchmark.html').read_text()
        self.assertIn('0/250',text)
        self.assertNotIn('8 recherches',text)
        self.assertNotIn('six validées',text)

    def test_page_metrics_and_unanswerable_cohort(self):
        artifact=dict(text='alpha\nbeta',pages=[dict(page=1,start=0,end=6),dict(page=2,start=6,end=10)],
                      passages=[dict(passage_id='p',text='alpha\nbeta',start=0,end=10)])
        row=dict(results=[dict(passage_id='p')],candidates=[dict(passage_id='p')])
        case=dict(answerability='supported',evidence_groups=[[dict(pages=[2],quote='beta')]])
        self.assertEqual(report.metrics(row,case,artifact)['coverage5'],True)
        case['evidence_groups'][0][0]['pages']=[1]
        self.assertEqual(report.metrics(row,case,artifact)['coverage5'],False)
        values=report.summarize([dict(id='ES99',variant='semantic_full',seconds=1,measured=None)])
        self.assertEqual(values[0]['scored'],0)
        self.assertIsNone(values[0]['coverage5'])


if __name__=='__main__': unittest.main()
