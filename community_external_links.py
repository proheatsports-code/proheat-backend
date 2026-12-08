"""Enlaces permitidos; sin descargas, scraping ni solicitudes a URLs del usuario."""
import re
from urllib.parse import urlsplit, parse_qs, urlencode
from fastapi import HTTPException

ERROR='Usa el enlace completo de una publicación pública de YouTube, Instagram, Facebook, TikTok o una quiniela ProHeat. Para TikTok abre el enlace corto y copia la dirección completa.'

def normalize(value):
    value=value.strip()
    if not value:return ''
    try:
        u=urlsplit(value)
        if u.scheme!='https' or u.username or u.password or u.port not in (None,443) or '\\' in value or any(ord(c)<33 for c in value):raise ValueError()
        h=(u.hostname or '').lower(); p=u.path; q=parse_qs(u.query)
        if h in {'proheatsports.com','www.proheatsports.com'} and p.startswith('/quinielas/'):
            return 'https://www.proheatsports.com'+p+('?' +u.query if u.query else '')
        if h in {'youtube.com','www.youtube.com','m.youtube.com','youtu.be'}:
            v=p.strip('/') if h=='youtu.be' else q.get('v',[''])[0] if p=='/watch' else p.split('/')[2] if re.fullmatch(r'/(shorts|embed|live)/[\w-]{11}/?',p) else ''
            if re.fullmatch(r'[A-Za-z0-9_-]{11}',v):return 'https://www.youtube.com/watch?'+urlencode({'v':v})
        if h in {'instagram.com','www.instagram.com'}:
            m=re.fullmatch(r'/(p|reel|tv)/([A-Za-z0-9_-]{1,80})/?',p)
            if m:return 'https://www.instagram.com/'+m[1]+'/'+m[2]+'/'
        if h in {'tiktok.com','www.tiktok.com','m.tiktok.com'}:
            m=re.fullmatch(r'/@([A-Za-z0-9_.]{1,64})/(video|photo)/(\d{5,25})/?',p)
            if m:return 'https://www.tiktok.com/@'+m[1]+'/'+m[2]+'/'+m[3]
        if h in {'facebook.com','www.facebook.com','m.facebook.com','web.facebook.com','fb.watch'}:
            if h=='fb.watch':raise ValueError()
            if p in {'/watch','/watch/','/video.php'} and re.fullmatch(r'\d{5,30}',q.get('v',[''])[0]):return 'https://www.facebook.com/watch/?'+urlencode({'v':q['v'][0]})
            if re.fullmatch(r'/(?:[A-Za-z0-9_.-]+/)?(?:videos|posts|reel)/[A-Za-z0-9_.-]{1,120}/?',p):return 'https://www.facebook.com'+p
            if p in {'/photo','/photo.php','/permalink.php','/story.php'} and (q.get('fbid') or q.get('story_fbid')) and all(re.fullmatch(r'[A-Za-z0-9_.-]{1,120}',v[0]) for k,v in q.items() if k in {'fbid','story_fbid','id','set'}):
                return 'https://www.facebook.com'+p+'?'+urlencode({k:v[0] for k,v in q.items() if k in {'fbid','story_fbid','id','set'}})
    except (ValueError,IndexError):pass
    raise HTTPException(422,ERROR)

def from_content(content):
    matches=re.findall(r'https://[^\s<>]+',content)
    if len(matches)!=1:return ''
    try:return normalize(matches[0].rstrip('.,;)'))
    except HTTPException:return ''
