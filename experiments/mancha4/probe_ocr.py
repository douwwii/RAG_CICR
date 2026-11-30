"""Reproduit uniquement la page en échec et conserve la réponse brute."""
import sys,json,base64,subprocess,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT/'src'))
from ocr import client,OCRPage,save
OUT=Path(__file__).resolve().parent/'full-2026-11-30'
png=OUT/'visual'/'p05-production'
subprocess.run(['pdftoppm','-f','5','-l','5','-r','200','-scale-to','2400','-singlefile','-png',str(ROOT.parent/'Mancha 4.pdf'),str(png)],check=True)
transport=client();start=time.monotonic()
try:
 raw=transport._request('/api/chat',dict(model=transport.config.model_name,stream=False,think=False,format=OCRPage.model_json_schema(),options=dict(temperature=0,num_predict=16384),messages=[dict(role='system',content=(ROOT/'prompts/ocr/v1.txt').read_text()),dict(role='user',content='Page physique 5.',images=[base64.b64encode(png.with_suffix('.png').read_bytes()).decode()])]))
 save(OUT/'page5-raw.json',raw)
 result=dict(seconds=time.monotonic()-start,done=raw.get('done'),done_reason=raw.get('done_reason'),eval_count=raw.get('eval_count'),characters=len(raw.get('message',{}).get('content','')))
 try: OCRPage.model_validate_json(raw['message']['content']);result['schema_valid']=True
 except Exception as exc: result.update(schema_valid=False,error=str(exc))
except Exception as exc: result=dict(seconds=time.monotonic()-start,error=type(exc).__name__,message=str(exc))
save(OUT/'page5-diagnostic.json',result);print(json.dumps(result,ensure_ascii=False),flush=True)
