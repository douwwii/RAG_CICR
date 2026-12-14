"""Journal persistant ; les connexions SQLite restent propres à chaque thread."""
from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3

from prompt_languages import validate_language


class JobRepository:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY, document_id TEXT UNIQUE NOT NULL,
                dossier_id TEXT NOT NULL, digest TEXT NOT NULL, filename TEXT NOT NULL,
                status TEXT NOT NULL, stage TEXT NOT NULL, error TEXT, warning TEXT,
                page_count INTEGER, passage_count INTEGER,
                created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')),
                UNIQUE(dossier_id, digest))''')
            db.execute('CREATE TABLE IF NOT EXISTS dossier_settings (dossier_id TEXT PRIMARY KEY, archived INTEGER NOT NULL DEFAULT 0)')
            if 'document_language' not in {r['name'] for r in db.execute('PRAGMA table_info(dossier_settings)')}:
                db.execute('ALTER TABLE dossier_settings ADD COLUMN document_language TEXT')
            # Sous-dossier du document dans son dossier d'enquête (vide : racine) ; voir web/folders.py.
            if 'folder' not in {r['name'] for r in db.execute('PRAGMA table_info(jobs)')}:
                db.execute("ALTER TABLE jobs ADD COLUMN folder TEXT NOT NULL DEFAULT ''")
            db.execute('CREATE TABLE IF NOT EXISTS folders (dossier_id TEXT NOT NULL, path TEXT NOT NULL, '
                       'PRIMARY KEY (dossier_id, path))')
            # Pièce jointe : courriel dont elle provient (vide pour toute autre pièce).
            if 'parent_document_id' not in {r['name'] for r in db.execute('PRAGMA table_info(jobs)')}:
                db.execute('ALTER TABLE jobs ADD COLUMN parent_document_id TEXT')
            # Bilans des imports de dossiers : fichiers ignorés et doublons, conservés pour l'onglet Pièces.
            db.execute('CREATE TABLE IF NOT EXISTS import_reports (report_id INTEGER PRIMARY KEY AUTOINCREMENT, '
                       "dossier_id TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ','now')), "
                       'root TEXT NOT NULL, ignored TEXT NOT NULL, duplicates TEXT NOT NULL)')
            # Un OCR interrompu garde ses pages terminées dans le sidecar : il reste à reprendre.
            db.execute("UPDATE jobs SET status='stopped', stage='OCR interrompu', error=NULL "
                       "WHERE status IN ('queued','running') AND stage LIKE 'OCR%'")
            db.execute("UPDATE jobs SET status='error', stage='Audio interrompu', "
                       "error='Transcription interrompue. Réessayez depuis la fiche de la pièce.' "
                       "WHERE status IN ('queued','running') AND stage LIKE 'Audio%'")
            db.execute("UPDATE jobs SET status='error', stage='Interrompu', error='Le serveur a été arrêté pendant cet import. Réimportez le fichier pour réessayer.' WHERE status IN ('queued','running')")

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def get(self, job_id):
        with self.connection() as db:
            row = db.execute('SELECT * FROM jobs WHERE job_id=?', (job_id,)).fetchone()
            return dict(row) if row else None

    def documents(self, dossier_id):
        with self.connection() as db:
            return {r['document_id']: dict(r) for r in db.execute('SELECT * FROM jobs WHERE dossier_id=?', (dossier_id,))}

    def running(self):
        """Traitements en cours, tous dossiers confondus : un OCR et une indexation au plus."""
        with self.connection() as db:
            return [dict(row) for row in db.execute("SELECT * FROM jobs WHERE status='running'")]

    def duplicate(self, dossier_id, digest):
        with self.connection() as db:
            row = db.execute('SELECT * FROM jobs WHERE dossier_id=? AND digest=?', (dossier_id, digest)).fetchone()
            return dict(row) if row else None

    def create(self, job_id, document_id, dossier_id, digest, filename, folder='', parent_document_id=None):
        with self.connection() as db:
            db.execute('INSERT INTO jobs(job_id,document_id,dossier_id,digest,filename,status,stage,folder,'
                       'parent_document_id) VALUES(?,?,?,?,?,?,?,?,?)',
                       (job_id, document_id, dossier_id, digest, filename, 'queued', 'En attente', folder,
                        parent_document_id))
            if folder:
                from web.folders import create_folder
                create_folder(self, dossier_id, folder, db=db)

    def update(self, job_id, **values):
        allowed = {'status', 'stage', 'error', 'warning', 'page_count', 'passage_count'}
        if not values or not values.keys() <= allowed:
            raise ValueError('Mise à jour de tâche invalide.')
        with self.connection() as db:
            db.execute('UPDATE jobs SET ' + ','.join(f'{k}=?' for k in values) + ' WHERE job_id=?', (*values.values(), job_id))

    REPORTS_KEPT = 20

    def save_import_report(self, dossier_id, root, ignored, duplicates):
        with self.connection() as db:
            cursor = db.execute('INSERT INTO import_reports(dossier_id, root, ignored, duplicates) VALUES(?,?,?,?)',
                                (dossier_id, root, json.dumps(ignored, ensure_ascii=False),
                                 json.dumps(duplicates, ensure_ascii=False)))
            db.execute('DELETE FROM import_reports WHERE dossier_id=? AND report_id NOT IN (SELECT report_id '
                       'FROM import_reports WHERE dossier_id=? ORDER BY report_id DESC LIMIT ?)',
                       (dossier_id, dossier_id, self.REPORTS_KEPT))
            report_id = cursor.lastrowid
        return next(r for r in self.import_reports(dossier_id) if r['report_id'] == report_id)

    def import_reports(self, dossier_id):
        with self.connection() as db:
            rows = db.execute('SELECT * FROM import_reports WHERE dossier_id=? ORDER BY report_id DESC',
                              (dossier_id,)).fetchall()
        return [dict(dict(row), ignored=json.loads(row['ignored']), duplicates=json.loads(row['duplicates']))
                for row in rows]

    @staticmethod
    def public(job):
        return {k: v for k, v in job.items() if k != 'digest'}

    def archived(self):
        with self.connection() as db:
            return {r[0] for r in db.execute('SELECT dossier_id FROM dossier_settings WHERE archived=1')}

    def archive(self, dossier_id, archived):
        with self.connection() as db:
            db.execute('INSERT INTO dossier_settings(dossier_id,archived) VALUES (?,?) ON CONFLICT(dossier_id) DO UPDATE SET archived=excluded.archived', (dossier_id, int(archived)))

    def language(self, dossier_id):
        with self.connection() as db:
            row = db.execute('SELECT document_language FROM dossier_settings WHERE dossier_id=?', (dossier_id,)).fetchone()
            return validate_language(row['document_language'] if row else None)

    def set_language(self, dossier_id, language):
        validate_language(language)
        with self.connection() as db:
            db.execute('INSERT INTO dossier_settings(dossier_id,document_language) VALUES (?,?) '
                       'ON CONFLICT(dossier_id) DO UPDATE SET document_language=excluded.document_language',
                       (dossier_id, language))

    def move_document(self, document_id, destination):
        with self.connection() as db:
            # Les sous-dossiers sont propres à chaque dossier : le document arrive à la racine.
            db.execute("UPDATE jobs SET dossier_id=?, folder='' WHERE document_id=?", (destination, document_id))

    def delete_documents(self, document_ids, dossier_id=None):
        with self.connection() as db:
            db.executemany('DELETE FROM jobs WHERE document_id=?', [(d,) for d in document_ids])
            if dossier_id is not None:
                db.execute('DELETE FROM dossier_settings WHERE dossier_id=?', (dossier_id,))
                db.execute('DELETE FROM folders WHERE dossier_id=?', (dossier_id,))
