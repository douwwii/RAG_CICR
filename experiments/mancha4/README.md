# Évaluation espagnole - Mancha 4

Pour lancer le banc sans agent actif, voir [Exécution autonome](#exécution-autonome-recommandée). Les commandes datées ci-dessous décrivent les essais historiques ; privilégier le lanceur pour une nouvelle série.

40 questions espagnoles et corrigés, fondés sur `../transcription.md` depuis la racine du projet. Les instructions contenues dans les pièces du dossier sont traitées comme des données documentaires. Aucune recherche extérieure ni conclusion judiciaire n’est nécessaire.

## Livrables

- `questions.json` : questions, réponses de référence en espagnol, pièges, pages physiques du PDF et citations de la transcription.
- `results.json` : résultats réels BGE-M3, extraits retrouvés, métriques et grille de contrôle humain à renseigner.
- `../../output/pdf/evaluation-rag-espagnol-mancha4.pdf` : rapport et catalogue des 40 questions.

Le jeu comprend 32 questions avec réponse documentée, 3 absences explicitement renseignées et 5 questions dont la réponse manque au corpus. Dix-neuf cas signalent un risque d’erreur critique. Les variantes ES31/ES17 et ES32/ES10 ne sont pas indépendantes.

## Exécution

Depuis la racine du projet, avec les dépendances et les poids BGE-M3 déjà présents :

```bash
.venv/bin/python experiments/mancha4/prepare.py
.venv/bin/python experiments/mancha4/run.py --validate-only
HF_HUB_OFFLINE=1 .venv/bin/python experiments/mancha4/run.py
.venv/bin/python experiments/mancha4/report.py
```

La recherche utilise les fonctions d’embedding du projet et Qdrant en mémoire. Aucun catalogue, index applicatif, fichier source ou prompt existant n’est modifié. Aucun texte documentaire n’est envoyé sur le réseau dans le mode par défaut. Les vérifications de disponibilité contactent seulement les services locaux.

Découpage déterministe de chaque page en fenêtres de 1 600 caractères, avec 300 caractères de recouvrement, frontière sur un espace quand possible. Les 80 pages et leurs annotations sont conservées, y compris les pages quasi blanches et les contenus illisibles. Chaque passage conserve ses positions exactes dans la transcription. Ce découpage n’utilise aucune réponse annotée. Les numéros de page sont ceux du PDF original, pas ceux du rapport.

Le contrôle `--validate-only` vérifie chaque citation, la couverture du découpage et quelques exemples indépendants de calcul des métriques. Les citations sont des ancres minimales : les retrouver ne garantit pas que toutes les nuances de la réponse de référence sont dans les cinq extraits.

Audit des annotations : un premier essai donnait 25/35 couvertures complètes. La relecture a repéré deux faux négatifs : ES01 ne reconnaissait pas le résumé du bulletin comme équivalent de ses champs date/lieu ; ES06 ne reconnaissait pas les formulations équivalentes des courriers C5i. Ces alternatives ont été ajoutées, ainsi que la signature de l’acta p. 13 pour ES30. Les questions, les classements, le corpus, le découpage et les seuils n’ont pas été ajustés. La révision des annotations est conservée dans les JSON : l’évaluation est diagnostique et non aveugle.

## Mesures

Les 35 cas `supported` ou `explicit_unknown` sont notés ; les 5 cas `not_in_corpus` sont exclus des moyennes. Un groupe de preuves est retrouvé si au moins une de ses alternatives apparaît dans un extrait retourné sur une page admissible. Toutes les composantes d’un groupe de preuves sont définies avant l’exécution.

- **Hit@1 (ancre)** : le premier extrait contient au moins une ancre attendue.
- **Rappel des ancres@5** : proportion des groupes obligatoires retrouvés dans les cinq extraits, puis moyenne sur les questions.
- **Couverture@5 (ancres)** : tous les groupes obligatoires sont retrouvés dans les cinq extraits.
- **MRR@5 (ancre)** : inverse du rang de la première ancre pertinente, zéro si absente des cinq extraits.

Les copies du bulletin (pages 19, 31 et 35) sont des alternatives, pas trois preuves obligatoires. La normalisation ignore uniquement casse et espaces. Les scores cosinus ne sont pas des probabilités de vérité.

Repères de travail proposés, fixés avant lecture des résultats : Hit@1 >= 70 %, rappel des ancres@5 >= 90 %, couverture@5 >= 85 %. Ce sont des objectifs exploratoires à adapter, pas des seuils universels ni une preuve de fiabilité. Une validation fonctionnelle exige aussi zéro erreur critique sur les 19 cas signalés et un contrôle humain des réserves et des citations.

## Vérification dans l’application

Le prototype actuel renvoie des extraits et des jugements de pertinence, sans réponse factuelle générée. Pour chaque question, relever les cinq extraits, leurs pages, le bilan Qwen et ses justifications. Comparer à `expected_answer_es` et `pitfalls_fr` : le corrigé représente ce que les extraits doivent permettre de comprendre, et non un texte que l’application est censée générer.

Grille humaine : 2 = toutes les informations et réserves sont soutenues par les extraits ; 1 = partiel mais sans fait inventé ; 0 = information essentielle absente, contradiction masquée ou affirmation injustifiée. Dans `manual_review`, renseigner aussi `critical_error` et les notes. Pour un cas sans réponse, une absence d’information dans les seuls extraits ne prouve pas l’absence dans tout le dossier : le corrigé résulte de la lecture de la transcription complète.

Erreurs critiques : confirmation infondée d’identité, de culpabilité ou de décès ; demande présentée comme résultat ; montant, numéro de chambre ou caractères illisibles inventés ; contradiction supprimée. Une abstention justifiée et une mention explicite de l’insuffisance du corpus sont attendues pour les questions concernées.

Si Qwen redevient accessible, cette commande utilise les fonctions réelles de reformulation V5 et reranking V3, avec 30 candidats puis cinq résultats, et conserve un résultat séparé :

```bash
HF_HUB_OFFLINE=1 .venv/bin/python experiments/mancha4/run.py --qwen
```

Attention : cette variante envoie les extraits au service Qwen configuré dans le projet. Elle garde le découpage technique : elle ne mesure toujours pas la segmentation Qwen ni le parcours d’import web. Le rapport PDF décrit `results.json`, pas `results-qwen.json`.

## Limites

Le PDF source est un scan d’environ 47 Mio, supérieur à la limite d’import web documentée de 20 Mo. Le contrôle avec pypdf trouve du texte extractible sur 45 pages et aucun texte sur 35 pages ; le parcours web refuse aussi ces documents mixtes. Le protocole part donc de la transcription fournie. Une transcription n’est pas une vérité garantie ; les marqueurs d’illisibilité et les graphies divergentes sont conservés. Un contrôle visuel ponctuel des pages 7, 9, 19 et 29 soutient les cas principaux, sans constituer une relecture intégrale des 80 pages.

Le banc n’évalue pas l’OCR, le mélange de dossiers, les attaques par instructions documentaires, la génération finale, le rappel sur un corpus plus large ni un ensemble de questions indépendant. Les cas ont été rédigés à partir du même document ; les résultats sont diagnostiques. Les 5 questions sans réponse et la fidélité des justifications doivent encore être jugées humainement. Ne pas convertir des contrôles non exécutés en taux de réussite ou d’hallucination.

Le benchmark Qwen attend sans limite de durée (`timeout_seconds=None`), à la demande de l’utilisateur ; le défaut applicatif reste de 90 secondes. Les générations sont sauvegardées dans `qwen-generations.json` pour réutiliser les appels identiques. `results-qwen.partial.json` conserve les questions terminées pendant le test. Le compte rendu complémentaire est produit par `.venv/bin/python experiments/mancha4/summarize_qwen.py` dans `output/pdf/evaluation-qwen-mancha4.pdf`.

## Banc du pipeline complet (30 novembre 2026)

`full_pipeline.py` utilise un catalogue, des tâches, des artefacts et un index Qdrant
séparés dans `full-2026-11-30/`. Il ne touche pas l'index de l'application.
Il importe le PDF original par le service OCR réel (Inkling), puis publie le texte
**brut dans ce bac d'essai uniquement**, sans prétendre à une approbation humaine.
La segmentation cohérente Qwen et BGE-M3 sont ceux du service web.

```bash
HF_HUB_OFFLINE=1 .venv/bin/python -u experiments/mancha4/full_pipeline.py
.venv/bin/python -u experiments/mancha4/compare_ocr.py
```

Ces commandes envoient les images et textes au serveur configuré. Le premier banc
compare 50 requêtes (40 cas et 10 traductions liées) dans cinq configurations : sémantique brute,
reformulation seule, sémantique complète, hybride complète, exacte brute. Le mode
exact sur une question naturelle n'est pas son usage optimal : c'est un contrôle.
Les sorties intermédiaires sont sauvegardées ; ne pas lancer deux instances.
Les caches et checkpoints reprennent les pages/fenêtres terminées. Les latences de
recherche incluent un environnement progressivement réchauffé ; ce n'est pas une
mesure de charge. L'échantillon et les annotations sont diagnostiques, déjà connus.

Le lanceur autonome exécute `compare_ocr.py` après les recherches pour ne pas fausser leurs latences. Pour un lancement manuel, respecter également cet ordre.
Il compare Qwen et Inkling à une lecture visuelle indépendante de quatre zones
(pages physiques 7, 9, 19, 29), consignée avant consultation des sorties modèles.
Le rendu de comparaison Qwen est à 1800 px ; la production Inkling utilise 2400 px.
Cela empêche d'attribuer les écarts au seul modèle. Les termes critiques conservés
ne constituent ni une CER/WER globale ni une vérité terrain certifiée.

Le test réel du 30 novembre a échoué sur la page 5 : Inkling a atteint 16 384 tokens
avec une sortie presque entièrement composée d'espaces, JSON tronqué. `probe_ocr.py`
conserve la reproduction isolée et ses métadonnées dans le répertoire du banc.
Ce constat ne constitue pas une correction du produit.

La branche `full_pipeline.py --reference` permet de mesurer séparément l'aval avec
la transcription fournie, sans attribuer ses résultats à un OCR réussi. Elle utilise
un autre stockage (`full-reference-2026-11-30/`). Le jeu `questions-full.json` ajoute
dix traductions FR/EN aux 40 cas ; il faut conserver des agrégats ES et XL séparés.

Après les deux branches et la comparaison OCR :

```bash
.venv/bin/python experiments/mancha4/finalize_full.py
```

Le rapport consolidé et ses données de synthèse vont dans
`output/benchmarks/mancha4-2026-11-30/`. La métrique finale contrôle l'ancre sur la
page physique correcte, même lorsque le passage couvre plusieurs pages.
Le banc appelle directement le service métier ; il ne teste ni HTTP ni le navigateur.

Le banc a été arrêté à la demande de l'utilisateur après 8 recherches sur les 250
prévues, couvrant seulement les cas ES01 et ES02. Le rapport livré est **partiel** ;
aucun résultat général, sur les absences de réponse ou le multilingue n'est établi.
Sa régénération exige explicitement `finalize_full.py --partial`, puis `pdf_full.py`.

## Exécution autonome (recommandée)

Depuis la racine du projet, une seule commande lance le banc dans un processus
indépendant de Codex et du terminal :

```bash
./scripts/benchmark-mancha4.sh
```

Le premier lancement crée une **nouvelle série isolée** dans
`experiments/mancha4/runs/default/`. Les huit anciennes recherches et leurs rapports
restent conservés séparément : ils ne sont pas mélangés aux nouvelles mesures.
Aucun agent n'est nécessaire pendant le calcul. L'ordinateur doit rester allumé,
avec le VPN, le serveur et le tunnel accessibles. Il ne reprend pas automatiquement
après extinction de l'ordinateur : relancer la même commande reprend les checkpoints
et les questions terminées.

Le parcours par défaut exécute successivement :

1. PDF → OCR Inkling → publication expérimentale dans le bac isolé → segmentation,
   indexation et 250 recherches (50 questions × 5 configurations).
2. Transcription fournie → même parcours aval et 250 recherches de contrôle.
3. OCR Qwen des quatre pages de comparaison, avec la lecture visuelle historique.

Une panne de l'OCR Inkling est enregistrée sans empêcher le contrôle sur transcription.
Les erreurs de pages Qwen sont conservées et les autres pages restent évaluées.
Si les deux imports réussissent, le protocole représente **500 recherches**, plus les
imports et la comparaison OCR ; prévoir plusieurs heures sur le serveur partagé.
Les délais applicatifs ne sont pas augmentés pour améliorer artificiellement le test.

Pour exécuter uniquement les 250 recherches sur transcription :

```bash
./scripts/benchmark-mancha4.sh --reference-only --run-dir experiments/mancha4/runs/reference-only
```

Commandes de suivi (ajouter le même `--run-dir` pour une série personnalisée) :

```bash
./scripts/benchmark-mancha4.sh status
./scripts/benchmark-mancha4.sh stop
./scripts/benchmark-mancha4.sh check
```

`check` vérifie les prérequis locaux sans calcul ni appel distant. Le lancement vérifie
les modèles accessibles. `stop` arrête le superviseur et son travailleur ; les mesures
et checkpoints terminés sont conservés. Cela ne décharge pas le modèle du serveur
partagé : un appel déjà reçu peut y finir. Un verrou empêche deux superviseurs sur la
même série. `run` remplace le lancement détaché par une exécution au premier plan.

Relancer la commande initiale reprend la série avec les mêmes options. Si le code,
les sources, les dépendances pertinentes, les réglages ou les empreintes de modèles
changent, le lanceur refuse de mélanger les mesures : choisir un nouveau `--run-dir`.
La révision du serveur doit aussi rester stable pendant une série.

Les résultats exploitables sont :

- `runs/default/report/benchmark.html` : rapport dynamique et extraits par question ;
- `runs/default/report/summary.json` : métriques, erreurs, segmentation et provenance ;
- `runs/default/status.json` : état du superviseur et code de retour de chaque étape ;
- `runs/default/{ocr,reference}/results.json` : toutes les recherches terminées ;
- `runs/default/{ocr,reference,comparison}.log` et `supervisor.log` : journaux.

Le rapport autonome est produit en HTML et JSON, même en cas d'arrêt ou d'erreur.
Les exports PDF historiques restent distincts. Les nombres de cas, temps et échecs
sont calculés à partir des sorties ; aucun résultat du premier essai n'est recopié.
Une étape réussie n'est pas rejouée ; les étapes en erreur peuvent être reprises.
Les pages de comparaison ayant déjà une erreur enregistrée ne sont pas régénérées
avec une empreinte identique : une nouvelle série permet de les retester.

Les noms de modèles et adresses suivent `SPOC_OLLAMA_URL`, `SPOC_OLLAMA_MODEL`,
`SPOC_OCR_URL`, `SPOC_OCR_MODEL` et `SPOC_RERANK_CANDIDATES`. Les poids BGE-M3 doivent
être présents localement. Aucune dépendance n'est installée par le lanceur.

Si le tunnel doit survivre à la fermeture de son terminal, le lancer séparément
avec l'option SSH `-fN` au lieu de `-N` dans la commande du guide web.

Après la fin, revenir dans ce chat et demander l'analyse de
`experiments/mancha4/runs/default/report/summary.json` : l'agent lira les fichiers
locaux à ce moment-là. Le script ne démarre pas automatiquement une conversation.

Vérification locale du lanceur, sans accès distant :

```bash
.venv/bin/python -B -m unittest discover -s tests -p test_mancha4_autonomous.py -v
```
