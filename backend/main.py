import os, secrets, hashlib, hmac, time, math
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from typing import Annotated
from fastapi import FastAPI, Request, HTTPException, Response, Depends
from fastapi.responses import RedirectResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from authlib.integrations.starlette_client import OAuth
from sqlalchemy import create_engine, Column, Integer, String, Float, JSON, select, delete, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Session
from pydantic import BaseModel, ConfigDict, Field

URL=os.environ.get('APP_URL','http://localhost:8000')
SECRET=os.environ['SESSION_SECRET']
PEPPER=os.environ['API_KEY_SECRET']
ADMIN='gdodge@uci.edu'
engine=create_engine(os.environ['DATABASE_URL'])
class Base(DeclarativeBase): pass
class User(Base):
    __tablename__='users'
    email=Column(String,primary_key=True)
    subject=Column(String,unique=True,nullable=True)
class Login(Base):
    __tablename__='sessions'
    token=Column(String,primary_key=True)
    email=Column(String)
    expires=Column(Float)
    csrf=Column(String)
class Key(Base):
    __tablename__='api_keys'
    id=Column(Integer,primary_key=True)
    label=Column(String)
    digest=Column(String,unique=True)
    creator=Column(String)
    created=Column(Float)
    last_used=Column(Float,nullable=True)
    revoked=Column(Integer,default=0)
class Event(Base):
    __tablename__='events'
    id=Column(Integer,primary_key=True)
    sample_id=Column(String(64),unique=True)
    uptime_s=Column(Integer)
    received=Column(Float,index=True)
    measured=Column(Float,index=True)
    temp=Column(Float,nullable=True)
    humidity=Column(Float,nullable=True)
    settings=Column(JSON,nullable=True)
    key_id=Column(Integer)

@asynccontextmanager
async def lifespan(app):
    with Session(engine) as db:
        if not db.get(User,ADMIN): db.add(User(email=ADMIN)); db.commit()
    yield
app=FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
app.add_middleware(SessionMiddleware,secret_key=SECRET,https_only=URL.startswith('https'),same_site='lax',max_age=600)
@app.middleware('http')
async def private_responses(request,call_next):
    response=await call_next(request)
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control']='no-store'
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['Referrer-Policy']='same-origin'
    return response
oauth=OAuth()
oauth.register('google',client_id=os.getenv('GOOGLE_CLIENT_ID'),client_secret=os.getenv('GOOGLE_CLIENT_SECRET'),server_metadata_url='https://accounts.google.com/.well-known/openid-configuration',client_kwargs={'scope':'openid email'})
def digest(value): return hmac.new(PEPPER.encode(),value.encode(),hashlib.sha256).hexdigest()
def db_session():
    with Session(engine) as db: yield db
def fail(code): raise HTTPException(code)
def identity(request:Request,db=Depends(db_session)):
    token=request.cookies.get('sid','')
    login=db.get(Login,hashlib.sha256(token.encode()).hexdigest())
    if not login or login.expires<time.time() or not db.get(User,login.email): fail(401)
    if request.method not in ('GET','HEAD'):
        if request.headers.get('origin')!=URL or not secrets.compare_digest(request.headers.get('x-csrf-token',''),login.csrf): fail(403)
    return login
def admin(login=Depends(identity)):
    if login.email!=ADMIN: fail(403)
    return login
@app.get('/api/health')
def health(db=Depends(db_session)):
    db.execute(select(User.email).limit(1)); return {'ok':True}
@app.get('/api/auth/login')
async def login(request:Request):
    return await oauth.google.authorize_redirect(request,URL+'/api/auth/callback',hd='uci.edu')
@app.get('/api/auth/callback')
async def callback(request:Request,db=Depends(db_session)):
    try: info=(await oauth.google.authorize_access_token(request))['userinfo']
    except Exception: return RedirectResponse('/?error=signin',303)
    email=info.get('email','').lower()
    user=db.get(User,email)
    if not info.get('email_verified') or not email.endswith('@uci.edu') or not user or not info.get('sub'): return RedirectResponse('/?error=denied',303)
    if user.subject and user.subject!=info['sub']: fail(403)
    user.subject=info['sub']; token=secrets.token_urlsafe(32)
    db.add(Login(token=hashlib.sha256(token.encode()).hexdigest(),email=email,expires=time.time()+28800,csrf=secrets.token_urlsafe(32))); db.commit()
    request.session.clear()
    response=RedirectResponse('/',303); response.set_cookie('sid',token,secure=URL.startswith('https'),httponly=True,samesite='lax',max_age=28800)
    return response
@app.get('/api/session')
def session(login=Depends(identity)): return {'email':login.email,'admin':login.email==ADMIN,'csrf':login.csrf}
@app.post('/api/auth/logout')
def logout(login=Depends(identity),db=Depends(db_session)):
    db.execute(delete(Login).where(Login.token==login.token)); db.commit(); return {'ok':True}
class Settings(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False,strict=True)
    print_speed_modifier:float|None=None
    bed_temp_modifier:float|None=None
    nozzle_temp_modifier:float|None=None
class Reading(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False,strict=True)
    sample_id:Annotated[str,Field(pattern=r"^[0-9a-f]{12}/[1-9][0-9]{0,9}/[1-9][0-9]{0,9}$")]|None=None
    uptime_s:Annotated[int,Field(ge=0,le=2147483647)]|None=None
    ts:Annotated[int,Field(ge=0,le=253402300799)]|None=None
    temp:float|None=None
    humidity:Annotated[float,Field(ge=0,le=100)]|None=None
    suggested_settings:Settings|None=None
def sensor_key(request:Request,db=Depends(db_session)):
    raw=request.headers.get('x-api-key','')
    key=db.scalar(select(Key).where(Key.digest==digest(raw),Key.revoked==0)) if raw else None
    if not key: fail(401)
    return key
@app.post('/api/v1/sensor')
def ingest(body:Reading,response:Response,key=Depends(sensor_key),db=Depends(db_session)):
    if (body.sample_id is None) != (body.uptime_s is None):
        fail(422)
    now = time.time()
    values = dict(temp=body.temp, humidity=body.humidity, uptime_s=body.uptime_s,
                  settings=body.suggested_settings.model_dump() if body.suggested_settings else None,
                  measured=body.ts if body.sample_id or body.ts is not None else now)
    key.last_used = now
    db.add(Event(received=now, key_id=key.id, sample_id=body.sample_id, **values))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        if not body.sample_id:
            raise
        previous = db.scalar(select(Event).where(Event.sample_id == body.sample_id))
        if previous is None:
            raise
        if any(getattr(previous, name) != value for name, value in values.items()):
            fail(409)
    if body.sample_id:
        response.headers['X-Sample-Id'] = body.sample_id
    return {'ok': True, 'sample_id': body.sample_id} if body.sample_id else {'ok': True}
@app.get('/api/v1/garage/temperature')
def garage_temperature(request: Request, db=Depends(db_session)):
    token = os.environ.get('GARAGE_READ_TOKEN')
    if not token:
        fail(503)
    scheme, _, supplied = request.headers.get('authorization', '').partition(' ')
    if scheme.lower() != 'bearer' or not secrets.compare_digest(supplied.encode(), token.encode()):
        fail(401)
    latest = db.scalar(
        select(Event).where(
            Event.sample_id.startswith('500a6be9bfb4/'),
            Event.temp.is_not(None),
            Event.measured <= time.time(),
        ).order_by(Event.measured.desc(), Event.id.desc()).limit(1)
    )
    if latest is None:
        return Response(status_code=204)
    return {'sample_id': latest.sample_id, 'ts': latest.measured, 'temp': latest.temp}

@app.get('/api/v1/dashboard')
def dashboard(request:Request,login=Depends(identity),db=Depends(db_session)):
    try:
        start=float(request.query_params['from']); end=float(request.query_params['to'])
        if not math.isfinite(start+end) or start>=end: raise ValueError()
    except (KeyError,ValueError): fail(422)
    latest=db.scalar(select(Event).where(Event.measured.is_not(None),Event.temp.is_not(None)).order_by(Event.measured.desc(),Event.id.desc()).limit(1))
    latest_humidity=db.scalar(select(Event).where(Event.measured.is_not(None),Event.humidity.is_not(None)).order_by(Event.measured.desc(),Event.id.desc()).limit(1))
    contact=db.scalar(select(Event.received).order_by(Event.received.desc()).limit(1))
    width=max((end-start)/1000,1)
    bucket=func.floor((Event.measured-start)/width)
    rows=db.execute(select(bucket,func.avg(Event.temp),func.count(Event.temp)).where(Event.measured>=start,Event.measured<end).group_by(bucket).order_by(bucket)).all()
    points=[{'ts':start+i*width,'temp':value,'count':count} for i,value,count in rows]
    return {'temp':latest.temp if latest else None,'ts':latest.measured if latest else None,'humidity':latest_humidity.humidity if latest_humidity else None,'humidity_ts':latest_humidity.measured if latest_humidity else None,'last_contact':contact,'points':points}
class KeyInput(BaseModel):
    label:str=Field(min_length=1,max_length=80)
    value:str|None=None
@app.get('/api/keys')
def keys(login=Depends(identity),db=Depends(db_session)):
    return [{k:getattr(x,k) for k in ('id','label','creator','created','last_used','revoked')} for x in db.scalars(select(Key).order_by(Key.id.desc()))]
@app.post('/api/keys')
def create_key(body:KeyInput,login=Depends(identity),db=Depends(db_session)):
    raw=body.value if body.value is not None else secrets.token_urlsafe(32)
    if not 16<=len(raw)<=256 or any(ord(c)<33 or ord(c)>126 for c in raw): fail(422)
    if db.scalar(select(Key.id).where(Key.digest==digest(raw))): fail(409)
    db.add(Key(label=body.label,digest=digest(raw),creator=login.email,created=time.time())); db.commit()
    return {'key':raw if body.value is None else None}
@app.delete('/api/keys/{key_id}')
def revoke(key_id:int,login=Depends(identity),db=Depends(db_session)):
    key=db.get(Key,key_id)
    if not key: fail(404)
    key.revoked=1; db.commit(); return {'ok':True}
@app.get('/api/users')
def users(login=Depends(admin),db=Depends(db_session)): return list(db.scalars(select(User.email)))
class UserInput(BaseModel): email:str
@app.post('/api/users')
def add_user(body:UserInput,login=Depends(admin),db=Depends(db_session)):
    email=body.email.strip().lower()
    if email.count('@')!=1 or not email.endswith('@uci.edu') or not email.split('@')[0] or any(c.isspace() for c in email): fail(422)
    if not db.get(User,email): db.add(User(email=email)); db.commit()
    return {'ok':True}
@app.delete('/api/users/{email}')
def remove_user(email:str,login=Depends(admin),db=Depends(db_session)):
    if email==ADMIN: fail(403)
    db.execute(delete(User).where(User.email==email)); db.execute(delete(Login).where(Login.email==email))
    for key in db.scalars(select(Key).where(Key.creator==email)): key.revoked=1
    db.commit(); return {'ok':True}
if os.path.isdir('static'):
    app.mount('/assets',StaticFiles(directory='static/assets'),name='assets')
    @app.get('/')
    def index(): return FileResponse('static/index.html')
