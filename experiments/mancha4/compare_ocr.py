"""Comparaison diagnostique de zones lues visuellement avant consultation des sorties OCR."""
import sys,json,time,base64,unicodedata,re,os,hashlib,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent;ROOT=HERE.parents[1]
sys.path.insert(0,str(ROOT/'src'))
from ocr import OCRPage,save
from ollama_client import OllamaClient
from config import OllamaConfig
OUT=Path(os.environ.get('MANCHA4_OUTPUT_DIR', str(HERE/'full-2026-11-30'))).resolve()
SAMPLES=[
 dict(page=7,zone='Début du récit, jusqu’à la première heure',reference='Yo Margarita Ruiz Ahumada es mi deseo manifestar que soy abuela del Ciudadano Axel Mauricio Martínez Mancha quien acudió a visitarme a mi domicilio el día 27 de diciembre del año 2022, eso fue a las 10:00 horas aproximadamente',critical=['Margarita Ruiz Ahumada','27 de diciembre','2022','10:00']),
 dict(page=9,zone='Réserve en bas de page sur le profil Facebook',reference='en ningún momento la Señorita que me atendió en el hotel Montecarlo me dio el nombre de Paola Leyva como la mujer que acompañaba a mi nieto',critical=['en ningún momento','Paola Leyva','Montecarlo']),
 dict(page=19,zone='Résumé de faits du bulletin',reference='EL DÍA 27/12/2022, AXEL MAURICIO MARTINEZ MANCHA, FUE VISTO(A) POR ÚLTIMA VEZ EN EL MUNICIPIO DE ALTAMIRA, TAMAULIPAS, SIN QUE HASTA EL MOMENTO SE TENGA NOTICIA DE SU PARADERO, POR LO QUE SE CONSIDERA QUE PUEDE SER VÍCTIMA DE UN DELITO.',critical=['27/12/2022','ALTAMIRA','PUEDE SER VÍCTIMA']),
 dict(page=29,zone='Premier paragraphe : périmètre de la demande vidéo',reference='calle Guadalupe Victoria número 600, en la colonia Adolfo López Mateos en Altamira, Tamaulipas, videograbaciones de fecha 27 de diciembre del año 2022, en un horario comprendido de 24 horas.',critical=['Guadalupe Victoria','600','27 de diciembre','2022','24 horas'])]

def norm(text):
 return ' '.join(re.findall(r'\w+', ''.join(c for c in unicodedata.normalize('NFKD',text.casefold()) if not unicodedata.combining(c))))
def main():
 OUT.mkdir(parents=True,exist_ok=True)
 save(OUT/'visual-reference.json',dict(method='Lecture directe par Codex des rendus à 1800 px, avant consultation des sorties. Extraits ciblés, pas transcription intégrale ni vérité certifiée. Ponctuation et accents peuvent être ambigus.',samples=SAMPLES))
 client=OllamaClient(OllamaConfig(base_url=os.environ.get('SPOC_OLLAMA_URL','http://127.0.0.1:11435'),model_name=os.environ.get('SPOC_OLLAMA_MODEL','qwen3.8:27b-mlx'),timeout_seconds=600,num_predict=16384,think=False))
 digest=client.installed_models()[client.config.model_name]
 prompt=(ROOT/'prompts/ocr/v1.txt').read_text()
 rows=[]; failures=[]
 for sample in SAMPLES:
  if '--page29-only' in sys.argv and sample['page'] != 29: continue
  number=sample['page']; target=OUT/f'qwen-ocr-p{number:02}.json'
  image_path=OUT/'visual'/f'p{number:02}.png';image_path.parent.mkdir(exist_ok=True)
  key=hashlib.sha256(json.dumps([hashlib.sha256((ROOT.parent/'Mancha 4.pdf').read_bytes()).hexdigest(),number,digest,prompt,'1800px',client.config.model_dump()],sort_keys=True).encode()).hexdigest()
  try:
   cached=json.loads(target.read_text()) if target.exists() else None
   if cached and cached.get('fingerprint') == key:
    output=cached
    if output.get('status')=='error': raise ValueError(output['error'])
   else:
    subprocess.run(['pdftoppm','-f',str(number),'-l',str(number),'-scale-to','1800','-singlefile','-png',str(ROOT.parent/'Mancha 4.pdf'),str(image_path.with_suffix(''))],check=True,timeout=120,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    start=time.monotonic()
    response=client._request('/api/chat',dict(model=client.config.model_name,stream=False,think=False,format=OCRPage.model_json_schema(),options=dict(temperature=0,num_predict=16384),messages=[dict(role='system',content=prompt),dict(role='user',content=f'Page physique {number}.',images=[base64.b64encode(image_path.read_bytes()).decode()])]))
    save(OUT/f'qwen-ocr-p{number:02}-raw.json',response)
    if response.get('done') is not True or response.get('done_reason')=='length': raise ValueError('OCR Qwen tronqué')
    parsed=OCRPage.model_validate_json(response['message']['content'])
    output=dict(page=number,model=client.config.model_name,digest=digest,seconds=time.monotonic()-start,fingerprint=key,status='complete',**parsed.model_dump());save(target,output)
   inkpages=[]
   if (OUT/'document.json').exists():
    doc=json.loads((OUT/'document.json').read_text()); inkpages=json.loads((OUT/'files'/(doc['document_id']+'.ocr.json')).read_text())['pages']
   ink=next((p for p in inkpages if p['page']==number),None)
   for model,text in ([('Inkling',ink['transcription'])] if ink else [])+[('Qwen',output['transcription'])]:
    found=[term for term in sample['critical'] if norm(term) in norm(text)]
    rows.append(dict(page=number,model=model,zone=sample['zone'],critical_preserved=found,critical_missing=[t for t in sample['critical'] if t not in found],reference=sample['reference'],full_output=text))
  except Exception as exc:
   failures.append(dict(page=number,error=str(exc)))
   save(target,dict(page=number,status='error',fingerprint=key,error=str(exc)))
  save(OUT/'ocr-comparison.json',dict(reference='Lecture visuelle ciblée imparfaite ; pas de CER/WER globale.',rows=rows,failures=failures))
  print('OCR comparison',number,'error' if failures and failures[-1]['page']==number else 'complete',flush=True)
 return 1 if failures else 0
if __name__=='__main__': sys.exit(main())
