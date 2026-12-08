"""Ingestion chronométrée d'un banc fonctionnel par l'API locale de Sillage.

Usage, depuis la racine du dépôt, avec le backend démarré :

    .venv/bin/python -B experiments/fonctionnel/ingest.py experiments/fonctionnel/<banc> [--pilot]

Le script crée (ou réutilise) le dossier `BENCH <banc> <date>`, importe les pièces
du manifeste une à une, attend la fin de chaque tâche puis celle des préparations
dérivées (synthèse, chronologie, relevé des noms), et termine par deux contrôles :
documents indexés et une recherche rapide (`analysis: false`).

L'état est écrit au fil de l'eau dans `<output_dir>/ingestion.json`. Relancé, le
script saute ce qui est terminé ; un doublon renvoyé par l'API vaut « déjà importé ».

Codes de sortie : 0 tout est terminé ; 1 une pièce, une préparation ou un contrôle
en erreur ; 2 configuration ou dossier incohérent ; 3 backend ou Qwen injoignable.

Le script n'utilise que la bibliothèque standard et ne touche qu'au dossier qu'il crée.
"""
import argparse
import hashlib
import json
import os
import re
import socket
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib import error as urlerror
from urllib import request as urlrequest

ROOT = Path(__file__).resolve().parents[2]
STEPS = ('overview', 'chronology', 'names')
LABELS = {'overview': 'synthèse', 'chronology': 'chronologie', 'names': 'relevé des noms'}
ACTIVE_JOB = {'queued', 'running'}
MAX_FAILURES = 4          # échecs de connexion consécutifs avant d'abandonner
QWEN_CHECK_S = 60         # intervalle des sondes /api/health/services
QWEN_MAX_UNREACHABLE = 3  # sondes « unreachable » consécutives avant d'abandonner
TRIGGER_GRACE_S = 30      # délai avant de déclencher soi-même une préparation absente


class Abort(Exception):
    """Backend ou Qwen injoignable : arrêt immédiat, état conservé."""


class ApiError(Exception):
    def __init__(self, method, path, status, body):
        super().__init__(f'{method} {path} → HTTP {status}')
        self.status, self.body = status, body


def utcnow():
    return datetime.now(timezone.utc)


def iso(moment):
    return moment.isoformat(timespec='milliseconds') if moment else None


def parse(value):
    return datetime.fromisoformat(value) if value else None


def seconds(start, end):
    if not start or not end:
        return None
    return round((parse(end) - parse(start)).total_seconds(), 1)


def log(message):
    print(f'{datetime.now().astimezone().isoformat(timespec="seconds")} {message}', flush=True)


def sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


class Api:
    def __init__(self, base, interval):
        self.base = base.rstrip('/')
        self.interval = interval
        self.failures = 0

    def raw(self, method, path, body=None, form=None, timeout=300):
        headers, data = {'Accept': 'application/json'}, None
        if body is not None:
            data, headers['Content-Type'] = json.dumps(body).encode(), 'application/json'
        if form is not None:
            data, headers['Content-Type'] = form
        req = urlrequest.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urlrequest.urlopen(req, timeout=timeout) as response:
                status, payload = response.status, response.read()
        except urlerror.HTTPError as exc:
            status, payload = exc.code, exc.read()
        try:
            content = json.loads(payload) if payload else None
        except ValueError:
            content = payload.decode('utf-8', 'replace')[:2000]
        return status, content

    def call(self, method, path, body=None, form=None, timeout=300):
        """Requête avec reprise sur panne de connexion ; abandon après MAX_FAILURES échecs."""
        while True:
            try:
                status, content = self.raw(method, path, body, form, timeout)
                self.failures = 0
                return status, content
            except (urlerror.URLError, ConnectionError, socket.timeout, TimeoutError) as exc:
                self.failures += 1
                reason = getattr(exc, 'reason', exc)
                log(f'backend injoignable ({method} {path} : {reason}), essai {self.failures}/{MAX_FAILURES}')
                if self.failures >= MAX_FAILURES:
                    raise Abort(f'Backend injoignable : {method} {path} ({reason})') from exc
                time.sleep(self.interval)

    def get(self, path, timeout=300):
        status, content = self.call('GET', path, timeout=timeout)
        if status != 200:
            raise ApiError('GET', path, status, content)
        return content


def multipart(field, filename, content, mime='application/pdf'):
    boundary = 'sillage-bench-' + uuid.uuid4().hex
    head = (f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
            f'Content-Type: {mime}\r\n\r\n').encode()
    return head + content + f'\r\n--{boundary}--\r\n'.encode(), f'multipart/form-data; boundary={boundary}'


class State:
    def __init__(self, path):
        self.path = path
        self.data = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(self.data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        os.replace(temporary, self.path)


class QwenWatch:
    """Sonde /api/health/services ; abandonne si Qwen reste injoignable."""

    def __init__(self, api, anomalies, save):
        self.api, self.anomalies, self.save = api, anomalies, save
        self.last, self.unreachable, self.status = 0.0, 0, None

    def check(self, force=False):
        if not force and time.monotonic() - self.last < QWEN_CHECK_S:
            return
        self.last = time.monotonic()
        services = self.api.get('/api/health/services', timeout=30)
        status = (services.get('analysis') or {}).get('status')
        if status != self.status:
            log(f'Qwen : {status}')
            if status != 'ok':
                self.anomalies.append(dict(at=iso(utcnow()), kind='qwen_status', response=services))
                self.save()
            self.status = status
        self.unreachable = self.unreachable + 1 if status == 'unreachable' else 0
        if self.unreachable >= QWEN_MAX_UNREACHABLE:
            raise Abort(f'Qwen injoignable ({self.unreachable} sondes consécutives) : {services}')


def ensure_dossier(api, state, title, language):
    if not title.startswith('BENCH '):
        raise SystemExit('Le banc ne travaille que sur un dossier préfixé « BENCH ».')
    dossiers = api.get('/api/dossiers')
    known = (state.get('dossier') or {}).get('dossier_id')
    if known:
        match = [d for d in dossiers if d['dossier_id'] == known]
        if not match:
            log(f'le dossier {known} de ingestion.json n’existe plus : arrêt')
            sys.exit(2)
    else:
        match = [d for d in dossiers if d['title'] == title]
    if len(match) > 1:
        log(f'plusieurs dossiers nommés « {title} » : arrêt')
        sys.exit(2)
    if match:
        dossier = match[0]
        if dossier['title'] != title or dossier.get('archived'):
            log(f'dossier {dossier["dossier_id"]} renommé ou archivé : arrêt')
            sys.exit(2)
        if dossier.get('document_language') != language:
            log(f'avertissement : langue du dossier {dossier.get("document_language")!r}, attendue {language!r}')
            state.setdefault('anomalies', []).append(dict(at=iso(utcnow()), kind='language_mismatch',
                                                          response=dossier))
        state.setdefault('dossier', dict(dossier_id=dossier['dossier_id'], title=title,
                                         document_language=dossier.get('document_language')))
        state['dossier']['reused_at'] = iso(utcnow())
        log(f'dossier réutilisé : {dossier["dossier_id"]} « {title} »')
        return dossier['dossier_id']
    status, body = api.call('POST', '/api/dossiers', {'title': title, 'document_language': language})
    if status != 201:
        raise ApiError('POST', '/api/dossiers', status, body)
    state['dossier'] = dict(dossier_id=body['dossier_id'], title=title,
                            document_language=body.get('document_language'), created_at=iso(utcnow()),
                            response=body)
    log(f'dossier créé : {body["dossier_id"]} « {title} » (langue {body.get("document_language")})')
    return body['dossier_id']


def stage_durations(stages):
    """Durées approximatives (à l'intervalle de sondage près) des étapes observées d'un import."""
    def first(predicate):
        return next((s['at'] for s in stages if predicate(s)), None)
    segmentation = first(lambda s: s['stage'].startswith('Découpage'))
    preparation = first(lambda s: s['stage'].startswith('Préparation des extraits'))
    embeddings = first(lambda s: s['stage'].startswith('Embeddings'))
    done = first(lambda s: s['status'] not in ACTIVE_JOB)
    return dict(segmentation_s=seconds(segmentation, preparation or embeddings or done),
                embeddings_s=seconds(embeddings, done),
                qwen_windows_observed=list(dict.fromkeys(s['stage'] for s in stages if s['stage'].startswith('Découpage Qwen'))))


def import_piece(api, ctx, piece, path):
    """Soumet une pièce et attend la fin de sa tâche. Retourne le statut final de la tâche."""
    name = piece['file']
    entry = ctx.pieces[name]
    record = entry.setdefault('import', {})
    job_id = entry.get('job_id')
    if job_id and record.get('status') == 'done':
        job = api.get(f'/api/jobs/{job_id}')
        if job['status'] == 'done':
            log(f'{name} : import déjà terminé ({entry["document_id"]})')
            return 'done'
    submitted = utcnow()
    status, body = api.call('POST', f'/api/dossiers/{ctx.dossier_id}/imports',
                            form=multipart('file', name, path.read_bytes()), timeout=600)
    if status not in (200, 202):
        record.update(submitted_at=iso(submitted), status='error', response_status=status, response=body)
        entry['errors'].append(dict(at=iso(utcnow()), step='import', http=status, response=body))
        log(f'{name} : import refusé (HTTP {status}) {body}')
        ctx.save()
        return 'error'
    job = body['job']
    duplicate = bool(body.get('duplicate'))
    entry.update(document_id=job['document_id'], job_id=job['job_id'])
    if duplicate:
        record.setdefault('duplicate_responses', []).append(dict(at=iso(submitted), job=job))
        log(f'{name} : doublon renvoyé par l’API, document {job["document_id"]} ({job["status"]})')
        if job['status'] not in ACTIVE_JOB:
            # Déjà importé : on garde les mesures d'origine si elles existent.
            record.update(status=job['status'], stage=job['stage'], warning=job.get('warning'),
                          error=job.get('error'), page_count=job.get('page_count'),
                          passage_count=job.get('passage_count'), job=job)
            ctx.save()
            return job['status']
    if not duplicate or job['status'] in ACTIVE_JOB:
        # Nouvelle soumission (ou reprise après erreur) : on chronomètre cette exécution.
        for key in ('first_running_at', 'last_active_at', 'done_observed_at', 'stages', 'error', 'warning'):
            record.pop(key, None)
        record.update(submitted_at=iso(submitted), response_status=status, duplicate=duplicate)
        log(f'{name} : soumis, tâche {job["job_id"]}, document {job["document_id"]}')
    ctx.save()
    return wait_job(api, ctx, name, job['job_id'], record)


def wait_job(api, ctx, name, job_id, record):
    stages = record.setdefault('stages', [])
    last, changed, beat = None, time.monotonic(), time.monotonic()
    observed_active = False
    while True:
        job = api.get(f'/api/jobs/{job_id}')
        moment = utcnow()
        observed_active = observed_active or job['status'] in ACTIVE_JOB
        key = (job['status'], job['stage'])
        if key != last:
            stages.append(dict(at=iso(moment), status=job['status'], stage=job['stage']))
            log(f'{name} : {job["status"]} — {job["stage"]}')
            if job['status'] == 'running' and not record.get('first_running_at'):
                record['first_running_at'] = iso(moment)
            last, changed, beat = key, time.monotonic(), time.monotonic()
            ctx.save()
        elif time.monotonic() - beat >= ctx.heartbeat:
            log(f'{name} : toujours {job["status"]} — {job["stage"]} '
                f'(depuis {int(time.monotonic() - changed)} s)')
            beat = time.monotonic()
        if job['status'] not in ACTIVE_JOB:
            break
        record['last_active_at'] = iso(moment)
        ctx.qwen.check()
        time.sleep(ctx.interval)
    record.update(status=job['status'], stage=job['stage'], warning=job.get('warning'), error=job.get('error'),
                  page_count=job.get('page_count'), passage_count=job.get('passage_count'), job=job)
    if observed_active:
        record['done_observed_at'] = iso(moment)
        record['wall_s'] = seconds(record.get('submitted_at'), record['done_observed_at'])
        record['processing_s'] = seconds(record.get('first_running_at') or record.get('submitted_at'),
                                         record['done_observed_at'])
        record['uncertainty_s'] = seconds(record.get('last_active_at'), record['done_observed_at'])
        record.update(stage_durations(stages))
    if job.get('warning'):
        ctx.anomalies.append(dict(at=iso(moment), kind='import_warning', piece=name, response=job))
    if job['status'] != 'done':
        ctx.pieces[name]['errors'].append(dict(at=iso(moment), step='import', response=job))
        log(f'{name} : import en erreur : {job.get("error")}')
        if job['status'] == 'error':
            ctx.qwen.check(force=True)
    else:
        log(f'{name} : indexé, {job.get("passage_count")} passages, {job.get("page_count")} pages'
            + (f', avertissement : {job["warning"]}' if job.get('warning') else ''))
    ctx.save()
    return job['status']


def summarize(step, body):
    info = {k: body.get(k) for k in ('status', 'error', 'revision', 'generated_at', 'progress', 'coverage',
                                       'included')}
    info['excluded'] = body.get('excluded')
    if step == 'overview':
        tree = body.get('tree') or {}
        info['themes'] = len(tree.get('themes') or [])
        info['documents'] = len(tree.get('children') or [])
    elif step == 'chronology':
        info['mentions'] = len(body.get('mentions') or [])
    else:
        info['names'] = len(body.get('names') or [])
        info['suggestions'] = len(body.get('suggestions') or [])
    return info


def wait_derived(api, ctx, label):
    """Attend synthèse, chronologie et relevé des noms de la version actuelle du dossier."""
    base = f'/api/dossiers/{ctx.dossier_id}/'
    started, beat = time.monotonic(), time.monotonic()
    history, actions, last = [], [], {}
    failed = set()
    retried = set()
    while True:
        current = {}
        for step in STEPS:
            info = summarize(step, api.get(base + step))
            current[step] = info
            signature = (info['status'], info['error'], json.dumps(info['progress']), info['revision'])
            if last.get(step) != signature:
                progress = info['progress']
                detail = f' {progress["done"]}/{progress["total"]}' if progress else ''
                log(f'{label} : {LABELS[step]} {info["status"]}{detail}'
                    + (f' (erreur {info["error"]})' if info['error'] else ''))
                history.append(dict(at=iso(utcnow()), step=step, status=info['status'], error=info['error'],
                                    progress=info['progress'], revision=info['revision']))
                last[step] = signature
                beat = time.monotonic()
        for step, info in current.items():
            if step in failed:
                continue
            if info['status'] == 'missing' and not info['included']:
                failed.add(step)
                actions.append(dict(at=iso(utcnow()), step=step, action='aucun document inclus'))
            elif info['status'] == 'missing' and time.monotonic() - started >= TRIGGER_GRACE_S \
                    and step not in {a['step'] for a in actions if a['action'] == 'post'}:
                status, body = api.call('POST', base + step)
                actions.append(dict(at=iso(utcnow()), step=step, action='post', http=status,
                                    response=summarize(step, body) if isinstance(body, dict) else body))
                log(f'{label} : {LABELS[step]} non démarrée par le serveur, POST {base + step} → HTTP {status}')
            elif info['status'] == 'error':
                if info['error'] == 'qwen_unreachable':
                    ctx.qwen.check(force=True)
                    raise Abort(f'{LABELS[step]} interrompue : qwen_unreachable')
                ctx.anomalies.append(dict(at=iso(utcnow()), kind='derived_error', step=step, label=label,
                                          response=info))
                if step in retried:
                    failed.add(step)
                    log(f'{label} : {LABELS[step]} de nouveau en erreur, abandon de cette étape')
                else:
                    retried.add(step)
                    status, body = api.call('POST', base + step)
                    actions.append(dict(at=iso(utcnow()), step=step, action='retry', http=status))
                    log(f'{label} : {LABELS[step]} en erreur, nouvelle préparation demandée (HTTP {status})')
        ctx.save()
        if all(info['status'] == 'ready' or step in failed for step, info in current.items()):
            break
        if time.monotonic() - beat >= ctx.heartbeat:
            log(f'{label} : toujours en préparation ('
                + ', '.join(f'{LABELS[s]} {i["status"]}' for s, i in current.items())
                + f', depuis {int(time.monotonic() - started)} s)')
            beat = time.monotonic()
        ctx.qwen.check()
        time.sleep(ctx.interval)
    for step, info in current.items():
        if info['status'] == 'ready' and (info.get('coverage') or {}).get('errors'):
            ctx.anomalies.append(dict(at=iso(utcnow()), kind='derived_partial', step=step, label=label,
                                      coverage=info['coverage']))
            log(f'{label} : {LABELS[step]} prête mais partielle : {info["coverage"]}')
    return dict(completed_at=iso(utcnow()), steps=current, history=history, actions=actions,
                failed=sorted(failed))


def derived_durations(result, start, lower):
    """Durées par étape : la file des préparations est séquentielle (synthèse, chronologie, noms).

    La synthèse démarre quand la tâche d'import se termine, entre `lower` (dernière sonde active)
    et `start` (première sonde terminée) ; les deux étapes suivantes s'enchaînent sur les
    horodatages `generated_at` du serveur.
    """
    steps = result['steps']
    ends = {s: steps[s]['generated_at'] for s in STEPS}
    timings = {}
    previous_end, previous_lower = start, lower
    for step in STEPS:
        end = ends[step]
        if not end or (previous_end and parse(end) < parse(previous_lower or previous_end)):
            timings[step] = dict(duration_s=None, note='déjà prête ou non mesurée')
        else:
            timings[step] = dict(start=previous_end, end=end, duration_s=seconds(previous_end, end),
                                 duration_max_s=seconds(previous_lower, end) if previous_lower != previous_end
                                 else None)
        previous_end = previous_lower = end or previous_end
    return timings


def throughput(state):
    """Débit par étape sur les pièces mesurées : caractères de la pièce / durée."""
    totals = {step: dict(characters=0, seconds=0.0, pieces=0)
              for step in ('import', 'segmentation', 'embeddings', *STEPS)}
    rows = []
    for name, entry in state.get('pieces', {}).items():
        record = entry.get('import') or {}
        if record.get('status') != 'done':
            continue  # une tâche en erreur ne mesure pas un débit
        timings = (entry.get('derived') or {}).get('timings') or {}
        row = dict(piece=name, characters=entry['characters'], import_s=record.get('processing_s'),
                   segmentation_s=record.get('segmentation_s'), embeddings_s=record.get('embeddings_s'),
                   **{f'{s}_s': (timings.get(s) or {}).get('duration_s') for s in STEPS},
                   units_new={s: (entry.get('derived') or {}).get('units_new', {}).get(s) for s in STEPS[1:]})
        rows.append(row)
        for step in totals:
            value = row.get(f'{step}_s')
            if value:
                totals[step]['characters'] += entry['characters']
                totals[step]['seconds'] += value
                totals[step]['pieces'] += 1
    for step, total in totals.items():
        total['seconds'] = round(total['seconds'], 1)
        total['characters_per_s'] = round(total['characters'] / total['seconds'], 1) if total['seconds'] else None
    return dict(pieces=rows, totals=totals,
                note='Durées d’import à l’intervalle de sondage près ; synthèse : borne basse, '
                     'borne haute dans derived.timings.overview.duration_max_s.')


def checks(api, ctx, config, names):
    documents = api.get(f'/api/dossiers/{ctx.dossier_id}/documents')
    listed = {d['document_id']: d for d in documents}
    expected = {ctx.pieces[n]['document_id']: n for n in names if ctx.pieces[n].get('document_id')}
    per_document = {name: dict(document_id=doc_id, listed=doc_id in listed,
                               status=(listed.get(doc_id) or {}).get('status'),
                               passage_count=((listed.get(doc_id) or {}).get('job') or {}).get('passage_count'),
                               warning=((listed.get(doc_id) or {}).get('job') or {}).get('warning'))
                    for doc_id, name in expected.items()}
    indexed = len(expected) == len(names) and all(d['listed'] and d['status'] == 'done'
                                                  for d in per_document.values())
    question = config.get('smoke_query') or config['bench']
    request = dict(question=question, top_k=20, analysis=False)
    started = time.monotonic()
    status, body = api.call('POST', f'/api/dossiers/{ctx.dossier_id}/search', request)
    elapsed = round(time.monotonic() - started, 2)
    keep = ('document_id', 'passage_id', 'page_start', 'page_end', 'page', 'score')
    results = [{k: r.get(k) for k in keep if k in r} for r in (body or {}).get('results') or []] \
        if status == 200 and isinstance(body, dict) else []
    found = {r.get('document_id') for r in results}
    search = dict(request=request, http=status, duration_s=elapsed, result_count=len(results),
                  results=results, response_keys=sorted(body) if isinstance(body, dict) else None,
                  reranking=body.get('reranking') if isinstance(body, dict) else None,
                  warnings={k: v for k, v in body.items() if 'warn' in k} if isinstance(body, dict) else None,
                  error=body if status != 200 else None,
                  documents_found={name: doc_id in found for doc_id, name in expected.items()})
    ok = indexed and status == 200 and all(search['documents_found'].values())
    log(f'contrôle : documents indexés {"oui" if indexed else "NON"} ; recherche rapide HTTP {status}, '
        f'{len(results)} passages, pièces trouvées {sum(search["documents_found"].values())}/{len(expected)}')
    return dict(at=iso(utcnow()), ok=ok, documents=per_document, documents_indexed=indexed, search=search)


class Context:
    def __init__(self, state, interval, heartbeat):
        self.state = state
        self.data = state.data
        self.interval, self.heartbeat = interval, heartbeat
        self.pieces = self.data.setdefault('pieces', {})
        self.anomalies = self.data.setdefault('anomalies', [])
        self.dossier_id = None
        self.qwen = None

    def save(self):
        self.state.save()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('bench', help='dossier du banc, par exemple experiments/fonctionnel/koblenz')
    parser.add_argument('--pilot', action='store_true', help='seulement les pièces de rôle « pilote »')
    parser.add_argument('--api', default='http://127.0.0.1:8000', help='URL du backend')
    parser.add_argument('--interval', type=float, default=10, help='intervalle de sondage en secondes (10)')
    parser.add_argument('--heartbeat', type=float, default=120,
                        help='rappel sans changement d’état, en secondes (120)')
    parser.add_argument('--derived', choices=('each', 'end'), default='each',
                        help='attendre les préparations dérivées après chaque pièce (each, mesure propre) '
                             'ou seulement à la fin (end)')
    parser.add_argument('--no-checks', action='store_true', help='ne pas lancer les contrôles finaux')
    args = parser.parse_args()

    bench = Path(args.bench).resolve()
    config = json.loads((bench / 'corpus.config.json').read_text(encoding='utf-8'))
    manifest = json.loads((bench / 'corpus.json').read_text(encoding='utf-8'))
    out = ROOT / config['output_dir']
    date = re.search(r'(\d{4}-\d{2}-\d{2})$', out.name)
    if not date:
        raise SystemExit(f'Date introuvable dans le répertoire de sortie {out.name}.')
    title = f'BENCH {config["bench"]} {date.group(1)}'
    language = config.get('document_language')
    pieces = [p for p in manifest['documents'] if not args.pilot or p['role'] == 'pilote']
    if not pieces:
        raise SystemExit('Aucune pièce à importer.')
    for piece in pieces:
        path = out / 'corpus' / piece['file']
        if not path.exists() or sha256(path) != piece['sha256']:
            raise SystemExit(f'Pièce absente ou modifiée : {path}')

    state = State(out / 'ingestion.json')
    data = state.data
    data.setdefault('bench', config['bench'])
    data.setdefault('api', args.api)
    data.setdefault('protocol', 'experiments/fonctionnel/README.md#3-ingestion-chronométrée')
    ctx = Context(state, args.interval, args.heartbeat)
    run = dict(started_at=iso(utcnow()), arguments=sys.argv[1:], derived_mode=args.derived,
               pieces=[p['file'] for p in pieces])
    data.setdefault('runs', []).append(run)
    for piece in pieces:
        entry = ctx.pieces.setdefault(piece['file'], {})
        entry.update({k: piece[k] for k in ('part', 'role', 'pages', 'characters', 'sha256')})
        entry.setdefault('errors', [])
    api = Api(args.api, args.interval)
    ctx.qwen = QwenWatch(api, ctx.anomalies, ctx.save)
    code = 0
    log(f'banc {config["bench"]} : {len(pieces)} pièce(s), état dans {state.path.relative_to(ROOT)}')
    try:
        run['health'] = api.get('/api/health', timeout=30)
        run['services'] = api.get('/api/health/services', timeout=30)
        log(f'backend : {run["health"]["retrieval"]} ; services : {run["services"]}')
        ctx.qwen.check(force=True)
        ctx.dossier_id = ensure_dossier(api, data, title, language)
        ctx.save()
        previous_units = dict(data.get('units_seen') or {})
        for piece in pieces:
            name = piece['file']
            entry = ctx.pieces[name]
            if entry.get('status') == 'complete' and (args.derived == 'end' or entry.get('derived')):
                job = api.get(f'/api/jobs/{entry["job_id"]}')
                if job['status'] == 'done':
                    log(f'{name} : déjà terminé, ignoré')
                    continue
            entry['status'] = 'importing'
            status = import_piece(api, ctx, piece, out / 'corpus' / name)
            if status != 'done':
                entry['status'] = 'error'
                code = 1
                ctx.save()
                continue
            entry['status'] = 'imported'
            ctx.save()
            if args.derived == 'each':
                record = entry['import']
                result = wait_derived(api, ctx, name)
                result['timings'] = derived_durations(result, record.get('done_observed_at'),
                                                      record.get('last_active_at'))
                result['units_new'] = {}
                for step in STEPS[1:]:
                    units = (result['steps'][step].get('coverage') or {}).get('units')
                    if units is not None:
                        result['units_new'][step] = units - previous_units.get(step, 0)
                        previous_units[step] = units
                data['units_seen'] = previous_units
                entry['derived'] = result
                if result['failed']:
                    entry['status'] = 'error'
                    entry['errors'].append(dict(at=iso(utcnow()), step='derived', failed=result['failed']))
                    code = 1
                else:
                    entry['status'] = 'complete'
                    timings = result['timings']
                    log(f'{name} : préparations terminées ('
                        + ', '.join(f'{LABELS[s]} {timings[s].get("duration_s")} s' for s in STEPS) + ')')
            else:
                entry['status'] = 'complete'
            ctx.save()
        data['throughput'] = throughput(data)
        if code:
            # Une pièce en erreur reste exclue : préparer cette version du dossier gaspillerait Qwen.
            log('pièce(s) en erreur : état final et contrôles non préparés ; relancer la même commande')
            return
        final = wait_derived(api, ctx, 'état final')
        if args.derived == 'end':
            last = ctx.pieces[pieces[-1]['file']].get('import') or {}
            final['timings'] = derived_durations(final, last.get('done_observed_at'), last.get('last_active_at'))
        data['final'] = final
        if final['failed']:
            code = 1
        data['throughput'] = throughput(data)
        ctx.save()
        if not args.no_checks:
            data.setdefault('checks', []).append(checks(api, ctx, config, [p['file'] for p in pieces]))
            if not data['checks'][-1]['ok']:
                code = 1
        log('terminé' + ('' if code == 0 else ' avec des erreurs : voir ingestion.json'))
    except Abort as exc:
        log(f'ARRÊT : {exc}')
        ctx.anomalies.append(dict(at=iso(utcnow()), kind='abort', message=str(exc)))
        code = 3
    except ApiError as exc:
        log(f'ARRÊT : {exc} {exc.body}')
        ctx.anomalies.append(dict(at=iso(utcnow()), kind='api_error', message=str(exc), response=exc.body))
        code = 1
    except KeyboardInterrupt:
        log('interrompu ; les tâches déjà soumises continuent côté serveur, relancer pour reprendre')
        code = 130
    finally:
        run.update(finished_at=iso(utcnow()), exit_code=code)
        ctx.save()
        sys.exit(code)


if __name__ == '__main__':
    main()
