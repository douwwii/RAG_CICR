# Sillage — guide BGE-M3

Sillage réunit les dossiers du catalogue, la recherche BGE-M3 dans Qdrant, l’import de PDF numériques et de fichiers texte et la consultation des sources. Les cartes affichent les extraits du texte source par défaut et proposent leur traduction à la demande. Qwen intervient pour préparer la recherche et juger la pertinence. Le mode Général ajoute des synthèses générées sourcées.

[Présentation](README.md) · [Architecture](wiki/Architecture.md) · [Sources et évaluations](wiki/Sources.md) · [Historique](wiki/history/README.md)

## Parcours de lecture

Dans Sillage, le bouton **Aide**, près du sélecteur de langue dans la barre latérale, explique
quand utiliser la recherche, l’analyse documentaire, la synthèse et l’OCR.

- [Installation](#installation) et [démarrage](#démarrage) pour un nouveau poste ou une session existante.
- [Qwen distant](#qwen-distant) et [démonstration](#démonstration) pour importer et chercher.
- [OCR Inkling](#ocr-inkling) pour relire un scan, [mode Général](#mode-général) pour interroger tout un dossier et [analyse documentaire](#analyse-documentaire) pour examiner des pièces choisies.
- [Prompts actifs](#prompts-actifs) et [profil BGE-M3](#profil-bge-m3) pour comprendre la configuration courante.
- [Reconstruction de l'index](#reconstruction-de-lindex-bge-m3) pour une nouvelle génération ; ce n'est pas une étape du démarrage habituel.
- [Vérifications](#vérifications), [documents longs](#documents-longs), [gestion](#bureau-documentaire-et-gestion-des-dossiers) et [suppression](#suppression-avec-confirmation) selon la tâche.

## Installation

Depuis la racine du projet, avec Python 3.10+ compatible avec les dépendances et Node.js 22.12+ (Node 24 convient). Pour une installation neuve, créer l’environnement virtuel ; sur un poste installé, conserver l’environnement existant :

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-web.txt
cd frontend
pnpm install --frozen-lockfile
cd ..
```

Si `pnpm` n'est pas installé, installer pnpm depuis son registre habituel (`npm install -g pnpm@11`). Le fichier `pnpm-lock.yaml` fixe les dépendances réellement testées. Aucun chargement de polices, lecteur PDF ou script depuis un CDN.

Le catalogue `catalogue.sqlite` et le profil `web_data/active_index.json` sont conservés pour une session existante. Si le manifeste pointe déjà vers BGE-M3, passer au démarrage sans réindexer. Sans manifeste, le code charge encore un profil de compatibilité ancien : ne pas le prendre pour la version BGE-M3.

Sur un nouveau poste, télécharger explicitement **uniquement BGE-M3** à la révision applicative. Ce chargement initial nécessite Internet ; les chargements habituels utilisent ensuite le cache local :

```bash
PYTHONPATH=src .venv/bin/python - <<'PYTHON'
from web.index_config import BGE_CONFIG, create_embedder
embedder = create_embedder(BGE_CONFIG.model_copy(update={'local_files_only': False}))
print(embedder.profile.model_name, embedder.profile.revision)
PYTHON
```

Pour un checkout neuf, serveurs arrêtés, initialiser le catalogue fictif puis construire et activer la génération BGE-M3 :

```bash
.venv/bin/python src/import_catalog.py
PYTHONPATH=src .venv/bin/python -m web.migrate_index
```

Cette construction lit les champs JSON directement ; elle ne nécessite pas d'index préalable de première génération. Un tunnel Qwen opérationnel est nécessaire si des PDF déjà importés doivent être redécoupés. Les sources TXT du catalogue ne sont pas automatiquement ingérées par cette commande.

Pour reconstruire une session existante, suivre plutôt les précautions de [reconstruction](#reconstruction-de-lindex-bge-m3). Les scripts CLI archivés ne reconstruisent pas l'index web courant.

## Démarrage

```bash
./scripts/start-web.sh
```

Ouvrir **http://127.0.0.1:5173**. `Ctrl+C` arrête les deux serveurs. Le lanceur vérifie que les ports 5173 (interface) et 8000 (API) sont libres avant d’ouvrir le stockage local. Si Sillage fonctionne déjà, rejoindre la session ouverte. Un seul processus backend doit ouvrir ce stockage Qdrant local. Fermer une éventuelle commande CLI qui détient déjà ce stockage.

Alternative, dans deux terminaux depuis la racine :

```bash
.venv/bin/python -m uvicorn web.app:app --app-dir src --host 127.0.0.1 --port 8000
```

```bash
cd frontend
pnpm dev
```

L'application écoute sur la boucle locale. Elle ne fournit pas d'authentification et reste destinée à une démonstration sur ce poste avec des données fictives ou publiques. Ne pas la publier telle quelle.

## Qwen distant

L’import d’un PDF numérique utilise Qwen pour segmenter ses pages. L’import de texte fonctionne localement. Qwen intervient aussi pour la reformulation et le reranking. Si le service est indisponible, la recherche sur les documents déjà indexés peut utiliser le classement cosinus. Pour ouvrir le tunnel SSH configuré sur ce poste, exécuter la commande suivante.

```bash
ssh -N -o ExitOnForwardFailure=yes \
  -o ServerAliveInterval=15 -o ServerAliveCountMax=3 \
  -L 127.0.0.1:11435:127.0.0.1:11434 wired-insa
```

Si SSH expire, rétablir au préalable l'accès réseau/VPN INSA. Garder ce terminal ouvert. Le navigateur ne contacte jamais Ollama : seul le backend utilise `http://127.0.0.1:11435`.

Si l’interface indique que Qwen ne répond pas, vérifier le tunnel avec
`curl --fail --max-time 5 http://127.0.0.1:11435/api/tags`. Si cet appel échoue,
fermer le tunnel existant et rouvrir le tunnel avec la commande ci-dessus avant de relancer la synthèse.

Variables facultatives à définir **avant** de démarrer :

- `SPOC_OLLAMA_URL` : URL locale du tunnel.
- `SPOC_OLLAMA_MODEL` : modèle installé sur la machine, par défaut `qwen3.8:27b-mlx`.
- `SPOC_WEB_DATA` : répertoire des fichiers importés, textes extraits et journal des traitements, par défaut `web_data/`.
- `SPOC_RERANK_CANDIDATES` : nombre total de candidats par défaut côté serveur, entre 1 et 100, par défaut 30. Le curseur de recherche peut remplacer cette valeur pour chaque requête.

Ne pas changer `SPOC_WEB_DATA` pour une session déjà alimentée sans déplacer les fichiers et leur catalogue de façon cohérente.

## Démonstration

Deux PDF intégralement fictifs sont fournis dans `data/demo/` ; ils ne sont pas préindexés :

1. Sélectionner `DOS001`, importer `dossier-a-temoignages.pdf` et attendre « Indexé ».
2. Demander : « Pourquoi le registre ne suffit-il pas à exclure un passage de Lina ? » (page 1), « Qui a récupéré le sac de Sami ? » (page 2), « Le décès de Lina à Port-Lys est-il confirmé ? » (page 2).
3. Consulter les passages et ouvrir leur source ; les numéros affichés sont ceux des pages physiques du PDF, à partir de 1.
4. Sélectionner `DOS002` et importer `dossier-b-homonyme.pdf`. Demander « Où Lina a-t-elle été vue et son identité est-elle confirmée ? ».
5. Vérifier que la recherche ne mélange jamais les dossiers. Changer de dossier efface résultats et source sélectionnée.

Les questions proposées servent à vérifier les extraits et leurs sources, sans garantir un classement parfait. BGE-M3 encode les champs préparés avec leur contexte et les passages PDF cohérents ; le reranker Qwen choisit l’ordre final lorsque son analyse réussit. La qualité sur un corpus plus large reste à évaluer.

Les anciennes sources JSON et TXT s'ouvrent comme texte ; aucune page PDF n'est inventée. Le statut « Non indexé » est affiché pour une source de catalogue absente de l'index, notamment les rapports TXT historiques.

## Fonctionnement et limites explicites

- Fichiers texte : `.txt`, `.md`, `.csv`, `.json`, `.xml`, `.html`, code source et toute autre extension (ou sans extension), si le contenu est du texte UTF-8, avec ou sans BOM, ou UTF-16/UTF-32 avec BOM. Limite de traitement : 2 millions de caractères. Les fichiers vides, binaires et les encodages non reconnus sont refusés ; exporter en UTF-8 si nécessaire. Les conteneurs Word, Excel, ODT, EPUB et archives ne sont pas extraits.
- Le texte est conservé sans normalisation des retours à la ligne ; Markdown, HTML et formats structurés sont indexés et affichés comme texte brut, sans exécution ni rendu. Les sources texte utilisent un découpage local déterministe par paragraphes et phrases, visant 1 400 caractères, puis les mêmes embeddings, recherche, reprise, gestion et reconstruction que les PDF, sans pages artificielles (`page_count=0`, pages des passages à `null`). Le nom et les octets du fichier reçu sont conservés ; le stockage interne utilise une extension `.txt`.
- L’import des fichiers texte ne contacte pas Qwen et ne dépend pas du tunnel SSH. Les frontières sont techniques, sans prétention thématique ; les réserves doivent être lues dans le contexte source. La provenance `pipeline=local_text_v1` et `prompt_version=local-paragraph-v1` distingue ce mode du découpage Qwen.
- L’import numérique accepte les PDF jusqu’à 1 000 pages et 2 millions de caractères extraits. Les PDF protégés, illisibles ou contenant des pages sans texte extractible sont refusés. Utiliser l’[onglet OCR](#ocr-inkling) pour un scan ou un document mixte.
- Extraction `pypdf`, page par page. Le texte et ses positions sont persistés avant indexation. « Texte original » signifie texte numérique extrait du PDF ; la disposition visuelle, les ligatures et l'ordre de lecture de tableaux peuvent différer de l'affichage. Le PDF reste la référence visuelle.
- Pour les PDF, Qwen reçoit le texte brut, par fenêtres pour les documents longs. L’ancrage cohérent projette les frontières proposées sur la source et conserve le contenu omis par le modèle ; les textes affichés restent ceux de la source.
- Pour les PDF, si la segmentation est invalide, le document est indexé en extraits techniques exacts, avec avertissement explicite. Un échec réseau, délai ou sortie tronquée produit une erreur à réessayer, sans succès artificiel.
- Les passages trop longs sont divisés avec le tokenizer réel de BGE-M3, sans troncature ; chaque extrait conserve son titre parent, ses positions et ses pages. Ce découpage technique peut séparer une réserve du début de son passage parent : lire le contexte dans la source reste nécessaire. Aucun surlignage approximatif n'est présenté.
- Une file d'ingestion séquentielle, journalisée dans `web_data/jobs.sqlite`. Les imports interrompus deviennent des erreurs au redémarrage. Réimporter le même fichier après erreur relance la même tâche et conserve le même document ; un doublon déjà en attente/indexé renvoie vers l'existant. Un même fichier dans deux dossiers obtient deux références distinctes.
- Collections de la génération BGE-M3 : `cicr_fields_bge_context_v1` et `spoc_pdf_bge_coherent_v1`, avec profil d'embedding vérifié. Les points PDF ne deviennent recherchables qu'après publication du statut terminé ; un échec partiel reste exclu des recherches.
- Le backend vérifie dossier, document et texte source ; les routes fichiers n'acceptent aucun chemin système. Le lecteur et le moteur PDF.js sont servis localement.
- Sans coordonnées fiables, affichage de la page et du passage exact côte à côte. Les scores indiquent la similarité cosinus, jamais une probabilité de vérité.

## Vérifications

```bash
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m unittest discover -s tests -v
node frontend/scripts/check-i18n.cjs
cd frontend
pnpm build
```

Les tests HTTP automatisés utilisent de vrais catalogues SQLite et Qdrant temporaires, mais des modèles simulés pour isoler les contrats de l'accès distant. Ils couvrent import, doublons, validation, séparation des dossiers, exactitude source, pages, découpage, reranking et redémarrage. Ils ne mesurent pas la qualité sémantique des modèles ; les benchmarks séparés servent à cette comparaison.

Pour régénérer les PDF de démonstration : `.venv/bin/python scripts/create_demo_pdfs.py` (ReportLab dans les dépendances de développement).

## Préparation des questions

La recherche envoie d’abord la question à Qwen pour obtenir une phrase de recherche concise, sans réponse ni ajout de faits. BGE-M3 encode ensuite cette formulation et Qdrant classe les candidats par similarité cosinus dans le dossier sélectionné. Le reranking décrit plus bas sélectionne les résultats selon la limite demandée (cinq par défaut). Une panne Qwen ou une formulation invalide/trop longue fait utiliser la question originale. Cette étape de reformulation ne garantit pas à elle seule une amélioration de pertinence.

Sans langue de dossier définie, la reformulation utilise le prompt multilingue V5 et conserve la langue de la question. Avec une [langue majoritaire](#langue-majoritaire-du-dossier), les consignes localisées demandent une question dans cette langue avant l’encodage BGE-M3. Les contrôles conservateurs portent sur les noms capitalisés, nombres, mois équivalents entre langues, présence de négation et d’incertitude, et maintien d’une question explicite. Ce sont des heuristiques, pas une validation du sens ; elles peuvent refuser une traduction correcte et provoquer le repli sur la question originale. Le [banc de reformulation](experiments/query_rewriting/README.md) précise pourquoi ses anciennes mesures ne constituent pas une évaluation de la configuration BGE-M3 actuelle.


## Recherche sémantique

La recherche utilise uniquement les embeddings BGE-M3, avec reformulation Qwen puis reranking des candidats. Le filtrage par dossier et par documents sélectionnés reste disponible. L’API accepte uniquement `mode=semantic` (valeur par défaut) ; les anciens modes `exact` et `hybrid` sont refusés. Les scores affichés sont des similarités, pas des probabilités de vérité.

## Prompts actifs

| Étape | Prompt sans langue de dossier définie | Sélection dans le code |
|---|---|---|
| Reformulation | [V5 multilingue](prompts/query_rewriting/v5-multilingual.txt) | `src/query_rewriting.py` |
| Segmentation cohérente | [V4 multilingue](prompts/segmentation/v4-multilingual.txt) | `src/ingestion.py`, si `coherent=True` dans le profil actif |
| Reranking | [V3 multilingue](prompts/reranking/v3-multilingual.txt) | `src/reranking.py` |

Une langue de dossier explicite sélectionne à la place le jeu de consignes `case_languages/v1` : [français](prompts/case_languages/v1/fr.json), [anglais](prompts/case_languages/v1/en.json), [espagnol](prompts/case_languages/v1/es.json) ou [arabe](prompts/case_languages/v1/ar.json), chargé par `src/prompt_languages.py`. Chaque jeu couvre reformulation, segmentation PDF, reranking par lots, fusion et corrections. La segmentation enregistre `case-v1-<langue>` et l’empreinte du prompt dans l’artefact ; la langue participe aussi à l’identité des checkpoints et du cache de reranking.

Les anciennes consignes restent dans le dépôt pour les expériences et la compatibilité. Leur présence ne signifie pas qu’elles sont actives. Une modification de prompt ne redécoupe pas les documents déjà indexés ; un nouvel import ou une reconstruction est nécessaire pour appliquer une nouvelle segmentation.

## Profil BGE-M3

La version de référence utilise `BAAI/bge-m3` à la révision `5617a9f61b028005a4858fdac845db406aefb181`, CPU, batch de quatre et quatre threads. Elle encode la question préparée et les documents avec le même modèle. La recherche reste limitée au dossier et au nombre de passages demandé.

- Champs historiques : le nom de la personne explicitement associée est inclus dans l’embedding. Les valeurs et identifiants source sont conservés.
- PDF : prompt `prompts/segmentation/v4-multilingual.txt`, ancrage des frontières dans le texte original, regroupement des intertitres courts, conservation des réserves et des phrases complètes lorsque Qwen les propose correctement. Toute la source est conservée, y compris les zones omises dans la proposition du modèle. Un échec d’ancrage entraîne la nouvelle tentative/repli explicite habituels.
- Nouveaux imports : utilisent le profil actif et enregistrent leurs textes extraits dans le répertoire d’artefacts de cette génération.
- Les anciennes générations et commandes sont décrites dans l’[historique](wiki/history/README.md) ; elles ne pilotent pas le profil actif.

## Reconstruction de l'index BGE-M3

Pour construire une nouvelle génération et l’activer, arrêter les deux serveurs puis lancer :

```bash
PYTHONPATH=src .venv/bin/python -m web.migrate_index
./scripts/start-web.sh
```

Les poids BGE-M3 doivent être présents dans le cache Hugging Face ; le téléchargement ciblé est décrit dans l’[installation](#installation). Un tunnel Qwen fonctionnel est nécessaire pour redécouper les PDF. Ne pas lancer de nouveaux imports pendant cette opération.

La migration écrit dans `web_data/indexes/` un stockage distinct et des artefacts distincts. Elle vérifie les empreintes des PDF, les références du catalogue, les profils, les décomptes et la recherche des champs après réouverture. Un PDF en repli interrompt la migration avant activation. Le fichier `active_index.json` n’est remplacé qu’après ces contrôles. `previous_index.json` permet un retour à la génération précédente seulement si elle reste cohérente avec le catalogue courant, serveurs arrêtés. **Après déplacement ou suppression documentaire, ne pas réactiver une ancienne génération sans reconstruction.** Le manifeste seul ne restaure ni le catalogue, ni les fichiers supprimés, ni les journaux. Si les seules différences sont de nouveaux imports, le retour peut être effectué ainsi :

```bash
.venv/bin/python - <<'PYTHON'
from pathlib import Path
from shutil import copyfile
root = Path('web_data')
copyfile(root / 'previous_index.json', root / 'active_index.tmp')
(root / 'active_index.tmp').replace(root / 'active_index.json')
PYTHON
./scripts/start-web.sh
```

Le retour arrière change uniquement l’index consulté : les PDF importés depuis la migration restent visibles au catalogue et sont indiqués non indexés si leur artefact est absent de cette génération ; un réimport permet de les y indexer. Les compteurs de passages reflètent la dernière migration effectuée. Le profil actif est consultable via `GET /api/health`, sans exposer de chemins système.

## Reranking Qwen et bilan de pertinence

Deux curseurs permettent de choisir de **1 à 100 passages à examiner** et de **1 à 100 résultats à afficher**, avec respectivement **30 et 5** par défaut dans l’interface. Les réglages sont envoyés à chaque recherche (`candidate_k` et `top_k`). Le nombre de résultats ne dépasse jamais les candidats disponibles, même si la limite d’affichage est supérieure. Augmenter ces valeurs peut ralentir la recherche.

La case **Diversifier les documents**, désactivée par défaut, conserve la moitié arrondie au supérieur du budget de candidats pour les meilleurs passages globaux. Elle recherche ensuite le meilleur passage de chaque autre document autorisé, réserve les places restantes aux meilleurs de ces documents, puis complète avec les candidats globaux si nécessaire. Le budget total reste inchangé. Avec un seul candidat, le classement reste identique. Cette exploration peut ralentir la recherche ; elle ne garantit ni la pertinence de chaque source supplémentaire ni la découverte de contradictions. Le reranker garde la sélection finale. L’API accepte `diversify: true` et restitue ce réglage dans `retrieval`.

La recherche prépare la question avec Qwen avant son encodage, récupère les candidats par similarité cosinus, vérifie leurs sources, puis demande à Qwen de sélectionner et ordonner les résultats. Les champs et passages PDF sont réunis puis limités au nombre demandé, et non par collection. Sans `candidate_k`, l’API utilise `SPOC_RERANK_CANDIDATES`, configurable de 1 à 100 avant le démarrage (30 par défaut). Sans `top_k`, elle demande cinq résultats.

Le reranker juge la question originale, pas uniquement sa reformulation. Il ne reçoit pas les scores cosinus. Il renvoie des identifiants existants et une catégorie (`direct`, `partial`, `context`, `unrelated`) par passage retenu. Il peut aussi fournir une justification courte et un diagnostic global. Le backend reprend les textes originaux, sans copier une version générée par le modèle. Le score affiché est la similarité cosinus ; il ne détermine pas l’ordre final et n’est pas une probabilité de vérité.

Le bilan affiché décrit la pertinence et les limites des extraits à partir des catégories de Qwen, avec des liens vers les passages. Il n’est pas une synthèse factuelle libre : les premiers essais ont montré une perte possible de conditionnel dans une telle synthèse. Les faits et leurs réserves restent lisibles dans les passages exacts. Les catégories et justifications demeurent des jugements du modèle, à vérifier.

En cas de réponse invalide, délai, modèle occupé ou budget dépassé, les premiers résultats du classement choisi, dans la limite demandée, sont retournés avec un avertissement et sans bilan prétendument réussi. Le nombre de résultats est un maximum. Une sélection plus courte est acceptée. Le backend ignore les doublons et les identifiants inconnus, accepte les jugements sans justification et déduit le bilan des catégories si nécessaire. Qwen reçoit des identifiants courts propres à chaque appel et le backend rétablit les identifiants des passages pour les liens aux sources. Si la génération est interrompue, les jugements déjà lisibles sont conservés. Une réponse illisible ou sans passage reconnu déclenche une seule nouvelle tentative avant le repli. Si la génération a atteint sa limite sans jugement exploitable, cette relance augmente le budget de sortie dans la limite de 16 384 jetons et retire les justifications facultatives du schéma des passages. Un lot contient au plus 60 000 octets JSON UTF-8 ; les extraits restent entiers. Les passages sont analysés par lots, puis les finalistes sont départagés. Quand plus de 12 résultats peuvent être restitués, chaque lot contient au plus 12 extraits. Dans ce cas, ou si les textes des finalistes réunis dépassent le budget, Qwen classe leurs identifiants à partir des catégories et justifications des lots, avec un avertissement visible. Le backend réutilise ces jugements pour les passages retenus. Chaque passage a été examiné intégralement dans son lot. Cette fusion peut perdre des nuances et ne remplace pas la vérification des sources. Si même les jugements dépassent le budget, le repli est explicite. Aucune troncature silencieuse.

Une seule analyse de reranking est exécutée à la fois dans ce backend local. La première analyse peut prendre plusieurs dizaines de secondes sur la machine distante, davantage en cas d’attente sur la machine partagée. Les 32 dernières analyses réussies sont conservées en mémoire, uniquement pour une question, une liste de candidats et une limite de résultats identiques. Les sources sont relues/vérifiées avant consultation de ce cache. Le budget de génération est calculé par lot. Chaque appel de reclassement dispose de dix minutes d’attente pour le premier candidat, puis de 15 secondes supplémentaires par candidat envoyé. Le délai est calculé séparément pour chaque lot et pour la fusion finale, d’après le nombre de candidats transmis. Une nouvelle tentative dispose du même délai. Les erreurs ne sont pas mises en cache ; redémarrer le backend vide ce cache, notamment après un changement du modèle distant.

Le [banc de classement](experiments/reranking/README.md) utilise les sources fictives de `data/reranking_demo/`. Ce corpus est séparé du catalogue de démonstration pour ne pas le polluer avec des copies et références fictives adversariales.

Le [rapport historique du 24 novembre](wiki/history/reranking-resultats-2026-11-24.md) compare cosinus seul, dédoublonnage et reranking sur 24 questions fictives, avec calibration et validation séparées. Le classement y retrouve mieux les preuves attendues ; le diagnostic global de contradiction reste insuffisant même lorsque les deux témoignages sont sélectionnés. Ces mesures portent sur les prompts de cette série, pas sur une nouvelle évaluation des versions multilingues actuelles.


## Durée des imports

Aucun délai maximal local n’est imposé à une tâche d’import. Les appels de segmentation Qwen (PDF courts et longs, y compris les reconstructions) utilisent un client dédié avec `timeout_seconds=None`, sans modifier les délais des recherches interactives. L’OCR attend également sans délai de réponse local et son rendu de page ne comporte plus de limite de durée. Les fichiers texte restent découpés localement sans appel Qwen.

Le navigateur envoie le document puis suit la tâche en arrière-plan ; aucun minuteur n’annule le suivi. Une panne de connexion, un arrêt du processus ou une limite imposée par le serveur distant peut toujours interrompre le traitement. Les limites de taille, de pages et de longueur de génération restent distinctes de la durée et continuent de s’appliquer.

## Documents longs

Au-delà de 8 000 caractères, l’ingestion utilise `src/long_segmentation.py` : fenêtres de 6 000 caractères utiles, avec jusqu’à 1 000 caractères de contexte de chaque côté. Les appels restent séquentiels. La frontière de sortie privilégie une frontière thématique proposée près de la cible ; sinon une fin de phrase ou un paragraphe. Un texte sans séparateur peut nécessiter une frontière technique. Un thème très long peut donc rester réparti entre plusieurs passages.

Le chevauchement sert seulement au contexte : chaque caractère est attribué une seule fois, dans l’ordre. Les positions globales et les pages sont calculées depuis le texte extrait original. Une vérification de couverture refuse omissions, duplications ou désalignements. Le découpage supplémentaire par le tokenizer d’embedding reste actif : aucune entrée surdimensionnée n’est tronquée silencieusement. Les embeddings et écritures Qdrant sont traités par lots de 16 passages.

Les fenêtres terminées sont sauvegardées atomiquement sous `checkpoints/<document>/`, dans le répertoire d’artefacts actif. Leur empreinte inclut texte, source, prompt, configuration LLM et version du traitement. Une panne de transport arrête l’import sans publier un succès. Après rétablissement du tunnel ou redémarrage du serveur, réimporter le même PDF dans le même dossier : les fenêtres compatibles sont relues, les autres recalculées. La reprise n’est pas automatique ; la préparation des embeddings et l’indexation sont réexécutées. Les checkpoints sont des données documentaires locales et restent conservés avec les artefacts.

La progression indique les caractères traités. Les imports n’ont plus de plafond en octets. Ils dépendent de l’espace disque temporaire et des ressources du poste. Les PDF sans texte numérique passent par l’OCR. Les documents anciens restent consultables sans migration ; ces changements s’appliquent aux nouveaux imports et réimports.

Validation : tests synthétiques d’un PDF de 120 pages, texte multilingue, absence de séparateurs, couverture exacte, coupure réseau, cache et checkpoint corrompu. Ces tests utilisent un LLM simulé : la qualité du découpage Qwen de vrais documents longs reste à évaluer sur la machine distante.


## Mode multilingue

Le sélecteur de langue dans la barre des dossiers propose français, anglais, espagnol et arabe. Le choix est mémorisé localement dans le navigateur et reste indépendant de la question et des documents. Le mode arabe définit `lang=ar` et `dir=rtl` ; les extraits utilisent leur propre direction de lecture. Les noms de dossiers, les noms de fichiers et les textes sources restent inchangés. Les libellés, les statuts, l’import, le lecteur de sources et les bilans de pertinence fixes sont traduits sans appel LLM. Des erreurs détaillées non répertoriées du serveur peuvent rester en français.

Le prompt de segmentation demande des titres dans la langue du passage et préserve le texte original. Le reranker compare les sens entre langues, juge toujours la question originale et demande des justifications dans la langue de cette question, même si les consignes sont rédigées dans une autre langue. Cette consigne reste imparfaitement suivie sur certains cas entre langues ; les justifications libres peuvent encore apparaître en français. Les anciennes versions de prompts restent disponibles. Aucun ancien document n’est traduit ou réindexé automatiquement.

### Traduire les extraits

Qwen détecte la langue du texte sélectionné et le traduit vers la langue active de Sillage. Si la langue majoritaire du dossier correspond à celle de l’interface, les boutons de traduction sont masqués. Si la langue du dossier est indéfinie, ils restent disponibles, y compris dans l’espace OCR indépendant.

- **Recherche** propose un bouton par passage. Les détails de chaque résultat permettent de traduire séparément son titre et sa justification de pertinence.
- **Général** permet de traduire séparément le texte de chaque extrait ou réserve, ainsi que les titres des thèmes et des sections. Les liens de citation restent accessibles.
- **OCR** propose une action distincte pour la transcription, la description d’image et les observations de la page courante. L’aperçu traduit est en lecture seule. La correction, la publication et les exports utilisent le texte original.
- **Lecteur de source** traduit le passage sélectionné, le contenu d’un document texte ou le texte sélectionnable de la page PDF affichée. Pour un scan sans texte sélectionnable, la traduction est disponible à partir de sa transcription dans **OCR**.

Un clic envoie le texte choisi au [serveur Qwen configuré](#qwen-distant), par blocs pour les documents longs. La traduction reste en mémoire dans la vue. **Afficher l’original** permet de la comparer au texte source. **Réessayer la traduction** relance la traduction du texte en cas d’échec. La traduction automatique peut altérer le sens d’un passage et se vérifie dans la source.

### Langue majoritaire du dossier

À la création d’un dossier, choisir la langue majoritaire de ses documents : français, anglais, espagnol ou arabe. Ce réglage est modifiable dans **Gérer le dossier**, indépendamment de la langue de l’interface. Il est enregistré côté serveur pour ce seul dossier dans `jobs.sqlite`, table `dossier_settings`, colonne `document_language` ; l’ajout de la colonne est automatique et conserve l’archivage existant.

La langue choisie détermine celle des consignes Qwen de préparation des recherches, de segmentation des nouveaux imports PDF ou reconstructions et de reranking, y compris les corrections. Les recherches demandent une reformulation de la question dans cette langue. Les noms, lieux, identifiants et nombres restent inchangés ; les noms de mois peuvent être traduits à date constante. Une erreur Qwen, une sortie invalide ou un dépassement de longueur conserve la question originale. Le texte importé conserve son découpage local ; l’OCR Inkling de l’espace de préparation reste indépendant.

Les dossiers existants restent sans langue définie et conservent leur comportement. L’option **Non définie (comportement actuel)** permet de rétablir ce fonctionnement. Le changement s’applique aux recherches suivantes et aux futurs découpages, sans modifier l’index existant. Une amélioration de pertinence n’est pas garantie et nécessite une évaluation sur le dossier réel.

L’API expose `document_language` dans la liste et la création des dossiers. `POST /api/dossiers` et `PATCH /api/dossiers/{dossier_id}` acceptent `fr`, `en`, `es`, `ar` ou `null`. Omettre le champ à la création garde le comportement historique ; l’omettre dans un PATCH conserve le réglage, et `null` le réinitialise. Les autres valeurs sont refusées.

`node frontend/scripts/check-i18n.cjs` vérifie les traductions déclarées. Les essais réels sur données fictives et leurs limites sont dans `experiments/multilingual/`. Ils isolent segmentation et recherche textuelle ; ils ne prouvent pas la qualité d’extraction de PDF arabes réels ou de scans.


## Bureau documentaire et gestion des dossiers

L’interface se répartit entre gestion des dossiers et documents, recherche, et lecteur source. Les introductions et statistiques permanentes ont été retirées ; les scores et justifications détaillées sont accessibles dans « Détails de la recherche ». « Voir dans le document » ouvre la source dans le lecteur de droite. Pour un PDF ou une transcription reliée à son PDF, le lecteur affiche le fichier d’origine à la première page physique de l’extrait. Le lecteur peut être agrandi et s’affiche au-dessus des résultats sur écran étroit. Les quatre langues et le mode RTL sont conservés.

Le bouton « Nouveau dossier » crée un dossier nommé. L’action « Gérer le dossier » permet de renommer, archiver après confirmation et restaurer. Le filtre « Archivés » donne accès aux dossiers retirés de la liste active. L’archivage conserve les documents et interdit les nouveaux imports et recherches jusqu’à restauration. La lecture des documents existants reste possible. La suppression définitive dispose d’une confirmation distincte.

« Déplacer » transfère le document vers un autre dossier actif, avec ses associations de personnes, son journal d’import, ses passages sources et les périmètres Qdrant. Les imports en cours et doublons dans la destination sont refusés. Le cache du reranker est vidé. Un journal local `document-move.json` permet de restaurer le dossier d’origine après une erreur ou une interruption du serveur. Si cette restauration échoue, le journal est conservé et le démarrage refuse de poursuivre tant que la cohérence n’est pas rétablie. Ce mécanisme concerne l’index web actif ; une ancienne génération d’index ne doit pas être réactivée après réorganisation sans reconstruction.

Pour les documents importés en échec ou absents de l’index actif, « Réessayer » réutilise le fichier déjà reçu. Les fenêtres de découpage compatibles sont réutilisées. Les sources JSON/TXT du catalogue restent consultables. La reconstruction BGE-M3 reprend les champs JSON ; les rapports TXT ne sont pas automatiquement ingérés.

API : `POST /api/dossiers`, `PATCH /api/dossiers/{id}` (`title`, `archived`), `POST /api/dossiers/{id}/documents/{document}/move` (`destination`), `POST /api/dossiers/{id}/documents/{document}/retry`. Les identifiants restent stables lors d’un renommage et d’un déplacement. Les écritures restent soumises au contrôle d’origine local existant.


## Suppression avec confirmation

Le bouton « Supprimer » de chaque document et « Supprimer le dossier » dans sa gestion ouvrent une confirmation nommant la cible. Pour un dossier, le dialogue précise que tous ses documents seront supprimés. La case « Je confirme cette suppression » est nécessaire avant activation du bouton final ; Annuler ne lance aucune requête de suppression.

La confirmation vérifie les traitements du dossier et désactive la suppression tant qu’un import ou OCR est en attente/en cours. Elle réévalue cet état périodiquement. Le backend maintient ce contrôle indépendamment du navigateur et renvoie un conflit HTTP 409 explicite.

Les routes DELETE correspondantes exigent `confirmed=true`. La suppression retire les références du catalogue, les passages des collections Qdrant actives, les tâches d’import, les fichiers reçus, les artefacts actifs et leurs checkpoints. Les sources historiques JSON/TXT peuvent être partagées : leur fichier original reste conservé, seule la référence documentaire est supprimée. Les sauvegardes et anciennes générations d’index ne sont pas purgées ; il ne s’agit pas d’un effacement sécurisé de toutes les copies. Les imports en cours empêchent la suppression. Le journal `document-delete.json` termine une suppression interrompue au redémarrage, de manière idempotente.


## Rattacher le PDF original à une transcription Markdown

Pour une transcription produite en dehors de Sillage, sélectionner le fichier Markdown dans **Ajouter des documents**, puis joindre son PDF dans **PDF original de la transcription**. Les titres « ## Page N » doivent suivre les pages physiques du PDF à partir de 1. Les deux fichiers sont reçus dans la même requête et le PDF est associé à la transcription avant l’indexation.

Pour rattacher un original à une transcription déjà importée, utiliser la route ci-dessous. Récupérer les identifiants depuis `GET /api/dossiers` et `GET /api/dossiers/<dossier_id>/documents`.

```bash
curl --fail-with-body --form 'file=@/chemin/vers/le-document.pdf' \
  'http://127.0.0.1:8000/api/dossiers/<dossier_id>/documents/<document_id>/original-pdf'
```

Le serveur vérifie le nombre de pages et conserve une copie du PDF dans le stockage web. Relancer la recherche pour obtenir les liens vers l’original. Si un extrait traverse plusieurs pages, le lien ouvre sa première page. L’index et le fichier de transcription restent disponibles. La suppression du document retire également la copie jointe.

## OCR Inkling

L’onglet **OCR** utilise un espace de préparation indépendant des dossiers d’enquête et conserve le lecteur PDF. Aucune destination n’est présélectionnée. Choisir un PDF puis cliquer « Lancer la transcription ». Le choix du fichier seul
ne démarre aucun traitement. Le document en cours est sélectionné automatiquement ;
la progression indique les pages terminées et la page en cours de lecture.
Sélectionner un document puis naviguer par page pour comparer la transcription
au scan dans le lecteur intégré. « Voir le PDF original » ouvre la page en cours
du scan dans un nouvel onglet. Le traitement s’effectue sur le serveur
Inkling accessible par le tunnel SSH, pas sur le poste utilisateur. Aucun fournisseur
cloud ni repli distant supplémentaire n’est utilisé.

Prérequis : `pdftoppm` (Poppler) sur le poste du backend, le tunnel de la section
[Qwen distant](#qwen-distant), et un modèle vision Inkling installé sur le serveur.
Le nom historique par défaut est `inkling-2-mini:26b-a5b-nvfp4`. Il est vérifié dans
la liste des modèles avant chaque traitement ; aucun modèle n’est téléchargé automatiquement.

Variables facultatives avant démarrage :

- `SPOC_OCR_URL` : entrée du serveur Ollama, par défaut `http://127.0.0.1:11435`.
- `SPOC_OCR_MODEL` : nom exact du modèle Inkling.

Le [prompt V3](prompts/ocr/v3.txt) sépare transcription, observations et descriptions d’image.
Pour chaque photo, Inkling propose un court paragraphe en français si des éléments
sont clairement visibles. La description se limite aux détails discernables, et
les légendes ou inscriptions lisibles restent dans la transcription. Une page sans
photo exploitable reçoit une description vide.
Le modèle répond en trois sections de texte, sans JSON ni schéma contraint dans l’appel
Ollama. Les demandes de JSON pouvaient
déclencher une répétition d'espaces sur la page 5 de Mancha 4 avec Inkling/MLX.
Les sections sont validées et converties localement dans le format habituel ; un
JSON valide reste accepté si le modèle en produit spontanément. Les observations
restent séparées du texte indexable, et la réponse brute est conservée.
Les images sont rendues une par une à 200 DPI, limitées à 2400 pixels sur le grand côté ; elles
sont temporaires. Les inférences sont séquentielles, à température zéro, sans délai
maximal côté application ni plafond de tokens de génération (`num_predict=-1`).
Les limites propres au modèle et au serveur restent applicables ; une génération
qui boucle peut donc rester en cours. Les réponses incomplètes ou invalides restent refusées.

La progression et chaque page terminée sont sauvegardées. Après une erreur ou un
redémarrage, sélectionner le document et « Reprendre la transcription ». Dans « Téléchargement et nouvelle lecture », « Relire cette page »
remplace uniquement la page sélectionnée et conserve sa version antérieure. La reprise
exige le même PDF, modèle (empreinte), prompt et paramètres ; un changement crée une
nouvelle série, en conservant l’ancienne dans les données OCR.
Le seul retrait de l’ancien plafond de 16384 tokens conserve les pages terminées
si le PDF, le modèle, le prompt et les autres paramètres sont identiques.

Un document transcrit reçoit l’état **OCR à vérifier** et reste exclu de la recherche.
Comparer le texte et les descriptions à la page originale. Corriger ou effacer une
description dans le champ **Description d’image**. Séparer les photos d’une même page
par une ligne vide. « Ajouter à la recherche » enregistre et indexe le texte et les
descriptions vérifiés. Les observations restent consultables dans l’onglet OCR.
L’OCR intégré conserve automatiquement le PDF reçu et les pages physiques lors de
l’ajout au dossier. Les résultats de recherche ouvrent la page d’origine du passage
ou de la description d’image. Une description peut également être citée en mode Général. Les marqueurs d’incertitude
restent visibles dans la transcription.
Une correction d’un document déjà indexé le retire de la recherche jusqu’à une nouvelle
publication. Il faut une lecture OCR terminée et au moins du texte transcrit ou une
description pour publier un document. Un PDF composé uniquement de photos peut donc
être publié si une description a été vérifiée.
La segmentation, la reformulation et le reranking continuent d’utiliser Qwen sur le
serveur configuré, comme pour les PDF numériques.

Les exports Markdown et JSON sont disponibles dans l’onglet. Le fichier durable
`web_data/<document_id>.ocr.json`, adjacent au PDF original, conserve réponses brutes,
prompt, empreinte du modèle, corrections et version approuvée. Il est indépendant des
générations d’index : une reconstruction réutilise la version approuvée sans relancer
Inkling. Le déplacement conserve ce fichier ; la suppression confirmée du document
le retire avec le PDF. Les anciennes générations et sauvegardes restent conservées.
La génération de descriptions s’applique aux lectures OCR effectuées avec le prompt V3.
Les documents déjà indexés peuvent être enrichis en renseignant le champ puis en
republiant le document depuis l’onglet OCR. Les imports numériques passent par le parcours
OCR pour obtenir une description automatique.

Les tests OCR utilisent des pages synthétiques et un serveur simulé. Une vérification
réelle sur manuscrits reste nécessaire pour évaluer omissions et lectures incertaines.


### Préparation OCR indépendante

Les nouvelles transcriptions sont conservées dans un périmètre technique réservé (`__ocr_workspace__`), invisible dans la liste des dossiers et non indexé tant que l’utilisateur ne publie pas. Le catalogue impose un dossier à chaque document : ce périmètre réutilise les contrats existants sans rattacher l’OCR au dossier d’enquête actif. `submit(..., ocr=True)` refuse désormais tout autre périmètre. La préparation et le lecteur OCR restent accessibles sans dossier d’enquête sélectionné.

Après vérification, « Ajouter à la recherche » exige une destination active explicitement choisie. Le backend valide cette destination, transfère les références par le mécanisme de déplacement existant, puis indexe les contenus approuvés dans ce dossier. Les documents déjà rattachés par l’ancienne version ne sont ni déplacés ni supprimés automatiquement : ils restent accessibles sous « Anciennes transcriptions de ce dossier », sans possibilité d’y lancer de nouveaux imports OCR. La publication de ces transcriptions demande également une destination explicite.

Cette évolution nécessite un redémarrage du backend. Ne pas interrompre un OCR en cours sans décision explicite de l’utilisateur ; attendre sa fin ou convenir d’une interruption conservant les pages déjà transcrites. Avant activation, l’interface signale l’indisponibilité de l’espace de préparation.


## Mode Général

L’onglet Général affiche une synthèse du dossier, développable par thème, document et section, avec liens vers les sources et pages physiques. Les synthèses sont générées
après publication de chaque nouvel import dans une file indépendante : un échec
n’annule pas l’indexation. Pour un dossier existant, cliquer sur **Préparer la synthèse** ;
le même bouton relance une préparation en erreur. Après redémarrage, la reprise est
explicite et réutilise les nœuds déjà sauvegardés. Qwen et son tunnel sont nécessaires
pour préparer les synthèses et répondre à une question inédite, pas pour consulter une
synthèse déjà disponible. Les générations utilisent le transport existant avec un budget de sortie borné.
Le délai par appel est de 90 secondes en préparation et de 30 secondes pour une question.

La couverture indique les documents publiés disposant d’un artefact compatible et le
nombre de documents exclus. Les champs JSON historiques et documents non indexés sont
exclus. Une synthèse disponible peut donc être partielle. Les résumés suivent la langue
du dossier (français si non définie), les réponses suivent la langue de l’interface.
Les déclarations doivent rester attribuées ; citations valides et exactitude de
l’interprétation sont deux propriétés distinctes. Une omission ne démontre jamais
l’absence d’information dans tout le dossier.

Les questions utilisent le résumé global et jusqu’à deux thèmes et deux documents sélectionnés
localement par recouvrement lexical, puis les extraits originaux entiers qui tiennent
dans un contexte borné. Cette sélection simple peut manquer des nuances : utiliser
**Approfondir en recherche** pour une question précise. Les réponses réussies sont
mises en cache en mémoire (32 entrées), par question, langue et révision du dossier.

Les nœuds dérivés sont stockés dans `web_data/summaries.sqlite`, séparément du catalogue
et des collections d’extraits. Les empreintes incluent sources, périmètre, langue,
configuration du modèle et prompt. Une modification rend les anciennes synthèses
inaccessibles ; utiliser **Préparer la synthèse** pour actualiser après une mutation.
Déplacements, suppressions et changements de langue purgent les caches du dossier.
Les nœuds d’un import remplacé peuvent subsister comme checkpoints jusqu’à une purge
du dossier ; les sauvegardes ne sont pas effacées automatiquement.

API : `GET /api/dossiers/{id}/overview` consulte sans appel modèle ; `POST` au même
chemin prépare ou reprend ; `POST /api/dossiers/{id}/general/questions` accepte
`question` et `language` (`fr`, `en`, `es`, `ar`). Les références ne sont jamais des
chemins système. Les lectures chaudes réutilisent l’instantané tant que les artefacts
et métadonnées n’ont pas changé. Aucun objectif chiffré de latence ou de qualité
sémantique n’est encore validé sur le serveur distant.

## Analyse documentaire

Sous **Rechercher → Analyse documentaire**, sélectionnez les pièces disponibles du
dossier actif ou ajoutez directement des PDF numériques et des fichiers texte. Les
deux peuvent être combinés. La sélection des pièces à analyser est indépendante du filtre de recherche spécifique. Les dépôts directs sont traités le temps de la requête et conservés dans le navigateur pendant la session
d’interface. Sillage ne fixe pas de plafond en octets pour le dépôt. Les limites de traitement PDF et texte s’appliquent. Les dépôts directs n’alimentent ni le dossier ni son index. Pour un scan, utilisez
l’onglet OCR puis sélectionnez la transcription publiée dans le dossier.

Posez une question en précisant les éléments à relever. Les constats apparaissent
par pièce au fil du traitement. Chaque
extrait ouvre le lecteur de sources, à la page physique si elle est connue. Les
écarts mineurs d’espaces ou de ponctuation typographique sont tolérés lorsque
le passage peut être localisé sans ambiguïté. Le lecteur restitue le texte source. Le
traitement peut être arrêté et relancé depuis les mêmes pièces. Les résultats
d’une exécution restent en mémoire dans l’onglet jusqu’à la suivante ou au
rechargement de la page.

L’analyse utilise Qwen et son tunnel. Les pièces indexées profitent de la
priorisation BGE-M3 si elle est disponible. L’indicateur de couverture compte les
sections traitées, celles en erreur et les citations non localisées. Une citation
non localisée écarte seulement le constat concerné. Sillage tente une relecture
ciblée si un extrait manque ou atteint le bord d’une section. Les constats déjà
affichés peuvent être mis à jour avec un extrait plus complet lorsque les sections
se chevauchent. En cas de panne du service modèle, une pièce
peut aussi contenir des sections non parcourues. Même avec une couverture complète,
Qwen peut omettre un constat ou mal interpréter un extrait.
