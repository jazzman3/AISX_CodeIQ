"""Trusted fixture API demonstration; does not execute repository code."""
import os,json
from pathlib import Path
import httpx
def main():
    with httpx.Client(base_url=os.getenv('CODEIQ_URL','http://127.0.0.1:8000'),headers={'Authorization':'Bearer '+os.environ['CODEIQ_API_TOKEN']},timeout=30,trust_env=False) as c:
        files=[{'path':p.name,'content':p.read_text()} for p in Path('examples/demo_repo').glob('*') if p.is_file()]
        r=c.post('/v1/repos',json={'name':'inventory-demo','classification':'synthetic','files':files});r.raise_for_status();repo=r.json()
        review=c.get('/v1/repos/'+repo['id']).json();hits=c.post('/v1/repos/'+repo['id']+'/search',json={'query':'add_item bucket'}).json()
        f=next(f for f in review['analysis']['findings'] if f['auto_fix'])
        r=c.post('/v1/repos/'+repo['id']+'/proposals',json={'finding_id':f['id']});r.raise_for_status()
        print(json.dumps({'snapshot':repo,'review':review,'search':hits,'proposal':r.json()},indent=2))
if __name__=='__main__':main()
