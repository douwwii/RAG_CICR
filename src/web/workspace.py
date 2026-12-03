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
from web.service import OCR_WORKSPACE

SCHEMA_VERSION = 1
STATUSES = ('to_check', 'confirmed', 'contradicted', 'dismissed')
Status = Literal['to_check', 'confirmed', 'contradicted', 'dismissed']
STATUS_LABELS = {'to_check': 'À vérifier', 'confirmed': 'Confirmé',
                 'contradicted': 'Contredit', 'dismissed': 'Écarté'}
STATE_LABELS = {'moved': 'Pièce déplacée vers un autre dossier', 'deleted': 'Pièce supprimée du dossier'}
MISMATCH = 'L’extrait ne correspond pas à la source.'

SCHEMA = '''
CREATE TABLE items (
  item_id TEXT PRIMARY KEY, dossier_id TEXT NOT NULL,
  document_id TEXT NOT NULL, document_name TEXT NOT NULL,
  text TEXT NOT NULL,
  start INTEGER, "end" INTEGER,
  page INTEGER, content_kind TEXT,
  has_original_pdf INTEGER NOT NULL DEFAULT 0,
  origin TEXT NOT NULL CHECK (origin IN ('search','analysis','chronology')),
  question TEXT,
  mention_id TEXT, mention TEXT,
  status TEXT NOT NULL DEFAULT 'to_check'
    CHECK (status IN ('to_check','confirmed','contradicted','dismissed')),
  comment TEXT NOT NULL DEFAULT '',
  source_state TEXT NOT NULL DEFAULT 'present'
    CHECK (source_state IN ('present','moved','deleted')),
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE UNIQUE INDEX items_unique ON items (dossier_id, document_id, text, COALESCE(mention_id, ''));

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
'''

KIND_LABELS = {'person': 'personne', 'place': 'lieu', 'organization': 'organisation', 'other': 'autre'}
DOSSIER_TABLES = ('items', 'notes', 'relations', 'events', 'entities')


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


class WorkspaceStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=20)
        try:
            version = db.execute('PRAGMA user_version').fetchone()[0]
            empty = not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone()
            if version == 0 and empty:
                with db:
                    db.executescript('BEGIN;' + SCHEMA + f'PRAGMA user_version = {SCHEMA_VERSION};COMMIT;')
            elif version != SCHEMA_VERSION:
                raise ValueError('Version de l’espace de travail inconnue.')
        finally:
            db.close()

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
        return item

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
            aliases = {}
            for row in db.execute('SELECT entity_id, alias FROM aliases ORDER BY rowid'):
                aliases.setdefault(row['entity_id'], []).append(row['alias'])
            return dict(
                items=items,
                notes=[dict(n, item_ids=note_items.get(n['note_id'], [])) for n in notes],
                entities=[dict(e, aliases=aliases.get(e['entity_id'], [])) for e in entities],
                relations=[dict(r, item_ids=relation_items.get(r['relation_id'], [])) for r in relations],
                events=[dict(e, entity_ids=event_entities.get(e['event_id'], []), item_ids=event_items.get(e['event_id'], []))
                        for e in events],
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
        result = dict(row)
        if table == 'notes':
            result['item_ids'] = self._linked(db, 'note_items', 'note_id', row['note_id'], 'item_id', 'items')
        elif table == 'entities':
            result['aliases'] = [r['alias'] for r in db.execute(
                'SELECT alias FROM aliases WHERE entity_id = ? ORDER BY rowid', (row['entity_id'],))]
        elif table == 'relations':
            result['item_ids'] = self._linked(db, 'relation_items', 'relation_id', row['relation_id'], 'item_id', 'items')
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
                    'content_kind, has_original_pdf, origin, question, created_at, updated_at) '
                    'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (item_id, dossier_id, values['document_id'], values['document_name'], values['text'],
                     values.get('start'), values.get('end'), values.get('page'), values.get('content_kind'),
                     int(bool(values.get('has_original_pdf'))), values['origin'], values.get('question'), stamp, stamp))
                return self._one_item(db, item_id, dossier_id)
        except sqlite3.IntegrityError:
            existing = self.find_item(dossier_id, values['document_id'], values['text'])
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

    def create_entity(self, dossier_id, kind, name, description, aliases):
        entity_id, stamp = str(uuid4()), now()
        try:
            with self.connection() as db:
                db.execute('INSERT INTO entities (entity_id, dossier_id, kind, name, description, created_at, updated_at) '
                           'VALUES (?,?,?,?,?,?,?)', (entity_id, dossier_id, kind, name, description, stamp, stamp))
                db.executemany('INSERT INTO aliases (entity_id, alias) VALUES (?, ?)',
                               [(entity_id, a) for a in self._clean_aliases(name, aliases)])
                return self._member(db, 'entities', 'entity_id', entity_id, dossier_id)
        except sqlite3.IntegrityError:
            raise WorkspaceError(409, 'Un protagoniste de ce type porte déjà ce nom.') from None

    def update_entity(self, dossier_id, entity_id, changes):
        try:
            with self.connection() as db:
                row = self._one(db, 'entities', 'entity_id', entity_id, dossier_id)
                aliases = changes.pop('aliases', None)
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
        f"- **{escape(e['name'])}** ({KIND_LABELS[e['kind']]})"
        + (f" — variantes : {', '.join(escape(a) for a in e['aliases'])}" if e['aliases'] else '')
        + (f" — {escape(e['description'])}" if e['description'] else '') for e in data['entities']], '\n')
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


# --- Corps de requête ----------------------------------------------------------------------

class ItemCreate(BaseModel):
    document_id: str = Field(min_length=1, max_length=200)
    document_name: str = Field(min_length=1, max_length=500)
    text: str = Field(min_length=1, max_length=20_000)
    origin: Literal['search', 'analysis', 'chronology']
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)
    page: int | None = Field(default=None, ge=1, le=100_000)
    content_kind: Literal['image_description'] | None = None
    has_original_pdf: bool = False
    question: str | None = Field(default=None, max_length=2000)

    @model_validator(mode='after')
    def positions_together(self):
        if (self.start is None) != (self.end is None) or (self.start is not None and self.end <= self.start):
            raise ValueError('Positions invalides.')
        return self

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


def patch(body):
    """Champs réellement transmis ; une valeur nulle explicite équivaut à « inchangé »."""
    return {k: v for k, v in body.model_dump(exclude_unset=True).items() if v is not None}


# --- Routes --------------------------------------------------------------------------------

def locate_excerpt(service, dossier_id, body):
    """Retrouve l’extrait dans la source : seules des positions vérifiées sont enregistrées."""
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
        if body.text not in reference:
            raise WorkspaceError(422, MISMATCH)
        return None, None
    reference = (artifact.get('image_descriptions') or '') if body.content_kind == 'image_description' \
        else artifact.get('text') or ''
    if body.start is not None:
        if reference[body.start:body.end] != body.text:
            raise WorkspaceError(422, MISMATCH)
        return body.start, body.end
    count = reference.count(body.text)
    if count == 0:
        raise WorkspaceError(422, MISMATCH)
    if count > 1:
        return None, None
    start = reference.index(body.text)
    return start, start + len(body.text)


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

    @app.get(base)
    def workspace(dossier_id: str, request: Request):
        return scope(request, dossier_id)[1].snapshot(dossier_id)

    @app.get(base + '/export')
    def export(dossier_id: str, request: Request):
        service, store = scope(request, dossier_id)
        title = next((d['title'] for d in service.dossiers() if d['dossier_id'] == dossier_id), dossier_id)
        filename = re.sub(r'[^A-Za-z0-9._-]', '_', f'carnet-{dossier_id}.md')
        return Response(export_markdown(title, store.snapshot(dossier_id)),
                        media_type='text/markdown; charset=utf-8',
                        headers={'Content-Disposition': f'attachment; filename="{filename}"'})

    @app.post(base + '/items', status_code=201)
    def pin_item(dossier_id: str, body: ItemCreate, request: Request, response: Response):
        service, store = scope(request, dossier_id, write=True)
        start, end = locate_excerpt(service, dossier_id, body)
        existing = store.find_item(dossier_id, body.document_id, body.text)
        if existing:
            response.status_code = 200
            return existing
        return store.add_item(dossier_id, dict(body.model_dump(), start=start, end=end))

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
            dossier_id, body.kind, body.name, body.description, body.aliases)

    @app.patch(base + '/entities/{entity_id}')
    def update_entity(dossier_id: str, entity_id: str, body: EntityUpdate, request: Request):
        return scope(request, dossier_id, write=True)[1].update_entity(dossier_id, entity_id, patch(body))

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
