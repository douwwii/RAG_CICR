"""Banc réel isolé, reprenable, sans modification des données applicatives."""
import sys, json, time, hashlib, shutil, statistics, subprocess, os
from pathlib import Path
from datetime import datetime, timezone
HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT/'src'))
sys.path.insert(0,str(HERE))
from run import score, aggregate, load_pages
from config import VectorStoreConfig
from web.index_config import WebIndexConfig, BGE_CONFIG
from web.service import WebService, OCR_WORKSPACE
from catalog import Catalog
from schemas import Dossier
from ocr import sidecar, save

REFERENCE = '--reference' in sys.argv
OUT=Path(os.environ.get('MANCHA4_OUTPUT_DIR', str(HERE/('full-reference-2026-11-30' if REFERENCE else 'full-2026-11-30')))).resolve()
OUT.mkdir(exist_ok=True)
CASE_PATH = HERE/'questions-full.json'
def write(name,value): save(OUT/name,value)
def log(value): print(time.strftime('%H:%M:%S'),value,flush=True)
def wait(service,job_id):
    previous=None
    while True:
        j=service.jobs.get(job_id)
        state=(j['status'],j['stage'])
        if state!=previous: log(state);previous=state
        if j['status'] in {'done','error','review'}: return j
        time.sleep(2)

def report(rows, manifest):
    write('progress.json', dict(completed=len(rows), planned=250,
          last_case=rows[-1]['id'] if rows else None,
          last_variant=rows[-1]['variant'] if rows else None))


def main():
    pdf=ROOT.parent/'Mancha 4.pdf'
    config=WebIndexConfig(embedding=BGE_CONFIG,fields=VectorStoreConfig(path=OUT/'qdrant',collection_name='mancha4_fields'),artifact_path=OUT/'artifacts',passage_collection='mancha4_pdf',coherent=True)
    with Catalog(OUT/'catalog.sqlite') as c:
        c.initialize();c.register(dossiers=[Dossier(dossier_id='MANCHA4-FULL',title='Mancha 4 benchmark isolé')])
    service=WebService(catalog_path=OUT/'catalog.sqlite',data_path=OUT/'files',index_config=config)
    manifest=dict(started=datetime.now(timezone.utc).isoformat(),pdf_sha256=hashlib.sha256(pdf.read_bytes()).hexdigest(),profile=config.model_dump(mode='json'),question_sha256=hashlib.sha256(CASE_PATH.read_bytes()).hexdigest(),ocr=('Transcription fournie : OCR non exécuté dans cette branche' if REFERENCE else 'Inkling brut, publication expérimentale non validée humainement'),variants=['semantic_raw','semantic_rewrite','semantic_full','hybrid_full','exact_raw'])
    manifest['input_mode']='provided_transcription_no_OCR' if REFERENCE else 'production_OCR'
    write('manifest.json',manifest)
    try:
        statefile=OUT/'document.json'
        if REFERENCE and not statefile.exists() and service.jobs.get('reference-import'):
            write('document.json',dict(job_id='reference-import',document_id='MANCHA4-REFERENCE'))
        if statefile.exists(): doc=json.loads(statefile.read_text())
        else:
            if REFERENCE:
                from schemas import DocumentMetadata
                _, pages = load_pages(ROOT.parent/'transcription.md')
                copied = OUT/'files'/'reference.pdf'
                shutil.copyfile(pdf, copied)
                prepared = [dict(page=n, transcription=text, observations='Transcription fournie, référence imparfaite') for n,text in pages.items()]
                save(sidecar(copied), dict(pages=prepared, approved=prepared, page_count=80, fingerprint='provided-transcription', model='provided-transcription-not-an-OCR-model', model_digest=hashlib.sha256((ROOT.parent/'transcription.md').read_bytes()).hexdigest(), revisions=[]))
                source=DocumentMetadata(document_id='MANCHA4-REFERENCE',dossier_id='MANCHA4-FULL',source_kind='pdf',source_path=str(copied.resolve()))
                with Catalog(OUT/'catalog.sqlite') as catalog: catalog.register(documents=[source])
                service.jobs.create('reference-import',source.document_id,'MANCHA4-FULL',hashlib.sha256(pdf.read_bytes()).hexdigest(),pdf.name)
                doc=dict(job_id='reference-import',document_id=source.document_id)
                service.jobs.update(doc['job_id'],status='queued',stage='Reprise contrôlée',error=None)
                service.executor.submit(service.process,doc['job_id'],source)
            else:
                submission=service.submit(OCR_WORKSPACE,pdf.name,pdf.read_bytes(),ocr=True)
                doc=dict(job_id=submission['job']['job_id'],document_id=submission['job']['document_id'])
            write('document.json',doc)
        job=wait(service,doc['job_id'])
        write('ingestion.json',job)
        if job['status']=='error':
            if REFERENCE:
                with Catalog(OUT/'catalog.sqlite',read_only=True) as catalog: source=catalog.get_document('MANCHA4-FULL',doc['document_id'])
                service.jobs.update(doc['job_id'],status='queued',stage='Reprise contrôlée',error=None)
                service.executor.submit(service.process,doc['job_id'],source)
            else:
                service.edit_ocr(job['dossier_id'],doc['document_id'],retry=True)
            job=wait(service,doc['job_id'])
        write('ingestion.json',job)
        if job['status']=='error': raise RuntimeError(job['error'])
        if job['status']=='review':
            service.edit_ocr(job['dossier_id'],doc['document_id'],publish=True,destination='MANCHA4-FULL')
            job=wait(service,doc['job_id'])
        write('ingestion.json',job)
        if job['status']!='done': raise RuntimeError(job.get('error'))
        cases=json.loads(CASE_PATH.read_text())['cases']
        last_candidates=[]
        retrieve_original=service.retrieve_candidates
        def traced_retrieve(*args,**kwargs):
            nonlocal last_candidates
            last_candidates=retrieve_original(*args,**kwargs)
            return last_candidates
        service.retrieve_candidates=traced_retrieve
        rows=json.loads((OUT/'results.json').read_text()) if (OUT/'results.json').exists() else []
        completed={(r['id'],r['variant']) for r in rows}
        for case in cases:
            question=case.get('question_es',case.get('question'))
            for variant in manifest['variants']:
                if (case['id'],variant) in completed: continue
                log(f"{case['id']} {variant}");start=time.monotonic()
                if variant.endswith('full'):
                    response=service.search_analysis('MANCHA4-FULL',question,mode=variant.split('_')[0])
                    candidates=None
                else:
                    if variant=='semantic_raw':
                        from unittest.mock import patch
                        with patch('web.service.rewrite_question',lambda client,q,embedder,**kw:q):
                            candidates=service.retrieve_candidates('MANCHA4-FULL',question)
                    else: candidates=service.retrieve_candidates('MANCHA4-FULL',question,mode='exact' if variant=='exact_raw' else 'semantic')
                    response=dict(results=candidates[:5])
                row=dict(candidates=last_candidates,id=case['id'],variant=variant,question=question,answerability=case['answerability'],seconds=round(time.monotonic()-start,3),metrics=score(response['results'],case),**response)
                if candidates is not None:
                    row['candidate_group_recall30']=None if case['answerability']=='not_in_corpus' else sum(__import__('run').group_found(candidates,g) for g in case['evidence_groups'])/len(case['evidence_groups'])
                rows.append(row);write('results.json',rows);report(rows,manifest)
        manifest['status']='complete';manifest['finished']=datetime.now(timezone.utc).isoformat();write('manifest.json',manifest);report(rows,manifest)
    finally: service.close()
if __name__=='__main__':
    try: main()
    except Exception as exc:
        write('failure.json',dict(error=type(exc).__name__,message=str(exc),time=datetime.now(timezone.utc).isoformat()))
        raise
