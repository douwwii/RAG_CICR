"""Découpage local des fichiers texte, sans appel modèle ni réécriture."""
from hashlib import sha256
import re
from time import monotonic

from segmentation_schemas import Passage, SegmentedDocument, SegmentationAttempt, SegmentationRun

VERSION = 'local-paragraph-v1'
TARGET = 1400


def segment_text(text, source):
    if not text.strip():
        raise ValueError('Le document ne contient aucun texte exploitable.')
    started = monotonic()
    cursor, spans = 0, []
    while cursor < len(text):
        end = min(cursor + TARGET, len(text))
        if end < len(text):
            boundaries = [m.end() for m in re.finditer(r'\n\s*\n|[.!?。！？]\s+', text[cursor:end])
                          if m.end() >= TARGET // 2]
            if boundaries:
                end = cursor + boundaries[-1]
        if text[cursor:end].strip():
            spans.append([spans[-1][1] if spans else 0, end])
        elif spans:
            spans[-1][1] = end
        cursor = end
    passages = [Passage(title='Extrait du document', text=text[start:end], start=start, end=end)
                for start, end in spans]
    return SegmentationRun(
        document=SegmentedDocument(source=source, status='validated', passages=passages),
        prompt_version=VERSION, prompt_sha256=sha256(f'{VERSION}:{TARGET}'.encode()).hexdigest(),
        source_sha256=sha256(text.encode('utf-8')).hexdigest(),
        attempts=[SegmentationAttempt(elapsed_seconds=monotonic()-started,
                                      detail='Découpage local déterministe, sans appel Qwen.')],
    )
