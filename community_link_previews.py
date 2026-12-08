"""Open Graph images; all post previews use the same public-access gate as media."""
import hashlib
import io
import os
import shutil
import subprocess
import threading
from collections import OrderedDict
from pathlib import Path
from urllib.parse import urlsplit
from fastapi import HTTPException,Request
from fastapi.responses import Response
from PIL import Image,ImageDraw,ImageFont,ImageOps,UnidentifiedImageError

WIDTH,HEIGHT=1200,630
_cache=OrderedDict()
_lock=threading.Lock()
_video_slot=threading.Semaphore(1)

def origin(request):
    # Local trials must never advertise a production URL containing a trial post ID.
    hostname=request.url.hostname or ''
    if hostname in {'127.0.0.1','localhost','testserver','::1'}:return str(request.base_url).rstrip('/')
    configured=os.getenv('PROHEAT_PUBLIC_BASE_URL','https://www.proheatsports.com').strip().rstrip('/')
    parsed=urlsplit(configured)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.path or parsed.query or parsed.fragment:
        raise HTTPException(503,'La dirección pública de ProHeat requiere revisión.')
    return configured

def font(size):
    for name in ['DejaVuSans-Bold.ttf','C:/Windows/Fonts/arialbd.ttf','Arial.ttf']:
        try:return ImageFont.truetype(name,size)
        except OSError:pass
    return ImageFont.load_default()

def card(video=False):
    img=Image.new('RGB',(WIDTH,HEIGHT),'#10151c');d=ImageDraw.Draw(img)
    d.rectangle((0,0,WIDTH,18),fill='#ff961c')
    d.text((70,140),'PROHEAT',font=font(84),fill='white');d.text((70,250),'CONNECT',font=font(62),fill='#ff961c')
    d.text((70,435),'VIDEO' if video else 'PUBLICACIONES Y COMUNIDAD',font=font(32),fill='#c7d0dd')
    if video:d.polygon([(930,225),(930,385),(1060,305)],fill='#ff961c')
    return img

def video_executable():
    configured=os.getenv('PROHEAT_FFMPEG','').strip()
    if configured:return configured if Path(configured).is_file() else None
    return shutil.which('ffmpeg')

def thumbnail(source,mime):
    if mime.startswith('image/'):
        try:
            with Image.open(source) as img:
                if img.width*img.height>40_000_000:return card()
                img=ImageOps.exif_transpose(img).convert('RGBA')
                # Keep portrait images whole; never crop away the subject.
                thumb=ImageOps.contain(img,(WIDTH,HEIGHT),Image.Resampling.LANCZOS)
                canvas=Image.new('RGB',(WIDTH,HEIGHT),'#10151c')
                canvas.paste(thumb,((WIDTH-thumb.width)//2,(HEIGHT-thumb.height)//2),thumb)
                return canvas
        except (OSError,ValueError,UnidentifiedImageError,Image.DecompressionBombError):return card()
    exe=video_executable()
    if not exe or not _video_slot.acquire(blocking=False):return card(True)
    try:
        result=subprocess.run([exe,'-nostdin','-hide_banner','-loglevel','error','-protocol_whitelist','file,pipe','-threads','1','-i',str(source),'-frames:v','1','-an','-vf','scale=1200:630:force_original_aspect_ratio=decrease','-threads','1','-f','image2pipe','-vcodec','mjpeg','pipe:1'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=8,check=True)
        with Image.open(io.BytesIO(result.stdout)) as frame:
            frame=frame.convert('RGB');canvas=Image.new('RGB',(WIDTH,HEIGHT),'#10151c');canvas.paste(frame,((WIDTH-frame.width)//2,(HEIGHT-frame.height)//2))
        # Distinguish a video cover from an ordinary image.
        d=ImageDraw.Draw(canvas);d.rounded_rectangle((530,245,670,385),radius=24,fill='#ff961c');d.polygon([(580,276),(580,354),(633,315)],fill='#111111')
        return canvas
    except (OSError,subprocess.SubprocessError,ValueError,UnidentifiedImageError):return card(True)
    finally:_video_slot.release()

def jpeg(img):
    out=io.BytesIO();img.save(out,'JPEG',quality=85,optimize=True);return out.getvalue()

def install(app,native,ctx,gate):
    db=ctx['db']
    def image_response(data):return Response(data,media_type='image/jpeg',headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','X-Robots-Tag':'noindex'})
    @app.get('/api/community/shared/preview-default.jpg',include_in_schema=False)
    def default():
        if not ctx['enabled']():raise HTTPException(404)
        return image_response(jpeg(card()))
    @app.get('/api/community/shared/posts/{pid}/preview.jpg',include_in_schema=False)
    def preview(pid:int):
        with db() as c:
            r=gate(c,pid)
            m=c.execute("SELECT filename,mime FROM community_media WHERE id=? AND user_id=? AND purpose='post'",(r['media_id'],r['user_id'])).fetchone() if r['media_id'] else None
        if not m:return image_response(jpeg(card()))
        if m['mime'] not in {'image/png','image/jpeg','image/webp','video/mp4','video/webm'}:raise HTTPException(404)
        source=(ctx['media_dir']/m['filename']).resolve()
        if source.parent!=ctx['media_dir'].resolve() or not source.is_file():raise HTTPException(404)
        stat=source.stat();key=hashlib.sha256(f"{source}:{stat.st_mtime_ns}:{stat.st_size}".encode()).hexdigest()
        with _lock:
            data=_cache.get(key)
            if data:_cache.move_to_end(key)
        if not data:
            data=jpeg(thumbnail(source,m['mime']))
            with _lock:
                _cache[key]=data
                while len(_cache)>16:_cache.popitem(last=False)
        # Check permissions again after decoding or extracting a frame.
        with db() as c:
            current=gate(c,pid)
            if current['media_id']!=r['media_id']:raise HTTPException(404)
        return image_response(data)
