# Sources et mesures

Révisé le 3 décembre 2026. Cet index relie la documentation courante, les bancs de mesure encore exécutables et les décisions issues des mesures passées.

## Documentation courante

| Question | Source de référence |
|---|---|
| Quel est le projet et par où commencer ? | [README](../README.md), [consignes agents](../AGENTS.md), [entrée Claude Code](../CLAUDE.md) |
| Comment installer, lancer et exploiter l'application ? | [Guide d'exploitation](../README-web.md) |
| Quels composants et contrats préserver ? | [Architecture](Architecture.md) et ses renvois vers le code |
| Quel profil une session charge-t-elle ? | Manifeste local `web_data/active_index.json`, puis `GET /api/health` |
| Quelles consignes LLM sont actives ? | [Prompts actifs](../README-web.md#prompts-actifs) |
| Que vérifient les tests ? | [Vérifications du README](../README.md#vérifications), puis le test du composant concerné |

En cas de contradiction, le code, le manifeste de la session et les instructions de l'utilisateur priment sur la documentation ; corriger ou signaler l'écart.

## Bancs de mesure

| Banc | Portée et limites |
|---|---|
| [Multilingue](../experiments/multilingual/RESULTATS.md) | Résultats du 25 novembre 2026 : quatre textes fictifs, huit questions, segmentation et recherche isolées. Ne valide ni l'extraction de PDF arabes ni les scans. |
| [Mancha 4](../experiments/mancha4/README.md) | Transcription espagnole de 80 pages, 40 questions annotées, recherche BGE-M3 seule ou avec reformulation V5 et reranking V3. Découpage technique : ne teste pas l'ingestion web. Un [jeu de 10 questions](../experiments/mancha4/diagnostic/README.md) sert à l'évaluation manuelle dans l'application. |
| [Fonctionnel Coblence](../experiments/fonctionnel/koblenz/README.md) | Session du 7 décembre 2026 (commit `da0234f`, BGE-M3, Qwen `qwen3.8:27b-mlx`, Inkling `inkling-2-mini`) selon le [protocole fonctionnel](../experiments/fonctionnel/README.md) : 129 tests sur l'application en marche, 10 rapports d'audience réels en anglais, 43 questions, rapport `output/pdf/benchmark-fonctionnel-koblenz.pdf`. Import non fonctionnel (3 pièces sur 10 en échec, celles qui contiennent un guillemet droit) ; recherche, reranking, analyse, vue d'ensemble, chronologie et OCR avec réserves ; carnet, noms, langues et gestion fonctionnels. Référence et notation produites par un modèle, sans relecture humaine ; 7 pièces sur 10 indexées. |
| [Reranking](../experiments/reranking/README.md) | Corpus fictif adversarial de 128 passages et 24 questions. Importe la reformulation et le reranking courants ; isoler les sorties d'une série avant d'en lancer une autre. |

Les rapports PDF de Mancha 4 sont versionnés dans `output/pdf/`. Les autres sorties (`results/`, journaux, séries locales) sont ignorées par Git : un clone ne les contient pas.

## Décisions issues des mesures passées

Les protocoles, scripts et rapports complets de ces mesures ont été retirés du dépôt le 3 décembre 2026. Ils restent consultables dans le commit `7cb94a4` (`wiki/history/`, `experiments/`). Tous portent sur de petits corpus fictifs et ne valent pas validation générale.

| Date | Mesure | Résultat et décision |
|---|---|---|
| 23 nov. 2026 | Encodeur et préparation, 60 questions, 24 configurations | BGE-M3 avec contexte de la personne et passages cohérents : 59/60 premiers résultats complets et 60/60 couvertures à cinq avec reformulation, contre 51/60 et 59/60 pour MiniLM. **Choix de BGE-M3 et de la préparation contexte + cohérent.** Coût : environ 95 ms par requête sur CPU et 2,5 Gio de RAM. |
| 23 nov. 2026 | Reformulation V1 et V4 avec MiniLM, 40 questions | Gain faible (8/40 sans reformulation, 10/40 avec). La reformulation est conservée avec repli sur la question originale ; le prompt V5 actuel n'a pas été mesuré isolément. |
| 24 nov. 2026 | Reranking Qwen (prompt V2), 24 questions | Premier résultat utile 20/20 contre 4/20 pour le cosinus seul. **Choix de 30 candidats par défaut.** Le diagnostic global de contradiction échoue (0/3) : il ne faut pas s'y fier. |
| nov. 2026 | Segmentation Qwen : blocs numérotés, bornes, texte brut | Essais qualitatifs sur trois textes fictifs : un changement de consigne a fait perdre un bloc (12 sur 13). **Décision : contrôler la couverture par programme et garder le texte de la source** ; les titres générés restent des propositions. |
| 30 nov. 2026 | Mancha 4, pipeline complet avec OCR réel | Arrêté après 8 recherches sur 250 : aucun résultat exploitable. A révélé une génération en boucle d'Inkling en sortie JSON, d'où le prompt OCR V3 en sections de texte. |
| 8 déc. 2026 | Mot exact sur le PDF Coblence complet (1 337 pages, 4 350 512 caractères extraits par pypdf, artefact synthétique de 3 118 passages, 14,5 Mo), processus Python local, hors HTTP, commit de la branche du mot exact | Repli du texte 0,14 s et lecture JSON 0,08 s une fois par version du fichier ; recherche 2 à 75 ms par terme (`the` : 43 940 occurrences), 10 à 160 ms avec la pagination. Totaux égaux à un comptage naïf pour les mots simples ; les écarts sur les expressions viennent des tolérances voulues (`Al Gharib`, `Al-⏎Gharib`, formes de présentation arabes). Termes distinctifs d’une question de 18 mots : 0,47 s. **Pas d’index supplémentaire.** L’ancienne relecture de l’artefact coûtait environ 0,08 s par candidat : **cache par version de fichier.** |
| 8 déc. 2026 | Sens + mot exact sur le banc Koblenz (`experiments/fonctionnel/koblenz/reference/questions.json`, 7 rapports importés sur 10, 324 passages, BGE-M3 contexte + cohérent), 36 questions en anglais, 37 groupes de preuves atteignables ; Qwen injoignable, donc question d’origine sans reformulation ni reranking. Canal sémantique : top 100 du serveur ; canal lexical et fusion recalculés hors ligne, identiques au code livré | Rang de la première ancre par groupe, dans les 5 / 10 / 30 premiers : sens seul 24 / 29 / 34 ; ancienne fusion (termes à moins de 5 % des passages, RRF k = 60) 23 / 30 / 35 ; BM25 + RRF k = 60 24 / 31 / 35 avec une perte (rang 1 → 36) ; **BM25 + moyenne des scores normalisés 26 / 32 / 36, aucune perte** (M03 : 86 et 96 → 26 et 19). Poids du sens : 0,4 perd un groupe des 30 premiers, 0,5 en fait entrer deux, 0,6 un seul, 0,7 et 0,8 aucun ; k1 et b sans effet notable. Questions en français et en arabe (7 groupes) : aucune perte. BM25 sur l’artefact synthétique de 3 118 passages : 0,41 s par question. **Choix de BM25 standard et d’un poids de 0,5.** Petit jeu, sans Qwen : la reformulation et le reranking restent à mesurer. |
| 8 déc. 2026 | Banc fonctionnel Coblence, seconde passe (`--passe apres-correctifs`, branche `amelioration-rag`, commit `8afd107`, Qwen `qwen3.8:27b-mlx`), à corpus égal : les 7 pièces de la session du 7 décembre. Notes des questions générales données par un modèle, sans relecture humaine. | Questions générales : moyenne 1,67/2 contre 0,5 (seuil 1,5), aucune absence affirmée à tort contre trois, 38 à 51 s par réponse contre 11 à 19 s. Analyse documentaire : 28 constats attendus sur 31 retrouvés, comme avant, aucun relégué ; 131 constats « directs » et 43 « connexes » sur 174, tri trop indulgent (AN01 : environ 19 directs pertinents sur 47, estimation à la lecture). Recherche avec reclassement sur 5 questions en écart : « Sens + mot exact » gagne un groupe de preuves (M03, rang 5) et n'en perd aucun ; L01 reste en échec (passage au rang 37, hors des 30 candidats). Import : rapports 2, 15 et 29 réimportés, 10 pièces indexées sur 10 ; replis restants issus des points de reprise du 7 décembre (rapport 2 : 1 fenêtre, rapport 15 : 4). |
| 9 déc. 2026 | Découpage PDF par points de coupe (`src/cut_segmentation.py`, consigne `cuts-v1`, Qwen `qwen3.8:27b-mlx`, branche `amelioration-rag`), hors application, sur les textes du banc Coblence. A : les 19 fenêtres dont les deux recopies avaient été refusées (rapports du banc et document entier). B : rapports 2 et 15 redécoupés en entier par la méthode `cuts`, comparés aux passages publiés par recopie. Durées de recopie relevées dans les traces d'import, pas remesurées ; cohérence thématique des coupes non notée. Script et sorties : `output/benchmarks/koblenz-2026-12-07/decoupage-par-coupes/`. | A : 19 fenêtres sur 19 découpées, texte couvert en entier, 9 à 19 s par fenêtre (médiane 11,6 s, 249 jetons écrits) contre 68 s et 3 979 jetons pour les deux recopies refusées. B : rapport 2 (20 617 caractères) 31 s contre 283 s, 17 passages contre 23 ; rapport 15 (135 914 caractères) 273 s contre 1 268 s, 140 passages contre 127, aucun repli contre un. Taille médiane des passages 841 à 992 caractères contre 728 à 907 ; 77 frontières identiques sur 155 et 101 à moins de 200 caractères d'une frontière de la recopie. **Secours par coupes actif par défaut ; la méthode principale reste la recopie** tant que la recherche n'a pas été mesurée sur un index découpé par coupes (`SPOC_SEGMENTATION=cuts`). |

## Limites connues

- Mancha 4 attend `../transcription.md` depuis la racine du projet. Cette source extérieure n'est pas versionnée ; ses droits de diffusion ne sont pas établis.
- Les révisions de modèles sont épinglées ; les dépendances Python sont déclarées par plages. Un changement d'environnement peut nécessiter une nouvelle génération d'index.
- La qualité sur de grands corpus, les translittérations, les PDF complexes et les documents longs réels n'est démontrée ni par les tests à modèles simulés ni par ces petits corpus.
- Aucune mesure ne couvre le mode Général, l'analyse documentaire ni la traduction.
- La chronologie des mentions datées n'est pas mesurée : le taux d'oubli du modèle est inconnu, et la couverture compte les sections lues, pas les dates manquées.
