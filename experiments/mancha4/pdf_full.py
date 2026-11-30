"""Synthèse PDF du rapport consolidé ; détails et extraits dans le HTML."""
from pathlib import Path
import json,sys
from xml.sax.saxutils import escape
from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,TableStyle,PageBreak
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.pagesizes import A4,landscape
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'output/benchmarks/mancha4-2026-11-30'
def main():
 data=json.loads((OUT/'summary.json').read_text())
 pdfmetrics.registerFont(TTFont('Noto','/usr/share/fonts/google-noto/NotoSans-Regular.ttf'))
 styles=getSampleStyleSheet()
 for style in styles.byName.values(): style.fontName='Noto'
 styles['BodyText'].leading=15
 story=[]
 def p(text,style='BodyText'): story.append(Paragraph(text,styles[style]));story.append(Spacer(1,10))
 p('Mancha 4 - benchmark PARTIEL','Title')
 p('Arrêté à la demande de l’utilisateur : 8 recherches sur 250, deux questions simples seulement. Aucun résultat général de fiabilité ne peut être déduit de cet échantillon. Les variantes n’ont pas toutes les mêmes questions terminées.','Heading2')
 p('30 novembre 2026 | 80 pages | 40 cas espagnols + 10 traductions liées | 5 configurations')
 p('Le parcours complet depuis le scan échoue à l’OCR','Heading1')
 p('Inkling s’arrête sur la page 5 après quatre pages sauvegardées. Une reproduction isolée atteint 16 384 tokens, avec 129 933 espaces sur 130 347 caractères. La sortie est tronquée et le JSON invalide. Aucun document complet n’est publié par ce parcours.')
 p('Les résultats de recherche ci-dessous proviennent d’une branche de contrôle séparée utilisant la transcription fournie. Ils mesurent la segmentation cohérente Qwen, BGE-M3, Qdrant et la recherche du service web ; ils ne valident pas l’OCR. Les appels se font au service métier, sans test HTTP ni navigateur.')
 p('Segmentation réelle : six fenêtres validées et six en repli technique sur douze, après échec d’ancrage. 58 passages exacts conservés ; 20 tentatives Qwen, 808,52 secondes cumulées hors embeddings. Le classement est donc évalué avec ces replis effectifs.')
 p('Ce que mesure ce banc','Heading2')
 p('Comparaison : sémantique brute ; sémantique avec reformulation ; sémantique complète avec reranking ; hybride complète ; exacte brute. Le mode exact sur des questions naturelles est un contrôle diagnostique. Les questions sans réponse, les contradictions et les variantes multilingues n’ont pas été exécutées avant l’arrêt.')
 for cohort,label in [('ES','Résultats partiels : deux questions espagnoles'),('XL','10 traductions françaises et anglaises')]:
  if not any(r['cohort']==cohort for r in data['variants']): continue
  story.append(PageBreak());p(label,'Heading1')
  rows=[['Configuration','N','Hit@1','Rappel@30','Rappel@5','Couv.@5','MRR@5','Méd. s','P95 s','Replis','Cache']]
  for r in data['variants']:
   if r['cohort']!=cohort: continue
   rows.append([r['variant'],str(r['n'])]+[f"{100*r[k]:.1f}%" for k in ['hit1','anchor_recall30','anchor_recall5','coverage5']]+[f"{r[k]:.2f}" for k in ['mrr5','median_seconds','p95_seconds']]+[str(r['fallbacks']),str(r['cached'])])
  t=Table(rows,colWidths=[115,30,55,65,60,55,55,60,60,45,40],repeatRows=1)
  t.setStyle(TableStyle([('FONTNAME',(0,0),(-1,-1),'Noto'),('FONTSIZE',(0,0),(-1,-1),8),('BACKGROUND',(0,0),(-1,0),colors.HexColor('#dceef3')),('BOTTOMPADDING',(0,0),(-1,-1),12),('TOPPADDING',(0,0),(-1,-1),12),('LINEBELOW',(0,0),(-1,-1),.3,colors.lightgrey)]));story.append(t);story.append(Spacer(1,18))
  p('Hit@1 : première preuve au premier rang. Rappel@30 / @5 : groupes d’ancres retrouvés. Couverture@5 : tous les groupes requis. MRR@5 : inverse du rang de la première preuve. P95 descriptif uniquement ; deux observations au maximum ne permettent pas de caractériser la latence générale.')
  p('Les traductions XL réutilisent les mêmes situations et annotations : elles ne constituent pas dix cas indépendants. Les agrégats ES et XL restent séparés. Les temps décrivent un seul passage séquentiel, sur serveur partagé et modèles progressivement réchauffés ; ce n’est pas un test de charge.')
 story.append(PageBreak());p('Comparaison OCR : Qwen et lecture visuelle','Heading1')
 p('Zones sélectionnées avant consultation des sorties : pages physiques 7, 9, 19 et 29. La référence Codex est une lecture visuelle ciblée, imparfaite, non certifiée. Trois pages réussies (7, 9, 29) ; la sortie Qwen de la page 19 est tronquée et refusée. La conservation de termes critiques ne constitue pas une CER/WER globale. Rendus Qwen à 1800 px ; production Inkling à 2400 px : les écarts ne peuvent être attribués au modèle seul.')
 for r in data['ocr_comparison']['rows']:
  p(f"Page {r['page']} - {escape(r['model'])}",'Heading2')
  p('Préservés : '+escape(', '.join(r['critical_preserved']))+'. Manquants à la normalisation : '+escape(', '.join(r['critical_missing']) or 'aucun')+'.')
 p('Limites de la référence fournie','Heading2')
 p('La transcription contient des erreurs : page 7, « acudió a visitarme » devient « acudio a Víctima ». Page 19, le commentaire « photographie du suspect » ne découle pas du bulletin. Les recherches sur cette transcription ne prouvent donc pas la fidélité au scan.')
 story.append(PageBreak());p('Priorités techniques','Heading1')
 p('1. Rendre l’OCR robuste aux boucles et sorties tronquées, sans publier de texte incomplet. 2. Évaluer ensuite un import complet depuis le scan. 3. Choisir les étapes de recherche sur le compromis qualité / latence observé. 4. Faire relire les erreurs critiques et les cinq cas sans réponse avant toute conclusion de fiabilité générale.')
 p('Les résultats JSON et le rapport HTML associé conservent les extraits par question. Le jeu est diagnostique, connu et non aveugle ; une ancre retrouvée ne garantit pas toutes les nuances du corrigé. Aucun taux humain d’erreur critique ou d’hallucination n’est inventé.')
 def footer(canvas,doc):
  canvas.setFont('Noto',8);canvas.drawString(36,22,'Mancha 4 | Benchmark réel | 30 novembre 2026');canvas.drawRightString(805,22,str(doc.page))
 SimpleDocTemplate(str(OUT/'benchmark.pdf'),pagesize=landscape(A4),rightMargin=36,leftMargin=36,topMargin=32,bottomMargin=36).build(story,onFirstPage=footer,onLaterPages=footer)
if __name__=='__main__': main()
