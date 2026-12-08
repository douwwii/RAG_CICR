"""Agrégation des enregistrements d'un banc : métriques, jugements, verdicts par fonctionnalité.

Appelé par `run.py` (après chaque exécution et avec `--agreger`). Écrit `results.json` à la racine
du répertoire de sortie du banc et `runs/jugements-a-faire.json` (liste des lectures attendues).

Format de `runs/jugements.json`, rempli après coup par un juge :

    {"jugements": [
      {"id": "GEN-Q-G01", "note": 2, "erreur_critique": false, "justification": "…", "juge": "…"},
      {"id": "ANA-AN01", "constats_justes": 6, "constats_total": 7, "justification": "…", "juge": "…"},
      {"id": "CHR-01", "metriques": {"precision": 0.93}, "justification": "…", "juge": "…"},
      {"id": "IMP-07", "verdict": "partiel", "justification": "…", "juge": "…"}
    ]}

`note` (0/1/2) s'applique aux tests à grille ; `constats_*` aux analyses documentaires ; `metriques`
remplace des métriques automatiques ; `verdict` remplace un verdict, toujours avec justification.
"""
import json
import os
from datetime import datetime, timezone

from run import BLOCS, ROOT, SEUILS, ratio

NOTE_VERDICT = {2: 'reussi', 1: 'partiel', 0: 'echec'}
RESUME_KEYS = ('id', 'bloc', 'fonctionnalite', 'type', 'criticite', 'qwen', 'description', 'requete', 'attendu',
               'observe', 'preuve', 'verdict', 'duree_s', 'notes', 'provisoire', 'execute_le', 'metriques',
               'jugement_requis')


def charger_jugements(ctx):
    path = ctx.runs / 'jugements.json'
    if not path.exists():
        path.write_text(json.dumps(dict(jugements=[]), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    data = json.loads(path.read_text(encoding='utf-8'))
    return {j['id']: j for j in data.get('jugements', [])}


def appliquer(entry, jugement):
    """Verdict final d'un enregistrement compte tenu de son jugement."""
    entry['jugement'] = jugement
    if not jugement:
        return
    for key in ('justification', 'juge'):
        if not jugement.get(key):
            entry['notes'] = (entry.get('notes') or '') + f' Jugement incomplet ({key} manquant) : ignoré.'
            entry['jugement'] = None
            return
    m = entry.setdefault('metriques', {}) or {}
    entry['metriques'] = m
    if 'metriques' in jugement:
        for key in jugement['metriques']:
            if key in m and f'{key}_automatique' not in m:
                m[f'{key}_automatique'] = m[key]   # la valeur mesurée reste visible à côté de la valeur relue
        m.update(jugement['metriques'])
        m['metriques_revues_par'] = jugement['juge']
    if 'note' in jugement:
        verdict = NOTE_VERDICT[int(jugement['note'])]
        if jugement.get('erreur_critique'):
            verdict = 'echec'
        entry['verdict'] = verdict
        m['note'] = int(jugement['note'])
        m['erreur_critique'] = bool(jugement.get('erreur_critique'))
    if 'constats_justes' in jugement:
        precision = ratio(jugement['constats_justes'], jugement['constats_total'])
        m['precision'] = precision
        s = SEUILS['ANA']
        rappel, couverture = m.get('rappel') or 0, m.get('couverture_sections') or 0
        if precision is not None and precision >= s['precision'] and rappel >= s['rappel'] and couverture >= s['couverture_sections']:
            entry['verdict'] = 'reussi'
        else:
            entry['verdict'] = 'partiel' if rappel > 0 else 'echec'
    if entry['id'] in ('CHR-01', 'NOM-01') and 'metriques' in jugement:
        entry['verdict'] = verdict_seuils(entry['id'], m) or entry['verdict']
    if 'verdict' in jugement:
        entry['verdict'] = jugement['verdict']
    entry['notes'] = (entry.get('notes') or '') + f' Jugement ({jugement["juge"]}) : {jugement["justification"]}'


def verdict_seuils(test_id, m):
    if test_id == 'CHR-01':
        s = SEUILS['CHR']
        if m.get('precision') is None:
            return None
        return 'reussi' if m['precision'] >= s['precision'] and (m.get('rappel') or 0) >= s['rappel'] else 'partiel'
    if test_id == 'NOM-01':
        s = SEUILS['NOM']
        if m.get('precision') is None:
            return None
        ok = (m['precision'] >= s['precision'] and (m.get('rappel_personnes') or 0) >= s['rappel_personnes']
              and (m.get('erreurs_type') or 0) <= s['erreurs_type'])
        return 'reussi' if ok else 'partiel'
    return None


def moyennes(rows):
    if not rows:
        return dict(n=0, hit1=None, rappel5=None, couverture5=None, mrr5=None)
    return dict(n=len(rows), **{k: ratio(sum(float(r[k]) for r in rows), len(rows)) for k in ('hit1', 'rappel5', 'couverture5', 'mrr5')})


ZERO = dict(hit1=False, rappel5=0.0, couverture5=False, mrr5=0.0)


def metriques_recherche(ctx, entries):
    out = {}
    cases = {c['id']: c for c in ctx.questions}
    for label in ('analyse', 'rapide'):
        mesurables, toutes, cats, crit = [], [], {}, []
        absentes = dict(total=0, sans_direct=0, executees=0)
        for qid, case in cases.items():
            e = entries.get(f'REC-Q-{qid}')
            m = (e or {}).get('metriques') or {}
            passe = (m.get('passes') or {}).get(label) or {}
            if case['status'] != 'supported':
                absentes['total'] += 1
                if 'directs' in passe:
                    absentes['executees'] += 1
                    absentes['sans_direct'] += passe['directs'] == 0
                continue
            if not e or e['verdict'] == 'non_teste' and m.get('mesurable') is not False:
                continue  # non exécutée
            metr = passe.get('metriques')
            if m.get('mesurable') and metr:
                mesurables.append(metr)
                cats.setdefault(case['category'], []).append(metr)
                if case['critical']:
                    crit.append(metr)
                toutes.append(metr)
            elif m.get('mesurable') is False:
                toutes.append(ZERO)
        out[label] = dict(mesurables=moyennes(mesurables), toutes_questions=moyennes(toutes),
                          critiques=moyennes(crit), par_categorie={k: moyennes(v) for k, v in sorted(cats.items())},
                          sans_reponse=absentes if label == 'analyse' else None)
    non_mesurables = [qid for qid in cases if ((entries.get(f'REC-Q-{qid}') or {}).get('metriques') or {}).get('mesurable') is False]
    out['non_mesurables'] = non_mesurables
    return out


def precisions(m, s):
    """Précision relue (seuil) précédée, si elle existe, de la précision automatique (information)."""
    if m.get('precision_automatique') is None:
        return [('Précision', m.get('precision'), f'≥ {s["precision"]:.0%}', None if m.get('precision') is None else m['precision'] >= s['precision'])]
    return [('Précision automatique', m['precision_automatique'], 'information', None),
            ('Précision après lecture', m.get('precision'), f'≥ {s["precision"]:.0%}', m['precision'] >= s['precision'])]


def seuils(bloc, entries, recherche):
    """[(libellé, valeur, seuil, atteint)] ; atteint None si la mesure n'est pas disponible."""
    get = lambda i: (entries.get(i) or {})
    if bloc == 'REC':
        m = recherche['analyse']['mesurables']
        s = SEUILS['REC']
        return [('Hit@1 (analyse complète)', m['hit1'], f'≥ {s["hit1"]:.0%}', None if m['hit1'] is None else m['hit1'] >= s['hit1']),
                ('Rappel@5', m['rappel5'], f'≥ {s["rappel5"]:.0%}', None if m['rappel5'] is None else m['rappel5'] >= s['rappel5']),
                ('Couverture@5', m['couverture5'], f'≥ {s["couverture5"]:.0%}', None if m['couverture5'] is None else m['couverture5'] >= s['couverture5'])]
    if bloc == 'RER':
        a = recherche['analyse']['sans_reponse']
        s = SEUILS['RER']
        done = a['executees'] == a['total'] and a['total']
        return [('Questions sans réponse sans « direct »', f'{a["sans_direct"]}/{a["total"]}' if done else None,
                 f'≥ {s["sans_direct_min"]}/{s["sans_direct_sur"]}', (a['sans_direct'] >= s['sans_direct_min']) if done else None)]
    if bloc == 'GEN':
        notes = [get(f'GEN-Q-{q["id"]}').get('metriques', {}) or {} for q in ENV['general']]
        judged = [n for n in notes if 'note' in n]
        complete = len(judged) == len(notes) and notes
        mean = ratio(sum(n['note'] for n in judged), len(judged)) if judged else None
        crit = sum(1 for n in judged if n.get('erreur_critique'))
        return [('Moyenne de la grille', mean if complete else None, '≥ 1,5 / 2', (mean >= SEUILS['GEN']['moyenne']) if complete else None),
                ('Erreurs critiques', crit if complete else None, '0', (crit == 0) if complete else None)]
    if bloc == 'CHR':
        m = get('CHR-01').get('metriques') or {}
        s = SEUILS['CHR']
        return precisions(m, s) + [
                ('Rappel', m.get('rappel'), f'≥ {s["rappel"]:.0%}', None if m.get('rappel') is None else m['rappel'] >= s['rappel'])]
    if bloc == 'NOM':
        m = get('NOM-01').get('metriques') or {}
        s = SEUILS['NOM']
        return precisions(m, s) + [
                ('Rappel des personnes', m.get('rappel_personnes'), f'≥ {s["rappel_personnes"]:.0%}',
                 None if m.get('rappel_personnes') is None else m['rappel_personnes'] >= s['rappel_personnes']),
                ('Erreurs de type', m.get('erreurs_type'), f'≤ {s["erreurs_type"]:.0%}',
                 None if m.get('erreurs_type') is None else m['erreurs_type'] <= s['erreurs_type'])]
    if bloc == 'OCR':
        m = get('OCR-01').get('metriques') or {}
        rows = [('Taux d’erreur par caractère', m.get('cer'), '≤ 2 %', None if m.get('cer') is None else m['cer'] <= SEUILS['OCR']['cer'])]
        for key, label in (('cer_hors_entetes_et_artefacts', 'Taux hors en-têtes en image et artefacts de la référence (lecture)'),
                           ('cer_transcription_seule', 'Taux des seules fautes de transcription (lecture)')):
            if m.get(key) is not None:
                rows.append((label, m[key], 'information', None))
        return rows
    return []


def seuils_ana(ctx, entries):
    rows = [(t, (entries.get(f'ANA-{t["id"]}') or {})) for t in ctx.analyses]
    # Une tâche menée sur une pièce non indexée n'a pas de métriques : elle sort du calcul (raison dans son enregistrement).
    rows = [(t, e) for t, e in rows if not (e.get('execute') and e.get('verdict') == 'non_teste' and not e.get('metriques')
                                            and not e.get('provisoire'))]
    executed = [(t, e) for t, e in rows if e.get('metriques') and e.get('verdict') is not None and e['metriques'].get('flux')]
    if len(executed) < len(rows) or not rows:
        return [('Précision des constats', None, '≥ 90 %', None), ('Rappel des constats', None, '≥ 70 %', None),
                ('Couverture des sections', None, '100 %', None)]
    scored = [e['metriques'] for t, e in executed if t['expected_findings']]
    justes = [e.get('jugement') for t, e in executed if e['metriques'].get('constats_renvoyes')]
    precision = None
    if all(j and 'constats_justes' in j for j in justes):
        num = sum(j['constats_justes'] for j in justes)
        den = sum(j['constats_total'] for j in justes)
        precision = ratio(num, den) if den else 1.0
    rappel = ratio(sum(m['rappel'] or 0 for m in scored), len(scored)) if scored else None
    couverture = min((e['metriques'].get('couverture_sections') or 0) for t, e in executed)
    s = SEUILS['ANA']
    return [('Précision des constats', precision, '≥ 90 %', None if precision is None else precision >= s['precision']),
            ('Rappel des constats', rappel, '≥ 70 %', None if rappel is None else rappel >= s['rappel']),
            ('Couverture des sections', couverture, '100 %', couverture >= s['couverture_sections'])]


ENV = {}


def verdict_fonctionnalite(bloc, tests, mesures):
    contrats = [e for e in tests if e['type'] == 'contrat']
    coeur_echec = [e['id'] for e in contrats if e['criticite'] == 'coeur' and e['verdict'] == 'echec']
    executes = [e for e in tests if e['verdict'] != 'non_teste']
    raisons, reserves = [], []
    if coeur_echec:
        return 'non_fonctionnelle', ['contrat cœur en échec : ' + ', '.join(coeur_echec)], reserves
    if not executes:
        motifs = sorted({(e.get('observe') or '')[:120] for e in tests})
        return 'non_testee', ['aucun test mené'] + motifs[:3], reserves
    attente = [e['id'] for e in tests if e.get('jugement_requis') and not e.get('jugement')]
    non_menes = [e['id'] for e in tests if e['id'] not in attente and
                 (not e['execute'] or (e['verdict'] == 'non_teste' and e.get('provisoire')))]
    coeur_nt = [e['id'] for e in contrats if e['criticite'] == 'coeur' and e['verdict'] == 'non_teste']
    for e in tests:
        mesure = (e.get('metriques') or {}).get('mesurable') is False
        if e['execute'] and e['verdict'] == 'non_teste' and not e.get('provisoire') and e['id'] not in attente and not mesure:
            reserves.append(f'{e["id"]} non testé : {e.get("notes") or e.get("observe")}'[:300])
    for e in contrats:
        if e['criticite'] == 'secondaire' and e['verdict'] in ('echec', 'partiel'):
            reserves.append(f'{e["id"]} {e["verdict"]} : {e["description"]}')
        if e['criticite'] == 'coeur' and e['verdict'] == 'partiel':
            reserves.append(f'{e["id"]} partiel (contrat cœur) : {e["description"]}')
    inconnus = [label for label, valeur, seuil, ok in mesures if ok is None and seuil != 'information']
    for label, valeur, seuil, ok in mesures:
        if ok is False:
            reserves.append(f'seuil manqué : {label} = {valeur} (repère {seuil})')
    if coeur_nt:
        raisons.append('contrats cœur non menés : ' + ', '.join(coeur_nt))
    rest = [i for i in non_menes if i not in coeur_nt]
    if rest:
        raisons.append('tests non menés : ' + ', '.join(rest))
    if attente:
        raisons.append('jugements en attente : ' + ', '.join(attente))
    if inconnus:
        raisons.append('seuils non évalués : ' + ', '.join(inconnus))
    if raisons:
        return 'non_testee', raisons, reserves
    if reserves:
        return 'fonctionnelle_avec_reserves', [], reserves
    return 'fonctionnelle', [], reserves


def ecrire(ctx, registre):
    ENV['general'] = ctx.general
    jugements = charger_jugements(ctx)
    entries, todo = {}, []
    for t in registre:
        rec = ctx.enregistrement(t.id)
        if rec is None:
            entry = dict(t.meta(), verdict='non_teste', observe='Non exécuté.', requete=None, preuve=[], duree_s=None,
                         notes='Test non lancé à ce jour.' + (' Sollicite Qwen ou Inkling : à exécuter après l’ingestion.' if t.qwen else ''),
                         provisoire=False, execute_le=None, metriques=None, jugement_requis=None, execute=False)
        else:
            entry = {k: rec.get(k) for k in RESUME_KEYS}
            entry['execute'] = True
        entry['verdict_automatique'] = entry['verdict']
        appliquer(entry, jugements.get(t.id))
        if entry.get('jugement_requis') and not entry.get('jugement'):
            todo.append(dict(id=t.id, description=t.description, consigne=entry['jugement_requis'],
                             preuve=entry.get('preuve'), observe=entry.get('observe')))
        entries[t.id] = entry
    recherche = metriques_recherche(ctx, entries)
    fonctionnalites, blocs = {}, {}
    for bloc, label in BLOCS.items():
        tests = [entries[t.id] for t in registre if t.bloc == bloc]
        mesures = seuils_ana(ctx, entries) if bloc == 'ANA' else seuils(bloc, entries, recherche)
        verdict, raisons, reserves = verdict_fonctionnalite(bloc, tests, mesures)
        counts = {v: sum(1 for e in tests if e['verdict'] == v) for v in ('reussi', 'partiel', 'echec', 'non_teste')}
        blocs[bloc] = dict(fonctionnalite=label, tests=len(tests), executes=sum(e['execute'] for e in tests),
                           provisoires=sum(bool(e.get('provisoire')) for e in tests), **counts)
        fonctionnalites[bloc] = dict(fonctionnalite=label, verdict=verdict, raisons=raisons, reserves=reserves,
                                     provisoire=any(e.get('provisoire') for e in tests),
                                     seuils=[dict(mesure=l, valeur=v, repere=s, atteint=o) for l, v, s, o in mesures])
    envs = ctx.etat.get('environnements') or []
    results = dict(
        bench=ctx.config['bench'], genere_le=datetime.now(timezone.utc).isoformat(timespec='seconds'),
        protocole='experiments/fonctionnel/README.md', dossier_banc=dict(dossier_id=ctx.bench_id, titre=ctx.bench_title),
        dossiers_jetables=ctx.etat.get('dossiers', {}), dossiers_supprimes=ctx.etat.get('supprimes', []),
        environnement=dict(premier=envs[0] if envs else None, dernier=envs[-1] if envs else None, releves=len(envs)),
        seuils=SEUILS, fonctionnalites=fonctionnalites, blocs=blocs, recherche=recherche,
        jugements=dict(fichier=str((ctx.runs / 'jugements.json').relative_to(ROOT)), appliques=sorted(j for j in jugements if j in entries),
                       en_attente=[t['id'] for t in todo]),
        enregistrements=[entries[t.id] for t in registre])
    path = ctx.out / 'results.json'
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(results, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    os.replace(tmp, path)
    (ctx.runs / 'jugements-a-faire.json').write_text(json.dumps(dict(a_juger=todo), ensure_ascii=False, indent=2) + '\n',
                                                     encoding='utf-8')
    return results
