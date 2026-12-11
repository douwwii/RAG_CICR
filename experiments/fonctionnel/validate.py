"""Valide et fige la référence d'un banc fonctionnel.

Usage, depuis la racine du dépôt :

    .venv/bin/python -B experiments/fonctionnel/validate.py experiments/fonctionnel/<banc>
    .venv/bin/python -B experiments/fonctionnel/validate.py experiments/fonctionnel/<banc> --check

Le script ne contacte aucun service. Il lit `corpus.config.json` pour trouver les
pièces, extrait leur texte page par page avec pypdf, puis vérifie les fichiers de
`<banc>/reference/` : JSON valides, champs requis, identifiants uniques, quotas,
formats de date, et présence de chaque citation dans la page désignée
(comparaison insensible à la casse et aux blancs : tabulations, retours à la
ligne et espaces sont ignorés, y compris au milieu d'un mot). En cas de succès,
il écrit `reference/FREEZE.json`. Avec `--check`, il vérifie seulement que les
empreintes des fichiers de référence n'ont pas changé depuis le gel.
"""
import datetime as dt
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[2]
REFERENCE_FILES = ['questions.json', 'analyses.json', 'general.json', 'chronologie.json', 'noms.json']
CATEGORIES = {
    'factuelle': 10, 'multi_pieces': 5, 'dates_nombres': 5, 'negation_incertitude': 4,
    'variantes_ecriture': 4, 'langue_croisee': 7, 'entites_ambigues': 3, 'absente': 5,
}
CROSS_LANGUAGES = {'fr': 5, 'ar': 2}
LANGUAGES = {'en', 'fr', 'ar'}
STATUSES = {'supported', 'not_in_corpus'}
MODES = {'dossier', 'depot_pdf', 'depot_texte'}
MODALITIES = {'affirme', 'rapporte', 'incertain', 'nie'}
NAME_TYPES = {'person', 'organization', 'place'}
QUOTE_MIN, QUOTE_MAX = 40, 300
MIN_QUESTIONS_PER_PIECE = 2
DATE_RE = re.compile(r'^\d{4}(-\d{2}(-\d{2})?)?$')


def norm(text: str) -> str:
    """Casse et blancs ignorés, rien d'autre."""
    return ''.join(text.casefold().split())


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Validator:
    def __init__(self, bench_dir: Path):
        self.bench_dir = bench_dir
        self.ref_dir = bench_dir / 'reference'
        config = json.loads((bench_dir / 'corpus.config.json').read_text(encoding='utf-8'))
        manifest = json.loads((bench_dir / 'corpus.json').read_text(encoding='utf-8'))
        self.output_dir = ROOT / config['output_dir']
        self.pieces = [doc['file'] for doc in manifest['documents']]
        # Langues admises et quotas de langue croisée : propres au banc (défauts du banc Coblence).
        self.languages = set(config.get('question_languages') or LANGUAGES)
        self.cross_languages = config.get('cross_languages') or CROSS_LANGUAGES
        self.errors: list[str] = []
        self.warnings: list[str] = []
        self._pdf_cache: dict[str, list[str]] = {}
        self._text_cache: dict[str, str] = {}

    # --- sources -------------------------------------------------------------
    def pdf_pages(self, file: str) -> list[str] | None:
        if file not in self._pdf_cache:
            path = self.output_dir / 'corpus' / file
            if not path.exists():
                return None
            self._pdf_cache[file] = [norm(page.extract_text() or '') for page in PdfReader(str(path)).pages]
        return self._pdf_cache[file]

    def text_file(self, file: str) -> str | None:
        if file not in self._text_cache:
            path = self.output_dir / file
            if not path.exists():
                return None
            self._text_cache[file] = norm(path.read_text(encoding='utf-8'))
        return self._text_cache[file]

    def check_quote(self, where: str, file: str, page, quote, *, text_mode: bool = False) -> bool:
        if not isinstance(quote, str) or not quote.strip():
            self.errors.append(f'{where}: citation absente')
            return False
        length = len(' '.join(quote.split()))
        if not QUOTE_MIN <= length <= QUOTE_MAX:
            self.errors.append(f'{where}: citation de {length} caractères (attendu {QUOTE_MIN}-{QUOTE_MAX})')
        needle = norm(quote)
        if text_mode:
            if page is not None:
                self.errors.append(f'{where}: page doit valoir null pour un fichier texte')
            haystack = self.text_file(file)
            if haystack is None:
                self.errors.append(f'{where}: fichier texte introuvable {file}')
                return False
            if needle not in haystack:
                self.errors.append(f'{where}: citation introuvable dans {file} : {quote[:70]!r}')
                return False
            return True
        pages = self.pdf_pages(file)
        if pages is None:
            self.errors.append(f'{where}: pièce introuvable {file}')
            return False
        if not isinstance(page, int) or not 1 <= page <= len(pages):
            self.errors.append(f'{where}: page {page!r} hors de {file} (1-{len(pages)})')
            return False
        if needle not in pages[page - 1]:
            found = [i + 1 for i, text in enumerate(pages) if needle in text]
            hint = f' (trouvée p. {found})' if found else ''
            self.errors.append(f'{where}: citation absente de {file} p. {page}{hint} : {quote[:70]!r}')
            return False
        others = [i + 1 for i, text in enumerate(pages) if needle in text and i + 1 != page]
        if others:
            self.warnings.append(f'{where}: citation présente aussi p. {others} de {file}')
        return True

    def load(self, name: str):
        path = self.ref_dir / name
        if not path.exists():
            self.errors.append(f'{name}: fichier manquant')
            return None
        try:
            return json.loads(path.read_text(encoding='utf-8'))
        except json.JSONDecodeError as exc:
            self.errors.append(f'{name}: JSON invalide ({exc})')
            return None

    def require(self, where: str, obj: dict, fields: list[str]) -> bool:
        missing = [field for field in fields if field not in obj]
        if missing:
            self.errors.append(f'{where}: champs manquants {missing}')
        return not missing

    def check_unique(self, name: str, ids: list) -> None:
        for value, count in Counter(ids).items():
            if count > 1:
                self.errors.append(f'{name}: identifiant {value!r} répété {count} fois')

    def check_date(self, where: str, value, *, nullable: bool = False) -> dt.date | None:
        if value is None and nullable:
            return None
        if not isinstance(value, str) or not DATE_RE.match(value):
            self.errors.append(f'{where}: date {value!r} hors format AAAA, AAAA-MM ou AAAA-MM-JJ')
            return None
        parts = [int(p) for p in value.split('-')] + [1, 1]
        try:
            return dt.date(parts[0], parts[1], parts[2])
        except ValueError:
            self.errors.append(f'{where}: date {value!r} impossible')
            return None

    # --- fichiers ------------------------------------------------------------
    def questions(self) -> dict:
        data = self.load('questions.json')
        if data is None:
            return {}
        cases = data.get('cases', [])
        quotas = data.get('quotas', CATEGORIES)
        self.check_unique('questions.json', [case.get('id') for case in cases])
        per_piece: dict[str, set] = {piece: set() for piece in self.pieces}
        categories, cross = Counter(), Counter()
        fields = ['id', 'category', 'language', 'question', 'expected_answer_fr', 'status', 'critical',
                  'pitfalls_fr', 'evidence_groups']
        for case in cases:
            cid = case.get('id', '?')
            where = f'questions.json {cid}'
            if not self.require(where, case, fields):
                continue
            category = case['category']
            categories[category] += 1
            if category not in quotas:
                self.errors.append(f'{where}: catégorie inconnue {category!r}')
            if case['language'] not in self.languages:
                self.errors.append(f'{where}: langue inconnue {case["language"]!r}')
            if category == 'langue_croisee':
                cross[case['language']] += 1
            if case['status'] not in STATUSES:
                self.errors.append(f'{where}: statut inconnu {case["status"]!r}')
            if not isinstance(case['critical'], bool):
                self.errors.append(f'{where}: critical doit être un booléen')
            for field in ('question', 'expected_answer_fr', 'pitfalls_fr'):
                if not str(case[field]).strip():
                    self.errors.append(f'{where}: {field} vide')
            groups = case['evidence_groups']
            if case['status'] == 'not_in_corpus':
                if category != 'absente':
                    self.errors.append(f'{where}: not_in_corpus hors catégorie absente')
                if groups:
                    self.errors.append(f'{where}: un cas not_in_corpus ne doit pas avoir de groupe de preuves')
                if not str(case.get('absence_note_fr', '')).strip():
                    self.errors.append(f'{where}: absence_note_fr requise')
                continue
            if category == 'absente':
                self.errors.append(f'{where}: un cas absente doit avoir le statut not_in_corpus')
            if not groups:
                self.errors.append(f'{where}: aucun groupe de preuves')
            files_by_group = []
            for gi, group in enumerate(groups, 1):
                gwhere = f'{where} groupe {gi}'
                if not self.require(gwhere, group, ['label', 'alternatives']) or not group['alternatives']:
                    self.errors.append(f'{gwhere}: aucune alternative')
                    continue
                files = set()
                for ai, alt in enumerate(group['alternatives'], 1):
                    awhere = f'{gwhere} alt {ai}'
                    if not self.require(awhere, alt, ['file', 'page', 'quote']):
                        continue
                    if alt['file'] not in per_piece:
                        self.errors.append(f'{awhere}: pièce hors corpus {alt["file"]!r}')
                        continue
                    per_piece[alt['file']].add(cid)
                    files.add(alt['file'])
                    self.check_quote(awhere, alt['file'], alt['page'], alt['quote'])
                files_by_group.append(files)
            if category == 'multi_pieces':
                distinct = {f for files in files_by_group for f in files}
                single = [files for files in files_by_group if len(files) == 1]
                if len({next(iter(f)) for f in single}) < 2:
                    self.errors.append(f'{where}: multi_pieces exige au moins deux groupes ancrés chacun dans un seul rapport différent ({sorted(distinct)})')
        for category, expected in quotas.items():
            if categories[category] != expected:
                self.errors.append(f'questions.json: catégorie {category} = {categories[category]} (attendu {expected})')
        for language, expected in self.cross_languages.items():
            if quotas.get('langue_croisee') and cross[language] != expected:
                self.errors.append(f'questions.json: langue_croisee en {language} = {cross[language]} (attendu {expected})')
        for piece, ids in per_piece.items():
            if len(ids) < MIN_QUESTIONS_PER_PIECE:
                self.errors.append(f'questions.json: {piece} visée par {len(ids)} question(s) (minimum {MIN_QUESTIONS_PER_PIECE})')
        return {'cases': len(cases), 'by_category': dict(sorted(categories.items())),
                'by_piece': {piece: len(ids) for piece, ids in per_piece.items()}}

    def analyses(self) -> dict:
        data = self.load('analyses.json')
        if data is None:
            return {}
        tasks = data.get('tasks', [])
        self.check_unique('analyses.json', [task.get('id') for task in tasks])
        modes = Counter()
        abstentions = 0
        for task in tasks:
            tid = task.get('id', '?')
            where = f'analyses.json {tid}'
            if not self.require(where, task, ['id', 'mode', 'file', 'language', 'question', 'expected_findings',
                                              'closed_list', 'distractors_fr']):
                continue
            mode = task['mode']
            modes[mode] += 1
            if mode not in MODES:
                self.errors.append(f'{where}: mode inconnu {mode!r}')
            text_mode = mode == 'depot_texte'
            if not text_mode and task['file'] not in self.pieces:
                self.errors.append(f'{where}: pièce hors corpus {task["file"]!r}')
                continue
            findings = task['expected_findings']
            if not findings:
                abstentions += 1
                if not str(task['distractors_fr']).strip():
                    self.errors.append(f'{where}: abstention sans distracteur décrit')
            for fi, finding in enumerate(findings, 1):
                fwhere = f'{where} constat {fi}'
                if not self.require(fwhere, finding, ['label_fr', 'alternatives']) or not finding['alternatives']:
                    self.errors.append(f'{fwhere}: aucune alternative')
                    continue
                for ai, alt in enumerate(finding['alternatives'], 1):
                    awhere = f'{fwhere} alt {ai}'
                    if self.require(awhere, alt, ['page', 'quote']):
                        self.check_quote(awhere, task['file'], alt['page'], alt['quote'], text_mode=text_mode)
        if not abstentions:
            self.errors.append('analyses.json: aucune tâche d’abstention (expected_findings vide)')
        return {'tasks': len(tasks), 'by_mode': dict(sorted(modes.items())), 'abstentions': abstentions}

    def general(self) -> dict:
        data = self.load('general.json')
        if data is None:
            return {}
        questions = data.get('questions', [])
        self.check_unique('general.json', [q.get('id') for q in questions])
        for question in questions:
            qid = question.get('id', '?')
            where = f'general.json {qid}'
            if not self.require(where, question, ['id', 'question', 'key_points_fr']):
                continue
            points = question['key_points_fr']
            if not 3 <= len(points) <= 6:
                self.errors.append(f'{where}: {len(points)} points clés (attendu 3-6)')
            for pi, point in enumerate(points, 1):
                pwhere = f'{where} point {pi}'
                if not self.require(pwhere, point, ['point_fr', 'anchors']):
                    continue
                if not point['anchors'] and not point.get('absence'):
                    self.errors.append(f'{pwhere}: aucune ancre (ou absence: true)')
                for ai, anchor in enumerate(point['anchors'], 1):
                    awhere = f'{pwhere} ancre {ai}'
                    if not self.require(awhere, anchor, ['file', 'page', 'quote']):
                        continue
                    if anchor['file'] not in self.pieces:
                        self.errors.append(f'{awhere}: pièce hors corpus {anchor["file"]!r}')
                        continue
                    self.check_quote(awhere, anchor['file'], anchor['page'], anchor['quote'])
        return {'questions': len(questions)}

    def chronologie(self) -> dict:
        data = self.load('chronologie.json')
        if data is None:
            return {}
        counts = {}
        for doc in data.get('documents', []):
            file = doc.get('file', '?')
            if file not in self.pieces:
                self.errors.append(f'chronologie.json: pièce hors corpus {file!r}')
                continue
            mentions = doc.get('mentions', [])
            counts[file] = len(mentions)
            for mi, mention in enumerate(mentions, 1):
                where = f'chronologie.json {file} mention {mi}'
                if not self.require(where, mention, ['page', 'quote', 'date_expression', 'date_start', 'date_end',
                                                     'year_explicit', 'modality', 'summary_fr']):
                    continue
                start = self.check_date(where, mention['date_start'])
                end = self.check_date(where, mention['date_end'], nullable=True)
                if start and end and end < start:
                    self.errors.append(f'{where}: date_end antérieure à date_start')
                if mention['modality'] not in MODALITIES:
                    self.errors.append(f'{where}: modalité inconnue {mention["modality"]!r}')
                if not isinstance(mention['year_explicit'], bool):
                    self.errors.append(f'{where}: year_explicit doit être un booléen')
                if norm(mention['date_expression']) not in norm(mention['quote']):
                    self.errors.append(f'{where}: date_expression absente de la citation')
                self.check_quote(where, file, mention['page'], mention['quote'])
        for ei, item in enumerate(data.get('excluded_relative', []), 1):
            where = f'chronologie.json exclusion {ei}'
            if self.require(where, item, ['file', 'page', 'quote', 'raison_fr']):
                self.check_quote(where, item['file'], item['page'], item['quote'])
        return {'mentions': counts, 'excluded_relative': len(data.get('excluded_relative', []))}

    def noms(self) -> dict:
        data = self.load('noms.json')
        if data is None:
            return {}
        counts = {}
        for doc in data.get('documents', []):
            file = doc.get('file', '?')
            pages = self.pdf_pages(file) if file in self.pieces else None
            if pages is None:
                self.errors.append(f'noms.json: pièce hors corpus {file!r}')
                continue
            whole = ''.join(pages)
            names = doc.get('names', [])
            types = Counter()
            self.check_unique(f'noms.json {file}', [norm(n.get('name', '')) for n in names])
            for ni, entry in enumerate(names, 1):
                where = f'noms.json {file} nom {ni} ({entry.get("name", "?")})'
                if not self.require(where, entry, ['type', 'name', 'written_forms', 'first_page', 'quote']):
                    continue
                types[entry['type']] += 1
                if entry['type'] not in NAME_TYPES:
                    self.errors.append(f'{where}: type inconnu {entry["type"]!r}')
                for accepted in entry.get('accepted_types', []):
                    if accepted not in NAME_TYPES:
                        self.errors.append(f'{where}: type accepté inconnu {accepted!r}')
                forms = entry['written_forms']
                if entry['name'] not in forms:
                    self.errors.append(f'{where}: name absent de written_forms')
                for form in forms:
                    if norm(form) not in whole:
                        self.errors.append(f'{where}: écriture {form!r} introuvable dans la pièce')
                if self.check_quote(where, file, entry['first_page'], entry['quote']):
                    if not any(norm(form) in norm(entry['quote']) for form in forms):
                        self.errors.append(f'{where}: aucune écriture du nom dans la citation')
                    earlier = [i + 1 for i, text in enumerate(pages[:entry['first_page'] - 1])
                               if any(norm(form) in text for form in forms)]
                    if earlier:
                        self.warnings.append(f'{where}: une écriture apparaît dès la p. {earlier[0]}')
            counts[file] = dict(sorted(types.items()))
        return {'names': counts}

    # --- gel -----------------------------------------------------------------
    def digests(self) -> dict:
        return {name: sha256(self.ref_dir / name) for name in REFERENCE_FILES if (self.ref_dir / name).exists()}


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if len(args) != 1:
        print(__doc__)
        return 2
    bench_dir = Path(args[0]).resolve()
    validator = Validator(bench_dir)
    freeze_path = validator.ref_dir / 'FREEZE.json'
    if '--check' in sys.argv:
        if not freeze_path.exists():
            print('FREEZE.json absent : référence non figée.')
            return 1
        frozen = json.loads(freeze_path.read_text(encoding='utf-8'))['sha256']
        current = validator.digests()
        changed = sorted(name for name in set(frozen) | set(current) if frozen.get(name) != current.get(name))
        if changed:
            print('Empreintes modifiées depuis le gel : ' + ', '.join(changed))
            return 1
        print(f'Référence inchangée depuis le gel ({len(frozen)} fichiers).')
        return 0

    summary = {
        'questions': validator.questions(),
        'analyses': validator.analyses(),
        'general': validator.general(),
        'chronologie': validator.chronologie(),
        'noms': validator.noms(),
    }
    for warning in validator.warnings:
        print(f'avertissement : {warning}')
    if validator.errors:
        for error in validator.errors:
            print(f'ERREUR : {error}')
        print(f'{len(validator.errors)} erreur(s), {len(validator.warnings)} avertissement(s). Référence non figée.')
        return 1
    freeze = {
        'bench': bench_dir.name,
        'frozen_at': dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds'),
        'validator': 'experiments/fonctionnel/validate.py',
        'sha256': validator.digests(),
        'summary': summary,
    }
    freeze_path.write_text(json.dumps(freeze, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f'0 erreur, {len(validator.warnings)} avertissement(s). Référence figée : {freeze_path.relative_to(ROOT)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
