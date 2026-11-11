"""Provision isolated CS147 resources. Secrets stay in ignored local state."""
import json,secrets,os
from pathlib import Path
from inspect_coolify import api
path=Path('.secrets/deployment.json');path.parent.mkdir(mode=0o700,exist_ok=True)
state=json.loads(path.read_text()) if path.exists() else {'password':secrets.token_hex(24),'session':secrets.token_hex(32),'pepper':secrets.token_hex(32)}
def save():
    path.write_text(json.dumps(state));path.chmod(0o600)
save()
if 'project' not in state:
    state['project']=api('projects','POST',{'name':'CS147 Dashboard'})['uuid'];save()
common={'project_uuid':state['project'],'environment_name':'production','server_uuid':'qd6at0pkjdbcefaa3z15onu5','destination_uuid':'vo0o44zasrdmixik3g6e46bc'}
if 'database' not in state:
    state['database']=api('databases/postgresql','POST',{**common,'name':'cs147-postgres','image':'postgres:17-alpine','postgres_user':'dashboard','postgres_password':state['password'],'postgres_db':'dashboard','is_public':False,'instant_deploy':True})['uuid'];save()
if 'application' not in state:
    state['application']=api('applications/private-github-app','POST',{**common,'name':'cs147-dashboard','github_app_uuid':'nu0te9guqixnjsasduckd8ww','git_repository':'gdodge0/cs147-group6','git_branch':'main','build_pack':'dockerfile','dockerfile_location':'/Dockerfile','ports_exposes':'8000','domains':'https://cs147.gdodge.dev','instant_deploy':False,'is_auto_deploy_enabled':False,'health_check_enabled':False,'health_check_path':'/api/health','health_check_port':'8000'})['uuid'];save()
source=api('applications/ac5yeo27nkbyi9jef9kzjaaa/envs')
env={x['key']:x['value'] for x in source if x['key'] in ['GOOGLE_CLIENT_ID','GOOGLE_CLIENT_SECRET'] and not x.get('is_preview')}
env.update(APP_URL='https://cs147.gdodge.dev',DATABASE_URL=f"postgresql+psycopg://dashboard:{state['password']}@{state['database']}:5432/dashboard",SESSION_SECRET=state['session'],API_KEY_SECRET=state['pepper'])
api('applications/'+state['application']+'/envs/bulk','PATCH',{'data':[{'key':k,'value':v,'is_runtime':True,'is_buildtime':False,'is_preview':False,'is_literal':True} for k,v in env.items()]})
print('Provisioned application',state['application'],'database',state['database'])
