"""Rapport consolidé : sépare panne OCR, recherche aval et comparaison visuelle."""
import json,sys,statistics,html,re,math
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1]
sys.path.insert(0,str(HERE))
from run import normalize
REF=HERE/'full-reference-2026-11-30';OCR=HERE/'full-2026-11-30'

def load(path): return json.loads(path.read_text())
def page_evidence(hit, group, passages, artifact):
    passage = passages[hit['passage_id']]
    for alternative in group:
        for page in artifact['pages']:
            if page['page'] not in alternative['pages']:
                continue
            start = max(page['start'], passage['start'])
            end = min(page['end'], passage['end'])
            if start < end and normalize(alternative['quote']) in normalize(artifact['text'][start:end]):
                return True
    return False


def main():
    rows=load(REF/'results.json');cases={c['id']:c for c in load(HERE/'questions-full.json')['cases']}
    assert len({(r['id'],r['variant']) for r in rows}) == len(rows), 'Doublons'
    assert len(rows) == 250 or '--partial' in sys.argv, 'Utiliser --partial pour un banc interrompu'
    doc=load(REF/'document.json')['document_id'];artifact=load(REF/'artifacts'/(doc+'.json'))
    passages={p['passage_id']:p for p in artifact['passages']}
    assert all(p['text'] == artifact['text'][p['start']:p['end']] for p in passages.values()), 'Désalignement source'
    assert len(artifact['pages']) == 80, 'Pages manquantes'
    def found(hit, group): return page_evidence(hit, group, passages, artifact)
    for row in rows:
        case=cases[row['id']];groups=case['evidence_groups'];hits=row['results']
        if case['answerability']=='not_in_corpus': row['corrected_metrics']=None;continue
        ranks=[i for i,h in enumerate(hits,1) if any(found(h,g) for g in groups)]
        recovered=[any(found(h,g) for h in hits) for g in groups]
        available=[any(found(h,g) for h in row.get('candidates',[])) for g in groups]
        row['corrected_metrics']=dict(hit1=bool(ranks and ranks[0]==1),anchor_recall5=sum(recovered)/len(groups),coverage5=all(recovered),mrr5=1/ranks[0] if ranks else 0,anchor_recall30=sum(available)/len(groups))
    segmentation_audit=dict(window_status=dict(Counter(load(p)['document']['status'] for p in (REF/'artifacts/checkpoints').rglob('*.json'))),passages=len(passages),llm_attempts=len(artifact['segmentation']['attempts']),llm_seconds=sum(a['elapsed_seconds'] for a in artifact['segmentation']['attempts']),document_status=artifact['segmentation']['document']['status'])
    summaries=[]
    for cohort in ['ES','XL']:
        for variant in sorted({r['variant'] for r in rows}):
            selected=[r for r in rows if r['variant']==variant and r['id'].startswith(cohort)]
            if not selected: continue
            measured=[r['corrected_metrics'] for r in selected if r['corrected_metrics'] is not None]
            times=sorted(r['seconds'] for r in selected)
            summaries.append(dict(cohort=cohort,variant=variant,n=len(selected),scored=len(measured),**{k:sum(m[k] for m in measured)/len(measured) for k in ['hit1','anchor_recall5','coverage5','mrr5','anchor_recall30']},median_seconds=statistics.median(times),p95_seconds=times[max(0,math.ceil(.95*len(times))-1)],fallbacks=sum(r.get('reranking',{}).get('status')=='fallback' for r in selected),cached=sum(bool(r.get('reranking',{}).get('cached')) for r in selected),median_uncached_seconds=statistics.median([r['seconds'] for r in selected if not r.get('reranking',{}).get('cached')]) if any(not r.get('reranking',{}).get('cached') for r in selected) else None))
    data=dict(status='partial' if len(rows)<250 else 'complete',completed_searches=len(rows),planned_searches=250,variants=summaries,rows=rows)
    (REF/'corrected-results.json').write_text(json.dumps(data,ensure_ascii=False,indent=2))
    comparison=load(OCR/'ocr-comparison.json') if (OCR/'ocr-comparison.json').exists() else dict(rows=[])
    diagnostic=load(OCR/'page5-diagnostic.json') if (OCR/'page5-diagnostic.json').exists() else {}
    ingestion=load(REF/'ingestion.json')
    failed_ingestion=load(OCR/'ingestion.json')
    runlog=(HERE/'sequential.log').read_text().split('START full_pipeline.py')[-1]
    completion=re.search(r"(\d{2}:\d{2}:\d{2}) \('done',",runlog)
    if completion:
        start=datetime.fromisoformat(ingestion['created_at'].replace('Z','+00:00'))
        end=datetime.fromisoformat(start.date().isoformat()+'T'+completion.group(1)).replace(tzinfo=ZoneInfo('Europe/Paris'))
        ingestion['elapsed_seconds_approx']=(end-start).total_seconds()%86400
        ingestion['elapsed_note']='Durée observée avec reprise du banc pour métadonnées manquantes ; pas mesure pure de production.'
    table=''.join('<tr><td>'+html.escape(s['cohort'])+'</td><td>'+html.escape(s['variant'])+'</td>'+''.join(f'<td>{s[k]:.3f}</td>' for k in ['n','hit1','anchor_recall30','anchor_recall5','coverage5','mrr5','median_seconds','p95_seconds','fallbacks','cached'])+'</tr>' for s in summaries)
    def render_row(row):
        heading=html.escape(row['id']+' / '+row['variant']+' / '+row['question'])
        metadata=html.escape(json.dumps(dict(metrics=row['corrected_metrics'],seconds=row['seconds'],reranking=row.get('reranking'),assessment=row.get('assessment')),ensure_ascii=False,indent=2))
        excerpts=''.join('<p><b>p. '+str(hit.get('page_start'))+'–'+str(hit.get('page_end'))+'</b> '+html.escape(hit['text'])+'</p><p>'+html.escape(str(hit.get('relevance',''))+' '+str(hit.get('relevance_reason','')))+'</p>' for hit in row['results'])
        return '<details><summary>'+heading+'</summary><pre>'+metadata+'</pre>'+excerpts+'</details>'
    details=''.join(render_row(row) for row in rows)
    ocrtext=''.join('<h3>'+str(r['page'])+' — '+html.escape(r['model'])+'</h3><p>Termes préservés : '+html.escape(', '.join(r['critical_preserved']))+'</p><p>Termes absents à la normalisation : '+html.escape(', '.join(r['critical_missing']))+'</p><details><summary>Lecture visuelle et sortie OCR</summary><p>'+html.escape(r['reference'])+'</p><pre>'+html.escape(r['full_output'])+'</pre></details>' for r in comparison['rows'])
    content='''<!doctype html><html lang="fr"><meta charset="utf-8"><title>Benchmark Mancha 4</title><style>body{font:16px system-ui;max-width:1350px;margin:36px auto;padding:24px;color:#193246}h1,h2{color:#155e75}table{border-collapse:collapse;width:100%;font-size:14px}td,th{padding:10px;border-bottom:1px solid #ccd;text-align:left}pre{white-space:pre-wrap}details{padding:10px;border-bottom:1px solid #ddd}.failure{background:#fff0e8;padding:20px;border-left:5px solid #b54c20}</style><h1>Mancha 4 — efficacité du pipeline réel</h1><div class="failure"><b>BENCHMARK PARTIEL, arrêté à la demande de l’utilisateur.</b> Seulement 8 recherches terminées sur 250 prévues, portant sur deux questions simples. Aucune conclusion générale sur la qualité, les contradictions, les absences de réponse ou le multilingue. Les variantes ne sont pas toutes évaluées sur les mêmes deux questions.</div><p>30 novembre 2026 — PDF original de 80 pages. 40 cas espagnols annotés et 10 traductions liées (XL), non indépendantes. 5 configurations, 250 recherches prévues.</p><div class="failure"><b>Parcours complet depuis le scan : échec.</b> L’OCR de production Inkling s’est arrêté sur la page 5, après quatre pages sauvegardées. Aucun succès d’import complet ne peut être annoncé. Le diagnostic ci-dessous conserve la reproduction isolée.</div><pre>'''+html.escape(json.dumps(diagnostic,ensure_ascii=False,indent=2))+'''</pre><h2>Recherche aval depuis la transcription fournie</h2><p>Ces résultats utilisent une branche séparée : transcription existante → publication expérimentale → segmentation cohérente Qwen → subdivisions tokenizer BGE-M3 → index Qdrant isolé → service de recherche réel. Ils ne valident pas l’OCR. Les variantes brutes désactivent explicitement certaines étapes pour mesurer leur apport. Le mode exact sur des questions naturelles est un contrôle, pas son usage recommandé.</p><table><tr><th>Groupe</th><th>Variante</th><th>N</th><th>Hit@1</th><th>Rappel@30</th><th>Rappel@5</th><th>Couverture@5</th><th>MRR@5</th><th>Médiane s</th><th>P95 s</th><th>Replis</th><th>Cache</th></tr>'''+table+'''</table><p>Rappel = fraction des groupes d’ancres obligatoires retrouvés ; couverture = toutes les ancres requises. Le calcul final vérifie la citation sur la bonne page physique, y compris pour les passages couvrant plusieurs pages. Les questions sans réponse n’ont pas été exécutées avant l’arrêt.</p><h2>Segmentation observée</h2><p>12 fenêtres : six validées et six en repli technique après échec d’ancrage des propositions Qwen. 58 passages exacts conservés. 20 tentatives LLM, durée cumulée observée 808,52 secondes (hors embeddings). La segmentation n’est donc pas entièrement thématique.</p><h2>Comparaison OCR Qwen / lecture visuelle de Codex</h2><p>Quatre zones choisies avant consultation des sorties. Lecture visuelle imparfaite, sans vérité terrain certifiée. La présence de termes critiques n’est pas un taux d’exactitude global. Qwen utilise des rendus 1800 px ; Inkling utilise 2400 px. Les pages d’échantillon ne sont pas disponibles pour Inkling après l’échec initial. Qwen réussit les pages 7, 9 et 29 ; la sortie de la page 19 est tronquée et refusée.</p>'''+ocrtext+'''<h2>Limites et interprétation</h2><ul><li>Jeu diagnostique connu, non aveugle ; traductions dépendantes à lire séparément.</li><li>Une ancre retrouvée ne garantit pas toutes les réserves du corrigé. Aucun taux d’erreur critique ou d’hallucination humaine n’est inventé.</li><li>La transcription de contrôle contient aussi des commentaires français et du Markdown, absents du scan : le test entre langues est donc imparfait.</li><li>La transcription fournie comporte des erreurs : p. 7, « acudio a Víctima » diffère de la lecture visuelle « acudió a visitarme » ; p. 19, le commentaire « photographie du suspect » ne découle pas du bulletin de recherche. Ce texte de contrôle est une référence imparfaite.</li><li>Les réponses servies par le cache du reranker sont comptées séparément ; les données JSON donnent aussi la médiane sans cache.</li><li>Les latences sont celles d’un passage séquentiel sur un serveur partagé et un modèle progressivement réchauffé. Pas de test de charge ni d’intervalle de confiance.</li><li>Aucun dossier applicatif, index actif ou prompt de production n’a été modifié. Le chemin HTTP et le navigateur ne sont pas exercés : le banc appelle le service métier réel.</li></ul><h2>Extraits et résultats par question</h2>'''+details+'</html>'
    output=ROOT/'output'/'benchmarks'/'mancha4-2026-11-30';output.mkdir(parents=True,exist_ok=True)
    (output/'benchmark.html').write_text(content)
    (output/'summary.json').write_text(json.dumps(dict(status='partial' if len(rows)<250 else 'complete',completed_searches=len(rows),planned_searches=250,variants=summaries,ocr_diagnostic=diagnostic,ocr_comparison=comparison,segmentation=segmentation_audit,ingestion=ingestion,failed_ingestion=failed_ingestion,ocr_failures=load(OCR/'qwen-ocr-failures.json'),provenance=load(OCR/'provenance.json')),ensure_ascii=False,indent=2))
    print(output/'benchmark.html')
if __name__=='__main__': main()
