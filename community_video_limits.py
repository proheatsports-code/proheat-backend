"""Bounded, server-side duration check for Connect uploads."""
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
from fastapi import HTTPException

MAX_SECONDS = 300
MAX_VIDEO_BYTES = 100 * 1024 * 1024

def validate(source):
    source = Path(source).resolve()
    if source.stat().st_size > MAX_VIDEO_BYTES:
        raise HTTPException(413, 'Máximo 100 MB por video.')
    configured = os.getenv('PROHEAT_FFMPEG', '').strip()
    ffmpeg = configured or shutil.which('ffmpeg')
    probe = Path(ffmpeg).resolve().with_name('ffprobe' + Path(ffmpeg).suffix) if ffmpeg else None
    if not probe or not probe.is_file():
        raise HTTPException(503, 'No se pudo verificar el video. Revisa FFmpeg y FFprobe en el servidor.')
    try:
        result = subprocess.run([str(probe), '-v', 'error', '-protocol_whitelist', 'file,pipe',
            '-show_entries', 'format=duration:stream=codec_type,duration', '-of', 'json',
            str(source)], capture_output=True, text=True, timeout=30)
        if result.returncode:
            raise ValueError('Invalid video')
        info = json.loads(result.stdout)
        if not any(s.get('codec_type') == 'video' for s in info.get('streams', [])):
            raise ValueError('No video track')
        durations = [float(info.get('format', {}).get('duration', 'nan'))]
        durations.extend(float(s['duration']) for s in info.get('streams', []) if s.get('duration') not in (None, 'N/A'))
        if not all(math.isfinite(v) and v > 0 for v in durations):
            raise ValueError('Invalid duration')
    except (ValueError, TypeError, KeyError, subprocess.SubprocessError, OSError):
        raise HTTPException(422, 'No se pudo verificar la duración. Usa un video MP4 o WebM válido.')
    if max(durations) > MAX_SECONDS:
        raise HTTPException(422, 'El video supera el máximo de 5 minutos.')
