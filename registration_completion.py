"""Complete only identities created by a recorded, authenticated registration."""
import json
import re
import sqlite3
from datetime import datetime, timezone
from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, StrictInt

class RegistrationCompletionIn(BaseModel):
    operation_id: str
    proheat_user_id: str
    quinielas_user_id: StrictInt
    email: str

def complete_registration(conn, payload):
    if not re.fullmatch(r'phreg_[a-f0-9]{32}', payload.operation_id) or payload.quinielas_user_id <= 0:
        raise HTTPException(400, 'Operacion de registro invalida.')
    email = payload.email.strip().lower()
    if not email or not payload.proheat_user_id:
        raise HTTPException(400, 'Identidad de registro incompleta.')
    try:
        conn.execute('BEGIN IMMEDIATE')
        row = conn.execute('''SELECT r.user_id,r.email,u.email,u.status
            FROM registration_operations r JOIN users u ON u.user_id=r.user_id
            WHERE r.operation_id=?''', (payload.operation_id,)).fetchone()
        if not row or row[0] != payload.proheat_user_id or any(str(v).strip().lower() != email for v in (row[1],row[2])) or row[3] != 'active':
            raise HTTPException(409, 'La identidad no coincide con el registro central verificado.')
        links = conn.execute('''SELECT proheat_user_id,quinielas_user_id,verified_email
            FROM identity_links WHERE proheat_user_id=? OR quinielas_user_id=?''',
            (payload.proheat_user_id,payload.quinielas_user_id)).fetchall()
        if links and (len(links) != 1 or links[0][0] != payload.proheat_user_id or links[0][1] != payload.quinielas_user_id or str(links[0][2]).strip().lower() != email):
            raise HTTPException(409, 'Existe un vinculo distinto. Se requiere revision verificada.')
        created = not links
        if created:
            conn.execute('''INSERT INTO identity_links(proheat_user_id,quinielas_user_id,verified_email,verification_method)
                VALUES (?,?,?,?)''', (payload.proheat_user_id,payload.quinielas_user_id,email,'unified_registration:'+payload.operation_id))
            conn.execute('''INSERT INTO admin_logs(admin_user_id,action,target_user_id,details,created_at)
                VALUES (?,?,?,?,?)''', ('system_registration','complete_registration_identity',payload.proheat_user_id,
                json.dumps({'operation_id':payload.operation_id,'quinielas_user_id':payload.quinielas_user_id}),datetime.now(timezone.utc).isoformat()))
        conn.commit()
        return {'linked':True,'created':created,'proheat_user_id':payload.proheat_user_id,'quinielas_user_id':payload.quinielas_user_id}
    except sqlite3.IntegrityError:
        conn.rollback()
        raise HTTPException(409, 'La vinculacion requiere revision; no se reasignaron cuentas.')
    except Exception:
        conn.rollback()
        raise

def register_registration_completion_routes(app, db_connect):
    router = APIRouter()
    @router.post('/auth/internal/complete-registration', include_in_schema=False)
    def complete(payload: RegistrationCompletionIn, x_proheat_service_key: str | None = Header(None)):
        from central_identity import validate_service_key
        validate_service_key(x_proheat_service_key)
        conn = db_connect()
        try:
            return complete_registration(conn,payload)
        finally:
            conn.close()
    app.include_router(router)
