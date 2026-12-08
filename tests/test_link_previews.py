import io,inspect,tempfile,unittest,subprocess,shutil,os
from pathlib import Path
from html.parser import HTMLParser
from unittest.mock import patch
from PIL import Image
from test_creator_payments import env,Environment
from test_public_sharing import post,url
import community_link_previews as previews
class Tags(HTMLParser):
    def __init__(self,text):super().__init__();self.tags={};self.feed(text)
    def handle_starttag(self,t,attrs):
        d=dict(attrs)
        if t=='meta':self.tags[d.get('property',d.get('name'))]=d.get('content')
def upload(e,data,mime,name):
    r=e[0].post('/api/community/media',headers={'Authorization':'Bearer owner'},data={'purpose':'post'},files={'file':(name,data,mime)});assert r.status_code==200,r.text;return r.json()['id']
def photo(e,size=(300,600),**kwargs):
    b=io.BytesIO();Image.new('RGB',size,'red').save(b,'PNG');return post(e,media_id=upload(e,b.getvalue(),'image/png','portrait.png'),**kwargs)
def preview(e,pid):return e[0].get(url(pid)+'/preview.jpg')
def test_image_metadata_and_portrait(env):
    pid=photo(env);html=env[0].get('/comunidad/publicacion/'+str(pid));t=Tags(html.text).tags
    assert t['og:image'].endswith(f'/{pid}/preview.jpg') and t['og:image'].startswith('http://testserver/')
    assert t['og:image:width']=='1200' and t['og:image:height']=='630';assert '@@' not in html.text
    r=preview(env,pid);assert r.status_code==200 and r.headers['content-type']=='image/jpeg' and r.headers['cache-control']=='no-store'
    im=Image.open(io.BytesIO(r.content));assert im.size==(1200,630);assert im.getpixel((600,315))[0]>240;assert im.getpixel((40,315))[0]<50
    assert b'Exif' not in r.content
    assert 'Vista previa para compartir' in env[0].get(f'/comunidad/publicacion/{pid}?preview=1').text

def test_private_unknown_and_no_media_generic(env):
    pid=photo(env,channel_id=1,content='PRIVADO SECRETO')
    text=env[0].get(f'/comunidad/publicacion/{pid}?preview=1').text;t=Tags(text).tags
    assert t['og:image'].endswith('/shared/preview-default.jpg') and 'PRIVADO SECRETO' not in text and 'owner en' not in text
    assert preview(env,pid).status_code==404 and preview(env,99999).status_code==404
    public=post(env,'Solo texto');assert Tags(env[0].get(f'/comunidad/publicacion/{public}').text).tags['og:image'].endswith('/preview-default.jpg')
    assert env[0].get('/api/community/shared/preview-default.jpg').status_code==200

def test_cached_cover_revoked_by_privacy_and_moderation(env):
    pid=photo(env);assert preview(env,pid).status_code==200
    with env[1]() as c:c.execute('INSERT INTO community_post_channels VALUES (?,1)',(pid,))
    assert preview(env,pid).status_code==404
    with env[1]() as c:c.execute('DELETE FROM community_post_channels WHERE post_id=?',(pid,));c.execute('UPDATE community_posts SET hidden=1 WHERE id=?',(pid,))
    assert preview(env,pid).status_code==404
    with env[1]() as c:c.execute('UPDATE community_posts SET hidden=0,deleted=1 WHERE id=?',(pid,))
    assert preview(env,pid).status_code==404

def test_production_origin_and_escaping(env,monkeypatch):
    pid=post(env,'@@PREVIEW@@ "><script>bad</script>');r=env[0].get(f'/comunidad/publicacion/{pid}',headers={'host':'attacker.invalid'})
    t=Tags(r.text).tags;assert t['og:url']==f'https://www.proheatsports.com/comunidad/publicacion/{pid}';assert t['og:description']=='@@PREVIEW@@ "><script>bad</script>';assert '<script>bad</script>' not in r.text
    monkeypatch.setenv('PROHEAT_PUBLIC_BASE_URL','https://preview.example.com');t=Tags(env[0].get(f'/comunidad/publicacion/{pid}',headers={'host':'attacker.invalid'}).text).tags;assert t['og:image'].startswith('https://preview.example.com/')
    monkeypatch.setenv('PROHEAT_PUBLIC_BASE_URL','https://user:password@example.com');assert env[0].get(f'/comunidad/publicacion/{pid}',headers={'host':'attacker.invalid'}).status_code==503

def test_video_real_frame(env):
    exe=shutil.which('ffmpeg');assert exe,'Real frame test requires installed FFmpeg.'
    with tempfile.TemporaryDirectory() as tmp:
        file=Path(tmp)/'video.mp4';subprocess.run([exe,'-nostdin','-hide_banner','-loglevel','error','-f','lavfi','-i','color=c=blue:s=160x90:d=0.3','-c:v','libx264','-threads','1','-pix_fmt','yuv420p',str(file)],check=True)
        pid=post(env,media_id=upload(env,file.read_bytes(),'video/mp4','clip.mp4'))
    r=preview(env,pid);assert r.status_code==200
    im=Image.open(io.BytesIO(r.content));assert im.size==(1200,630);assert im.getpixel((250,315))[2]>200 # Actual blue frame outside play symbol.
    assert not list(Path(os.getenv('PROHEAT_COMMUNITY_MEDIA_DIR','/not-present')).glob('*.jpg'))

def test_video_missing_decoder_corrupt_video_and_image(env):
    for data,mime,name in [(b'\0\0\0\x18ftyp'+b'broken','video/mp4','clip.mp4'),(b'\x89PNG\r\n\x1a\n'+b'broken','image/png','pic.png')]:
        pid=post(env,media_id=upload(env,data,mime,name))
        with patch.object(previews,'video_executable',return_value=None):r=preview(env,pid)
        assert r.status_code==200 and Image.open(io.BytesIO(r.content)).size==(1200,630)
    # FFmpeg failure is non-fatal, including a timeout.
    previews._cache.clear()
    pid=post(env,media_id=upload(env,b'\0\0\0\x18ftyp'+b'bad','video/mp4','clip.mp4'))
    with patch.object(previews,'video_executable',return_value='/decoder'),patch.object(previews.subprocess,'run',side_effect=subprocess.TimeoutExpired('ffmpeg',8)):
        assert preview(env,pid).status_code==200

def test_path_ownership_and_feature_flag(env,monkeypatch):
    pid=photo(env)
    with env[1]() as c:
        mid=c.execute('SELECT media_id FROM community_posts WHERE id=?',(pid,)).fetchone()[0];c.execute("UPDATE community_media SET user_id='buyer' WHERE id=?",(mid,))
    # Another user's file must not be used; a generic card is safe.
    assert preview(env,pid).status_code==200
    with env[1]() as c:c.execute("UPDATE community_media SET user_id='owner',filename='../outside.png' WHERE id=?",(mid,))
    assert preview(env,pid).status_code==404
    monkeypatch.setenv('PROHEAT_COMMUNITY_ENABLED','false');assert preview(env,pid).status_code==404;assert env[0].get('/api/community/shared/preview-default.jpg').status_code==404

def load_tests(loader,tests,pattern):
    suite=unittest.TestSuite()
    for name,fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            def run(fn=fn):
                patcher=Environment()
                try:
                    with tempfile.TemporaryDirectory() as temp:
                        with env(Path(temp),patcher) as e:
                            args={'env':e}
                            if 'monkeypatch' in inspect.signature(fn).parameters:args['monkeypatch']=patcher
                            fn(**args)
                finally:patcher.restore()
            suite.addTest(unittest.FunctionTestCase(run,description=name))
    return suite
if __name__=='__main__':unittest.main()
