# Sillage — guide d’exploitation

Installer, lancer et utiliser l’application. Les composants et les contrats sont dans l’[architecture](wiki/Architecture.md), les mesures dans les [sources](wiki/Sources.md). Dans l’interface, le bouton **Aide** explique quand utiliser chaque mode.

## Installation

Prérequis : Python 3.10+, Node.js 22.12+, pnpm, et `pdftoppm` (Poppler) pour l’OCR. Depuis la racine :

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-web.txt
cd frontend && pnpm install --frozen-lockfile && cd ..
```

Sur un nouveau poste, télécharger BGE-M3 à la révision applicative (Internet requis une seule fois ; le cache local sert ensuite) :

```bash
PYTHONPATH=src .venv/bin/python - <<'PYTHON'
from web.index_config import BGE_CONFIG, create_embedder
embedder = create_embedder(BGE_CONFIG.model_copy(update={'local_files_only': False}))
print(embedder.profile.model_name, embedder.profile.revision)
PYTHON
```

Puis, serveurs arrêtés, initialiser le catalogue fictif et construire la génération BGE-M3 :

```bash
.venv/bin/python src/import_catalog.py
PYTHONPATH=src .venv/bin/python -m web.migrate_index
```

Sur un poste déjà installé, conserver `catalogue.sqlite` et `web_data/` : aucune réindexation n’est nécessaire pour démarrer. **Sans manifeste `web_data/active_index.json`, le code charge un profil de compatibilité MiniLM, pas BGE-M3.**

## Démarrage

```bash
./scripts/start-web.sh
```

Ouvrir **http://127.0.0.1:5173**. `Ctrl+C` arrête l’interface (port 5173) et l’API (port 8000). Le lanceur refuse de démarrer si un port est occupé : un seul backend doit ouvrir le stockage Qdrant local.

Contrôler le profil chargé avec `curl --fail http://127.0.0.1:8000/api/health` : la référence indique `retrieval.model=BAAI/bge-m3` et `retrieval.preparation=contexte_coherent`. Ce contrôle ne teste pas la connexion à Qwen ; `GET /api/health/services` l’indique pour Qwen et Inkling (`ok`, `unreachable` ou `unknown`, sonde de 3 s mise en cache 15 s).

Lancement manuel, dans deux terminaux : `.venv/bin/python -m uvicorn web.app:app --app-dir src --host 127.0.0.1 --port 8000`, puis `cd frontend && pnpm dev`.

L’application écoute sur la boucle locale, sans authentification. Elle est destinée à une démonstration sur ce poste ; ne pas la publier telle quelle.

## Qwen distant

Qwen (via Ollama) segmente les PDF, reformule les questions, juge la pertinence, rédige les synthèses, analyse les pièces et traduit. L’import de fichiers texte fonctionne sans lui, et une recherche sur des documents déjà indexés se replie sur le classement cosinus s’il est indisponible. Le navigateur ne contacte jamais Ollama.

```bash
ssh -N -o ExitOnForwardFailure=yes \
  -o ServerAliveInterval=15 -o ServerAliveCountMax=3 \
  -L 127.0.0.1:11435:127.0.0.1:11434 wired-insa
```

Garder ce terminal ouvert (accès réseau ou VPN INSA requis). Diagnostic : `curl --fail --max-time 5 http://127.0.0.1:11435/api/tags`.

Variables facultatives, à définir **avant** le démarrage :

| Variable | Rôle | Défaut |
|---|---|---|
| `SPOC_OLLAMA_URL` | URL locale du tunnel | `http://127.0.0.1:11435` |
| `SPOC_OLLAMA_MODEL` | Modèle Qwen | `qwen3.8:27b-mlx` |
| `SPOC_OCR_URL`, `SPOC_OCR_MODEL` | Serveur et modèle vision Inkling | même tunnel, `inkling-2-mini:26b-a5b-nvfp4` |
| `SPOC_RERANK_CANDIDATES` | Candidats par défaut côté serveur (1 à 100) | 30 |
| `SPOC_WEB_DATA` | Répertoire de travail web | `web_data/` |

Ne pas changer `SPOC_WEB_DATA` sur une session alimentée : le catalogue et les chemins du manifeste ne suivent pas.

## Démonstration

Deux PDF fictifs sont fournis dans `data/demo/`, non préindexés.

1. Sélectionner `DOS001`, importer `dossier-a-temoignages.pdf`, attendre « Indexé ».
2. Demander « Qui a récupéré le sac de Sami ? » ou « Le décès de Lina à Port-Lys est-il confirmé ? », puis ouvrir la source d’un passage.
3. Sélectionner `DOS002`, importer `dossier-b-homonyme.pdf` et vérifier que la recherche ne mélange jamais les dossiers.

Régénérer ces PDF : `.venv/bin/python scripts/create_demo_pdfs.py`.

## Imports

- **PDF numériques** : jusqu’à 1 000 pages et 2 millions de caractères extraits (pypdf). Un PDF protégé, illisible ou contenant une page sans texte est refusé : passer par l’[OCR](#ocr-inkling). Qwen propose le découpage ; les frontières sont ancrées sur le texte source, qui est conservé en entier. Si la proposition est invalide, le document est indexé en extraits techniques avec un avertissement ; une panne réseau ou une sortie tronquée donne une erreur à réessayer.
- **Fichiers texte** (toute extension, UTF-8 ou UTF-16/32 avec BOM, 2 millions de caractères) : découpage local par paragraphes et phrases autour de 1 400 caractères, sans Qwen et sans pages. Markdown et HTML restent du texte brut. Word, Excel, ODT et archives ne sont pas extraits.
- **Documents longs** : au-delà de 8 000 caractères, le découpage Qwen procède par fenêtres de 6 000 caractères avec contexte. Chaque fenêtre terminée est sauvegardée ; après une panne, réimporter le même fichier dans le même dossier reprend les fenêtres compatibles.
- **Transcription avec PDF original** : importer le fichier Markdown et joindre son PDF dans « PDF original de la transcription ». Les titres `## Page N` doivent suivre les pages physiques. Pour une transcription déjà importée : `POST /api/dossiers/<dossier>/documents/<document>/original-pdf` avec un champ `file`.
- **File d’import** : séquentielle, journalisée dans `web_data/jobs.sqlite`. Un import interrompu devient une erreur au redémarrage ; « Réessayer » réutilise le fichier reçu. Un doublon dans le même dossier renvoie vers l’existant.

Les passages trop longs sont subdivisés avec le tokenizer de BGE-M3, sans troncature. Un document n’est recherchable qu’une fois sa tâche terminée.

### Durée des imports

Aucun délai local n’est imposé à un import : la segmentation Qwen et l’OCR attendent sans limite, indépendamment des délais des recherches. Une panne de connexion ou une limite du serveur distant peut toujours interrompre le traitement ; une génération qui boucle peut rester en cours.

## Recherche sémantique

La question est reformulée par Qwen, encodée par BGE-M3, puis comparée aux passages du dossier sélectionné (et des documents cochés). Qwen reclasse ensuite les candidats en jugeant la **question originale**. L’API n’accepte que `mode=semantic`.

- **Curseurs** : 1 à 100 passages examinés (`candidate_k`, 30 par défaut) et 1 à 100 résultats affichés (`top_k`, 5 par défaut). Des valeurs élevées ralentissent la recherche.
- **Diversifier les documents** (`diversify`, désactivé par défaut) : réserve la moitié du budget de candidats aux meilleurs passages globaux et le reste au meilleur passage de chaque autre document.
- **Reformulation** : des contrôles conservateurs (noms, nombres, négation, incertitude) peuvent la refuser ; la question originale est alors utilisée.
- **Reranking** : Qwen attribue à chaque passage retenu une catégorie (`direct`, `partial`, `context`, `unrelated`) et une justification facultative. Les textes affichés restent ceux de la source. Les candidats sont jugés par lots ; au-delà de 12 résultats, la fusion finale s’appuie sur les jugements des lots, avec un avertissement.
- **Repli** : réponse invalide, délai ou modèle occupé donnent le classement cosinus avec un avertissement, sans bilan.
- **Recherche rapide** (`analysis: false`) : ni reformulation ni jugement Qwen ; la question est encodée telle quelle et les passages sont classés par similarité. Réponse immédiate, `reranking.status = "skipped"`, sans bilan ni catégories. Utile quand Qwen est indisponible.
- **Cache** : les 32 dernières analyses réussies sont gardées en mémoire ; redémarrer le backend le vide.

Le score affiché est une similarité cosinus : il ne fixe pas l’ordre final et n’est pas une probabilité de vérité. Les catégories et justifications sont des jugements du modèle, à vérifier dans la source.

### Prompts actifs

| Étape | Consignes par défaut | Sélection dans le code |
|---|---|---|
| Reformulation | [V5 multilingue](prompts/query_rewriting/v5-multilingual.txt) | [query_rewriting.py](src/query_rewriting.py) |
| Segmentation PDF | [V4 multilingue](prompts/segmentation/v4-multilingual.txt) | [ingestion.py](src/ingestion.py) |
| Reranking | [V3 multilingue](prompts/reranking/v3-multilingual.txt) | [reranking.py](src/reranking.py) |
| OCR | [V3](prompts/ocr/v3.txt) | [ocr.py](src/ocr.py) |
| Synthèses, analyse documentaire, traduction | Intégrées au code | [summaries.py](src/summaries.py), [document_analysis.py](src/web/document_analysis.py), [excerpt_translation.py](src/excerpt_translation.py) |

Le prompt [V2 exemples](prompts/segmentation/v2-exemples.txt) ne sert qu’au profil de compatibilité sans manifeste. Modifier un prompt ne redécoupe pas les documents déjà indexés.

### Langue majoritaire du dossier

À la création d’un dossier, ou dans **Gérer le dossier**, choisir la langue majoritaire de ses documents : `fr`, `en`, `es`, `ar` ou non définie. Ce réglage est indépendant de la langue de l’interface.

Une langue définie remplace les trois premiers prompts du tableau par le jeu `prompts/case_languages/v1/<langue>.json` : la question est reformulée dans cette langue, et les futurs découpages PDF utilisent ses consignes. L’index existant n’est pas modifié. Sans langue définie, les prompts multilingues par défaut s’appliquent.

L’API expose `document_language` dans `POST /api/dossiers` et `PATCH /api/dossiers/{id}` ; l’omettre dans un PATCH conserve le réglage, `null` le réinitialise.

### Traduire les extraits

L’interface existe en français, anglais, espagnol et arabe (lecture de droite à gauche). Un bouton traduit à la demande un passage, un titre, une justification, une page OCR ou le contenu du lecteur vers la langue de l’interface. La traduction reste en mémoire dans la vue ; **Afficher l’original** permet de comparer. Les boutons sont masqués quand la langue du dossier est celle de l’interface. Une traduction automatique peut altérer le sens : les citations, positions et pages restent celles du texte original.

## Analyse documentaire

Sous **Rechercher → Analyser des pièces une à une**, sélectionner des pièces du dossier ou déposer directement des PDF numériques et des fichiers texte, puis poser une question en précisant les éléments à relever. Les dépôts directs ne sont ni conservés ni indexés ; pour un scan, publier d’abord sa transcription OCR.

Chaque pièce est lue en entier, par sections chevauchantes, et les constats arrivent au fil du traitement. Chaque citation doit être retrouvée dans le texte source avant d’être affichée, puis ouvre le lecteur à la bonne page. L’indicateur de couverture compte les sections traitées, celles en erreur et les citations non localisées. Même avec une couverture complète, Qwen peut omettre un constat ou mal interpréter un extrait.

## Vue d’ensemble

L’onglet **Vue d’ensemble** affiche une synthèse du dossier, développable par thème, document et section, avec liens vers les sources. Elle est préparée après chaque import dans une file indépendante ; pour un dossier existant ou après une erreur, cliquer sur **Préparer la synthèse**. Consulter une synthèse disponible ne demande pas Qwen ; en préparer une ou poser une question inédite, si.

- La couverture indique les documents inclus et exclus : une synthèse peut être partielle.
- Les résumés suivent la langue du dossier (français si non définie), les réponses celle de l’interface.
- Une question s’appuie sur le résumé global, deux thèmes et deux documents choisis par recouvrement lexical. Pour une question précise, utiliser **Chercher les passages précis**.
- Déplacements, suppressions et changements de langue rendent la synthèse obsolète : la préparer à nouveau.

Les synthèses sont des données dérivées, stockées dans `web_data/summaries.sqlite`. Une citation valide ne garantit pas l’exactitude de l’interprétation, et une omission ne démontre pas l’absence d’information dans le dossier.

### Chronologie

Le bouton **Chronologie** de la vue d’ensemble affiche les mentions datées relevées dans les pièces publiées, par année et par mois, filtrables par document et par personne citée (noms tels qu’écrits). Elle est préparée après chaque import ; **Compléter la chronologie** relance seulement les sections en erreur.

Une mention est le relevé de ce qu’un passage dit, **pas un fait établi**. Chaque entrée affiche la citation exacte, un résumé automatique, sa modalité (affirmé, rapporté, incertain, nié) et le signal « Date déduite » quand l’année ne figure pas dans l’expression de date. Une citation ou une date que le code ne retrouve pas dans la source est rejetée.

Limites : les oublis du modèle sont invisibles, la couverture ne compte que les sections lues. Une mention à cheval sur deux sections peut être perdue, et un repère relatif (« la veille ») sans date voisine reste « sans date exploitable ». La préparation ajoute un appel Qwen par tranche de 4 500 caractères.

API : `GET` et `POST /api/dossiers/{id}/overview`, `GET` et `POST /api/dossiers/{id}/chronology`, `POST /api/dossiers/{id}/general/questions`.

## OCR Inkling

L’onglet **Numériser un scan** transcrit un scan avec le modèle vision Inkling, sur le serveur du tunnel. Il travaille dans un espace de préparation indépendant des dossiers.

1. Choisir un PDF puis « Lancer la transcription ». Les pages sont rendues une à une à 200 DPI et lues séquentiellement ; chaque page terminée est sauvegardée.
2. Le document passe à l’état **OCR à vérifier** et reste exclu de la recherche. Comparer chaque page au scan, corriger la transcription et les descriptions d’image (une ligne vide sépare deux photos).
3. « Ajouter à la recherche » exige de choisir un dossier de destination, puis indexe le texte et les descriptions approuvés. Les résultats ouvrent la page d’origine.

Après une erreur ou un redémarrage, « Reprendre la transcription » continue depuis les pages terminées ; « Relire cette page » remplace une seule page. Corriger un document déjà publié le retire de la recherche jusqu’à la publication suivante.

Le fichier `web_data/<document_id>.ocr.json`, adjacent au PDF, conserve réponses brutes, corrections et version approuvée. Une reconstruction d’index réutilise la version approuvée sans relancer Inkling. Les exports Markdown et JSON sont disponibles dans l’onglet.

### Préparation OCR indépendante

Les nouvelles transcriptions appartiennent au dossier technique `__ocr_workspace__`, invisible dans la liste des dossiers. Les transcriptions rattachées à un dossier par une version antérieure restent accessibles sous « Anciennes transcriptions de ce dossier ». Ne pas interrompre un OCR en cours sans décision explicite.

## Carnet de l’enquêteur

L’onglet **Carnet** conserve ce que l’enquêteur déduit d’un dossier. Rien n’y est ajouté par Qwen : un texte copié d’une pièce porte l’étiquette « Extrait exact de la pièce », et ce qu’écrit l’enquêteur est signalé en jaune « surligneur ». Le carnet est stocké dans `web_data/workspace.sqlite`, séparé de l’index. **Sauvegardez ce fichier avec le catalogue : il ne peut pas être régénéré.**

- **Passages épinglés** : le bouton « Épingler » figure sur chaque résultat de recherche, chaque constat d’analyse, chaque source de la synthèse et chaque mention de la chronologie. Après un épinglage, « Voir dans le carnet » mène au passage. Le serveur refuse un extrait qu’il ne retrouve pas dans la source. Chaque passage reçoit un statut (« À vérifier », « Confirmé », « Contredit », « Écarté ») et une annotation.
- **Notes** : titre, texte brut et passages épinglés liés.
- **Protagonistes et relations** : personnes, lieux, organisations, avec leurs variantes de nom telles qu’écrites dans les pièces. Deux protagonistes ne sont jamais fusionnés automatiquement. Une relation relie deux protagonistes par un libellé libre, avec statut et passages à l’appui. Le graphe indique le type par la forme du nœud et le statut par le trait ; la liste sous le graphe en est la version textuelle.
- **Événements** : faits datés établis par l’enquêteur (dates AAAA, AAAA-MM ou AAAA-MM-JJ, années 1000 à 2100), reliés à des protagonistes et à des passages. Une date invalide est refusée, jamais corrigée. Une mention de la chronologie peut être épinglée avec sa mention d’origine.
- **Journal des recherches** : chaque recherche, analyse ou question sur la vue d’ensemble est notée automatiquement, avec la question et les passages proposés à ce moment-là. « Reposer la question » la relance. Le journal est une trace : on peut supprimer une entrée ou le vider, pas la modifier. Un échec d’enregistrement n’interrompt pas la recherche.
- **Export Markdown** : « Exporter → Texte Markdown » télécharge un fichier où notes et relations renvoient aux passages cités par un numéro.
- **Rapport imprimable** : page HTML autonome (événements, protagonistes, relations, notes, passages avec statut, journal), à imprimer ou enregistrer en PDF depuis le navigateur.
- **Sauvegarde** : fichier JSON complet du carnet d’un dossier. La restauration depuis ce fichier n’est pas encore disponible ; la sauvegarde de référence reste la copie de `workspace.sqlite`.

Le carnet d’un dossier archivé reste lisible et exportable, mais n’est plus modifiable.

Une sélection faite dans le lecteur peut être épinglée : le serveur la retrouve dans la source aux blancs près et conserve le texte exact de la pièce.

API, sous `/api/dossiers/{id}/workspace` : `GET` (état complet, avec `history`), `GET /export`, `GET /report`, `GET /backup`, puis `POST`, `PATCH` et `DELETE` sur `/items`, `/notes`, `/entities`, `/relations` et `/events` ; `POST` et `DELETE` sur `/history` (`DELETE /history` vide le journal). Le schéma passe en version 2 au premier démarrage ; garder une copie de `workspace.sqlite` avant la mise à jour.

## Gestion des dossiers et des documents

- **Dossiers** : créer, renommer, archiver et restaurer. Un dossier archivé reste lisible mais refuse imports et recherches.
- **Déplacer** un document transfère ses passages, son journal d’import et ses associations vers un autre dossier actif. Un import en cours ou un doublon dans la destination est refusé. Les passages épinglés dans le [carnet](#carnet-de-lenquêteur) restent dans le dossier d’origine, signalés « Pièce déplacée vers un autre dossier ».
- **Supprimer** un document ou un dossier demande une confirmation explicite (`confirmed=true` côté API) et est refusé pendant un import (HTTP 409). La suppression retire catalogue, passages, tâches, fichiers reçus et artefacts actifs ; elle ne purge ni les sauvegardes ni les anciennes générations d’index. Les passages épinglés d’un document supprimé restent lisibles dans le carnet ; supprimer un dossier supprime aussi son carnet.

Les journaux `document-move.json` et `document-delete.json` terminent ou annulent une mutation interrompue au redémarrage. Si la restauration échoue, le démarrage est refusé tant que la cohérence n’est pas rétablie.

## Reconstruction de l'index BGE-M3

À faire seulement pour une nouvelle génération d’index, serveurs arrêtés, tunnel Qwen ouvert et sans import en cours :

```bash
PYTHONPATH=src .venv/bin/python -m web.migrate_index
./scripts/start-web.sh
```

La migration écrit une génération distincte dans `web_data/indexes/`, vérifie empreintes, références et décomptes, puis remplace `active_index.json` en dernier. Un PDF en repli technique interrompt la migration avant activation. Le carnet de l’enquêteur n’est pas touché.

`previous_index.json` référence la génération précédente. La réactiver revient à copier ce fichier sur `active_index.json`, serveurs arrêtés. **Ne jamais le faire après un déplacement ou une suppression de document** : le manifeste ne restaure ni le catalogue ni les fichiers. Les documents importés depuis la migration apparaissent alors « Non indexé » jusqu’à leur réimport.

## Vérifications

Les commandes de test sont dans le [README](README.md#vérifications). Les tests utilisent de vrais stockages SQLite et Qdrant temporaires avec des modèles simulés : ils vérifient les contrats, pas la qualité de BGE-M3, de Qwen ou d’Inkling.
