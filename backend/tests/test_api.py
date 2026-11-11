import os,time,hashlib
os.environ.setdefault('DATABASE_URL','sqlite:////tmp/cs147-tests.sqlite')
os.environ.setdefault('SESSION_SECRET','test-session-secret-only')
os.environ.setdefault('API_KEY_SECRET','test-key-secret-only')
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from main import app,engine,Base,User,Login,Key,Event,ADMIN
@pytest.fixture()
def client():
    Base.metadata.drop_all(engine);Base.metadata.create_all(engine)
    with TestClient(app) as c:
        with Session(engine) as db:
            db.add(Login(token=hashlib.sha256(b'test').hexdigest(),email=ADMIN,expires=time.time()+1000,csrf='csrf'));db.commit()
        c.cookies.set('sid','test');c.headers.update({'origin':'http://localhost:8000','x-csrf-token':'csrf'})
        yield c

def test_keys_and_ingestion(client):
    key=client.post('/api/keys',json={'label':'ESP32'}).json()['key']
    assert 'key' not in client.get('/api/keys').json()[0]
    headers={'x-api-key':key}
    assert client.post('/api/v1/sensor',json={'ts':100,'temp':75},headers=headers).status_code==200
    for body in [{},{'temp':None},{'suggested_settings':{'bed_temp_modifier':None}}]:
        assert client.post('/api/v1/sensor',json=body,headers=headers).status_code==200
    client.post('/api/v1/sensor',json={'ts':90,'temp':60},headers=headers)
    assert client.get('/api/v1/dashboard?from=0&to=200').json()['temp']==75
    for raw in ['null','[]','{"humidity":101}','{"temp":"75"}']:
        assert client.post('/api/v1/sensor',content=raw,headers={**headers,'content-type':'application/json'}).status_code==422
    assert client.post('/api/v1/sensor',json={}).status_code==401
    client.delete('/api/keys/1')
    assert client.post('/api/v1/sensor',json={},headers=headers).status_code==401

def test_access_and_import(client):
    assert client.post('/api/users',json={'email':'member@uci.edu'}).status_code==200
    imported='arbitrary-key-123456789'
    assert client.post('/api/keys',json={'label':'Imported','value':imported}).json()=={'key':None}
    assert client.post('/api/keys',json={'label':'duplicate','value':imported}).status_code==409
    assert client.delete('/api/users/'+ADMIN).status_code==403
    client.headers['x-csrf-token']='wrong'
    assert client.post('/api/keys',json={'label':'fail'}).status_code==403
    client.cookies.clear()
    assert client.get('/api/v1/dashboard?from=0&to=100').status_code==401
    assert client.get('/api/keys',headers={'x-api-key':imported}).status_code==401

def test_removal_revokes_keys(client):
    client.post('/api/users',json={'email':'member@uci.edu'})
    with Session(engine) as db:
        db.add(Login(token=hashlib.sha256(b'member').hexdigest(),email='member@uci.edu',expires=time.time()+1000,csrf='csrf'));db.commit()
    client.cookies.set('sid','member')
    key=client.post('/api/keys',json={'label':'member key'}).json()['key']
    assert client.get('/api/users').status_code==403
    client.cookies.set('sid','test')
    assert client.delete('/api/users/member@uci.edu').status_code==200
    assert client.post('/api/v1/sensor',json={},headers={'x-api-key':key}).status_code==401
    client.cookies.set('sid','member')
    assert client.get('/api/session').status_code==401

def test_humidity_latest_independent_of_temperature_and_heartbeats(client):
    key=client.post('/api/keys',json={'label':'humidity'}).json()['key']
    headers={'x-api-key':key}
    endpoint='/api/v1/dashboard?from=0&to=500'
    assert client.get(endpoint).json()['humidity'] is None
    for reading in [{'ts':100,'temp':75,'humidity':45}, {'ts':200,'humidity':0}, {'ts':150,'humidity':90}, {'ts':300,'temp':76}, {}]:
        assert client.post('/api/v1/sensor',json=reading,headers=headers).status_code==200
    result=client.get(endpoint).json()
    assert (result['temp'],result['ts'])==(76,300)
    assert (result['humidity'],result['humidity_ts'])==(0,200)
