"""Explicit draft PR publication. No service-held GitHub credentials or automatic writes."""
import hashlib,re
from urllib.parse import quote
import httpx
from .sandbox import verify
def git_blob(text):
    b=text.encode();return hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()
class Publisher:
    def __init__(self,token,client=None):
        self.client=client or httpx.Client(base_url='https://api.github.com',headers={'Authorization':'Bearer '+token,'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28'},timeout=20,follow_redirects=False,trust_env=False)
    def call(self,method,path,body=None):
        r=self.client.request(method,path,json=body);r.raise_for_status();return r.json()
    def publish(self,bundle,target,confirm=False):
        if not confirm:raise ValueError('Explicit draft PR publication confirmation required')
        verify(bundle)
        if bundle['status']!='approved' or not bundle['decision'] or not bundle['decision']['approve'] or not bundle['evidence'] or bundle['evidence']['candidate_exit']!=0:raise ValueError('Independent approval and test evidence required')
        repo=bundle['github_repo'];base=bundle['base_branch'];commit=bundle['base_sha']
        if not repo or repo!=target or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+',repo) or not re.fullmatch(r'[0-9a-f]{40}',commit or ''):raise ValueError('Explicit target/commit mismatch')
        if not base or '..' in base or base.startswith('/') or base.endswith('/') or '@{' in base:raise ValueError('Invalid base branch')
        prefix='/repos/'+repo;ref=prefix+'/git/ref/heads/'+quote(base,safe='/')
        if self.call('GET',ref)['object']['sha']!=commit:raise ValueError('Base moved; re-ingest and retest')
        tree=self.call('GET',prefix+'/git/commits/'+commit)['tree']['sha']
        remote=self.call('GET',prefix+'/git/trees/'+tree+'?recursive=1')
        if remote.get('truncated'):raise ValueError('Remote tree truncated')
        entries={e['path']:e for e in remote['tree']}
        for p,content in bundle['files'].items():
            item=entries.get(p)
            if not item or item['type']!='blob' or item['mode'] not in ('100644','100755') or item['sha']!=git_blob(content):raise ValueError('Snapshot differs from approved remote base')
        updates=[]
        for p,content in sorted(bundle['changes'].items()):
            if p not in bundle['files'] and p in entries:raise ValueError('New-file collision')
            updates.append({'path':p,'mode':entries[p]['mode'] if p in entries else '100644','type':'blob','content':content})
        branch='codeiq/'+bundle['id']
        tree_result=self.call('POST',prefix+'/git/trees',{'base_tree':tree,'tree':updates})
        new=self.call('POST',prefix+'/git/commits',{'message':'CodeIQ reviewed change '+bundle['id'],'tree':tree_result['sha'],'parents':[commit]})
        if self.call('GET',ref)['object']['sha']!=commit:raise ValueError('Base moved; no branch created')
        self.call('POST',prefix+'/git/refs',{'ref':'refs/heads/'+branch,'sha':new['sha']})
        # No force update, merge or write to base. A failed PR creation can leave branch; operator inspect.
        return self.call('POST',prefix+'/pulls',{'title':'CodeIQ reviewed change','head':branch,'base':base,'body':'Approved manifest: '+bundle['manifest']+'\nReview independent CI and merge manually.','draft':True})
