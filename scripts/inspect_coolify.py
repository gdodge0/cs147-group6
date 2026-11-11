import json,urllib.request
from pathlib import Path
BASE='https://coolify.internal.gdodge.dev/api/v1/'
def api(path,method='GET',body=None):
    key=Path.home().joinpath('Documents/coolify/key.txt').read_text().strip()
    req=urllib.request.Request(BASE+path,method=method,headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'},data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req,timeout=30) as r:return json.load(r)
