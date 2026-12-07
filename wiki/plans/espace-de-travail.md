# Plan d’implémentation — Espace de travail de l’enquêteur

Plan autonome pour un agent d’implémentation. Lire d’abord [AGENTS.md](../../AGENTS.md), puis les sections « Autorités et persistance » et « Contrats à préserver » de l’[architecture](../Architecture.md). Ce fichier est temporaire : le supprimer une fois la fonctionnalité livrée et documentée.

## 1. Objectif

Donner à l’enquêteur un endroit où **conserver et structurer ce qu’il déduit** d’un dossier : passages épinglés, annotations, notes, protagonistes et leurs variantes de nom, relations entre protagonistes (graphe), événements qu’il établit lui-même, et export du tout.

Trois principes non négociables :

1. **Autorité de l’enquêteur.** Ces données sont écrites par un humain. Elles ne sont jamais régénérées, ni effacées par une réindexation, une reconstruction d’index ou une nouvelle synthèse.
2. **Séparation visible.** L’interface distingue toujours ce qui vient de Qwen (mentions, résumés) de ce que l’enquêteur a écrit ou validé.
3. **Sourçage conservé.** Un passage épinglé garde une copie exacte de son texte et sa référence. Si la pièce disparaît, la note reste lisible et le dit.

## 2. Ordre de réalisation et dépendances

Le travail se découpe en cinq lots, à livrer dans l’ordre. Chaque lot laisse la suite de tests verte.

| Lot | Contenu | Dépend du plan [chronologie](chronologie.md) |
|---|---|---|
| 1 | Stockage, passages épinglés, statuts, annotations, notes, onglet « Carnet » | Non |
| 2 | Protagonistes, variantes de nom, relations et graphe | Non |
| 3 | Événements de l’enquêteur et intégration à la frise | **Oui** : `ChronologyPanel.tsx` doit exister |
| 4 | Export Markdown | Non |
| 5 | Documentation | Non |

Si la chronologie n’est pas encore fusionnée, faire les lots 1, 2, 4 et 5, puis s’arrêter et le signaler. Les fichiers `types.ts`, `client.ts`, `translations.json`, `styles.css`, `app.py` et `service.py` sont aussi modifiés par le plan chronologie : n’y faire que des ajouts, en fin de bloc.

Exclus : toute nouvelle dépendance Python ou npm, toute modification du catalogue (`catalogue.sqlite`, cinq tables, schéma versionné), de l’index ou des artefacts, l’authentification et la notion d’auteur (un seul utilisateur par poste).

## 3. Fichiers

| Action | Fichier |
|---|---|
| Créer | `src/web/workspace.py` (stockage SQLite, validations, export, routes) |
| Créer | `tests/test_workspace.py` |
| Créer | `frontend/src/hooks/useWorkspace.ts`, `frontend/src/components/WorkspacePanel.tsx`, `frontend/src/components/PinButton.tsx`, `frontend/src/components/RelationGraph.tsx` |
| Modifier, ajouts minimaux | `src/web/app.py`, `src/web/service.py`, `src/web/management.py`, `frontend/src/App.tsx`, `frontend/src/components/DocumentAnalysisPanel.tsx`, `frontend/src/components/DeleteDialog.tsx`, `frontend/src/components/HelpDialog.tsx`, `frontend/src/api/client.ts`, `frontend/src/types.ts`, `frontend/src/translations.json`, `frontend/src/styles.css` |
| Modifier au lot 3 | `frontend/src/components/ChronologyPanel.tsx`, `frontend/src/components/GeneralPanel.tsx` |
| Documenter | `wiki/Architecture.md`, `README-web.md`, `README.md` |

## 4. Stockage : `web_data/workspace.sqlite`

Chemin : `service.data_path / 'workspace.sqlite'`. Il est dans le répertoire de travail web, **pas** dans le répertoire d’artefacts d’une génération d’index : une reconstruction ne le touche pas.

Classe `WorkspaceStore(path)` : une connexion par opération (comme `JobRepository` dans `src/web/jobs.py`), `PRAGMA foreign_keys = ON` à chaque connexion, version du schéma dans `PRAGMA user_version` (valeur 1). À l’ouverture : base vide → créer le schéma ; version 1 → continuer ; autre version → lever `ValueError('Version de l’espace de travail inconnue.')` sans rien modifier.

Identifiants : `uuid4` en texte. Dates : ISO 8601 UTC. Toutes les tables portent `dossier_id TEXT NOT NULL`, `created_at`, `updated_at`.

```sql
-- Passage épinglé : copie figée d'un extrait source.
CREATE TABLE items (
  item_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL,
  document_id TEXT NOT NULL, document_name TEXT NOT NULL,
  text TEXT NOT NULL,                 -- extrait exact de la source
  start INTEGER, "end" INTEGER,       -- positions dans le texte de l'artefact, si connues
  page INTEGER, content_kind TEXT,    -- content_kind : NULL ou 'image_description'
  has_original_pdf INTEGER NOT NULL DEFAULT 0,
  origin TEXT NOT NULL CHECK (origin IN ('search','analysis','chronology')),
  question TEXT,                      -- question ayant mené à l'extrait, si connue
  mention_id TEXT, mention TEXT,      -- lot 3 : identifiant et copie JSON de la mention
  status TEXT NOT NULL DEFAULT 'to_check'
    CHECK (status IN ('to_check','confirmed','contradicted','dismissed')),
  comment TEXT NOT NULL DEFAULT '',   -- annotation de l'enquêteur
  source_state TEXT NOT NULL DEFAULT 'present'
    CHECK (source_state IN ('present','moved','deleted')),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE UNIQUE INDEX items_unique ON items (dossier_id, document_id, text, COALESCE(mention_id, ''));

CREATE TABLE notes (
  note_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL,
  title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '',   -- texte brut, affiché sans rendu HTML
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE note_items (
  note_id TEXT NOT NULL REFERENCES notes ON DELETE CASCADE,
  item_id TEXT NOT NULL REFERENCES items ON DELETE CASCADE,
  PRIMARY KEY (note_id, item_id));

-- Lot 2
CREATE TABLE entities (
  entity_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('person','place','organization','other')),
  name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  UNIQUE (dossier_id, kind, name));
CREATE TABLE aliases (                -- variantes telles qu'écrites dans les pièces
  entity_id TEXT NOT NULL REFERENCES entities ON DELETE CASCADE,
  alias TEXT NOT NULL, PRIMARY KEY (entity_id, alias));
CREATE TABLE relations (
  relation_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL,
  source_entity TEXT NOT NULL REFERENCES entities ON DELETE CASCADE,
  target_entity TEXT NOT NULL REFERENCES entities ON DELETE CASCADE,
  label TEXT NOT NULL,                -- libre : « frère de », « a hébergé »
  status TEXT NOT NULL DEFAULT 'to_check'
    CHECK (status IN ('to_check','confirmed','contradicted','dismissed')),
  comment TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  CHECK (source_entity <> target_entity));
CREATE TABLE relation_items (
  relation_id TEXT NOT NULL REFERENCES relations ON DELETE CASCADE,
  item_id TEXT NOT NULL REFERENCES items ON DELETE CASCADE,
  PRIMARY KEY (relation_id, item_id));

-- Lot 3
CREATE TABLE events (                 -- événement établi par l'enquêteur
  event_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL,
  title TEXT NOT NULL,
  date_start TEXT, date_end TEXT,     -- AAAA, AAAA-MM ou AAAA-MM-JJ, ou NULL
  comment TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'to_check'
    CHECK (status IN ('to_check','confirmed','contradicted','dismissed')),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE event_entities (
  event_id TEXT NOT NULL REFERENCES events ON DELETE CASCADE,
  entity_id TEXT NOT NULL REFERENCES entities ON DELETE CASCADE,
  PRIMARY KEY (event_id, entity_id));
CREATE TABLE event_items (
  event_id TEXT NOT NULL REFERENCES events ON DELETE CASCADE,
  item_id TEXT NOT NULL REFERENCES items ON DELETE CASCADE,
  PRIMARY KEY (event_id, item_id));
```

Créer tout le schéma dès le lot 1 (une seule version), même si les tables des lots 2 et 3 ne sont pas encore exposées.

Limites de taille, vérifiées par pydantic dans les corps de requête : `text` 20 000, `comment` 5 000, `question` 2 000, `title` et `name` 200, `label` et `alias` 120, `body` 50 000, `description` 5 000, listes de liens 200.

## 5. Règles communes de l’API

Préfixe : `/api/dossiers/{dossier_id}/workspace`. Routes déclarées par une fonction `register_routes(app)` dans `workspace.py`, appelée dans `create_app` juste avant `return app` (un import et une ligne dans `app.py`). Dans `WebService.__init__`, après la création de `self.general` : `self.workspace = WorkspaceStore(self.data_path / 'workspace.sqlite')`.

- Lectures : `service.require_dossier(dossier_id, allow_archived=True)`. Écritures : `service.require_dossier(dossier_id)`, qui refuse un dossier archivé (HTTP 400 par le gestionnaire existant).
- Le dossier technique `__ocr_workspace__` (constante `OCR_WORKSPACE` de `service.py`) est refusé partout : HTTP 404.
- Toute ressource visée par son identifiant doit appartenir au dossier de l’URL, sinon HTTP 404. Un lien vers une ressource d’un autre dossier est refusé : HTTP 422.
- Création : HTTP 201 avec la ressource complète. Modification : `PATCH` partiel, renvoie la ressource complète. Suppression : `DELETE`, renvoie `{"ok": true}`.
- Les gestionnaires d’erreur existants transforment `ValueError` en HTTP 400 avec un message générique. Pour un message précis, lever `HTTPException` explicitement.
- Le contrôle d’origine des requêtes d’écriture est déjà fait par le middleware de `app.py`.

`GET /api/dossiers/{dossier_id}/workspace` renvoie tout l’état du dossier en une fois :

```text
{ items: [...], notes: [...], entities: [...], relations: [...], events: [...] }
```

Chaque note porte `item_ids`, chaque entité `aliases`, chaque relation `item_ids`, chaque événement `entity_ids` et `item_ids`. Tri : `created_at` croissant, sauf les événements, triés par `(date_start est nul, date_start, created_at)`.

## 6. Lot 1 — Passages épinglés, annotations, notes

### 6.1 Routes

| Route | Corps |
|---|---|
| `POST /workspace/items` | `document_id`, `document_name`, `text`, `origin`, et facultatifs `start`, `end`, `page`, `content_kind`, `has_original_pdf`, `question` |
| `PATCH /workspace/items/{item_id}` | `status`, `comment` |
| `DELETE /workspace/items/{item_id}` | |
| `POST /workspace/notes` | `title`, `body`, `item_ids` |
| `PATCH /workspace/notes/{note_id}` | `title`, `body`, `item_ids` (remplace la liste) |
| `DELETE /workspace/notes/{note_id}` | |

### 6.2 Vérification d’un passage à l’épinglage

Dans cet ordre :

1. Le document appartient au dossier : `Catalog(service.catalog_path, read_only=True).get_document(dossier_id, document_id)` non nul, sinon HTTP 404.
2. Si un artefact publié existe (`service.artifact(dossier_id, document_id)` ne lève pas `ValueError`), le texte de référence est `artifact['image_descriptions']` quand `content_kind == 'image_description'`, sinon `artifact['text']`.
   - `start` et `end` fournis : exiger `reference[start:end] == text`, sinon HTTP 422 « L’extrait ne correspond pas à la source. »
   - Sinon : chercher `text` dans la référence. Une seule occurrence → enregistrer ses positions. Plusieurs → positions nulles. Aucune → HTTP 422, même message.
3. Sans artefact (anciens champs JSON du catalogue) : comparer à `service.source(dossier_id, document_id)['text']` par simple présence de `text`, sinon HTTP 422.
4. Doublon (même dossier, document, texte et `mention_id`) : renvoyer l’élément existant avec HTTP 200, sans rien créer.

Le serveur n’enregistre jamais un extrait qu’il n’a pas retrouvé dans la source.

### 6.3 Déplacement et suppression de documents

Ajouter à `WorkspaceStore` et brancher dans `src/web/management.py`, toujours sous la forme `if hasattr(self, 'workspace'):` comme le fait déjà le code pour `general` :

- `sync_document(document_id, dossier_id)` : pour les éléments de ce document dont l’état n’est pas `deleted`, mettre `present` si leur `dossier_id` est celui passé en argument, `moved` sinon. L’appeler à la fin de `_set_document_scope(document_id, destination, artifact)` avec `destination`. Cette fonction sert aussi à la restauration après un déplacement interrompu : l’état revient donc à `present` tout seul.
- `mark_deleted(document_ids)` : état `deleted` pour les éléments de ces documents. L’appeler dans `recover_delete` après `catalog.delete_documents(...)`.
- `delete_dossier(dossier_id)` : supprime toutes les lignes du dossier dans toutes les tables. L’appeler dans `recover_delete` quand `data['dossier']` n’est pas nul (suppression du dossier entier).

Les éléments `moved` ou `deleted` gardent leur texte, leur statut, leur annotation et leurs liens. Les trois fonctions sont idempotentes : `recover_delete` peut être rejoué au redémarrage.

Dans `DeleteDialog.tsx`, compléter le texte de confirmation de suppression d’un dossier : « Les notes, passages épinglés, protagonistes et événements de ce dossier seront aussi supprimés. »

### 6.4 Tests du lot 1 (`tests/test_workspace.py`)

Montage de `tests/test_web.py` (`setUp = test_web.WebTests.setUp`, import d’un texte par `/imports`, attente de la tâche).

1. Épingler un extrait exact sans positions → 201, positions calculées, `source_state='present'`.
2. Extrait absent de la source → 422 ; positions fournies ne correspondant pas → 422 ; document d’un autre dossier → 404.
3. Même extrait épinglé deux fois → 200 et un seul élément.
4. `PATCH` du statut et de l’annotation ; statut inconnu → 422.
5. Note liée à deux éléments ; suppression d’un élément → le lien disparaît, la note reste.
6. Note liée à un élément d’un autre dossier → 422.
7. Déplacement du document vers B → élément `moved` dans A, toujours lisible ; rien n’apparaît dans B.
8. Suppression du document → élément `deleted`, texte intact.
9. Suppression du dossier → `GET` renvoie 404 et la base ne contient plus aucune ligne de ce dossier.
10. Dossier archivé : `GET` autorisé, `POST` refusé.
11. Fermer puis rouvrir le service sur le même répertoire : les données sont toujours là. Base avec `user_version = 99` → `ValueError` à l’ouverture.
12. `__ocr_workspace__` → 404.

### 6.5 Frontend du lot 1

**Types** (`types.ts`) : `WorkspaceStatus = "to_check" | "confirmed" | "contradicted" | "dismissed"`, puis `WorkspaceItem`, `WorkspaceNote`, `WorkspaceEntity`, `WorkspaceRelation`, `WorkspaceEvent` et `Workspace`, champs identiques au JSON de l’API.

**Client** (`client.ts`) : `workspace(id)`, puis `createX`, `updateX`, `deleteX` pour chaque ressource, sur le modèle de `updateDossier`.

**Hook** `useWorkspace(dossier: string)` : charge `api.workspace(dossier)` au changement de dossier, expose `{ data, error, pin, updateItem, removeItem, saveNote, removeNote, ... , reload }`. Après chaque écriture réussie, mettre à jour l’état local avec la ressource renvoyée. Aucune relecture périodique. `pin` renvoie l’élément créé ou existant. Dossier vide ou `__ocr_workspace__` : ne rien charger.

**`PinButton`** : props `{ pinned: WorkspaceItem | undefined; onPin: () => void; onUnpin: () => void; disabled?: boolean }`. Bouton bascule « Épingler » / « Épinglé » avec `aria-pressed`, icône `Pin` de `lucide-react` (déjà installé).

**Points d’épinglage** :
- `App.tsx`, carte de résultat de recherche, à côté de « Voir dans le document » : `origin: "search"`, `question: submitted`, `text: hit.text`, `page: hit.page_start`, `document_name: hit.name`, `content_kind`, `has_original_pdf`. Pas de positions : le serveur les calcule.
- `DocumentAnalysisPanel.tsx`, chaque constat issu d’une pièce **du dossier** (pas d’un dépôt direct) : `origin: "analysis"`, avec `start`, `end`, `page`, `text` du constat et la question posée. Passer le hook par une prop facultative `workspace`.
- Un élément est « épinglé » si le dossier contient un élément de même `document_id` et de même `text`.

**Onglet** : dans `App.tsx`, ajouter la valeur `"workspace"` à l’état `tab` et un bouton « Carnet » entre « Rechercher » et « OCR ». Afficher `<WorkspacePanel>` quand `tab === "workspace"` et qu’un dossier est actif ; sinon le même message « Choisissez un dossier » que l’onglet Général. Instancier `useWorkspace(dossier)` une seule fois dans `App.tsx` et le passer aux composants.

**`WorkspacePanel`**, lot 1, deux rubriques :

- **Passages épinglés.** Une carte par élément : nom de la pièce et page, texte exact via `TranslatableExcerpt`, origine (« Recherche », « Analyse documentaire », « Chronologie ») et question d’origine, sélecteur de statut (« À vérifier », « Confirmé », « Contredit », « Écarté »), zone d’annotation enregistrée à la perte de focus, bouton « Voir dans le document », bouton « Retirer ». Filtre par statut et par pièce.
  - `source_state === "moved"` : bandeau « Pièce déplacée vers un autre dossier » ; `deleted` : « Pièce supprimée du dossier ». Dans les deux cas le bouton d’ouverture est désactivé et le texte reste affiché.
  - Ouverture : `onOpen({ dossier_id, document_id, name: document_name, page: page ?? 1, start, end, text, content_kind, has_original_pdf })`.
- **Notes.** Liste des notes et éditeur : titre, corps en `<textarea>` (texte brut, affiché avec `white-space: pre-wrap`, jamais interprété comme HTML), cases à cocher pour lier des passages épinglés. Enregistrement explicite par un bouton. Suppression avec confirmation (`window.confirm`).

Chaque carte de l’onglet porte l’étiquette « Écrit par l’enquêteur » ou, pour le texte d’un passage, « Extrait de la pièce ».

**Traductions** : chaque chaîne passée à `t("…")` doit avoir ses entrées `en`, `es`, `ar` dans `translations.json`. **Styles** : classes préfixées `workspace-`, propriétés logiques pour la lecture de droite à gauche.

## 7. Lot 2 — Protagonistes, variantes, relations, graphe

### 7.1 Routes

| Route | Corps |
|---|---|
| `POST /workspace/entities` | `kind`, `name`, `description`, `aliases` |
| `PATCH /workspace/entities/{entity_id}` | `name`, `description`, `aliases` (remplace la liste) |
| `DELETE /workspace/entities/{entity_id}` | supprime en cascade ses variantes, relations et liens |
| `POST /workspace/relations` | `source_entity`, `target_entity`, `label`, `status`, `comment`, `item_ids` |
| `PATCH /workspace/relations/{relation_id}` | `label`, `status`, `comment`, `item_ids` |
| `DELETE /workspace/relations/{relation_id}` | |

Règles : nom et variantes nettoyés par `strip()`, non vides ; une variante égale au nom est ignorée ; un doublon `(dossier, kind, name)` → HTTP 409 ; une relation d’une entité vers elle-même → HTTP 422. **Aucune fusion automatique** : deux protagonistes ne sont réunis que si l’enquêteur ajoute lui-même une variante.

### 7.2 Tests du lot 2

1. Création d’un protagoniste avec deux variantes ; doublon → 409.
2. `PATCH` des variantes remplace la liste.
3. Relation avec un passage à l’appui ; relation vers soi-même → 422 ; entité d’un autre dossier → 422.
4. Suppression d’une entité → ses relations disparaissent.

### 7.3 Frontend du lot 2

Rubrique **Protagonistes et relations** dans `WorkspacePanel` :

- Liste des entités groupées par type (« Personnes », « Lieux », « Organisations », « Autres »), avec formulaire de création et d’édition : nom, description, variantes saisies une par ligne.
- Formulaire de relation : source, cible, libellé libre, statut, annotation, passages à l’appui.
- **`RelationGraph`** : composant SVG sans bibliothèque. Props `{ entities, relations, selected, onSelect }`.
  - Nœuds placés sur un cercle, dans l’ordre de la liste : `angle = 2π · i / n`, rayon adapté à la largeur. Un seul nœud : au centre.
  - Arête : segment entre deux nœuds, libellé au milieu, flèche vers la cible (`marker-end`). Plusieurs relations entre les mêmes nœuds : libellés empilés sur des lignes distinctes.
  - Statut de la relation par le trait : `confirmed` plein, `to_check` tirets, `contradicted` rouge plein, `dismissed` gris clair pointillé. Ne pas s’appuyer sur la couleur seule : ajouter le statut dans le `<title>` de l’arête.
  - Type de nœud par la forme : cercle pour une personne, carré pour un lieu, losange pour une organisation, cercle pointillé pour « autre ».
  - Clic sur un nœud ou une arête : `onSelect`, ce qui ouvre son formulaire d’édition à côté. Nœuds et arêtes atteignables au clavier (`tabIndex={0}`, `role="button"`, touche Entrée).
  - Légende sous le graphe. Sous 2 entités, afficher un message d’aide à la place.
- Une liste textuelle des relations reste affichée sous le graphe : elle est la version accessible et la seule lisible au-delà d’une vingtaine de nœuds.

## 8. Lot 3 — Événements de l’enquêteur et frise

Prérequis : `ChronologyPanel.tsx` existe (plan chronologie). Sinon s’arrêter ici.

### 8.1 Routes

| Route | Corps |
|---|---|
| `POST /workspace/events` | `title`, `date_start`, `date_end`, `comment`, `status`, `entity_ids`, `item_ids` |
| `PATCH /workspace/events/{event_id}` | les mêmes champs, tous facultatifs |
| `DELETE /workspace/events/{event_id}` | |

Dates : mêmes règles que la chronologie. Format `^\d{4}(-\d{2}(-\d{2})?)?$`, date réelle, année de 1000 à 2100, `date_end >= date_start`, `date_end` interdit sans `date_start`. Valeur invalide → HTTP 422 (ici c’est l’enquêteur qui saisit : refuser plutôt que corriger en silence).

Épingler une mention : `POST /workspace/items` accepte en plus `mention_id` et `mention` (objet JSON de la mention, 10 000 caractères au plus une fois sérialisé), avec `origin: "chronology"`. La vérification de la section 6.2 s’applique à `text`, qui est la citation de la mention.

Tests : création et tri des événements, date invalide → 422, événement lié à un protagoniste et à un passage, épinglage d’une mention puis second épinglage → un seul élément.

### 8.2 Intégration à la frise

Ajouter à `ChronologyPanel` une prop facultative `workspace` (le hook) ; sans elle, le panneau se comporte exactement comme avant. `GeneralPanel` la reçoit d’`App.tsx` et la transmet.

- **Sur chaque mention** : `PinButton`, puis, une fois épinglée, le sélecteur de statut et le bouton « En faire un événement ». Ce bouton ouvre le formulaire d’événement prérempli : titre = `label`, dates = celles de la mention, passage à l’appui = l’élément épinglé. L’enquêteur corrige et enregistre. La mention d’origine reste affichée, inchangée, avec le renvoi « Reprise dans un événement ».
- **Événements dans la frise** : intercalés avec les mentions à leur date, avec un style nettement différent (fond plein, étiquette « Événement établi par l’enquêteur », statut visible). Les mentions gardent leur étiquette automatique. Une case « Afficher : mentions automatiques / événements de l’enquêteur » permet de n’en voir qu’un type.
- **Bouton « Ajouter un événement »** en tête de frise : formulaire vide (titre, dates, annotation, statut, protagonistes, passages épinglés).
- **Filtre par protagoniste** : le filtre « personne citée » propose d’abord les entités de type personne. Une mention correspond à un protagoniste si l’un de ses `persons` est égal, sans tenir compte de la casse ni des espaces en trop, à son nom ou à l’une de ses variantes. Un événement correspond s’il est lié à l’entité. Les noms écrits qui ne correspondent à aucun protagoniste restent proposés ensuite, sous l’intitulé « Noms non rattachés ».
- **Rattacher un nom** : sur chaque nom de personne affiché dans une mention et non rattaché, un petit bouton « Rattacher » ouvre un choix : ajouter ce nom comme variante d’un protagoniste existant, ou créer un protagoniste. C’est le seul moyen de regrouper des variantes.

## 9. Lot 4 — Export

`GET /api/dossiers/{dossier_id}/workspace/export` renvoie `text/markdown; charset=utf-8` avec `Content-Disposition: attachment; filename="carnet-<dossier_id>.md"`. Fonction pure `export_markdown(title, data) -> str`, testée sans HTTP.

Plan du document : titre du dossier et date d’export ; « Événements » par ordre chronologique ; « Protagonistes » avec variantes et description ; « Relations » ; « Notes » ; « Passages épinglés ». Chaque passage cité apparaît en bloc de citation suivi de `— <pièce>, p. <page>` et de son statut ; un passage `moved` ou `deleted` porte la mention correspondante. Les événements, relations et notes renvoient à leurs passages par un numéro `[n]` défini dans la dernière section. Échapper les caractères Markdown dans les champs saisis (`\`, `` ` ``, `*`, `_`, `#`, `[`, `]`, `<`, `>` en début de ligne pour `#` et `>`).

Bouton « Exporter le carnet » en tête de `WorkspacePanel` : simple lien `<a href download>` vers la route.

Tests : contenu attendu sur un petit jeu, échappement d’un titre contenant `# [x]`, passage supprimé signalé.

## 10. Lot 5 — Documentation

- `wiki/Architecture.md` : ligne dans le tableau des composants ; ligne `web_data/workspace.sqlite` dans « Autorités et persistance » (données de l’enquêteur, indépendantes des générations d’index, non régénérables : à sauvegarder) ; un contrat « Espace de travail » dans « Contrats à préserver » reprenant les trois principes de la section 1, la vérification à l’épinglage et les états `moved` et `deleted`.
- `README-web.md` : une section « Carnet de l’enquêteur » (usage, statuts, protagonistes, graphe, événements, export) et une phrase dans « Gestion des dossiers et des documents » sur l’effet d’un déplacement et d’une suppression. Dans « Reconstruction de l’index », préciser que le carnet n’est pas touché.
- `README.md` : une ligne dans le premier tableau et `workspace.sqlite` dans la liste des stockages.
- `HelpDialog.tsx` : une rubrique « Carnet ».

## 11. Vérification avant de rendre chaque lot

```bash
.venv/bin/python -B -m unittest discover -s tests -v
node frontend/scripts/check-i18n.cjs
cd frontend && pnpm build
```

Aucun test existant ne doit être modifié. Vérifier les liens des documents modifiés. Rapporter ce qui a été exécuté et ce qui ne l’a pas été. Ne pas faire de commit sans demande.
