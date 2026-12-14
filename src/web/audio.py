"""Circuit d'import, de lecture et de publication des transcriptions audio."""
import json
import logging
from pathlib import Path
from uuid import uuid4

import audio_transcription as audio
from catalog import Catalog
from file_formats import AUDIO
from web.management import ImportInProgressError

log = logging.getLogger(__name__)


def is_audio(name):
    return Path(name).suffix.lower() in AUDIO


class AudioImports:
    def queue_audio(self, job_id, source):
        state = audio.state_path(source.source_path)
        if state.is_file() and audio.playback_path(source.source_path).is_file():
            self.queue_index(job_id, source)
        else:
            self.jobs.update(job_id, status='queued', stage='Audio en attente', error=None, warning=None)
            self.audio_executor.submit(self.process_audio, job_id, source)

    def process_audio(self, job_id, source):
        try:
            if self.closing:
                raise ValueError('Transcription interrompue. Réessayez depuis la fiche de la pièce.')
            original = self.converted_source(source.document_id)
            if original is None:
                raise ValueError('Fichier audio d’origine indisponible.')

            def progress(stage):
                self.jobs.update(job_id, status='running', stage=stage)

            sidecar = audio.state_path(source.source_path)
            state = audio.transcribe(original, audio.playback_path(source.source_path),
                                     self.jobs.language(source.dossier_id), progress, lambda: self.closing)
            if not sidecar.exists():
                state['revision'] = str(uuid4())
                audio.render(state)
                audio.save(sidecar, json.dumps(state, ensure_ascii=False).encode('utf-8'))
            with self.lock:
                self.queue_index(job_id, source)
        except Exception as exc:
            log.exception('Échec de la transcription audio de la pièce %s', source.document_id)
            message = str(exc) if type(exc) is ValueError else 'La transcription a échoué. Consultez le journal du serveur.'
            self.jobs.update(job_id, status='error', stage='Erreur de transcription audio', error=message)

    def audio_piece(self, dossier_id, document_id):
        with Catalog(self.catalog_path, read_only=True) as catalog:
            source = catalog.get_document(dossier_id, document_id)
        job = self.jobs.documents(dossier_id).get(document_id)
        if source is None or not job or not is_audio(job['filename']):
            raise FileNotFoundError('Enregistrement absent de ce dossier.')
        if Path(source.source_path).resolve() != self.data_path / (document_id + '.txt'):
            raise ValueError('Source audio non autorisée.')
        return job, source

    def audio_playback(self, dossier_id, document_id):
        _, source = self.audio_piece(dossier_id, document_id)
        path = audio.playback_path(source.source_path)
        if path.resolve() != path or not path.is_file():
            raise FileNotFoundError('Enregistrement indisponible.')
        return path

    def publish_audio(self, dossier_id, document_id, revision, edits, reviewed):
        self.require_dossier(dossier_id)
        with self.lock:
            job, source = self.audio_piece(dossier_id, document_id)
            if job['status'] in {'running', 'queued'}:
                raise ImportInProgressError('Un traitement de cette pièce est déjà en cours.')
            if job['status'] != 'done':
                raise ValueError('La transcription doit être indexée avant sa relecture.')
            path = audio.state_path(source.source_path)
            state = json.loads(path.read_text(encoding='utf-8'))
            if state['revision'] != revision:
                raise ImportInProgressError('Cette transcription a changé. Rechargez la fiche avant de publier.')
            if any(not 0 <= index < len(state['segments']) for index in edits):
                raise ValueError('Passage audio introuvable.')
            corrections = state.setdefault('corrections', {})
            for index, value in edits.items():
                text = value.strip()
                if text == state['segments'][index]['text']:
                    corrections.pop(str(index), None)
                else:
                    corrections[str(index)] = text
            state.update(reviewed=reviewed, revision=str(uuid4()))
            audio.render(state)  # Valider avant d'enregistrer la version à indexer.
            self.jobs.update(job['job_id'], status='queued', stage='En attente', error=None)
            try:
                audio.save(path, json.dumps(state, ensure_ascii=False).encode('utf-8'))
            except OSError:
                self.jobs.update(job['job_id'], status='done', stage='Terminé')
                raise
            self.queue_index(job['job_id'], source)
            return self.jobs.public(self.jobs.get(job['job_id']))
