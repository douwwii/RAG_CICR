"""Sous-dossiers d'un dossier d'enquête : chemins relatifs (`Auditions/2024`, vide pour la racine)
rangés dans jobs.sqlite à côté des tâches, sans toucher au schéma du catalogue.

Un sous-dossier existe s'il est déclaré (table `folders`) ou s'il contient un document ; ses parents
existent toujours. Les opérations refusées pour conflit lèvent `ImportInProgressError` (HTTP 409).
"""
import unicodedata

from web.management import ImportInProgressError

MAX_PART = 120
MAX_DEPTH = 20


def normalize_folder(path):
    """Chemin normalisé (séparateur `/`, parties sans blancs de bord) ; ValueError s'il est dangereux."""
    path = (path or '').replace('\\', '/').strip().strip('/')
    if not path:
        return ''
    parts = [part.strip() for part in path.split('/')]
    if len(parts) > MAX_DEPTH:
        raise ValueError('Arborescence trop profonde.')
    for part in parts:
        if (not part or part in {'.', '..'} or len(part) > MAX_PART
                or any(unicodedata.category(c).startswith('C') for c in part)):
            raise ValueError('Nom de sous-dossier invalide.')
    return '/'.join(parts)


def ancestors(path):
    """`a/b/c` → `a`, `a/b`, `a/b/c` ; rien pour la racine."""
    parts = path.split('/') if path else []
    return ['/'.join(parts[:i]) for i in range(1, len(parts) + 1)]


def within(folder, root):
    return folder == root or folder.startswith(root + '/')


def _under(column):
    # Comparaison par préfixe exact : LIKE interpréterait % et _ dans les noms.
    return f'({column} = ? OR substr({column}, 1, ?) = ?)'


def _under_args(path):
    return (path, len(path) + 1, path + '/')


def list_folders(jobs, dossier_id):
    with jobs.connection() as db:
        declared = [r[0] for r in db.execute('SELECT path FROM folders WHERE dossier_id=?', (dossier_id,))]
        used = [r[0] for r in db.execute("SELECT DISTINCT folder FROM jobs WHERE dossier_id=? AND folder != ''",
                                         (dossier_id,))]
    return sorted({parent for path in declared + used for parent in ancestors(path)})


def create_folder(jobs, dossier_id, path, db=None):
    if not path:
        return
    rows = [(dossier_id, parent) for parent in ancestors(path)]
    if db is not None:
        db.executemany('INSERT OR IGNORE INTO folders(dossier_id, path) VALUES (?, ?)', rows)
        return
    with jobs.connection() as connection:
        connection.executemany('INSERT OR IGNORE INTO folders(dossier_id, path) VALUES (?, ?)', rows)


def rename_folder(jobs, dossier_id, path, new_path):
    """Renomme ou déplace un sous-dossier ; ses documents et descendants suivent."""
    existing = list_folders(jobs, dossier_id)
    if not path or path not in existing:
        raise FileNotFoundError(path)
    if not new_path or within(new_path, path):
        raise ImportInProgressError('Un sous-dossier ne peut pas être placé dans lui-même.')
    if new_path in existing:
        raise ImportInProgressError('Un sous-dossier porte déjà ce nom.')
    with jobs.connection() as db:
        for table, column in (('jobs', 'folder'), ('folders', 'path')):
            db.execute(f'UPDATE {table} SET {column} = ? || substr({column}, ?) '
                       f'WHERE dossier_id = ? AND {_under(column)}',
                       (new_path, len(path) + 1, dossier_id, *_under_args(path)))
        create_folder(jobs, dossier_id, new_path, db=db)


def delete_folder(jobs, dossier_id, path):
    """Supprime un sous-dossier vide et ses descendants vides."""
    if not path or path not in list_folders(jobs, dossier_id):
        raise FileNotFoundError(path)
    with jobs.connection() as db:
        if db.execute(f'SELECT 1 FROM jobs WHERE dossier_id = ? AND {_under("folder")} LIMIT 1',
                      (dossier_id, *_under_args(path))).fetchone():
            raise ImportInProgressError('Ce sous-dossier contient des documents : déplacez-les d’abord.')
        db.execute(f'DELETE FROM folders WHERE dossier_id = ? AND {_under("path")}', (dossier_id, *_under_args(path)))


def set_document_folder(jobs, dossier_id, document_id, folder):
    with jobs.connection() as db:
        updated = db.execute('UPDATE jobs SET folder = ? WHERE dossier_id = ? AND document_id = ?',
                             (folder, dossier_id, document_id)).rowcount
        if not updated:
            raise FileNotFoundError(document_id)
        create_folder(jobs, dossier_id, folder, db=db)


def folder_documents(jobs, dossier_id, folder):
    """Documents indexés du sous-dossier et de ses descendants."""
    with jobs.connection() as db:
        return {r[0] for r in db.execute(
            f"SELECT document_id FROM jobs WHERE dossier_id = ? AND status = 'done' AND {_under('folder')}",
            (dossier_id, *_under_args(folder)))}
