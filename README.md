# Sillage — recherche documentaire avec BGE-M3

Sillage permet d’importer un dossier complet de pièces (PDF, bureautique, photos, courriels, textes) dans un dossier d’enquête, d’y rechercher un passage et d’ouvrir la pièce originale pour le vérifier. Les scans et les photos sont transcrits automatiquement. Les jeux de démonstration fournis sont fictifs.

| Pour… | Parcours |
|---|---|
| Trouver un passage exact | [Recherche sémantique](README-web.md#recherche-sémantique) dans les documents indexés du dossier |
| Interroger plusieurs pièces ou déposer un fichier pour une question | [Analyse documentaire](README-web.md#analyse-documentaire) avec citations par pièce |
| Obtenir une vue d’ensemble du dossier | [Vue d’ensemble](README-web.md#vue-densemble) avec synthèses et réponses sourcées |
| Importer un dossier de pièces | [Imports](README-web.md#imports) : formats pris en charge, bilan avant envoi, sous-dossiers |
| Transcrire un scan ou une photo | [OCR](README-web.md#ocr) Qwen 4 automatique, mention « OCR non relu », arrêt et reprise ; relecture page par page à tout moment |
| Suivre l’ingestion et parcourir chaque pièce | [Onglet Pièces](README-web.md#onglet-pièces) : avancement, actions groupées, fiche de la pièce (résumé, original et texte côte à côte, images, liens) |
| Savoir qui est nommé dans les pièces, et où | [Noms relevés et profils](README-web.md#noms-relevés-et-profils) : relevé préparé après l’import, profil par nom avec citations, ajout au carnet |
| Conserver et structurer ses déductions | [Carnet de l’enquêteur](README-web.md#carnet-de-lenquêteur) : passages épinglés, notes, protagonistes, relations, événements, journal des recherches, export, rapport imprimable et sauvegarde |

## Trouver le bon contexte

| Besoin | Lire |
|---|---|
| Consignes pour un agent | [AGENTS.md](AGENTS.md), importé par [CLAUDE.md](CLAUDE.md) |
| Installer, lancer, importer, reconstruire un index | [Guide web](README-web.md) |
| Comprendre les composants, les flux et les contrats | [Architecture](wiki/Architecture.md) |
| Trouver une expérience, une preuve ou une limite connue | [Sources](wiki/Sources.md) |

Lire seulement le document correspondant à la tâche.

Le code applicatif se trouve dans `src/` et `frontend/`, les consignes des modèles dans `prompts/` et les tests automatisés dans `tests/`. Le banc fonctionnel (protocole, références Coblence et Mancha) est dans `experiments/fonctionnel/`. Les stockages locaux du catalogue et des index sont décrits dans l’[architecture](wiki/Architecture.md#autorités-et-persistance).

## Version de référence

- Embeddings locaux : **BAAI/bge-m3**, révision épinglée dans le profil web.
- Préparation des champs : contexte de la personne explicitement associée.
- PDF : segmentation par points de coupe numérotés, recopie du texte par Qwen en secours (ordre inversé avec `SPOC_SEGMENTATION=copy`), puis subdivisions adaptées au tokenizer si nécessaire.
- Recherche : mode sémantique uniquement, filtrage par dossier et documents, 50 candidats par défaut, reranking V3 ; deux curseurs de 1 à 100 règlent les candidats et les extraits affichés (5 par défaut).
- Interface : français, anglais, espagnol et arabe ; lecture RTL pour l'arabe ; thèmes nuit (par défaut) et jour.
- Langue majoritaire par dossier : choix indépendant de l’interface pour les consignes Qwen et la reformulation des recherches ; voir le [guide](README-web.md#langue-majoritaire-du-dossier).
- Stockages : catalogue SQLite, tâches SQLite, carnet de l’enquêteur et journal des recherches (`workspace.sqlite`, schéma v3 migré automatiquement), Qdrant local et fichiers sources/artefacts.

Le profil réellement chargé dépend de `web_data/active_index.json`. Vérifier `GET /api/health` après démarrage. **L'absence de manifeste n'active pas automatiquement BGE-M3** : construire l'index selon le [guide d'installation](README-web.md#installation) avant d'utiliser une installation neuve.

Les scripts `src/index.py` et `src/search.py` sont un accès en ligne de commande aux champs JSON avec le profil MiniLM par défaut de `src/config.py`. Ils ne suivent pas le profil web actif et ne reconstruisent pas son index.

## Démarrage habituel

Sur un poste déjà installé, avec un catalogue et un index BGE-M3 actifs :

```bash
./scripts/start-web.sh
```

Ouvrir [l'application locale](http://127.0.0.1:5173). Un seul backend doit ouvrir le stockage Qdrant local. Il n'est pas nécessaire de réindexer pour lancer l'interface.

Le tunnel Qwen sert notamment à segmenter les PDF, reformuler les recherches et juger la pertinence. Les fichiers texte sont découpés localement. Une recherche sur des documents déjà indexés peut se replier sur le classement cosinus lorsque Qwen est indisponible. Voir le [guide web](README-web.md#qwen-distant).

## Vérifications

Depuis la racine, après installation des dépendances de développement :

```bash
.venv/bin/python -B -m unittest discover -s tests -v
node frontend/scripts/check-i18n.cjs
cd frontend
pnpm build
```

Les dépendances nécessaires à la suite complète sont dans `requirements-dev.txt`, qui inclut les dépendances web et ReportLab. Les tests vérifient les contrats avec des modèles simulés ; ils ne prouvent pas la qualité sémantique de BGE-M3 ou de Qwen. Les protocoles et limites des évaluations réelles sont indexés dans les [sources](wiki/Sources.md).

## Limites à conserver

Le dossier est sélectionné explicitement ; un nom n'est jamais une clé d'identité. Les passages doivent rester alignés avec leur texte source et leurs pages physiques. Un score cosinus ou un jugement Qwen n'est pas une probabilité de vérité.

Un PDF dont au moins une page n’a pas de texte numérique passe en entier à l’[OCR](README-web.md#ocr). Les enregistrements pris en charge passent à la [transcription audio locale](README-web.md#transcription-audio). Ces transcriptions sont indexées dès leur préparation et signalées tant qu’elles n’ont pas été relues. La vidéo et les archives ne sont pas importées. Le service local n'a pas d'authentification et n'est pas destiné à être publié tel quel. Les petits corpus d'évaluation ne démontrent pas une fiabilité générale.
