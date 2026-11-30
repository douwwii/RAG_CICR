"""Lancement autonome du banc Mancha 4 (Linux/Unix, bibliothèque standard)."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import importlib.util
import importlib.metadata
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from urllib.request import urlopen
from urllib.error import URLError

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEFAULT_RUN = HERE / 'runs' / 'default'


def read(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def write(path, value):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temporary.replace(path)


def now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def run_lock(directory):
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / 'run.lock').open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def active(directory):
    try:
        with run_lock(directory):
            return False
    except BlockingIOError:
        return True


def fingerprint():
    # Inclut aussi le travail non commité ; aucune lecture des corpus hors sources du banc.
    paths = sorted((ROOT / 'src').rglob('*.py'))
    paths += sorted((ROOT / 'prompts').rglob('*.txt'))
    paths += sorted(HERE.glob('*.py')) + [HERE / 'questions-full.json',
        ROOT / 'requirements.txt', ROOT / 'requirements-web.txt',
        ROOT.parent / 'transcription.md', ROOT.parent / 'Mancha 4.pdf']
    digest = hashlib.sha256()
    for path in paths:
        digest.update(str(path).encode())
        digest.update(path.read_bytes())
    for name in ['SPOC_OLLAMA_URL', 'SPOC_OLLAMA_MODEL', 'SPOC_OCR_URL', 'SPOC_OCR_MODEL', 'SPOC_RERANK_CANDIDATES']:
        digest.update((name + '=' + os.environ.get(name, '')).encode())
    for package in ['qdrant-client', 'sentence-transformers', 'transformers', 'tokenizers', 'torch', 'pydantic', 'pypdf', 'numpy', 'fastapi']:
        digest.update((package + '=' + importlib.metadata.version(package)).encode())
    return digest.hexdigest()


def model_identity(stages):
    configurations = [('qwen', os.environ.get('SPOC_OLLAMA_URL', 'http://127.0.0.1:11435'),
                       os.environ.get('SPOC_OLLAMA_MODEL', 'qwen3.8:27b-mlx'))]
    if 'ocr' in stages:
        configurations.append(('ocr', os.environ.get('SPOC_OCR_URL', 'http://127.0.0.1:11435'),
                               os.environ.get('SPOC_OCR_MODEL', 'inkling-2-mini:26b-a5b-nvfp4')))
    result = {}
    for role, url, model in configurations:
        try:
            with urlopen(url.rstrip('/') + '/api/tags', timeout=5) as response:
                models = {m['name']:m.get('digest') for m in json.load(response)['models']}
        except (OSError, ValueError, KeyError) as exc:
            raise ValueError(f'Service {role} inaccessible : vérifier le serveur et le tunnel SSH.') from exc
        if not models.get(model):
            raise ValueError(f'Modèle {role} absent : {model}')
        result[role] = dict(model=model, digest=models[model])
    return result


def prepare(directory, stages):
    models = model_identity(stages)
    current = hashlib.sha256((fingerprint() + json.dumps(models, sort_keys=True)).encode()).hexdigest()
    manifest = read(directory / 'run.json')
    if manifest and (manifest['fingerprint'] != current or manifest['stages'] != stages):
        raise ValueError('Code, données ou configuration modifiés : choisir un nouveau --run-dir pour éviter de mélanger les mesures.')
    if not manifest:
        manifest = dict(created=now(), fingerprint=current, stages=stages, models=models)
        write(directory / 'run.json', manifest)
    return manifest


def preflight():
    for path in [ROOT.parent / 'Mancha 4.pdf', ROOT.parent / 'transcription.md', HERE / 'questions-full.json']:
        if not path.is_file():
            raise ValueError(f'Source requise absente : {path}')
    for module in ['qdrant_client', 'sentence_transformers', 'pypdf', 'fastapi']:
        if importlib.util.find_spec(module) is None:
            raise ValueError(f'Dépendance absente : {module}. Utiliser le Python .venv du projet.')
    if not __import__('shutil').which('pdftoppm'):
        raise ValueError('Poppler (pdftoppm) est requis pour les scans.')
    cases = read(HERE / 'questions-full.json')['cases']
    if len(cases) != 50 or len({c['id'] for c in cases}) != 50:
        raise ValueError('Le jeu doit contenir 50 identifiants distincts.')


class Stopped(Exception):
    pass


def execute(command, log, env):
    """Chaque travailleur a son groupe ; l'arrêt ne touche pas le terminal utilisateur."""
    child = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=log,
                             stdin=subprocess.DEVNULL, start_new_session=True)
    try:
        return child.wait()
    finally:
        if child.poll() is None:
            os.killpg(child.pid, signal.SIGTERM)
            try:
                child.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()


def make_report(directory, state):
    # Import tardif : status/stop/start n'ont pas à charger les modèles ou Qdrant.
    from autonomous_report import generate
    generate(directory, state)


def run(directory, stages):
    with run_lock(directory):
        preflight()
        prepare(directory, stages)
        previous = read(directory / 'status.json', {})
        outcomes = previous.get('outcomes', {})
        state = dict(status='running', pid=os.getpid(), started=now(), outcomes=outcomes)
        write(directory / 'status.json', state)
        make_report(directory, state)
        old_handlers = {}
        def interrupt(signum, frame):
            raise Stopped()
        for signum in [signal.SIGTERM, signal.SIGINT]:
            old_handlers[signum] = signal.signal(signum, interrupt)
        try:
            for stage in stages:
                if outcomes.get(stage) == 0:
                    continue
                state.update(stage=stage, updated=now())
                write(directory / 'status.json', state)
                reference = stage == 'reference'
                destination = directory / ('reference' if reference else 'ocr')
                destination.mkdir(exist_ok=True)
                env = os.environ | {'HF_HUB_OFFLINE': '1', 'MANCHA4_OUTPUT_DIR': str(destination)}
                script = 'compare_ocr.py' if stage == 'comparison' else 'full_pipeline.py'
                command = [sys.executable, '-u', str(HERE / script)] + (['--reference'] if reference else [])
                with (directory / f'{stage}.log').open('a') as log:
                    log.write(f'\nSTART {now()}\n'); log.flush()
                    outcomes[stage] = execute(command, log, env)
                # Une panne OCR ne doit pas masquer les résultats de la branche référence.
                state.update(updated=now())
                write(directory / 'status.json', state)
                make_report(directory, state)
            state['status'] = 'complete' if all(code == 0 for code in outcomes.values()) else 'complete_with_errors'
        except Stopped:
            state['status'] = 'stopped'
        except Exception as exc:
            state.update(status='error', error=str(exc))
        finally:
            state['ended'] = now()
            write(directory / 'status.json', state)
            try:
                make_report(directory, state)
            except Exception as exc:
                state.update(report_error=str(exc))
                write(directory / 'status.json', state)
            for signum, handler in old_handlers.items():
                signal.signal(signum, handler)
        return 0 if state['status'] == 'complete' else 1


def status(directory):
    state = read(directory / 'status.json', {'status': 'not_started'})
    state['active'] = active(directory)
    if state['status'] == 'running' and not state['active']:
        state['status'] = 'interrupted'
    for branch in ['reference', 'ocr']:
        progress = read(directory / branch / 'progress.json')
        if progress:
            state[branch] = progress
    import sqlite3
    for branch in ['reference', 'ocr']:
        jobs = directory / branch / 'files' / 'jobs.sqlite'
        if jobs.exists():
            with sqlite3.connect(jobs.as_uri()+'?mode=ro', uri=True) as database:
                row = database.execute('SELECT status, stage FROM jobs ORDER BY created_at DESC LIMIT 1').fetchone()
            if row:
                state[branch + '_ingestion'] = dict(status=row[0], stage=row[1])
    state['report'] = str(directory / 'report' / 'benchmark.html')
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['start', 'run', 'status', 'stop', 'check'], nargs='?', default='start')
    parser.add_argument('--run-dir', type=Path, default=DEFAULT_RUN)
    parser.add_argument('--reference-only', action='store_true', help='Recherche sur transcription fournie, sans retester les OCR.')
    args = parser.parse_args()
    directory = args.run_dir.expanduser().resolve()
    stages = ['reference'] if args.reference_only else ['ocr', 'reference', 'comparison']
    try:
        if args.action == 'check':
            preflight()
            print('Prérequis locaux vérifiés. Aucun calcul ni appel distant lancé.')
        elif args.action == 'status':
            print(json.dumps(status(directory), ensure_ascii=False, indent=2))
        elif args.action == 'stop':
            if not active(directory):
                print('Aucun benchmark actif dans ce répertoire.')
            else:
                state = read(directory / 'status.json')
                pid = state['pid']
                # Empêche de signaler un PID réutilisé ou un autre processus.
                command = Path(f'/proc/{pid}/cmdline').read_bytes()
                if str(Path(__file__).resolve()).encode() not in command:
                    raise ValueError('Le PID ne correspond pas au superviseur ; aucun signal envoyé.')
                os.kill(pid, signal.SIGTERM)
                print('Arrêt demandé ; résultats et checkpoints conservés.')
        elif args.action == 'run':
            return run(directory, stages)
        else:
            if active(directory):
                print('Benchmark déjà actif. Utiliser la commande status.')
                return 0
            preflight()
            prepare(directory, stages)
            command = [sys.executable, '-u', str(Path(__file__).resolve()), 'run', '--run-dir', str(directory)]
            if args.reference_only:
                command.append('--reference-only')
            with (directory / 'supervisor.log').open('a') as log:
                child = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=log,
                    stdin=subprocess.DEVNULL, start_new_session=True)
            # Les erreurs précoces (verrou, prérequis) restent visibles au lancement.
            time.sleep(.3)
            if child.poll() is not None and child.returncode:
                raise ValueError(f'Échec du lancement : consulter {directory / "supervisor.log"}')
            print(f'Benchmark autonome lancé (PID {child.pid}).\nRésultats : {directory / "report"}\nÉtat : {directory / "status.json"}')
        return 0
    except (ValueError, BlockingIOError, OSError) as exc:
        print(str(exc), file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
