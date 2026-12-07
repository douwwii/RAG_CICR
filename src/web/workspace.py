"""Espace de travail de l’enquêteur : notes, passages épinglés, protagonistes et relations.

Ces données sont écrites par un humain, dans `workspace.sqlite` (répertoire de travail web).
Elles ne sont jamais régénérées ni effacées par une réindexation : seuls le déplacement ou la
suppression d’un document changent l’état de la source d’un passage, jamais son texte.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Literal
from uuid import uuid4

from fastapi import HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from catalog import Catalog
from web.chronology import valid_date
from web.service import OCR_WORKSPACE

SCHEMA_VERSION = 3
STATUSES = ('to_check', 'confirmed', 'contradicted', 'dismissed')
Status = Literal['to_check', 'confirmed', 'contradicted', 'dismissed']
STATUS_LABELS = {'to_check': 'À vérifier', 'confirmed': 'Confirmé',
                 'contradicted': 'Contredit', 'dismissed': 'Écarté'}
STATE_LABELS = {'moved': 'Pièce déplacée vers un autre dossier', 'deleted': 'Pièce supprimée du dossier'}
ORIGIN_LABELS = {'search': 'Recherche', 'analysis': 'Analyse documentaire', 'chronology': 'Chronologie',
                 'reader': 'Lecture de la pièce', 'summary': 'Source de la synthèse', 'profile': 'Profil'}
Role = Literal['', 'victim', 'missing', 'witness', 'suspect', 'authority', 'other']
ROLE_LABELS = {'victim': 'victime', 'missing': 'personne disparue', 'witness': 'témoin',
               'suspect': 'mis en cause', 'authority': 'autorité', 'other': 'autre rôle'}
HISTORY_LABELS = {'search': 'Recherche', 'analysis': 'Analyse documentaire', 'general': 'Question générale'}
MISMATCH = 'L’extrait ne correspond pas à la source.'

# Version 2 : origines « reader » et « summary », journal des recherches.
ITEMS_TABLE = '''
CREATE TABLE {name} (
  item_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL,
  document_id TEXT NOT NULL, document_name TEXT NOT NULL,
  text TEXT NOT NULL,
  start INTEGER, "end" INTEGER,
  page INTEGER, content_kind TEXT,
  has_original_pdf INTEGER NOT NULL DEFAULT 0,
  origin TEXT NOT NULL CHECK (origin IN ('search','analysis','chronology','reader','summary','profile')),
  question TEXT,
  mention_id TEXT, mention TEXT,
  status TEXT NOT NULL DEFAULT 'to_check'
    CHECK (status IN ('to_check','confirmed','contradicted','dismissed')),
  comment TEXT NOT NULL DEFAULT '',
  source_state TEXT NOT NULL DEFAULT 'present'
    CHECK (source_state IN ('present','moved','deleted')),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL)'''
ITEMS_INDEX = "CREATE UNIQUE INDEX items_unique ON items (dossier_id, document_id, text, COALESCE(mention_id, ''))"
HISTORY_TABLE = '''
CREATE TABLE history (
  entry_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('search','analysis','general')),
  question TEXT NOT NULL,
  details TEXT NOT NULL DEFAULT '{}',
  result_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL)'''
HISTORY_INDEX = 'CREATE INDEX history_by_dossier ON history (dossier_id, created_at)'

# Version 3 : rôle et passages à l’appui d’un protagoniste, origine « profile », noms relevés ignorés.
ENTITY_ITEMS_TABLE = '''
CREATE TABLE entity_items (
  entity_id TEXT NOT NULL REFERENCES entities ON DELETE CASCADE,
  item_id TEXT NOT NULL REFERENCES items ON DELETE CASCADE,
  PRIMARY KEY (entity_id, item_id))'''
IGNORED_NAMES_TABLE = '''
CREATE TABLE ignored_names (
  dossier_id TEXT NOT NULL, name_id TEXT NOT NULL,
  kind TEXT NOT NULL, name TEXT NOT NULL, created_at TEXT NOT NULL,
  PRIMARY KEY (dossier_id, name_id))'''

SCHEMA = ITEMS_TABLE.format(name='items') + ';\n' + ITEMS_INDEX + ';\n' + '''
CREATE TABLE notes (
  note_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL,
  title TEXT NOT NULL, body TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE note_items (
  note_id TEXT NOT NULL REFERENCES notes ON DELETE CASCADE,
  item_id TEXT NOT NULL REFERENCES items ON DELETE CASCADE,
  PRIMARY KEY (note_id, item_id));

CREATE TABLE entities (
  entity_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL,
  kind TEXT NOT NULL CHECK (kind IN ('person','place','organization','other')),
  name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  role TEXT NOT NULL DEFAULT '',
  UNIQUE (dossier_id, kind, name));
CREATE TABLE aliases (
  entity_id TEXT NOT NULL REFERENCES entities ON DELETE CASCADE,
  alias TEXT NOT NULL, PRIMARY KEY (entity_id, alias));
CREATE TABLE relations (
  relation_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL,
  source_entity TEXT NOT NULL REFERENCES entities ON DELETE CASCADE,
  target_entity TEXT NOT NULL REFERENCES entities ON DELETE CASCADE,
  label TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'to_check'
    CHECK (status IN ('to_check','confirmed','contradicted','dismissed')),
  comment TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  CHECK (source_entity <> target_entity));
CREATE TABLE relation_items (
  relation_id TEXT NOT NULL REFERENCES relations ON DELETE CASCADE,
  item_id TEXT NOT NULL REFERENCES items ON DELETE CASCADE,
  PRIMARY KEY (relation_id, item_id));

CREATE TABLE events (
  event_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL,
  title TEXT NOT NULL,
  date_start TEXT, date_end TEXT,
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
''' + HISTORY_TABLE + ';\n' + HISTORY_INDEX + ';\n' + ENTITY_ITEMS_TABLE + ';\n' + IGNORED_NAMES_TABLE + ';\n'

# Migration 1 → 2 selon la procédure SQLite de modification de schéma : la table des passages
# est recréée (nouvelle contrainte CHECK), les liens vers elle sont vérifiés avant validation.
MIGRATION_V2 = (
    ITEMS_TABLE.format(name='items_v2'),
    'INSERT INTO items_v2 SELECT * FROM items',
    'DROP TABLE items',
    'ALTER TABLE items_v2 RENAME TO items',
    ITEMS_INDEX,
    HISTORY_TABLE,
    HISTORY_INDEX,
)
# Migration 2 → 3 : même procédure pour la table des passages (origine « profile »).
MIGRATION_V3 = (
    ITEMS_TABLE.format(name='items_v3'),
    'INSERT INTO items_v3 SELECT * FROM items',
    'DROP TABLE items',
    'ALTER TABLE items_v3 RENAME TO items',
    ITEMS_INDEX,
    "ALTER TABLE entities ADD COLUMN role TEXT NOT NULL DEFAULT ''",
    ENTITY_ITEMS_TABLE,
    IGNORED_NAMES_TABLE,
)
MIGRATIONS = {1: MIGRATION_V2, 2: MIGRATION_V3}

HISTORY_LIMIT = 200
KIND_LABELS = {'person': 'personne', 'place': 'lieu', 'organization': 'organisation', 'other': 'autre'}
DOSSIER_TABLES = ('items', 'notes', 'relations', 'events', 'entities', 'history', 'ignored_names')


class WorkspaceError(Exception):
    """Erreur de règle métier avec un code HTTP précis."""

    def __init__(self, status, detail):
        super().__init__(detail)
        self.status, self.detail = status, detail


def now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def unique(values):
    return list(dict.fromkeys(values))


def clean(value):
    value = value.strip()
    if not value:
        raise ValueError('Valeur vide.')
    return value


def check_event_dates(date_start, date_end):
    """Mêmes règles que la chronologie ; c’est l’enquêteur qui saisit : refuser plutôt que corriger."""
    if date_start is not None and not valid_date(date_start):
        raise WorkspaceError(422, 'Date de début invalide (AAAA, AAAA-MM ou AAAA-MM-JJ, années 1000 à 2100).')
    if date_end is not None:
        if date_start is None:
            raise WorkspaceError(422, 'Une date de fin exige une date de début.')
        if not valid_date(date_end):
            raise WorkspaceError(422, 'Date de fin invalide (AAAA, AAAA-MM ou AAAA-MM-JJ, années 1000 à 2100).')
        if date_end < date_start:
            raise WorkspaceError(422, 'La date de fin précède la date de début.')


class WorkspaceStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=20, isolation_level=None)
        try:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            empty = not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone()
            if version == 0 and empty:
                db.executescript('BEGIN;' + SCHEMA + f'PRAGMA user_version = {SCHEMA_VERSION};COMMIT;')
            else:
                while version in MIGRATIONS:
                    self._migrate(db, version)
                    version += 1
                if version != SCHEMA_VERSION:
                    raise ValueError('Version de l’espace de travail inconnue.')
        finally:
            db.close()

    @staticmethod
    def _migrate(db, version):
        """Passe une base à la version suivante en une transaction ; aucun texte ni lien n’est modifié."""
        db.execute('PRAGMA foreign_keys = OFF')
        db.execute('BEGIN IMMEDIATE')
        try:
            if db.execute('PRAGMA user_version').fetchone()[0] == version:
                for statement in MIGRATIONS[version]:
                    db.execute(statement)
                if db.execute('PRAGMA foreign_key_check').fetchall():
                    raise ValueError('Migration de l’espace de travail impossible : liens incohérents.')
                db.execute(f'PRAGMA user_version = {version + 1}')
            db.execute('COMMIT')
        except BaseException:
            db.execute('ROLLBACK')
            raise
        finally:
            db.execute('PRAGMA foreign_keys = ON')

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys = ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    # --- Lecture -----------------------------------------------------------------------

    @staticmethod
    def _item(row):
        item = {k: row[k] for k in ('item_id', 'dossier_id', 'document_id', 'document_name', 'text', 'start',
                                    'end', 'page', 'content_kind', 'origin', 'question', 'status', 'comment',
                                    'source_state', 'created_at', 'updated_at')}
        item['has_original_pdf'] = bool(row['has_original_pdf'])
        item['mention_id'] = row['mention_id']
        item['mention'] = json.loads(row['mention']) if row['mention'] else None
        return item

    @staticmethod
    def _history(row):
        return dict(entry_id=row['entry_id'], dossier_id=row['dossier_id'], kind=row['kind'], question=row['question'],
                    details=json.loads(row['details']), result_count=row['result_count'], created_at=row['created_at'])

    @staticmethod
    def _links(db, table, owner, target, order):
        """Identifiants liés, groupés par propriétaire, dans l’ordre de création de la cible."""
        links = {}
        for row in db.execute(f'SELECT {owner} AS o, {target} AS t FROM {table}'):
            links.setdefault(row['o'], []).append(row['t'])
        return {o: sorted(ids, key=lambda i: order.get(i, 0)) for o, ids in links.items()}

    def snapshot(self, dossier_id):
        with self.connection() as db:
            def rows(table, order='created_at, rowid'):
                return db.execute(f'SELECT * FROM {table} WHERE dossier_id = ? ORDER BY {order}', (dossier_id,)).fetchall()

            items = [self._item(r) for r in rows('items')]
            notes, entities, relations = rows('notes'), rows('entities'), rows('relations')
            events = rows('events', 'date_start IS NULL, date_start, created_at, rowid')
            item_order = {i['item_id']: n for n, i in enumerate(items)}
            entity_order = {e['entity_id']: n for n, e in enumerate(entities)}
            note_items = self._links(db, 'note_items', 'note_id', 'item_id', item_order)
            relation_items = self._links(db, 'relation_items', 'relation_id', 'item_id', item_order)
            event_items = self._links(db, 'event_items', 'event_id', 'item_id', item_order)
            event_entities = self._links(db, 'event_entities', 'event_id', 'entity_id', entity_order)
            entity_items = self._links(db, 'entity_items', 'entity_id', 'item_id', item_order)
            aliases = {}
            for row in db.execute('SELECT entity_id, alias FROM aliases ORDER BY rowid'):
                aliases.setdefault(row['entity_id'], []).append(row['alias'])
            return dict(
                items=items,
                notes=[dict(n, item_ids=note_items.get(n['note_id'], [])) for n in notes],
                entities=[dict(e, aliases=aliases.get(e['entity_id'], []),
                               item_ids=entity_items.get(e['entity_id'], [])) for e in entities],
                relations=[dict(r, item_ids=relation_items.get(r['relation_id'], [])) for r in relations],
                events=[dict(e, entity_ids=event_entities.get(e['event_id'], []), item_ids=event_items.get(e['event_id'], []))
                        for e in events],
                history=[self._history(h) for h in db.execute(
                    'SELECT * FROM history WHERE dossier_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?',
                    (dossier_id, HISTORY_LIMIT))],
                ignored_names=[dict(r) for r in rows('ignored_names')],
            )

    def _one(self, db, table, key, resource_id, dossier_id):
        row = db.execute(f'SELECT * FROM {table} WHERE {key} = ? AND dossier_id = ?', (resource_id, dossier_id)).fetchone()
        if row is None:
            raise WorkspaceError(404, 'Ressource introuvable dans ce dossier.')
        return row

    def _member(self, db, table, key, resource_id, dossier_id):
        row = self._one(db, table, key, resource_id, dossier_id)
        return self._with_links(db, table, row)

    def _with_links(self, db, table, row):
        if table == 'items':
            return self._item(row)
        if table == 'history':
            return self._history(row)
        result = dict(row)
        if table == 'notes':
            result['item_ids'] = self._linked(db, 'note_items', 'note_id', row['note_id'], 'item_id', 'items')
        elif table == 'entities':
            result['aliases'] = [r['alias'] for r in db.execute(
                'SELECT alias FROM aliases WHERE entity_id = ? ORDER BY rowid', (row['entity_id'],))]
            result['item_ids'] = self._linked(db, 'entity_items', 'entity_id', row['entity_id'], 'item_id', 'items')
        elif table == 'relations':
            result['item_ids'] = self._linked(db, 'relation_items', 'relation_id', row['relation_id'], 'item_id', 'items')
        elif table == 'events':
            result['entity_ids'] = self._linked(db, 'event_entities', 'event_id', row['event_id'], 'entity_id', 'entities')
            result['item_ids'] = self._linked(db, 'event_items', 'event_id', row['event_id'], 'item_id', 'items')
        return result

    @staticmethod
    def _linked(db, table, owner, owner_id, target, target_table):
        return [r[0] for r in db.execute(
            f'SELECT l.{target} FROM {table} l JOIN {target_table} t ON t.{target} = l.{target} '
            f'WHERE l.{owner} = ? ORDER BY t.rowid', (owner_id,))]

    @staticmethod
    def _require_owned(db, table, key, ids, dossier_id):
        """Tout lien vers une ressource d’un autre dossier (ou inconnue) est refusé."""
        ids = unique(ids)
        if ids:
            marks = ','.join('?' * len(ids))
            found = db.execute(f'SELECT COUNT(*) FROM {table} WHERE dossier_id = ? AND {key} IN ({marks})',
                               (dossier_id, *ids)).fetchone()[0]
            if found != len(ids):
                raise WorkspaceError(422, 'Un lien désigne une ressource absente de ce dossier.')
        return ids

    # --- Passages épinglés -------------------------------------------------------------

    def find_item(self, dossier_id, document_id, text, mention_id=None):
        with self.connection() as db:
            row = db.execute("SELECT * FROM items WHERE dossier_id = ? AND document_id = ? AND text = ? "
                             "AND COALESCE(mention_id, '') = ?", (dossier_id, document_id, text, mention_id or '')).fetchone()
            return self._item(row) if row else None

    def add_item(self, dossier_id, values):
        item_id, stamp = str(uuid4()), now()
        try:
            with self.connection() as db:
                db.execute(
                    'INSERT INTO items (item_id, dossier_id, document_id, document_name, text, start, "end", page, '
                    'content_kind, has_original_pdf, origin, question, mention_id, mention, created_at, updated_at) '
                    'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (item_id, dossier_id, values['document_id'], values['document_name'], values['text'],
                     values.get('start'), values.get('end'), values.get('page'), values.get('content_kind'),
                     int(bool(values.get('has_original_pdf'))), values['origin'], values.get('question'),
                     values.get('mention_id'),
                     None if values.get('mention') is None else json.dumps(values['mention'], ensure_ascii=False),
                     stamp, stamp))
                return self._one_item(db, item_id, dossier_id)
        except sqlite3.IntegrityError:
            existing = self.find_item(dossier_id, values['document_id'], values['text'], values.get('mention_id'))
            if existing:
                return existing
            raise

    def _one_item(self, db, item_id, dossier_id):
        return self._item(self._one(db, 'items', 'item_id', item_id, dossier_id))

    def update_item(self, dossier_id, item_id, changes):
        with self.connection() as db:
            self._one(db, 'items', 'item_id', item_id, dossier_id)
            self._update(db, 'items', 'item_id', item_id, changes)
            return self._one_item(db, item_id, dossier_id)

    @staticmethod
    def _update(db, table, key, resource_id, changes):
        if changes:
            columns = ', '.join(f'{name} = ?' for name in changes)
            db.execute(f'UPDATE {table} SET {columns}, updated_at = ? WHERE {key} = ?',
                       (*changes.values(), now(), resource_id))
        else:
            db.execute(f'UPDATE {table} SET updated_at = ? WHERE {key} = ?', (now(), resource_id))

    def delete(self, dossier_id, table, key, resource_id):
        with self.connection() as db:
            self._one(db, table, key, resource_id, dossier_id)
            db.execute(f'DELETE FROM {table} WHERE {key} = ?', (resource_id,))

    # --- Notes -------------------------------------------------------------------------

    def _set_links(self, db, table, owner, owner_id, target, target_ids):
        db.execute(f'DELETE FROM {table} WHERE {owner} = ?', (owner_id,))
        db.executemany(f'INSERT INTO {table} ({owner}, {target}) VALUES (?, ?)', [(owner_id, t) for t in target_ids])

    def create_note(self, dossier_id, title, body, item_ids):
        note_id, stamp = str(uuid4()), now()
        with self.connection() as db:
            item_ids = self._require_owned(db, 'items', 'item_id', item_ids, dossier_id)
            db.execute('INSERT INTO notes (note_id, dossier_id, title, body, created_at, updated_at) VALUES (?,?,?,?,?,?)',
                       (note_id, dossier_id, title, body, stamp, stamp))
            self._set_links(db, 'note_items', 'note_id', note_id, 'item_id', item_ids)
            return self._member(db, 'notes', 'note_id', note_id, dossier_id)

    def update_note(self, dossier_id, note_id, changes):
        with self.connection() as db:
            self._one(db, 'notes', 'note_id', note_id, dossier_id)
            item_ids = changes.pop('item_ids', None)
            if item_ids is not None:
                item_ids = self._require_owned(db, 'items', 'item_id', item_ids, dossier_id)
            self._update(db, 'notes', 'note_id', note_id, changes)
            if item_ids is not None:
                self._set_links(db, 'note_items', 'note_id', note_id, 'item_id', item_ids)
            return self._member(db, 'notes', 'note_id', note_id, dossier_id)

    # --- Protagonistes -----------------------------------------------------------------

    @staticmethod
    def _clean_aliases(name, aliases):
        return [a for a in unique(aliases) if a != name]

    def create_entity(self, dossier_id, kind, name, description, aliases, role='', item_ids=()):
        entity_id, stamp = str(uuid4()), now()
        try:
            with self.connection() as db:
                item_ids = self._require_owned(db, 'items', 'item_id', item_ids, dossier_id)
                db.execute('INSERT INTO entities (entity_id, dossier_id, kind, name, description, role, created_at, '
                           'updated_at) VALUES (?,?,?,?,?,?,?,?)',
                           (entity_id, dossier_id, kind, name, description, role, stamp, stamp))
                db.executemany('INSERT INTO aliases (entity_id, alias) VALUES (?, ?)',
                               [(entity_id, a) for a in self._clean_aliases(name, aliases)])
                self._set_links(db, 'entity_items', 'entity_id', entity_id, 'item_id', item_ids)
                return self._member(db, 'entities', 'entity_id', entity_id, dossier_id)
        except sqlite3.IntegrityError:
            raise WorkspaceError(409, 'Un protagoniste de ce type porte déjà ce nom.') from None

    def update_entity(self, dossier_id, entity_id, changes):
        try:
            with self.connection() as db:
                row = self._one(db, 'entities', 'entity_id', entity_id, dossier_id)
                aliases, item_ids = changes.pop('aliases', None), changes.pop('item_ids', None)
                if item_ids is not None:
                    item_ids = self._require_owned(db, 'items', 'item_id', item_ids, dossier_id)
                    self._set_links(db, 'entity_items', 'entity_id', entity_id, 'item_id', item_ids)
                self._update(db, 'entities', 'entity_id', entity_id, changes)
                name = changes.get('name', row['name'])
                if aliases is None and 'name' in changes:
                    aliases = [r['alias'] for r in db.execute('SELECT alias FROM aliases WHERE entity_id = ? ORDER BY rowid',
                                                              (entity_id,))]
                if aliases is not None:
                    self._set_links(db, 'aliases', 'entity_id', entity_id, 'alias', self._clean_aliases(name, aliases))
                return self._member(db, 'entities', 'entity_id', entity_id, dossier_id)
        except sqlite3.IntegrityError:
            raise WorkspaceError(409, 'Un protagoniste de ce type porte déjà ce nom.') from None

    def entity(self, dossier_id, entity_id):
        with self.connection() as db:
            return self._member(db, 'entities', 'entity_id', entity_id, dossier_id)

    def merge_entity(self, dossier_id, entity_id, source_id):
        """Réunit `source_id` dans `entity_id`, à la demande de l’enquêteur ; rien n’est perdu.

        Le nom et les variantes de la source deviennent des variantes ; relations, événements et
        passages sont repointés. Une relation qui relierait le protagoniste à lui-même disparaît.
        """
        if entity_id == source_id:
            raise WorkspaceError(422, 'Un protagoniste ne peut pas être fusionné avec lui-même.')
        with self.connection() as db:
            target = self._one(db, 'entities', 'entity_id', entity_id, dossier_id)
            source = self._one(db, 'entities', 'entity_id', source_id, dossier_id)

            def aliases(owner):
                return [r['alias'] for r in db.execute(
                    'SELECT alias FROM aliases WHERE entity_id = ? ORDER BY rowid', (owner,))]

            merged = self._clean_aliases(target['name'], aliases(entity_id) + [source['name']] + aliases(source_id))
            self._set_links(db, 'aliases', 'entity_id', entity_id, 'alias', merged)
            db.execute('DELETE FROM relations WHERE (source_entity = ? AND target_entity = ?) '
                       'OR (source_entity = ? AND target_entity = ?)', (entity_id, source_id, source_id, entity_id))
            for column in ('source_entity', 'target_entity'):
                db.execute(f'UPDATE relations SET {column} = ? WHERE {column} = ?', (entity_id, source_id))
            for table in ('event_entities', 'entity_items'):
                db.execute(f'UPDATE OR IGNORE {table} SET entity_id = ? WHERE entity_id = ?', (entity_id, source_id))
            description = '\n\n'.join(text for text in (target['description'], source['description']) if text)
            self._update(db, 'entities', 'entity_id', entity_id,
                         dict(description=description, role=target['role'] or source['role']))
            db.execute('DELETE FROM entities WHERE entity_id = ?', (source_id,))
            return self._member(db, 'entities', 'entity_id', entity_id, dossier_id)

    def entity_forms(self, dossier_id):
        """Écritures validées par l’enquêteur : (identifiant, type, [nom, variantes…]) par protagoniste."""
        with self.connection() as db:
            forms = {}
            for row in db.execute('SELECT entity_id, kind, name FROM entities WHERE dossier_id = ? '
                                  'ORDER BY created_at, rowid', (dossier_id,)):
                forms[row['entity_id']] = (row['entity_id'], row['kind'], [row['name']])
            for row in db.execute('SELECT a.entity_id, a.alias FROM aliases a JOIN entities e USING (entity_id) '
                                  'WHERE e.dossier_id = ? ORDER BY a.rowid', (dossier_id,)):
                forms[row['entity_id']][2].append(row['alias'])
            return list(forms.values())

    # --- Noms relevés ignorés ----------------------------------------------------------

    def ignore_name(self, dossier_id, name_id, kind, name):
        with self.connection() as db:
            db.execute('INSERT OR IGNORE INTO ignored_names (dossier_id, name_id, kind, name, created_at) '
                       'VALUES (?,?,?,?,?)', (dossier_id, name_id, kind, name, now()))
            return dict(db.execute('SELECT * FROM ignored_names WHERE dossier_id = ? AND name_id = ?',
                                   (dossier_id, name_id)).fetchone())

    def restore_name(self, dossier_id, name_id):
        with self.connection() as db:
            db.execute('DELETE FROM ignored_names WHERE dossier_id = ? AND name_id = ?', (dossier_id, name_id))

    def ignored_name_ids(self, dossier_id):
        with self.connection() as db:
            return {r['name_id'] for r in db.execute(
                'SELECT name_id FROM ignored_names WHERE dossier_id = ?', (dossier_id,))}

    # --- Relations ---------------------------------------------------------------------

    def create_relation(self, dossier_id, values):
        if values['source_entity'] == values['target_entity']:
            raise WorkspaceError(422, 'Une relation relie deux protagonistes distincts.')
        relation_id, stamp = str(uuid4()), now()
        with self.connection() as db:
            self._require_owned(db, 'entities', 'entity_id', [values['source_entity'], values['target_entity']], dossier_id)
            item_ids = self._require_owned(db, 'items', 'item_id', values['item_ids'], dossier_id)
            db.execute('INSERT INTO relations (relation_id, dossier_id, source_entity, target_entity, label, status, comment, '
                       'created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)',
                       (relation_id, dossier_id, values['source_entity'], values['target_entity'], values['label'],
                        values['status'], values['comment'], stamp, stamp))
            self._set_links(db, 'relation_items', 'relation_id', relation_id, 'item_id', item_ids)
            return self._member(db, 'relations', 'relation_id', relation_id, dossier_id)

    def update_relation(self, dossier_id, relation_id, changes):
        with self.connection() as db:
            self._one(db, 'relations', 'relation_id', relation_id, dossier_id)
            item_ids = changes.pop('item_ids', None)
            if item_ids is not None:
                item_ids = self._require_owned(db, 'items', 'item_id', item_ids, dossier_id)
            self._update(db, 'relations', 'relation_id', relation_id, changes)
            if item_ids is not None:
                self._set_links(db, 'relation_items', 'relation_id', relation_id, 'item_id', item_ids)
            return self._member(db, 'relations', 'relation_id', relation_id, dossier_id)

    # --- Événements de l’enquêteur ----------------------------------------------------

    def create_event(self, dossier_id, values):
        event_id, stamp = str(uuid4()), now()
        with self.connection() as db:
            entity_ids = self._require_owned(db, 'entities', 'entity_id', values['entity_ids'], dossier_id)
            item_ids = self._require_owned(db, 'items', 'item_id', values['item_ids'], dossier_id)
            db.execute('INSERT INTO events (event_id, dossier_id, title, date_start, date_end, comment, status, '
                       'created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)',
                       (event_id, dossier_id, values['title'], values['date_start'], values['date_end'],
                        values['comment'], values['status'], stamp, stamp))
            self._set_links(db, 'event_entities', 'event_id', event_id, 'entity_id', entity_ids)
            self._set_links(db, 'event_items', 'event_id', event_id, 'item_id', item_ids)
            return self._member(db, 'events', 'event_id', event_id, dossier_id)

    def update_event(self, dossier_id, event_id, changes):
        """`changes` peut effacer une date (valeur nulle) ; les dates fusionnées sont revalidées."""
        with self.connection() as db:
            row = self._one(db, 'events', 'event_id', event_id, dossier_id)
            entity_ids, item_ids = changes.pop('entity_ids', None), changes.pop('item_ids', None)
            check_event_dates(changes.get('date_start', row['date_start']), changes.get('date_end', row['date_end']))
            if entity_ids is not None:
                entity_ids = self._require_owned(db, 'entities', 'entity_id', entity_ids, dossier_id)
            if item_ids is not None:
                item_ids = self._require_owned(db, 'items', 'item_id', item_ids, dossier_id)
            self._update(db, 'events', 'event_id', event_id, changes)
            if entity_ids is not None:
                self._set_links(db, 'event_entities', 'event_id', event_id, 'entity_id', entity_ids)
            if item_ids is not None:
                self._set_links(db, 'event_items', 'event_id', event_id, 'item_id', item_ids)
            return self._member(db, 'events', 'event_id', event_id, dossier_id)

    # --- Journal des recherches --------------------------------------------------------

    def add_history(self, dossier_id, kind, question, details, result_count):
        entry_id = str(uuid4())
        with self.connection() as db:
            db.execute('INSERT INTO history (entry_id, dossier_id, kind, question, details, result_count, created_at) '
                       'VALUES (?,?,?,?,?,?,?)', (entry_id, dossier_id, kind, question,
                                                  json.dumps(details, ensure_ascii=False), result_count, now()))
            return self._member(db, 'history', 'entry_id', entry_id, dossier_id)

    def clear_history(self, dossier_id):
        with self.connection() as db:
            db.execute('DELETE FROM history WHERE dossier_id = ?', (dossier_id,))

    # --- Cycle de vie des documents ----------------------------------------------------

    def sync_document(self, document_id, dossier_id):
        """Un document déplacé rend ses éléments `moved` ailleurs que dans `dossier_id`, `present` ici."""
        with self.connection() as db:
            db.execute("UPDATE items SET source_state = CASE WHEN dossier_id = ? THEN 'present' ELSE 'moved' END "
                       "WHERE document_id = ? AND source_state <> 'deleted'", (dossier_id, document_id))

    def mark_deleted(self, document_ids):
        with self.connection() as db:
            db.executemany("UPDATE items SET source_state = 'deleted' WHERE document_id = ?",
                           [(d,) for d in document_ids])

    def delete_dossier(self, dossier_id):
        with self.connection() as db:
            for table in DOSSIER_TABLES:
                db.execute(f'DELETE FROM {table} WHERE dossier_id = ?', (dossier_id,))


# --- Export Markdown -----------------------------------------------------------------------

def kind_and_role(entity):
    role = ROLE_LABELS.get(entity.get('role'))
    return KIND_LABELS[entity['kind']] + (f', {role}' if role else '')


def escape(value):
    """Neutralise le Markdown d’un champ saisi : `#` et `>` ne comptent qu’en début de ligne."""
    value = re.sub(r'([\\`*_\[\]<])', r'\\\1', value)
    return '\n'.join(re.sub(r'^(\s*)([#>])', r'\1\\\2', line) for line in value.split('\n'))


def export_markdown(title, data, exported_at=None):
    exported_at = exported_at or datetime.now(timezone.utc).date().isoformat()
    numbers = {item['item_id']: n for n, item in enumerate(data['items'], 1)}
    entities = {e['entity_id']: e for e in data['entities']}

    def refs(item_ids):
        return ' '.join(f'[{numbers[i]}]' for i in item_ids if i in numbers)

    def quote(text):
        return '\n'.join('> ' + line if line else '>' for line in escape(text).split('\n'))

    out = [f'# Carnet — {escape(title)}', '', f'Exporté le {exported_at}.']

    def section(heading, blocks, separator='\n\n'):
        if blocks:
            out.extend(['', f'## {heading}', '', separator.join(blocks)])

    def line(parts):
        return ' · '.join(p for p in parts if p)

    def dates(event):
        start, end = event['date_start'], event['date_end']
        return f'{start} → {end}' if start and end else (start or 'Date inconnue')

    section('Événements', [
        f"### {escape(e['title'])}\n\n" + line([dates(e), 'Statut : ' + STATUS_LABELS[e['status']],
            'Protagonistes : ' + ', '.join(escape(entities[i]['name']) for i in e['entity_ids'] if i in entities)
            if e['entity_ids'] else '', 'Passages : ' + refs(e['item_ids']) if e['item_ids'] else ''])
        + (f"\n\n{escape(e['comment'])}" if e['comment'] else '') for e in data['events']])
    section('Protagonistes', [
        f"- **{escape(e['name'])}** ({kind_and_role(e)})"
        + (f" — variantes : {', '.join(escape(a) for a in e['aliases'])}" if e['aliases'] else '')
        + (f" — {escape(e['description'])}" if e['description'] else '')
        + (f" {refs(e['item_ids'])}" if e.get('item_ids') else '') for e in data['entities']], '\n')
    section('Relations', [
        f"- {escape(entities[r['source_entity']]['name'])} → {escape(r['label'])} → "
        f"{escape(entities[r['target_entity']]['name'])} ({STATUS_LABELS[r['status']]})"
        + (f" {refs(r['item_ids'])}" if r['item_ids'] else '')
        + (f" — {escape(r['comment'])}" if r['comment'] else '') for r in data['relations']], '\n')
    section('Notes', [
        f"### {escape(n['title'])}\n\n" + (escape(n['body']) + '\n\n' if n['body'] else '')
        + (f"Passages : {refs(n['item_ids'])}" if n['item_ids'] else '') for n in data['notes']])
    section('Passages épinglés', [
        f'**[{numbers[i["item_id"]]}]**\n\n{quote(i["text"])}\n\n'
        + line(['— ' + escape(i['document_name']) + (f', p. {i["page"]}' if i['page'] else ''),
                'Statut : ' + STATUS_LABELS[i['status']], STATE_LABELS.get(i['source_state'], '')])
        + (f"\n\nAnnotation : {escape(i['comment'])}" if i['comment'] else '') for i in data['items']])
    return '\n'.join(out).rstrip() + '\n'


# --- Rapport imprimable --------------------------------------------------------------------

REPORT_STYLE = """
@page { size: A4; margin: 18mm 16mm; }
* { box-sizing: border-box; }
body { margin: 0 auto; max-width: 820px; padding: 32px 28px 64px; color: #1d2733;
  font: 11.5pt/1.55 Georgia, "Times New Roman", serif; background: #fff; }
header { border-bottom: 2px solid #1d3a55; padding-bottom: 14px; margin-bottom: 22px; }
.eyebrow { font: 600 8.5pt/1.2 system-ui, sans-serif; letter-spacing: .12em; text-transform: uppercase; color: #5b6b78; }
h1 { font-size: 22pt; margin: 6px 0 4px; color: #13283b; }
h2 { font: 700 13pt/1.3 system-ui, sans-serif; color: #13283b; margin: 30px 0 10px;
  border-bottom: 1px solid #d5dde3; padding-bottom: 5px; break-after: avoid; }
h3 { font-size: 12pt; margin: 16px 0 4px; break-after: avoid; }
.meta, .notice { font: 9.5pt/1.45 system-ui, sans-serif; color: #4b5a66; }
.notice { margin-top: 8px; }
.toolbar { margin: 0 0 18px; }
.toolbar button { font: 600 10.5pt system-ui, sans-serif; padding: 8px 14px; border-radius: 6px;
  border: 1px solid #1d3a55; background: #1d3a55; color: #fff; cursor: pointer; }
blockquote { margin: 6px 0; padding: 6px 12px; border-inline-start: 3px solid #9aa9b5; background: #f5f7f9;
  white-space: pre-wrap; }
.card { break-inside: avoid; margin: 0 0 14px; }
.ref { font: 700 9.5pt system-ui, sans-serif; color: #1d3a55; }
.tag { display: inline-block; font: 600 8.5pt/1.4 system-ui, sans-serif; padding: 1px 7px; border-radius: 10px;
  border: 1px solid #b7c3cc; color: #33414d; }
.tag.confirmed { border-color: #2f7d4f; color: #23633d; }
.tag.contradicted { border-color: #b23b32; color: #9a2f27; }
.tag.dismissed { color: #6f7b85; }
.warning { color: #9a2f27; font: 600 9.5pt system-ui, sans-serif; }
.pre { white-space: pre-wrap; }
ul { padding-inline-start: 20px; }
table { width: 100%; border-collapse: collapse; font: 9.5pt/1.4 system-ui, sans-serif; }
th, td { text-align: start; vertical-align: top; padding: 5px 6px; border-bottom: 1px solid #e1e7ec; }
th { color: #4b5a66; font-weight: 600; }
footer { margin-top: 36px; font: 8.5pt system-ui, sans-serif; color: #6b7883; }
@media print { body { padding: 0; max-width: none; } .toolbar { display: none; } a { color: inherit; } }
"""


def export_html(title, data, exported_at=None, language='fr'):
    """Rapport HTML autonome et imprimable ; chaque champ saisi ou cité est échappé."""
    from html import escape as h

    exported_at = exported_at or datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    numbers = {item['item_id']: n for n, item in enumerate(data['items'], 1)}
    entities = {e['entity_id']: e for e in data['entities']}

    def refs(item_ids):
        return ' '.join(f'<a class="ref" href="#passage-{numbers[i]}">[{numbers[i]}]</a>'
                        for i in item_ids if i in numbers)

    def status(value):
        return f'<span class="tag {h(value)}">{h(STATUS_LABELS[value])}</span>'

    def text(value):
        return f'<p class="pre">{h(value)}</p>' if value else ''

    def dates(event):
        start, end = event['date_start'], event['date_end']
        return h(f'{start} → {end}' if start and end else (start or 'Date inconnue'))

    def names(ids):
        return ', '.join(h(entities[i]['name']) for i in ids if i in entities)

    out = ['<!DOCTYPE html>', f'<html lang="{h(language)}">', '<head>', '<meta charset="utf-8">',
           f'<title>Carnet — {h(title)}</title>', f'<style>{REPORT_STYLE}</style>', '</head>', '<body>',
           '<div class="toolbar"><button type="button" onclick="window.print()">Imprimer ou enregistrer en PDF</button></div>',
           '<header>', '<div class="eyebrow">Carnet de l’enquêteur</div>', f'<h1>{h(title)}</h1>',
           f'<div class="meta">Rapport du {h(exported_at)}</div>',
           '<p class="notice">Rapport généré par Sillage — les extraits cités sont des copies exactes des pièces ; '
           'les statuts et annotations sont ceux de l’enquêteur.</p>', '</header>']

    def section(heading, blocks):
        if blocks:
            out.extend([f'<section><h2>{heading}</h2>', *blocks, '</section>'])

    section('Événements', [
        '<div class="card">'
        f'<h3>{h(e["title"])}</h3>'
        f'<div class="meta">{dates(e)} · {status(e["status"])}'
        + (f' · Protagonistes : {names(e["entity_ids"])}' if e['entity_ids'] else '')
        + (f' · Passages : {refs(e["item_ids"])}' if e['item_ids'] else '') + '</div>'
        + text(e['comment']) + '</div>' for e in data['events']])
    section('Protagonistes', ['<ul>' + ''.join(
        f'<li><strong>{h(e["name"])}</strong> ({h(kind_and_role(e))})'
        + (f' — variantes : {", ".join(h(a) for a in e["aliases"])}' if e['aliases'] else '')
        + (f' — <span class="pre">{h(e["description"])}</span>' if e['description'] else '')
        + (f' {refs(e["item_ids"])}' if e.get('item_ids') else '') + '</li>'
        for e in data['entities']) + '</ul>'] if data['entities'] else [])
    section('Relations', ['<ul>' + ''.join(
        f'<li>{h(entities[r["source_entity"]]["name"])} → <em>{h(r["label"])}</em> → '
        f'{h(entities[r["target_entity"]]["name"])} {status(r["status"])}'
        + (f' {refs(r["item_ids"])}' if r['item_ids'] else '')
        + (f' — <span class="pre">{h(r["comment"])}</span>' if r['comment'] else '') + '</li>'
        for r in data['relations'] if r['source_entity'] in entities and r['target_entity'] in entities) + '</ul>']
        if data['relations'] else [])
    section('Notes', [
        f'<div class="card"><h3>{h(n["title"])}</h3>' + text(n['body'])
        + (f'<div class="meta">Passages : {refs(n["item_ids"])}</div>' if n['item_ids'] else '') + '</div>'
        for n in data['notes']])
    section('Passages épinglés', [
        f'<div class="card" id="passage-{numbers[i["item_id"]]}">'
        f'<span class="ref">[{numbers[i["item_id"]]}]</span>'
        f'<blockquote>{h(i["text"])}</blockquote>'
        f'<div class="meta">— {h(i["document_name"])}' + (f', p. {h(str(i["page"]))}' if i['page'] else '')
        + f' · {status(i["status"])} · {h(ORIGIN_LABELS.get(i.get("origin"), ""))}'
        + (f' · Question : {h(i["question"])}' if i.get('question') else '') + '</div>'
        + (f'<div class="warning">{h(STATE_LABELS[i["source_state"]])}</div>' if i['source_state'] in STATE_LABELS else '')
        + (f'<p><strong>Annotation :</strong> <span class="pre">{h(i["comment"])}</span></p>' if i['comment'] else '')
        + '</div>' for i in data['items']])
    history = data.get('history') or []
    if history:
        rows = ''.join(
            f'<tr><td>{h(entry["created_at"][:16].replace("T", " "))}</td>'
            f'<td>{h(HISTORY_LABELS.get(entry["kind"], entry["kind"]))}</td>'
            f'<td class="pre">{h(entry["question"])}</td><td>{entry["result_count"]}</td></tr>' for entry in history)
        section('Journal des recherches', [
            '<table><thead><tr><th>Date (UTC)</th><th>Type</th><th>Question</th><th>Résultats</th></tr></thead>'
            f'<tbody>{rows}</tbody></table>'])
    if not any(data.get(k) for k in ('events', 'entities', 'relations', 'notes', 'items')) and not history:
        out.append('<p class="meta">Le carnet de ce dossier est vide.</p>')
    out.extend(['<footer>Sillage — rapport local, sans transmission à un service extérieur.</footer>',
                '</body>', '</html>'])
    return '\n'.join(out) + '\n'


# --- Corps de requête ----------------------------------------------------------------------

class ItemCreate(BaseModel):
    document_id: str = Field(min_length=1, max_length=200)
    document_name: str = Field(min_length=1, max_length=500)
    text: str = Field(min_length=1, max_length=20_000)
    origin: Literal['search', 'analysis', 'chronology', 'reader', 'summary', 'profile']
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)
    page: int | None = Field(default=None, ge=1, le=100_000)
    content_kind: Literal['image_description'] | None = None
    has_original_pdf: bool = False
    question: str | None = Field(default=None, max_length=2000)
    mention_id: str | None = Field(default=None, min_length=1, max_length=200)
    mention: dict | None = None

    @model_validator(mode='after')
    def positions_together(self):
        if (self.start is None) != (self.end is None) or (self.start is not None and self.end <= self.start):
            raise ValueError('Positions invalides.')
        if (self.mention_id is not None or self.mention is not None) and self.origin != 'chronology':
            raise ValueError('Seule une mention de la chronologie porte une mention.')
        return self

    @field_validator('mention')
    @classmethod
    def mention_size(cls, value):
        if value is not None and len(json.dumps(value, ensure_ascii=False)) > 10_000:
            raise ValueError('Mention trop volumineuse.')
        return value

    @field_validator('text')
    @classmethod
    def text_not_blank(cls, value):
        if not value.strip():
            raise ValueError('Extrait vide.')
        return value


class ItemUpdate(BaseModel):
    status: Status | None = None
    comment: str | None = Field(default=None, max_length=5000)


class NoteCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default='', max_length=50_000)
    item_ids: list[str] = Field(default_factory=list, max_length=200)

    @field_validator('title')
    @classmethod
    def title_not_blank(cls, value):
        return clean(value)


class NoteUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    body: str | None = Field(default=None, max_length=50_000)
    item_ids: list[str] | None = Field(default=None, max_length=200)

    @field_validator('title')
    @classmethod
    def title_not_blank(cls, value):
        return value if value is None else clean(value)


def clean_aliases(values):
    return None if values is None else unique(clean(v) for v in values)


class EntityCreate(BaseModel):
    kind: Literal['person', 'place', 'organization', 'other']
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default='', max_length=5000)
    aliases: list[str] = Field(default_factory=list, max_length=200)
    role: Role = ''
    item_ids: list[str] = Field(default_factory=list, max_length=500)

    @field_validator('name')
    @classmethod
    def name_clean(cls, value):
        return clean(value)

    @field_validator('aliases')
    @classmethod
    def aliases_clean(cls, values):
        if any(len(v) > 120 for v in values):
            raise ValueError('Variante trop longue.')
        return clean_aliases(values)


class EntityUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    aliases: list[str] | None = Field(default=None, max_length=200)
    role: Role | None = None
    item_ids: list[str] | None = Field(default=None, max_length=500)

    @field_validator('name')
    @classmethod
    def name_clean(cls, value):
        return value if value is None else clean(value)

    @field_validator('aliases')
    @classmethod
    def aliases_clean(cls, values):
        if values is not None and any(len(v) > 120 for v in values):
            raise ValueError('Variante trop longue.')
        return clean_aliases(values)


class EntityMerge(BaseModel):
    source_id: str = Field(min_length=1, max_length=100)


class IgnoredName(BaseModel):
    name_id: str = Field(min_length=1, max_length=64)
    kind: Literal['person', 'place', 'organization']
    name: str = Field(min_length=1, max_length=200)


class RelationCreate(BaseModel):
    source_entity: str = Field(min_length=1, max_length=100)
    target_entity: str = Field(min_length=1, max_length=100)
    label: str = Field(min_length=1, max_length=120)
    status: Status = 'to_check'
    comment: str = Field(default='', max_length=5000)
    item_ids: list[str] = Field(default_factory=list, max_length=200)

    @field_validator('label')
    @classmethod
    def label_clean(cls, value):
        return clean(value)


class RelationUpdate(BaseModel):
    label: str | None = Field(default=None, min_length=1, max_length=120)
    status: Status | None = None
    comment: str | None = Field(default=None, max_length=5000)
    item_ids: list[str] | None = Field(default=None, max_length=200)

    @field_validator('label')
    @classmethod
    def label_clean(cls, value):
        return value if value is None else clean(value)


class EventCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    date_start: str | None = Field(default=None, max_length=10)
    date_end: str | None = Field(default=None, max_length=10)
    comment: str = Field(default='', max_length=5000)
    status: Status = 'to_check'
    entity_ids: list[str] = Field(default_factory=list, max_length=200)
    item_ids: list[str] = Field(default_factory=list, max_length=200)

    @field_validator('title')
    @classmethod
    def title_clean(cls, value):
        return clean(value)


class EventUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    date_start: str | None = Field(default=None, max_length=10)
    date_end: str | None = Field(default=None, max_length=10)
    comment: str | None = Field(default=None, max_length=5000)
    status: Status | None = None
    entity_ids: list[str] | None = Field(default=None, max_length=200)
    item_ids: list[str] | None = Field(default=None, max_length=200)

    @field_validator('title')
    @classmethod
    def title_clean(cls, value):
        return value if value is None else clean(value)

    def changes(self):
        """Comme `patch`, mais une date explicitement nulle efface la date."""
        sent = self.model_dump(exclude_unset=True)
        return {k: v for k, v in sent.items() if v is not None or k in ('date_start', 'date_end')}


class HistoryCreate(BaseModel):
    kind: Literal['search', 'analysis', 'general']
    question: str = Field(min_length=1, max_length=2000)
    details: dict = Field(default_factory=dict)
    result_count: int = Field(default=0, ge=0, le=1000)

    @field_validator('question')
    @classmethod
    def question_clean(cls, value):
        return clean(value)

    @field_validator('details')
    @classmethod
    def details_size(cls, value):
        if len(json.dumps(value, ensure_ascii=False)) > 200_000:
            raise ValueError('Détails du journal trop volumineux.')
        return value


def patch(body):
    """Champs réellement transmis ; une valeur nulle explicite équivaut à « inchangé »."""
    return {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}


# --- Routes --------------------------------------------------------------------------------

def tolerant_matches(reference, text):
    """Occurrences de `text` dans `reference` en ignorant les blancs entre les mots.

    Sert aux sélections faites dans la couche texte d’un PDF, dont les espaces et retours à la
    ligne diffèrent souvent du texte extrait. Seuls les caractères non blancs doivent se suivre.
    """
    words = text.split()
    if not words:
        return []
    pattern = re.compile(r'\s*'.join(re.escape(word) for word in words))
    return [(m.start(), m.end()) for m in pattern.finditer(reference)]


def resolve_excerpt(reference, text):
    """Texte exact de la source et ses positions (nulles si l’extrait apparaît plusieurs fois)."""
    count = reference.count(text)
    if count == 1:
        start = reference.index(text)
        return text, start, start + len(text)
    if count > 1:
        return text, None, None
    matches = tolerant_matches(reference, text)
    if not matches:
        raise WorkspaceError(422, MISMATCH)
    start, end = matches[0]
    exact = reference[start:end]
    return (exact, start, end) if len(matches) == 1 else (exact, None, None)


def locate_excerpt(service, dossier_id, body):
    """Retrouve l’extrait dans la source et renvoie (texte exact de la source, début, fin).

    Le serveur n’enregistre jamais un texte qu’il n’a pas retrouvé : en cas de correspondance
    aux blancs près, c’est le sous-texte exact de la source qui est conservé.
    """
    with Catalog(service.catalog_path, read_only=True) as catalog:
        document = catalog.get_document(dossier_id, body.document_id)
    if document is None:
        raise WorkspaceError(404, 'Document absent de ce dossier.')
    try:
        artifact = service.artifact(dossier_id, body.document_id)
    except (ValueError, OSError):
        artifact = None
    if artifact is None:
        try:
            reference = service.source(dossier_id, body.document_id).get('text') or ''
        except (ValueError, OSError):
            reference = ''
        return resolve_excerpt(reference, body.text)[0], None, None
    reference = (artifact.get('image_descriptions') or '') if body.content_kind == 'image_description' \
        else artifact.get('text') or ''
    if body.start is not None:
        if reference[body.start:body.end] != body.text:
            raise WorkspaceError(422, MISMATCH)
        return body.text, body.start, body.end
    return resolve_excerpt(reference, body.text)


def register_routes(app):
    @app.exception_handler(WorkspaceError)
    async def workspace_error(request, exc):
        return JSONResponse(status_code=exc.status, content={'detail': exc.detail})

    base = '/api/dossiers/{dossier_id}/workspace'

    def scope(request, dossier_id, *, write=False):
        service = request.app.state.service
        if dossier_id == OCR_WORKSPACE:
            raise HTTPException(404, 'Dossier introuvable.')
        service.require_dossier(dossier_id, allow_archived=not write)
        return service, service.workspace

    def dossier_title(service, dossier_id):
        return next((d['title'] for d in service.dossiers() if d['dossier_id'] == dossier_id), dossier_id)

    @app.get(base)
    def workspace(dossier_id: str, request: Request):
        return scope(request, dossier_id)[1].snapshot(dossier_id)

    @app.get(base + '/export')
    def export(dossier_id: str, request: Request):
        service, store = scope(request, dossier_id)
        filename = re.sub(r'[^A-Za-z0-9._-]', '_', f'carnet-{dossier_id}.md')
        return Response(export_markdown(dossier_title(service, dossier_id), store.snapshot(dossier_id)),
                        media_type='text/markdown; charset=utf-8',
                        headers={'Content-Disposition': f'attachment; filename="{filename}"'})

    @app.get(base + '/report')
    def report(dossier_id: str, request: Request):
        service, store = scope(request, dossier_id)
        return Response(export_html(dossier_title(service, dossier_id), store.snapshot(dossier_id)),
                        media_type='text/html; charset=utf-8')

    @app.get(base + '/backup')
    def backup(dossier_id: str, request: Request):
        service, store = scope(request, dossier_id)
        data = dict(format='sillage-carnet', version=SCHEMA_VERSION, dossier_id=dossier_id,
                    title=dossier_title(service, dossier_id), exported_at=now(), **store.snapshot(dossier_id))
        filename = re.sub(r'[^A-Za-z0-9._-]', '_', f'carnet-{dossier_id}.json')
        return Response(json.dumps(data, ensure_ascii=False, indent=2), media_type='application/json',
                        headers={'Content-Disposition': f'attachment; filename="{filename}"'})

    @app.post(base + '/items', status_code=201)
    def pin_item(dossier_id: str, body: ItemCreate, request: Request, response: Response):
        service, store = scope(request, dossier_id, write=True)
        text, start, end = locate_excerpt(service, dossier_id, body)
        existing = store.find_item(dossier_id, body.document_id, text, body.mention_id)
        if existing:
            response.status_code = 200
            return existing
        return store.add_item(dossier_id, dict(body.model_dump(), text=text, start=start, end=end))

    @app.patch(base + '/items/{item_id}')
    def update_item(dossier_id: str, item_id: str, body: ItemUpdate, request: Request):
        return scope(request, dossier_id, write=True)[1].update_item(dossier_id, item_id, patch(body))

    @app.delete(base + '/items/{item_id}')
    def delete_item(dossier_id: str, item_id: str, request: Request):
        scope(request, dossier_id, write=True)[1].delete(dossier_id, 'items', 'item_id', item_id)
        return {'ok': True}

    @app.post(base + '/notes', status_code=201)
    def create_note(dossier_id: str, body: NoteCreate, request: Request):
        return scope(request, dossier_id, write=True)[1].create_note(dossier_id, body.title, body.body, body.item_ids)

    @app.patch(base + '/notes/{note_id}')
    def update_note(dossier_id: str, note_id: str, body: NoteUpdate, request: Request):
        return scope(request, dossier_id, write=True)[1].update_note(dossier_id, note_id, patch(body))

    @app.delete(base + '/notes/{note_id}')
    def delete_note(dossier_id: str, note_id: str, request: Request):
        scope(request, dossier_id, write=True)[1].delete(dossier_id, 'notes', 'note_id', note_id)
        return {'ok': True}

    @app.post(base + '/entities', status_code=201)
    def create_entity(dossier_id: str, body: EntityCreate, request: Request):
        return scope(request, dossier_id, write=True)[1].create_entity(
            dossier_id, body.kind, body.name, body.description, body.aliases, body.role, body.item_ids)

    @app.patch(base + '/entities/{entity_id}')
    def update_entity(dossier_id: str, entity_id: str, body: EntityUpdate, request: Request):
        return scope(request, dossier_id, write=True)[1].update_entity(dossier_id, entity_id, patch(body))

    @app.post(base + '/entities/{entity_id}/merge')
    def merge_entity(dossier_id: str, entity_id: str, body: EntityMerge, request: Request):
        return scope(request, dossier_id, write=True)[1].merge_entity(dossier_id, entity_id, body.source_id)

    @app.post(base + '/ignored-names')
    def ignore_name(dossier_id: str, body: IgnoredName, request: Request):
        return scope(request, dossier_id, write=True)[1].ignore_name(dossier_id, body.name_id, body.kind, body.name)

    @app.delete(base + '/ignored-names/{name_id}')
    def restore_name(dossier_id: str, name_id: str, request: Request):
        scope(request, dossier_id, write=True)[1].restore_name(dossier_id, name_id)
        return {'ok': True}

    @app.delete(base + '/entities/{entity_id}')
    def delete_entity(dossier_id: str, entity_id: str, request: Request):
        scope(request, dossier_id, write=True)[1].delete(dossier_id, 'entities', 'entity_id', entity_id)
        return {'ok': True}

    @app.post(base + '/relations', status_code=201)
    def create_relation(dossier_id: str, body: RelationCreate, request: Request):
        return scope(request, dossier_id, write=True)[1].create_relation(dossier_id, body.model_dump())

    @app.patch(base + '/relations/{relation_id}')
    def update_relation(dossier_id: str, relation_id: str, body: RelationUpdate, request: Request):
        return scope(request, dossier_id, write=True)[1].update_relation(dossier_id, relation_id, patch(body))

    @app.delete(base + '/relations/{relation_id}')
    def delete_relation(dossier_id: str, relation_id: str, request: Request):
        scope(request, dossier_id, write=True)[1].delete(dossier_id, 'relations', 'relation_id', relation_id)
        return {'ok': True}

    @app.post(base + '/events', status_code=201)
    def create_event(dossier_id: str, body: EventCreate, request: Request):
        store = scope(request, dossier_id, write=True)[1]
        check_event_dates(body.date_start, body.date_end)
        return store.create_event(dossier_id, body.model_dump())

    @app.patch(base + '/events/{event_id}')
    def update_event(dossier_id: str, event_id: str, body: EventUpdate, request: Request):
        return scope(request, dossier_id, write=True)[1].update_event(dossier_id, event_id, body.changes())

    @app.delete(base + '/events/{event_id}')
    def delete_event(dossier_id: str, event_id: str, request: Request):
        scope(request, dossier_id, write=True)[1].delete(dossier_id, 'events', 'event_id', event_id)
        return {'ok': True}

    @app.post(base + '/history', status_code=201)
    def add_history(dossier_id: str, body: HistoryCreate, request: Request):
        return scope(request, dossier_id, write=True)[1].add_history(
            dossier_id, body.kind, body.question, body.details, body.result_count)

    @app.delete(base + '/history/{entry_id}')
    def delete_history_entry(dossier_id: str, entry_id: str, request: Request):
        scope(request, dossier_id, write=True)[1].delete(dossier_id, 'history', 'entry_id', entry_id)
        return {'ok': True}

    @app.delete(base + '/history')
    def clear_history(dossier_id: str, request: Request):
        scope(request, dossier_id, write=True)[1].clear_history(dossier_id)
        return {'ok': True}
