"""Cohere Transcribe 2 local et correspondance entre le texte et l'audio original."""
from bisect import bisect_right
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
import wave

from config import ROOT
from file_storage import store_upload
from text_extraction import decode_text

ENGINE = 'Cohere Transcribe 2 · Q5_K'
MAX_SECONDS = 2 * 60 * 60


def state_path(path):
    return Path(path).with_suffix('.audio.json')


def playback_path(path):
    return Path(path).with_suffix('.audio.mp3')


def save(path, content):
    store_upload(path, BytesIO(content))


def render(state):
    """Les offsets publiés comptent les points de code Unicode, comme tout texte de Sillage."""
    offset, separator = 0, ''
    fragments, cues = [], []
    for index, segment in enumerate(state['segments']):
        text = state.get('corrections', {}).get(str(index), segment['text'])
        if text and separator:
            fragments.append(separator)
            offset += len(separator)
        end = offset + len(text)
        cue = dict(index=index, start=offset, end=end, start_ms=segment['start_ms'],
                   end_ms=segment['end_ms'],
                   words=[[offset + start, time] for start, time in segment.get('words', [])]
                   if text == segment['text'] else [])
        cues.append(cue)
        if text:
            fragments.append(text)
            offset, separator = end, segment.get('separator', '\n\n')
    text = ''.join(fragments)
    content = text.encode('utf-8')
    # Refuse les caractères de contrôle et garantit la même lecture que l'indexeur.
    if decode_text(content) != text:
        raise ValueError('Le texte de la transcription est invalide.')
    return content, dict(model=state['model'], reviewed=state['reviewed'], cues=cues,
                         revision=state['revision'],
                         digest=sha256(content).hexdigest())


def seek_ms(audio, position):
    cues = audio['cues']
    first = bisect_right(cues, position, key=lambda cue: cue['end'])
    if first == len(cues):
        return cues[-1]['end_ms']
    cue = cues[first]
    words = cue['words']
    word = bisect_right(words, position, key=lambda item: item[0]) - 1
    return words[word][1] if word >= 0 else cue['start_ms']


def search_metadata(audio, position):
    if not audio:
        return {}
    return dict(audio_ms=seek_ms(audio, position), audio_unreviewed=not audio['reviewed'])


def read_segments(result):
    """Conserve le texte émis par Cohere, y compris si un mot ne se réaligne pas."""
    segments = []
    for passage in result['transcription']:
        text = passage['text'].strip()
        if not text:
            continue
        words = [word for word in passage.get('words', []) if word['text'].strip()]
        if not words:
            raise ValueError('Cohere a renvoyé un passage sans horodatage.')
        start_ms = min(word['offsets']['from'] for word in words)
        end_ms = max(word['offsets']['to'] for word in words)
        if not 0 <= start_ms <= end_ms or (segments and start_ms < segments[-1]['start_ms']):
            raise ValueError('Cohere a renvoyé des horodatages incohérents.')
        alignment = []
        cursor = 0
        for word in words:
            token = word['text'].strip()
            start = text.find(token, cursor)
            if start < 0:
                # L'horodatage du passage reste disponible même sans alignement mot à mot.
                alignment = []
                break
            alignment.append(start)
            cursor = start + len(token)
        if not alignment:
            segments.append(dict(text=text, start_ms=start_ms, end_ms=end_ms, words=[]))
            continue
        # Le moteur peut livrer une longue plage d'un seul bloc. Découper réécoute et édition,
        # en conservant exactement la ponctuation et les séparateurs dans le texte indexé.
        cuts = [0]
        for i in range(1, len(words)):
            elapsed = words[i]['offsets']['from'] - words[cuts[-1]]['offsets']['from']
            preceding = text[alignment[i - 1]:alignment[i]].rstrip()
            if elapsed >= 14000 or (elapsed >= 6500 and preceding.endswith(('.', '?', '!', '…'))):
                cuts.append(i)
        cuts.append(len(words))
        for first, last in zip(cuts, cuts[1:]):
            left = alignment[first] if first else 0
            right = alignment[last] if last < len(words) else len(text)
            fragment = text[left:right].rstrip()
            segments.append(dict(text=fragment, start_ms=words[first]['offsets']['from'],
                                 end_ms=max(word['offsets']['to'] for word in words[first:last]),
                                 words=[[alignment[i] - left, words[i]['offsets']['from']]
                                        for i in range(first, last)],
                                 separator=text[left + len(fragment):right] if last < len(words) else '\n\n'))
    if not segments:
        raise ValueError('Aucune parole n’a été transcrite dans cet enregistrement.')
    return segments


def run(command, *, timeout, stopping, error):
    limit = monotonic() + timeout
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as process:
        try:
            while True:
                if stopping():
                    raise ValueError('Transcription interrompue. Réessayez depuis la fiche de la pièce.')
                if monotonic() >= limit:
                    raise ValueError('Délai de transcription dépassé.')
                try:
                    if process.wait(timeout=1):
                        raise ValueError(error)
                    return
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:
                process.kill()


def transcribe(original, playback, language, stage, stopping):
    runtime = ROOT / 'web_data' / 'audio-runtime'
    default_binary = runtime / 'crispasr' / 'crispasr'
    binary = shutil.which(os.environ.get('SPOC_AUDIO_CRISPASR',
                                        str(default_binary) if default_binary.is_file() else 'crispasr'))
    model = Path(os.environ.get('SPOC_AUDIO_MODEL', str(runtime / 'cohere-transcribe-2-q5_k.gguf')))
    ffmpeg = shutil.which('ffmpeg')
    if not (binary and model.is_file() and ffmpeg):
        raise ValueError('Cohere Transcribe indisponible : configurez FFmpeg, CrispASR et le modèle local.')
    with TemporaryDirectory(prefix='sillage-audio-', dir=playback.parent) as work:
        scratch = Path(work)
        wav, destination = scratch / 'input.wav', scratch / 'cohere'
        stage('Audio : préparation')
        decode = [ffmpeg, '-nostdin', '-v', 'error', '-protocol_whitelist', 'file',
                  '-format_whitelist', 'mp3,wav,mov,aac,ogg,flac,asf,amr']
        run([*decode, '-i', str(original), '-map', '0:a:0', '-t', str(MAX_SECONDS + 1),
             '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', str(wav)],
            timeout=600, stopping=stopping, error='Fichier audio illisible ou format non pris en charge.')
        with wave.open(str(wav), 'rb') as sound:
            if sound.getnframes() > MAX_SECONDS * sound.getframerate():
                raise ValueError('Enregistrement trop long : la limite est de deux heures par fichier.')
        stage('Audio : transcription Cohere')
        run([binary, '-m', str(model.resolve()), '--backend', 'cohere_v2', '--no-gpu',
             '-l', language or 'auto', '-t', '4', '--beam-size', '4', '-f', str(wav),
             '-ojf', '-of', str(destination), '--require-word-timestamps'],
            timeout=3 * 60 * 60, stopping=stopping, error='Cohere n’a pas pu transcrire cet enregistrement.')
        result = json.loads(destination.with_suffix('.json').read_text(encoding='utf-8'))
        state = dict(model=ENGINE, reviewed=False, segments=read_segments(result))
        mp3 = scratch / 'playback.mp3'
        run([ffmpeg, '-nostdin', '-v', 'error', '-i', str(wav), '-c:a', 'libmp3lame',
             '-b:a', '64k', str(mp3)], timeout=600, stopping=stopping,
            error='Impossible de préparer la lecture de cet enregistrement.')
        mp3.chmod(0o600)
        mp3.replace(playback)
    return state
