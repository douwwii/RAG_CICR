# Banc fonctionnel — rapports d’audience de Coblence

Application du [protocole](../README.md) à un document public : les 58 rapports de suivi du procès d’Anwar Raslan et Eyad Al-Gharib (Syria Justice and Accountability Centre), en anglais, avec quelques termes arabes et allemands.

## Document et corpus

- Source : `output/benchmarks/koblenz-2026-12-07/source/cumulative-english-reports.pdf`, 1 337 pages, 4,35 millions de caractères extraits, SHA-256 `1284f7be4418edf926b653bbaae7af8f4b3d1c682776ccd9afba14f926e3fe0c`. Non versionnée.
- Le document dépasse les limites d’import : il est découpé par rapport, sur l’en-tête « Trial Monitoring Report N ».
- Sélection, fixée avant lecture des contenus : rapports 1 et 2 (pilote), puis tous les rapports dont le numéro vaut 1 modulo 7. Dix pièces, 193 pages, 626 405 caractères ; détail dans [corpus.json](corpus.json).
- Pièces auxiliaires : rapport 48 en texte brut (17 682 caractères) ; pages 19 à 21 du document rastérisées à 200 DPI pour l’OCR.
- Annotation exhaustive pour la chronologie et les noms : rapports 1, 2 et 43.
- Langue majoritaire du dossier : `en`.

## Session du 7 décembre 2026

- Code : commit `da0234f`, arbre propre. Tests unitaires : 340 réussis. Contrôle i18n : 783 libellés.
- Profil : `BAAI/bge-m3`, préparation `contexte_coherent`, 30 candidats. Qwen `qwen3.8:27b-mlx`, Inkling `inkling-2-mini:26b-a5b-nvfp4`.
- Dossier préexistant `DOS-da14020a-b43a-423b-88e8-99ef7f8c81a0` : hors périmètre, à ne pas toucher.
- Sauvegardes : `output/benchmarks/koblenz-2026-12-07/backup/`.
- Dossier du banc : `DOS-4b3c70a4-8b53-4457-81a9-97b3a3c97582` (« BENCH koblenz 2026-12-07 », `en`). État et durées : `output/benchmarks/koblenz-2026-12-07/ingestion.json`.
- Pilote : rapport 1 indexé (24 passages), avec l’avertissement « Découpage thématique indisponible » : la première fenêtre a été refusée deux fois (ancrage `fidelity`). Rapport 2 en erreur deux fois sur la même fenêtre (5 970/20 617 caractères, environ 190 s chacune) : « Qwen interrompu », alors que Qwen restait joignable. Import du reste suspendu.
- Ingestion complète terminée à 20 h 18 : 7 pièces indexées sur 10, dont 3 avec découpage thématique (22, 50, 57) et 4 en extraits techniques (1, 8, 36, 43). Rapports 2, 15 et 29 en erreur : exactement les pièces contenant un guillemet droit (prédiction confirmée 3 sur 3).
- Tests (`run.py`, puis `run.py --reprendre` de 20 h 25 à 21 h 40 ; questions générales rejouées à 21 h 41, Qwen au repos, la première passe en erreur 400 étant conservée dans `runs/premiere-passe/`) : 96 réussis, 13 partiels, 8 échecs, 12 non testés sur 129.
- Verdicts : import non fonctionnel ; recherche, reranking, analyse documentaire, vue d'ensemble, chronologie, OCR et services avec réserves ; noms, carnet, langues et gestion fonctionnels. Recherche complète sur 29 questions mesurables : Hit@1 86 %, rappel@5 86 %, couverture@5 83 % (rapide seule : 62 %, 66 %, 55 %).
- Notes et vérifications par lecture : `runs/jugements.json` et `runs/verifications/` (défauts, écarts de recherche, mentions et noms reclassés, erreurs OCR, constats d'analyse). Échantillon à relire par une personne : section 07 du rapport.
- Rapport : généré depuis `results.json` par `report.py` sans option ; le fichier `output/pdf/benchmark-fonctionnel-koblenz.pdf` décrit désormais la passe du 9 décembre, et une copie du rapport du 7 décembre est gardée sous `output/pdf/benchmark-fonctionnel-koblenz-2026-12-07.pdf`.

## Passe du 8 décembre 2026 (après correctifs)

- Code : branche `amelioration-rag`, commit `8afd107`. Preuves dans `output/benchmarks/koblenz-2026-12-07/runs-apres-correctifs/`, sans toucher à `runs/`.
- À corpus égal (7 pièces), tests rejoués : `GEN-Q-G01` à `G06`, `ANA-AN01` à `AN04`, `REC-Q-M02`, `M03`, `M04`, `L01`, `E03`. Les autres blocs n'ont pas été rejoués.
- Questions générales : moyenne 1,67/2 (0,5 le 7 décembre), aucune absence affirmée à tort. Notes dans `runs-apres-correctifs/jugements.json`, données par un modèle.
- Analyse documentaire : rappel inchangé (28/31) ; 131 constats directs et 43 connexes sur 174, aucun constat attendu relégué. Précision des constats directs non jugée en entier.
- Recherche : mode « Sens » inchangé ; « Sens + mot exact » mesuré hors banc sur les cinq questions en écart (un groupe de preuves gagné, aucun perdu).
- Import : rapports 2, 15 et 29 réimportés ensuite, 10 pièces indexées. Les fenêtres en repli restantes viennent des points de reprise du 7 décembre (`IMP-reimport-suivi.json`).

## Passe complète des 8 et 9 décembre 2026

- Code : branche `amelioration-rag`, commit `8c6b9b8` ; analyses `ANA-AN01` à `AN04`, chaîne `OCR-01` à `OCR-04` et `GES-06` rejouées le 9 décembre sur `9338134`. Preuves dans `output/benchmarks/koblenz-2026-12-07/runs-complete-2026-12-08/`, agrégat `results-complete-2026-12-08.json`.
- Corpus : 10 pièces indexées sur 10 ; le rapport 15 garde une fenêtre en extraits techniques. Réglage : 30 candidats.
- Incident : le document entier, accepté depuis le relèvement des limites, a occupé la file des imports environ 11 heures, puis le tunnel est tombé. Les 74 enregistrements faussés sont conservés dans `runs-complete-2026-12-08/tunnel-coupe/` et ont été rejoués ; `IMP-01` n’envoie plus ce document.
- Tests : 110 réussis, 14 partiels, 2 échecs, 3 non testés sur 129. Aucune fonctionnalité non fonctionnelle ; import, recherche, reranking, analyse documentaire, chronologie, OCR et services avec réserves.
- Recherche complète sur 38 questions : Hit@1 84 %, rappel@5 89 %, couverture@5 84 % (rapide seule : 58 %, 68 %, 61 %). Échecs : `M03` et `L01`.
- Analyse documentaire : précision des constats directs 0,80, rappel 30 sur 31 ; questions générales 1,5/2 ; chronologie 0,68 de précision et 0,96 de rappel ; noms 0,94 et 86 personnes sur 86.
- Notes et vérifications : `runs-complete-2026-12-08/jugements.json` et `verifications/` (`changements.json`, `defauts.json`, jugements d’analyse, mesures de la relecture et des 50 candidats).
- Rapport : `report.py experiments/fonctionnel/koblenz --passe complete-2026-12-08` le régénère ; le PDF versionné décrit désormais la passe finale ci-dessous.

## Passe finale et jeu inédit du 9 décembre 2026

But : dire si l’outil est assez fiable pour un enquêteur, sans s’appuyer sur les seules questions qui ont servi au réglage.

- Passe finale : les 129 tests rejoués d’un seul tenant sur le commit `50d4cf7`. Preuves dans `runs-finale-2026-12-09/`, agrégat `results-finale-2026-12-09.json`. 109 réussis, 14 partiels, 3 échecs (`M03`, `L01`, `G02`), 3 non testés.
- Stabilité : les 43 questions de recherche retrouvent leurs preuves aux mêmes rangs qu’à la passe complète. Les analyses et les réponses générales changent d’une exécution à l’autre : précision des constats directs 0,81 (84 sur 104), questions générales 1,33/2 avec une erreur critique sur `G02`.
- Jeu inédit : [`reference-inedite/`](reference-inedite/) contient 14 questions de recherche (`H01` à `H14`), 4 analyses (`HA01` à `HA04`) et 4 questions générales (`HG01` à `HG04`), rédigées sans voir les sorties de l’outil. Preuves dans `runs-inedit-2026-12-09/`, agrégat `results-inedit-2026-12-09.json`.
- Résultats du jeu inédit : recherche avec analyse Hit@1 12 sur 12, rappel@5 97 % ; analyse documentaire 27 constats attendus sur 32 mais 76 constats directs justes sur 134 (0,57), dont 31 sur 78 pour `HA04` ; questions générales 1,5/2.
- Modes récents (`runs-inedit-2026-12-09/verifications/modes-recents.py` et `.json`) : mot exact conforme au comptage de contrôle sur 12 termes ; sens + mot exact Hit@1 11 sur 12 ; analyse rapide 13 constats attendus sur 32.
- Avis d’aptitude, défauts `D15` à `D18` et limites : `runs-finale-2026-12-09/verifications/defauts.json`. Outil de recherche et de repérage avec vérification à la source ; pas de synthèse autonome.
- Rapport : `output/pdf/benchmark-fonctionnel-koblenz.pdf`, généré avec `report.py experiments/fonctionnel/koblenz --passe finale-2026-12-09 --inedit inedit-2026-12-09`. Il contient l’avis d’aptitude, l’avant et l’après, le jeu inédit et, en annexe, toutes les questions posées avec leurs résultats.

## Rejeu

```bash
.venv/bin/python -B experiments/fonctionnel/prepare.py experiments/fonctionnel/koblenz/corpus.config.json
.venv/bin/python -B experiments/fonctionnel/validate.py experiments/fonctionnel/koblenz
.venv/bin/python -B experiments/fonctionnel/ingest.py experiments/fonctionnel/koblenz
.venv/bin/python -B experiments/fonctionnel/run.py experiments/fonctionnel/koblenz
.venv/bin/python -B experiments/fonctionnel/report.py experiments/fonctionnel/koblenz
```

Une nouvelle passe sur le même corpus s'écrit à part : ajouter `--passe NOM` à `run.py` (preuves dans `runs-NOM/`, agrégat dans `results-NOM.json`). Le jeu inédit se rejoue avec `--passe NOM --reference reference-inedite` et les identifiants `REC-Q-H…`, `ANA-HA…`, `GEN-Q-HG…`.
