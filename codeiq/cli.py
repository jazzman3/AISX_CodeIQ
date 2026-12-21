import argparse,json,os,subprocess
from pathlib import Path
import httpx
from .models import validate_path,Ingest
from .sandbox import evaluate
from .github import Publisher
def snapshot(repo,name,classification,github_repo=None,base_branch=None,use_gitpython=False):
    root=Path(repo).resolve()
    if use_gitpython:
        from git import Repo
        sha=Repo(root).head.commit.hexsha
    else:sha=subprocess.check_output(['git','-C',str(root),'rev-parse','--verify','HEAD^{commit}'],timeout=10).decode().strip()
    # Read committed blobs only. Do not checkout, execute hooks, follow symlinks or fetch.
    raw=subprocess.check_output(['git','-C',str(root),'ls-tree','-rlz',sha],timeout=30)
    files=[];skipped=0;size=0
    for row in raw.split(b'\0'):
        if not row:continue
        meta,path=row.split(b'\t',1);mode,kind,blob,n=meta.decode().split();path=path.decode('utf-8','strict')
        try:validate_path(path)
        except ValueError:skipped+=1;continue
        if mode not in ('100644','100755') or kind!='blob' or int(n)>100000:skipped+=1;continue
        try:content=subprocess.check_output(['git','-C',str(root),'cat-file','blob',blob],timeout=10).decode('utf-8')
        except UnicodeDecodeError:skipped+=1;continue
        if '\0' in content:skipped+=1;continue
        size+=len(content.encode())
        if size>2_000_000 or len(files)>=500:raise ValueError('Snapshot budget exceeded; use smaller reviewed repo/scope')
        files.append({'path':path,'content':content})
    data={'name':name,'classification':classification,'base_sha':sha,'github_repo':github_repo,'base_branch':base_branch,'files':files}
    return Ingest.model_validate(data).model_dump(),skipped
def main():
    p=argparse.ArgumentParser();p.add_argument('--url',default=os.getenv('CODEIQ_URL','http://127.0.0.1:8000'));sub=p.add_subparsers(dest='cmd',required=True)
    s=sub.add_parser('ingest');s.add_argument('repo');s.add_argument('--name',required=True);s.add_argument('--classification',choices=['public','synthetic'],required=True);s.add_argument('--github-repo');s.add_argument('--base-branch');s.add_argument('--gitpython',action='store_true')
    s=sub.add_parser('test');s.add_argument('proposal');s.add_argument('--image',required=True);s.add_argument('--execute',action='store_true')
    s=sub.add_parser('publish');s.add_argument('proposal');s.add_argument('--target',required=True);s.add_argument('--confirm-draft-pr',action='store_true')
    a=p.parse_args();token=os.environ['CODEIQ_API_TOKEN']
    with httpx.Client(base_url=a.url,headers={'Authorization':'Bearer '+token},timeout=90,follow_redirects=False,trust_env=False) as c:
        if a.cmd=='ingest':
            payload,skipped=snapshot(a.repo,a.name,a.classification,a.github_repo,a.base_branch,a.gitpython);r=c.post('/v1/repos',json=payload);r.raise_for_status();print(json.dumps({'snapshot':r.json(),'skipped':skipped},indent=2))
        elif a.cmd=='test':
            r=c.get('/v1/proposals/'+a.proposal+'/bundle');r.raise_for_status();e=evaluate(r.json(),a.image,a.execute);r=c.post('/v1/proposals/'+a.proposal+'/evidence',json=e);r.raise_for_status();print(json.dumps({'id':a.proposal,'status':r.json()['status'],'baseline_exit':e['baseline_exit'],'candidate_exit':e['candidate_exit']},indent=2))
        else:
            if not a.confirm_draft_pr:raise ValueError('Confirm draft PR explicitly')
            r=c.get('/v1/proposals/'+a.proposal+'/bundle');r.raise_for_status()
            publisher=Publisher(os.environ['GITHUB_TOKEN'])
            try:out=publisher.publish(r.json(),a.target,True);print(json.dumps({'url':out['html_url'],'number':out['number']},indent=2))
            finally:publisher.client.close()
if __name__=='__main__':main()
