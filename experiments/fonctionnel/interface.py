"""Vérifications de l'interface de Sillage avec playwright-cli (http://127.0.0.1:5173).

Chaque vérification est une fonction Playwright exécutée par `playwright-cli run-code`, dans une
session nommée. Une garde réseau, installée avant toute navigation, interrompt toute requête qui
ferait travailler Qwen ou Inkling (recherche sans `analysis: false`, préparations dérivées, analyse,
traduction, imports, OCR) et la consigne : une requête bloquée fait échouer la vérification.

Une capture est conservée par vérification dans `runs/captures/`. Les scripts exécutés sont
conservés dans `runs/brut/ui/` avec leurs paramètres.
"""
import json
import shutil
import subprocess
from pathlib import Path

from run import ROOT, Prealable, resultat, verifs

SESSION = 'sillage-banc'
UI = 'http://127.0.0.1:5173/'
LANGUES = {'fr': 'Français', 'en': 'English', 'es': 'Español', 'ar': 'العربية'}

GARDE = r"""
async page => {
  const context = page.context();
  if (context.__sillageGuard) return 'garde déjà installée';
  context.__sillageBlocked = [];
  await context.route('**/api/**', async route => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    const method = req.method();
    let reason = null;
    if (method === 'POST') {
      if (/\/search$/.test(path)) {
        let body = {};
        try { body = req.postDataJSON() || {}; } catch (e) {}
        if (body.analysis !== false) reason = 'recherche avec analyse';
      } else if (/\/api\/dossiers\/[^/]+\/(overview|chronology|names)$/.test(path)) reason = 'préparation dérivée';
      else if (/\/(general\/questions|imports|ocr-imports|retry|original-pdf|excerpt-translation)$/.test(path)
               || path === '/api/document-analysis' || path === '/api/excerpt-translation') reason = 'appel Qwen/Inkling';
    }
    if (method === 'PUT' && /\/ocr$/.test(path)) reason = 'publication OCR';
    if (reason) {
      context.__sillageBlocked.push(method + ' ' + path + ' (' + reason + ')');
      return route.abort();
    }
    return route.continue();
  });
  context.__sillageGuard = true;
  return 'garde installée';
}
"""

PRELUDE = r"""
  const context = page.context();
  const shot = async (name) => { const path = P.captures + '/' + name + '.png'; await page.screenshot({ path, fullPage: false }); return path; };
  const blocked = () => (context.__sillageBlocked || []).slice();
  const startBlocked = blocked().length;
  const setLanguage = async (label) => {
    const select = page.getByRole('combobox', { name: /Language/ });
    await select.selectOption({ label });
    await page.waitForTimeout(600);
  };
  const openApp = async () => {
    await page.goto(P.ui, { waitUntil: 'domcontentloaded' });
    await page.getByRole('combobox', { name: /Language/ }).waitFor({ timeout: 20000 });
    await setLanguage('Français');
  };
  const selectDossier = async () => {
    await page.getByRole('navigation', { name: 'Dossiers' }).getByRole('button', { name: P.title, exact: true }).click();
    await page.getByRole('heading', { level: 1, name: P.title }).waitFor({ timeout: 15000 });
  };
  const dismissGuide = async () => {
    const button = page.getByRole('button', { name: 'J’ai compris' });
    if (await button.count()) await button.first().click().catch(() => {});
  };
"""


class Navigateur:
    def __init__(self, ctx):
        if not shutil.which('playwright-cli'):
            raise Prealable('playwright-cli introuvable', provisoire=False)
        self.ctx = ctx
        self.captures = ctx.runs / 'captures'
        self.scripts = ctx.runs / 'brut' / 'ui'
        self.scripts.mkdir(parents=True, exist_ok=True)
        self.ouvrir()

    def cli(self, *args, timeout=180):
        proc = subprocess.run(['playwright-cli', f'-s={SESSION}', '--raw', *args], capture_output=True, text=True,
                              timeout=timeout, cwd=self.scripts)
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()

    def ouvrir(self):
        code, out, _ = self.cli('run-code', 'async page => page.url()')
        if code != 0 or out.startswith('### Error'):
            code, out, err = self.cli('open', 'about:blank', timeout=120)
            if code != 0:
                raise Prealable(f'navigateur non ouvert : {out or err}', provisoire=False)
            self.cli('resize', '1440', '1000')
        self.executer('garde', GARDE, brut=True)

    def executer(self, name, body, params=None, brut=False):
        if brut:
            code_text = body
        else:
            code_text = 'async page => {\n  const P = ' + json.dumps(params or {}, ensure_ascii=False) + ';\n' + PRELUDE + body + '\n}'
        path = self.scripts / f'{name}.js'
        path.write_text(code_text, encoding='utf-8')
        code, out, err = self.cli('run-code', f'--filename={path}', timeout=300)
        if code != 0 or out.startswith('### Error'):
            raise RuntimeError(f'{name} : {out or err}'[:2000])
        try:
            return json.loads(out)
        except ValueError:
            return out

    def params(self, test_id, **extra):
        return dict(ui=UI, title=self.ctx.bench_title, captures=str(self.captures), test=test_id, **extra)

    @staticmethod
    def rel(paths):
        return [str(Path(p).relative_to(ROOT)) for p in paths if p]

    # --- Vérifications ---------------------------------------------------------------------

    def chargement(self):
        out = self.executer('SVC-UI-01', r"""
  await openApp();
  await page.getByRole('heading', { name: 'Dossiers' }).waitFor({ timeout: 15000 });
  const dossiers = await page.getByRole('navigation', { name: 'Dossiers' }).getByRole('button').allInnerTexts();
  const services = await page.getByRole('group').filter({ hasText: /Services|Analyse|Transcription/ }).first().innerText().catch(() => null);
  const capture = await shot(P.test + '-chargement');
  return { titre: await page.title(), dossiers, services, capture, bloquees: blocked().slice(startBlocked) };
""", self.params('SVC-UI-01'))
        v, obs = verifs([('page chargée', bool(out.get('titre'))), ('dossier du banc listé', self.ctx.bench_title in out['dossiers']),
                         ('aucune requête Qwen', not out['bloquees'])])
        return resultat(v, obs + f' ; titre « {out["titre"]} »', dict(url=UI), out, preuves=self.rel([out['capture']]))

    def selection(self):
        out = self.executer('GES-UI-01', r"""
  await openApp();
  await selectDossier();
  const status = await page.locator('main p').first().innerText().catch(() => null);
  const pieces = await page.getByRole('region', { name: 'Pièces du dossier' }).getByRole('button').allInnerTexts();
  const capture = await shot(P.test + '-dossier');
  return { statut: status, pieces, capture, bloquees: blocked().slice(startBlocked) };
""", self.params('GES-UI-01'))
        names = {d['name'] for d in self.ctx.documents().values()}
        shown = ' '.join(out['pieces'])
        v, obs = verifs([('titre affiché', True), ('pièces du dossier affichées', all(n in shown for n in names)),
                         ('aucune requête Qwen', not out['bloquees'])])
        return resultat(v, obs + f' ; « {out["statut"]} »', dict(dossier=self.ctx.bench_title), out,
                        preuves=self.rel([out['capture']]))

    def lecteur(self):
        publies = self.ctx.publies()
        case = next((c for c in self.ctx.questions if c['status'] == 'supported' and c['language'] == 'en'
                     and any(a['file'] in publies for g in c['evidence_groups'] for a in g['alternatives'])), None)
        if not case:
            raise Prealable('aucune question de référence sur une pièce indexée')
        api = self.ctx.api.search(self.ctx.bench_id, case['question'], top_k=5, analysis=False).data['results'][0]
        out = self.executer('REC-UI-01', r"""
  await openApp();
  await selectDossier();
  await page.getByRole('navigation', { name: 'Outils' }).getByRole('button', { name: 'Rechercher' }).click();
  await dismissGuide();
  const quick = page.getByRole('checkbox', { name: /Recherche rapide/ });
  if (!(await quick.isChecked())) await quick.check();
  await page.getByRole('textbox', { name: 'Votre question' }).fill(P.question);
  await page.getByRole('textbox', { name: 'Votre question' }).press('Control+Enter');
  const first = page.locator('article.desk-result').first();
  await first.waitFor({ timeout: 60000 });
  const source = await first.locator('.result-source').innerText();
  const results = await shot(P.test + '-resultats');
  await first.getByRole('button', { name: 'Voir dans le document' }).click();
  const viewer = page.locator('[aria-label="Document source"]').first();
  await viewer.waitFor({ timeout: 20000 });
  await page.waitForFunction(() => {
    const el = document.querySelector('[aria-label="Document source"]');
    return el && /Page\s*\d+\s*\/\s*\d+/.test(el.innerText);
  }, null, { timeout: 30000 }).catch(() => {});
  await page.waitForTimeout(1500);
  const text = await viewer.innerText();
  const match = text.match(/Page\s*(\d+)\s*\/\s*(\d+|…)/);
  const capture = await shot(P.test + '-lecteur');
  return { premier_resultat: source, page_lecteur: match ? Number(match[1]) : null, pages: match ? match[2] : null,
           lecteur_extrait: text.slice(0, 400), captures: [results, capture], bloquees: blocked().slice(startBlocked) };
""", self.params('REC-UI-01', question=case['question']))
        v, obs = verifs([('résultat de la même pièce que l’API', api['name'] in out['premier_resultat']),
                         (f'page du lecteur = page annoncée ({api["page_start"]})', out['page_lecteur'] == api['page_start']),
                         ('aucune requête Qwen (recherche rapide)', not out['bloquees'])])
        return resultat(v, obs + f' ; lecteur page {out["page_lecteur"]}/{out["pages"]}',
                        dict(question=case['question'], recherche_rapide=True, attendu_api=dict(piece=api['name'], page=api['page_start'])),
                        out, preuves=self.rel(out['captures']))

    def langues(self):
        out = self.executer('LNG-UI-01', r"""
  await openApp();
  await selectDossier();
  const rows = {};
  for (const [code, label] of Object.entries(P.langues)) {
    await setLanguage(label);
    const tools = await page.getByRole('navigation').nth(1).getByRole('button').allInnerTexts().catch(() => []);
    rows[code] = { lang: await page.evaluate(() => document.documentElement.lang),
                   dir: await page.evaluate(() => document.documentElement.dir),
                   outils: tools, capture: await shot(P.test + '-' + code) };
  }
  await setLanguage('Français');
  return { langues: rows, bloquees: blocked().slice(startBlocked) };
""", self.params('LNG-UI-01', langues=LANGUES))
        rows = out['langues']
        labels = {code: tuple(r['outils']) for code, r in rows.items()}
        checks = [(f'{code} : lang={r["lang"]}', r['lang'] == code) for code, r in rows.items()]
        checks += [(f'{code} : libellés traduits', bool(labels[code]) and labels[code] != labels['fr']) for code in rows if code != 'fr']
        checks.append(('aucune requête Qwen', not out['bloquees']))
        v, obs = verifs(checks)
        return resultat(v, obs, dict(langues=list(LANGUES)), out, preuves=self.rel([r['capture'] for r in rows.values()]))

    def rtl(self):
        out = self.executer('LNG-UI-02', r"""
  await openApp();
  await selectDossier();
  const layout = async () => page.evaluate(() => {
    const aside = document.querySelector('aside, [role="complementary"]');
    const main = document.querySelector('main');
    const a = aside.getBoundingClientRect(), m = main.getBoundingClientRect();
    return { dir: document.documentElement.dir, lang: document.documentElement.lang, aside_x: a.x, main_x: m.x };
  });
  await setLanguage('العربية');
  const ar = await layout();
  const capture = await shot(P.test + '-ar');
  await setLanguage('Français');
  const fr = await layout();
  return { ar, fr, capture, bloquees: blocked().slice(startBlocked) };
""", self.params('LNG-UI-02'))
        ar, fr = out['ar'], out['fr']
        v, obs = verifs([('arabe : dir=rtl', ar['dir'] == 'rtl'), ('arabe : colonne des dossiers à droite', ar['aside_x'] > ar['main_x']),
                         ('français : dir=ltr', fr['dir'] == 'ltr'), ('français : colonne à gauche', fr['aside_x'] < fr['main_x'])])
        return resultat(v, obs, dict(langues=['ar', 'fr']), out, preuves=self.rel([out['capture']]))

    def carnet(self):
        snap = self.ctx.api.get(f'/api/dossiers/{self.ctx.bench_id}/workspace').data
        entities = [e['name'] for e in snap['entities']]
        if not entities:
            raise Prealable('aucun protagoniste dans le carnet (CAR-07)')
        target = 'Anwar Raslan' if 'Anwar Raslan' in entities else entities[0]
        out = self.executer('CAR-UI-01', r"""
  await openApp();
  await selectDossier();
  await page.getByRole('navigation', { name: 'Outils' }).getByRole('button', { name: 'Carnet' }).click();
  await page.getByRole('navigation', { name: 'Rubriques du carnet' }).getByRole('button', { name: /Personnes et liens/ }).click();
  const graph = page.getByRole('group', { name: 'Graphe des relations' });
  await graph.waitFor({ timeout: 15000 });
  const nodes = await graph.getByRole('button').evaluateAll(els => els.map(e => e.getAttribute('aria-label')));
  const graphShot = await shot(P.test + '-graphe');
  const card = page.locator('li, article, div').filter({ has: page.locator('strong', { hasText: new RegExp('^' + P.target + '$') }) })
                   .filter({ has: page.getByRole('button', { name: 'Ouvrir le profil' }) }).last();
  await card.getByRole('button', { name: 'Ouvrir le profil' }).click();
  const profile = page.locator('article.profile');
  await profile.waitFor({ timeout: 15000 });
  await page.waitForTimeout(2500);
  const profileText = (await profile.innerText()).slice(0, 1500);
  const profileShot = await shot(P.test + '-profil');
  return { noeuds: nodes, profil: profileText, captures: [graphShot, profileShot], bloquees: blocked().slice(startBlocked) };
""", self.params('CAR-UI-01', target=target))
        labels = ' '.join(n or '' for n in out['noeuds'])
        relations = len(snap['relations'])
        v, obs = verifs([('graphe affiché', bool(out['noeuds'])),
                         ('protagonistes liés présents dans le graphe', all(name in labels for name in ('Anwar Raslan',) if name in entities)),
                         (f'profil de « {target} » ouvert', target in out['profil']),
                         ('aucune requête Qwen', not out['bloquees'])])
        return resultat(v, obs + f' ; {len(out["noeuds"])} éléments interactifs dans le graphe, {relations} relations au carnet',
                        dict(protagoniste=target), out, preuves=self.rel(out['captures']))

    def rapport(self):
        out = self.executer('CAR-UI-02', r"""
  await page.goto(P.url, { waitUntil: 'load' });
  const headings = await page.locator('h1, h2').allInnerTexts();
  const capture = P.captures + '/' + P.test + '-rapport.png';
  await page.screenshot({ path: capture, fullPage: true });
  return { titres: headings, capture, bloquees: blocked().slice(startBlocked) };
""", self.params('CAR-UI-02', url=f'{UI}api/dossiers/{self.ctx.bench_id}/workspace/report'))
        v, obs = verifs([('page rendue avec des rubriques', len(out['titres']) >= 2), ('aucune requête Qwen', not out['bloquees'])])
        return resultat(v, obs + ' ; rubriques : ' + ' | '.join(out['titres'][:8]), dict(url='/api/dossiers/{id}/workspace/report'),
                        out, preuves=self.rel([out['capture']]))
