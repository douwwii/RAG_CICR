"""Rapport HTML/JSON autonome, calculé uniquement à partir des mesures sauvegardées."""
from collections import Counter
from datetime import datetime, timezone
import html
import json
import math
from pathlib import Path
import statistics

from finalize_full import page_evidence

HERE = Path(__file__).resolve().parent
METRICS = ('hit1', 'anchor_recall30', 'anchor_recall5', 'coverage5', 'mrr5')


def read(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def write(path, text):
    temporary = path.with_suffix('.tmp')
    temporary.write_text(text, encoding='utf-8')
    temporary.replace(path)


def metrics(row, case, artifact):
    if case['answerability'] == 'not_in_corpus':
        return None
    passages = {p['passage_id']: p for p in artifact['passages']}
    if any(p['text'] != artifact['text'][p['start']:p['end']] for p in passages.values()):
        raise ValueError('Passage désaligné de la source sauvegardée.')
    groups = case['evidence_groups']
    def found(hits, group):
        return any(page_evidence(hit, group, passages, artifact) for hit in hits)
    hits = row['results'][:5]
    ranks = [rank for rank, hit in enumerate(hits, 1) if any(found([hit], group) for group in groups)]
    recovered = [found(hits, group) for group in groups]
    return dict(hit1=bool(ranks and ranks[0] == 1),
        anchor_recall30=sum(found(row.get('candidates', []), group) for group in groups)/len(groups),
        anchor_recall5=sum(recovered)/len(groups), coverage5=all(recovered),
        mrr5=1/ranks[0] if ranks else 0)


def summarize(rows):
    output = []
    for cohort, variant in sorted({(r['id'][:2], r['variant']) for r in rows}):
        selected = [r for r in rows if r['id'].startswith(cohort) and r['variant'] == variant]
        measured = [r['measured'] for r in selected if r['measured'] is not None]
        times = sorted(r['seconds'] for r in selected)
        output.append(dict(cohort=cohort, variant=variant, n=len(selected), scored=len(measured),
            **{key:statistics.mean(m[key] for m in measured) if measured else None for key in METRICS},
            median_seconds=statistics.median(times), p95_seconds=times[math.ceil(.95*len(times))-1],
            fallbacks=sum(r.get('reranking', {}).get('status') == 'fallback' for r in selected),
            cached=sum(bool(r.get('reranking', {}).get('cached')) for r in selected)))
    return output


def generate(directory, state):
    cases = {case['id']:case for case in read(HERE/'questions-full.json')['cases']}
    planned = len(cases)*5
    branches = {}
    details = []
    for branch in ['ocr', 'reference']:
        source = directory/branch
        rows = read(source/'results.json', [])
        if len({(r['id'], r['variant']) for r in rows}) != len(rows):
            raise ValueError('Résultats doublonnés.')
        document = read(source/'document.json', {})
        artifact = read(source/'artifacts'/(document.get('document_id', 'missing')+'.json'))
        measured = []
        for row in rows:
            measured.append(dict(row, measured=metrics(row, cases[row['id']], artifact)))
            title = html.escape(f"{branch} / {row['id']} / {row['variant']} / {row['question']}")
            excerpts = ''.join('<p>'+html.escape(f"p. {hit.get('page_start')}–{hit.get('page_end')} : {hit['text']}")+'</p>' for hit in row['results'])
            judgment = html.escape(json.dumps(dict(assessment=row.get('assessment'),reranking=row.get('reranking')),ensure_ascii=False,indent=2))
            details.append(f'<details><summary>{title}</summary><pre>{judgment}</pre>{excerpts}</details>')
        audit = {}
        if artifact:
            attempts = artifact['segmentation']['attempts']
            audit = dict(passages=len(artifact['passages']),pages=len(artifact['pages']),
                window_status=dict(Counter(read(p)['document']['status'] for p in (source/'artifacts/checkpoints').rglob('*.json'))),
                llm_attempts=len(attempts),llm_seconds=sum(a['elapsed_seconds'] for a in attempts))
        ingestion = read(source/'ingestion.json')
        failure = read(source/'failure.json')
        recovered = ingestion and ingestion.get('status') == 'done'
        branches[branch] = dict(completed=len(rows),planned=planned,complete=len(rows)==planned,
            input='OCR brut publié expérimentalement' if branch=='ocr' else 'Transcription fournie, OCR non évalué dans cette branche',
            ingestion=ingestion, failure=None if recovered else failure, previous_failure=failure if recovered else None,
            segmentation=audit, variants=summarize(measured))
    comparison = read(directory/'ocr/ocr-comparison.json', {})
    summary = dict(generated=datetime.now(timezone.utc).isoformat(),status=state,
        branches=branches,ocr_comparison=comparison,provenance=read(directory/'run.json'))
    output = directory/'report'
    output.mkdir(exist_ok=True)
    write(output/'summary.json', json.dumps(summary,ensure_ascii=False,indent=2))
    body = ['<h1>Benchmark Mancha 4</h1>', '<p>État : <b>'+html.escape(state['status'])+'</b></p>',
        '<p>Corpus réel. Jeu diagnostique connu : 40 cas ES et 10 traductions XL dépendantes, analysés séparément. Le banc appelle le service métier, sans test HTTP ni navigateur. Un score d’ancre ne garantit pas toutes les nuances du corrigé. Aucun taux d’erreur critique ou d’hallucination humaine n’est inventé.</p>']
    for name, branch in branches.items():
        body += [f'<h2>{name} : {branch["completed"]}/{planned} recherches</h2>', '<p>'+html.escape(branch['input'])+'</p>']
        if not branch['complete']:
            body.append('<p><b>Branche incomplète ou non exécutée : aucune conclusion générale.</b></p>')
        body.append('<pre>'+html.escape(json.dumps(dict(ingestion=branch['ingestion'],failure=branch['failure'],segmentation=branch['segmentation']),ensure_ascii=False,indent=2))+'</pre>')
        body.append('<table><tr><th>Groupe</th><th>Variante</th><th>N</th><th>Notées</th><th>Hit@1</th><th>Rappel@30</th><th>Rappel@5</th><th>Couverture@5</th><th>MRR@5</th><th>Médiane s</th><th>P95 s</th><th>Replis</th><th>Cache</th></tr>')
        for value in branch['variants']:
            cells = [value[k] for k in ['cohort','variant','n','scored',*METRICS,'median_seconds','p95_seconds','fallbacks','cached']]
            body.append('<tr>'+''.join('<td>'+html.escape('—' if v is None else f'{v:.3f}' if isinstance(v,float) else str(v))+'</td>' for v in cells)+'</tr>')
        body.append('</table>')
    body += ['<h2>Comparaison OCR</h2><p>Lecture visuelle historique ciblée de quatre zones, non certifiée. La conservation de termes n’est pas une CER/WER globale. Les rendus Qwen (1800 px) et Inkling (2400 px) diffèrent. Les échecs restent enregistrés.</p>',
        '<pre>'+html.escape(json.dumps(comparison,ensure_ascii=False,indent=2))+'</pre>',
        '<h2>Limites</h2><p>Les cas sans réponse sont exclus des métriques d’ancres, mais conservés pour examen. Les latences décrivent un passage séquentiel sur serveur partagé ; les caches sont comptés. Les moyennes sur très peu de cas sont fragiles. La transcription fournie contient des erreurs, du Markdown et des commentaires français absents du scan : cette branche ne prouve pas la fidélité OCR ni une qualité multilingue générale.</p>',
        '<h2>Extraits et jugements par question</h2>',*details]
    write(output/'benchmark.html', '<!doctype html><html lang="fr"><meta charset="utf-8"><title>Benchmark Mancha 4</title><style>body{font:16px system-ui;margin:32px;color:#193246}table{border-collapse:collapse;font-size:14px}td,th{padding:9px;border-bottom:1px solid #ccd;text-align:left}pre{white-space:pre-wrap}details{padding:12px;border-bottom:1px solid #ddd}</style>'+''.join(body)+'</html>')
