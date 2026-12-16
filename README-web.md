# Sillage — guide d’exploitation

Installer, lancer et utiliser l’application. Les composants et les contrats sont dans l’[architecture](wiki/Architecture.md), les mesures dans les [sources](wiki/Sources.md). Dans l’interface, le bouton **Aide** explique quand utiliser chaque mode.

## Installation

Prérequis : Python 3.10+, Node.js 22.12+, pnpm, `pdftoppm` (Poppler) pour l’OCR et LibreOffice (`soffice`) pour convertir les fichiers bureautiques. Sans LibreOffice, ces fichiers échouent à l’import avec un message explicite ; les autres formats ne sont pas touchés. Depuis la racine :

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

Contrôler le profil chargé avec `curl --fail http://127.0.0.1:8000/api/health` : la référence indique `retrieval.model=BAAI/bge-m3` et `retrieval.preparation=contexte_coherent`. Ce contrôle ne teste pas la connexion à Qwen ; `GET /api/health/services` l’indique pour Qwen et le modèle OCR (`ok`, `unreachable` ou `unknown`, sonde de 3 s mise en cache 15 s).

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
| `SPOC_OLLAMA_MODEL` | Modèle Qwen | `qwen4:35b-a3b-nvfp4` |
| `SPOC_OCR_URL`, `SPOC_OCR_MODEL` | Serveur et modèle vision de l’OCR | même tunnel, `qwen4:35b-a3b-nvfp4` |
| `SPOC_OCR_PARALLEL` | Pages OCR envoyées ensemble au serveur | `2` |
| `SPOC_RERANK_CANDIDATES` | Candidats par défaut côté serveur (1 à 100) | 50 |
| `SPOC_SEGMENTATION` | Découpage des PDF : `cuts` (points de coupe, recopie du texte en secours) ou `copy` (Qwen recopie le texte, points de coupe en secours) | `cuts` |
| `SPOC_WEB_DATA` | Répertoire de travail web | `web_data/` |

Ne pas changer `SPOC_WEB_DATA` sur une session alimentée : le catalogue et les chemins du manifeste ne suivent pas.

## Démonstration

Deux PDF fictifs sont fournis dans `data/demo/`, non préindexés.

1. Sélectionner `DOS001`, importer `dossier-a-temoignages.pdf`, attendre « Indexé ».
2. Demander « Qui a récupéré le sac de Sami ? » ou « Le décès de Lina à Port-Lys est-il confirmé ? », puis ouvrir la source d’un passage.
3. Sélectionner `DOS002`, importer `dossier-b-homonyme.pdf` et vérifier que la recherche ne mélange jamais les dossiers.

Régénérer ces PDF : `.venv/bin/python scripts/create_demo_pdfs.py`.

## Imports

L’onglet **Pièces** propose « Importer un dossier » et « Ajouter des pièces ». L’enquêteur choisit un dossier de son disque (ou le dépose) : Sillage parcourt tous ses fichiers, sous-dossiers compris, et affiche un bilan avant l’envoi (nombre de fichiers par type, taille, fichiers ignorés avec leur raison). La destination est le dossier d’enquête actif, où le dossier choisi devient un sous-dossier, ou un nouveau dossier d’enquête portant son nom. L’arborescence du disque est reproduite en [sous-dossiers](#gestion-des-dossiers-et-des-documents). Les fichiers sont envoyés un par un ; « Arrêter l’envoi » laisse les fichiers déjà reçus suivre leur traitement. Un fichier identique déjà présent dans le dossier d’enquête n’est pas importé deux fois.

- **Formats** ([file_formats.py](src/file_formats.py)) :
  - PDF : entièrement numérique, son texte est extrait par pypdf ; dès qu’une page n’a pas de texte numérique, tout le document passe à l’[OCR](#ocr) automatiquement.
  - Bureautique (Word, ODT, RTF, WordPerfect, Pages, PowerPoint, ODP, Keynote, Excel, ODS, Numbers) : converti en PDF par LibreOffice (10 minutes au plus par fichier), puis traité comme un PDF. Le fichier d’origine reste téléchargeable depuis le menu de la pièce. Un grand tableur se découpe en pages peu lisibles.
  - Images (JPEG, PNG, TIFF multipage, BMP, GIF, WebP, HEIC) : une page de PDF par image, orientée selon l’EXIF, puis OCR : le modèle transcrit le texte visible et décrit la photo.
  - Courriels (`.eml`, `.msg` Outlook) : en-têtes et corps indexés comme texte ; chaque pièce jointe devient une pièce à part, nommée « courriel › pièce jointe », dans le même sous-dossier.
  - HTML : converti en texte (scripts et styles retirés).
  - Audio (MP3, WAV, M4A, AAC, OGG, OGA, Opus, FLAC, WMA, AMR) : original conservé et [transcription locale horodatée](#transcription-audio), jusqu’à deux heures par fichier.
  - Texte (UTF-8 ou UTF-16/32 avec BOM, toute autre extension non listée) : découpage local par paragraphes et phrases autour de 1 400 caractères, sans Qwen et sans pages. Markdown, CSV et JSON restent du texte brut. Un fichier binaire non reconnu est refusé.
  - Ignorés et listés au bilan : vidéo, archives (à extraire d’abord), programmes et fichiers système (`.DS_Store`, `Thumbs.db`…).
- **PDF numériques** : jusqu’à 100 000 pages et 50 millions de caractères extraits (pypdf), plafonds de sécurité mémoire fixés dans [config.py](src/config.py). Un PDF protégé, illisible ou trop long en pages est refusé dès l’envoi ; un excès de caractères n’apparaît qu’à l’extraction, après la mise en file. Les pages sans texte numérique sont transcrites par l’OCR, puis fusionnées avec le texte des autres pages ; un PDF entièrement scanné passe tout entier à l’OCR. Qwen propose le découpage ; les frontières sont ancrées sur le texte source, qui est conservé en entier. Si la proposition est invalide ou tronquée (limite de génération atteinte), la partie concernée est indexée en extraits techniques avec un avertissement ; seule une panne réseau donne une erreur à réessayer.
- **Documents longs** : au-delà de 8 000 caractères, le découpage Qwen procède par fenêtres de 6 000 caractères avec contexte. Chaque fenêtre terminée, y compris en repli, est sauvegardée ; après une panne, réimporter le même fichier dans le même dossier reprend les fenêtres compatibles. Une fenêtre en repli ne retire pas les titres des autres. Quand la recopie d’une fenêtre est refusée deux fois ou tronquée, Qwen reçoit le texte en phrases numérotées et n’indique plus que le numéro où commence chaque passage : le repli technique ne subsiste que si cette réponse est elle-même inutilisable. Une fenêtre restée en repli lors d’un import antérieur est ainsi retentée quand la pièce est redécoupée. Un PDF de 4 millions de caractères représente plus de 700 fenêtres, donc plusieurs heures de découpage ; la synthèse, puis la chronologie et le relevé des noms (un appel Qwen par tranche de 4 500 caractères chacun) s’y ajoutent.
- **Transcription avec PDF original** : importer le fichier Markdown et joindre son PDF dans « PDF original de la transcription ». Les titres `## Page N` doivent suivre les pages physiques. Pour une transcription déjà importée : `POST /api/dossiers/<dossier>/documents/<document>/original-pdf` avec un champ `file`.
- **Files de traitement** : l’indexation, l’OCR et l’audio ont chacun une file séquentielle, journalisée dans `web_data/jobs.sqlite`. L’indexation des pièces numériques avance pendant les transcriptions. Un import interrompu devient une erreur au redémarrage. Pour le relancer depuis **Pièces**, réutilisez le fichier déjà reçu avec **Relancer la préparation**. L’OCR interrompu dispose de sa propre action **Reprendre l’OCR**. Un doublon dans le même dossier renvoie vers l’existant. Une tâche en attente affiche celle qui la précède dans sa file, tous dossiers confondus.

Les passages trop longs sont subdivisés avec le tokenizer de BGE-M3, sans troncature. Un document n’est recherchable qu’une fois sa tâche terminée.

### Durée des imports

La segmentation Qwen attend sans délai local, indépendamment des délais des recherches. L’OCR n’a pas de durée maximale par page, mais un serveur resté muet dix minutes (connexion perdue, par exemple) fait redemander la page une fois, puis placer la pièce dans « à régler » ; « Reprendre l’OCR » repart de cette page. Une panne de connexion ou une limite du serveur distant peut toujours interrompre le traitement. Une page d’OCR dont la réponse recommence au début est coupée après sa première série de sections. Une réponse qui répète sans fin un motif court (par exemple « [illegible] ») ou dépasse 40 000 caractères est coupée : la page garde le texte lu avant la boucle et une observation « Answer cut by Sillage », puis l’OCR continue ; la page reste « OCR non relu » et peut être relue. Pour l’audio, chaque conversion dispose de dix minutes et la transcription de trois heures.

### Transcription audio

Sillage transcrit les enregistrements importés individuellement ou dans un dossier. Il conserve le fichier d’origine et utilise la langue documentaire du dossier lorsqu’elle est renseignée. Les recherches par sens et par mot exact, l’analyse de pièce et la vue d’ensemble exploitent le texte publié. Les résultats signalent **Transcription non relue**. Ouvrir un résultat audio place le lecteur au début de l’extrait, ou au mot trouvé si son horodatage est disponible.

Dans **Pièces → Transcription**, choisir un passage cale le lecteur à son début. Corriger les passages, cocher **J’ai relu toute la transcription** après vérification complète, puis utiliser **Publier dans la recherche**. La nouvelle version devient recherchable une fois l’indexation terminée. La transcription horodatée peut être téléchargée en TXT et l’original reste disponible depuis le menu de la pièce. Les horodatages des passages corrigés restent accessibles au niveau du passage. Les voix ne sont pas étiquetées.

La transcription utilise FFmpeg (avec l’encodeur `libmp3lame`) et CrispASR 0.8.59 avec le modèle Cohere Transcribe 2 2B Q5_K, sur le processeur du serveur Sillage. Par défaut, placer le dossier de distribution de CrispASR dans `web_data/audio-runtime/crispasr/` et le modèle dans `web_data/audio-runtime/cohere-transcribe-2-q5_k.gguf`. Les variables `SPOC_AUDIO_CRISPASR` et `SPOC_AUDIO_MODEL` permettent de spécifier d’autres chemins. L’original audio est traité localement. Une analyse Qwen peut recevoir le texte indexé, selon la configuration du dossier. Si le moteur ou le modèle est absent, l’original est conservé et la préparation peut être relancée depuis **Pièces** après configuration.

## Recherche sémantique

La question est reformulée par Qwen, encodée par BGE-M3, puis comparée aux passages du dossier sélectionné (et des documents cochés). Qwen reclasse ensuite les candidats en jugeant la **question originale**. C’est le mode par défaut (`mode=semantic`, ou mode absent) ; deux autres modes, [Mot exact](#mot-exact) et [Sens + mot exact](#sens--mot-exact), se choisissent au-dessus de la question, avec un quatrième choix qui n’est pas une recherche de passages : le [Relevé complet](#relevé-complet). Sous les résultats, **Lire ces pièces en entier** coche les pièces trouvées, passe en Relevé complet et garde la question, sans rien lancer.

- **Curseurs** : 1 à 100 passages examinés (`candidate_k`, 50 par défaut) et 1 à 100 résultats affichés (`top_k`, 5 par défaut). Des valeurs élevées ralentissent la recherche : à 50 candidats le reclassement se fait en plusieurs appels à Qwen, environ 90 s contre 55 s à 30 sur le banc Coblence ([mesure du 9 décembre 2026](wiki/Sources.md#décisions-issues-des-mesures-passées)).
- **Diversifier les documents** (`diversify`, désactivé par défaut) : réserve la moitié du budget de candidats aux meilleurs passages globaux et le reste au meilleur passage de chaque autre document.
- **Reformulation** : des contrôles conservateurs (noms, nombres, négation, incertitude) peuvent la refuser ; la question originale est alors utilisée.
- **Reranking** : Qwen attribue à chaque passage retenu une catégorie (`direct`, `partial`, `context`, `unrelated`) et une justification facultative. Les textes affichés restent ceux de la source. Les candidats sont jugés par lots ; au-delà de 12 résultats, la fusion finale s’appuie sur les jugements des lots, avec un avertissement.
- **Priorité** : une recherche analysée passe avant la préparation du dossier (synthèse, chronologie, noms), qui reprend ensuite ; un appel de préparation déjà envoyé à Qwen finit d’abord. Une nouvelle recherche arrête la précédente, même abandonnée dans l’interface, avant son prochain appel à Qwen.
- **Repli** : réponse invalide, délai ou reclassement encore occupé au bout de 150 s donnent le classement cosinus avec l’avertissement « Analyse automatique indisponible », sans bilan.
- **Recherche rapide** (`analysis: false`) : ni reformulation ni jugement Qwen ; la question est encodée telle quelle et les passages sont classés par similarité. Réponse immédiate, `reranking.status = "skipped"`, sans bilan ni catégories. Utile quand Qwen est indisponible.
- **Cache** : les 32 dernières analyses réussies sont gardées en mémoire ; redémarrer le backend le vide.

Le score affiché est une similarité cosinus : il ne fixe pas l’ordre final et n’est pas une probabilité de vérité. Les catégories et justifications sont des jugements du modèle, à vérifier dans la source.

### Mot exact

`mode=exact` renvoie **toutes** les occurrences d’un mot, d’un nom, d’un numéro ou d’une expression dans les pièces publiées du dossier (ou les pièces cochées), sans Qwen ni encodeur. Des guillemets autour de toute la saisie sont retirés.

- **Tolérances** : casse ; accents, y compris décomposés ; ligatures (`ß`/`ss`, `œ`, `ﬁ`) ; guillemets, apostrophes et tirets typographiques ; blancs multiples et retours à la ligne entre deux mots ; un tiret vaut un blanc entre deux parties (`Al-Gharib`, `Al Gharib`, `Al-⏎Gharib`) ; diacritiques, hamza sur alif et tatweel arabes, formes de présentation arabes (ligature lam-alif comprise) ; proclitiques arabes accolés (`و ف ب ل ك`, deux au plus). Aucune recherche approchée : une autre orthographe (`Raslen`) relève du mode sémantique. Un mot coupé en fin de ligne par un trait d’union (`tor-⏎ture`) n’est pas reconnu.
- **Mot entier** par défaut ; `prefix: true` (case « Début de mot ») cherche les mots qui commencent par le terme (`tortur` trouve `torture` et `tortured`).
- **Réponse** : `exact.total` (occurrences), `exact.documents` (occurrences et passages par pièce), `exact.passage_total`, puis une page de passages (`top_k` par page, 1 à 100, et `offset`, `exact.next_offset` pour la suite). Les totaux portent toujours sur tout le périmètre. Chaque résultat garde le format habituel (carnet, lecteur et traduction inchangés) avec `start`, `end`, `matches` (positions dans le texte source, fin exclue) et `page` (page de la première occurrence) ; `score` vaut `null`. Une occurrence à cheval sur deux passages, ou hors passage, est montrée dans un extrait exact de la source qui l’entoure.
- **Champs structurés** des anciens dossiers : couverts, à partir des valeurs indexées.
- **Durée** : sur un texte de 4,35 millions de caractères (1 337 pages), environ 0,5 s au premier appel (lecture et repli du texte), puis 10 à 160 ms par recherche selon la fréquence du terme. Voir les [sources](wiki/Sources.md#décisions-issues-des-mesures-passées).

`offset` et `prefix` sont refusés (HTTP 422) avec les autres modes.

### Sens + mot exact

`mode=semantic_exact` fusionne deux canaux, puis applique le reranking Qwen habituel et ses replis :

- **Sens** : les 100 meilleurs passages BGE-M3 pour la question reformulée (diversifiés si demandé, sauf avec un terme obligatoire).
- **Mot exact** : les 100 meilleurs passages pour un score BM25 (k1 = 1,2, b = 0,75) sur les mots de la question, recherchés avec les tolérances du mot exact. Chaque mot pèse selon sa rareté dans le périmètre (idf), sans seuil ni liste de mots vides : un mot courant pèse peu sans disparaître ; la répétition d’un mot sature, si bien qu’un passage qui réunit plusieurs mots de la question passe devant celui qui n’en contient qu’un. Si la langue du dossier est définie, les mots viennent de la reformulation dans cette langue (les noms et nombres de la question d’origine y sont conservés par le contrôle de reformulation) ; sinon, de la question et de sa reformulation. Sans reformulation acceptée, la question d’origine sert seule.
- **Fusion** par les scores puis troncature à `candidate_k` (100 au plus) : moitié cosinus ramené à [0, 1] sur le canal sémantique, moitié BM25 rapporté au meilleur passage. Un passage du seul canal exact reçoit son cosinus réel. Une fusion par rangs (RRF) a été écartée : les mots courants touchant presque tous les passages, elle faisait reculer le premier passage du sens jusqu’au 36ᵉ rang sur le banc Koblenz (voir les [sources](wiki/Sources.md)).
- **Surlignage** : seulement les mots présents dans moins d’un passage sur deux du périmètre, et les termes obligatoires.
- **Terme obligatoire** : un terme entre guillemets (`"…"`, `“…”`, `« … »`) doit figurer dans chaque résultat (mêmes tolérances que le mot exact). Le classement par le sens est alors restreint aux passages qui le contiennent. Si aucun passage ne le contient, la recherche est vide : c’est le cas d’une expression citée dans une autre langue que les pièces. L’interface l’explique et propose de relancer la question sans ses guillemets.

La réponse ajoute `exact` (reformulation utilisée, termes obligatoires, mots retrouvés du plus rare au plus courant avec leur nombre de passages et leur idf, réglages de la fusion) ; chaque résultat indique `channels` et les occurrences à surligner (`matches`).

### Prompts actifs

| Étape | Consignes par défaut | Sélection dans le code |
|---|---|---|
| Reformulation | [V6 anglais](prompts/query_rewriting/v6-english.txt) | [query_rewriting.py](src/query_rewriting.py) |
| Segmentation PDF | [V5 anglais](prompts/segmentation/v5-english.txt), [points de coupe V2](prompts/segmentation/cuts-v2-english.txt) | [ingestion.py](src/ingestion.py) |
| Reranking | [V4 anglais](prompts/reranking/v4-english.txt) | [reranking.py](src/reranking.py) |
| OCR | [V4 anglais](prompts/ocr/v4-english.txt) | [ocr.py](src/ocr.py) |
| Synthèse, chronologie, noms, analyse documentaire, traduction | Intégrées au code | [summaries.py](src/summaries.py), [chronology.py](src/web/chronology.py), [names.py](src/web/names.py), [document_analysis.py](src/web/document_analysis.py), [excerpt_translation.py](src/excerpt_translation.py) |

Toutes les consignes sont rédigées en anglais ; chacune nomme la langue attendue en sortie (règle commune dans [prompt_languages.py](src/prompt_languages.py)). Les réponses obtenues depuis l’interface (questions générales, analyse documentaire, traduction) sont dans la langue de l’interface ; un appel API sans langue répond en anglais. La synthèse, les libellés de la chronologie et des noms suivent la langue du dossier, anglais si elle n’est pas définie. L’OCR décrit les images dans la langue du dossier. L’interface démarre en anglais tant qu’aucune langue n’a été choisie.

Les versions précédentes (reformulation V5, segmentation V4, points de coupe V1, reranking V3, OCR V3 et jeux `prompts/case_languages/v1/`), celles des mesures indexées dans les [sources](wiki/Sources.md), ont été retirées du dépôt ; elles restent dans l’historique git (commit `5401dc4`). Le passage à l’anglais n’a pas été mesuré. Le prompt V2 exemples, qui servait au profil de compatibilité sans manifeste, est retiré : ce profil utilise aussi la segmentation V5. Modifier un prompt ne redécoupe pas les documents déjà indexés ; il fait recalculer la synthèse, la chronologie et les noms à la prochaine préparation, et reprend depuis le début une numérisation OCR en cours (la précédente reste consultable).

### Langue majoritaire du dossier

À la création d’un dossier, ou dans **Gérer le dossier**, choisir la langue majoritaire de ses documents : `fr`, `en`, `es`, `ar` ou non définie. Ce réglage est indépendant de la langue de l’interface.

Une langue définie est insérée dans les consignes du jeu `prompts/case_languages/v2/case.json` : la question est reformulée dans cette langue, les futurs découpages PDF et le reranking emploient ces consignes, et la synthèse, la chronologie et les noms sont rédigés dans cette langue. L’index existant n’est pas modifié. Sans langue définie, les prompts par défaut du tableau s’appliquent.

L’API expose `document_language` dans `POST /api/dossiers` et `PATCH /api/dossiers/{id}` ; l’omettre dans un PATCH conserve le réglage, `null` le réinitialise.

### Traduire les extraits

L’interface existe en français, anglais, espagnol et arabe (lecture de droite à gauche). Un bouton traduit à la demande un passage, un titre, une justification, une page OCR ou le contenu du lecteur vers la langue de l’interface. La traduction reste en mémoire dans la vue ; **Afficher l’original** permet de comparer. Les boutons sont masqués quand la langue du dossier est celle de l’interface. Une traduction automatique peut altérer le sens : les citations, positions et pages restent celles du texte original.

## Relevé complet

Sous **Rechercher**, choisir le type **Relevé complet** (avec Sens, Mot exact et Sens + mot exact), cocher des pièces du dossier ou ajouter des PDF numériques et des fichiers texte hors dossier, puis poser une question en précisant les éléments à relever. Le relevé exige au moins une pièce cochée ou un fichier ajouté : sans sélection, le bouton **Lancer le relevé** reste désactivé. Depuis une recherche de passages, **Lire ces pièces en entier** prépare ce relevé sur les pièces trouvées ; il ne démarre qu’à votre demande, car il peut durer plusieurs minutes. Les dépôts directs ne sont ni conservés ni indexés ; seules les pages qui ont un texte numérique sont lues, sans avertissement pour les autres. Pour un scan, publier d’abord sa transcription OCR.

Chaque pièce est lue en entier, par sections chevauchantes, celles les plus proches de la question d’abord. Compter 12 à 20 s par section avec Qwen, soit plusieurs minutes pour une longue pièce. Il n’existe plus de lecture partielle : l’ancienne « analyse rapide » est retirée ([décision du 16 décembre 2026](wiki/Sources.md#décisions-issues-des-mesures-passées)) ; pour sonder une pièce, utiliser la recherche de passages, puis **Lire ces pièces en entier**.

Les constats arrivent au fil du traitement. Chaque citation doit être retrouvée dans le texte source avant d’être affichée, puis ouvre le lecteur à la bonne page. L’indicateur de couverture affiche le nombre de sections lues sur le total de la pièce (« 5 sections lues sur 20 »), celles en erreur et les citations non localisées. Si des sections restent non lues (erreur ou arrêt), **Reprendre le relevé** lit seulement les sections restantes et conserve les constats affichés.

Quand toutes les pièces sont lues (pas après un arrêt), Qwen rédige en tête des résultats une **synthèse des constats** de 2 à 5 phrases : elle résume ce que disent l’ensemble des constats, directs et connexes, toutes pièces confondues, regroupe ce qui se recoupe, signale les divergences sans les trancher et ne répond pas à la question. Les constats sont numérotés [n] pièce après pièce (les directs, puis les connexes) ; chaque [n] de la synthèse ouvre le constat dans le lecteur. Une ligne chiffrée, calculée sans Qwen, donne le nombre de constats directs, de pièces concernées, d’éléments connexes et de pièces sans constat. Tous les constats sont pris en compte : au-delà d’environ 50 000 octets (de l’ordre de 60 à 120 constats), la synthèse est cumulative. Qwen résume le premier lot, puis chaque lot suivant lui est envoyé avec la synthèse déjà rédigée, qu’il complète, nuance ou corrige ; l’interface indique le nombre de lots. Compter environ 20 s de plus par lot. Les détails d’un lot ancien ne survivent que s’ils ont été repris dans la synthèse intermédiaire. Sans aucun constat, Qwen n’est pas appelé. Si la synthèse échoue, les constats restent affichés. Elle peut omettre ou mal relier des éléments : vérifier chaque constat cité. Elle n’est pas jointe au journal du carnet.

Les constats qui répondent directement à la question s’affichent d’abord. Les **éléments connexes**, exacts mais hors d’une condition de la question (autre personne, autre date, procédure, contexte), sont repliés avec leur nombre : rien n’est supprimé. Une fois la pièce lue, Qwen relit les constats directs face à la question (« Vérification des constats… », environ 20 s par lot de 12) et fait passer parmi les éléments connexes ceux qui n’en remplissent pas toutes les conditions : la liste des constats directs peut donc se réduire en fin d’analyse. Ce classement vient de Qwen et peut se tromper dans les deux sens ; consulter les éléments connexes avant de conclure à une absence. Même avec une couverture complète, Qwen peut omettre un constat ou mal interpréter un extrait.

## Vue d’ensemble

L’onglet **Vue d’ensemble** affiche une synthèse du dossier, développable par thème, document et section, avec liens vers les sources. Elle est préparée après chaque import dans une file indépendante ; pour un dossier existant ou après une erreur, cliquer sur **Préparer la synthèse**. Consulter une synthèse disponible ne demande pas Qwen ; en préparer une ou poser une question inédite, si.

- La couverture indique les documents inclus et exclus : une synthèse peut être partielle.
- Les résumés suivent la langue du dossier (anglais si non définie), les réponses celle de l’interface.
- Une question lance la même recherche que l’onglet Recherche (une vingtaine de passages, répartis entre les pièces), puis Qwen répond à partir de ces extraits et de la synthèse. Chaque proposition cite des extraits ouvrables. La réponse indique combien d’extraits et de pièces elle a consultés : une information qu’elle ne mentionne pas peut figurer ailleurs. Pour un examen exhaustif, utiliser **Chercher les passages précis**.
- Qwen traite une demande à la fois. Une question attend au plus environ 2 min 30 qu’il se libère, puis affiche « Qwen est occupé… Réessayez » ; une question déjà posée est resservie sans appel à Qwen tant que le dossier et l’index n’ont pas changé et que le serveur n’a pas redémarré.
- Le bloc **Protagonistes et noms du dossier** réunit, par type, les fiches du carnet (surlignées) et les [noms relevés](#noms-relevés-et-profils) avec le nombre de pièces qui les citent. Un clic ouvre le profil dans le carnet. Les noms relevés dans une seule section, le plus souvent du bruit, sont masqués tant qu’on ne demande pas à les voir. Il n’apparaît pas pour un dossier archivé.
- Déplacements, suppressions et changements de langue rendent la synthèse obsolète : la préparer à nouveau.

Les synthèses sont des données dérivées, stockées dans `web_data/summaries.sqlite`. Une citation valide ne garantit pas l’exactitude de l’interprétation, et une omission ne démontre pas l’absence d’information dans le dossier.

### Chronologie

Le bouton **Chronologie** de la vue d’ensemble affiche les mentions datées relevées dans les pièces publiées, par année et par mois, filtrables par document et par personne citée (noms tels qu’écrits). Elle est préparée après chaque import ; **Compléter la chronologie** relance seulement les sections en erreur.

Une mention est le relevé de ce qu’un passage dit, **pas un fait établi**. Chaque entrée affiche la citation exacte, un résumé automatique, sa modalité (affirmé, rapporté, incertain, nié) et le signal « Date déduite » quand l’année ne figure pas dans l’expression de date. Une citation ou une date que le code ne retrouve pas dans la source est rejetée.

Limites : les oublis du modèle sont invisibles, la couverture ne compte que les sections lues. Une mention à cheval sur deux sections peut être perdue, et un repère relatif (« la veille ») sans date voisine reste « sans date exploitable ». Une durée ou une heure relevée seule, sans date (« trois jours », « vers 10 h 30 »), n’est pas affichée : l’en-tête en donne le nombre. La préparation ajoute un appel Qwen par tranche de 4 500 caractères.

API : `GET` et `POST /api/dossiers/{id}/overview`, `GET` et `POST /api/dossiers/{id}/chronology`, `POST /api/dossiers/{id}/general/questions`.

## OCR

L’OCR utilise le modèle vision Qwen 4 (`SPOC_OCR_MODEL`), sur le serveur du tunnel. Les pages sont rendues à 200 DPI (2 400 px au plus) et envoyées deux à la fois au serveur (`SPOC_OCR_PARALLEL`) ; chaque page terminée est sauvegardée, dans l’ordre des pages. Une page dont l’image PNG dépasse 1 Mo (scan au grain, photos) part en JPEG qualité 90 : le tunnel la transmet trois à quatre fois plus vite. Comptez environ 15 à 20 secondes par page, davantage si le serveur GPU est partagé ([mesure](wiki/Sources.md#décisions-issues-des-mesures-passées)).

**Dans un dossier d’enquête**, l’OCR est automatique : un scan, une photo ou un PDF dont au moins une page n’a pas de texte numérique est transcrit en entier dès l’import, puis indexé sans relecture préalable. Seul un PDF entièrement numérique n’est pas transcrit : une page numérique d’un document en partie scanné est souvent une image avec une couche de texte incomplète. Une pièce importée avant ce changement, dont l’OCR n’est pas terminé (en attente ou arrêté), est transcrite en entier à son démarrage ou à sa reprise, en gardant les pages déjà lues ; une pièce déjà prête garde son OCR des seules pages sans texte : la réimporter pour transcrire tout le document. Les résultats de recherche issus de ces pages portent la mention **OCR non relu**. Depuis le menu de la pièce :

- **Arrêter l’OCR** (aussi sur la ligne de la pièce) : interrompt la page en cours en une seconde environ ; les pages terminées sont conservées et la pièce passe à « OCR arrêté ».
- **Reprendre l’OCR** : continue depuis les pages terminées.
- **Indexer les pages déjà transcrites** : rend la pièce recherchable sans attendre la fin ; une page pas encore transcrite garde son texte numérique, et les pages restées sans texte sont signalées dans l’avertissement de la tâche. Une reprise ultérieure n’est pas prise en charge : réimporter la pièce pour la compléter.
- **Relire la transcription** (pièce prête) : ouvre l’onglet **Pages** de la [fiche de la pièce](#fiche-dune-pièce).

**Relecture page par page**, dans l’onglet **Pages** de la fiche : l’original et le texte sont côte à côte. Sur une page OCR :

- **Page relue** retire la mention « OCR non relu » de cette page seulement, aussitôt et sans réindexer la pièce.
- Corriger la transcription ou la description des images enregistre un brouillon 800 ms après la dernière frappe ; le brouillon survit à un changement de pièce ou à un redémarrage.
- **Relire cette page** redemande la page à Qwen, dans la file OCR ; le résultat devient un brouillon à accepter.
- **Annuler mes modifications** revient à la version publiée.
- **Mettre à jour la recherche** publie tous les brouillons de la pièce, marque ces pages relues et réindexe la pièce une seule fois ; la pièce sort de la recherche le temps de la mise à jour.

Une réponse invalide ou tronquée est redemandée une fois. Le fichier `web_data/<document_id>.ocr.json`, adjacent au PDF, conserve réponses brutes, durée de chaque page, brouillons, version approuvée, pages relues (`reviewed_pages`) et la liste des pages à transcrire (`ocr_pages`). Une reconstruction d’index réutilise la version approuvée sans relancer l’OCR. Ne pas interrompre un OCR en cours sans décision explicite : utiliser « Arrêter l’OCR », qui conserve les pages terminées, plutôt que d’arrêter le serveur.

L’ancien onglet **Numériser un scan** a été retiré : pour transcrire un document hors enquête, créer un dossier dédié. Les transcriptions encore « à vérifier » d’une version antérieure restent dans l’arbre de leur dossier ; « Ajouter à la recherche » dans leur fiche les indexe. L’API de préparation (`/api/dossiers/{dossier_id}/ocr-imports`, dossier technique `__ocr_workspace__`) est conservée sans interface.

## Onglet Pièces

L’onglet se compose d’un bandeau d’ingestion, de l’arbre des pièces et de la fiche de la pièce ouverte. La pièce ouverte, sa vue et sa page sont dans l’adresse (`?piece=…&vue=…&page=…`) : le bouton Retour du navigateur fonctionne et un lien rouvre la même page.

- **Bandeau d’ingestion** : pièces prêtes, en attente d’indexation, en attente d’OCR et à régler (bouton qui filtre l’arbre) ; OCR en cours avec sa page et une estimation du temps restant (moyenne des pages déjà lues dans le dossier, 80 s à défaut) ; fichiers ignorés et doublons du dernier import, conservés d’une session à l’autre (20 derniers rapports par dossier).
- **Arbre** : filtre par nom et pastilles (à régler, OCR non relu, scans et photos, courriels, bureautique). Au-delà de 200 pièces, les sous-dossiers sont repliés. Cases à cocher, Maj+clic pour une plage : ranger, déplacer vers un autre dossier, reprendre ou arrêter l’OCR, supprimer plusieurs pièces ; les échecs restent sélectionnés.

### Fiche d’une pièce

En-tête : nom, sous-dossier, état, pièce précédente et suivante dans l’ordre de l’arbre (`Alt ↑` / `Alt ↓`) et menu d’actions. Onglets :

- **Résumé** : provenance (fichier d’origine, conversion, OCR, pages, passages, date d’import, avertissement), résumé de la pièce tiré de la synthèse du dossier, noms et dates relevés dans la pièce, passages au carnet ; « Rechercher dans cette pièce », « Analyser cette pièce », téléchargement de l’original. Chaque bloc a son propre chargement : une préparation manquante n’empêche pas le reste.
- **Pages** (« Texte » pour une pièce texte) : vignettes, original et texte côte à côte, zoom ; correction de l’OCR décrite dans [OCR](#ocr).
- **Images** (pièces OCR) : descriptions des photos rédigées par Qwen, modifiables comme dans Pages.
- **Liens** : courriel d’origine et pièces jointes, copies identiques écartées à l’import. Les pièces jointes importées avant cette version n’ont pas de lien vers leur courriel.

Le lecteur de passage, ouvert depuis la recherche, le carnet, la chronologie ou un profil, propose « Fiche de la pièce », qui ouvre la fiche à la page lue.

## Carnet de l’enquêteur

L’onglet **Carnet** conserve ce que l’enquêteur déduit d’un dossier. Rien n’y est ajouté par Qwen : un texte copié d’une pièce porte l’étiquette « Extrait exact de la pièce », et ce qu’écrit l’enquêteur est signalé en jaune « surligneur ». Le carnet est stocké dans `web_data/workspace.sqlite`, séparé de l’index. **Sauvegardez ce fichier avec le catalogue : il ne peut pas être régénéré.**

- **Passages épinglés** : le bouton « Épingler » figure sur chaque résultat de recherche, chaque constat d’analyse, chaque source de la synthèse et chaque mention de la chronologie. Après un épinglage, « Voir dans le carnet » mène au passage. Le serveur refuse un extrait qu’il ne retrouve pas dans la source. Chaque passage reçoit un statut (« À vérifier », « Confirmé », « Contredit », « Écarté ») et une annotation.
- **Notes** : titre, texte brut et passages épinglés liés.
- **Protagonistes et relations** : personnes, lieux, organisations, avec leurs variantes de nom telles qu’écrites dans les pièces. Chaque protagoniste peut recevoir un rôle dans l’affaire (victime, personne disparue, témoin, mis en cause, autorité, autre) et des passages épinglés à l’appui ; depuis un passage du carnet, « Rattacher à un protagoniste » fait le lien. Deux protagonistes ne sont jamais fusionnés automatiquement : « Fusionner avec un autre protagoniste », dans le formulaire, réunit deux fiches à la demande, en conservant noms, relations, événements et passages. Une relation relie deux protagonistes par un libellé libre, avec statut et passages à l’appui. Le graphe indique le type par la forme du nœud, le rôle par sa couleur et le statut par le trait ; la liste sous le graphe en est la version textuelle.
- **Événements** : faits datés établis par l’enquêteur (dates AAAA, AAAA-MM ou AAAA-MM-JJ, années 1000 à 2100), reliés à des protagonistes et à des passages. Une date invalide est refusée, jamais corrigée. Une mention de la chronologie peut être épinglée avec sa mention d’origine.
- **Journal des recherches** : chaque recherche, analyse ou question sur la vue d’ensemble est notée automatiquement, avec la question et les passages proposés à ce moment-là. « Reposer la question » la relance. Le journal est une trace : on peut supprimer une entrée ou le vider, pas la modifier. Un échec d’enregistrement n’interrompt pas la recherche.
- **Export Markdown** : « Exporter → Texte Markdown » télécharge un fichier où notes et relations renvoient aux passages cités par un numéro.
- **Rapport imprimable** : page HTML autonome (événements, protagonistes, relations, notes, passages avec statut, journal), à imprimer ou enregistrer en PDF depuis le navigateur.
- **Sauvegarde** : fichier JSON complet du carnet d’un dossier. La restauration depuis ce fichier n’est pas encore disponible ; la sauvegarde de référence reste la copie de `workspace.sqlite`.

Le carnet d’un dossier archivé reste lisible et exportable, mais n’est plus modifiable.

Une sélection faite dans le lecteur peut être épinglée : le serveur la retrouve dans la source aux blancs près et conserve le texte exact de la pièce.

API, sous `/api/dossiers/{id}/workspace` : `GET` (état complet, avec `history`), `GET /export`, `GET /report`, `GET /backup`, puis `POST`, `PATCH` et `DELETE` sur `/items`, `/notes`, `/entities`, `/relations` et `/events` ; `POST /entities/{id}/merge` (corps `{source_id}`) ; `POST` et `DELETE` sur `/ignored-names` ; `POST` et `DELETE` sur `/history` (`DELETE /history` vide le journal). Le schéma passe en version 3 au premier démarrage, depuis une base v1 ou v2 ; garder une copie de `workspace.sqlite` avant la mise à jour.

### Noms relevés et profils

Après chaque import, Sillage prépare le **relevé des noms** du dossier : les personnes, organisations et lieux nommés dans les pièces publiées. Il apparaît sous **Carnet → Personnes et liens → Noms relevés dans les pièces**. Pour un dossier existant, ou après une erreur, cliquer sur **Préparer le relevé** ; **Compléter le relevé** relance seulement les sections en erreur.

- **Une proposition, pas un fait.** Le relevé est une donnée dérivée, stockée avec les synthèses dans `web_data/summaries.sqlite` et régénérable. Rien n’entre au carnet sans l’enquêteur : « Ajouter au carnet » ouvre le formulaire prérempli, qu’il valide. « Ignorer » masque un nom sans intérêt ; ce choix est conservé dans le carnet.
- **Un nom n’est pas une identité.** Le relevé regroupe par écriture : casse, accents, apostrophes, tirets et ponctuation sont ignorés, les titres écrits devant un nom de personne (« M. », « Lic. », « C. ») sont retirés, et quelques abréviations de lieu sont développées (« Cd. » pour « Ciudad »). Deux homonymes écrits à l’identique partagent donc une ligne. Une adresse électronique, une adresse web ou un identifiant n’est jamais retenu comme nom ni comme variante ; une adresse postale n’est pas un lieu et un texte de loi n’est pas une organisation. Un établissement relevé tantôt comme lieu, tantôt comme organisation garde un seul type, le plus fréquent.
- **Écritures voisines.** Les écritures qui ne diffèrent que par une coquille, l’ordre des mots ou un nom tronqué au milieu d’un mot sont présentées sur une seule ligne, la plus relevée en tête. Elles restent des noms distincts : « Ajouter au carnet » les préremplit comme variantes, à retirer si elles désignent quelqu’un d’autre. Un prénom en -a et en -o, un numéro différent ou un nom de famille en moins ne suffisent pas à rapprocher deux écritures. Les « Rapprochements proposés » signalent les autres écritures qui pourraient se rejoindre ; seule l’action « Ajouter comme variante » les réunit. Une écriture partagée entre deux noms, ou voisine d’un autre nom, n’est jamais reprise d’office.
- **Profil.** « Voir le profil » ou « Ouvrir le profil » affiche deux zones séparées. *Établi par l’enquêteur* : rôle, description, passages rattachés, relations et événements. *Ce que disent les pièces* : éléments relevés (identité, fonction, coordonnées, liens) avec leur citation exacte, présence dans les pièces, mentions datées de la chronologie, noms cités dans les mêmes passages. Chaque citation ouvre le lecteur et peut être épinglée ; depuis la fiche d’un protagoniste, le passage épinglé lui est rattaché.
- **Jointure recalculée.** Le profil d’un protagoniste réunit les noms relevés qui correspondent à son nom ou à ses variantes, telles que l’enquêteur les a validées. Ajouter une variante complète donc aussitôt le profil, et une régénération du relevé ne modifie jamais la fiche du carnet.
- **Présence dans les pièces.** Les écritures sont cherchées mot pour mot dans le texte publié, sans modèle : mots entiers, casse ignorée, séparateurs libres entre les mots, et proclitiques arabes tolérés devant le nom. Une variante courte, comme un nom de famille seul, trouve aussi les autres porteurs de ce nom.

Limites : les oublis de Qwen sont invisibles et une erreur de type reste possible ; la couverture ne compte que les sections lues. Une citation qui ne contient pas le nom est élargie à sa phrase, une citation prise dans une annotation de numérisation entre crochets est rejetée, et deux éléments presque identiques d’un même nom ne sont gardés qu’une fois ; un élément exprimé par un pronom, sans le nom dans la phrase, n’est pas relevé. Deux écritures éloignées d’une même entité (abréviation, autre alphabet, nom de famille en moins) restent sur deux lignes tant que l’enquêteur ne les réunit pas. Les accents comptent dans la recherche mot pour mot. La préparation ajoute un appel Qwen par tranche de 4 500 caractères, après la synthèse et la chronologie ; une tranche trop dense en noms, dont la réponse serait tronquée, est relue en deux moitiés. Les champs JSON de démonstration et les personnes du catalogue ne sont pas concernés. Le relevé d’un dossier archivé n’est pas consultable.

API : `GET` et `POST /api/dossiers/{id}/names` (relevé, préparation), `GET /api/dossiers/{id}/names/{name_id}` (profil d’un nom), `POST /api/dossiers/{id}/names/occurrences` (corps `{forms, per_document}`), `GET /api/dossiers/{id}/workspace/entities/{entity_id}/profile` (profil d’un protagoniste).

## Gestion des dossiers et des documents

Le dossier actif se choisit dans la palette des dossiers : bouton du dossier dans la barre haute, ou `Ctrl K`. Elle retrouve, ouvre, crée et gère les dossiers en cours ou archivés. L’onglet **Pièces** réunit l’ingestion, la gestion et la consultation des pièces du dossier actif ([détail](#onglet-pièces)).

- **Dossiers** : créer, renommer, archiver et restaurer. Un dossier archivé reste lisible mais refuse imports et recherches.
- **Sous-dossiers** : l’onglet **Pièces** affiche les pièces en arborescence. « Nouveau sous-dossier », puis, depuis le menu d’un sous-dossier : créer un sous-dossier, renommer ou déplacer (le chemin complet, par exemple `Auditions/2025`), supprimer s’il est vide. « Ranger dans un sous-dossier » déplace une pièce. Une recherche couvre tout le dossier d’enquête ou un sous-dossier et ses descendants (sélecteur des pièces) ; la vue d’ensemble, la chronologie, le relevé des noms et le relevé complet restent à l’échelle du dossier d’enquête. Les sous-dossiers sont rangés dans `web_data/jobs.sqlite`, sans toucher au catalogue ; déplacer une pièce vers un autre dossier d’enquête la remet à la racine.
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

Les commandes de test sont dans le [README](README.md#vérifications). Les tests utilisent de vrais stockages SQLite et Qdrant temporaires avec des modèles simulés : ils vérifient les contrats, pas la qualité de BGE-M3 ou de Qwen.
