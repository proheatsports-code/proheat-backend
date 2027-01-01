"""Public PWA entry points; existing authentication and APIs are unchanged."""
from pathlib import Path
from fastapi.responses import FileResponse, RedirectResponse

CSP="default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self' https://backend-production-3cdc2.up.railway.app; object-src 'none'; base-uri 'self'; frame-ancestors 'self'; worker-src 'self'; manifest-src 'self'"

def install(app,static_dir):
    root=Path(static_dir)/'proheat-app'
    @app.get('/app',include_in_schema=False)
    def mobile_redirect():
        return RedirectResponse('/app/',status_code=307)
    @app.get('/app/',include_in_schema=False)
    def mobile_home():
        return FileResponse(root/'home.html',media_type='text/html',headers={'Cache-Control':'no-store','Content-Security-Policy':CSP,'X-Content-Type-Options':'nosniff'})
    @app.get('/proheat-app.webmanifest',include_in_schema=False)
    def mobile_manifest():
        return FileResponse(root/'app.webmanifest',media_type='application/manifest+json',headers={'Cache-Control':'no-cache','X-Content-Type-Options':'nosniff'})
    @app.get('/proheat-app-sw.js',include_in_schema=False)
    def mobile_worker():
        return FileResponse(root/'sw.js',media_type='application/javascript',headers={'Cache-Control':'no-cache','Service-Worker-Allowed':'/','X-Content-Type-Options':'nosniff'})
