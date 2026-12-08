"""Isolated, offline CPU inference. Reads a bounded JSON request from stdin.

Falconsai ViT converted to ONNX by onnx-community, fixed revision and hash.
This is a screening tool, not a legal or exhaustive sexual-content detector.
"""
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

MODEL_ID='onnx-community/nsfw_image_detection-ONNX@1ceb3c7fe1e9f3f2507e6df577437f23a9149fd5/q8'
MODEL_SHA='d9afb1e057104e6cc8616d174f0f6a8b8b0389c839eea7d5efa4bdf1a77efd27'
THRESHOLD=0.35
MAX_SECONDS=120

def verify_model(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    if h.hexdigest()!=MODEL_SHA:raise ValueError('El modelo no coincide con la versión verificada.')

def main(request):
    import numpy as np
    import onnxruntime as ort
    from PIL import Image,ImageOps
    ort.disable_telemetry_events()
    Image.MAX_IMAGE_PIXELS=25_000_000
    model=Path(request['model']).resolve();source=Path(request['path']).resolve()
    verify_model(model)
    opts=ort.SessionOptions();opts.intra_op_num_threads=1;opts.inter_op_num_threads=1
    session=ort.InferenceSession(str(model),sess_options=opts,providers=['CPUExecutionProvider'])
    input_name=session.get_inputs()[0].name
    def score(path):
        with Image.open(path) as im:
            if im.width*im.height>25_000_000:raise ValueError('Imagen de resolución demasiado grande: revisión manual.')
            if getattr(im,'n_frames',1)>1:raise ValueError('Imagen animada: requiere revisión manual de la secuencia.')
            im=ImageOps.exif_transpose(im).convert('RGB').resize((224,224),Image.Resampling.BILINEAR)
            a=(np.asarray(im,dtype=np.float32)/255.0-0.5)/0.5
            a=np.expand_dims(np.transpose(a,(2,0,1)),0).copy()
        logits=np.asarray(session.run(None,{input_name:a})[0],dtype=np.float64).reshape(-1)
        if logits.shape!=(2,) or not np.isfinite(logits).all():raise ValueError('Salida inválida.')
        p=np.exp(logits-logits.max());return float(p[1]/p.sum())
    frames=0;maximum=0.0
    if request['mime'].startswith('image/'):
        maximum=score(source);frames=1
    elif request['mime'].startswith('video/'):
        ffmpeg=request.get('ffmpeg') or shutil.which('ffmpeg')
        if not ffmpeg:raise ValueError('FFmpeg no disponible.')
        ffmpeg=Path(ffmpeg).resolve()
        probe=ffmpeg.with_name('ffprobe'+ffmpeg.suffix)
        if not probe.is_file():raise ValueError('FFprobe no disponible junto a FFmpeg.')
        p=subprocess.run([str(probe),'-v','error','-protocol_whitelist','file,pipe','-show_entries','format=duration:stream=codec_type,width,height','-of','json',str(source)],capture_output=True,text=True,timeout=10)
        if p.returncode:raise ValueError('No se pudo leer la duración del video.')
        info=json.loads(p.stdout);streams=[s for s in info.get('streams',[]) if s.get('codec_type')=='video']
        if len(streams)!=1 or streams[0].get('width',0)*streams[0].get('height',0)>8_294_400:raise ValueError('Video con varias pistas o resolución superior a 4K: revisión manual.')
        duration=float(info['format']['duration'])
        if not math.isfinite(duration) or duration<=0 or duration>MAX_SECONDS:raise ValueError('Video de más de 120 segundos o duración inválida: revisión manual.')
        with tempfile.TemporaryDirectory(prefix='proheat_frames_') as temp:
            out=Path(temp)
            # One frame per second, including first and last; never just the preview.
            base=[str(ffmpeg),'-nostdin','-hide_banner','-loglevel','error','-threads','1','-protocol_whitelist','file,pipe']
            p=subprocess.run(base+['-i',str(source),'-an','-vf','fps=1,scale=224:224','-frames:v','120',str(out/'frame-%03d.png')],capture_output=True,timeout=35)
            if p.returncode:raise ValueError('No se pudo extraer la secuencia del video.')
            for n,at in enumerate((0,max(0,duration-0.1))):
                p=subprocess.run(base+['-ss',str(at),'-i',str(source),'-an','-frames:v','1','-vf','scale=224:224',str(out/f'edge-{n}.png')],capture_output=True,timeout=15)
                if p.returncode or not (out/f'edge-{n}.png').is_file():raise ValueError('No se pudo comprobar el inicio o final del video.')
            paths=sorted(out.glob('*.png'))
            if not paths:raise ValueError('Video sin fotogramas.')
            for path in paths:
                maximum=max(maximum,score(path));frames+=1
    else:raise ValueError('Formato no compatible.')
    return {'outcome':'review' if maximum>=THRESHOLD else 'approved','score':maximum,'frames':frames,'model':MODEL_ID,
            'reason':'Posible contenido sexual: revisión humana necesaria.' if maximum>=THRESHOLD else 'Sin señal por encima del umbral en las imágenes analizadas.'}

if __name__=='__main__':
    try:result=main(json.loads(sys.stdin.read(8192)))
    except ValueError as e:result={'outcome':'review','reason':str(e),'score':None,'frames':0,'model':MODEL_ID}
    except OSError:result={'outcome':'review','reason':'Archivo no válido o no disponible: revisión manual.','score':None,'frames':0,'model':MODEL_ID}
    except Exception:raise SystemExit(1)
    print(json.dumps(result,allow_nan=False))
