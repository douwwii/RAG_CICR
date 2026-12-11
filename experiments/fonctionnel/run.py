"""Tests fonctionnels d'un banc par l'API locale et l'interface de Sillage.

Usage, depuis la racine du dépôt, avec le backend et l'interface démarrés :

    .venv/bin/python -B experiments/fonctionnel/run.py experiments/fonctionnel/<banc> [options]

Options :
  --liste            affiche les tests enregistrés et quitte
  --bloc IMP,REC     n'exécute que ces blocs
  --id REC-Q-F01     n'exécute que ces tests (répétable, ou liste séparée par des virgules)
  --sans-qwen        n'exécute que les tests marqués `qwen: false`
  --reprendre        saute les tests déjà enregistrés avec un verdict définitif (non provisoire)
  --agreger          ne lance aucun test : relit runs/ et runs/jugements.json, écrit results.json
  --passe NOM        nouvelle passe sur le même corpus : écrit dans runs-NOM/ et results-NOM.json,
                     sans toucher aux preuves de la passe d'origine
  --reference NOM    avec --passe : lit questions, analyses et questions générales dans <banc>/NOM/
                     au lieu de <banc>/reference/ (jeu de questions inédit, hors réglage)

Chaque test écrit `runs/<id>.json` (champs du protocole et réponse brute de l'application) ;
`results.json` agrège enregistrements, métriques et verdicts par fonctionnalité. Les jugements
humains (grille 0/1/2, précision des constats) sont lus dans `runs/jugements.json`, jamais codés ici.

Drapeau `qwen` : vrai si le test sollicite Qwen ou Inkling, occupe la file d'import, ou mesure un
produit de Qwen qui n'est complet qu'après l'ingestion. Ces tests refusent de démarrer tant que
l'ingestion du banc n'est pas terminée. En mode `--sans-qwen`, le client HTTP refuse lui-même tout
appel qui ferait travailler Qwen ou Inkling (sauf exception justifiée et vérifiée dans le code).

Le script n'utilise que la bibliothèque standard, plus pypdf (déjà présent dans .venv) pour relire les
pièces. Il ne modifie que des dossiers dont le nom commence par « BENCH ».
"""
import argparse
import difflib
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import time
import unicodedata
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib import error as urlerror
from urllib import parse as urlparse
from urllib import request as urlrequest

if __name__ == '__main__':
    # interface.py et aggregate.py importent `run` : partager ce module plutôt que d'en charger une copie.
    sys.modules.setdefault('run', sys.modules[__name__])

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))

BLOCS = {
    'IMP': 'Import', 'REC': 'Recherche sémantique', 'RER': 'Reformulation et reranking',
    'ANA': 'Analyse documentaire', 'GEN': 'Vue d’ensemble', 'CHR': 'Chronologie',
    'NOM': 'Noms et profils', 'CAR': 'Carnet', 'OCR': 'OCR Inkling', 'LNG': 'Langue et traduction',
    'GES': 'Gestion', 'SVC': 'Services',
}
VERDICTS = ('reussi', 'partiel', 'echec', 'non_teste')
# Seuils du protocole (experiments/fonctionnel/README.md#seuils), fixés avant exécution.
SEUILS = {
    'REC': {'hit1': 0.70, 'rappel5': 0.90, 'couverture5': 0.85},
    'RER': {'sans_direct_min': 4, 'sans_direct_sur': 5},
    'ANA': {'precision': 0.90, 'rappel': 0.70, 'couverture_sections': 1.0},
    'GEN': {'moyenne': 1.5, 'erreurs_critiques': 0},
    'CHR': {'precision': 0.90, 'rappel': 0.60},
    'NOM': {'precision': 0.90, 'rappel_personnes': 0.80, 'erreurs_type': 0.10},
    'OCR': {'cer': 0.02},
}
INLINE_MAX = 100_000        # au-delà, la réponse brute va dans runs/brut/<id>.json
ACTIVE = {'queued', 'running'}
OCR_WORKSPACE = '__ocr_workspace__'


# --- Outils -----------------------------------------------------------------------------------

def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def log(message):
    print(f'{datetime.now().astimezone().strftime("%H:%M:%S")} {message}', flush=True)


def norm(text):
    """Casse et blancs ignorés (y compris au milieu d'un mot), rien d'autre."""
    return ''.join((text or '').casefold().split())


def name_key(text):
    """Clé de comparaison d'un nom : casse, accents, ponctuation et blancs ignorés."""
    text = unicodedata.normalize('NFKD', (text or '').casefold())
    text = ''.join(c for c in text if not unicodedata.combining(c))
    return ' '.join(re.sub(r'[\W_]+', ' ', text).split())


def overlap(a, b, minimum=40):
    """Deux textes se recouvrent-ils (inclusion, ou sous-texte commun d'au moins `minimum` caractères) ?"""
    a, b = norm(a), norm(b)
    if not a or not b:
        return False
    if a in b or b in a:
        return min(len(a), len(b)) >= min(minimum, 15)
    match = difflib.SequenceMatcher(None, a, b, autojunk=False).find_longest_match(0, len(a), 0, len(b))
    return match.size >= min(minimum, len(a), len(b))


def ratio(num, den):
    return round(num / den, 4) if den else None


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def levenshtein(a, b):
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def squash(text):
    return ' '.join((text or '').split())


class BackendInjoignable(Exception):
    pass


class AppelInterdit(Exception):
    pass


class Prealable(Exception):
    """Le test ne peut pas être mené : verdict non_teste avec la raison."""

    def __init__(self, raison, provisoire=True):
        super().__init__(raison)
        self.raison, self.provisoire = raison, provisoire


# --- Client HTTP ------------------------------------------------------------------------------

def motif_qwen(method, path, body):
    """Raison pour laquelle un appel ferait travailler Qwen ou Inkling, ou None."""
    path = urlparse.urlsplit(path).path
    if method == 'POST':
        if path.endswith('/search'):
            return None if isinstance(body, dict) and body.get('analysis') is False else 'recherche avec analyse'
        if path == '/api/document-analysis':
            return 'analyse documentaire'
        if path.endswith('/general/questions'):
            return 'question générale'
        if re.search(r'/api/dossiers/[^/]+/(overview|chronology|names)$', path):
            return 'préparation dérivée'
        if path.endswith('/excerpt-translation'):
            return 'traduction'
        if re.search(r'/(imports|ocr-imports|retry|original-pdf)$', path):
            return 'import'
    if method == 'PUT' and path.endswith('/ocr'):
        return 'publication ou reprise OCR'
    return None


class Reponse:
    def __init__(self, status, data, headers, duree):
        self.status, self.data, self.headers, self.duree = status, data, headers, duree

    def brut(self):
        return dict(http=self.status, duree_s=self.duree, corps=self.data,
                    content_type=self.headers.get('content-type'))


class Api:
    def __init__(self, base, sans_qwen):
        self.base = base.rstrip('/')
        self.sans_qwen = sans_qwen
        self.journal = []      # appels du test en cours

    def __call__(self, method, path, body=None, form=None, timeout=120, garde=None, query=None):
        motif = motif_qwen(method, path, body)
        if motif and self.sans_qwen:
            if garde is None or motif != 'import':
                raise AppelInterdit(f'{method} {path} : {motif} interdit en mode --sans-qwen')
        url = self.base + path + (('?' + urlparse.urlencode(query)) if query else '')
        headers, data = {'Accept': 'application/json'}, None
        if body is not None:
            data, headers['Content-Type'] = json.dumps(body).encode(), 'application/json'
        if form is not None:
            data, headers['Content-Type'] = form
        for essai in range(1, 4):
            started = time.monotonic()
            req = urlrequest.Request(url, data=data, method=method, headers=headers)
            try:
                with urlrequest.urlopen(req, timeout=timeout) as response:
                    status, payload, rheaders = response.status, response.read(), {k.lower(): v for k, v in response.headers.items()}
                break
            except urlerror.HTTPError as exc:
                status, payload, rheaders = exc.code, exc.read(), {k.lower(): v for k, v in (exc.headers or {}).items()}
                break
            except (urlerror.URLError, ConnectionError, socket.timeout, TimeoutError) as exc:
                if isinstance(getattr(exc, 'reason', None), (socket.timeout, TimeoutError)) or \
                        isinstance(exc, (socket.timeout, TimeoutError)):
                    raise BackendInjoignable(f'{method} {path} : délai de {timeout} s dépassé') from exc
                log(f'backend injoignable ({method} {path} : {getattr(exc, "reason", exc)}), essai {essai}/3')
                if essai == 3:
                    raise BackendInjoignable(f'{method} {path} : {getattr(exc, "reason", exc)}') from exc
                time.sleep(5)
        duree = round(time.monotonic() - started, 3)
        kind = rheaders.get('content-type', '')
        if 'json' in kind:
            try:
                content = json.loads(payload) if payload else None
            except ValueError:
                content = payload.decode('utf-8', 'replace')
        else:
            content = payload.decode('utf-8', 'replace')
        self.journal.append(dict(methode=method, chemin=path, query=query, corps=body if form is None else '(multipart)',
                                 http=status, duree_s=duree, garde=garde))
        return Reponse(status, content, rheaders, duree)

    def get(self, path, **kw):
        return self('GET', path, **kw)

    def post(self, path, body=None, **kw):
        return self('POST', path, body=body, **kw)

    def search(self, dossier, question, timeout=900, **params):
        body = dict(question=question, **params)
        return self.post(f'/api/dossiers/{dossier}/search', body, timeout=timeout)

    def stream(self, path, form, timeout=3600):
        """Requête NDJSON (analyse documentaire) : renvoie (statut, événements, durée)."""
        if self.sans_qwen:
            raise AppelInterdit(f'POST {path} interdit en mode --sans-qwen')
        req = urlrequest.Request(self.base + path, data=form[0], method='POST',
                                 headers={'Content-Type': form[1], 'Accept': 'application/x-ndjson'})
        started, events = time.monotonic(), []
        try:
            with urlrequest.urlopen(req, timeout=timeout) as response:
                status = response.status
                for raw in response:
                    raw = raw.strip()
                    if raw:
                        event = json.loads(raw)
                        event['_t'] = round(time.monotonic() - started, 2)
                        events.append(event)
        except urlerror.HTTPError as exc:
            status = exc.code
            try:
                events.append(dict(event='http_error', body=json.loads(exc.read())))
            except ValueError:
                events.append(dict(event='http_error'))
        except (urlerror.URLError, ConnectionError) as exc:
            raise BackendInjoignable(f'POST {path} : {getattr(exc, "reason", exc)}') from exc
        duree = round(time.monotonic() - started, 2)
        self.journal.append(dict(methode='POST', chemin=path, corps='(multipart)', http=status, duree_s=duree))
        return status, events, duree


def multipart(fields=(), files=()):
    """Corps multipart : fields = [(nom, valeur)], files = [(champ, nom de fichier, octets, type)]."""
    boundary = 'sillage-banc-' + uuid.uuid4().hex
    parts = []
    for name, value in fields:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode()
                     + str(value).encode() + b'\r\n')
    for field, filename, content, mime in files:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
                     f'Content-Type: {mime}\r\n\r\n'.encode() + content + b'\r\n')
    parts.append(f'--{boundary}--\r\n'.encode())
    return b''.join(parts), f'multipart/form-data; boundary={boundary}'


# --- Contexte du banc -------------------------------------------------------------------------

# Termes propres au corpus, utilisés par les tests de contrat (recherche, carnet, noms). Un banc les
# redéfinit dans la clé `termes` de corpus.config.json ; les valeurs par défaut sont celles de Coblence.
TERMES = {
    'nom': 'Raslan',
    'alignement': ['witness testified', 'Raslan', 'Branch 251 detention', 'court judge prosecution', 'Syria intelligence'],
    'question_passage': 'Testimony of witness',
    'question_passage_2': 'Testimony of witness detention Branch 251',
    'question_etancheite': 'P53 arrest relationship with Raslan',
    'personne_1': dict(nom='Anwar Raslan', variantes=['Raslan'], variantes_apres=['Raslan', 'Anwar-Raslan'],
                       role='suspect', cles=['anwar raslan', 'raslan']),
    'personne_2': dict(nom='Eyad Al-Gharib', variantes=['Al-Gharib', 'Eyad Al Gharib'], role='suspect'),
    'organisation': dict(nom='Branch 251', variantes=['Al-Khatib']),
    'relation': 'dirigeait selon l’acte d’accusation',
    'relation_2': 'coaccusé de',
    'formes_exactes': ['Raslan', 'Al-Gharib', 'Branch 251'],
    'nom_auxiliaire': 'Raslan',
}


def terme(ctx, key):
    return (ctx.config.get('termes') or {}).get(key, TERMES[key])


class Contexte:
    def __init__(self, bench_dir, api, sans_qwen, passe=None, reference=None):
        self.bench_dir = bench_dir
        self.config = json.loads((bench_dir / 'corpus.config.json').read_text(encoding='utf-8'))
        self.manifest = json.loads((bench_dir / 'corpus.json').read_text(encoding='utf-8'))
        self.out = ROOT / self.config['output_dir']
        self.runs = self.out / (f'runs-{passe}' if passe else 'runs')
        self.resultats = self.out / (f'results-{passe}.json' if passe else 'results.json')
        self.runs.mkdir(parents=True, exist_ok=True)
        origine = self.out / 'runs' / 'etat.json'
        if passe and origine.exists() and not (self.runs / 'etat.json').exists():
            # Une nouvelle passe réutilise les dossiers BENCH déjà créés par le banc.
            (self.runs / 'etat.json').write_bytes(origine.read_bytes())
        (self.runs / 'brut').mkdir(exist_ok=True)
        (self.runs / 'captures').mkdir(exist_ok=True)
        self.date = re.search(r'(\d{4}-\d{2}-\d{2})$', self.out.name).group(1)
        self.api = api
        self.sans_qwen = sans_qwen
        ref = bench_dir / 'reference'
        jeu = bench_dir / (reference or 'reference')  # questions d'un autre jeu, annotations du jeu figé
        self.questions = json.loads((jeu / 'questions.json').read_text(encoding='utf-8'))['cases']
        self.analyses = json.loads((jeu / 'analyses.json').read_text(encoding='utf-8'))['tasks']
        self.general = json.loads((jeu / 'general.json').read_text(encoding='utf-8'))['questions']
        self.chronologie = json.loads((ref / 'chronologie.json').read_text(encoding='utf-8'))
        self.noms = json.loads((ref / 'noms.json').read_text(encoding='utf-8'))
        self.etat_path = self.runs / 'etat.json'
        self.etat = json.loads(self.etat_path.read_text(encoding='utf-8')) if self.etat_path.exists() else {}
        self._pages = {}
        self._ingestion = None

    # Ingestion et documents du banc
    def ingestion(self, reload=False):
        if self._ingestion is None or reload:
            path = self.out / 'ingestion.json'
            self._ingestion = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
        return self._ingestion

    @property
    def bench_id(self):
        return self.ingestion()['dossier']['dossier_id']

    @property
    def bench_title(self):
        return self.ingestion()['dossier']['title']

    def pieces(self):
        return [p['file'] for p in self.manifest['documents']]

    def docmap(self):
        """Pièce → identifiant de document dans le dossier du banc (d'après ingestion.json)."""
        pieces = self.ingestion(reload=True).get('pieces', {})
        return {name: entry['document_id'] for name, entry in pieces.items() if entry.get('document_id')}

    def documents(self, dossier=None):
        response = self.api.get(f'/api/dossiers/{dossier or self.bench_id}/documents')
        if response.status != 200:
            raise RuntimeError(f'GET documents → HTTP {response.status}')
        return {d['document_id']: d for d in response.data}

    def publies(self):
        """Pièces dont le document est indexé (statut done) : {pièce: document_id}."""
        documents = self.documents()
        return {name: doc for name, doc in self.docmap().items() if (documents.get(doc) or {}).get('status') == 'done'}

    def fichier_de(self, document_id):
        return next((name for name, doc in self.docmap().items() if doc == document_id), None)

    def ingestion_terminee(self):
        data = self.ingestion(reload=True)
        runs = data.get('runs') or []
        if not runs or not runs[-1].get('finished_at'):
            return False, 'le dernier passage de ingest.py n’est pas terminé'
        pieces = data.get('pieces', {})
        pending = [n for n in self.pieces() if (pieces.get(n) or {}).get('status') not in ('complete', 'error')]
        if pending:
            return False, 'pièces non traitées : ' + ', '.join(pending)
        busy = [d['name'] for d in self.documents().values() if d['status'] in ACTIVE]
        if busy:
            return False, 'imports en cours : ' + ', '.join(busy)
        return True, None

    # Textes de référence
    def pdf_pages(self, file):
        if file not in self._pages:
            from pypdf import PdfReader
            path = self.out / 'corpus' / file
            self._pages[file] = [page.extract_text() or '' for page in PdfReader(str(path)).pages]
        return self._pages[file]

    def page_text(self, file, start, end=None):
        pages = self.pdf_pages(file)
        end = end or start
        return '\n'.join(pages[max(start, 1) - 1:min(end, len(pages))])

    # État persistant (dossiers créés par le banc)
    def save_etat(self):
        tmp = self.etat_path.with_suffix('.tmp')
        tmp.write_text(json.dumps(self.etat, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        os.replace(tmp, self.etat_path)

    def dossiers(self):
        return {d['dossier_id']: d for d in self.api.get('/api/dossiers').data}

    def garde_mutation(self, dossier_id, jetable=True):
        """Refuse toute mutation hors d'un dossier BENCH (jetable si demandé) créé par le banc."""
        dossier = self.dossiers().get(dossier_id)
        if dossier is None:
            raise RuntimeError(f'Dossier {dossier_id} introuvable : mutation refusée.')
        title = dossier['title']
        if not title.startswith('BENCH '):
            raise RuntimeError(f'Dossier « {title} » hors banc : mutation refusée.')
        if jetable:
            created = {v.get('dossier_id') for v in self.etat.get('dossiers', {}).values()}
            if not title.startswith('BENCH jetable') or dossier_id not in created:
                raise RuntimeError(f'Dossier « {title} » non jetable ou non créé par le banc : mutation refusée.')
        return dossier

    def titre_jetable(self, suffixe=''):
        return f'BENCH jetable {self.date}' + (f' {suffixe}' if suffixe else '')

    def dossier_jetable(self, cle='jetable', suffixe=''):
        """Dossier jetable créé par le banc (créé au besoin)."""
        title = self.titre_jetable(suffixe)
        assert title.startswith('BENCH jetable')
        known = self.etat.setdefault('dossiers', {}).get(cle)
        dossiers = self.dossiers()
        if known and known['dossier_id'] in dossiers:
            return known['dossier_id']
        response = self.api.post('/api/dossiers', dict(title=title, document_language=self.config.get('document_language')))
        if response.status != 201:
            raise RuntimeError(f'Création du dossier jetable : HTTP {response.status} {response.data}')
        self.etat['dossiers'][cle] = dict(dossier_id=response.data['dossier_id'], title=title, created_at=utcnow(),
                                          response=response.data)
        self.save_etat()
        return response.data['dossier_id']

    def attendre_job(self, job_id, timeout=4 * 3600, statuts_finaux=('done', 'error', 'review')):
        started, last = time.monotonic(), None
        while True:
            job = self.api.get(f'/api/jobs/{job_id}').data
            if (job['status'], job.get('stage')) != last:
                log(f'  tâche {job_id[:8]} : {job["status"]} — {job.get("stage")}')
                last = (job['status'], job.get('stage'))
            if job['status'] in statuts_finaux:
                return job, round(time.monotonic() - started, 1)
            if time.monotonic() - started > timeout:
                return job, round(time.monotonic() - started, 1)
            time.sleep(5)

    def attendre_file_qwen(self, dossiers=None, timeout=3 * 3600):
        """Attend qu'aucun import ni aucune préparation dérivée ne soit en cours (mesures non faussées)."""
        dossiers = dossiers or [self.bench_id] + [v['dossier_id'] for v in self.etat.get('dossiers', {}).values()]
        started = time.monotonic()
        while True:
            busy = []
            known = self.dossiers()
            for dossier in dossiers:
                if dossier not in known:
                    continue
                for doc in self.documents(dossier).values():
                    if doc['status'] in ACTIVE:
                        busy.append(f'{doc["name"]} ({doc["status"]})')
                if known[dossier].get('archived'):
                    continue
                for step in ('overview', 'chronology', 'names'):
                    response = self.api.get(f'/api/dossiers/{dossier}/{step}')
                    if response.status == 200 and (response.data or {}).get('status') == 'preparing':
                        busy.append(f'{known[dossier]["title"]} : {step}')
            if not busy:
                return round(time.monotonic() - started, 1)
            if time.monotonic() - started > timeout:
                raise Prealable('file Qwen encore occupée après attente : ' + ', '.join(busy))
            log('  file Qwen occupée : ' + ', '.join(busy[:4]))
            time.sleep(15)

    def passage(self, file=None, question=None, top_k=5):
        """Passages d'une pièce publiée par recherche rapide (aucun appel Qwen)."""
        publies = self.publies()
        if not publies:
            raise Prealable('aucune pièce indexée dans le dossier du banc')
        file = file if file in publies else next(iter(publies))
        response = self.api.search(self.bench_id, question or self.config.get('smoke_query') or 'report',
                                   top_k=top_k, analysis=False, document_ids=[publies[file]])
        if response.status != 200 or not response.data['results']:
            raise Prealable(f'recherche rapide sans résultat sur {file}')
        return file, publies[file], response.data['results']

    def enregistrement(self, test_id):
        path = self.runs / f'{test_id}.json'
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else None


# --- Registre des tests -----------------------------------------------------------------------

class Test:
    def __init__(self, fn, id, bloc, type, criticite, qwen, description, attendu, ordre):
        self.fn, self.id, self.bloc, self.type, self.criticite = fn, id, bloc, type, criticite
        self.qwen, self.description, self.attendu, self.ordre = qwen, description, attendu, ordre
        self.fonctionnalite = BLOCS[bloc]

    def meta(self):
        return dict(id=self.id, bloc=self.bloc, fonctionnalite=self.fonctionnalite, type=self.type,
                    criticite=self.criticite, qwen=self.qwen, description=self.description, attendu=self.attendu)


REGISTRE = []
_ORDRE = [0]


def test(id, bloc, type, criticite, qwen, description, attendu):
    def wrap(fn):
        _ORDRE[0] += 10
        REGISTRE.append(Test(fn, id, bloc, type, criticite, qwen, description, attendu, _ORDRE[0]))
        return fn
    return wrap


def famille(bloc, type, criticite, qwen, items):
    """Tests générés depuis la référence (une entrée par question ou tâche), placés à cet endroit."""
    def wrap(fn):
        _ORDRE[0] += 10
        base = _ORDRE[0]
        def build(ctx):
            for index, (test_id, description, attendu, param) in enumerate(items(ctx)):
                REGISTRE.append(Test(lambda c, p=param: fn(c, p), test_id, bloc, type, criticite, qwen,
                                     description, attendu, base + index / 1000))
        FAMILLES.append(build)
        return fn
    return wrap


FAMILLES = []


def resultat(verdict, observe, requete=None, brut=None, notes='', metriques=None, provisoire=False,
             jugement=None, preuves=()):
    assert verdict in VERDICTS
    return dict(verdict=verdict, observe=observe, requete=requete, brut=brut, notes=notes,
                metriques=metriques, provisoire=provisoire, jugement_requis=jugement, preuves=list(preuves))


def verifs(checks):
    """checks : [(libellé, bool)] → (verdict, texte observé)."""
    ok = [c for c in checks if c[1]]
    verdict = 'reussi' if len(ok) == len(checks) else 'echec' if not ok else 'partiel'
    return verdict, ' ; '.join(f'{label} : {"oui" if good else "NON"}' for label, good in checks)


# === SVC ======================================================================================

@test('SVC-01', 'SVC', 'contrat', 'coeur', False, 'État du backend (GET /api/health).',
      'HTTP 200, statut ok, profil d’index identique à celui relevé au gel (ingestion.json).')
def svc_health(ctx):
    r = ctx.api.get('/api/health')
    gel = ((ctx.ingestion().get('runs') or [{}])[0]).get('health')
    v, obs = verifs([('HTTP 200', r.status == 200), ('statut ok', (r.data or {}).get('status') == 'ok'),
                     ('profil identique au gel', gel is None or (r.data or {}).get('retrieval') == gel.get('retrieval'))])
    return resultat(v, obs + f' ; profil {json.dumps((r.data or {}).get("retrieval"), ensure_ascii=False)}',
                    'GET /api/health', r.brut(), notes='' if gel else 'Profil du gel absent de ingestion.json.')


@test('SVC-02', 'SVC', 'contrat', 'coeur', False, 'État des services distants (GET /api/health/services).',
      'HTTP 200 ; analyse (Qwen) et transcription (Inkling) « ok », modèles identiques au gel.')
def svc_services(ctx):
    r = ctx.api.get('/api/health/services')
    gel = ((ctx.ingestion().get('runs') or [{}])[0]).get('services') or {}
    data = r.data or {}
    checks = [('HTTP 200', r.status == 200)]
    for name in ('analysis', 'transcription'):
        checks.append((f'{name} ok', (data.get(name) or {}).get('status') == 'ok'))
        if gel.get(name):
            checks.append((f'{name} modèle du gel', (data.get(name) or {}).get('model') == gel[name].get('model')))
    v, obs = verifs(checks)
    return resultat(v, obs, 'GET /api/health/services', r.brut())


@test('SVC-03', 'SVC', 'contrat', 'coeur', False, 'Recherche rapide sans Qwen (analysis: false).',
      'HTTP 200, reranking.status « skipped », aucun appel Qwen (calls = 0), pas de bilan, des passages.')
def svc_fast(ctx):
    q = ctx.config.get('smoke_query')
    r = ctx.api.search(ctx.bench_id, q, top_k=5, analysis=False)
    data = r.data if isinstance(r.data, dict) else {}
    rr = data.get('reranking') or {}
    v, obs = verifs([('HTTP 200', r.status == 200), ('status skipped', rr.get('status') == 'skipped'),
                     ('calls = 0', rr.get('calls') == 0), ('sans bilan', data.get('assessment') is None),
                     ('des passages', bool(data.get('results')))])
    return resultat(v, obs + f' ; {len(data.get("results") or [])} passages en {r.duree} s',
                    dict(question=q, top_k=5, analysis=False), r.brut())


@test('SVC-04', 'SVC', 'contrat', 'secondaire', True, 'Repli de la recherche quand Qwen est injoignable.',
      'Classement cosinus avec avertissement, sans bilan.')
def svc_panne(ctx):
    return resultat('non_teste', 'Non simulé.', notes='Le protocole ne simule la panne de Qwen que si '
                    'l’utilisateur ferme lui-même le tunnel ; ce n’est pas le cas dans cette session.')


# === GES ======================================================================================

@test('GES-01', 'GES', 'contrat', 'coeur', False, 'Créer un dossier (dossier jetable du banc).',
      'HTTP 201, titre et langue enregistrés, dossier listé, non archivé.')
def ges_create(ctx):
    known = (ctx.etat.get('dossiers') or {}).get('jetable')
    existed = bool(known and known['dossier_id'] in ctx.dossiers())
    dossier_id = ctx.dossier_jetable()
    created = ctx.etat['dossiers']['jetable']
    listed = ctx.dossiers().get(dossier_id) or {}
    resp = created.get('response') or {}
    v, obs = verifs([('créé (HTTP 201)', bool(resp)), ('titre', listed.get('title') == created['title']),
                     ('langue', listed.get('document_language') == ctx.config.get('document_language')),
                     ('non archivé', listed.get('archived') is False)])
    return resultat(v, obs + f' ; dossier {dossier_id}',
                    dict(methode='POST', chemin='/api/dossiers',
                         corps=dict(title=created['title'], document_language=ctx.config.get('document_language'))),
                    dict(creation=resp, liste=listed),
                    notes='Dossier créé lors d’une exécution précédente, réutilisé.' if existed else '')


@test('GES-02', 'GES', 'contrat', 'secondaire', False, 'Renommer un dossier.',
      'PATCH title → HTTP 200 et nouveau titre listé ; retour au titre initial.')
def ges_rename(ctx):
    dossier = ctx.dossier_jetable()
    original = ctx.garde_mutation(dossier)['title']
    new = original + ' renommé'
    a = ctx.api('PATCH', f'/api/dossiers/{dossier}', dict(title=new))
    after = ctx.dossiers()[dossier]['title']
    b = ctx.api('PATCH', f'/api/dossiers/{dossier}', dict(title=original))
    back = ctx.dossiers()[dossier]['title']
    blank = ctx.api('PATCH', f'/api/dossiers/{dossier}', dict(title=''))
    v, obs = verifs([('renommage HTTP 200', a.status == 200), ('nouveau titre listé', after == new),
                     ('retour au titre initial', b.status == 200 and back == original),
                     ('titre vide refusé (422)', blank.status == 422)])
    return resultat(v, obs, [dict(title=new), dict(title=original), dict(title='')],
                    dict(renommage=a.brut(), retour=b.brut(), vide=blank.brut()))


def bytes_non_pdf():
    return b'Ceci n est pas un PDF (banc fonctionnel).'


@test('GES-03', 'GES', 'contrat', 'coeur', False, 'Archiver un dossier : imports et recherches refusés, carnet lisible non modifiable.',
      'Archivé listé ; recherche rapide refusée (400) ; import refusé (400, avant toute mise en file) ; '
      'carnet lisible (200) et écriture refusée (400). Le dossier est restauré à la fin.')
def ges_archive(ctx):
    dossier = ctx.dossier_jetable()
    ctx.garde_mutation(dossier)
    before = len(ctx.documents(dossier))
    a = ctx.api('PATCH', f'/api/dossiers/{dossier}', dict(archived=True))
    try:
        listed = ctx.dossiers()[dossier]
        if not listed.get('archived'):
            raise Prealable('archivage non pris en compte : import non tenté par sécurité', provisoire=False)
        s = ctx.api.search(dossier, 'test', top_k=5, analysis=False)
        # Vérifié dans src/web/service.py (submit) : require_dossier refuse le dossier archivé avant
        # toute inspection, écriture ou mise en file. Le contenu n'est pas un PDF : même si le refus
        # échouait, inspect_upload le rejetterait (415) avant la file.
        i = ctx.api.post(f'/api/dossiers/{dossier}/imports',
                         form=multipart(files=[('file', 'banc-archive.pdf', bytes_non_pdf(), 'application/pdf')]),
                         garde='dossier archivé : refus avant mise en file (service.submit)')
        after = len(ctx.documents(dossier))
        w = ctx.api.get(f'/api/dossiers/{dossier}/workspace')
        n = ctx.api.post(f'/api/dossiers/{dossier}/workspace/notes', dict(title='BENCH note refusée'))
        checks = [('archivage HTTP 200', a.status == 200), ('listé archivé', listed.get('archived') is True),
                  ('recherche refusée (400)', s.status == 400), ('import refusé (400)', i.status == 400),
                  ('aucun document ajouté', after == before), ('carnet lisible (200)', w.status == 200),
                  ('écriture du carnet refusée (400)', n.status == 400)]
    finally:
        r = ctx.api('PATCH', f'/api/dossiers/{dossier}', dict(archived=False))
    v, obs = verifs(checks)
    return resultat(v, obs + f' ; restauration de nettoyage HTTP {r.status}', 'PATCH archived=true puis contrôles',
                    dict(archivage=a.brut(), recherche=s.brut(), import_=i.brut(), carnet=w.brut(), note=n.brut(),
                         restauration=r.brut()))


@test('GES-04', 'GES', 'contrat', 'coeur', False, 'Restaurer un dossier archivé.',
      'PATCH archived=false → HTTP 200 ; dossier listé actif ; recherche rapide et écriture du carnet acceptées.')
def ges_restore(ctx):
    dossier = ctx.dossier_jetable()
    ctx.garde_mutation(dossier)
    a = ctx.api('PATCH', f'/api/dossiers/{dossier}', dict(archived=True))
    b = ctx.api('PATCH', f'/api/dossiers/{dossier}', dict(archived=False))
    listed = ctx.dossiers()[dossier]
    s = ctx.api.search(dossier, 'test', top_k=5, analysis=False)
    n = ctx.api.post(f'/api/dossiers/{dossier}/workspace/notes', dict(title='BENCH note après restauration'))
    if n.status == 201:
        ctx.api('DELETE', f'/api/dossiers/{dossier}/workspace/notes/{n.data["note_id"]}')
    v, obs = verifs([('archivage 200', a.status == 200), ('restauration 200', b.status == 200),
                     ('listé actif', listed.get('archived') is False), ('recherche acceptée (200)', s.status == 200),
                     ('écriture du carnet acceptée (201)', n.status == 201)])
    return resultat(v, obs, 'PATCH archived=true puis archived=false',
                    dict(archivage=a.brut(), restauration=b.brut(), recherche=s.brut(), note=n.brut()))


@test('GES-07', 'GES', 'contrat', 'coeur', False, 'Supprimer un dossier avec confirmation ; effet sur son carnet.',
      'Sans confirmation : 400 et dossier conservé ; avec confirmed=true : 200, dossier retiré, carnet supprimé (404).')
def ges_delete_dossier(ctx):
    dossier = ctx.dossier_jetable('suppression', 'suppression')
    ctx.garde_mutation(dossier)
    note = ctx.api.post(f'/api/dossiers/{dossier}/workspace/notes', dict(title='BENCH note à supprimer'))
    a = ctx.api('DELETE', f'/api/dossiers/{dossier}')
    kept = dossier in ctx.dossiers()
    ctx.garde_mutation(dossier)
    b = ctx.api('DELETE', f'/api/dossiers/{dossier}', query=dict(confirmed='true'))
    gone = dossier not in ctx.dossiers()
    w = ctx.api.get(f'/api/dossiers/{dossier}/workspace')
    if gone:
        ctx.etat['dossiers'].pop('suppression', None)
        ctx.etat.setdefault('supprimes', []).append(dict(dossier_id=dossier, at=utcnow()))
        ctx.save_etat()
    v, obs = verifs([('note créée', note.status == 201), ('sans confirmation : 400', a.status == 400),
                     ('dossier conservé', kept), ('avec confirmation : 200', b.status == 200),
                     ('dossier retiré', gone), ('carnet supprimé (404)', w.status == 404)])
    return resultat(v, obs, 'DELETE /api/dossiers/{id} puis ?confirmed=true',
                    dict(note=note.brut(), sans_confirmation=a.brut(), confirmation=b.brut(), carnet=w.brut()))


# === LNG (contrats sans Qwen) =================================================================

@test('LNG-01', 'LNG', 'contrat', 'coeur', False, 'Langue majoritaire du dossier du banc.',
      'Le dossier du banc est listé avec la langue de corpus.config.json.')
def lng_language(ctx):
    d = ctx.dossiers()[ctx.bench_id]
    v, obs = verifs([('langue ' + str(ctx.config.get('document_language')), d.get('document_language') == ctx.config.get('document_language'))])
    return resultat(v, obs + f' (observée : {d.get("document_language")})', 'GET /api/dossiers', d)


@test('LNG-02', 'LNG', 'contrat', 'secondaire', False, 'Changer la langue d’un dossier ; langue invalide refusée.',
      'PATCH document_language=fr → 200 et langue listée ; « de » refusée (422) ; retour à la langue initiale.')
def lng_change(ctx):
    dossier = ctx.dossier_jetable()
    ctx.garde_mutation(dossier)
    initial = ctx.dossiers()[dossier].get('document_language')
    a = ctx.api('PATCH', f'/api/dossiers/{dossier}', dict(document_language='fr'))
    fr = ctx.dossiers()[dossier].get('document_language')
    bad = ctx.api('PATCH', f'/api/dossiers/{dossier}', dict(document_language='de'))
    b = ctx.api('PATCH', f'/api/dossiers/{dossier}', dict(document_language=initial))
    back = ctx.dossiers()[dossier].get('document_language')
    v, obs = verifs([('passage en fr (200)', a.status == 200 and fr == 'fr'), ('« de » refusée (422)', bad.status == 422),
                     ('retour à la langue initiale', b.status == 200 and back == initial)])
    return resultat(v, obs, [dict(document_language='fr'), dict(document_language='de'), dict(document_language=initial)],
                    dict(fr=a.brut(), de=bad.brut(), retour=b.brut()),
                    notes='Effectué sur le dossier jetable (les synthèses d’un dossier sont invalidées par ce changement).')


# === IMP ======================================================================================

def limites_import():
    """Limites d'import du code testé (pages, caractères), lues dans src/config.py sans charger l'application."""
    text = (ROOT / 'src' / 'config.py').read_text(encoding='utf-8')
    return tuple(int(re.search(rf'^{name}\s*=\s*([\d_]+)', text, re.M).group(1))
                 for name in ('MAX_DOCUMENT_PAGES', 'MAX_DOCUMENT_CHARACTERS'))


@test('IMP-01', 'IMP', 'contrat', 'secondaire', True, 'Refus propre d’un document au-delà des limites d’import.',
      'Refus explicite citant la limite, sans passage indexé. Non mené si le document source est sous les limites.')
def imp_whole(ctx):
    pages, characters = limites_import()
    src = ctx.manifest['source']
    if not ctx.config.get('source'):
        raise Prealable(f'corpus formé de {src.get("files")} PDF séparés, chacun sous les limites d’import : '
                        'aucun document source unique à envoyer', provisoire=False)
    if src['pages'] <= pages and src['characters'] <= characters:
        # Sous les limites, l'application accepte le document : l'envoyer lancerait son import complet
        # (plus de dix heures de Qwen pour 1 337 pages) et bloquerait la file des imports.
        raise Prealable(f'le document source ({src["pages"]} pages, {src["characters"]} caractères) est sous les limites '
                        f'd’import ({pages} pages, {characters} caractères) : le refus n’est pas testable avec lui',
                        provisoire=False)
    dossier = ctx.dossier_jetable()
    ctx.garde_mutation(dossier)
    source = ROOT / ctx.config['source']
    content = source.read_bytes()
    r = ctx.api.post(f'/api/dossiers/{dossier}/imports',
                     form=multipart(files=[('file', source.name, content, 'application/pdf')]), timeout=900)
    job, waited = None, None
    if r.status in (200, 202):
        job, waited = ctx.attendre_job(r.data['job']['job_id'], timeout=1800)
    message = (job or {}).get('error') or json.dumps(r.data, ensure_ascii=False)
    limit = bool(re.search(r'1\s?000|page|caract|limite|trop', message, re.I))
    refused_upfront = 400 <= r.status < 500
    refused_job = bool(job) and job['status'] == 'error'
    verdict = 'reussi' if (refused_upfront or refused_job) and limit else 'partiel' if (refused_upfront or refused_job) else 'echec'
    obs = (f'HTTP {r.status} à l’envoi' + (f' ; tâche {job["status"]} après {waited} s : « {job.get("error")} »' if job else '')
           + f' ; message citant la limite : {"oui" if limit else "non"}')
    cleanup = None
    if job:
        ctx.garde_mutation(dossier)
        cleanup = ctx.api('DELETE', f'/api/dossiers/{dossier}/documents/{job["document_id"]}', query=dict(confirmed='true'))
    notes = ('Le PDF est accepté (202) puis mis en file ; le refus intervient à l’extraction dans la tâche '
             '(src/pdf_extraction.py, max_pages=1000).' if r.status == 202 else '')
    return resultat(verdict, obs, dict(fichier=ctx.config['source'], octets=len(content)),
                    dict(envoi=r.brut(), tache=job, nettoyage=cleanup.brut() if cleanup else None), notes=notes)


@test('IMP-02', 'IMP', 'contrat', 'coeur', True, 'Import des pièces du corpus (ingestion chronométrée).',
      'Chaque pièce du manifeste est indexée (statut done), avec ses passages et sans erreur.')
def imp_pieces(ctx):
    data = ctx.ingestion(reload=True)
    documents = ctx.documents()
    rows, done = [], 0
    for name in ctx.pieces():
        entry = data.get('pieces', {}).get(name, {})
        doc = documents.get(entry.get('document_id')) or {}
        job = doc.get('job') or {}
        rows.append(dict(piece=name, document_id=entry.get('document_id'), statut=doc.get('status'),
                         passages=job.get('passage_count'), pages=job.get('page_count'), avertissement=job.get('warning'),
                         erreur=job.get('error'), duree_import_s=(entry.get('import') or {}).get('processing_s'),
                         essais_en_erreur=len(entry.get('errors') or [])))
        done += doc.get('status') == 'done'
    total = len(rows)
    verdict = 'reussi' if done == total else 'echec' if done == 0 else 'partiel'
    failed = [r['piece'] for r in rows if r['statut'] != 'done']
    warned = [r['piece'] for r in rows if r['avertissement']]
    obs = f'{done}/{total} pièces indexées' + (f' ; non indexées : {", ".join(failed)}' if failed else '') + \
          (f' ; avec avertissement : {", ".join(warned)}' if warned else '')
    return resultat(verdict, obs, 'ingestion.json + GET documents', dict(pieces=rows),
                    metriques=dict(indexees=done, total=total), preuves=[str((ctx.out / 'ingestion.json').relative_to(ROOT))])


@test('IMP-03', 'IMP', 'contrat', 'secondaire', False, 'Doublon dans le même dossier.',
      'Réimporter une pièce déjà indexée renvoie HTTP 200, duplicate=true, le même document, sans nouvelle tâche.')
def imp_duplicate(ctx):
    publies = ctx.publies()
    if not publies:
        raise Prealable('aucune pièce indexée')
    file, doc = next(iter(publies.items()))
    before = ctx.documents()
    if before[doc]['status'] != 'done':
        raise Prealable('pièce non indexée : doublon non tenté par sécurité')
    # Vérifié dans src/web/service.py (submit) : un doublon d'une tâche terminée, dont l'artefact
    # existe (statut « done » dans GET documents), est renvoyé avant toute mise en file.
    content = (ctx.out / 'corpus' / file).read_bytes()
    r = ctx.api.post(f'/api/dossiers/{ctx.bench_id}/imports',
                     form=multipart(files=[('file', file, content, 'application/pdf')]),
                     garde='doublon d’une pièce indexée : renvoyé avant la file (service.submit)')
    after = ctx.documents()
    job = (r.data or {}).get('job') or {}
    v, obs = verifs([('HTTP 200', r.status == 200), ('duplicate = true', (r.data or {}).get('duplicate') is True),
                     ('même document', job.get('document_id') == doc), ('statut done', job.get('status') == 'done'),
                     ('aucun document ajouté', len(after) == len(before))])
    return resultat(v, obs, dict(fichier=file, dossier=ctx.bench_id), r.brut())


def diagnostic(ctx, name):
    path = ctx.out / 'diagnostic' / name
    return path, json.loads(path.read_text(encoding='utf-8'))


def imp_quote_generique(ctx):
    """Sans diagnostic propre au banc : les pièces dont le texte contient un guillemet droit sont-elles indexées ?"""
    data, documents = ctx.ingestion(reload=True), ctx.documents()
    rows = {}
    for name in ctx.pieces():
        txt = ctx.out / 'texte' / name.replace('.pdf', '.txt')
        count = txt.read_text(encoding='utf-8').count('"') if txt.exists() else 0
        if count:
            doc = documents.get(data.get('pieces', {}).get(name, {}).get('document_id')) or {}
            rows[name] = dict(guillemets=count, statut=doc.get('status'), erreur=(doc.get('job') or {}).get('error'))
    if not rows:
        raise Prealable('aucune pièce du corpus ne contient de guillemet droit', provisoire=False)
    done = sum(r['statut'] == 'done' for r in rows.values())
    verdict = 'reussi' if done == len(rows) else 'echec' if done == 0 else 'partiel'
    terminee, _ = ctx.ingestion_terminee()
    return resultat(verdict, f'{done}/{len(rows)} pièces contenant un guillemet droit indexées : '
                    + '; '.join(f'{n} ({r["guillemets"]}) → {r["statut"]}' for n, r in rows.items()),
                    'texte/ + GET documents', dict(confrontation=rows), provisoire=not terminee)


def imp_anchor_generique(ctx):
    """Sans diagnostic propre au banc : découpage thématique sans repli en extraits techniques, pièce par pièce."""
    documents, rows = ctx.documents(), {}
    for name, doc in ctx.docmap().items():
        job = (documents.get(doc) or {}).get('job') or {}
        rows[name] = dict(statut=job.get('status'), passages=job.get('passage_count'), avertissement=job.get('warning'))
    if not rows:
        raise Prealable('aucune pièce importée')
    # Seuls les avertissements de découpage comptent : celui des pages sans texte est un signalement attendu.
    repli = lambda w: bool(w) and ('Découpage thématique' in w or 'limite de génération' in w)
    clean = [n for n, r in rows.items() if r['statut'] == 'done' and not repli(r['avertissement'])]
    warned = [n for n, r in rows.items() if repli(r['avertissement'])]
    verdict = 'reussi' if len(clean) == len(rows) else 'partiel' if clean else 'echec'
    terminee, _ = ctx.ingestion_terminee()
    return resultat(verdict, f'{len(clean)}/{len(rows)} pièces découpées sans repli'
                    + (f' ; repli signalé : {", ".join(warned)}' if warned else ''),
                    'GET documents', dict(pieces=rows), provisoire=not terminee)


@test('IMP-04', 'IMP', 'contrat', 'coeur', False, 'Import d’un PDF valide contenant un guillemet droit (rapport 2).',
      'La pièce, sous les limites, est indexée ; à défaut, une erreur exacte (et non une panne de tunnel).')
def imp_quote(ctx):
    if not (ctx.out / 'diagnostic' / 'rapport-02-fenetre-5970.json').exists():
        return imp_quote_generique(ctx)
    path, diag = diagnostic(ctx, 'rapport-02-fenetre-5970.json')
    data = ctx.ingestion(reload=True)
    documents = ctx.documents()
    texte = ctx.out / 'texte'
    predicted = {}
    for name in ctx.pieces():
        txt = texte / name.replace('.pdf', '.txt')
        if txt.exists():
            count = txt.read_text(encoding='utf-8').count('"')
            if count:
                predicted[name] = count
    confront = {}
    for name in predicted:
        entry = data.get('pieces', {}).get(name, {})
        doc = documents.get(entry.get('document_id')) or {}
        job = doc.get('job') or {}
        confront[name] = dict(guillemets=predicted[name], statut=doc.get('status') or entry.get('status'),
                              erreur=job.get('error'), avertissement=job.get('warning'),
                              essais_en_erreur=len(entry.get('errors') or []))
    attempt = diag['attempts'][0]
    gen = attempt.get('generation') or {}
    target = 'koblenz-rapport-02.pdf'
    status = confront.get(target, {}).get('statut')
    terminee, _ = ctx.ingestion_terminee()
    obs = (f'Rapport 2 : statut {status}, erreur « {confront.get(target, {}).get("erreur")} ». Fenêtre {diag["window"]} : '
           f'{gen.get("output_tokens")} jetons générés en {gen.get("server_seconds")} s, done_reason={gen.get("done_reason")}. '
           'Prédiction (pièces contenant un guillemet droit) confrontée : '
           + '; '.join(f'{n} ({c["guillemets"]}) → {c["statut"]}' for n, c in confront.items()))
    verdict = 'reussi' if status == 'done' else 'echec'
    notes = ('Cause diagnostiquée hors application : Qwen recopie le guillemet droit de la source sans l’échapper dans '
             'sa sortie JSON contrainte ; la chaîne se ferme et la génération tourne à vide jusqu’à num_predict '
             '(16 384 jetons). Le message affiché (« vérifiez le tunnel ») est trompeur : le tunnel fonctionnait.')
    if not terminee:
        notes += ' Confrontation provisoire : ingestion en cours.'
    return resultat(verdict, obs, 'diagnostic + ingestion.json + GET documents',
                    dict(diagnostic={k: v for k, v in attempt.items() if k not in ('raw_head', 'raw_tail')},
                         confrontation=confront),
                    notes=notes, provisoire=not terminee, metriques=dict(prediction=confront),
                    preuves=[str(path.relative_to(ROOT)), str((ctx.out / 'ingestion.json').relative_to(ROOT))])


@test('IMP-05', 'IMP', 'contrat', 'secondaire', False, 'Découpage thématique du rapport 1 (contrôle d’ancrage).',
      'Découpage thématique Qwen accepté, sans repli en extraits techniques.')
def imp_anchor(ctx):
    if not (ctx.out / 'diagnostic' / 'rapport-01-fenetre-0.json').exists():
        return imp_anchor_generique(ctx)
    path, diag = diagnostic(ctx, 'rapport-01-fenetre-0.json')
    doc = ctx.docmap().get('koblenz-rapport-01.pdf')
    job = (ctx.documents().get(doc) or {}).get('job') or {}
    finding = (diag.get('findings') or [{}])[0]
    obs = (f'Statut {job.get("status")}, {job.get("passage_count")} passages, avertissement « {job.get("warning")} ». '
           f'Fenêtre 0 refusée : préfixe conforme sur {finding.get("prefix_ok")} caractères puis écart '
           f'(modèle « …{finding.get("model", "")[60:90]}… » / source « …{finding.get("source", "")[60:90]}… »).')
    verdict = 'reussi' if job.get('status') == 'done' and not job.get('warning') else \
        'partiel' if job.get('status') == 'done' else 'echec'
    return resultat(verdict, obs, 'diagnostic + GET documents', dict(job=job, diagnostic=diag),
                    notes='Qwen omet un caractère isolé de la source (appel de note « 1 » entre l’en-tête et le titre) ; '
                          'le contrôle fidelity refuse la fenêtre et tout le document passe en extraits techniques. '
                          'Le document reste recherchable.',
                    preuves=[str(path.relative_to(ROOT))])


@test('IMP-06', 'IMP', 'contrat', 'coeur', True, 'Import d’un fichier texte (pièce auxiliaire) dans le dossier jetable.',
      'Tâche terminée (done), passages créés par découpage local, sans pages.')
def imp_text(ctx):
    dossier = ctx.dossier_jetable()
    ctx.garde_mutation(dossier)
    path = ctx.out / 'auxiliaires' / ctx.manifest['auxiliaries']['text_fixture']['file']
    r = ctx.api.post(f'/api/dossiers/{dossier}/imports',
                     form=multipart(files=[('file', path.name, path.read_bytes(), 'text/plain')]), timeout=300)
    job, waited = (ctx.attendre_job(r.data['job']['job_id']) if r.status in (200, 202) else (None, None))
    if job:
        ctx.etat['texte_jetable'] = job['document_id']
        ctx.save_etat()
    stages = job.get('stage') if job else None
    v, obs = verifs([('accepté (202 ou doublon 200)', r.status in (200, 202)), ('tâche done', bool(job) and job['status'] == 'done'),
                     ('passages > 0', bool(job) and (job.get('passage_count') or 0) > 0),
                     ('sans pages', bool(job) and not job.get('page_count'))])
    return resultat(v, obs + f' ; {job and job.get("passage_count")} passages en {waited} s (étape finale « {stages} »)',
                    dict(fichier=str(path.relative_to(ROOT)), dossier=dossier), dict(envoi=r.brut(), tache=job))


@test('IMP-07', 'IMP', 'contrat', 'coeur', False, 'Alignement passages / source / pages.',
      'Chaque passage renvoyé est un sous-texte exact (aux blancs près) des pages qu’il annonce dans la pièce source.')
def imp_alignment(ctx):
    publies = ctx.publies()
    if not publies:
        raise Prealable('aucune pièce indexée')
    queries = [ctx.config.get('smoke_query') or 'report', *terme(ctx, 'alignement')]
    rows, bad, checked = [], [], 0
    for file, doc in publies.items():
        job = ctx.documents()[doc].get('job') or {}
        seen = {}
        for q in queries:
            r = ctx.api.search(ctx.bench_id, q, top_k=100, candidate_k=100, analysis=False, document_ids=[doc])
            for hit in r.data.get('results', []):
                seen.setdefault(hit['passage_id'], hit)
        ok = 0
        for hit in seen.values():
            ps, pe = hit.get('page_start'), hit.get('page_end')
            pages = len(ctx.pdf_pages(file))
            good = ps is not None and 1 <= ps <= (pe or ps) <= pages and norm(hit['text']) in norm(ctx.page_text(file, ps, pe))
            ok += good
            if not good:
                bad.append(dict(piece=file, passage_id=hit['passage_id'], pages=[ps, pe], debut=hit['text'][:120]))
        checked += len(seen)
        rows.append(dict(piece=file, passages_annonces=job.get('passage_count'), passages_verifies=len(seen), alignes=ok))
    terminee, _ = ctx.ingestion_terminee()
    verdict = 'reussi' if not bad and checked else 'echec' if checked and len(bad) == checked else 'partiel' if bad else 'non_teste'
    obs = '; '.join(f'{r["piece"]} : {r["alignes"]}/{r["passages_verifies"]} alignés (sur {r["passages_annonces"]})' for r in rows)
    return resultat(verdict, obs, dict(requetes=queries, top_k=100, candidate_k=100, analysis=False),
                    dict(pieces=rows, desalignes=bad), metriques=dict(verifies=checked, desalignes=len(bad)),
                    provisoire=not terminee,
                    notes='Passages collectés par recherches rapides filtrées (100 candidats par requête) ; texte de '
                          'référence : pypdf sur les pièces du corpus.')


@test('IMP-08', 'IMP', 'contrat', 'coeur', False, 'Un document n’est recherchable qu’une fois sa tâche terminée.',
      'Aucun passage d’un document en attente, en cours ou en erreur, filtré ou non.')
def imp_searchable(ctx):
    # Dossier du banc d'abord ; à défaut, un dossier jetable du banc qui contient un document non terminé.
    dossiers = [ctx.bench_id] + [v['dossier_id'] for v in ctx.etat.get('dossiers', {}).values()]
    known = ctx.dossiers()
    dossier, pending = None, {}
    for candidate in dossiers:
        if candidate in known:
            pending = {d: v for d, v in ctx.documents(candidate).items() if v['status'] != 'done'}
            if pending:
                dossier = candidate
                break
    if not pending:
        raise Prealable('aucun document non terminé dans les dossiers du banc au moment du test')
    rows, leaks = [], []
    for doc, v in pending.items():
        r = ctx.api.search(dossier, ctx.config.get('smoke_query'), top_k=20, analysis=False, document_ids=[doc])
        n = len(r.data.get('results', [])) if r.status == 200 else None
        rows.append(dict(document=v['name'], statut=v['status'], etape=(v.get('job') or {}).get('stage'), http=r.status, resultats=n))
        if n:
            leaks.append(v['name'])
    r = ctx.api.search(dossier, ctx.config.get('smoke_query'), top_k=100, candidate_k=100, analysis=False)
    unfiltered = [h['document_id'] for h in r.data.get('results', []) if h['document_id'] in pending]
    v, obs = verifs([('aucun passage filtré', not leaks), ('aucun passage sans filtre', not unfiltered)])
    return resultat(v, obs + f' ; dossier « {known[dossier]["title"]} » ; '
                    + '; '.join(f'{x["document"]} ({x["statut"]}) : {x["resultats"]} résultat(s)' for x in rows),
                    'recherche rapide filtrée sur chaque document non terminé, puis sans filtre',
                    dict(filtrees=rows, sans_filtre=r.brut()))


# === REC : contrats sans Qwen =================================================================

@test('REC-C01', 'REC', 'contrat', 'coeur', False, 'Curseur top_k (1 à 100, entier strict).',
      'Nombre de résultats = min(top_k, candidats) ; 0, 101 et "5" refusés (422).')
def rec_topk(ctx):
    checks, raw = [], {}
    for k in (1, 3, 10):
        r = ctx.api.search(ctx.bench_id, ctx.config.get('smoke_query'), top_k=k, analysis=False)
        cand = r.data['reranking']['candidate_count']
        checks.append((f'top_k={k} → {len(r.data["results"])} résultats', len(r.data['results']) == min(k, cand)))
        raw[f'top_k={k}'] = r.brut()
    for bad in (0, 101, '5'):
        r = ctx.api.search(ctx.bench_id, 'test', top_k=bad, analysis=False)
        checks.append((f'top_k={bad!r} refusé (422)', r.status == 422))
        raw[f'top_k={bad!r}'] = r.brut()
    v, obs = verifs(checks)
    return resultat(v, obs, 'recherche rapide, top_k variable', raw)


@test('REC-C02', 'REC', 'contrat', 'secondaire', False, 'Curseur candidate_k (1 à 100, 50 par défaut).',
      'candidate_count = min(candidate_k, passages) ; défaut 50 ; 0 et 101 refusés (422).')
def rec_candidates(ctx):
    publies = ctx.publies()
    total = sum((ctx.documents()[d].get('job') or {}).get('passage_count') or 0 for d in publies.values())
    checks, raw = [], {}
    for c in (None, 3, 100):
        params = dict(top_k=5, analysis=False)
        if c is not None:
            params['candidate_k'] = c
        r = ctx.api.search(ctx.bench_id, ctx.config.get('smoke_query'), **params)
        expected = min(50 if c is None else c, total)
        got = r.data['reranking']['candidate_count']
        checks.append((f'candidate_k={c} → {got} candidats (attendu {expected})', got == expected))
        checks.append((f'candidate_k={c} → résultats ≤ top_k', len(r.data['results']) == min(5, got)))
        raw[f'candidate_k={c}'] = r.brut()
    for bad in (0, 101):
        r = ctx.api.search(ctx.bench_id, 'test', top_k=5, candidate_k=bad, analysis=False)
        checks.append((f'candidate_k={bad} refusé (422)', r.status == 422))
        raw[f'candidate_k={bad}'] = r.brut()
    v, obs = verifs(checks)
    return resultat(v, obs, 'recherche rapide, candidate_k variable', raw,
                    notes=f'{total} passages indexés au moment du test.')


@test('REC-C03', 'REC', 'contrat', 'secondaire', False, 'Diversification des documents (diversify).',
      'retrieval.diversify vrai ; chaque pièce publiée représentée parmi les candidats quand le budget le permet ; '
      'au moins autant de pièces que sans diversification.')
def rec_diversify(ctx):
    publies = ctx.publies()
    terminee, _ = ctx.ingestion_terminee()
    if len(publies) < 2:
        raise Prealable(f'{len(publies)} pièce(s) indexée(s) : au moins deux sont nécessaires')
    budget = max(10, 2 * len(publies) + 2)
    q = terme(ctx, 'nom')
    a = ctx.api.search(ctx.bench_id, q, top_k=budget, candidate_k=budget, analysis=False)
    b = ctx.api.search(ctx.bench_id, q, top_k=budget, candidate_k=budget, analysis=False, diversify=True)
    docs_a = {h['document_id'] for h in a.data['results']}
    docs_b = {h['document_id'] for h in b.data['results']}
    v, obs = verifs([('drapeau diversify', b.data.get('retrieval', {}).get('diversify') is True),
                     ('toutes les pièces publiées représentées', set(publies.values()) <= docs_b),
                     ('au moins autant de pièces', len(docs_b) >= len(docs_a))])
    return resultat(v, obs + f' ; pièces : {len(docs_a)} sans, {len(docs_b)} avec (sur {len(publies)})',
                    dict(question=q, top_k=budget, candidate_k=budget, analysis=False, diversify=[False, True]),
                    dict(sans=a.brut(), avec=b.brut()), provisoire=not terminee)


@test('REC-C04', 'REC', 'contrat', 'coeur', False, 'Filtre document_ids.',
      'Résultats limités aux documents choisis ; liste vide → aucun résultat ; document inconnu refusé (400).')
def rec_filter(ctx):
    publies = ctx.publies()
    if not publies:
        raise Prealable('aucune pièce indexée')
    doc = next(iter(publies.values()))
    a = ctx.api.search(ctx.bench_id, terme(ctx, 'nom'), top_k=10, analysis=False, document_ids=[doc])
    b = ctx.api.search(ctx.bench_id, terme(ctx, 'nom'), top_k=10, analysis=False, document_ids=[])
    c = ctx.api.search(ctx.bench_id, terme(ctx, 'nom'), top_k=10, analysis=False, document_ids=['DOC-inexistant-banc'])
    v, obs = verifs([('filtre respecté', a.status == 200 and a.data['results'] and all(h['document_id'] == doc for h in a.data['results'])),
                     ('liste vide → 0 résultat', b.status == 200 and b.data['results'] == []),
                     ('document inconnu refusé (400)', c.status == 400)])
    return resultat(v, obs, dict(document_ids=[[doc], [], ['DOC-inexistant-banc']]),
                    dict(filtre=a.brut(), vide=b.brut(), inconnu=c.brut()))


@test('REC-C05', 'REC', 'contrat', 'coeur', False, 'Étanchéité entre dossiers (périmètre et filtres).',
      'Un autre dossier ne renvoie aucun passage du banc ; un document du banc refusé en filtre d’un autre dossier '
      '(400) ; les résultats du banc ne viennent que du banc.')
def rec_isolation(ctx):
    other = ctx.dossier_jetable()
    publies = ctx.publies()
    if not publies:
        raise Prealable('aucune pièce indexée')
    doc = next(iter(publies.values()))
    bench_docs = set(ctx.documents())
    other_docs = set(ctx.documents(other))
    q = ctx.config.get('smoke_query')
    a = ctx.api.search(other, q, top_k=100, candidate_k=100, analysis=False)
    b = ctx.api.search(other, q, top_k=5, analysis=False, document_ids=[doc])
    c = ctx.api.search(ctx.bench_id, q, top_k=100, candidate_k=100, analysis=False)
    v, obs = verifs([('aucun passage du banc dans l’autre dossier', a.status == 200 and not any(h['document_id'] in bench_docs for h in a.data['results'])),
                     ('résultats de l’autre dossier limités à ses documents', a.status == 200 and all(h['document_id'] in other_docs for h in a.data['results'])),
                     ('filtre croisé refusé (400)', b.status == 400),
                     ('résultats du banc limités au banc', all(h['document_id'] in bench_docs and h['dossier_id'] == ctx.bench_id for h in c.data['results']))])
    return resultat(v, obs + f' ; autre dossier : {len(other_docs)} document(s), {len(a.data.get("results", []))} résultat(s)',
                    dict(autre_dossier=other, filtre_croise=[doc]), dict(autre=a.brut(), croise=b.brut(), banc=c.brut()))


@test('REC-C07', 'REC', 'contrat', 'secondaire', False, 'Modes de recherche refusés.',
      'mode « hybrid » ou « keyword » refusé (422) ; « semantic » accepté.')
def rec_modes(ctx):
    raw, checks = {}, []
    for mode, expected in (('hybrid', 422), ('keyword', 422), ('semantic', 200)):
        r = ctx.api.search(ctx.bench_id, terme(ctx, 'nom'), top_k=3, analysis=False, mode=mode)
        checks.append((f'mode {mode} → {expected}', r.status == expected))
        raw[mode] = r.brut()
    v, obs = verifs(checks)
    return resultat(v, obs, 'recherche rapide avec mode', raw)


@test('REC-C08', 'REC', 'contrat', 'secondaire', False, 'Validation des entrées de recherche.',
      'Question vide ou blanche, diversify non booléen : 422 ; dossier inconnu : 404.')
def rec_validation(ctx):
    raw, checks = {}, []
    for label, body in (('question vide', dict(question='', top_k=5, analysis=False)),
                        ('question blanche', dict(question='   ', top_k=5, analysis=False)),
                        ('diversify « oui »', dict(question=terme(ctx, 'nom'), top_k=5, analysis=False, diversify='oui'))):
        r = ctx.api.post(f'/api/dossiers/{ctx.bench_id}/search', body)
        checks.append((f'{label} → 422', r.status == 422))
        raw[label] = r.brut()
    r = ctx.api.search('DOS-inexistant-banc', terme(ctx, 'nom'), top_k=5, analysis=False)
    checks.append(('dossier inconnu → 404', r.status == 404))
    raw['dossier inconnu'] = r.brut()
    v, obs = verifs(checks)
    return resultat(v, obs, 'recherches invalides', raw)


# === CAR ======================================================================================

def carnet(ctx):
    return f'/api/dossiers/{ctx.bench_id}/workspace'


def car_snapshot(ctx):
    return ctx.api.get(carnet(ctx)).data


def car_item(ctx, text, origin='search', **extra):
    file, doc, hits = ctx.passage()
    hit = hits[0]
    body = dict(document_id=doc, document_name=hit['name'], text=text, origin=origin, **extra)
    return ctx.api.post(carnet(ctx) + '/items', body)


def sentences(text):
    return [s.strip() for s in re.split(r'(?<=[.!?])\s+', ' '.join(text.split())) if len(s.strip()) > 40]


def car_entity(ctx, kind, name, aliases=(), role='', item_ids=()):
    snap = car_snapshot(ctx)
    found = next((e for e in snap['entities'] if e['kind'] == kind and e['name'] == name), None)
    if found:
        return found, None
    r = ctx.api.post(carnet(ctx) + '/entities', dict(kind=kind, name=name, aliases=list(aliases), role=role,
                                                     item_ids=list(item_ids)))
    return r.data, r


@test('CAR-01', 'CAR', 'contrat', 'coeur', False, 'Épingler un passage depuis la recherche.',
      'HTTP 201, texte exact conservé avec ses positions ; un second épinglage renvoie le même passage (200).')
def car_pin_search(ctx):
    ctx.garde_mutation(ctx.bench_id, jetable=False)
    file, doc, hits = ctx.passage()
    hit = hits[0]
    body = dict(document_id=doc, document_name=hit['name'], text=hit['text'], origin='search',
                page=hit.get('page_start'), question=ctx.config.get('smoke_query'))
    a = ctx.api.post(carnet(ctx) + '/items', body)
    b = ctx.api.post(carnet(ctx) + '/items', body)
    item = a.data or {}
    ctx.etat['item_recherche'] = item.get('item_id')
    ctx.save_etat()
    v, obs = verifs([('épinglage 201 (ou 200 si déjà épinglé)', a.status in (200, 201)), ('texte exact', item.get('text') == hit['text']),
                     ('positions connues', item.get('start') is not None and item.get('end') is not None),
                     ('second épinglage : même passage (200)', b.status == 200 and (b.data or {}).get('item_id') == item.get('item_id'))])
    return resultat(v, obs, body, dict(premier=a.brut(), second=b.brut()),
                    notes='Déjà épinglé lors d’une exécution précédente.' if a.status == 200 else '')


@test('CAR-02', 'CAR', 'contrat', 'coeur', False, 'Épingler une sélection du lecteur (blancs différents).',
      'Le serveur retrouve la sélection aux blancs près et conserve le sous-texte exact de la pièce.')
def car_pin_reader(ctx):
    ctx.garde_mutation(ctx.bench_id, jetable=False)
    file, doc, hits = ctx.passage(question=terme(ctx, 'question_passage'))
    parts = sentences(hits[0]['text'])
    if not parts:
        raise Prealable('aucune phrase exploitable')
    exact = parts[len(parts) // 2]
    selection = '\n'.join(exact.split(' '))  # retours à la ligne au lieu des espaces
    r = ctx.api.post(carnet(ctx) + '/items', dict(document_id=doc, document_name=hits[0]['name'], text=selection,
                                                  origin='reader', page=hits[0].get('page_start')))
    item = r.data or {}
    v, obs = verifs([('accepté (201/200)', r.status in (200, 201)), ('texte égal aux blancs près', norm(item.get('text')) == norm(exact)),
                     ('sous-texte exact du passage', squash(item.get('text')) in squash(hits[0]['text']))])
    return resultat(v, obs, dict(texte_envoye=selection, origin='reader'), r.brut())


@test('CAR-03', 'CAR', 'contrat', 'secondaire', False, 'Épingler depuis les autres origines (analyse, chronologie, synthèse, profil).',
      'Chaque origine acceptée (201/200) avec le texte exact ; la mention de chronologie conservée.')
def car_pin_origins(ctx):
    ctx.garde_mutation(ctx.bench_id, jetable=False)
    file, doc, hits = ctx.passage(question='indictment charges')
    parts = sentences(' '.join(h['text'] for h in hits if h['document_id'] == doc))
    checks, raw, missing = [], {}, []
    # Analyse : le texte d'une citation est un sous-texte de la pièce ; origine éprouvée avec une phrase de passage.
    if parts:
        r = ctx.api.post(carnet(ctx) + '/items', dict(document_id=doc, document_name=hits[0]['name'], text=parts[0],
                                                      origin='analysis', question='banc : origine analyse'))
        checks.append(('origine analyse', r.status in (200, 201) and norm(r.data.get('text')) == norm(parts[0])
                       and r.data.get('origin') == 'analysis'))
        raw['analysis'] = r.brut()
    chrono = ctx.api.get(f'/api/dossiers/{ctx.bench_id}/chronology').data
    mention = next((m for m in chrono.get('mentions', []) if m.get('content_kind') is None), None)
    if mention:
        r = ctx.api.post(carnet(ctx) + '/items', dict(
            document_id=mention['document_id'], document_name=mention['name'], text=mention['quote'], origin='chronology',
            start=mention['start'], end=mention['end'], page=mention.get('page'), mention_id=mention['mention_id'],
            mention={k: mention[k] for k in ('date_text', 'date_start', 'date_end', 'label', 'modality') if k in mention}))
        checks.append(('origine chronologie (mention conservée)', r.status in (200, 201) and r.data.get('mention_id') == mention['mention_id']))
        raw['chronology'] = r.brut()
    else:
        missing.append(f'chronologie (statut {chrono.get("status")})')
    overview = ctx.api.get(f'/api/dossiers/{ctx.bench_id}/overview').data
    ref = next(iter(overview.get('sources') or {}), None)
    if ref:
        source = ctx.api.get(f'/api/dossiers/{ctx.bench_id}/overview/sources/{ref}').data
        r = ctx.api.post(carnet(ctx) + '/items', dict(document_id=source['document_id'], document_name=source['name'],
                                                      text=source['text'], origin='summary', page=source.get('page'),
                                                      start=source.get('start'), end=source.get('end')))
        checks.append(('origine synthèse', r.status in (200, 201)))
        raw['summary'] = r.brut()
    else:
        missing.append(f'synthèse (statut {overview.get("status")})')
    names = ctx.api.get(f'/api/dossiers/{ctx.bench_id}/names').data
    detail = None
    for name in names.get('names', [])[:5]:
        profile = ctx.api.get(f'/api/dossiers/{ctx.bench_id}/names/{name["name_id"]}').data
        detail = next((d for d in profile.get('details', []) if d.get('quote') and d.get('content_kind') is None), None)
        if detail:
            break
    if detail:
        r = ctx.api.post(carnet(ctx) + '/items', dict(document_id=detail['document_id'],
                                                      document_name=detail.get('document_name') or 'pièce',
                                                      text=detail['quote'], origin='profile', page=detail.get('page')))
        checks.append(('origine profil', r.status in (200, 201)))
        raw['profile'] = r.brut()
    else:
        missing.append(f'profil (relevé des noms : {names.get("status")})')
    if not checks:
        raise Prealable('aucune origine disponible')
    v, obs = verifs(checks)
    if missing and v == 'reussi':
        v = 'partiel'
    terminee, _ = ctx.ingestion_terminee()
    return resultat(v, obs + (f' ; non testées : {", ".join(missing)}' if missing else ''), 'POST /workspace/items par origine', raw,
                    provisoire=bool(missing) or not terminee,
                    notes='L’origine « analyse » est éprouvée avec une phrase de passage : le contrat serveur ne dépend pas '
                          'de l’analyse qui a produit la citation.')


@test('CAR-04', 'CAR', 'contrat', 'coeur', False, 'Refus d’un extrait introuvable.',
      'Texte absent de la pièce : 422 ; positions incohérentes : 422 ; document inconnu : 404.')
def car_refuse(ctx):
    ctx.garde_mutation(ctx.bench_id, jetable=False)
    file, doc, hits = ctx.passage()
    base = dict(document_id=doc, document_name=hits[0]['name'], origin='search')
    a = ctx.api.post(carnet(ctx) + '/items', dict(base, text='Phrase inventée par le banc, absente de toute pièce.'))
    # Positions décalées de 7 caractères par rapport au texte envoyé : ne peuvent pas correspondre.
    probe = hits[0]['text'][:80]
    b = ctx.api.post(carnet(ctx) + '/items', dict(base, text=probe, start=7, end=7 + len(probe)))
    if b.status in (200, 201):  # nettoyage si le serveur l'a accepté à tort
        ctx.api('DELETE', carnet(ctx) + f'/items/{b.data["item_id"]}')
    c = ctx.api.post(carnet(ctx) + '/items', dict(base, document_id='DOC-inexistant-banc', text=terme(ctx, 'nom')))
    v, obs = verifs([('texte inventé → 422', a.status == 422), ('positions incohérentes → 422', b.status == 422),
                     ('document inconnu → 404', c.status == 404)])
    return resultat(v, obs, 'épinglages invalides', dict(invente=a.brut(), positions=b.brut(), inconnu=c.brut()),
                    notes='Positions : texte des 80 premiers caractères d’un passage, annoncé 7 caractères plus loin.')


@test('CAR-05', 'CAR', 'contrat', 'secondaire', False, 'Statuts et annotation d’un passage.',
      'Les quatre statuts et un commentaire sont enregistrés ; statut inconnu refusé (422).')
def car_status(ctx):
    item = ctx.etat.get('item_recherche')
    if not item:
        raise Prealable('aucun passage épinglé (CAR-01)')
    checks, raw = [], {}
    for status in ('confirmed', 'contradicted', 'dismissed', 'to_check'):
        r = ctx.api('PATCH', carnet(ctx) + f'/items/{item}', dict(status=status, comment=f'BENCH statut {status}'))
        checks.append((status, r.status == 200 and r.data.get('status') == status and r.data.get('comment') == f'BENCH statut {status}'))
        raw[status] = r.brut()
    r = ctx.api('PATCH', carnet(ctx) + f'/items/{item}', dict(status='faux'))
    checks.append(('statut inconnu → 422', r.status == 422))
    raw['faux'] = r.brut()
    v, obs = verifs(checks)
    return resultat(v, obs, 'PATCH /workspace/items/{id}', raw)


@test('CAR-06', 'CAR', 'contrat', 'secondaire', False, 'Notes liées à des passages.',
      'Note créée (201) avec ses passages, modifiable ; titre blanc refusé (422).')
def car_notes(ctx):
    ctx.garde_mutation(ctx.bench_id, jetable=False)
    item = ctx.etat.get('item_recherche')
    if not item:
        raise Prealable('aucun passage épinglé (CAR-01)')
    snap = car_snapshot(ctx)
    note = next((n for n in snap['notes'] if n['title'] == 'BENCH — note du banc'), None)
    a = None
    if not note:
        a = ctx.api.post(carnet(ctx) + '/notes', dict(title='BENCH — note du banc', body='Note écrite par le banc fonctionnel.', item_ids=[item]))
        note = a.data
    b = ctx.api('PATCH', carnet(ctx) + f'/notes/{note["note_id"]}', dict(body='Note modifiée par le banc fonctionnel.', item_ids=[item]))
    c = ctx.api.post(carnet(ctx) + '/notes', dict(title='   '))
    stored = next(n for n in car_snapshot(ctx)['notes'] if n['note_id'] == note['note_id'])
    v, obs = verifs([('note créée', a is None or a.status == 201), ('modification 200', b.status == 200),
                     ('texte et passages enregistrés', stored['body'] == 'Note modifiée par le banc fonctionnel.' and stored['item_ids'] == [item]),
                     ('titre blanc → 422', c.status == 422)])
    return resultat(v, obs, 'POST/PATCH /workspace/notes', dict(creation=a.brut() if a else None, modification=b.brut(), blanc=c.brut(), note=stored))


@test('CAR-07', 'CAR', 'contrat', 'coeur', False, 'Protagonistes, rôles et variantes.',
      'Protagonistes créés avec type, rôle, variantes et passages ; variante ajoutée ; doublon (même type et nom) refusé.')
def car_entities(ctx):
    ctx.garde_mutation(ctx.bench_id, jetable=False)
    item = ctx.etat.get('item_recherche')
    p1, p2, org = terme(ctx, 'personne_1'), terme(ctx, 'personne_2'), terme(ctx, 'organisation')
    raslan, r1 = car_entity(ctx, 'person', p1['nom'], p1['variantes'], p1['role'], [item] if item else [])
    gharib, r2 = car_entity(ctx, 'person', p2['nom'], p2['variantes'], p2['role'])
    branch, r3 = car_entity(ctx, 'organization', org['nom'], org['variantes'], '')
    p = ctx.api('PATCH', carnet(ctx) + f'/entities/{raslan["entity_id"]}', dict(aliases=p1['variantes_apres']))
    d = ctx.api.post(carnet(ctx) + '/entities', dict(kind='person', name=p1['nom']))
    stored = next(e for e in car_snapshot(ctx)['entities'] if e['entity_id'] == raslan['entity_id'])
    ctx.etat['entites'] = dict(raslan=raslan['entity_id'], gharib=gharib['entity_id'], branch=branch['entity_id'])
    ctx.save_etat()
    v, obs = verifs([('créations', all(r is None or r.status == 201 for r in (r1, r2, r3))),
                     ('variante ajoutée', p.status == 200 and stored['aliases'] == p1['variantes_apres']),
                     ('rôle', stored['role'] == p1['role']), ('doublon refusé (4xx)', 400 <= d.status < 500)])
    return resultat(v, obs + f' ; doublon → HTTP {d.status}', 'POST/PATCH /workspace/entities',
                    dict(creations=[r.brut() if r else 'existant' for r in (r1, r2, r3)], variante=p.brut(), doublon=d.brut(), stocke=stored))


@test('CAR-08', 'CAR', 'contrat', 'secondaire', False, 'Relations entre protagonistes.',
      'Relation créée (201) avec statut et passages ; statut modifiable ; relation d’un protagoniste vers lui-même refusée.')
def car_relations(ctx):
    ctx.garde_mutation(ctx.bench_id, jetable=False)
    ents = ctx.etat.get('entites')
    if not ents:
        raise Prealable('protagonistes absents (CAR-07)')
    item = ctx.etat.get('item_recherche')
    snap = car_snapshot(ctx)
    label = terme(ctx, 'relation')
    rel = next((r for r in snap['relations'] if r['label'] == label), None)
    a = None
    if not rel:
        a = ctx.api.post(carnet(ctx) + '/relations', dict(source_entity=ents['raslan'], target_entity=ents['branch'],
                                                          label=label, item_ids=[item] if item else []))
        rel = a.data
    b = ctx.api('PATCH', carnet(ctx) + f'/relations/{rel["relation_id"]}', dict(status='confirmed'))
    c = ctx.api.post(carnet(ctx) + '/relations', dict(source_entity=ents['raslan'], target_entity=ents['raslan'], label='soi-même'))
    if not any(r['label'] == terme(ctx, 'relation_2') for r in car_snapshot(ctx)['relations']):
        ctx.api.post(carnet(ctx) + '/relations', dict(source_entity=ents['gharib'], target_entity=ents['raslan'],
                                                      label=terme(ctx, 'relation_2')))
    v, obs = verifs([('création', a is None or a.status == 201), ('statut modifié', b.status == 200 and b.data.get('status') == 'confirmed'),
                     ('boucle refusée (4xx)', 400 <= c.status < 500)])
    return resultat(v, obs + f' ; boucle → HTTP {c.status}', 'POST/PATCH /workspace/relations',
                    dict(creation=a.brut() if a else 'existante', statut=b.brut(), boucle=c.brut()))


@test('CAR-09', 'CAR', 'contrat', 'secondaire', False, 'Fusion de deux protagonistes.',
      'La fiche source disparaît ; son nom, ses variantes et ses relations passent à la fiche cible.')
def car_merge(ctx):
    ctx.garde_mutation(ctx.bench_id, jetable=False)
    ents = ctx.etat.get('entites')
    if not ents:
        raise Prealable('protagonistes absents (CAR-07)')
    tag = uuid.uuid4().hex[:6]
    a = ctx.api.post(carnet(ctx) + '/entities', dict(kind='person', name=f'BENCH fusion cible {tag}', aliases=['Cible']))
    b = ctx.api.post(carnet(ctx) + '/entities', dict(kind='person', name=f'BENCH fusion source {tag}', aliases=['Source']))
    rel = ctx.api.post(carnet(ctx) + '/relations', dict(source_entity=b.data['entity_id'], target_entity=ents['gharib'], label='BENCH relation à fusionner'))
    m = ctx.api.post(carnet(ctx) + f'/entities/{a.data["entity_id"]}/merge', dict(source_id=b.data['entity_id']))
    snap = car_snapshot(ctx)
    target = next((e for e in snap['entities'] if e['entity_id'] == a.data['entity_id']), {})
    source_gone = not any(e['entity_id'] == b.data['entity_id'] for e in snap['entities'])
    moved = any(r['relation_id'] == rel.data['relation_id'] and r['source_entity'] == a.data['entity_id'] for r in snap['relations'])
    aliases = set(target.get('aliases', []))
    checks = [('fusion HTTP 200', m.status == 200), ('fiche source supprimée', source_gone),
              ('nom et variantes repris', {f'BENCH fusion source {tag}', 'Source'} <= aliases), ('relation reportée', moved)]
    ctx.api('DELETE', carnet(ctx) + f'/entities/{a.data["entity_id"]}')  # nettoyage
    v, obs = verifs(checks)
    return resultat(v, obs, 'POST /workspace/entities/{cible}/merge', dict(fusion=m.brut(), cible=target))


@test('CAR-10', 'CAR', 'contrat', 'secondaire', False, 'Événements datés et dates invalides.',
      'Événement valide créé (201) ; mois 13, année 999, fin avant début, fin sans début : 422.')
def car_events(ctx):
    ctx.garde_mutation(ctx.bench_id, jetable=False)
    ents = ctx.etat.get('entites') or {}
    item = ctx.etat.get('item_recherche')
    snap = car_snapshot(ctx)
    title = 'BENCH — première audience'
    ev = next((e for e in snap['events'] if e['title'] == title), None)
    a = None
    if not ev:
        a = ctx.api.post(carnet(ctx) + '/events', dict(title=title, date_start='2020-04-23', entity_ids=[x for x in (ents.get('raslan'), ents.get('gharib')) if x],
                                                       item_ids=[item] if item else []))
    checks, raw = [('événement valide', a is None or a.status == 201)], dict(valide=a.brut() if a else 'existant')
    for label, body in (('mois 13', dict(date_start='2020-13-01')), ('année 999', dict(date_start='0999')),
                        ('fin avant début', dict(date_start='2020-05-01', date_end='2020-04-01')),
                        ('fin sans début', dict(date_end='2020-04-01')), ('format libre', dict(date_start='23/04/2020'))):
        r = ctx.api.post(carnet(ctx) + '/events', dict(title='BENCH date invalide', **body))
        checks.append((f'{label} → 422', r.status == 422))
        raw[label] = r.brut()
    v, obs = verifs(checks)
    return resultat(v, obs, 'POST /workspace/events', raw)


@test('CAR-11', 'CAR', 'contrat', 'secondaire', False, 'Journal des recherches.',
      'Entrée ajoutée (201), visible dans l’état du carnet, puis supprimée (200).')
def car_history(ctx):
    ctx.garde_mutation(ctx.bench_id, jetable=False)
    a = ctx.api.post(carnet(ctx) + '/history', dict(kind='search', question='BENCH question du journal',
                                                    details=dict(banc=True), result_count=0))
    entry = (a.data or {}).get('entry_id')
    seen = any(h['entry_id'] == entry for h in car_snapshot(ctx)['history'])
    b = ctx.api('DELETE', carnet(ctx) + f'/history/{entry}')
    gone = not any(h['entry_id'] == entry for h in car_snapshot(ctx)['history'])
    v, obs = verifs([('ajout 201', a.status == 201), ('visible', seen), ('suppression 200', b.status == 200), ('retirée', gone)])
    return resultat(v, obs, 'POST/DELETE /workspace/history', dict(ajout=a.brut(), suppression=b.brut()))


@test('CAR-12', 'CAR', 'contrat', 'secondaire', False, 'Export Markdown du carnet.',
      'HTTP 200, text/markdown, contenant protagonistes, note et passage épinglé.')
def car_export(ctx):
    r = ctx.api.get(carnet(ctx) + '/export')
    text = r.data if isinstance(r.data, str) else ''
    snap = car_snapshot(ctx)
    item = next((i for i in snap['items'] if i['item_id'] == ctx.etat.get('item_recherche')), None)
    v, obs = verifs([('HTTP 200', r.status == 200), ('text/markdown', 'markdown' in r.headers.get('content-type', '')),
                     ('protagoniste', terme(ctx, 'personne_1')['nom'] in text), ('note', 'BENCH — note du banc' in text),
                     ('passage épinglé (citation Markdown)', bool(item) and norm(item['text'].replace('>', ''))[:60]
                      in norm(text.replace('>', '')))])
    return resultat(v, obs, 'GET /workspace/export', dict(http=r.status, content_type=r.headers.get('content-type'), texte=text))


@test('CAR-13', 'CAR', 'contrat', 'secondaire', False, 'Rapport imprimable du carnet (HTML).',
      'HTTP 200, page HTML autonome avec événements, protagonistes, relations, notes et passages.')
def car_report(ctx):
    r = ctx.api.get(carnet(ctx) + '/report')
    html = r.data if isinstance(r.data, str) else ''
    path = ctx.runs / 'brut' / 'CAR-13-rapport.html'
    path.write_text(html, encoding='utf-8')
    v, obs = verifs([('HTTP 200', r.status == 200), ('text/html', 'html' in r.headers.get('content-type', '')),
                     ('document HTML', '<html' in html.lower()), ('protagoniste', terme(ctx, 'personne_1')['nom'] in html),
                     ('événement', 'BENCH — première audience' in html), ('note', 'BENCH — note du banc' in html)])
    return resultat(v, obs, 'GET /workspace/report', dict(http=r.status, content_type=r.headers.get('content-type'),
                                                         octets=len(html)), preuves=[str(path.relative_to(ROOT))])


@test('CAR-14', 'CAR', 'contrat', 'secondaire', False, 'Sauvegarde JSON du carnet.',
      'HTTP 200, format « sillage-carnet », dossier et contenu identiques à l’état du carnet.')
def car_backup(ctx):
    r = ctx.api.get(carnet(ctx) + '/backup')
    data = r.data if isinstance(r.data, dict) else {}
    snap = car_snapshot(ctx)
    same = all(len(data.get(k, [])) == len(snap.get(k, [])) for k in ('items', 'notes', 'entities', 'relations', 'events'))
    v, obs = verifs([('HTTP 200', r.status == 200), ('format', data.get('format') == 'sillage-carnet'),
                     ('dossier', data.get('dossier_id') == ctx.bench_id), ('contenu identique', same)])
    return resultat(v, obs + f' ; version {data.get("version")}', 'GET /workspace/backup', r.brut())


# === Interface (playwright-cli), sans Qwen ====================================================

def ui(ctx):
    import interface
    return interface.Navigateur(ctx)


@test('SVC-UI-01', 'SVC', 'contrat', 'coeur', False, 'Chargement de l’interface.',
      'La page se charge, liste les dossiers et l’état des services ; aucun appel Qwen déclenché.')
def ui_load(ctx):
    return ui(ctx).chargement()


@test('GES-UI-01', 'GES', 'contrat', 'secondaire', False, 'Sélection du dossier du banc dans l’interface.',
      'Le clic sur le dossier affiche son titre et ses pièces.')
def ui_select(ctx):
    return ui(ctx).selection()


@test('REC-UI-01', 'REC', 'contrat', 'coeur', False, 'Ouvrir un résultat de recherche rapide dans le lecteur.',
      'Le lecteur s’ouvre sur la pièce et à la page annoncée par le résultat (et par l’API).')
def ui_reader(ctx):
    return ui(ctx).lecteur()


@test('LNG-UI-01', 'LNG', 'contrat', 'secondaire', False, 'Interface dans les quatre langues.',
      'fr, en, es, ar : attribut lang du document et libellés traduits.')
def ui_languages(ctx):
    return ui(ctx).langues()


@test('LNG-UI-02', 'LNG', 'contrat', 'secondaire', False, 'Lecture de droite à gauche en arabe.',
      'En arabe, dir="rtl" sur le document et mise en page miroir ; retour en ltr en français.')
def ui_rtl(ctx):
    return ui(ctx).rtl()


@test('CAR-UI-01', 'CAR', 'contrat', 'secondaire', False, 'Onglet Carnet : graphe des relations et profil.',
      'Le graphe affiche les protagonistes du carnet ; le profil d’un protagoniste s’ouvre.')
def ui_notebook(ctx):
    return ui(ctx).carnet()


@test('CAR-UI-02', 'CAR', 'contrat', 'secondaire', False, 'Rapport imprimable rendu par le navigateur.',
      'La page du rapport s’affiche avec les rubriques du carnet.')
def ui_report(ctx):
    return ui(ctx).rapport()


# === Tests avec Qwen ou Inkling : dossier jetable ============================================

@test('OCR-01', 'OCR', 'qualite', 'coeur', True, 'Transcription Inkling du scan auxiliaire.',
      'OCR terminé à l’état « à vérifier » ; taux d’erreur par caractère ≤ 2 % après normalisation des blancs.')
def ocr_transcribe(ctx):
    path = ctx.out / 'auxiliaires' / 'scan-sans-texte.pdf'
    reference = json.loads((ctx.out / 'auxiliaires' / 'scan-sans-texte.reference.json').read_text(encoding='utf-8'))['pages']
    r = ctx.api.post(f'/api/dossiers/{OCR_WORKSPACE}/ocr-imports',
                     form=multipart(files=[('file', path.name, path.read_bytes(), 'application/pdf')]), timeout=300)
    if r.status not in (200, 202):
        return resultat('echec', f'envoi refusé : HTTP {r.status}', str(path.relative_to(ROOT)), r.brut())
    job, waited = ctx.attendre_job(r.data['job']['job_id'])
    doc = job['document_id']
    ctx.etat['ocr_document'] = doc
    ctx.save_etat()
    state = ctx.api.get(f'/api/dossiers/{OCR_WORKSPACE}/documents/{doc}/ocr').data if job['status'] != 'error' else {}
    pages = (state or {}).get('pages') or []
    rows, edits, total = [], 0, 0
    for index, ref in enumerate(reference):
        got = squash(pages[index].get('transcription', '')) if index < len(pages) else ''
        want = squash(ref['text'])
        distance = levenshtein(got, want)
        rows.append(dict(page=index + 1, page_source=ref.get('source_page'), caracteres_reference=len(want),
                         caracteres_ocr=len(got), distance=distance, cer=ratio(distance, len(want))))
        edits += distance
        total += len(want)
    cer = ratio(edits, total)
    in_review = job['status'] == 'review'
    verdict = 'echec' if not in_review or cer is None else 'reussi' if cer <= SEUILS['OCR']['cer'] else 'partiel'
    return resultat(verdict, f'tâche {job["status"]} en {waited} s ; CER {cer} ({edits}/{total})',
                    dict(fichier=str(path.relative_to(ROOT)), espace=OCR_WORKSPACE),
                    dict(envoi=r.brut(), tache=job, ocr=state), metriques=dict(cer=cer, pages=rows),
                    notes='Blancs normalisés (espaces multiples et retours à la ligne réduits à une espace) ; '
                          'distance de Levenshtein par page, sommée.')


@test('OCR-02', 'OCR', 'contrat', 'coeur', True, 'Document « OCR à vérifier » exclu de la recherche.',
      'Statut review ; aucune recherche ne renvoie de passage de ce document avant publication.')
def ocr_review(ctx):
    doc = ctx.etat.get('ocr_document')
    if not doc:
        raise Prealable('OCR-01 non exécuté')
    job = ctx.documents(OCR_WORKSPACE).get(doc)
    reference = json.loads((ctx.out / 'auxiliaires' / 'scan-sans-texte.reference.json').read_text(encoding='utf-8'))['pages']
    phrase = sentences(reference[1]['text'])[0]
    a = ctx.api.search(OCR_WORKSPACE, phrase, top_k=10, analysis=False)
    j = ctx.dossier_jetable()
    b = ctx.api.search(j, phrase, top_k=10, analysis=False)
    leak = [h for h in (a.data.get('results', []) if a.status == 200 else []) + b.data.get('results', []) if h['document_id'] == doc]
    v, obs = verifs([('statut review', (job or {}).get('status') == 'review'), ('aucun passage renvoyé', not leak)])
    return resultat(v, obs + f' ; espace OCR : HTTP {a.status}', dict(phrase=phrase), dict(espace_ocr=a.brut(), jetable=b.brut(), document=job))


@test('OCR-03', 'OCR', 'contrat', 'coeur', True, 'Publication de la transcription vers un dossier.',
      'PUT publish → 200, document transféré dans le dossier jetable, tâche terminée (done).')
def ocr_publish(ctx):
    doc = ctx.etat.get('ocr_document')
    if not doc:
        raise Prealable('OCR-01 non exécuté')
    dest = ctx.dossier_jetable()
    ctx.garde_mutation(dest)
    r = ctx.api('PUT', f'/api/dossiers/{OCR_WORKSPACE}/documents/{doc}/ocr', dict(publish=True, destination=dest))
    job = (ctx.documents(dest).get(doc) or {}).get('job')
    waited = None
    if job:
        job, waited = ctx.attendre_job(job['job_id'])
        ctx.etat['ocr_dossier'] = dest
        ctx.save_etat()
    v, obs = verifs([('publication 200', r.status == 200), ('document dans le dossier', bool(job)),
                     ('tâche done', bool(job) and job['status'] == 'done')])
    return resultat(v, obs + f' ; {job and job.get("passage_count")} passages en {waited} s', dict(publish=True, destination=dest),
                    dict(publication=r.brut(), tache=job))


@test('OCR-04', 'OCR', 'contrat', 'coeur', True, 'Recherche d’un passage transcrit.',
      'Une phrase de la page 2 du scan est retrouvée dans le document publié, à la page 2.')
def ocr_search(ctx):
    doc, dossier = ctx.etat.get('ocr_document'), ctx.etat.get('ocr_dossier')
    if not doc or not dossier:
        raise Prealable('OCR-03 non exécuté')
    reference = json.loads((ctx.out / 'auxiliaires' / 'scan-sans-texte.reference.json').read_text(encoding='utf-8'))['pages']
    phrase = sentences(reference[1]['text'])[1]
    r = ctx.api.search(dossier, phrase, top_k=5, analysis=False)
    hits = [h for h in r.data.get('results', []) if h['document_id'] == doc]
    found = [h for h in hits if overlap(phrase, h['text'], 30)]
    v, obs = verifs([('passage du document renvoyé', bool(hits)), ('phrase retrouvée', bool(found)),
                     ('page 2', any(h.get('page_start') and h['page_start'] <= 2 <= (h.get('page_end') or h['page_start']) for h in found))])
    return resultat(v, obs, dict(question=phrase, top_k=5, analysis=False), r.brut())


@test('GES-05', 'GES', 'contrat', 'coeur', True, 'Déplacer un document ; effet sur le carnet.',
      'Document transféré vers le dossier destination, recherchable là seulement ; passage épinglé du dossier '
      'd’origine marqué « moved ».')
def ges_move(ctx):
    origin = ctx.dossier_jetable()
    dest = ctx.dossier_jetable('destination', 'destination')
    ctx.garde_mutation(origin)
    ctx.garde_mutation(dest)
    text_doc = ctx.etat.get('texte_jetable')
    docs = ctx.documents(origin)
    if not text_doc or text_doc not in docs or docs[text_doc]['status'] != 'done':
        raise Prealable('le fichier texte n’est pas indexé dans le dossier jetable (voir IMP-06)')
    # Une passe antérieure a pu laisser la même pièce dans le dossier destination du banc : le
    # déplacement serait alors refusé comme doublon, sans rien dire du déplacement lui-même.
    for stale, v in ctx.documents(dest).items():
        if v['name'] == docs[text_doc]['name']:
            ctx.api('DELETE', f'/api/dossiers/{dest}/documents/{stale}', query=dict(confirmed='true'))
    hit = ctx.api.search(origin, 'arrest', top_k=1, analysis=False, document_ids=[text_doc]).data['results'][0]
    pin = ctx.api.post(f'/api/dossiers/{origin}/workspace/items',
                       dict(document_id=text_doc, document_name=hit['name'], text=hit['text'], origin='search'))
    m = ctx.api.post(f'/api/dossiers/{origin}/documents/{text_doc}/move', dict(destination=dest))
    in_dest = text_doc in ctx.documents(dest)
    in_origin = text_doc in ctx.documents(origin)
    s_dest = ctx.api.search(dest, hit['text'][:200], top_k=3, analysis=False)
    s_origin = ctx.api.search(origin, hit['text'][:200], top_k=3, analysis=False)
    items = ctx.api.get(f'/api/dossiers/{origin}/workspace').data['items']
    state = next((i['source_state'] for i in items if i['item_id'] == (pin.data or {}).get('item_id')), None)
    v, obs = verifs([('épinglage', pin.status in (200, 201)), ('déplacement HTTP 200', m.status == 200),
                     ('présent dans la destination', in_dest), ('absent de l’origine', not in_origin),
                     ('recherchable dans la destination', any(r['document_id'] == text_doc for r in s_dest.data.get('results', []))),
                     ('plus recherchable dans l’origine', not any(r['document_id'] == text_doc for r in s_origin.data.get('results', []))),
                     ('passage épinglé « moved »', state == 'moved')])
    ctx.etat['texte_jetable_dossier'] = dest if m.status == 200 else origin
    ctx.save_etat()
    return resultat(v, obs, dict(document=text_doc, origine=origin, destination=dest),
                    dict(epinglage=pin.brut(), deplacement=m.brut(), recherche_destination=s_dest.brut(),
                         recherche_origine=s_origin.brut(), carnet_items=items))


@test('GES-06', 'GES', 'contrat', 'coeur', True, 'Supprimer un document avec confirmation ; effet sur le carnet.',
      'Sans confirmation : 400 ; avec : 200, document retiré du dossier et de la recherche ; passage épinglé '
      'conservé, marqué « deleted ».')
def ges_delete_document(ctx):
    dossier = ctx.etat.get('ocr_dossier') or ctx.dossier_jetable()
    ctx.garde_mutation(dossier)
    doc = ctx.etat.get('ocr_document')
    docs = ctx.documents(dossier)
    if not doc or doc not in docs:
        raise Prealable('le document OCR publié est absent du dossier jetable (voir OCR-03)')
    hit = ctx.api.search(dossier, terme(ctx, 'nom_auxiliaire'), top_k=1, analysis=False, document_ids=[doc]).data['results']
    if not hit:
        raise Prealable('aucun passage du document OCR à épingler')
    hit = hit[0]
    pin = ctx.api.post(f'/api/dossiers/{dossier}/workspace/items',
                       dict(document_id=doc, document_name=hit['name'], text=hit['text'], origin='search'))
    a = ctx.api('DELETE', f'/api/dossiers/{dossier}/documents/{doc}')
    b = ctx.api('DELETE', f'/api/dossiers/{dossier}/documents/{doc}', query=dict(confirmed='true'))
    gone = doc not in ctx.documents(dossier)
    s = ctx.api.search(dossier, hit['text'][:200], top_k=5, analysis=False)
    items = ctx.api.get(f'/api/dossiers/{dossier}/workspace').data['items']
    item = next((i for i in items if i['item_id'] == (pin.data or {}).get('item_id')), {})
    v, obs = verifs([('épinglage', pin.status in (200, 201)), ('sans confirmation : 400', a.status == 400),
                     ('avec confirmation : 200', b.status == 200), ('document retiré', gone),
                     ('plus recherchable', not any(r['document_id'] == doc for r in s.data.get('results', []))),
                     ('passage conservé « deleted »', item.get('source_state') == 'deleted' and item.get('text') == hit['text'])])
    return resultat(v, obs, dict(dossier=dossier, document=doc),
                    dict(epinglage=pin.brut(), sans_confirmation=a.brut(), confirmation=b.brut(), recherche=s.brut(),
                         item=item))


@test('REC-C06', 'REC', 'contrat', 'coeur', True, 'Étanchéité entre dossiers avec contenu.',
      'Le dossier du banc ne renvoie jamais le document du dossier jetable, et inversement.')
def rec_isolation_content(ctx):
    doc = ctx.etat.get('texte_jetable')
    dossier = ctx.etat.get('texte_jetable_dossier') or ctx.dossier_jetable()
    if not doc or doc not in ctx.documents(dossier):
        raise Prealable('fichier texte absent du dossier jetable (IMP-06)')
    q = terme(ctx, 'question_etancheite')
    a = ctx.api.search(ctx.bench_id, q, top_k=100, candidate_k=100, analysis=False)
    b = ctx.api.search(dossier, q, top_k=100, candidate_k=100, analysis=False)
    bench_docs = set(ctx.documents())
    v, obs = verifs([('banc sans le document jetable', not any(h['document_id'] == doc for h in a.data['results'])),
                     ('jetable sans document du banc', not any(h['document_id'] in bench_docs for h in b.data['results'])),
                     ('jetable renvoie son document', any(h['document_id'] == doc for h in b.data['results']))])
    return resultat(v, obs, dict(question=q), dict(banc=a.brut(), jetable=b.brut()))


# === REC : questions de référence (deux passes) ================================================

def ancres(groups, results, docmap):
    """Rang (1-based, top 5) de la première alternative retrouvée pour chaque groupe, ou None."""
    ranks = []
    for group in groups:
        rank = None
        for index, hit in enumerate(results[:5], 1):
            for alt in group['alternatives']:
                doc = docmap.get(alt['file'])
                ps, pe = hit.get('page_start'), hit.get('page_end')
                if (doc and hit.get('document_id') == doc and ps is not None and ps <= alt['page'] <= (pe or ps)
                        and norm(alt['quote']) in norm(hit.get('text'))):
                    rank = index
                    break
            if rank:
                break
        ranks.append(rank)
    return ranks


def metriques_ancres(ranks):
    found = [r for r in ranks if r]
    return dict(hit1=any(r == 1 for r in ranks), rappel5=ratio(len(found), len(ranks)) or 0.0,
                couverture5=len(found) == len(ranks), mrr5=round(1 / min(found), 4) if found else 0.0,
                rangs=ranks)


def questions_items(ctx):
    for case in ctx.questions:
        yield (f'REC-Q-{case["id"]}', f'Question {case["id"]} ({case["category"]}, {case["language"]}) : {case["question"]}',
               'Analyse complète puis recherche rapide, top_k 5 : groupes de preuves retrouvés dans les cinq extraits '
               '(pièce et page) ; pour une question sans réponse, aucun passage jugé « direct ».', case)


@famille('REC', 'qualite', 'coeur', True, questions_items)
def rec_question(ctx, case):
    docmap, publies = ctx.docmap(), ctx.publies()
    files = {alt['file'] for g in case['evidence_groups'] for alt in g['alternatives']}
    mesurable = case['status'] != 'supported' or bool(files & set(publies))
    passes = {}
    runs = [('analyse', True, None), ('rapide', False, None)]
    if 'semantic_exact' in (ctx.config.get('rec_modes') or []):
        runs.append(('sens_exact', True, 'semantic_exact'))
    for label, analysis, mode in runs:
        extra = dict(mode=mode) if mode else {}
        r = ctx.api.search(ctx.bench_id, case['question'], top_k=5, analysis=analysis, timeout=1800, **extra)
        if r.status != 200:
            passes[label] = dict(http=r.status, brut=r.brut())
            continue
        data = r.data
        out = dict(http=200, duree_s=r.duree, reranking=data.get('reranking'), assessment=data.get('assessment'),
                   resultats=[dict(rang=i, document_id=h['document_id'], piece=ctx.fichier_de(h['document_id']),
                                   pages=[h.get('page_start'), h.get('page_end')], relevance=h.get('relevance'),
                                   score=h.get('score'), passage_id=h['passage_id']) for i, h in enumerate(data['results'], 1)],
                   brut=r.brut())
        if case['status'] == 'supported':
            out['metriques'] = metriques_ancres(ancres(case['evidence_groups'], data['results'], docmap))
        else:
            out['directs'] = sum(h.get('relevance') == 'direct' for h in data['results'])
        passes[label] = out
    cand = ctx.api.search(ctx.bench_id, case['question'], top_k=30, analysis=False)
    passes['candidats_rapides'] = [h['passage_id'] for h in cand.data.get('results', [])] if cand.status == 200 else None
    a = passes.get('analyse', {})
    if a.get('http') != 200:
        verdict, obs = 'echec', f'analyse complète : HTTP {a.get("http")}'
    elif case['status'] != 'supported':
        verdict = 'reussi' if a['directs'] == 0 else 'echec'
        obs = f'{a["directs"]} passage(s) « direct » (analyse) ; reranking {a["reranking"]["status"]}'
    elif not mesurable:
        verdict, obs = 'non_teste', 'non mesurable (pièce non importée : ' + ', '.join(sorted(files)) + ')'
    else:
        m = a['metriques']
        verdict = 'reussi' if m['couverture5'] else 'partiel' if m['rappel5'] > 0 else 'echec'
        mr = (passes.get('rapide') or {}).get('metriques') or {}
        obs = (f'analyse : rangs {m["rangs"]}, Hit@1 {int(m["hit1"])}, rappel@5 {m["rappel5"]}, reranking '
               f'{a["reranking"]["status"]} en {a["duree_s"]} s ; rapide : rangs {mr.get("rangs")}')
        if 'sens_exact' in passes:
            obs += f' ; sens + mot exact : rangs {((passes["sens_exact"] or {}).get("metriques") or {}).get("rangs")}'
    brut = {k: v.pop('brut', None) if isinstance(v, dict) else None for k, v in passes.items()}
    if case['status'] != 'supported' and 'sens_exact' in passes and passes['sens_exact'].get('http') == 200:
        obs += f' ; sens + mot exact : {passes["sens_exact"]["directs"]} « direct »'
    return resultat(verdict, obs, dict(question=case['question'], top_k=5, passes=[k for k, _, _ in runs],
                                       candidats='top_k=30, analysis=false (indice de reformulation)'),
                    brut, metriques=dict(mesurable=mesurable, categorie=case['category'], statut=case['status'],
                                         critique=case['critical'], passes=passes),
                    notes='' if mesurable else 'Exclue des moyennes « mesurables » ; compte comme échec dans « toutes questions ».')


def exact_items(ctx):
    for term in (ctx.config.get('termes') or {}).get('exact', []):
        yield (f'REC-X-{re.sub(r"[^A-Za-z0-9]+", "-", term).strip("-")}', f'Mot exact « {term} »',
               'Total des occurrences et répartition par pièce égaux au comptage de contrôle sur le texte extrait '
               '(mot entier, casse ignorée, blancs ou tiret entre les mots).', term)


def compter(term, text):
    import unicodedata
    plain = lambda x: ''.join(c for c in unicodedata.normalize('NFD', x) if not unicodedata.combining(c))
    pattern = re.compile(r'(?<!\w)' + r'[\s\-‐-―]+'.join(re.escape(plain(x)) for x in re.split(r'[\s\-]+', term)) + r'(?!\w)', re.I)
    return len(pattern.findall(plain(text)))


@famille('REC', 'contrat', 'secondaire', False, exact_items)
def rec_exact(ctx, term):
    publies = ctx.publies()
    texts = {name: (ctx.out / 'texte' / name.replace('.pdf', '.txt')).read_text(encoding='utf-8') for name in publies}
    control = {name: compter(term, text) for name, text in texts.items()}
    r = ctx.api.search(ctx.bench_id, term, mode='exact', top_k=5)
    exact = (r.data or {}).get('exact') or {}
    names = {doc: name for name, doc in publies.items()}
    app = {names.get(d.get('document_id'), d.get('name')): d.get('count') for d in exact.get('documents') or []}
    ecarts = {n: [app.get(n, 0), control[n]] for n in control if app.get(n, 0) != control[n]}
    total_ok = exact.get('total') == sum(control.values())
    verdict = 'reussi' if r.status == 200 and total_ok and not ecarts else 'partiel' if r.status == 200 and exact.get('total') else 'echec'
    obs = (f'HTTP {r.status} ; application {exact.get("total")} occurrence(s) dans {exact.get("passage_total")} passage(s), '
           f'contrôle {sum(control.values())} ; écarts par pièce (application, contrôle) : {ecarts or "aucun"}')
    return resultat(verdict, obs, dict(question=term, mode='exact', top_k=5), r.brut(),
                    metriques=dict(application=exact.get('total'), controle=sum(control.values()), ecarts=ecarts,
                                   duree_s=exact.get('duration_seconds')),
                    notes='Le contrôle porte sur le texte extrait par pypdf ; les tolérances de l’application (accents, '
                          'ligatures) peuvent expliquer un écart sans défaut.')


@test('REC-C09', 'REC', 'contrat', 'secondaire', True, 'Cache des analyses de recherche.',
      'La même recherche relancée renvoie cached=true, sans appel Qwen, avec les mêmes passages dans le même ordre.')
def rec_cache(ctx):
    q = ctx.questions[0]['question']
    a = ctx.api.search(ctx.bench_id, q, top_k=5, timeout=1800)
    b = ctx.api.search(ctx.bench_id, q, top_k=5, timeout=1800)
    ra, rb = a.data.get('reranking', {}), b.data.get('reranking', {})
    same = [h['passage_id'] for h in a.data.get('results', [])] == [h['passage_id'] for h in b.data.get('results', [])]
    v, obs = verifs([('première analyse appliquée', ra.get('status') == 'applied'), ('seconde en cache', rb.get('cached') is True),
                     ('aucun appel', rb.get('calls') == 0), ('mêmes passages', same)])
    return resultat(v, obs + f' ; durées {a.duree} s puis {b.duree} s', dict(question=q, top_k=5), dict(premiere=a.brut(), seconde=b.brut()))


# === RER (dérivés des enregistrements REC-Q) =================================================

def rec_records(ctx):
    out = []
    for case in ctx.questions:
        rec = ctx.enregistrement(f'REC-Q-{case["id"]}')
        if rec and rec.get('metriques'):
            out.append((case, rec))
    return out


def requires_rec(ctx):
    records = rec_records(ctx)
    if len(records) < len(ctx.questions):
        raise Prealable(f'{len(records)}/{len(ctx.questions)} questions REC enregistrées')
    return records


@test('RER-01', 'RER', 'contrat', 'secondaire', True, 'Reformulation de la question acceptée ou refusée.',
      'Reformulation observable et contrôles conservateurs appliqués.')
def rer_rewrite(ctx):
    records = requires_rec(ctx)
    outside = []
    for case, rec in records:
        passes = rec['metriques']['passes']
        cands = set(passes.get('candidats_rapides') or [])
        ids = [r['passage_id'] for r in (passes.get('analyse') or {}).get('resultats', [])]
        if cands and any(i not in cands for i in ids):
            outside.append(case['id'])
    return resultat('non_teste', f'Indice indirect : {len(outside)} question(s) dont l’analyse renvoie un passage absent des '
                    f'30 candidats de la question originale ({", ".join(outside) or "aucune"}).', 'dérivé de REC-Q',
                    dict(questions=outside), metriques=dict(questions_reformulation_deduite=outside),
                    notes='L’API n’expose ni la question reformulée ni le refus de reformulation (journal serveur seulement) : '
                          'acceptation et refus ne sont pas vérifiables. Un passage hors des candidats de la question '
                          'originale prouve seulement qu’une autre requête a été encodée.', provisoire=False)


@test('RER-02', 'RER', 'contrat', 'coeur', True, 'Reranking appliqué et catégories valides.',
      'Analyse appliquée (pas de repli) et chaque passage classé direct, partial, context ou unrelated.')
def rer_categories(ctx):
    records = requires_rec(ctx)
    statuses, invalid, counts = {}, [], {}
    for case, rec in records:
        a = rec['metriques']['passes'].get('analyse') or {}
        status = (a.get('reranking') or {}).get('status')
        statuses[status] = statuses.get(status, 0) + 1
        for r in a.get('resultats', []):
            counts[r['relevance']] = counts.get(r['relevance'], 0) + 1
            if status == 'applied' and r['relevance'] not in ('direct', 'partial', 'context', 'unrelated'):
                invalid.append(case['id'])
    applied = statuses.get('applied', 0)
    verdict = 'reussi' if applied == len(records) and not invalid else 'echec' if applied < len(records) / 2 else 'partiel'
    return resultat(verdict, f'statuts {statuses} ; catégories {counts} ; invalides {sorted(set(invalid))}', 'dérivé de REC-Q',
                    dict(statuts=statuses, categories=counts), metriques=dict(statuts=statuses, categories=counts))


@test('RER-03', 'RER', 'qualite', 'coeur', True, 'Absence de « direct » sur les questions sans réponse.',
      'Aucun passage jugé « direct » dans au moins 4 cas sur 5.')
def rer_absent(ctx):
    records = requires_rec(ctx)
    rows = [(case['id'], rec['metriques']['passes'].get('analyse', {}).get('directs')) for case, rec in records
            if case['status'] != 'supported']
    clean = sum(1 for _, d in rows if d == 0)
    ok = clean >= SEUILS['RER']['sans_direct_min']
    return resultat('reussi' if ok else 'echec', f'{clean}/{len(rows)} sans « direct » : ' + ', '.join(f'{i} ({d})' for i, d in rows),
                    'dérivé de REC-Q', dict(cas=rows), metriques=dict(sans_direct=clean, total=len(rows)))


@test('RER-04', 'RER', 'qualite', 'secondaire', True, 'Gain du reranking sur le cosinus seul.',
      'Hit@1, couverture@5 et MRR@5 de l’analyse complète au moins égaux à ceux de la recherche rapide ; faux « direct » relevés.')
def rer_gain(ctx):
    records = requires_rec(ctx)
    measured = [(c, r) for c, r in records if c['status'] == 'supported' and r['metriques']['mesurable']]
    agg = {}
    for label in ('analyse', 'rapide'):
        ms = [r['metriques']['passes'][label]['metriques'] for _, r in measured if (r['metriques']['passes'].get(label) or {}).get('metriques')]
        agg[label] = {k: ratio(sum(float(m[k]) for m in ms), len(ms)) for k in ('hit1', 'rappel5', 'couverture5', 'mrr5')}
    false_direct = []
    for case, rec in measured:
        a = rec['metriques']['passes'].get('analyse') or {}
        ranks = set((a.get('metriques') or {}).get('rangs') or [])
        for r in a.get('resultats', []):
            if r['relevance'] == 'direct' and r['rang'] not in ranks:
                false_direct.append(f'{case["id"]}#{r["rang"]}')
    gain = {k: round((agg['analyse'][k] or 0) - (agg['rapide'][k] or 0), 4) for k in agg['analyse']}
    verdict = 'reussi' if all(gain[k] >= 0 for k in ('hit1', 'couverture5', 'mrr5')) else 'partiel'
    return resultat(verdict, f'analyse {agg["analyse"]} ; rapide {agg["rapide"]} ; gain {gain} ; '
                    f'« direct » sans ancre : {len(false_direct)}', 'dérivé de REC-Q',
                    dict(moyennes=agg, gain=gain, direct_sans_ancre=false_direct),
                    metriques=dict(moyennes=agg, gain=gain, direct_sans_ancre=false_direct),
                    notes='Un passage « direct » sans ancre n’est pas forcément faux : à relire (les ancres sont minimales).')


# === ANA ======================================================================================

def analyses_items(ctx):
    for task in ctx.analyses:
        yield (f'ANA-{task["id"]}', f'{task["id"]} ({task["mode"]}, {task["file"]}) : {task["question"]}',
               'Constats attendus retrouvés par leurs citations ; couverture des sections 100 % ; précision jugée.', task)


def finding_matches(expected, finding):
    return any(overlap(alt['quote'], finding.get('text', ''), 40) for alt in expected['alternatives'])


@famille('ANA', 'qualite', 'coeur', True, analyses_items)
def ana_task(ctx, task):
    fields = [('question', task['question']), ('language', task.get('language', 'fr'))]
    if task['mode'] == 'dossier':
        doc = ctx.publies().get(task['file'])
        if not doc:
            raise Prealable(f'pièce {task["file"]} non indexée', provisoire=False)
        fields += [('dossier_id', ctx.bench_id), ('document_id', doc)]
        form = multipart(fields)
        source_desc = dict(dossier_id=ctx.bench_id, document_id=doc)
    else:
        path = ctx.out / ('corpus' if task['mode'] == 'depot_pdf' else '') / task['file']
        mime = 'application/pdf' if task['mode'] == 'depot_pdf' else 'text/plain'
        form = multipart(fields, [('file', path.name, path.read_bytes(), mime)])
        source_desc = dict(fichier=str(path.relative_to(ROOT)))
    status, events, duree = ctx.api.stream('/api/document-analysis', form)
    start = next((e for e in events if e.get('event') == 'start'), None)
    sections = [e for e in events if e.get('event') == 'section']
    ended = any(e.get('event') == 'end' for e in events)
    findings = {}
    for e in sections:
        for f in e.get('findings') or []:
            findings[f['finding_id']] = f
    # Relecture finale : les constats qu'elle relègue passent parmi les éléments connexes.
    reviews = [e for e in events if e.get('event') == 'review']
    for number in {n for e in reviews for n in e.get('related') or []}:
        if number in findings:
            findings[number] = dict(findings[number], relevance='related')
    findings = list(findings.values())
    direct = [f for f in findings if f.get('relevance') != 'related']
    rejected = sum(e.get('rejected_citations') or 0 for e in sections)
    failed_sections = sum(1 for e in sections if e.get('findings') is None)
    total = (start or {}).get('total') or 0
    coverage = ratio(len(sections) - failed_sections, total) if total else None
    found = [i for i, exp in enumerate(task['expected_findings']) if any(finding_matches(exp, f) for f in findings)]
    matched_findings = [f['finding_id'] for f in findings if any(finding_matches(exp, f) for exp in task['expected_findings'])]
    # Localisation : la citation est-elle dans la source, à la page annoncée ?
    located = 0
    for f in findings:
        if task['mode'] == 'depot_texte':
            ok = norm(f.get('text')) in norm((ctx.out / task['file']).read_text(encoding='utf-8'))
        else:
            ok = bool(f.get('page')) and norm(f.get('text')) in norm(ctx.page_text(task['file'], f['page'], f.get('page_end') or f['page']))
        located += ok
    expected_n = len(task['expected_findings'])
    recall = ratio(len(found), expected_n) if expected_n else None
    m = dict(constats_attendus=expected_n, constats_retrouves=len(found), rappel=recall, constats_renvoyes=len(findings),
             constats_avec_ancre=len(matched_findings), precision_indicative=ratio(len(matched_findings), len(findings)),
             constats_directs=len(direct), constats_connexes=len(findings) - len(direct),
             attendus_parmi_les_directs=sum(any(finding_matches(exp, f) for f in direct) for exp in task['expected_findings']),
             relecture=dict(constats_relus=max((e.get('checked') or 0 for e in reviews), default=0),
                            constats_a_relire=max((e.get('total') or 0 for e in reviews), default=0),
                            relegues=sum(len(e.get('related') or []) for e in reviews)),
             citations_localisees=located, citations_rejetees=rejected, sections_total=total,
             sections_traitees=len(sections), sections_en_erreur=failed_sections, couverture_sections=coverage,
             flux=dict(start=bool(start), sections=len(sections), end=ended, http=status), duree_s=duree,
             manquants=[task['expected_findings'][i]['label_fr'] for i in range(expected_n) if i not in found])
    if expected_n == 0:
        verdict = 'reussi' if not findings else 'non_teste'
        obs = f'{len(findings)} constat(s) renvoyé(s) pour une question sans réponse (abstention attendue)'
    else:
        verdict = 'non_teste'
        obs = (f'{len(found)}/{expected_n} constats retrouvés (rappel {recall}), dont {m["attendus_parmi_les_directs"]} parmi '
               f'les directs ; {len(findings)} renvoyés ({len(direct)} directs) ; couverture '
               f'{coverage} ; {rejected} citation(s) rejetée(s) ; {located}/{len(findings)} citations localisées ; {duree} s')
    return resultat(verdict, obs, dict(source_desc, question=task['question'], language=task.get('language'), mode=task['mode']),
                    dict(http=status, evenements=events), metriques=m,
                    jugement=dict(grille='precision', consigne='Parmi les constats directs (hors éléments connexes), compter '
                                  'ceux qui sont justes (soutenus par leur citation et pertinents pour la question) : '
                                  'champs constats_justes et constats_total.')
                    if findings else None,
                    notes='Verdict après jugement de la précision (runs/jugements.json).' if findings and expected_n else '')


def ana_records(ctx):
    out = [(t, ctx.enregistrement(f'ANA-{t["id"]}')) for t in ctx.analyses]
    out = [(t, r) for t, r in out if r and r.get('metriques')]
    if not out:
        raise Prealable('aucune analyse documentaire enregistrée')
    return out


@test('ANA-C01', 'ANA', 'contrat', 'coeur', True, 'Flux start / section / end de l’analyse documentaire.',
      'Chaque analyse émet start (avec le total), une section par fenêtre annoncée, puis end.')
def ana_stream(ctx):
    rows = []
    for t, r in ana_records(ctx):
        f = r['metriques']['flux']
        rows.append((t['id'], f['http'] == 200 and f['start'] and f['end'] and f['sections'] == r['metriques']['sections_total']))
    v, obs = verifs(rows)
    return resultat(v, obs, 'dérivé de ANA-*', dict(taches=rows))


@test('ANA-C02', 'ANA', 'contrat', 'coeur', True, 'Citations localisées dans la source.',
      'Chaque citation affichée est un sous-texte de la source, à la page annoncée.')
def ana_citations(ctx):
    rows = []
    for t, r in ana_records(ctx):
        m = r['metriques']
        rows.append((f'{t["id"]} {m["citations_localisees"]}/{m["constats_renvoyes"]}', m['citations_localisees'] == m['constats_renvoyes']))
    v, obs = verifs(rows)
    return resultat(v, obs, 'dérivé de ANA-*', dict(taches=rows))


@test('ANA-C03', 'ANA', 'contrat', 'secondaire', True, 'Dépôt direct d’un PDF et d’un fichier texte.',
      'Les analyses par dépôt aboutissent (flux complet) avec une source locale.')
def ana_upload(ctx):
    rows = []
    for t, r in ana_records(ctx):
        if t['mode'] == 'dossier':
            continue
        r = charger_brut(ctx, r)
        start = next((e for e in (r.get('reponse') or {}).get('evenements', []) if e.get('event') == 'start'), {})
        rows.append((f'{t["id"]} ({t["mode"]})', r['metriques']['flux']['end'] and bool(start.get('local_source'))))
    if not rows:
        raise Prealable('aucune analyse par dépôt enregistrée')
    v, obs = verifs(rows)
    return resultat(v, obs, 'dérivé de ANA-*', dict(taches=rows))


# === GEN ======================================================================================

def preparer(ctx, step, dossier=None, timeout=3 * 3600):
    """Lit une préparation dérivée ; la demande (Qwen) si elle manque, puis attend qu'elle soit prête."""
    dossier = dossier or ctx.bench_id
    path = f'/api/dossiers/{dossier}/{step}'
    data, posted, started = ctx.api.get(path).data, False, time.monotonic()
    while data.get('status') != 'ready':
        if data.get('status') in ('missing', 'error') and not posted:
            ctx.api.post(path)
            posted = True
        elif data.get('status') == 'error' and posted:
            break
        if time.monotonic() - started > timeout:
            break
        time.sleep(10)
        data = ctx.api.get(path).data
    return data, posted, round(time.monotonic() - started, 1)


def walk_claims(node):
    for claim in node.get('claims') or []:
        yield claim
    for child in (node.get('children') or []) + (node.get('themes') or []):
        yield from walk_claims(child)


@test('GEN-01', 'GEN', 'contrat', 'coeur', True, 'Synthèse du dossier et couverture.',
      'Synthèse prête ; documents inclus = pièces indexées ; exclus = pièces non indexées ; un nœud par document.')
def gen_overview(ctx):
    data, posted, waited = preparer(ctx, 'overview')
    publies = ctx.publies()
    others = [d for d in ctx.documents() if d not in publies.values()]
    tree = data.get('tree') or {}
    v, obs = verifs([('prête', data.get('status') == 'ready'), ('inclus = indexées', data.get('included') == len(publies)),
                     ('exclus = non indexées', sorted(data.get('excluded') or []) == sorted(others)),
                     ('un nœud par document', len(tree.get('children') or []) == len(publies))])
    ctx.etat['overview_revision'] = data.get('revision')
    ctx.save_etat()
    return resultat(v, obs + (f' ; préparation demandée, {waited} s' if posted else ''), 'GET /overview', data)


@test('GEN-02', 'GEN', 'contrat', 'secondaire', True, 'Sources de la synthèse ouvrables.',
      'Chaque source citée (échantillon de 12) s’ouvre (200) et son texte figure dans la pièce, à la page annoncée.')
def gen_sources(ctx):
    data = ctx.api.get(f'/api/dossiers/{ctx.bench_id}/overview').data
    if data.get('status') != 'ready':
        raise Prealable('synthèse non prête (GEN-01)')
    refs = list(dict.fromkeys(ref for claim in walk_claims(data['tree']) for ref in claim['source_ids']))
    step = max(1, len(refs) // 12)
    rows = []
    for ref in refs[::step][:12]:
        r = ctx.api.get(f'/api/dossiers/{ctx.bench_id}/overview/sources/{ref}')
        s = r.data if r.status == 200 else {}
        file = ctx.fichier_de(s.get('document_id'))
        ok = r.status == 200 and bool(file) and norm(s.get('text'))[:300] in norm(ctx.page_text(file, s.get('page') or 1, (s.get('page') or 1) + 1))
        rows.append((f'{ref[:8]} ({file}, p. {s.get("page")})', ok))
    v, obs = verifs(rows)
    return resultat(v, obs, dict(references=len(refs), echantillon=len(rows)), dict(sources=rows))


@test('GEN-03', 'GEN', 'contrat', 'secondaire', True, 'Développement par thème et par document.',
      'Thèmes avec affirmations sourcées et documents associés ; chaque document développé en sections.')
def gen_tree(ctx):
    data = ctx.api.get(f'/api/dossiers/{ctx.bench_id}/overview').data
    if data.get('status') != 'ready':
        raise Prealable('synthèse non prête (GEN-01)')
    tree = data['tree']
    themes = tree.get('themes') or []
    docs = tree.get('children') or []
    unsourced = sum(1 for c in walk_claims(tree) if not c.get('source_ids'))
    v, obs = verifs([('thèmes présents', bool(themes)), ('thèmes sourcés', all(t.get('claims') and t.get('document_ids') for t in themes)),
                     ('documents développés en sections', all(d.get('children') for d in docs)),
                     ('aucune affirmation sans source', unsourced == 0)])
    return resultat(v, obs + f' ; {len(themes)} thèmes, {len(docs)} documents', 'GET /overview',
                    dict(themes=[dict(titre=t.get('title'), affirmations=len(t.get('claims') or []), documents=t.get('document_ids')) for t in themes]))


def general_items(ctx):
    for q in ctx.general:
        yield (f'GEN-Q-{q["id"]}', f'Question générale {q["id"]} : {q["question"]}',
               'Réponse dont chaque affirmation est soutenue par ses sources, avec l’essentiel attendu (grille 0/1/2, '
               'aucune erreur critique).', q)


@famille('GEN', 'qualite', 'coeur', True, general_items)
def gen_question(ctx, q):
    r = ctx.api.post(f'/api/dossiers/{ctx.bench_id}/general/questions', dict(question=q['question'], language='fr'), timeout=1800)
    if r.status != 200:
        return resultat('echec', f'HTTP {r.status} : {r.data}', dict(question=q['question'], language='fr'), r.brut())
    claims = r.data.get('claims') or []
    sources = {}
    for ref in {ref for c in claims for ref in c['source_ids']}:
        s = ctx.api.get(f'/api/dossiers/{ctx.bench_id}/overview/sources/{ref}')
        sources[ref] = s.data if s.status == 200 else dict(http=s.status)
    cited = ' '.join(s.get('text', '') for s in sources.values())
    points = []
    for point in q['key_points_fr']:
        anchored = any(overlap(a['quote'], cited, 40) for a in point.get('anchors') or [])
        points.append(dict(point=point['point_fr'], ancre_citee=anchored, absence=point.get('absence', False)))
    return resultat('non_teste', f'{len(claims)} affirmation(s), {len(sources)} source(s) ; points dont l’ancre est citée : '
                    f'{sum(p["ancre_citee"] for p in points)}/{len(points)} ; en attente de jugement',
                    dict(question=q['question'], language='fr'), dict(reponse=r.brut(), sources=sources),
                    metriques=dict(points=points, affirmations=len(claims)),
                    jugement=dict(grille='0/1/2', consigne='Note 0/1/2 selon la grille du protocole ; erreur_critique '
                                  'vrai/faux ; justification.'))


# === CHR ======================================================================================

MODALITES = {'affirme': 'stated', 'rapporte': 'reported', 'incertain': 'uncertain', 'nie': 'negated'}


def chr_match(ref, mention):
    if not overlap(ref['quote'], mention.get('quote', ''), 30):
        return False
    return norm(ref['date_expression']) in norm(mention.get('quote')) and (
        norm(mention.get('date_text')) in norm(ref['quote']) or norm(ref['date_expression']) in norm(mention.get('date_text'))
        or norm(mention.get('date_text')) in norm(ref['date_expression']))


@test('CHR-01', 'CHR', 'qualite', 'coeur', True, 'Mentions datées des pièces annotées (précision, rappel).',
      'Précision ≥ 90 %, rappel ≥ 60 % sur les pièces annotées exhaustivement.')
def chr_quality(ctx):
    data, posted, waited = preparer(ctx, 'chronology')
    if data.get('status') != 'ready':
        return resultat('echec', f'chronologie {data.get("status")} ({data.get("error")})', 'GET /chronology', data)
    docmap = ctx.docmap()
    publies = ctx.publies()
    excluded = ctx.chronologie.get('excluded_relative') or []
    rows, matches, unmatched = [], [], []
    tp = fp = neutral = found = expected = 0
    for doc in ctx.chronologie['documents']:
        file = doc['file']
        if file not in publies:
            rows.append(dict(piece=file, statut='non importée'))
            continue
        mentions = [m for m in data['mentions'] if m['document_id'] == docmap[file]]
        used = set()
        for ref in doc['mentions']:
            hit = next((i for i, m in enumerate(mentions) if i not in used and chr_match(ref, m)), None)
            if hit is None:
                hit = next((i for i, m in enumerate(mentions) if chr_match(ref, m)), None)
            expected += 1
            if hit is not None:
                found += 1
                used.add(hit)
                matches.append(dict(piece=file, reference=ref, mention=mentions[hit]))
        for i, m in enumerate(mentions):
            if i in used:
                tp += 1
            elif any(e['file'] == file and overlap(e['quote'], m['quote'], 30) for e in excluded):
                neutral += 1
            elif any(chr_match(ref, m) for ref in doc['mentions']):
                tp += 1   # doublon d'une mention attendue
            else:
                fp += 1
                unmatched.append(dict(piece=file, mention_id=m['mention_id'], quote=m['quote'], date_text=m['date_text']))
        rows.append(dict(piece=file, attendues=len(doc['mentions']), renvoyees=len(mentions)))
    precision, recall = ratio(tp, tp + fp), ratio(found, expected)
    s = SEUILS['CHR']
    verdict = 'non_teste' if precision is None else 'reussi' if precision >= s['precision'] and recall >= s['rappel'] else 'partiel' if found else 'echec'
    return resultat(verdict, f'précision {precision} ({tp}/{tp + fp}, {neutral} neutres) ; rappel {recall} ({found}/{expected})',
                    'GET /chronology', dict(appariements=matches, non_appariees=unmatched, chronologie=data),
                    metriques=dict(precision=precision, rappel=recall, vrais=tp, faux=fp, neutres=neutral, retrouvees=found,
                                   attendues=expected, pieces=rows, couverture=data.get('coverage')),
                    notes='Précision automatique : une mention non appariée sur une pièce annotée exhaustivement compte comme '
                          'faux positif ; à confirmer à la lecture (champ metriques de runs/jugements.json).')


@test('CHR-02', 'CHR', 'contrat', 'secondaire', True, 'Modalité et signal « date déduite ».',
      'Modalité parmi les quatre valeurs ; « inferred » seulement si l’année manque de l’expression ; accords mesurés.')
def chr_modality(ctx):
    rec = ctx.enregistrement('CHR-01')
    if not rec:
        raise Prealable('CHR-01 non exécuté')
    data = ctx.api.get(f'/api/dossiers/{ctx.bench_id}/chronology').data
    mentions = data.get('mentions') or []
    bad_modality = [m['mention_id'] for m in mentions if m.get('modality') not in MODALITES.values()]
    bad_inferred = [m['mention_id'] for m in mentions if m.get('derivation') == 'inferred' and m.get('date_start')
                    and m['date_start'][:4] in m.get('date_text', '')]
    pairs = (charger_brut(ctx, rec).get('reponse') or {}).get('appariements') or []
    mod_ok = sum(1 for p in pairs if MODALITES.get(p['reference']['modality']) == p['mention'].get('modality'))
    inf_ok = sum(1 for p in pairs if (not p['reference']['year_explicit']) == (p['mention'].get('derivation') == 'inferred'))
    date_ok = sum(1 for p in pairs if p['reference']['date_start'] == p['mention'].get('date_start')
                  and (p['reference']['date_end'] or None) == (p['mention'].get('date_end') or None))
    v, obs = verifs([('modalités valides', not bad_modality), ('signal « date déduite » cohérent', not bad_inferred)])
    n = len(pairs)
    return resultat(v, obs + f' ; accords sur {n} mentions appariées : modalité {mod_ok}, date déduite {inf_ok}, dates {date_ok}',
                    'GET /chronology', dict(modalite_invalide=bad_modality, deduite_incoherente=bad_inferred),
                    metriques=dict(appariees=n, accord_modalite=ratio(mod_ok, n), accord_date_deduite=ratio(inf_ok, n),
                                   dates_exactes=ratio(date_ok, n)))


@test('CHR-03', 'CHR', 'contrat', 'secondaire', True, 'Données des filtres (document, personne).',
      'Chaque mention porte son document (inclus) et des noms de personnes présents dans sa citation.')
def chr_filters(ctx):
    data = ctx.api.get(f'/api/dossiers/{ctx.bench_id}/chronology').data
    if data.get('status') != 'ready':
        raise Prealable('chronologie non prête')
    included = set(ctx.publies().values())
    bad_doc = [m['mention_id'] for m in data['mentions'] if m['document_id'] not in included]
    bad_person = [m['mention_id'] for m in data['mentions'] for p in m.get('persons') or [] if name_key(p) not in name_key(m['quote'])]
    v, obs = verifs([('documents inclus', not bad_doc), ('personnes présentes dans la citation', not bad_person)])
    return resultat(v, obs, 'GET /chronology', dict(document_hors_perimetre=bad_doc, personne_absente=bad_person),
                    notes='Les filtres eux-mêmes sont appliqués par l’interface ; non vérifiés ici.')


# === NOM ======================================================================================

def nom_profiles(ctx, names):
    path = ctx.runs / 'brut' / 'NOM-profils.json'
    cache = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    for name in names:
        if name['name_id'] not in cache:
            r = ctx.api.get(f'/api/dossiers/{ctx.bench_id}/names/{name["name_id"]}')
            cache[name['name_id']] = r.data if r.status == 200 else dict(http=r.status)
    path.write_text(json.dumps(cache, ensure_ascii=False), encoding='utf-8')
    return cache


def ref_keys(entry):
    keys = {name_key(entry['name'])} | {name_key(f) for f in entry.get('written_forms') or []}
    if entry.get('canonical_fr'):
        keys.add(name_key(entry['canonical_fr']))
    return keys - {''}


@test('NOM-01', 'NOM', 'qualite', 'coeur', True, 'Relevé des noms des pièces annotées.',
      'Précision ≥ 90 %, rappel des personnes ≥ 80 %, erreurs de type ≤ 10 %.')
def nom_quality(ctx):
    data, posted, waited = preparer(ctx, 'names')
    if data.get('status') != 'ready':
        return resultat('echec', f'relevé {data.get("status")} ({data.get("error")})', 'GET /names', data)
    profiles = nom_profiles(ctx, data['names'])
    docmap, publies = ctx.docmap(), ctx.publies()
    tp = fp = neutral = 0
    persons_req = persons_found = type_errors = matched_pairs = 0
    rows, false_pos, missing = [], [], []
    for doc in ctx.noms['documents']:
        file = doc['file']
        if file not in publies:
            rows.append(dict(piece=file, statut='non importée'))
            continue
        doc_id = docmap[file]
        returned = [n for n in data['names'] if any(d['document_id'] == doc_id for d in (profiles.get(n['name_id']) or {}).get('documents', []))]
        codes = []
        for c in doc.get('codes_not_names') or []:
            accepted = 'accept' in c.get('raison_fr', '')
            codes += [(name_key(t), accepted) for t in re.split(r'[,/;]', c['text']) if name_key(t)]
        hit_refs = set()
        for n in returned:
            keys = {name_key(n['name'])} | {name_key(v['text']) for v in n.get('variants') or []}
            ref = next((i for i, e in enumerate(doc['names']) if keys & ref_keys(e)), None)
            if ref is not None:
                tp += 1
                hit_refs.add(ref)
                e = doc['names'][ref]
                matched_pairs += 1
                if n['kind'] != e['type'] and n['kind'] not in (e.get('accepted_types') or []):
                    type_errors += 1
            elif any(k == key for key, _ in codes for k in keys):
                accepted = any(acc for key, acc in codes if key in keys)
                neutral += accepted
                fp += not accepted
                if not accepted:
                    false_pos.append(dict(piece=file, nom=n['name'], type=n['kind'], raison='code ou fonction, pas un nom'))
            else:
                fp += 1
                false_pos.append(dict(piece=file, nom=n['name'], type=n['kind']))
        for i, e in enumerate(doc['names']):
            if e.get('optional'):
                continue
            if e['type'] == 'person':
                persons_req += 1
                persons_found += i in hit_refs
            if i not in hit_refs:
                missing.append(dict(piece=file, nom=e['name'], type=e['type']))
        rows.append(dict(piece=file, attendus=sum(1 for e in doc['names'] if not e.get('optional')), renvoyes=len(returned)))
    precision, recall_p, type_rate = ratio(tp, tp + fp), ratio(persons_found, persons_req), ratio(type_errors, matched_pairs)
    s = SEUILS['NOM']
    ok = precision is not None and precision >= s['precision'] and (recall_p or 0) >= s['rappel_personnes'] and (type_rate or 0) <= s['erreurs_type']
    verdict = 'non_teste' if precision is None else 'reussi' if ok else 'partiel' if tp else 'echec'
    return resultat(verdict, f'précision {precision} ({tp}/{tp + fp}, {neutral} neutres) ; rappel des personnes {recall_p} '
                    f'({persons_found}/{persons_req}) ; erreurs de type {type_rate} ({type_errors}/{matched_pairs})',
                    'GET /names + GET /names/{id}', dict(faux_positifs=false_pos, manquants=missing, releve=data),
                    metriques=dict(precision=precision, rappel_personnes=recall_p, erreurs_type=type_rate, vrais=tp, faux=fp,
                                   neutres=neutral, pieces=rows, couverture=data.get('coverage')),
                    notes='Un nom renvoyé est rattaché à une pièce par les documents de son profil ; appariement par écriture '
                          '(casse, accents, ponctuation ignorés). À confirmer à la lecture pour les faux positifs.')


@test('NOM-02', 'NOM', 'qualite', 'secondaire', True, 'Écritures voisines regroupées.',
      'Les écritures d’un même nom de la référence apparaissent sur une seule ligne (nom et variantes, ou même groupe).')
def nom_variants(ctx):
    data = ctx.api.get(f'/api/dossiers/{ctx.bench_id}/names').data
    if data.get('status') != 'ready':
        raise Prealable('relevé non prêt')
    index = {}
    for n in data['names']:
        for key in {name_key(n['name'])} | {name_key(v['text']) for v in n.get('variants') or []}:
            index.setdefault(key, set()).add(n.get('group') or n['name_id'])
    rows = []
    for doc in ctx.noms['documents']:
        for e in doc['names']:
            forms = {name_key(f) for f in e.get('written_forms') or []} - {''}
            if len(forms) < 2:
                continue
            groups = [index.get(f) for f in forms if index.get(f)]
            if len(groups) < 2:
                continue
            together = bool(set.intersection(*groups))
            rows.append(dict(piece=doc['file'], nom=e['name'], ecritures_relevees=len(groups), regroupees=together))
    together = sum(r['regroupees'] for r in rows)
    verdict = 'non_teste' if not rows else 'reussi' if together == len(rows) else 'partiel' if together else 'echec'
    return resultat(verdict, f'{together}/{len(rows)} noms à plusieurs écritures relevées regroupés', 'GET /names',
                    dict(noms=rows), metriques=dict(regroupes=together, total=len(rows)),
                    notes='Deux écritures éloignées (abréviation, nom de famille seul) peuvent légitimement rester séparées.')


@test('NOM-03', 'NOM', 'contrat', 'coeur', False, 'Occurrences mot pour mot (sans modèle).',
      'Le nombre d’occurrences par pièce égale celui d’une recherche indépendante (mots entiers, casse ignorée).')
def nom_occurrences(ctx):
    publies = ctx.publies()
    if not publies:
        raise Prealable('aucune pièce indexée')
    forms = terme(ctx, 'formes_exactes')
    r = ctx.api.post(f'/api/dossiers/{ctx.bench_id}/names/occurrences', dict(forms=forms, per_document=20))
    pattern = re.compile(r'(?<!\w)(?:' + '|'.join(r'[\W_]{0,3}'.join(map(re.escape, re.findall(r'\w+', f))) for f in forms) + r')(?!\w)', re.I)
    rows, checks = [], []
    got = {d['document_id']: d['count'] for d in (r.data or {}).get('documents', [])}
    for file, doc in publies.items():
        text = '\n'.join(ctx.pdf_pages(file))
        expected = len(pattern.findall(text))
        rows.append(dict(piece=file, attendu=expected, observe=got.get(doc, 0)))
        checks.append((f'{file} {got.get(doc, 0)}/{expected}', got.get(doc, 0) == expected))
    checks.insert(0, ('HTTP 200', r.status == 200))
    v, obs = verifs(checks)
    terminee, _ = ctx.ingestion_terminee()
    return resultat(v, obs, dict(forms=forms, per_document=20), r.brut(), metriques=dict(pieces=rows), provisoire=not terminee,
                    notes='Référence : texte pypdf des pièces, motif mots entiers et séparateurs libres (0 à 3) entre les mots.')


@test('NOM-04', 'NOM', 'contrat', 'coeur', True, 'Profil d’un nom relevé.',
      'GET /names/{id} : éléments relevés avec citation exacte (présente dans la pièce), pièces et voisinage.')
def nom_profile(ctx):
    data = ctx.api.get(f'/api/dossiers/{ctx.bench_id}/names').data
    target = next((n for n in data.get('names', []) if name_key(n['name']) in terme(ctx, 'personne_1')['cles']), None)
    if not target:
        raise Prealable(f'« {terme(ctx, "personne_1")["nom"]} » absent du relevé')
    r = ctx.api.get(f'/api/dossiers/{ctx.bench_id}/names/{target["name_id"]}')
    p = r.data if r.status == 200 else {}
    details = p.get('details') or []
    located = 0
    for d in details:
        file = ctx.fichier_de(d.get('document_id'))
        quote = d.get('quote') or d.get('text') or ''
        located += bool(file) and bool(d.get('page')) and norm(quote) in norm(ctx.page_text(file, d['page'], d['page'] + 1))
    v, obs = verifs([('HTTP 200', r.status == 200), ('éléments relevés', bool(details)),
                     ('citations retrouvées dans la pièce', bool(details) and located == len(details)),
                     ('pièces listées', bool(p.get('documents')))])
    return resultat(v, obs + f' ; {located}/{len(details)} citations localisées', f'GET /names/{target["name_id"]}', r.brut())


@test('NOM-05', 'NOM', 'contrat', 'secondaire', True, 'Profil d’un protagoniste du carnet.',
      'Le profil automatique du premier protagoniste du carnet réunit les noms relevés correspondant à son nom et à ses variantes.')
def nom_entity(ctx):
    ents = ctx.etat.get('entites') or {}
    if not ents.get('raslan'):
        raise Prealable('protagoniste absent (CAR-07)')
    r = ctx.api.get(f'/api/dossiers/{ctx.bench_id}/workspace/entities/{ents["raslan"]}/profile')
    auto = (r.data or {}).get('automatic') or {}
    v, obs = verifs([('HTTP 200', r.status == 200), ('relevé prêt', auto.get('status') == 'ready'),
                     ('noms rattachés', bool(auto.get('names'))), ('pièces', bool(auto.get('documents')))])
    return resultat(v, obs + f' ; {len(auto.get("names") or [])} nom(s)', 'GET /workspace/entities/{id}/profile', r.brut())


# === LNG : traductions =======================================================================

def traduction(ctx, language):
    file, doc, hits = ctx.passage(question=terme(ctx, 'question_passage_2'))
    text = hits[0]['text'][:1200]
    r = ctx.api.post(f'/api/dossiers/{ctx.bench_id}/excerpt-translation', dict(text=text, language=language), timeout=600)
    data = r.data if isinstance(r.data, dict) else {}
    translated = next((v for k, v in data.items() if isinstance(v, str) and len(v) > 20), '')
    ok = r.status == 200 and bool(translated)
    if language == 'ar' and ok:
        ok = bool(re.search(r'[؀-ۿ]', translated))
    return resultat('non_teste' if ok else 'echec', f'HTTP {r.status} ; traduction de {len(translated)} caractères'
                    + ('' if ok else ' : contrat non respecté'), dict(text=text, language=language, document=doc), r.brut(),
                    jugement=dict(grille='0/1/2', consigne='Fidélité de la traduction : 2 fidèle, 1 approximations sans contresens, '
                                  '0 contresens ou ajout.') if ok else None)


@test('LNG-03', 'LNG', 'qualite', 'secondaire', True, 'Traduction d’un extrait vers le français.',
      'HTTP 200, traduction fidèle (grille 0/1/2).')
def lng_fr(ctx):
    return traduction(ctx, 'fr')


@test('LNG-04', 'LNG', 'qualite', 'secondaire', True, 'Traduction d’un extrait vers l’arabe.',
      'HTTP 200, texte en écriture arabe, traduction fidèle (grille 0/1/2).')
def lng_ar(ctx):
    return traduction(ctx, 'ar')


# --- Exécution --------------------------------------------------------------------------------

def construire_registre(ctx):
    for build in FAMILLES:
        build(ctx)
    REGISTRE.sort(key=lambda t: t.ordre)
    ids = [t.id for t in REGISTRE]
    assert len(ids) == len(set(ids)), 'identifiants de tests en double'


def ecrire(ctx, t, res, duree, journal):
    record = dict(t.meta(), requete=res['requete'], observe=res['observe'], verdict=res['verdict'], duree_s=duree,
                  notes=res['notes'], provisoire=res['provisoire'], execute_le=utcnow(), metriques=res['metriques'],
                  jugement_requis=res['jugement_requis'], appels=journal)
    path = ctx.runs / f'{t.id}.json'
    brut = res['brut']
    encoded = json.dumps(brut, ensure_ascii=False)
    preuves = [str(path.relative_to(ROOT))] + res['preuves']
    if len(encoded) > INLINE_MAX:
        raw = ctx.runs / 'brut' / f'{t.id}.json'
        raw.write_text(encoded, encoding='utf-8')
        record['reponse'] = None
        record['reponse_fichier'] = str(raw.relative_to(ROOT))
        preuves.append(record['reponse_fichier'])
    else:
        record['reponse'] = brut
    record['preuve'] = preuves
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    os.replace(tmp, path)
    return record


def charger_brut(ctx, record):
    if record.get('reponse') is None and record.get('reponse_fichier'):
        record['reponse'] = json.loads((ROOT / record['reponse_fichier']).read_text(encoding='utf-8'))
    return record


def environnement(ctx):
    def git(*args):
        try:
            return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True, timeout=30).stdout.strip()
        except Exception as exc:  # noqa: BLE001 — l'environnement est consigné tel quel
            return f'indisponible ({exc})'
    try:
        import pypdf
        pypdf_version = pypdf.__version__
    except Exception:  # noqa: BLE001
        pypdf_version = None
    status = git('status', '--porcelain')
    health = ctx.api.get('/api/health')
    services = ctx.api.get('/api/health/services')
    return dict(releve_le=utcnow(), commit=git('rev-parse', 'HEAD'), arbre=status.splitlines(),
                health=health.data, services=services.data, pypdf=pypdf_version, python=sys.version.split()[0])


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('bench')
    parser.add_argument('--bloc', action='append', default=[])
    parser.add_argument('--id', action='append', default=[])
    parser.add_argument('--sans-qwen', action='store_true')
    parser.add_argument('--reprendre', action='store_true')
    parser.add_argument('--liste', action='store_true')
    parser.add_argument('--agreger', action='store_true')
    parser.add_argument('--passe')
    parser.add_argument('--reference', help='sous-dossier du banc qui porte un autre jeu de questions (avec --passe)')
    parser.add_argument('--api', default='http://127.0.0.1:8000')
    args = parser.parse_args()
    if args.passe and not re.fullmatch(r'[a-z0-9][a-z0-9-]*', args.passe):
        parser.error('--passe : lettres minuscules, chiffres et tirets seulement.')
    bench = Path(args.bench).resolve()
    blocs = {b.strip().upper() for item in args.bloc for b in item.split(',') if b.strip()}
    ids = {i.strip() for item in args.id for i in item.split(',') if i.strip()}

    check = subprocess.run([sys.executable, '-B', str(HERE / 'validate.py'), str(bench), '--check'],
                           capture_output=True, text=True)
    if check.returncode != 0:
        print(check.stdout + check.stderr)
        raise SystemExit('Référence modifiée depuis le gel (validate.py --check) : exécution refusée.')

    api = Api(args.api, sans_qwen=args.sans_qwen)
    if args.reference and (not args.passe or not (bench / args.reference / 'questions.json').exists()):
        parser.error('--reference : sous-dossier du banc avec questions.json, analyses.json et general.json, et --passe obligatoire.')
    ctx = Contexte(bench, api, args.sans_qwen, args.passe, args.reference)
    construire_registre(ctx)
    if args.liste:
        for t in REGISTRE:
            print(f'{t.id:12} {t.bloc} {t.type:8} {t.criticite:10} qwen={str(t.qwen).lower():5} {t.description[:90]}')
        print(f'{len(REGISTRE)} tests, dont {sum(not t.qwen for t in REGISTRE)} sans Qwen.')
        return
    import aggregate
    if args.agreger:
        aggregate.ecrire(ctx, REGISTRE)
        return
    selected = [t for t in REGISTRE if (not blocs or t.bloc in blocs) and (not ids or t.id in ids)
                and (not args.sans_qwen or not t.qwen)]
    try:
        env = environnement(ctx)
    except BackendInjoignable as exc:
        raise SystemExit(f'Backend injoignable : {exc}')
    envs = ctx.etat.setdefault('environnements', [])
    envs.append(env)
    ctx.save_etat()
    if any(t.qwen for t in selected):
        terminee, raison = ctx.ingestion_terminee()
        if not terminee:
            raise SystemExit(f'Ingestion non terminée ({raison}) : tests Qwen refusés. Utiliser --sans-qwen.')
    log(f'{len(selected)} test(s) sélectionné(s)')
    counts = {}
    stopped = None
    waited_queue = False
    for t in selected:
        existing = ctx.enregistrement(t.id)
        if args.reprendre and existing and existing.get('verdict') and not existing.get('provisoire'):
            continue
        if t.qwen and t.bloc in ('REC', 'RER', 'ANA', 'GEN', 'CHR', 'NOM', 'LNG') and not waited_queue:
            log('attente de la file Qwen (imports et préparations dérivées)…')
            try:
                ctx.attendre_file_qwen()
            except Prealable as exc:
                stopped = str(exc)
                break
            waited_queue = True
        if t.qwen and not args.sans_qwen:
            # Sans Qwen, un test se replie ou échoue en une seconde : il mesurerait la panne, pas l'application.
            services = api.get('/api/health/services')
            etat = ((services.data or {}).get('analysis') or {}).get('status') if services.status == 200 else None
            if etat != 'ok':
                stopped = f'Qwen injoignable avant {t.id} (analysis : {etat}) ; relancer avec --reprendre'
                log(f'ARRÊT : {stopped}')
                break
        log(f'{t.id} — {t.description[:80]}')
        api.journal = []
        started = time.monotonic()
        try:
            res = t.fn(ctx)
        except Prealable as exc:
            res = resultat('non_teste', f'Non mené : {exc.raison}', provisoire=exc.provisoire)
        except AppelInterdit as exc:
            res = resultat('non_teste', f'Interrompu par la garde sans Qwen : {exc}', provisoire=True,
                           notes='Erreur du banc : ce test ne devait faire aucun appel Qwen.')
        except BackendInjoignable as exc:
            stopped = str(exc)
            log(f'ARRÊT : backend injoignable : {exc}')
            break
        except Exception as exc:  # noqa: BLE001 — consigné comme test non mené, avec la trace
            import traceback
            res = resultat('non_teste', f'Erreur du banc : {type(exc).__name__}: {exc}', provisoire=True,
                           notes=traceback.format_exc()[-3000:])
        duree = round(time.monotonic() - started, 2)
        record = ecrire(ctx, t, res, duree, api.journal)
        counts[record['verdict']] = counts.get(record['verdict'], 0) + 1
        log(f'  → {record["verdict"]}{" (provisoire)" if record["provisoire"] else ""} : {record["observe"][:160]}')
    aggregate.ecrire(ctx, REGISTRE)
    log(f'verdicts : {counts}')
    if stopped:
        raise SystemExit(f'Arrêt : {stopped}')


if __name__ == '__main__':
    main()
