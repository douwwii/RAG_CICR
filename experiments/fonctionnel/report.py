"""Rapport PDF d'un banc fonctionnel, généré sans saisie manuelle.

Usage, depuis la racine du dépôt :

    .venv/bin/python -B experiments/fonctionnel/report.py experiments/fonctionnel/<banc> [--passe NOM] [--inedit NOM]

Avec `--passe NOM`, le rapport décrit la passe rejouée (`results-NOM.json`, `runs-NOM/`) et la
compare à la passe d'origine : section « Avant / après », verdicts et mesures côte à côte.
Avec `--inedit NOM`, il ajoute les résultats d'un jeu de questions inédit (`results-NOM.json`,
`runs-NOM/`, référence dans `<banc>/reference-inedite/`) et les liste en annexe avec ceux du banc.
Les textes rédigés (changements, défauts, avis d'aptitude) sont lus dans `runs-NOM/verifications/`.

Sources : `results.json` (écrit par run.py), `ingestion.json`, `gel/`, `backup/`, `diagnostic/`,
`runs/captures/`, la référence figée du banc et son manifeste. Les blocs non exécutés apparaissent
comme tels. Le texte arabe, que ReportLab ne met pas en forme, est rendu en image (Pillow + raqm).
Sortie : `output/pdf/benchmark-fonctionnel-<banc>.pdf`.
"""
import hashlib
import json
import re
import sys
from datetime import datetime
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (
    CondPageBreak, HRFlowable, Image, KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
    TableStyle,
)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FONTS = Path('/usr/share/fonts/google-noto')
ARABIC_FONT = Path('/usr/share/fonts/google-noto-vf/NotoSansArabic[wght].ttf')
PARIS = ZoneInfo('Europe/Paris')
NAVY = colors.HexColor('#173347')
TEAL = colors.HexColor('#087F8C')
MUTED = colors.HexColor('#536876')
PALE = colors.HexColor('#EEF5F6')
RULE = colors.HexColor('#DDE6E9')
VERDICT_COLORS = {
    'fonctionnelle': '#1E7B4A', 'fonctionnelle_avec_reserves': '#B26B00', 'non_fonctionnelle': '#B3261E',
    'non_testee': '#536876', 'reussi': '#1E7B4A', 'partiel': '#B26B00', 'echec': '#B3261E', 'non_teste': '#536876',
}
VERDICT_LABELS = {
    'fonctionnelle': 'Fonctionnelle', 'fonctionnelle_avec_reserves': 'Fonctionnelle avec réserves',
    'non_fonctionnelle': 'Non fonctionnelle', 'non_testee': 'Non testée',
    'reussi': 'Réussi', 'partiel': 'Partiel', 'echec': 'Échec', 'non_teste': 'Non testé',
}
ARABIC_RUN = re.compile(r'[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]+'
                        r'(?:[\s،؟؛().,:«»"]*[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]+)*')


def paris(value):
    if not value:
        return '—'
    return datetime.fromisoformat(value).astimezone(PARIS).strftime('%d/%m/%Y %H:%M')


def pct(value):
    if value is None:
        return '—'
    if isinstance(value, (int, float)) and value <= 1:
        return (f'{value:.2%}' if 0 < value < 0.1 else f'{value:.0%}').replace('.', ',')
    return str(value)


def num(value, digits=3):
    if value is None:
        return '—'
    if isinstance(value, bool):
        return 'oui' if value else 'non'
    if isinstance(value, float):
        return f'{value:.{digits}f}'.rstrip('0').rstrip('.') if digits else f'{value:.0f}'
    return str(value)


def seconds(value):
    if value is None:
        return '—'
    value = float(value)
    return f'{value:.0f} s' if value < 120 else f'{value / 60:.1f} min'


class Arabe:
    """Rend les passages arabes en images insérées dans les paragraphes (mise en forme et sens RTL)."""

    def __init__(self, cache):
        self.cache = cache
        self.cache.mkdir(parents=True, exist_ok=True)
        self.available = ARABIC_FONT.exists()
        if self.available:
            from PIL import ImageFont, features
            self.available = features.check('raqm')
            if self.available:
                self.font = ImageFont.truetype(str(ARABIC_FONT), 64, layout_engine=ImageFont.Layout.RAQM)

    def image(self, text, size, color):
        from PIL import Image as PILImage, ImageDraw
        key = hashlib.sha1(f'{text}|{color}'.encode()).hexdigest()[:16]
        path = self.cache / f'{key}.png'
        ascent, descent = self.font.getmetrics()
        width = int(self.font.getlength(text, direction='rtl')) + 8
        if not path.exists():
            img = PILImage.new('RGBA', (width, ascent + descent), (255, 255, 255, 0))
            ImageDraw.Draw(img).text((4, ascent), text, font=self.font, fill=color, anchor='ls', direction='rtl',
                                     language='ar')
            img.save(path)
        scale = size * 1.05 / 64  # corps de la police de rendu : 64 px = 1 em
        return path, width * scale, (ascent + descent) * scale, descent * scale

    def lines(self, run, size, color, max_width):
        """Coupe un passage arabe en lignes (ordre logique) qui tiennent dans max_width."""
        words, lines = run.split(), []
        for word in words:
            candidate = f'{lines[-1]} {word}' if lines else word
            if lines and self.image(candidate, size, color)[1] <= max_width:
                lines[-1] = candidate
            else:
                lines.append(word)
        return lines

    def markup(self, text, size=9, color='#173347', max_width=None):
        """Texte échappé pour Paragraph, passages arabes remplacés par des images en ligne.

        Une image ne se coupe pas : un passage plus large que max_width est rendu sur plusieurs lignes.
        """
        text = (text or '').replace('→', '->')   # flèche absente des polices Noto utilisées
        if not self.available or not ARABIC_RUN.search(text):
            return escape(text)
        out, last = [], 0
        for match in ARABIC_RUN.finditer(text):
            out.append(escape(text[last:match.start()]))
            run = match.group()
            parts = self.lines(run, size, color, max_width) if max_width and self.image(run, size, color)[1] > max_width else [run]
            images = []
            for part in parts:
                path, w, h, d = self.image(part, size, color)
                images.append(f'<img src="{path}" width="{w:.1f}" height="{h:.1f}" valign="{-d:.1f}"/>')
            out.append('<br/>'.join(images))
            last = match.end()
        out.append(escape(text[last:]))
        return ''.join(out)


class Rapport:
    def __init__(self, bench_dir, passe=None, inedit=None):
        self.bench_dir = bench_dir
        self.passe = passe
        self.config = json.loads((bench_dir / 'corpus.config.json').read_text(encoding='utf-8'))
        self.manifest = json.loads((bench_dir / 'corpus.json').read_text(encoding='utf-8'))
        ref = bench_dir / 'reference'
        self.questions = json.loads((ref / 'questions.json').read_text(encoding='utf-8'))['cases']
        self.analyses = json.loads((ref / 'analyses.json').read_text(encoding='utf-8'))['tasks']
        self.general = json.loads((ref / 'general.json').read_text(encoding='utf-8'))['questions']
        self.freeze = json.loads((ref / 'FREEZE.json').read_text(encoding='utf-8'))
        self.out = ROOT / self.config['output_dir']
        origine = self.out / 'results.json'
        path = self.out / f'results-{passe}.json' if passe else origine
        for needed in {origine, path}:
            if not needed.exists():
                raise SystemExit(f'{needed.name} absent : lancer run.py (ou run.py --agreger) avant le rapport.')
        self.results = json.loads(path.read_text(encoding='utf-8'))
        # Passe d'origine, pour la comparaison ; None quand le rapport porte sur elle.
        self.avant = json.loads(origine.read_text(encoding='utf-8')) if passe else None
        self.runs = self.out / (f'runs-{passe}' if passe else 'runs')
        self.ingestion = json.loads((self.out / 'ingestion.json').read_text(encoding='utf-8'))
        self.records = {e['id']: e for e in self.results['enregistrements']}
        self.verif = self.runs / 'verifications'
        self.changements = self.lire(self.verif / 'changements.json') or {}
        self.defauts_data = self.lire(self.verif / 'defauts.json') or {}
        # Jeu inédit : seconde passe sur des questions absentes de la référence figée (run.py --reference).
        self.inedit = None
        if inedit:
            jeu, runs = bench_dir / 'reference-inedite', self.out / f'runs-{inedit}'
            res = json.loads((self.out / f'results-{inedit}.json').read_text(encoding='utf-8'))
            self.inedit = dict(nom=inedit, runs=runs, results=res, records={e['id']: e for e in res['enregistrements']},
                               questions=json.loads((jeu / 'questions.json').read_text(encoding='utf-8'))['cases'],
                               analyses=json.loads((jeu / 'analyses.json').read_text(encoding='utf-8'))['tasks'],
                               general=json.loads((jeu / 'general.json').read_text(encoding='utf-8'))['questions'],
                               modes=self.lire(runs / 'verifications' / 'modes-recents.json') or {})
        self.dest = ROOT / 'output' / 'pdf' / f'benchmark-fonctionnel-{self.config["bench"]}.pdf'
        self.arabe = Arabe(self.out / 'rapport-images')
        self.width = A4[0] - 90
        self.story = []
        self.styles = self.make_styles()

    # --- Mise en page ---------------------------------------------------------------------------

    @staticmethod
    def make_styles():
        pdfmetrics.registerFont(TTFont('Noto', str(FONTS / 'NotoSans-Regular.ttf')))
        pdfmetrics.registerFont(TTFont('NotoBold', str(FONTS / 'NotoSans-Bold.ttf')))
        pdfmetrics.registerFont(TTFont('NotoItalic', str(FONTS / 'NotoSans-Italic.ttf')))
        pdfmetrics.registerFont(TTFont('NotoBoldItalic', str(FONTS / 'NotoSans-BoldItalic.ttf')))
        pdfmetrics.registerFont(TTFont('NotoMono', str(FONTS / 'NotoSansMono-Regular.ttf')))
        pdfmetrics.registerFontFamily('Noto', normal='Noto', bold='NotoBold', italic='NotoItalic', boldItalic='NotoBoldItalic')
        s = {}
        s['Title'] = ParagraphStyle('Title', fontName='NotoBold', fontSize=21, leading=26, textColor=NAVY, spaceAfter=10)
        s['H1'] = ParagraphStyle('H1', fontName='NotoBold', fontSize=16, leading=21, textColor=NAVY, spaceAfter=10)
        s['H2'] = ParagraphStyle('H2', fontName='NotoBold', fontSize=11.5, leading=15, textColor=TEAL, spaceBefore=10, spaceAfter=6, keepWithNext=True)
        s['Body'] = ParagraphStyle('Body', fontName='Noto', fontSize=9.2, leading=13.2, textColor=NAVY, spaceAfter=6)
        s['Small'] = ParagraphStyle('Small', fontName='Noto', fontSize=8, leading=10.8, textColor=MUTED, spaceAfter=4)
        s['Cell'] = ParagraphStyle('Cell', fontName='Noto', fontSize=7.4, leading=9.4, textColor=NAVY)
        s['CellB'] = ParagraphStyle('CellB', parent=s['Cell'], fontName='NotoBold')
        s['CellS'] = ParagraphStyle('CellS', parent=s['Cell'], fontSize=7, leading=8.8)
        s['Mono'] = ParagraphStyle('Mono', fontName='NotoMono', fontSize=7, leading=9, textColor=NAVY)
        s['Badge'] = ParagraphStyle('Badge', fontName='NotoBold', fontSize=8.2, leading=11, textColor=TEAL, spaceAfter=4)
        s['Question'] = ParagraphStyle('Question', fontName='NotoBold', fontSize=9.4, leading=13, textColor=NAVY, spaceAfter=3)
        s['Metric'] = ParagraphStyle('Metric', fontName='NotoBold', fontSize=16, leading=20, textColor=TEAL, alignment=TA_CENTER)
        s['MetricLabel'] = ParagraphStyle('MetricLabel', fontName='Noto', fontSize=7.8, leading=10, textColor=NAVY, alignment=TA_CENTER)
        return s

    def p(self, text, style='Body', raw=False, max_width=None):
        st = self.styles[style]
        return Paragraph(text if raw else self.arabe.markup(text, st.fontSize, '#173347', max_width or self.width), st)

    def add(self, text, style='Body', raw=False):
        self.story.append(self.p(text, style, raw))

    def verdict(self, value, style='CellB'):
        color = VERDICT_COLORS.get(value, '#536876')
        return self.p(f'<font color="{color}">{escape(VERDICT_LABELS.get(value, str(value)))}</font>', style, raw=True)

    def table(self, rows, widths, header=True, cells=None):
        data = []
        for i, row in enumerate(rows):
            line = []
            for value in row:
                if isinstance(value, (Paragraph, Image, Table)):
                    line.append(value)
                else:
                    line.append(self.p(str(value) if value is not None else '—', 'CellB' if header and i == 0 else (cells or 'Cell')))
            data.append(line)
        t = Table(data, colWidths=widths, hAlign='LEFT', repeatRows=1 if header else 0)
        style = [('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LEFTPADDING', (0, 0), (-1, -1), 4),
                 ('RIGHTPADDING', (0, 0), (-1, -1), 4), ('TOPPADDING', (0, 0), (-1, -1), 3),
                 ('BOTTOMPADDING', (0, 0), (-1, -1), 3), ('LINEBELOW', (0, 0), (-1, -1), 0.3, RULE)]
        if header:
            style += [('BACKGROUND', (0, 0), (-1, 0), PALE), ('LINEBELOW', (0, 0), (-1, 0), 1, TEAL)]
        t.setStyle(TableStyle(style))
        self.story.append(t)
        self.story.append(Spacer(1, 6))

    @staticmethod
    def lire(path):
        return json.loads(path.read_text(encoding='utf-8')) if path.exists() else None

    def pieces_etat(self):
        files = [d['file'] for d in self.manifest['documents']]
        if self.passe:
            # État réel relevé par IMP-02 pendant la passe (GET documents), pas celui de l'ingestion d'origine.
            rows = {r['piece']: r for r in ((self.lire(self.runs / 'IMP-02.json') or {}).get('reponse') or {}).get('pieces') or []}
            done = [f for f in files if (rows.get(f) or {}).get('statut') == 'done']
            tech = [f for f in done if 'Découpage thématique indisponible' in (rows[f].get('avertissement') or '')]
            self.partiels = [f for f in done if 'Découpage thématique partiel' in (rows[f].get('avertissement') or '')]
            return files, done, [f for f in files if f not in done], tech
        pieces = self.ingestion.get('pieces', {})
        done = [f for f in files if (pieces.get(f) or {}).get('status') == 'complete']
        errors = [f for f in files if (pieces.get(f) or {}).get('status') == 'error']
        tech = [f for f in done if 'Découpage thématique indisponible' in (((pieces.get(f) or {}).get('import') or {}).get('warning') or '')]
        return files, done, errors, tech

    def short(self, name):
        """Nom de pièce sans le préfixe commun du banc (« koblenz- », « mancha- »)."""
        return name.replace(self.config['bench'] + '-', '')

    def court(self, files):
        prefix = self.config['file_template'].split('{')[0]
        return ', '.join(f.replace(prefix, '').replace('.pdf', '') for f in files)

    @property
    def unite(self):
        return 'rapports' if self.config['bench'] == 'koblenz' else 'pièces'

    def rel(self, path):
        try:
            return str(Path(path).resolve().relative_to(ROOT))
        except ValueError:
            return str(path)

    # --- Sections ------------------------------------------------------------------------------

    def counts(self, results=None):
        recs = (results or self.results)['enregistrements']
        return dict(total=len(recs), executes=sum(1 for r in recs if r.get('execute')),
                    **{v: sum(1 for r in recs if r['verdict'] == v) for v in ('reussi', 'partiel', 'echec', 'non_teste')})

    def synthese(self):
        r, c = self.results, self.counts()
        env = (r['environnement'] or {}).get('dernier') or {}
        complete = c['executes'] == c['total'] and not r['jugements']['en_attente']
        files, done, errors, tech = self.pieces_etat()
        partiels = getattr(self, 'partiels', [])
        self.add('SILLAGE / BANC FONCTIONNEL', 'Badge')
        self.add(f'Banc « {r["bench"]} » : quelles fonctionnalités marchent ?', 'Title')
        self.add(f'Dossier {r["dossier_banc"]["titre"]} · résultats agrégés le {paris(r["genere_le"])} (heure de Paris) · '
                 f'commit {str(env.get("commit") or "—")[:7]}' + (f' · passe {self.passe}' if self.passe else ''), 'Small')
        en_erreur = f'{len(errors)} en erreur ({self.unite} {self.court(errors)})' if errors else 'aucune en erreur'
        origine = (f'{len(files)} rapports d’audience en anglais tirés d’un document de {self.manifest["source"]["pages"]} pages ; '
                   if self.config['bench'] == 'koblenz' else
                   f'{len(files)} {self.config.get("description", "pièces")}, tirées d’un ensemble de '
                   f'{self.manifest["source"].get("files", 1)} PDF et {self.manifest["source"]["pages"]} pages ; ')
        intro = (origine +
                 f'{len(done)} indexés sur {len(files)} ({len(done) - len(tech)} avec découpage thématique'
                 + (f' dont {len(partiels)} partiel ({self.unite} {self.court(partiels)})' if partiels else '')
                 + f', {len(tech)} en extraits techniques), '
                 f'{en_erreur}. {c["executes"]} tests exécutés sur {c["total"]}.')
        if self.avant:
            intro = (f'<b>Passe « {self.passe} », rejouée après correctifs</b> et comparée à la passe d’origine '
                     f'(section « Avant / après »). ') + intro
        if not complete:
            intro += (f' <b>Rapport intermédiaire</b> : {len(r["jugements"]["en_attente"])} jugement(s) de lecture en attente.')
        self.add(intro, 'Body', raw=True)
        tiles = [(c['total'], 'tests définis'), (c['executes'], 'exécutés'), (c['reussi'], 'réussis'),
                 (c['partiel'], 'partiels'), (c['echec'], 'échecs'), (c['non_teste'], 'non testés')]
        if self.avant:
            before = self.counts(self.avant)
            tiles = [(v, f'{label} (avant : {before[key]})')
                     for (v, label), key in zip(tiles, ('total', 'executes', 'reussi', 'partiel', 'echec', 'non_teste'))]
        t = Table([[self.p(str(v), 'Metric') for v, _ in tiles], [self.p(l, 'MetricLabel') for _, l in tiles]],
                  colWidths=[self.width / len(tiles)] * len(tiles))
        t.setStyle(TableStyle([('BACKGROUND', (0, 0), (-1, -1), PALE), ('TOPPADDING', (0, 0), (-1, 0), 6),
                               ('BOTTOMPADDING', (0, 1), (-1, 1), 7)]))
        self.story += [Spacer(1, 2), t, Spacer(1, 6)]
        self.add('Verdict par fonctionnalité', 'H2')
        resumes = self.defauts_data.get('synthese_blocs') or {}
        rows = [['Fonctionnalité', 'Verdict', 'Tests', 'Mesures', 'Cause ou réserve']]
        if self.avant:
            rows[0][1:2] = ['Avant', 'Après']
        for bloc, f in r['fonctionnalites'].items():
            b = r['blocs'][bloc]
            motif = resumes.get(bloc) or ' ; '.join(self.compact(x) for x in f['raisons'] + f['reserves'])[:300]
            mesures = '<br/>'.join(f'{escape(m["mesure"])} ' + (
                f'<font color="{VERDICT_COLORS["echec"] if m["atteint"] is False else VERDICT_COLORS["reussi"]}">'
                f'<b>{self.valeur(m["valeur"], m["mesure"])}</b></font>' if m['atteint'] is not None else self.valeur(m['valeur'], m['mesure']))
                for m in f['seuils'] if m['repere'] != 'information')
            rows.append([f'{bloc} · {f["fonctionnalite"]}', self.verdict(f['verdict']),
                         f'{b["executes"]}/{b["tests"]} · {b["reussi"]} R, {b["partiel"]} P, {b["echec"]} É',
                         self.p(mesures or '—', 'Cell', raw=True), motif])
            if self.avant:
                rows[-1].insert(1, self.verdict((self.avant['fonctionnalites'].get(bloc) or {}).get('verdict'), 'Cell'))
        self.table(rows, [72, 58, 58, 60, 112, self.width - 360] if self.avant else [78, 64, 62, 118, self.width - 322],
                   cells='CellS')
        self.add('Avec réserves : contrat secondaire en échec ou seuil manqué (en rouge ; en vert, atteint). Non fonctionnelle : contrat '
                 'cœur en échec. Tests : exécutés/définis, R réussis, P partiels, É échecs. Règles et seuils : section 01.', 'Small')
        defauts = self.defauts_data.get('defauts') or []
        if defauts:
            self.add('Défauts principaux (effets, preuves et défauts mineurs : section 06)', 'H2')
            lines = [f'<b>{d["id"]}</b> {escape(d["titre"])} <font color="#536876">({d["gravite"]}'
                     + (f' ; {escape(d["etat"])}' if d.get('etat') else '') + ')</font>'
                     for d in defauts if d['gravite'] in ('majeure', 'modérée')]
            self.add('<br/>'.join(lines), 'Body', raw=True)
        self.story.append(PageBreak())

    def aptitude(self):
        """Avis d'aptitude rédigé à la main (defauts.json, clé « aptitude ») : ce qu'un enquêteur peut confier à l'outil."""
        a = self.defauts_data.get('aptitude')
        if not a:
            return
        self.add('Aptitude à l’usage par un enquêteur', 'H1')
        self.add(f'<b>{escape(a["avis"])}</b>', 'Body', raw=True)
        for text in a.get('resume') or []:
            self.add(text, 'Body')
        if a.get('usages'):
            self.add('Usage par usage', 'H2')
            rows = [['Usage', 'Avis', 'Ce que montrent les mesures', 'Précaution pour l’enquêteur']]
            colors = {'utilisable': VERDICT_COLORS['reussi'], 'utilisable avec vérification': VERDICT_COLORS['partiel'],
                      'à ne pas utiliser seul': VERDICT_COLORS['echec']}
            for u in a['usages']:
                rows.append([u['usage'], self.p(f'<font color="{colors.get(u["avis"], "#536876")}"><b>{escape(u["avis"])}</b></font>', 'CellS', raw=True),
                             u['mesures'], u['precaution']])
            self.table(rows, [88, 70, (self.width - 158) / 2, (self.width - 158) / 2], cells='CellS')
        for title, key in (('Conditions d’emploi', 'conditions'), ('Ce que ce banc ne permet pas d’affirmer', 'reserves')):
            if a.get(key):
                self.add(title, 'H2')
                for text in a[key]:
                    self.add('• ' + text, 'Body')
        self.story.append(PageBreak())

    @staticmethod
    def tronque(text, limit):
        """Texte coupé au dernier mot avant la limite, avec des points de suspension."""
        return text if len(text) <= limit else text[:limit].rsplit(' ', 1)[0] + ' […]'

    @staticmethod
    def moyennes(rows):
        """Hit@1, rappel@5 et couverture@5 moyens d'une liste de métriques par question."""
        n = len(rows)
        if not n:
            return None
        return dict(n=n, hit1=sum(bool(m['hit1']) for m in rows) / n, rappel5=sum(m['rappel5'] for m in rows) / n,
                    couverture5=sum(bool(m['couverture5']) for m in rows) / n)

    def inedit_section(self):
        x = self.inedit
        if not x:
            return
        pct = lambda v: '—' if v is None else f'{v * 100:.0f} %'
        self.add('Jeu inédit : questions jamais vues par l’outil', 'H1')
        for text in self.changements.get('inedit') or []:
            self.add(text, 'Body')
        rec, ref = x['results']['recherche'], self.results['recherche']
        self.add('Recherche', 'H2')
        rows = [['Jeu', 'Mode', 'n', 'Hit@1', 'Rappel@5', 'Couverture@5']]
        for label, source in (('Référence', ref), ('Inédit', rec)):
            for mode, key in (('Sens, analyse complète', 'analyse'), ('Sens, recherche rapide', 'rapide')):
                m = source[key]['mesurables']
                rows.append([label, mode, m['n'], pct(m['hit1']), pct(m['rappel5']), pct(m['couverture5'])])
        combine = self.moyennes([r['metriques'] for r in x['modes'].get('combine') or [] if r.get('metriques')])
        if combine:
            rows.append(['Inédit', 'Sens + mot exact, analyse complète', combine['n'], pct(combine['hit1']), pct(combine['rappel5']), pct(combine['couverture5'])])
        self.table(rows, [70, 190, 30, 60, 70, 80])
        sr = rec['analyse'].get('sans_reponse') or {}
        sans = [r for r in x['modes'].get('combine') or [] if 'directs' in r]
        self.add(f'Questions sans réponse du jeu inédit : {sr.get("sans_direct")} sur {sr.get("executees")} sans passage « direct » en mode Sens'
                 + (f' ; {sum(r["directs"] == 0 for r in sans)} sur {len(sans)} en mode Sens + mot exact.' if sans else '.'), 'Small')
        self.add('Analyse documentaire', 'H2')
        rows = [['Tâche', 'Pièce', 'Attendus retrouvés', 'Parmi les directs', 'Constats directs', 'Justes (lecture)', 'Durée']]
        for t in x['analyses']:
            e = x['records'].get(f'ANA-{t["id"]}') or {}
            m, j = e.get('metriques') or {}, e.get('jugement') or {}
            rows.append([t['id'], self.short(t['file']), f'{m.get("constats_retrouves")} / {m.get("constats_attendus")}',
                         m.get('attendus_parmi_les_directs'), m.get('constats_directs'),
                         f'{j["constats_justes"]} / {j["constats_total"]}' if 'constats_justes' in j else '—', f'{m.get("duree_s") or 0:.0f} s'])
        self.table(rows, [45, 80, 80, 70, 70, 80, 50])
        quick = x['modes'].get('rapide') or []
        if quick:
            self.add('Analyse rapide (les sections les plus proches de la question seulement)', 'H2')
            rows = [['Tâche', 'Sections lues', 'Attendus retrouvés', 'Parmi les directs', 'Constats directs', 'Durée']]
            for r in quick:
                rows.append([r['tache'], f'{r["sections_lues"]} / {r["sections_total"]}', f'{r["retrouves"]} / {r["attendus"]}',
                             r['retrouves_parmi_directs'], r['directs'], f'{r["duree_s"]:.0f} s'])
            self.table(rows, [45, 80, 90, 80, 80, 50])
        self.add('Questions générales', 'H2')
        rows = [['Question', 'Note', 'Erreur critique', 'Lecture']]
        for q in x['general']:
            e = x['records'].get(f'GEN-Q-{q["id"]}') or {}
            j = e.get('jugement') or {}
            rows.append([f'{q["id"]} · {q["question"]}', f'{j["note"]} / 2' if 'note' in j else '—',
                         '—' if 'erreur_critique' not in j else 'oui' if j['erreur_critique'] else 'non', self.tronque(j.get('justification') or '—', 420)])
        self.table(rows, [150, 35, 50, self.width - 235], cells='CellS')
        exact = x['modes'].get('exact') or []
        if exact:
            self.add('Recherche par mot exact', 'H2')
            self.add('Total renvoyé par l’application, comparé à un comptage de contrôle sur le texte extrait des dix pièces (mot entier, '
                     'casse ignorée, espace ou tiret entre les éléments).', 'Small')
            rows = [['Terme', 'Application', 'Contrôle', 'Passages', 'Durée', 'Écarts par pièce (application, contrôle)']]
            for r in exact:
                gaps = ' ; '.join(f'{self.court([n])} : {a}, {b}' for n, (a, b) in r['ecarts'].items()) or 'aucun'
                rows.append([r['terme'], r['total_application'], r['total_controle'], r['passages'], f'{(r["duree_s"] or 0) * 1000:.0f} ms', gaps])
            self.table(rows, [90, 55, 50, 50, 45, self.width - 290], cells='CellS')
        self.story.append(PageBreak())

    def colore(self, seuil):
        """Valeur d'une mesure, en vert si le repère est atteint, en rouge sinon."""
        if not seuil:
            return self.p('—', 'Cell')
        text = self.valeur(seuil['valeur'], seuil['mesure'])
        if seuil.get('atteint') is None:
            return self.p(text, 'Cell')
        color = VERDICT_COLORS['reussi' if seuil['atteint'] else 'echec']
        return self.p(f'<font color="{color}"><b>{text}</b></font>', 'Cell', raw=True)

    def avant_apres(self):
        a, b, ch = self.avant, self.results, self.changements
        commit = lambda r: str((((r['environnement'] or {}).get('dernier') or {}).get('commit')) or '—')[:7]
        self.add('Avant / après', 'H1')
        self.add(f'Avant : passe d’origine, agrégée le {paris(a["genere_le"])}, commit {commit(a)}. Après : passe « {self.passe} », '
                 f'agrégée le {paris(b["genere_le"])}, commit {commit(b)}. Même référence figée, mêmes tests, mêmes seuils ; '
                 'les écarts de conditions sont listés ci-dessous.', 'Small')
        for text in ch.get('conditions') or []:
            self.add('• ' + text, 'Body')
        if ch.get('changements'):
            self.add('Ce qui a changé dans l’application', 'H2')
            self.table([['Changement', 'Commit', 'Effet attendu']]
                       + [[c['titre'], c.get('commit'), c['effet']] for c in ch['changements']], [150, 50, self.width - 200])
        self.add('Tests', 'H2')
        keys = ('total', 'executes', 'reussi', 'partiel', 'echec', 'non_teste')
        self.table([['Passe', 'Définis', 'Exécutés', 'Réussis', 'Partiels', 'Échecs', 'Non testés']]
                   + [[label] + [self.counts(r)[k] for k in keys] for label, r in (('Avant', a), ('Après', b))],
                   [70, 60, 60, 60, 60, 60, 60])
        self.add('Verdict et mesures par fonctionnalité', 'H2')
        rows = [['Fonctionnalité', 'Verdict avant', 'Verdict après', 'Mesure', 'Avant', 'Après', 'Repère']]
        for bloc, f in b['fonctionnalites'].items():
            fa = a['fonctionnalites'].get(bloc) or {}
            old = {s['mesure']: s for s in fa.get('seuils') or []}
            seuils = [s for s in f['seuils'] if s['repere'] != 'information'] or [None]
            for i, s in enumerate(seuils):
                head = [f'{bloc} · {f["fonctionnalite"]}', self.verdict(fa.get('verdict'), 'Cell'), self.verdict(f['verdict'])] \
                    if i == 0 else ['', '', '']
                rows.append(head + ([s['mesure'], self.colore(old.get(s['mesure'])), self.colore(s), s['repere']] if s
                                    else ['—', '—', '—', '—']))
        self.table(rows, [88, 62, 62, 120, 50, 50, self.width - 432], cells='CellS')
        for text in ch.get('lecture_des_mesures') or []:
            self.add(text, 'Small')
        self.add('Recherche sur les questions de référence', 'H2')
        rows = [['Passe', 'Jeu', 'n', 'Hit@1', 'Rappel@5', 'Couverture@5']]
        fleche = lambda x, y, f=pct: f'{f(x)} → {f(y)}'
        for label, name in (('analyse', 'Analyse complète'), ('rapide', 'Recherche rapide')):
            for key, jeu in (('mesurables', 'questions mesurables'), ('toutes_questions', 'toutes questions')):
                x, y = a['recherche'][label][key], b['recherche'][label][key]
                rows.append([name, jeu, fleche(x['n'], y['n'], str), fleche(x['hit1'], y['hit1']),
                             fleche(x['rappel5'], y['rappel5']), fleche(x['couverture5'], y['couverture5'])])
        self.table(rows, [95, 110, 60, 80, 80, 80])
        self.add('« Toutes questions » compte comme échec une question dont la pièce n’était pas importée : c’est le jeu '
                 'comparable d’une passe à l’autre quand le nombre de pièces indexées a changé.', 'Small')
        rang = {'echec': 0, 'non_teste': 1, 'partiel': 2, 'reussi': 3}
        old = {e['id']: e for e in a['enregistrements']}
        # Un test non rejoué dans la passe n'a pas changé de verdict : il n'a pas de verdict.
        rejoues = [e for e in b['enregistrements'] if e.get('execute') and (old.get(e['id']) or {}).get('execute')]
        changed = [(e, old[e['id']]) for e in rejoues if e['verdict'] != old[e['id']]['verdict']]
        self.story.append(CondPageBreak(120))
        self.add(f'Tests dont le verdict a changé ({len(changed)} sur {len(rejoues)} rejoués)', 'H2')
        if changed:
            sens = lambda e, o: rang.get(e['verdict'], 1) - rang.get(o['verdict'], 1)
            changed.sort(key=lambda pair: (sens(*pair) > 0, pair[0]['id']))
            rows = [['Test', 'Avant', 'Après', 'Observé après']]
            for e, o in changed:
                obs = (e.get('observe') or '—').replace(' ; en attente de jugement', '')
                rows.append([e['id'], self.verdict(o['verdict'], 'Cell'), self.verdict(e['verdict']), obs[:420]])
            self.table(rows, [62, 55, 55, self.width - 172], cells='CellS')
            worse = sum(1 for pair in changed if sens(*pair) < 0)
            self.add(f'{len(changed) - worse} verdict(s) meilleur(s), {worse} moins bon(s) ; les moins bons sont listés en premier.', 'Small')
        else:
            self.add('Aucun verdict de test n’a changé.')
        suivis = [d for d in self.defauts_data.get('defauts') or [] if d.get('etat')]
        if suivis:
            self.story.append(CondPageBreak(120))
            self.add('Défauts : état après correctifs', 'H2')
            self.table([['Défaut', 'Gravité', 'État', 'Constat après']]
                       + [[f'{d["id"]} · {d["titre"]}', d['gravite'], d['etat'], d.get('apres') or '—'] for d in suivis],
                       [150, 45, 60, self.width - 255], cells='CellS')
        self.story.append(PageBreak())

    @staticmethod
    def valeur(v, mesure=''):
        if mesure.startswith('Moyenne') and isinstance(v, (int, float)):
            return f'{v:.2f}'.replace('.', ',') + ' / 2'
        if isinstance(v, float):
            return f'{v:.2%}'.replace('.', ',') if v < 0.1 else f'{v:.0%}' if v <= 1 else f'{v:.1f}'.replace('.', ',')
        return '—' if v is None else str(v)

    @staticmethod
    def compact(text):
        """Raccourcit les longues listes d'identifiants dans un motif."""
        def shorten(match):
            items = [x.strip() for x in match.group(2).split(',')]
            if len(items) <= 6:
                return match.group(0)
            return f'{match.group(1)}{", ".join(items[:3])}… ({len(items)} au total)'
        return re.sub(r'^([^:]+: )(.*)$', shorten, text)

    def methode(self):
        r = self.results
        self.add('01 / Méthode', 'H1')
        self.add('Le banc passe par l’application en marche : l’API locale, puis l’interface pilotée par Playwright. Chaque test '
                 'enregistre sa requête et la réponse complète de l’application (runs/&lt;id&gt;.json) ; un verdict sans preuve '
                 'n’est pas recevable. La référence (questions, réponses attendues, annotations) a été écrite en lisant le '
                 'document directement, puis figée par empreinte avant toute exécution ; run.py refuse de démarrer si une '
                 'empreinte a changé. Seuls des dossiers nommés « BENCH » sont modifiés.', raw=True)
        f = self.freeze
        self.add(f'Référence figée le {paris(f["frozen_at"])} par {f.get("validator")} ; auteur de la référence : '
                 f'{f.get("author") or "non consigné dans FREEZE.json"}.', 'Small')
        rows = [['Fichier', 'SHA-256']] + [[k, v] for k, v in f['sha256'].items()]
        self.table(rows, [110, self.width - 110])
        self.add('Mesures de recherche', 'H2')
        self.add('Un groupe de preuves est retrouvé si l’une de ses citations figure dans un des cinq extraits renvoyés, pour la '
                 'bonne pièce et une page comprise dans celles du passage ; la comparaison ignore la casse et tous les blancs, '
                 'y compris au milieu d’un mot. Hit@1 : le premier extrait porte une ancre. Rappel@5 : part des groupes retrouvés. '
                 'Couverture@5 : tous les groupes retrouvés. MRR@5 : inverse du rang de la première ancre. Chaque question est '
                 'posée deux fois : analyse complète (reformulation et reranking Qwen) puis recherche rapide (cosinus seul). '
                 'Une question dont toutes les preuves sont dans une pièce non importée est « non mesurable » : exclue des '
                 'moyennes principales, comptée comme échec dans les moyennes « toutes questions ». Les questions sans '
                 'réponse sont jugées à part : aucun passage ne doit être classé « direct ».')
        self.add('Seuils fixés avant exécution', 'H2')
        labels = {'hit1': 'Hit@1', 'rappel5': 'Rappel@5', 'couverture5': 'Couverture@5', 'sans_direct_min': 'Cas sans « direct » (minimum)',
                  'sans_direct_sur': 'sur', 'precision': 'Précision', 'rappel': 'Rappel', 'couverture_sections': 'Couverture des sections',
                  'moyenne': 'Moyenne de la grille', 'erreurs_critiques': 'Erreurs critiques', 'rappel_personnes': 'Rappel des personnes',
                  'erreurs_type': 'Erreurs de type (maximum)', 'cer': 'Taux d’erreur par caractère (maximum)'}
        rows = [['Bloc', 'Seuils']]
        for bloc, values in r['seuils'].items():
            rows.append([bloc, ' · '.join(f'{labels.get(k, k)} {pct(v) if isinstance(v, float) else v}' for k, v in values.items())])
        self.table(rows, [50, self.width - 50])
        self.add('Règles de verdict', 'H2')
        self.add('<b>Fonctionnelle</b> : tous les contrats cœur réussis et les seuils atteints. <b>Avec réserves</b> : contrats cœur '
                 'réussis, mais un contrat secondaire en échec, un contrat cœur partiel, un test définitivement non mené ou un seuil manqué ; '
                 'la réserve est nommée. <b>Non fonctionnelle</b> : un contrat cœur en échec. <b>Non testée</b> : tant qu’un contrat cœur, '
                 'un test ou un jugement manque. Un test qui n’a pas pu être mené est « non testé » avec sa raison, jamais supposé réussi.',
                 'Body', raw=True)
        self.add('Jugements de lecture', 'H2')
        j = r['jugements']
        judges = sorted({(e.get('jugement') or {}).get('juge') for e in r['enregistrements'] if e.get('jugement')} - {None})
        self.add(f'Grille : 2 = tout ce qui est affirmé est soutenu et l’essentiel est présent ; 1 = partiel sans fait inventé ; 0 = '
                 f'information essentielle absente, contradiction masquée ou affirmation injustifiée. Les notes sont lues dans '
                 f'{j["fichier"]}, jamais dans le code. Jugements appliqués : {len(j["appliques"])} '
                 f'({", ".join(judges) or "aucun juge consigné"}) ; en attente : {len(j["en_attente"])}.')
        files = sorted(p.name for p in self.verif.glob('*.json')) if self.verif.exists() else []
        if files:
            self.story.append(CondPageBreak(110))
            self.add('Vérifications par lecture', 'H2')
            self.add('Les écarts des mesures automatiques (échecs de recherche, mentions et noms non appariés, erreurs OCR, constats '
                     'd’analyse) ont été relus dans les pièces. Les mesures automatiques restent affichées ; la valeur après lecture '
                     'figure à côté, avec la liste des cas reclassés. Fichiers : ' + ', '.join(files) + f' ({self.rel(self.verif)}).')
        self.story.append(PageBreak())

    def environnement(self):
        r = self.results
        env = r['environnement'] or {}
        first, last = env.get('premier') or {}, env.get('dernier') or {}
        self.add('02 / Environnement gelé', 'H1')
        gel = self.out / 'gel'
        unit = (gel / 'unittest.log').read_text(encoding='utf-8') if (gel / 'unittest.log').exists() else ''
        ran = re.findall(r'^Ran \d+ tests? in [\d.]+s', unit, re.M)
        status = re.findall(r'^(OK.*|FAILED.*)$', unit, re.M)
        i18n = (gel / 'i18n.log').read_text(encoding='utf-8').strip().splitlines() if (gel / 'i18n.log').exists() else []
        run0 = (self.ingestion.get('runs') or [{}])[0]
        rows = [['Élément', 'Valeur'],
                ['Commit (premier relevé du banc)', first.get('commit')],
                ['Commit (dernier relevé)', last.get('commit')],
                ['Arbre de travail (dernier relevé)', '; '.join(last.get('arbre') or []) or 'propre'],
                ['Profil d’index (gel, ingestion.json)', json.dumps(run0.get('health'), ensure_ascii=False)],
                ['Services au gel', json.dumps(run0.get('services'), ensure_ascii=False)],
                ['Services (dernier relevé)', json.dumps(last.get('services'), ensure_ascii=False)],
                ['pypdf / Python', f'{last.get("pypdf")} / {last.get("python")}'],
                ['Tests unitaires (gel/unittest.log)', ' '.join(ran[-1:] + status[-1:]) or '—'],
                ['Contrôle i18n (gel/i18n.log)', ' '.join(i18n) or '—'],
                ['Relevés d’environnement par run.py', f'{env.get("releves")} (du {paris(first.get("releve_le"))} au {paris(last.get("releve_le"))})']]
        self.table(rows, [150, self.width - 150])
        backup = self.out / 'backup'
        if backup.exists():
            self.add('Sauvegardes avant le premier import (backup/)', 'H2')
            rows = [['Fichier', 'Taille', 'Date']]
            for f in sorted(backup.iterdir()):
                st = f.stat()
                rows.append([f.name, f'{st.st_size / 1024:.0f} Kio', datetime.fromtimestamp(st.st_mtime, PARIS).strftime('%d/%m/%Y %H:%M')])
            self.table(rows, [180, 80, 120])
        self.add('Dossiers créés par le banc', 'H2')
        rows = [['Rôle', 'Dossier', 'Titre', 'Créé le']]
        rows.append(['banc', r['dossier_banc']['dossier_id'], r['dossier_banc']['titre'],
                     paris((self.ingestion.get('dossier') or {}).get('created_at'))])
        for key, d in (r.get('dossiers_jetables') or {}).items():
            rows.append([key, d['dossier_id'], d['title'], paris(d.get('created_at'))])
        for d in r.get('dossiers_supprimes') or []:
            rows.append(['supprimé par GES-07', d['dossier_id'], '—', paris(d.get('at'))])
        self.table(rows, [80, 170, 150, self.width - 400])
        self.story.append(PageBreak())

    def corpus(self):
        m = self.manifest
        src = m['source']
        self.add('03 / Corpus', 'H1')
        self.add(f'Source : {src["path"]} — {src["pages"]} pages, {src["characters"]:,} caractères extraits ({m["extraction"]}), '
                 f'SHA-256 {src["sha256"]}. {m.get("parts_found") or src.get("files")} parties.'.replace(',', ' '))
        self.add(f'Règle de sélection : {m["selection_rule"]}')
        rows = [['Pièce', 'Partie', 'Pages source', 'Pages', 'Caractères', 'Rôle']]
        for d in m['documents']:
            pages = d['pages'] if 'pages_without_text' not in d else f'{d["pages"]} ({d["pages_without_text"]} sans texte)'
            rows.append([d['file'], d['part'], f'{d["source_first_page"]}–{d["source_last_page"]}', pages,
                         f'{d["characters"]:,}'.replace(',', ' '), d['role']])
        t = m['totals']
        rows.append(['Total', '', '', t['pages'], f'{t["characters"]:,}'.replace(',', ' '), f'{t["documents"]} pièces'])
        self.table(rows, [140, 50, 80, 50, 80, self.width - 400])
        aux = m.get('auxiliaries') or {}
        tf, sf = aux.get('text_fixture') or {}, aux.get('scan_fixture') or {}
        self.add('Pièces auxiliaires (hors sélection)', 'H2')
        self.table([['Pièce', 'Origine', 'Usage'],
                    [tf.get('file'), f'partie {tf.get("part")}, pages source {tf.get("source_first_page")}–{tf.get("source_last_page")}, '
                                     f'{tf.get("characters")} caractères', 'import texte, analyse par dépôt'],
                    [sf.get('file'), (f'partie {sf.get("part")}, ' if sf.get('part') else '') + f'pages source {sf.get("source_pages")} rastérisées à {sf.get("dpi")} DPI ; vérité terrain : {sf.get("reference")}',
                     'OCR Inkling'],
                    ['source entière', f'{src["pages"]} pages',
                     'refus d’import attendu' if self.config.get('source') else 'sans objet : PDF séparés']], [120, 260, self.width - 380])
        s = self.freeze.get('summary') or {}
        q = s.get('questions') or {}
        self.add('Référence', 'H2')
        rows = [['Jeu', 'Contenu']]
        rows.append(['questions.json', f'{q.get("cases")} cas ; par catégorie : ' + ', '.join(f'{k} {v}' for k, v in (q.get('by_category') or {}).items())])
        a = s.get('analyses') or {}
        rows.append(['analyses.json', f'{a.get("tasks")} tâches ; modes : ' + ', '.join(f'{k} {v}' for k, v in (a.get('by_mode') or {}).items())
                     + f' ; abstentions {a.get("abstentions")}'])
        rows.append(['general.json', f'{(s.get("general") or {}).get("questions")} questions larges'])
        c = s.get('chronologie') or {}
        rows.append(['chronologie.json', 'mentions : ' + ', '.join(f'{k} {v}' for k, v in (c.get('mentions') or {}).items())
                     + f' ; repères relatifs exclus {c.get("excluded_relative")}'])
        n = (s.get('noms') or {}).get('names') or {}
        rows.append(['noms.json', ' ; '.join(f'{k} : ' + ', '.join(f'{t} {v}' for t, v in d.items()) for k, d in n.items())])
        self.table(rows, [90, self.width - 90])
        self.story.append(PageBreak())

    def ingestion_section(self):
        data = self.ingestion
        self.add('04 / Ingestion chronométrée', 'H1')
        if self.passe:
            self.ingestion_passe()
        self.add('Durées mesurées par ingest.py (sondage toutes les 10 s) ; synthèse, chronologie et relevé des noms sont chronométrés '
                 'sur les horodatages du serveur. Une pièce en erreur n’a pas de durée de traitement exploitable.', 'Small')
        files, done, errors, tech = self.pieces_etat()
        if not self.passe and self.config['bench'] == 'koblenz':
            self.add(f'<b>{len(done)} pièces indexées sur {len(files)}</b>, dont {len(done) - len(tech)} avec découpage thématique '
                     f'(rapports {self.court([f for f in done if f not in tech])}) et {len(tech)} en extraits techniques (rapports {self.court(tech)}). '
                     f'{len(errors)} pièces en erreur (rapports {self.court(errors)}) : ce sont les pièces qui contiennent un guillemet droit '
                     '(défaut D1, section 06).', 'Body', raw=True)
        rows = [['Pièce', 'Statut', 'Passages', 'Import', 'Découp.', 'Embed.', 'Synthèse', 'Chrono.', 'Noms', 'Essais en erreur']]
        statuts = {'complete': 'indexée', 'error': 'erreur', 'imported': 'importée'}
        for name in [d['file'] for d in self.manifest['documents']]:
            e = data.get('pieces', {}).get(name, {})
            imp = e.get('import') or {}
            tm = (e.get('derived') or {}).get('timings') or {}
            rows.append([self.short(name), statuts.get(e.get('status'), e.get('status') or 'non traité'), imp.get('passage_count'), seconds(imp.get('processing_s')),
                         seconds(imp.get('segmentation_s')), seconds(imp.get('embeddings_s')),
                         seconds((tm.get('overview') or {}).get('duration_s')), seconds((tm.get('chronology') or {}).get('duration_s')),
                         seconds((tm.get('names') or {}).get('duration_s')), len(e.get('errors') or [])])
        self.table(rows, [78, 50, 42, 42, 48, 50, 44, 50, 40, self.width - 444])
        totals = (data.get('throughput') or {}).get('totals') or {}
        if totals:
            self.add('Débits cumulés (pièces terminées)', 'H2')
            rows = [['Étape', 'Pièces', 'Caractères', 'Durée', 'Caractères/s']]
            total_chars = self.manifest['source']['characters']
            labels = {'import': 'import (total)', 'segmentation': 'découpage', 'embeddings': 'embeddings', 'overview': 'synthèse',
                      'chronology': 'chronologie', 'names': 'relevé des noms'}
            rows = [['Étape', 'Pièces', 'Caractères', 'Durée', 'Caractères/s', 'Extrapolé au document entier']]
            serial = 0.0
            for step, t in totals.items():
                ext = total_chars / t['characters_per_s'] if t.get('characters_per_s') else None
                if step in ('import', 'overview', 'chronology', 'names') and ext:
                    serial += ext
                rows.append([labels.get(step, step), t['pieces'], f'{t["characters"]:,}'.replace(',', ' '), seconds(t['seconds']),
                             num(t['characters_per_s'], 1), '—' if ext is None else f'{ext / 3600:.1f} h'])
            self.table(rows, [90, 45, 70, 70, 70, 120])
            runs = [r for r in self.ingestion.get('runs') or [] if r.get('finished_at') and '--pilot' not in (r.get('arguments') or [])]
            wall = ''
            if runs:
                last = runs[-1]
                dur = (datetime.fromisoformat(last['finished_at']) - datetime.fromisoformat(last['started_at'])).total_seconds()
                wall = (f' Pour mémoire, l’ingestion complète du banc a duré {dur / 3600:.1f} h de bout en bout '
                        f'(du {paris(last["started_at"])} au {paris(last["finished_at"])}), pour {sum((d["characters"] for d in self.manifest["documents"]))} '
                        'caractères dont ceux des pièces en erreur.').replace(',', ' ')
            self.add(f'Extrapolation linéaire au document source ({total_chars:,} caractères) à partir du débit mesuré sur les pièces '.replace(',', ' ')
                     + f'terminées : environ {serial / 3600:.0f} h si import, synthèse, chronologie et noms s’enchaînent, moins si les '
                     'deux files (imports, préparations dérivées) travaillent en parallèle. Hypothèses : débit constant, aucune pièce en '
                     'erreur' + (' ; le document entier dépasse de toute façon la limite de 1 000 pages et doit être découpé.'
                                 if self.config.get('source') else '.') + wall, 'Small')
        rows = [['Passage de ingest.py', 'Début', 'Fin', 'Code', 'Arguments']]
        for i, run in enumerate(data.get('runs') or [], 1):
            rows.append([i, paris(run.get('started_at')), paris(run.get('finished_at')) if run.get('finished_at') else 'en cours',
                         run.get('exit_code'), ' '.join(run.get('arguments') or [])])
        self.add('Exécutions', 'H2')
        self.table(rows, [80, 85, 85, 35, self.width - 285])
        warnings = [e for e in data.get('pieces', {}).values() if (e.get('import') or {}).get('warning') or (e.get('import') or {}).get('error')]
        if warnings or data.get('anomalies'):
            self.add('Erreurs et avertissements d’import', 'H2')
            rows = [['Pièce', 'Erreur ou avertissement']]
            for name, e in data.get('pieces', {}).items():
                imp = e.get('import') or {}
                if imp.get('warning') or imp.get('error'):
                    rows.append([name, imp.get('error') or imp.get('warning')])
                for err in e.get('errors') or []:
                    rows.append([name, f'{paris(err.get("at"))} — {err.get("step")} : {((err.get("response") or {}).get("error")) or err.get("failed") or err.get("http")}'])
            for a in data.get('anomalies') or []:
                if a.get('coverage'):
                    c = a['coverage']
                    text = (f'{paris(a.get("at"))} — {a.get("step")} : couverture partielle, {c.get("units")} unités du dossier, '
                            f'{c.get("errors")} en erreur, {c.get("rejected")} mentions rejetées')
                else:
                    text = (f'{paris(a.get("at"))} — anomalie {a.get("kind")} '
                            f'{(a.get("message") or ((a.get("response") or {}).get("warning")) or "")}')
                rows.append([a.get('piece') or a.get('label') or '—', text])
            self.table(rows, [130, self.width - 130])
        self.story.append(PageBreak())

    def ingestion_passe(self):
        """État des pièces avant et après, d'après le test IMP-02 de chaque passe (GET documents)."""
        etats = []
        for runs in (self.out / 'runs', self.runs):
            record = self.lire(runs / 'IMP-02.json') or {}
            etats.append({r['piece']: r for r in (record.get('reponse') or {}).get('pieces') or []})
        statuts = {'done': 'indexée', 'error': 'erreur'}
        rows = [['Pièce', 'Avant', 'Passages', 'Après', 'Passages', 'Avertissement après']]
        for name in [d['file'] for d in self.manifest['documents']]:
            x, y = etats[0].get(name) or {}, etats[1].get(name) or {}
            rows.append([self.short(name), statuts.get(x.get('statut'), x.get('statut')), x.get('passages'),
                         statuts.get(y.get('statut'), y.get('statut')), y.get('passages'), y.get('avertissement') or 'aucun'])
        self.add('État des pièces, avant et après', 'H2')
        self.table(rows, [78, 48, 48, 48, 48, self.width - 270])
        for text in self.changements.get('ingestion') or []:
            self.add(text, 'Body')
        self.add('Chronométrage de la passe d’origine', 'H2')
        self.add('L’ingestion complète n’a pas été rechronométrée : les durées et débits ci-dessous sont ceux de la passe '
                 'd’origine, avec ses pièces en erreur.', 'Small')

    def recherche_metrics(self):
        rec = self.results['recherche']
        rows = [['Passe', 'Jeu', 'n', 'Hit@1', 'Rappel@5', 'Couverture@5', 'MRR@5']]
        for label, name in (('analyse', 'Analyse complète'), ('rapide', 'Recherche rapide')):
            for key, jeu in (('mesurables', 'questions mesurables'), ('toutes_questions', 'toutes questions'), ('critiques', 'questions critiques')):
                m = rec[label][key]
                rows.append([name, jeu, m['n'], pct(m['hit1']), pct(m['rappel5']), pct(m['couverture5']), num(m['mrr5'])])
        self.table(rows, [95, 110, 30, 55, 60, 70, 55])
        cats = sorted(set(rec['analyse']['par_categorie']) | set(rec['rapide']['par_categorie']))
        if cats:
            rows = [['Catégorie', 'n', 'Analyse : Hit@1 / Rappel / Couv.', 'Rapide : Hit@1 / Rappel / Couv.']]
            for c in cats:
                a, f = rec['analyse']['par_categorie'].get(c, {}), rec['rapide']['par_categorie'].get(c, {})
                rows.append([c, a.get('n'), f'{pct(a.get("hit1"))} / {pct(a.get("rappel5"))} / {pct(a.get("couverture5"))}',
                             f'{pct(f.get("hit1"))} / {pct(f.get("rappel5"))} / {pct(f.get("couverture5"))}'])
            self.table(rows, [130, 30, 170, 170])
        sr = rec['analyse'].get('sans_reponse') or {}
        self.add(f'Questions sans réponse : {sr.get("sans_direct")} sur {sr.get("executees")} exécutées ({sr.get("total")} prévues) sans passage '
                 f'« direct ». Non mesurables (pièce non importée) : {", ".join(rec.get("non_mesurables") or []) or "aucune"}.', 'Small')

    def resultats(self):
        self.add('05 / Résultats par bloc', 'H1')
        for bloc, f in self.results['fonctionnalites'].items():
            self.story.append(CondPageBreak(160))
            entries = [e for e in self.results['enregistrements'] if e['bloc'] == bloc]
            self.story.append(self.p(f'{bloc} · {escape(f["fonctionnalite"])} — <font color="{VERDICT_COLORS[f["verdict"]]}">'
                                     f'{VERDICT_LABELS[f["verdict"]]}</font>' + (' (provisoire)' if f.get('provisoire') else ''), 'H2', raw=True))
            if f['seuils']:
                rows = [['Mesure', 'Valeur', 'Repère', 'Atteint']]
                for s in f['seuils']:
                    rows.append([s['mesure'], self.valeur(s['valeur'], s['mesure']), s['repere'],
                                 '—' if s['atteint'] is None else 'oui' if s['atteint'] else 'non'])
                self.table(rows, [170, 80, 90, 60])
            if bloc == 'REC':
                self.recherche_metrics()
            questions = [e for e in entries if e['id'].startswith('REC-Q-')]
            others = [e for e in entries if not e['id'].startswith('REC-Q-')]
            rows = [['Test', 'Question ou action', 'Attendu', 'Observé', 'Verdict']]
            for e in others:
                obs = e.get('observe') or '—'
                if e.get('jugement'):
                    obs = obs.replace(' ; en attente de jugement', '')
                    j = e['jugement']
                    note = f'note {j["note"]}/2' if 'note' in j else f'{j["constats_justes"]}/{j["constats_total"]} constats justes' \
                        if 'constats_justes' in j else 'mesures relues'
                    obs += f' — Lecture ({note}) : {j["justification"]}'
                label = e['description'] + (f' [{e["criticite"]}, {e["type"]}]')
                rows.append([e['id'], label, e['attendu'], obs + (' (provisoire)' if e.get('provisoire') else ''), self.verdict(e['verdict'])])
            if len(rows) > 1:
                self.table(rows, [52, 120, 120, self.width - 352, 60])
            self.extras(bloc)
            if questions:
                self.add('Questions de référence (deux passes, top 5)', 'H2')
                rows = [['Test', 'Cat.', 'Question', 'Analyse : rangs des groupes', 'Rapide', 'Verdict']]
                for e in questions:
                    m = e.get('metriques') or {}
                    passes = m.get('passes') or {}
                    def ranks(label):
                        p = passes.get(label) or {}
                        if 'metriques' in p:
                            return str(p['metriques']['rangs'])
                        if 'directs' in p:
                            return f'{p["directs"]} « direct »'
                        return '—'
                    qid = e['id'][6:]
                    case = next((c for c in self.questions if c['id'] == qid), {})
                    rows.append([qid, case.get('category'), self.p(case.get('question') or '—', 'Cell', max_width=self.width - 322), ranks('analyse'), ranks('rapide'), self.verdict(e['verdict'])])
                self.table(rows, [32, 62, self.width - 314, 90, 70, 60])
            shots = [(e['id'], p) for e in entries for p in e.get('preuve') or [] if p.endswith('.png')]
            if shots:
                heading = self.p('Captures de l’interface', 'H2')
                cells, row = [], []
                for test_id, path in shots:
                    full = ROOT / path
                    if not full.exists():
                        continue
                    from PIL import Image as PILImage
                    with PILImage.open(full) as im:
                        w, h = im.size
                    width = (self.width - 20) / 3
                    height = min(width * h / w, 300)
                    row.append([Image(str(full), width=height * w / h, height=height), self.p(f'{test_id} — {Path(path).name}', 'Small')])
                    if len(row) == 3:
                        cells.append(row)
                        row = []
                if row:
                    cells.append(row + [''] * (3 - len(row)))
                if cells:
                    t = Table(cells, colWidths=[(self.width) / 3] * 3, hAlign='LEFT')
                    t.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('BOTTOMPADDING', (0, 0), (-1, -1), 8)]))
                    self.story.append(KeepTogether([heading, t]))
        self.story.append(PageBreak())

    def extras(self, bloc):
        """Vérifications par lecture propres à un bloc (fichiers de runs/verifications/)."""
        v = self.verif
        if bloc == 'REC' and (d := self.lire(v / 'REC-ecarts.json')):
            self.add('Écarts relus : vrai raté ou artefact ?', 'H2')
            self.add(d['methode'], 'Small')
            rows = [['Question', 'Verdict', 'Diagnostic', 'Lecture']]
            for q in d['questions']:
                rows.append([q['id'], self.verdict(q['verdict']), q['diagnostic'], q['detail']])
            self.table(rows, [42, 50, 80, self.width - 172])
        if bloc == 'RER' and (d := self.lire(v / 'REC-ecarts.json')) and d.get('replis_rer02'):
            r = d['replis_rer02']
            self.add(f'<b>Replis du reranking</b> ({", ".join(r["questions"])}) : {escape(r["cause"])}', 'Small', raw=True)
        if bloc == 'ANA':
            rows = [['Tâche', 'Directs relus' if self.passe else 'Renvoyés', 'Attendus', 'Hors liste justes', 'Redondants', 'Hors question', 'Faux', 'Justes']]
            for path in sorted(v.glob('AN*-jugement.json')):
                t, d = path.name.split('-')[0], self.lire(path)
                # Les décomptes portent sur les constats directs quand le juge les a séparés.
                c = d.get('par_classe_directs') or d['par_classe']
                total = (self.records.get(f'ANA-{t}') or {}).get('jugement', {}) or {}
                justes = c.get('attendu', 0) + c.get('juste_hors_liste', 0) + c.get('redondant', 0)
                n = total.get('constats_total', d.get('total'))
                rows.append([t, n, c.get('attendu', 0), c.get('juste_hors_liste', 0),
                             c.get('redondant', 0), c.get('hors_question', 0), c.get('faux', 0),
                             f'{total.get("constats_justes", d.get("justes", justes))}/{n}'])
            if len(rows) > 1:
                self.add('Constats relus un par un', 'H2')
                self.table(rows, [50, 55, 55, 70, 60, 65, 40, 60])
                self.add('« Attendus » : constats qui couvrent un constat de la référence (un constat attendu peut être couvert par deux '
                         'constats complémentaires). AN02 : un constat remplacé en cours de flux (même identifiant) n’est compté qu’une fois.', 'Small')
        if bloc == 'GEN' and not self.passe:
            first = sorted((self.out / 'runs' / 'premiere-passe').glob('GEN-Q-*.json'))
            if first:
                rows = [['Question', 'Première passe (juste après les analyses)', 'Seconde passe (Qwen au repos)']]
                for path in first:
                    e1 = json.loads(path.read_text(encoding='utf-8'))
                    e2 = self.records.get(e1['id']) or {}
                    r1 = e1.get('reponse') or {}
                    rows.append([e1['id'], f'HTTP {r1.get("http")} en {num(r1.get("duree_s"), 2)} s : {(r1.get("corps") or {}).get("detail", "")}',
                                 f'{VERDICT_LABELS.get(e2.get("verdict"), "—")} (note {(e2.get("metriques") or {}).get("note", "—")}/2), '
                                 f'réponse en {num(e2.get("duree_s"), 3)} s'])
                self.add('Questions générales : deux passes', 'H2')
                self.table(rows, [62, 230, self.width - 292])
                self.add('La première passe est conservée dans runs/premiere-passe/ ; seule la seconde est notée (défaut D4, section 06).', 'Small')
        for name, label in (('CHR', 'CHR-01-lecture.json'), ('NOM', 'NOM-01-lecture.json')):
            if bloc == name and (d := self.lire(v / label)):
                items = d.get('reclassees') or [n for n in d.get('noms', []) if n['classe'] != 'faux_positif']
                self.add(f'Écarts relus : précision {pct(d["precision_automatique"])} automatique, {pct(d["precision_lecture"])} après lecture', 'H2')
                rows = [['Pièce', 'Élément', 'Reclassement', 'Justification']]
                for x in items:
                    rows.append([self.short(x['piece']), x.get('date_text') or x.get('nom'), x['classe'], x['justification']])
                self.table(rows, [70, 110, 80, self.width - 260])
                if name == 'CHR':
                    syn = d.get('synthese') or {}
                    self.add(f'Faux positifs maintenus : {syn.get("durees")} durées, {syn.get("heures")} heures sans date, '
                             f'{syn.get("vagues")} repères vagues ({label}).', 'Small')
                else:
                    self.add(f'Faux positifs maintenus : {d["faux"]} (adjectifs, désignations génériques, codes de témoins et fonctions '
                             f'exclus par la référence) ; liste complète dans {label}.', 'Small')
        if bloc == 'OCR' and (d := self.lire(v / 'OCR-01-lecture.json')):
            self.add(f'Écarts OCR relus : {pct(d["cer_brut"])} brut, {pct(d["cer_hors_entetes_et_artefacts"])} hors en-têtes en image et '
                     f'artefacts de la référence, {pct(d["cer_transcription_seule"])} pour les seules fautes de transcription', 'H2')
            for c in d['constats']:
                self.add('• ' + c, 'Small')

    def defauts(self):
        self.add('06 / Défauts constatés et preuves', 'H1')
        defauts = self.defauts_data.get('defauts') or []
        if defauts:
            self.add('Chaque défaut indique si sa cause est vérifiée (exécution, code ou lecture) ou seulement déduite.', 'Small')
            for d in defauts:
                block = [self.p(f'{d["id"]} · {escape(d["titre"])} <font color="#536876">— gravité {d["gravite"]} ; preuve : {escape(d["statut"])}</font>',
                                'Question', raw=True),
                         self.p('<b>Constat.</b> ' + self.arabe.markup(d['constat'], 9.2), 'Body', raw=True),
                         self.p('<b>Effet pour l’utilisateur.</b> ' + escape(d['effet']), 'Body', raw=True),
                         self.p('<b>Preuves.</b> ' + escape(' ; '.join(self.rel(ROOT / x) for x in d['preuves'])), 'Small', raw=True),
                         HRFlowable(width='100%', thickness=.4, color=RULE, spaceBefore=2, spaceAfter=6)]
                self.story.append(KeepTogether(block))
        self.add('Tests en échec ou partiels', 'H2')
        rows = [['Test', 'Défaut observé', 'Preuves']]
        for e in self.results['enregistrements']:
            if e['verdict'] in ('echec', 'partiel'):
                obs = (e.get('observe') or '').replace(' ; en attente de jugement', '')
                if e.get('jugement'):
                    obs += ' — Lecture : voir le bloc en section 05.'
                rows.append([self.p(f'<b>{e["id"]}</b><br/>{VERDICT_LABELS[e["verdict"]]}' + ('<br/>(provisoire)' if e.get('provisoire') else ''), 'Cell', raw=True),
                             f'{e["description"]} {obs}', self.p('<br/>'.join(escape(p) for p in (e.get('preuve') or [])[:4]), 'Mono', raw=True)])
        if len(rows) > 1:
            self.table(rows, [55, self.width - 215, 160])
        else:
            self.add('Aucun test en échec ou partiel à ce jour.')
        diag = self.out / 'diagnostic'
        if diag.exists():
            self.add('Diagnostics reproduits hors application (diagnostic/)', 'H2')
            for path in sorted(diag.glob('*.json')):
                d = json.loads(path.read_text(encoding='utf-8'))
                rows = [['Champ', 'Valeur']]
                if 'attempts' in d:
                    a = d['attempts'][0]
                    g = a.get('generation') or {}
                    rows += [['Fenêtre (caractères)', f'{d.get("window")} ({d.get("chars")} caractères)'],
                             ['Résultat', f'{d.get("status")} ; erreur {a.get("error")} : {a.get("detail")}'],
                             ['Génération', f'done_reason={g.get("done_reason")}, {g.get("output_tokens")} jetons générés pour '
                                            f'{g.get("input_tokens")} en entrée, {g.get("server_seconds", 0):.1f} s'],
                             ['Sortie brute', f'{a.get("raw_len")} caractères conservés (début et fin dans le fichier)']]
                else:
                    finding = (d.get('findings') or [{}])[0]
                    rows += [['Génération', f'done_reason={d.get("done_reason")}, {d.get("output_tokens")} jetons'],
                             ['Passage refusé', f'n° {finding.get("passage")} « {finding.get("title")} », {finding.get("len")} caractères'],
                             ['Écart d’ancrage', f'préfixe conforme sur {finding.get("prefix_ok")} caractères (blancs ignorés)'],
                             ['Modèle (sans blancs)', finding.get('model')], ['Source (sans blancs)', finding.get('source')]]
                self.story.append(CondPageBreak(140))
                self.add(self.rel(path), 'Badge')
                self.table(rows, [110, self.width - 110])
        self.story.append(PageBreak())

    def limites(self):
        r = self.results
        self.add('07 / Limites et réserves', 'H1')
        items = list(self.defauts_data.get('limites') or [])
        not_run = [e for e in r['enregistrements'] if not e.get('execute')]
        if not_run:
            items.append(f'{len(not_run)} test(s) non exécuté(s) : ' + ', '.join(e['id'] for e in not_run) + '.')
        prov = [e['id'] for e in r['enregistrements'] if e.get('provisoire')]
        if prov:
            items.append('Résultats provisoires : ' + ', '.join(prov) + '.')
        if r['jugements']['en_attente']:
            items.append('Jugements de lecture en attente : ' + ', '.join(r['jugements']['en_attente']) + '.')
        for item in items:
            self.add('• ' + item, 'Body')
        nt = [e for e in r['enregistrements'] if e.get('execute') and e['verdict'] == 'non_teste' and not e.get('provisoire')]
        if nt:
            self.add('Tests non testés et raison', 'H2')
            rows = [['Test', 'Raison']]
            nm = [e['id'] for e in nt if (e.get('metriques') or {}).get('mesurable') is False]
            for e in nt:
                if e['id'] not in nm:
                    rows.append([e['id'], (e.get('notes') or e.get('observe') or '').strip()])
            if nm:
                rows.append([f'{len(nm)} questions REC-Q', 'Non mesurables : toutes leurs preuves sont dans une pièce non importée ('
                             + ', '.join(x[6:] for x in nm) + ').'])
            self.table(rows, [80, self.width - 80])
        sample = self.defauts_data.get('echantillon_relecture') or []
        if sample:
            self.add('Échantillon désigné pour relecture humaine', 'H2')
            self.add('La référence et les notes viennent de modèles de la même famille que le juge : ces cas, choisis parmi les '
                     'jugements les plus discutables, sont à relire par une personne avant de citer les chiffres.', 'Small')
            self.table([['Test', 'À relire']] + [[x['id'], x['motif']] for x in sample], [80, self.width - 80])
        self.story.append(PageBreak())

    def annexe(self):
        self.add('Annexe / Toutes les questions posées et leurs résultats', 'H1')
        self.add('Réponses attendues rédigées en lisant les pièces, avant toute exécution. Les questions et citations restent dans leur '
                 'langue ; le texte arabe est rendu en image. Pour chaque question : ce qui était attendu, puis ce que l’outil a rendu.', 'Small')
        self.annexe_jeu('Jeu de référence', self.questions, self.analyses, self.general, self.records, self.runs)
        if self.inedit:
            x = self.inedit
            self.story.append(PageBreak())
            self.annexe_jeu('Jeu inédit', x['questions'], x['analyses'], x['general'], x['records'], x['runs'], x['modes'])

    def annexe_jeu(self, titre, questions, analyses, general, records, runs, modes=None):
        short = lambda name: self.short(name).replace('.pdf', '')
        combine = {r['cas']: r for r in (modes or {}).get('combine') or []}
        self.add(f'{titre} — recherche ({len(questions)} questions)', 'H2')
        for case in questions:
            rec = records.get(f'REC-Q-{case["id"]}') or {}
            pages = []
            for g in case['evidence_groups']:
                pages.append(' ou '.join(f'{self.short(a["file"])} p. {a["page"]}' for a in g['alternatives'])
                             + f' ({g["label"]})')
            block = [self.p(f'{case["id"]} · {case["category"]} · {case["language"]} · {case["status"]}'
                            + (' · CRITIQUE' if case['critical'] else ''), 'Badge')]
            block.append(self.p(case['question'], 'Question'))
            if case['language'] == 'ar':
                block.append(self.p('Question en arabe ; réponse attendue en français ci-dessous.', 'Small'))
            block.append(self.p('<b>Réponse attendue.</b> ' + self.arabe.markup(case['expected_answer_fr'], 9.2), 'Body', raw=True))
            block.append(self.p('<b>Pièges.</b> ' + self.arabe.markup(case['pitfalls_fr'], 8), 'Small', raw=True))
            if case.get('absence_note_fr'):
                block.append(self.p('<b>Absence.</b> ' + self.arabe.markup(case['absence_note_fr'], 8), 'Small', raw=True))
            if pages:
                block.append(self.p('<b>Preuves.</b> ' + escape(' ; '.join(pages)), 'Small', raw=True))
            block.append(self.p(f'<b>Résultat.</b> {escape(VERDICT_LABELS.get(rec.get("verdict"), "non exécuté"))} — '
                                f'{escape(rec.get("observe") or "non exécuté")}', 'Small', raw=True))
            hits = ((((rec.get('metriques') or {}).get('passes') or {}).get('analyse') or {}).get('resultats')) or []
            if hits:
                block.append(self.p('<b>Extraits renvoyés (analyse complète).</b> ' + escape(' ; '.join(
                    f'{h["rang"]}. {short(h.get("piece") or "?")} p. {h["pages"][0]}'
                    + (f'-{h["pages"][1]}' if h["pages"][1] and h["pages"][1] != h["pages"][0] else '')
                    + (f' ({h["relevance"]})' if h.get('relevance') else '') for h in hits)), 'Small', raw=True))
            c = combine.get(case['id'])
            if c and c.get('http') == 200:
                res = f'rangs {c["metriques"]["rangs"]}' if c.get('metriques') else f'{c.get("directs")} passage(s) « direct »'
                block.append(self.p(f'<b>Sens + mot exact.</b> {escape(res)}, en {c["duree_s"]:.0f} s', 'Small', raw=True))
            block.append(HRFlowable(width='100%', thickness=.4, color=RULE, spaceBefore=3, spaceAfter=8))
            self.story.append(KeepTogether(block))
        self.add(f'{titre} — analyse documentaire ({len(analyses)} questions)', 'H2')
        for task in analyses:
            rec = records.get(f'ANA-{task["id"]}') or {}
            m, j = rec.get('metriques') or {}, rec.get('jugement') or {}
            missing = set(m.get('manquants') or [])
            block = [self.p(f'{task["id"]} · {self.short(task["file"])} · {task["mode"]}', 'Badge'),
                     self.p(task['question'], 'Question')]
            if task['expected_findings']:
                lines = [('<font color="%s"><b>%s</b></font> %s' % (
                    VERDICT_COLORS['echec' if e['label_fr'] in missing else 'reussi'],
                    'manqué' if e['label_fr'] in missing else 'retrouvé', escape(e['label_fr']))) for e in task['expected_findings']]
                block.append(self.p('<b>Constats attendus.</b><br/>' + '<br/>'.join(lines), 'Small', raw=True) if rec
                             else self.p('<b>Constats attendus.</b> ' + escape(' ; '.join(e['label_fr'] for e in task['expected_findings'])), 'Small', raw=True))
            else:
                block.append(self.p('<b>Attendu.</b> Aucun constat : la pièce ne contient pas la réponse.', 'Small', raw=True))
            block.append(self.p(f'<b>Résultat.</b> {escape(VERDICT_LABELS.get(rec.get("verdict"), "non exécuté"))} — '
                                f'{escape((rec.get("observe") or "non exécuté").replace(" ; en attente de jugement", ""))}', 'Small', raw=True))
            if 'constats_justes' in j:
                block.append(self.p(f'<b>Lecture des constats directs.</b> {j["constats_justes"]} justes sur {j["constats_total"]}. '
                                    + escape(j.get('justification') or ''), 'Small', raw=True))
            block.append(HRFlowable(width='100%', thickness=.4, color=RULE, spaceBefore=3, spaceAfter=8))
            self.story.append(KeepTogether(block[:3]))
            self.story += block[3:]
        self.add(f'{titre} — questions générales sur le dossier ({len(general)} questions)', 'H2')
        for q in general:
            rec = records.get(f'GEN-Q-{q["id"]}') or {}
            j = rec.get('jugement') or {}
            full = self.lire(runs / f'GEN-Q-{q["id"]}.json') or {}
            body = (((full.get('reponse') or {}).get('reponse') or {}).get('corps')) or {}
            names = {k: v.get('name', '') for k, v in (body.get('sources') or {}).items()}
            block = [self.p(q['id'], 'Badge'), self.p(q['question'], 'Question')]
            points = (rec.get('metriques') or {}).get('points') or [dict(point=k['point_fr']) for k in q['key_points_fr']]
            block.append(self.p('<b>Points attendus.</b><br/>' + '<br/>'.join('• ' + escape(k['point']) for k in points), 'Small', raw=True))
            self.story.append(KeepTogether(block))
            claims = body.get('claims') or []
            if claims:
                self.add('<b>Réponse de l’outil.</b>', 'Small', raw=True)
                for claim in claims:
                    src = sorted({short(names.get(i, '?')) for i in claim.get('source_ids') or []})
                    self.story.append(self.p('• ' + self.arabe.markup(claim['text'], 8) + f' <font color="#536876">[{escape(", ".join(src) or "sans source")}]</font>',
                                             'Small', raw=True))
            if body.get('limits'):
                self.story.append(self.p('<b>Limites annoncées par l’outil.</b> ' + self.arabe.markup(body['limits'], 8), 'Small', raw=True))
            if not body:
                self.add(f'<b>Réponse de l’outil.</b> {escape(rec.get("observe") or "non exécuté")}', 'Small', raw=True)
            if 'note' in j:
                self.story.append(self.p(f'<b>Note {j["note"]} / 2</b>' + (' · ERREUR CRITIQUE' if j.get('erreur_critique') else '')
                                         + ' — ' + escape(j.get('justification') or ''), 'Small', raw=True))
            self.story.append(HRFlowable(width='100%', thickness=.4, color=RULE, spaceBefore=3, spaceAfter=8))

    def build(self):
        self.synthese()
        self.aptitude()
        if self.avant:
            self.avant_apres()
        self.inedit_section()
        self.methode()
        self.environnement()
        self.corpus()
        self.ingestion_section()
        self.resultats()
        self.defauts()
        self.limites()
        self.annexe()
        bench = self.config['bench']

        def frame(canvas, doc):
            canvas.saveState()
            canvas.setFillColor(TEAL)
            canvas.rect(0, A4[1] - 8, A4[0], 8, fill=1, stroke=0)
            canvas.setFont('Noto', 7.5)
            canvas.setFillColor(MUTED)
            canvas.drawString(45, 24, f'Sillage · banc fonctionnel {bench} · {paris(self.results["genere_le"])}'
                              + (f' · passe {self.passe}' if self.passe else ''))
            canvas.drawRightString(A4[0] - 45, 24, str(doc.page))
            canvas.restoreState()

        self.dest.parent.mkdir(parents=True, exist_ok=True)
        doc = SimpleDocTemplate(str(self.dest), pagesize=A4, leftMargin=45, rightMargin=45, topMargin=40, bottomMargin=42,
                                title=f'Banc fonctionnel Sillage — {bench}', author='Sillage — banc fonctionnel')
        doc.build(self.story, onFirstPage=frame, onLaterPages=frame)
        return self.dest


def main():
    args = sys.argv[1:]
    passe = None
    if '--passe' in args:
        at = args.index('--passe')
        if at + 1 >= len(args):
            raise SystemExit(__doc__)
        passe = args[at + 1]
        del args[at:at + 2]
    inedit = None
    if '--inedit' in args:
        at = args.index('--inedit')
        inedit = args[at + 1]
        del args[at:at + 2]
    if len(args) != 1:
        raise SystemExit(__doc__)
    print(Rapport(Path(args[0]).resolve(), passe, inedit).build())


if __name__ == '__main__':
    main()
