# Architecture actuelle

Révisée le 7 décembre 2026 à partir du code versionné. Le profil de référence utilise BGE-M3 avec préparation contexte + cohérent. Le manifeste de chaque installation reste l'autorité pour le profil chargé.

## Composants et points d'entrée

| Responsabilité | Fichiers à lire selon la tâche |
|---|---|
| API FastAPI, contrôles HTTP et état des services distants (`GET /api/health/services`) | [app.py](../src/web/app.py), [tests HTTP](../tests/test_web.py) |
| Orchestration, recherche et imports | [service.py](../src/web/service.py) |
| Gestion des dossiers, déplacements et suppressions | [management.py](../src/web/management.py) |
| Profil actif et reconstruction d'une génération | [index_config.py](../src/web/index_config.py), [migrate_index.py](../src/web/migrate_index.py) |
| Catalogue et contrats métier | [catalog.py](../src/catalog.py), [schemas.py](../src/schemas.py), [scope.py](../src/scope.py) |
| Validation des champs et préparation du contexte | [data_loader.py](../src/data_loader.py), [catalog_index.py](../src/catalog_index.py) |
| Embeddings et compatibilité | [embeddings.py](../src/embeddings.py), [qdrant_store.py](../src/qdrant_store.py) |
| OCR, arrêt, reprise et prompt | [ocr.py](../src/ocr.py), [prompt V4](../prompts/ocr/v4-english.txt), [guide OCR](../README-web.md#ocr) |
| Formats importés et conversion en PDF | [file_formats.py](../src/file_formats.py), [tests](../tests/test_file_formats.py), [fileKinds.ts](../frontend/src/fileKinds.ts), [FolderImportDialog.tsx](../frontend/src/components/FolderImportDialog.tsx), [guide](../README-web.md#imports) |
| Sous-dossiers d’un dossier d’enquête | [folders.py](../src/web/folders.py), [tests](../tests/test_folders.py), [PieceTree.tsx](../frontend/src/components/pieces/PieceTree.tsx), [FolderDialog.tsx](../frontend/src/components/FolderDialog.tsx) |
| Onglet Pièces : bandeau d’ingestion, arbre, actions groupées, fiche (résumé, pages, images, liens) | [composants pieces/](../frontend/src/components/pieces/), [tests serveur](../tests/test_pieces.py), [guide](../README-web.md#onglet-pièces) |
| Extraction et ingestion documentaire | [pdf_extraction.py](../src/pdf_extraction.py), [text_extraction.py](../src/text_extraction.py), [ingestion.py](../src/ingestion.py), [passage_index.py](../src/passage_index.py) |
| Chronologie des mentions datées | [chronology.py](../src/web/chronology.py), [ChronologyPanel.tsx](../frontend/src/components/ChronologyPanel.tsx) |
| Segmentation et documents longs | [segmentation.py](../src/segmentation.py), [coherent_segmentation.py](../src/coherent_segmentation.py), [cut_segmentation.py](../src/cut_segmentation.py), [long_segmentation.py](../src/long_segmentation.py) |
| Mot exact, sens + mot exact, cache des artefacts publiés | [exact_search.py](../src/web/exact_search.py), [tests](../tests/test_exact_search.py), [ExactSearch.tsx](../frontend/src/components/ExactSearch.tsx), [guide](../README-web.md#mot-exact) |
| Reformulation, reranking et transport LLM | [query_rewriting.py](../src/query_rewriting.py), [reranking.py](../src/reranking.py), [ollama_client.py](../src/ollama_client.py), [qwen_priority.py](../src/qwen_priority.py) |
| Relevé des noms, occurrences exactes et profils | [names.py](../src/web/names.py), [tests](../tests/test_names.py), [DetectedNames.tsx](../frontend/src/components/workspace/DetectedNames.tsx), [ProfileView.tsx](../frontend/src/components/workspace/ProfileView.tsx), [NamesCard.tsx](../frontend/src/components/NamesCard.tsx), [guide](../README-web.md#noms-relevés-et-profils) |
| Synthèses et questions générales | [general.py](../src/web/general.py), [summaries.py](../src/summaries.py), [GeneralPanel.tsx](../frontend/src/components/GeneralPanel.tsx) |
| Analyse documentaire (Relevé complet) et citations | [document_analysis.py](../src/web/document_analysis.py), [useDocumentSurvey.ts](../frontend/src/hooks/useDocumentSurvey.ts), [SurveyResults.tsx](../frontend/src/components/SurveyResults.tsx) |
| Traduction et consultation des sources | [excerpt_translation.py](../src/excerpt_translation.py), [ExcerptTranslations.tsx](../frontend/src/components/ExcerptTranslations.tsx), [SourceViewer.tsx](../frontend/src/components/SourceViewer.tsx) |
| Langue majoritaire du dossier et consignes Qwen | [prompt_languages.py](../src/prompt_languages.py), [consignes versionnées](../prompts/case_languages/v2/case.json), [réglage persistant](../src/web/jobs.py) |
| Carnet de l’enquêteur : passages épinglés, notes, protagonistes, relations, événements, journal des recherches, export, rapport et sauvegarde | [workspace.py](../src/web/workspace.py), [tests v2](../tests/test_workspace_v2.py), [tests v3](../tests/test_workspace_v3.py), [useWorkspace.ts](../frontend/src/hooks/useWorkspace.ts), [WorkspacePanel.tsx](../frontend/src/components/WorkspacePanel.tsx), [RelationGraph.tsx](../frontend/src/components/RelationGraph.tsx), [guide](../README-web.md#carnet-de-lenquêteur) |
| Interface React | [App.tsx](../frontend/src/App.tsx), [coquille et palette des dossiers](../frontend/src/components/shell/), [résultats de recherche](../frontend/src/components/search/SearchResults.tsx), [styles par couches](../frontend/src/styles/index.css) (couleurs, polices et rayons seulement dans [tokens.css](../frontend/src/styles/tokens.css), thèmes nuit et jour), [client API](../frontend/src/api/client.ts), [types](../frontend/src/types.ts), [i18n.tsx](../frontend/src/i18n.tsx), [traductions](../frontend/src/translations.json) |

Le [lanceur](../scripts/start-web.sh) démarre Vite sur le port 5173 et Uvicorn sur
le port 8000, sur la boucle locale. [Vite](../frontend/vite.config.ts) relaie
`/api` vers FastAPI. Pour une évolution de l’API, vérifier la route FastAPI,
le client TypeScript et les tests du parcours concerné.

## Parcours des données

```text
Navigateur React → API locale FastAPI → dossier explicite dans le catalogue
  Import d'un fichier (seul ou parcours d'un dossier côté navigateur, chemin relatif → sous-dossier)
    → classement par extension : PDF, texte, HTML → texte, courriel → texte + une pièce par pièce jointe,
      bureautique (LibreOffice) ou image (Pillow) → PDF, original conservé en <id>.source.<ext>
    → fichier reçu + tâche SQLite (file d'indexation ; file OCR distincte)
    → PDF : recherche des pages sans texte → s’il y en a une, OCR Qwen de tout le document (ocr.pages_to_transcribe)
    → extraction pypdf et pages, ou décodage texte sans pages
    → segmentation Qwen pour les PDF, découpage local pour le texte + contrôle d'alignement
    → passages exacts + artefact/checkpoints
    → embeddings BGE-M3 → Qdrant → statut terminé

  Recherche → dossier et éventuelle sélection explicite de documents
    → sémantique : reformulation Qwen (ou question originale) → embedding BGE-M3
    → candidats dans les champs et passages PDF publiés (limite réglable, voir le guide)
    → diversité documentaire optionnelle avant la limite finale de candidats
    → contrôle des sources → reranking Qwen ou repli sur le classement choisi
    → extraits selon la limite demandée + pages + jugement de pertinence
    → mot exact : texte source replié des artefacts publiés, sans modèle → toutes les occurrences
      → totaux par pièce + page de passages (positions source)
    → sens + mot exact : canal sémantique (100) + BM25 sur les mots de la question (100), moyenne des scores normalisés
      → filtre des termes entre guillemets → reranking Qwen ou repli sur l'ordre fusionné
```

Les dépôts multipart utilisent les fichiers temporaires du serveur HTTP lorsque
leur taille dépasse le tampon en mémoire. Les PDF sont copiés ou lus depuis un
flux de fichier. L’empreinte des fichiers persistés est calculée par blocs.
Les limites d’extraction restent distinctes de la taille du fichier reçu.

La recherche est [sémantique](../README-web.md#recherche-sémantique) par défaut, filtrée par dossier et documents avant la limite de candidats. Deux autres modes, `exact` et `semantic_exact`, sont décrits dans le [guide](../README-web.md#mot-exact) ; tout autre mode, dont l’ancien `hybrid`, est refusé par l’API.

Les nombres de candidats et les versions de prompts sont détaillés dans le [guide d'exploitation](../README-web.md). Le navigateur ne contacte pas le service LLM.

## Autorités et persistance

| Emplacement | Responsabilité et précaution |
|---|---|
| `data/` | Sources de démonstration versionnées et fictives. |
| `catalogue.sqlite` | Identifiants, relations dossier/personne/document et provenance. |
| `web_data/<id>.pdf`, `<id>.txt`, `<id>.original.pdf`, `<id>.source.<ext>` | Fichiers reçus, éventuel PDF original associé à une transcription et fichier d’origine d’une pièce convertie en PDF. Pour l’OCR, le sidecar est adjacent au PDF. |
| `web_data/jobs.sqlite` | Tâches d'import (courriel parent d’une pièce jointe : `jobs.parent_document_id`), sous-dossiers (`jobs.folder`, table `folders`), rapports d’import (table `import_reports` : fichiers ignorés et doublons, 20 derniers par dossier) et réglages des dossiers : archivage et langue majoritaire (`dossier_settings.document_language`, nullable, ajout conservateur au démarrage). |
| `web_data/summaries.sqlite` | Données dérivées et régénérables, par révision du dossier : nœuds du mode Général, chronologie, relevé des noms et leurs caches par unité. |
| `web_data/workspace.sqlite` | Carnet de l’enquêteur : passages épinglés, annotations, notes, protagonistes, relations, événements et journal des recherches. Données écrites par un humain (le journal est une trace automatique des questions posées), indépendantes des générations d’index et non régénérables : à sauvegarder avec le catalogue. Il conserve aussi le rôle et les passages à l’appui de chaque protagoniste, ainsi que les noms relevés que l’enquêteur a ignorés. Schéma en version 3 (`PRAGMA user_version`) ; une base v1 ou v2 est migrée automatiquement à l’ouverture, une transaction par version. |
| `web_data/active_index.json` | Profil web chargé : encodeur, collections, préparation et emplacement des artefacts. |
| `web_data/indexes/<génération>/` | Stockage Qdrant et artefacts propres à une génération BGE-M3. |
| Artefacts de la génération | Texte extrait, pages, segmentation et passages exacts ; checkpoints dans le sous-répertoire `checkpoints/`. |
| `web_data/document-move.json`, `document-delete.json` | Journaux de reprise des mutations documentaires. |
| `web_data/previous_index.json` | Référence précédente ; sa réactivation exige de vérifier la cohérence avec le catalogue courant. |

`SPOC_WEB_DATA` déplace le répertoire de travail web, pas automatiquement le catalogue ni les chemins stockés dans un manifeste. Ne pas transférer une session par simple changement de variable.

Les répertoires de données locaux, modèles, caches et sorties ne sont pas un contexte à lire par défaut. Les [sources](Sources.md) précisent les expériences qui dépendent du poste.

## Contrats à préserver

- **Identité et périmètre** : un document appartient à un seul dossier. Une personne peut apparaître dans plusieurs dossiers ; un homonyme est une autre identité. Les relations passent par les identifiants, jamais par les noms. Le dossier est obligatoire pour la recherche.
- **Langue du dossier** : choix explicite `fr`, `en`, `es` ou `ar`, indépendant de l’interface ; `null` garde les prompts par défaut. Toutes les consignes Qwen, OCR compris, sont en anglais et se terminent par une règle de langue de sortie ([prompt_languages.py](../src/prompt_languages.py)) : langue de l’interface pour les réponses (questions générales, analyse documentaire, traduction ; anglais si l’appel n’en donne pas), langue du dossier pour la synthèse, les libellés de chronologie et de noms et les descriptions d’images OCR (anglais si elle n’est pas définie). Les consignes de reformulation, segmentation PDF et reranking, corrections et fusion comprises, nomment la langue du dossier. La reformulation cherche dans cette langue avec repli sur la question originale ; le reranker juge toujours la question originale et demande ses justifications dans la langue de celle-ci. Le prompt choisi invalide les checkpoints concernés et le cache de reranking ; les reconstructions lisent le réglage du dossier. Voir le [guide](../README-web.md#langue-majoritaire-du-dossier).
- **Traduction des textes affichés** : `POST /api/dossiers/{dossier_id}/excerpt-translation` reçoit un texte à traduire et la langue active de l’interface (`fr`, `en`, `es` ou `ar`). Pour les fichiers ouverts directement en analyse documentaire, `POST /api/excerpt-translation` accepte le même corps sans identifiant de dossier. [ExcerptTranslations.tsx](../frontend/src/components/ExcerptTranslations.tsx) découpe les longs textes en blocs et conserve les traductions dans la vue. [excerpt_translation.py](../src/excerpt_translation.py) utilise le client Qwen configuré pour générer une traduction structurée. Une erreur du modèle, une sortie interrompue ou un résultat vide donne une réponse HTTP 502. Les citations, offsets et pages restent associés au texte original. L’éditeur OCR affiche les traductions en lecture seule et enregistre ses propres champs source. Voir le [guide](../README-web.md#traduire-les-extraits).
- **Espace de travail** : le carnet appartient à l’enquêteur. (1) Autorité : ses données ne sont jamais régénérées ni effacées par une réindexation, une reconstruction d’index ou une nouvelle synthèse ; elles vivent dans `workspace.sqlite`, hors des générations d’index, et n’aboutissent jamais dans le catalogue. (2) Séparation visible : l’interface distingue ce qui vient de Qwen de ce que l’enquêteur a écrit ou validé. (3) Sourçage conservé : un passage épinglé garde une copie exacte de son texte et sa référence. À l’épinglage, le serveur retrouve l’extrait dans l’artefact publié (ou, à défaut, dans la source) et refuse tout extrait introuvable ou dont les positions ne correspondent pas (HTTP 422) ; il ne stocke que des positions vérifiées, ou aucune si l’extrait apparaît plusieurs fois. Sans positions fournies et sans occurrence exacte, l’extrait est recherché en ignorant les blancs entre les mots (sélection dans le lecteur PDF) : c’est alors le sous-texte exact de la source qui est enregistré, jamais le texte reçu. Origines : `search`, `analysis`, `chronology` (avec la mention d’origine), `reader`, `summary`, `profile`. Épingler deux fois le même extrait (même texte exact et même mention) renvoie l’élément existant. Les événements de l’enquêteur suivent les règles de dates de la chronologie et sont refusés (HTTP 422) plutôt que corrigés. Le journal (`history`) conserve les questions posées et un résumé des résultats ; il n’est jamais modifié, seulement supprimé. Quand la pièce est déplacée vers un autre dossier ou supprimée, l’élément passe à `moved` ou `deleted` en gardant son texte, son statut, son annotation et ses liens ; un retour dans le dossier le remet à `present`. La suppression d’un dossier supprime son carnet. Un dossier archivé reste lisible, sans écriture. Le dossier technique `__ocr_workspace__` est refusé (HTTP 404), et tout lien vers une ressource d’un autre dossier est refusé (HTTP 422).
- **Relevé des noms** : donnée dérivée de [names.py](../src/web/names.py), jamais écrite dans `workspace.sqlite`. (1) Vérification : un nom proposé par Qwen est rejeté s’il n’est pas écrit dans son unité ; une adresse électronique, une adresse web ou un identifiant n’est jamais un nom ni une variante, une adresse postale n’est pas un lieu, un texte de loi n’est pas une organisation ; une citation prise dans une annotation entre crochets est rejetée ; un élément relevé n’est gardé que si sa citation est retrouvée dans la source et contient le nom ou une variante, au besoin après élargissement à la phrase ; chaque rejet est compté dans la couverture. (2) Écriture, pas identité : le regroupement se fait par type et par clé d’écriture (casse, accents, apostrophes, tirets, ponctuation et blancs ignorés ; titres retirés devant un nom de personne), l’identifiant d’un nom est l’empreinte de ce couple et reste stable d’une régénération à l’autre. Les écritures voisines (coquille, ordre des mots, nom tronqué dans un mot) reçoivent un même `group` qui ne sert qu’à l’affichage : elles restent des noms distincts, et les rapprochements entre écritures sont seulement proposés. (3) Jointure recalculée : le lien entre un protagoniste du carnet et le relevé n’est jamais stocké ; il est recalculé à chaque lecture à partir du nom et des variantes validés par l’enquêteur, pour le même type (ou tout type si le protagoniste est « autre »). Les variantes proposées par Qwen n’y participent pas. (4) Occurrences : la présence dans les pièces est une recherche mot pour mot, sans modèle, dont chaque extrait est un sous-texte exact de la source. (5) Cycle : préparation après chaque import dans la file des synthèses, invalidation avec elles ; `GET` n’appelle jamais Qwen. Une unité dont la réponse est tronquée est relue en deux moitiés, sans changer les positions absolues des citations. La fusion de deux protagonistes est toujours une action de l’enquêteur. Voir le [guide](../README-web.md#noms-relevés-et-profils).
- **Catalogue** : cinq tables métier, contraintes de clés étrangères, schéma versionné. Une base étrangère ou de version inconnue est refusée ; l'initialisation conserve les données existantes.
- **Champs JSON** : `FieldRecord` impose un identifiant entier unique entre 0 et `2**64 - 1` et six propriétés textuelles non vides : `document_id`, `person_id`, `field_name`, `field_label`, `value`, `source_kind`. Les types sont stricts, les propriétés inconnues refusées, les valeurs sources conservées. Le rattachement au catalogue est validé avant l'indexation.
- **Contexte des champs** : la préparation web inclut la personne explicitement associée, sans inférer une identité depuis le texte. Les valeurs et identifiants d'origine restent conservés.
- **Source PDF** : la référence visuelle est le PDF, y compris pour une pièce convertie (bureautique, image) dont l’original reste téléchargeable (`GET …/documents/{id}/source-file`). Les passages indexés proviennent du texte extrait par pypdf ou de la version OCR approuvée, qui peut inclure des descriptions d’image ; dans un dossier d’enquête, l’OCR est approuvé automatiquement avec `reviewed=false`. Les positions Python ont une fin exclue et les pages physiques commencent à 1. Une page sans texte extrait garde son entrée dans `pages` avec `start == end` ([pdf_extraction.py](../src/pdf_extraction.py)) : aucune position ne lui est attribuée et l’avertissement de la tâche la nomme ; un PDF sans aucune page de texte est refusé. Les titres Qwen sont des propositions ; les corps des passages restent tirés du contenu approuvé ou extrait.
- **Source texte importée** : `source_kind=text`, octets conservés sous `<document_id>.txt`, nom original dans la tâche. Décodage UTF-8 ou UTF-16/32 avec BOM sans transformation des retours à la ligne ; validation avant enregistrement. Artefact `extraction_kind=text`, `pages=[]`, pages des passages à `null`. Le texte structuré reste brut et suit la même publication et les mêmes mutations que le PDF. Les anciennes sources JSON/TXT restent distinctes et ne sont pas automatiquement ingérées.
- **Source audio importée** : [audio_transcription.py](../src/audio_transcription.py) conserve l’original en `<id>.source.<ext>` et sa copie d’écoute en `<id>.audio.mp3`. La file audio produit `<id>.audio.json` avec le texte machine et les repères temporels. La publication génère le `<id>.txt` indexé selon le contrat texte. L’artefact ajoute `audio` (modèle, révision, empreinte du texte, relecture et repères temps/offsets). Les recherches restituent `audio_ms` et `audio_unreviewed`. Le temps et le statut accompagnent les extraits sans entrer dans le texte indexé. La reconstruction vérifie l’empreinte de l’original et l’accord entre le texte publié et le sidecar.
- **Segmentation texte** : [local_segmentation.py](../src/local_segmentation.py) découpe sans modèle, en privilégiant les paragraphes/phrases autour de 1 400 caractères, puis le tokenizer subdivise si nécessaire. Tous les séparateurs et offsets sont conservés. `pipeline=local_text_v1`, version `local-paragraph-v1`, aucune génération Qwen dans les tentatives. Ce parcours couvre les imports, reprises et reconstructions.
- **Segmentation PDF** : deux méthodes, chacune secours de l'autre. Par défaut (`SPOC_SEGMENTATION=cuts`), Qwen ne rend que des points de coupe ([cut_segmentation.py](../src/cut_segmentation.py)) : le texte est présenté en unités numérotées (phrases, à défaut lignes), Qwen rend le numéro de la première unité de chaque passage et un titre, contraint par le schéma aux numéros existants ; les passages sont pris dans la source entre deux coupes et la couvrent par construction. Une réponse mal structurée est redemandée une fois ; si les coupes restent refusées ou sont tronquées, Qwen recopie le texte (deux essais). `SPOC_SEGMENTATION=copy` inverse l'ordre : recopie d'abord, puis une demande de points de coupe. Pour la recopie, Qwen reçoit le texte avec guillemets droits et barres obliques inverses remplacés par des équivalents pleine chasse de même longueur (il ne les échappe pas en JSON) ; les passages sont toujours restitués depuis la source par position. L'ancrage cohérent restaure les frontières sur la source et conserve les zones omises ; si la recopie diffère légèrement (en-tête de page omis, coquille, note déplacée), chaque passage est réancré par sa tête, à condition que 95 % de la recopie se retrouve dans la source. Consignes : jeu `case_languages/v2` du dossier (`segmentation_cuts`, `segmentation`, `segmentation_retry`), à défaut `cuts-v2-english` et `v5-english` ; la version de consigne porte le suffixe `+cuts-v2` en méthode `cuts` (empreinte des points de reprise distincte). Le repli technique signalé, limité à sa fenêtre pour un document long, ne subsiste que si les deux méthodes échouent ; seule une panne de transport fait échouer l'import, sans essayer l'autre méthode. Un point de reprise en repli est retenté par la méthode de secours seule.
- **Embeddings** : pas de troncature silencieuse. Les passages sont subdivisés selon le tokenizer actif. Le profil inclut modèle, révision, instructions, dimension, normalisation et versions pertinentes.
- **Compatibilité** : une même dimension ne suffit pas. Profil, préparation des textes et version des métadonnées sont vérifiés ; une collection incompatible n'est pas convertie automatiquement.
- **Publication** : seuls les documents aux tâches terminées et artefacts présents participent à la recherche PDF. L’artefact d’une pièce OCR porte `ocr={pages, reviewed_pages}` ; tout résultat (sens ou mot exact) qui couvre une page OCR absente de `reviewed_pages` porte `ocr_unreviewed=true`. L’ancien booléen `reviewed` reste lu (vrai : toutes les pages relues ; faux : aucune) ([ingestion.py](../src/ingestion.py), `ocr_unreviewed`). Les extraits sont revérifiés contre la source avant restitution et consultation du cache du reranker.
- **Sous-dossiers** : chemins relatifs (`Auditions/2025`) dans `jobs.sqlite` (colonne `jobs.folder`, table `folders`), jamais dans le catalogue. Un sous-dossier non vide ne se supprime pas (HTTP 409) ; renommer déplace ses descendants. `SearchRequest.folder` restreint la recherche au sous-dossier et à ses descendants, en intersection avec une sélection explicite de documents. Routes : `GET/POST/PATCH/DELETE /api/dossiers/{d}/folders`, `POST …/documents/{id}/folder`, champ `folder` du dépôt multipart.
- **Mutations** : archivage réversible ; déplacement et suppression coordonnent catalogue, tâches, artefacts et index actif. Les générations antérieures ne sont pas synchronisées automatiquement.
- **Priorité des recherches** : [qwen_priority.py](../src/qwen_priority.py). Une recherche analysée (reformulation et reranking) passe avant la préparation des dossiers : synthèse, chronologie et relevé des noms utilisent un client `Background` qui attend, avant chacun de ses appels à Qwen, qu'aucune recherche ne soit en cours ; un appel déjà envoyé va à son terme. Imports, OCR et questions générales ne sont pas concernés. Le reranking reste exclusif (une recherche à la fois) : une nouvelle recherche lève le signal d'arrêt de la précédente, qui s'interrompt avant son prochain appel à Qwen, puis attend le reranker au plus 150 s avant le repli.
- **Mot exact** : [exact_search.py](../src/web/exact_search.py) cherche dans le texte des artefacts publiés (et les valeurs indexées des champs structurés), sans modèle ni index supplémentaire. Le texte est replié caractère pour caractère, à longueur constante : chaque position renvoyée est une position de la source et chaque extrait un sous-texte exact. Les totaux couvrent tout le périmètre, la pagination ne porte que sur les passages restitués. Pas de recherche approchée. En mode sens + mot exact, un terme entre guillemets filtre les candidats avant le reranking, et le mode par défaut reste inchangé. `retrieve_candidates` accepte les trois modes avec la même signature.
- **Artefacts en mémoire** : `service.artifact()` lit chaque artefact une fois par version du fichier (inode, taille, date de modification), dans un cache borné à 256 Mo de fichiers ; l’objet renvoyé est partagé et ne doit pas être modifié.
- **Restitution** : les jugements Qwen peuvent être erronés. Ni le score cosinus ni l'absence de preuve dans les candidats examinés ne démontrent la vérité ou l'absence d'information dans tout le dossier.

Sorties structurées : [ollama_client.py](../src/ollama_client.py) transmet le schéma à Ollama avec des longueurs maximales de texte relevées de moitié, puis coupe tout texte plus long que la limite du schéma à la dernière fin de phrase (si elle tombe après 60 % de la limite) ou au dernier mot. Une limite imposée au caractère près par la grammaire laissait le modèle finir sur un jeton isolé, souvent d'une autre écriture (« según知 »). Le texte coupé reste un préfixe exact, donc une citation raccourcie se retrouve dans sa source ; une sortie sans texte trop long est rendue telle quelle.

Le transport Qwen de l’ingestion utilise un client sans timeout, distinct des clients de recherche. Le transport OCR, en flux, n’a pas de durée maximale de réponse mais borne le silence du serveur à `ocr.SILENCE_SECONDS` (dix minutes) : la page est redemandée une fois, puis l’échec passe par l’erreur de tâche. Le flux est aussi coupé sur une boucle (`ocr.endless_repetition`) ou au-delà de `ocr.MAX_PAGE_CHARACTERS` ; `ocr.closed_answer` complète alors les sections et signale la coupure en observation. Le délai réseau reste hors de l’empreinte de reprise. Le rendu de page attend sans délai local. La conversion et la transcription audio ont leurs propres [limites de durée](../README-web.md#durée-des-imports).

## Frontières de configuration et validation

Le [profil BGE-M3](../src/web/index_config.py) est distinct des valeurs par défaut de [config.py](../src/config.py). La classe `WebIndexConfig.load()` conserve un comportement de compatibilité en l'absence de manifeste : profil MiniLM et préparation sans contexte, également utilisés par les scripts `src/index.py` et `src/search.py`. Ce chemin n'est pas le parcours d'installation courant.

Une migration construit une génération distincte, vérifie les sources et profils, puis remplace atomiquement le manifeste. Les instructions et restrictions de retour arrière sont regroupées dans le [guide web](../README-web.md#reconstruction-de-lindex-bge-m3).

Les [tests](../tests) vérifient les contrats, reprises et erreurs avec des modèles simulés et des stockages temporaires. Les [évaluations](Sources.md#bancs-de-mesure) ont des corpus et des limites propres ; leurs résultats ne valent pas validation générale de l'application.


## OCR et publication

Deux parcours partagent [ocr.py](../src/ocr.py) et le sidecar :

- **Dossier d’enquête (automatique)** : un PDF dont au moins une page n’a pas de texte numérique (en entier : champ `ocr_pages` du sidecar, décidé par `ocr.pages_to_transcribe` ; une sélection antérieure limitée aux pages sans texte est étendue au démarrage ou à la reprise par `ocr.extended_selection`, les pages lues étant gardées) ou une image convertie passent dans la file OCR (`ocr_executor`, un travailleur), distincte de la file d’indexation. Les pages sont approuvées telles quelles avec `reviewed_pages=[]` et la durée de chaque page (`seconds`), puis la pièce rejoint la file d’indexation. `POST /api/jobs/{id}/stop` (200) arrête entre deux pages ou en coupant le flux de la page en cours ; l’état devient `stopped`. `POST /api/jobs/{id}/resume` (202) reprend, `POST /api/jobs/{id}/index-partial` (202) indexe les pages terminées (les autres restent vides et signalées). Au redémarrage, une tâche OCR en cours ou en attente devient `stopped` (« OCR interrompu »). À l’arrêt du serveur, la file OCR est arrêtée en premier.
- **Espace de préparation** : `POST /api/dossiers/{dossier_id}/ocr-imports` enregistre le PDF et une source OCR durable. `GET` et `PUT` sur `/api/dossiers/{dossier_id}/documents/{document_id}/ocr` servent à consulter, corriger, reprendre ou approuver, dans les deux parcours. Les états queued/running interdisent les mutations ; review signifie « OCR à vérifier » et ne participe jamais à la recherche. Publier une correction marque toutes les pages relues. L’espace de préparation n’a plus d’interface ; l’API reste.
- **Relecture page par page** (fiche de la pièce) : `GET …/documents/{id}/pages` liste les pages physiques (origine `digital` ou `ocr` ; une page `digital` dans une pièce OCR ne vient que d’un import antérieur à l’OCR du document entier, texte publié, transcription publiée seule, relecture, brouillon, relecture Qwen en cours). `PUT …/ocr/pages/{n}` enregistre un brouillon (`draft` dans le sidecar ; un brouillon égal à la version publiée est supprimé) ou le drapeau `reviewed`, qui réécrit seulement `ocr.reviewed_pages` de l’artefact, sans réindexer. `POST …/ocr/pages/{n}/retry` (202) relit une page dans la file OCR ; le résultat devient un brouillon, ses observations dans `draft_source`. `POST …/ocr/publish` (202) applique les brouillons, marque ces pages relues et réindexe une fois. Une page numérique refuse ces opérations (400) ; une pièce en traitement les refuse (409).
- **Ingestion** : `GET /api/dossiers/{d}/ingestion` compte pièces prêtes, en attente d’indexation, d’OCR et à régler, et estime le temps d’OCR restant (moyenne des `seconds` du dossier, durée entre deux pages terminées, 15 s à défaut). `GET/POST /api/dossiers/{d}/import-reports` conserve le bilan d’un import de dossier ; `documents()` expose `parent_document_id`, `created_at` et `unreviewed_pages`.

`ocr.transcribe` envoie `ocr.PARALLEL_PAGES` pages à la fois et n’écrit le sidecar que depuis son fil principal, pages triées ; une page en échec laisse finir et enregistrer celle lue à côté. `ocr.render` produit un PNG, ou un JPEG au-delà de `ocr.JPEG_ABOVE_BYTES` ; l’étiquette de rendu de l’empreinte n’a pas changé, les reprises gardent leurs pages. Le transport OCR lit la réponse d’Ollama en flux (`stream_chat`) : il interrompt la page sur demande d’arrêt et coupe une réponse qui recommence `## Transcription` après `## Image descriptions` (boucle observée avec Qwen 4). `parse_page` garde la première série complète de sections ; une réponse invalide ou tronquée est redemandée une fois. Une erreur conserve les pages terminées.

Le sidecar OCR reste adjacent au PDF, indépendant du manifeste d’index. Ses pages
physiques incluent les pages sans texte. La transcription approuvée est assemblée
avant segmentation. Chaque paragraphe de description approuvé est indexé à part
avec `content_kind=image_description`, les positions dans le champ `image_descriptions`
de l’artefact et un lien vers la page physique. Le mode Général utilise les mêmes
descriptions comme sources. Avec uniquement des descriptions, l’artefact contient
`segmentation=null`. Les observations et réponses brutes restent dans le sidecar.
L’artefact conserve l’origine OCR, l’empreinte de la série et celle de la transcription.
La reconstruction utilise ce même chemin d’ingestion. Une republication remplace les
passages du document avant de rendre son état done ; un échec reste exclu de la recherche.

### Périmètre de préparation OCR

Les nouvelles transcriptions utilisent le dossier technique réservé `__ocr_workspace__`, créé au démarrage et filtré de la liste des dossiers d’enquête. Il assure le rattachement obligatoire du catalogue sans choisir un dossier utilisateur implicitement. Le choix de destination est obligatoire lors de `edit_ocr(publish=True, destination=...)` ; le déplacement précède l’indexation. Aucun déplacement automatique des transcriptions préexistantes n’est effectué. Voir le [guide OCR](../README-web.md#ocr).


## Audio et publication

Sur `…/documents/{id}`, `GET /audio` sert la copie d’écoute avec prise en charge des requêtes HTTP Range. `GET /source` renvoie le texte publié et ses plages audio. `GET /audio/transcript.txt` sert la transcription horodatée. `POST /audio/publish` reçoit `revision`, `edits` (texte par numéro de passage) et `reviewed` (relecture de la pièce). Le sidecar conserve le texte machine avec les corrections superposées. Une édition concurrente ou une révision obsolète donne un HTTP 409. La republication réindexe le texte corrigé. Toute erreur pendant l’indexation permet une relance depuis le sidecar et la copie d’écoute sauvegardés. L’état d’ingestion expose `waiting_audio` et `audio_running`.

## Synthèses hiérarchiques et mode Général

Le [moteur de synthèse](../src/summaries.py) contrôle les sorties structurées et les références,
réduit les sections par lots bornés, puis produit les résumés documentaires, les thèmes transversaux et la synthèse du dossier. Les thèmes relient les pièces citées et alimentent les questions générales.
À chaque étape, le modèle cite des alias courts (`R1`, ou des numéros pour les thèmes) que le schéma de sortie
restreint aux références du lot ; une proposition qui citerait un alias absent est écartée sans faire échouer le lot.
La préparation de fond accorde 4 096 jetons de sortie et 180 s par appel.
[general.py](../src/web/general.py) orchestre une file séquentielle indépendante,
les instantanés des documents publiés et les questions générales. Les synthèses ne
lisent pas l'index du mode Recherche, et aucune n'y est écrite.

Une question générale est le seul lien entre les deux : elle appelle
`retrieve_candidates` (mode par défaut, reformulation comprise, `diversify=True`,
20 candidats), puis place d'abord le meilleur passage de chaque pièce et complète par
score sous 24 000 caractères, présentés dans l'ordre de lecture. S'y ajoutent la
synthèse racine, les thèmes et les résumés des pièces représentées, sous 6 000 caractères.
Aucun reclassement Qwen : le lecteur de la réponse joue ce rôle, sans second appel.
L'instantané associe chaque passage indexé (`passage_id`) à une source à plage exacte,
retenue seulement si le texte de l'artefact correspond ; ces sources sont hors révision
et ne rendent pas obsolètes les synthèses existantes. Un passage trouvé mais absent de
l'instantané ou différent de lui n'est pas transmis au modèle.
Le modèle ne voit que des alias courts (`E1`, `S1`) contraints par le schéma de sortie ;
le backend les remplace par les identifiants de sources et écarte toute proposition
qui cite un alias non fourni. La réponse renvoie ses sources citées, texte compris, et
une portée comptée par le programme (extraits, pièces représentées, propositions écartées).
La clé du cache de réponses couvre la révision des synthèses, l'empreinte des passages
indexés de l'instantané, le prompt et les budgets. Une erreur de délai Qwen devient un
503 explicite (« Qwen est occupé ») ; la reformulation et la génération partagent
une attente de 150 s, avec au moins 60 s pour la génération.

La provenance relie chaque proposition à des plages exactes du texte extrait, avec
pages physiques si disponibles. Le backend refuse un identifiant non fourni au modèle.
Cela ne vérifie pas automatiquement l’implication sémantique entre source et proposition.
Les résumés sont des données dérivées, jamais une autorité sur les pièces originales.
Les révisions incluent le prompt, les sources et le périmètre : seuls les nœuds de la
révision actuelle sont servis, y compris pour le cache de réponses. La publication
d’une racine dans SQLite est atomique ; les nœuds intermédiaires permettent la reprise.
Une suppression ou un déplacement annule les tâches concernées et purge leur espace
de cache ; les travailleurs annulés purgent leurs écritures résiduelles en quittant.
Consulter le [guide de la vue d’ensemble](../README-web.md#vue-densemble) pour couverture, reprise,
API et limites de latence et de sélection du contexte.

La chronologie ([chronology.py](../src/web/chronology.py)) relève les **mentions datées**
des pièces publiées. Une mention est le relevé de ce qu'un passage dit, avec sa citation
exacte, jamais un fait établi. Les unités de lecture sont les sources de l'instantané du
mode Général (au plus 4 500 caractères, sans chevauchement) ; Qwen propose des mentions
par unité et le code les vérifie avant tout stockage : citation retrouvée dans la source
(positions et texte conservés viennent de la source), date présente dans la citation,
dates valides et ordonnées, précision et dérivation recalculées, personnes et lieux
retrouvés dans la citation. Une mention non vérifiée est rejetée et seulement comptée.
À la restitution, une mention sans date relevée dont l'expression n'est qu'une durée ou
une heure (`timeless`) est écartée et comptée dans `ignored` ; elle reste stockée, et un
repère relatif (« trois jours plus tard ») est conservé.
Les résultats sont stockés dans l'espace SQLite des synthèses, sous la portée du dossier :
un déplacement, une suppression ou un changement de langue les purgent avec elles, et la
file de fond est la même (un seul travail Qwen à la fois). Le cache par unité permet de
reprendre sans rappeler le modèle ; la racine est publiée à la fin. L'identifiant d'une
mention (`mention_id`) dérive du document, de la position et de l'expression de date, pas
du dossier : il survit à un déplacement. La révision combine prompt, version et révision
des synthèses. `GET` ne déclenche jamais d'appel au modèle ; `POST` prépare ou complète.

## Analyse documentaire

[document_analysis.py](../src/web/document_analysis.py) prépare un instantané textuel
par pièce à partir des artefacts publiés, d’une source texte du catalogue ou d’un
dépôt indépendant. Les descriptions OCR approuvées sont analysées séparément et
gardent leur page. Aucun appel Qwen ne reçoit un mélange de pièces. Les fenêtres
chevauchantes couvrent tout le texte. Les candidats BGE-M3 peuvent avancer certaines
fenêtres dans l’ordre de traitement des pièces indexées ; toutes les fenêtres sont lues,
il n’existe pas de lecture partielle. Un dépôt direct, sans index, est lu dans l’ordre
du texte. Toute citation doit
être localisable sans ambiguïté dans sa fenêtre avant restitution. Le rapprochement
privilégie la correspondance exacte, puis tolère les blancs et certaines variantes
typographiques. En dernier recours, une recopie qui a corrigé l’OCR (casse, accents,
ponctuation parasite, coquilles) est acceptée si elle compte au moins `APPROXIMATE_MIN`
(40) lettres et chiffres et concorde à `APPROXIMATE_RATIO` (90 %) avec un seul passage
contigu de la fenêtre. Les offsets et l’extrait proviennent toujours du texte source.
La consigne distingue l’auteur et le destinataire d’un acte, la personne entendue et les
propos qu’elle rapporte, et interdit de rattacher une date, un rôle ou un lien de parenté
que le texte ne donne pas. Un contrôle de fidélité suit chaque fenêtre qui a des constats
localisés : Qwen relit leurs descriptions face au texte de la fenêtre précédé de
`FIDELITY_CONTEXT` (1 600) caractères, où se trouve souvent l’en-tête de l’acte. Une
description fidèle est gardée, une description inexacte (personne, auteur, destinataire,
rôle, parenté, date ou sens) est remplacée par la correction proposée, un constat sans
fondement est retiré avant d’être émis. Un contrôle refusé laisse les constats inchangés.
Chaque appel de lecture dispose de 8 192 jetons de sortie et de 180 s : une section riche
en constats tronquée au-delà serait perdue.
Mesure de l’effet : [banc Mancha du 11 décembre 2026](Sources.md).
Une relecture ciblée par section tente de localiser les citations rejetées ou
d’étoffer celles en bord de fenêtre avec le texte voisin. Elle ne demande que les
constats concernés. Un échec conserve les citations déjà localisées. Lorsque deux
fenêtres produisent un même constat ancré dans un passage commun, le flux peut
remplacer le constat précédent par une version mieux étayée. Chaque constat porte
une marque de pertinence (`relevance`) produite par le même appel Qwen : `direct`
s’il remplit toutes les conditions de la question, `related` sinon. Une marque
absente vaut `direct`. Une description qui affirme l’absence d’information dans
le texte lu (« le texte ne contient aucune information sur… ») est classée
`related` par programme. Un constat remplacé garde la marque `direct` s’il l’avait.
Après la lecture, une relecture finale soumet les constats `direct` à Qwen par lots
de `VERIFY_BATCH` (12), avec la question, leur description et leur citation : le
modèle énumère les conditions de la question, puis rend un verdict par constat. Ceux
qui n’en remplissent pas toutes les conditions passent en `related`. Une condition de
cadre que le constat ne répète pas (jour d’audience, témoin entendu) est tenue pour
remplie, sauf indication contraire dans le constat ; plusieurs personnes ou éléments
visés par la question forment une seule condition, remplie par l’un d’eux. La relecture ne
promeut ni ne supprime rien ; un lot refusé ou un constat sans verdict reste `direct`,
et une panne de transport l’arrête. Elle n’a pas lieu si la lecture s’est interrompue
sur une panne. Lors d’une reprise, elle porte aussi sur les constats directs renvoyés
par le client.
Rien n’est supprimé : l’interface affiche les constats directs, puis les connexes
repliés.

Côté interface, le relevé est le quatrième type du formulaire Rechercher
(`SearchTool = SearchKind | "survey"`), qui partage la question et la sélection de
pièces avec les recherches de passages ; l’API de recherche ne reçoit que les trois
`SearchKind`. Le relevé exige une pièce cochée ou un fichier hors dossier.
[useDocumentSurvey.ts](../frontend/src/hooks/useDocumentSurvey.ts) lit les pièces une
à une, gère l’arrêt, la reprise (`resume`) et le journal (`workspace.record("analysis", …)`) ;
`SurveyResults` n’affiche que les résultats. Sous les passages trouvés, « Lire ces
pièces en entier » coche ces pièces et choisit le relevé, sans le lancer.

`POST /api/document-analysis` reçoit en multipart une `question`, une langue
`language` (`en` par défaut, ou `fr`, `es`, `ar`) et une seule pièce, désignée
par `dossier_id` avec `document_id` ou par un champ `file`. Champ facultatif :
`resume`, un JSON `{revision, sections, findings}` qui poursuit une lecture
antérieure interrompue (erreur ou arrêt). Un ancien champ `mode` est ignoré, la
pièce étant lue en entier. Le serveur ne garde aucun état : le client renvoie l’empreinte de
la pièce reçue dans `start`, les numéros des sections déjà lues et les constats
affichés (`finding_id`, `section`, `start`, `end`, `description`, `relevance`).
Seules les sections restantes sont lues ; les constats renvoyés servent au
dédoublonnage et leurs identifiants sont conservés. Une empreinte différente
(pièce modifiée) ou une section inconnue donne une réponse 422. Le flux
`application/x-ndjson` émet les événements suivants.

`POST /api/document-analysis/summary` (JSON) rédige la synthèse de fin de relevé :
`question` (1 à 2 000 caractères), `language` (`en` par défaut, ou `fr`, `es`, `ar`) et
`findings`, 1 à 2 000 objets `{ref, document, relevance, description, quote}` (`relevance`
vaut `direct` ou `related`, `ref` est un entier unique numéroté par le client dans
l’ordre d’affichage). La synthèse est cumulative et couvre tous les constats :
`summarize_findings` les découpe, dans l’ordre reçu et citations tronquées à 700
caractères, en lots d’au plus `SUMMARY_BATCH_BYTES` (50 000 octets). Le premier lot est
résumé seul (`SUMMARY_PROMPT`) ; chaque lot suivant est envoyé avec la synthèse obtenue
jusque-là (`SUMMARY_UPDATE_PROMPT`), que Qwen complète, nuance ou corrige. Chaque appel
suit la règle de langue de sortie commune et une sortie structurée
`{sentences: [{text, refs}]}` dont les renvois admis sont ceux du lot et de la synthèse
précédente. Réponse : `{sentences: [{text, refs}], total, steps}`. Les renvois non admis
sont écartés, puis les phrases sans renvoi valide ; une étape vide ou invalide, ou une
panne de transport, donne 502 (« Synthèse indisponible. »). Avant chaque étape, un client
déconnecté arrête la synthèse (réponse 204). Une entrée vide ou invalide donne 422. L’appel
est interactif : il utilise `analysis_client` (180 s, 8 192 jetons) sans passer par
`qwen_priority`, comme la lecture, et ne cède donc pas la place à la préparation du
dossier. Le client n’appelle la route que si au moins un constat existe et que le relevé
n’a pas été arrêté ; le texte de la synthèse n’est pas conservé dans le journal.

| Événement | Contrat |
|---|---|
| `start` | Nombre de sections lues dans ce flux (`total`), métadonnées du dépôt direct (`local_source`) et disponibilité du PDF original associé (`has_original_pdf`). Champs additifs : nombre de sections de la pièce (`document_sections`), sections sautées car déjà lues (`skipped_sections`) et empreinte à renvoyer pour une reprise (`revision`). |
| `section` | Constats et compteur de citations non localisées (`rejected_citations`). `findings: null` signale une section en erreur. Un `finding_id` répété remplace le constat associé dans ce flux. Champ additif : numéro de la section dans l’ordre du texte (`section`) ; chaque constat porte `relevance`. |
| `review` | Relecture finale, émise après les sections s’il reste des constats `direct` : nombre de constats à relire (`total`), déjà relus (`checked`) et identifiants (`finding_id`) à passer en `related`. Un premier événement l’annonce avec `checked: 0`, puis un par lot. |
| `end` | Fin du flux. Une erreur de transport peut laisser des sections non parcourues. |

Le navigateur envoie une requête par pièce, séquentiellement, et réutilise le
lecteur de sources. Les dépôts directs et les résultats d’analyse restent
temporaires. L’arrêt côté navigateur interrompt la lecture du flux. Un appel
Qwen déjà engagé peut encore se terminer côté serveur.
