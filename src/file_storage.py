"""Lecture et conservation de fichiers par blocs."""
from hashlib import sha256
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile


def sha256_stream(stream):
    stream.seek(0)
    digest = sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b''):
        digest.update(block)
    return digest.hexdigest()


def store_upload(path, stream):
    stream.seek(0)
    with NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        try:
            copyfileobj(stream, output)
            output.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
