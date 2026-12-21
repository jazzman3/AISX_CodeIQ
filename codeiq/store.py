import json,sqlite3,time,uuid,re,hashlib
from pathlib import Path
from contextlib import contextmanager
from fastapi import HTTPException
from .analysis import analyze,propose,patch_diff,sha
from .models import validate_path
def dump(obj):return json.dumps(obj,sort_keys=True,separators=(',',':'),ensure_ascii=False)
def digest(obj):return hashlib.sha256(dump(obj).encode()).hexdigest()
def uid():return uuid.uuid4().hex
class Store:
    def __init__(self,path):
        self.path=path;Path(path).parent.mkdir(parents=True,exist_ok=True)
        with self.tx() as c:
            c.executescript('''
            CREATE TABLE IF NOT EXISTS repos(id TEXT PRIMARY KEY,tenant TEXT,actor TEXT,name TEXT,classification TEXT,base_sha TEXT,github_repo TEXT,base_branch TEXT,files TEXT,analysis TEXT,digest TEXT,created REAL);
            CREATE INDEX IF NOT EXISTS repos_scope ON repos(tenant,created);
            CREATE VIRTUAL TABLE IF NOT EXISTS chunks USING fts5(repo_id UNINDEXED,path UNINDEXED,start_line UNINDEXED,end_line UNINDEXED,content,tokenize='unicode61');
            CREATE TABLE IF NOT EXISTS proposals(id TEXT PRIMARY KEY,tenant TEXT,repo_id TEXT,actor TEXT,kind TEXT,title TEXT,changes TEXT,manifest TEXT,status TEXT,evidence TEXT,runner TEXT,reviewer TEXT,decision TEXT,created REAL);
            CREATE INDEX IF NOT EXISTS props_scope ON proposals(tenant,created);
            CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,tenant TEXT,actor TEXT,action TEXT,target TEXT,created REAL);
            ''')
    @contextmanager
    def tx(self,write=True):
        c=sqlite3.connect(self.path,timeout=5,isolation_level=None);c.row_factory=sqlite3.Row
        try:
            c.execute('PRAGMA journal_mode=WAL');c.execute('PRAGMA busy_timeout=5000');c.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
            yield c;c.commit()
        except BaseException:c.rollback();raise
        finally:c.close()
    def audit(self,c,i,action,target):c.execute('INSERT INTO audit(tenant,actor,action,target,created) VALUES(?,?,?,?,?)',(i.tenant,i.actor,action,target,time.time()))
    def repo(self,c,tenant,rid):
        row=c.execute('SELECT * FROM repos WHERE tenant=? AND id=?',(tenant,rid)).fetchone()
        if not row:raise HTTPException(404,'Snapshot not found')
        return dict(row)
    def prop(self,c,tenant,pid):
        row=c.execute('SELECT * FROM proposals WHERE tenant=? AND id=?',(tenant,pid)).fetchone()
        if not row:raise HTTPException(404,'Proposal not found')
        p=dict(row)
        for k in ('changes','evidence','decision'):
            if p[k] is not None:p[k]=json.loads(p[k])
        return p
    def ingest(self,i,r):
        files={f.path:f.content for f in r.files};analysis=analyze(files);rid=uid();d=digest(files)
        chunks=[]
        for path,text in files.items():
            lines=text.splitlines()
            for start in range(0,len(lines),50):
                content='\n'.join(lines[start:start+60]);chunks.append((rid,path,start+1,min(start+60,len(lines)),content))
                if len(chunks)>20000:raise HTTPException(413,'Chunk budget exceeded')
        with self.tx() as c:
            c.execute('INSERT INTO repos VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(rid,i.tenant,i.actor,r.name,r.classification,r.base_sha,r.github_repo,r.base_branch,dump(files),dump(analysis),d,time.time()))
            c.executemany('INSERT INTO chunks VALUES(?,?,?,?,?)',chunks);self.audit(c,i,'ingest',rid)
        return {'id':rid,'name':r.name,'digest':d,'files':len(files),'chunks':len(chunks),'findings':len(analysis['findings'])}
    def list(self,i):
        with self.tx(False) as c:return [dict(r) for r in c.execute('SELECT id,name,classification,base_sha,digest,created FROM repos WHERE tenant=? ORDER BY created DESC LIMIT 100',(i.tenant,))]
    def review(self,i,rid):
        with self.tx(False) as c:
            r=self.repo(c,i.tenant,rid);return {'id':rid,'name':r['name'],'digest':r['digest'],'files':sorted(json.loads(r['files'])),'base_sha':r['base_sha'],'analysis':json.loads(r['analysis'])}
    def search(self,i,rid,q):
        words=list(dict.fromkeys(re.findall(r'[A-Za-z_][A-Za-z0-9_]{0,60}',q.query.lower())))[:20]
        with self.tx(False) as c:
            self.repo(c,i.tenant,rid)
            if not words:return []
            query=' OR '.join('"'+x+'"' for x in words)
            rows=c.execute('SELECT path,start_line,end_line,content,bm25(chunks) AS score FROM chunks WHERE chunks MATCH ? AND repo_id=? ORDER BY score LIMIT ?',(query,rid,q.top_k))
            return [dict(r) for r in rows]
    def create(self,i,rid,request,manual=False):
        with self.tx() as c:
            r=self.repo(c,i.tenant,rid);files=json.loads(r['files'])
            if manual:changes={f.path:f.content for f in request.changes};title=request.title;kind='manual'
            else:
                f=next((f for f in json.loads(r['analysis'])['findings'] if f['id']==request.finding_id),None)
                if not f:raise HTTPException(404,'Finding not found')
                try:changes=propose(files,f)
                except ValueError as e:raise HTTPException(422,str(e))
                title=f['code'];kind='regression'
            if all(files.get(p)==v for p,v in changes.items()):raise HTTPException(422,'No changes')
            candidate={**files,**changes}
            paths=list(candidate)
            if len(paths)>505 or sum(len(x.encode()) for x in candidate.values())>2500000 or any(a.startswith(b+'/') for a in paths for b in paths if a!=b):raise HTTPException(422,'Candidate snapshot limit or collision')
            # Reject syntactically invalid changed sources before test.
            import ast
            try:
                for p,v in changes.items():validate_path(p);ast.parse(v,filename=p)
            except (ValueError,SyntaxError,RecursionError):raise HTTPException(422,'Invalid proposed Python source')
            pid=uid();manifest=digest({'snapshot':r['digest'],'changes':changes,'kind':kind})
            c.execute('INSERT INTO proposals VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(pid,i.tenant,rid,i.actor,kind,title,dump(changes),manifest,'proposed',None,None,None,None,time.time()))
            self.audit(c,i,'propose',pid)
            return self.detail(i,pid,c)
    def detail(self,i,pid,c=None):
        if c is None:
            with self.tx(False) as conn:return self.detail(i,pid,conn)
        p=self.prop(c,i.tenant,pid);r=self.repo(c,i.tenant,p['repo_id']);files=json.loads(r['files'])
        p['diff']=patch_diff(files,p['changes']);return p
    def proposals(self,i):
        with self.tx(False) as c:return [dict(r) for r in c.execute('SELECT id,repo_id,title,kind,status,manifest,created FROM proposals WHERE tenant=? ORDER BY created DESC LIMIT 100',(i.tenant,))]
    def bundle(self,i,pid):
        with self.tx(False) as c:
            p=self.prop(c,i.tenant,pid);r=self.repo(c,i.tenant,p['repo_id']);files=json.loads(r['files'])
            if i.role=='runner' and p['status']!='proposed':raise HTTPException(409,'Not awaiting test')
            return {'id':pid,'manifest':p['manifest'],'snapshot_digest':r['digest'],'kind':p['kind'],'status':p['status'],'base_sha':r['base_sha'],'github_repo':r['github_repo'],'base_branch':r['base_branch'],'files':files,'changes':p['changes'],'evidence':p['evidence'],'decision':p['decision']}
    def evidence(self,i,pid,e):
        with self.tx() as c:
            p=self.prop(c,i.tenant,pid)
            if p['status']!='proposed' or p['manifest']!=e.manifest:raise HTTPException(409,'State or manifest mismatch')
            if p['actor']==i.actor:raise HTTPException(403,'Independent runner required')
            passes=e.candidate_exit==0 and (e.baseline_exit==1 if p['kind']=='regression' else e.baseline_exit in (0,1))
            c.execute('UPDATE proposals SET status=?,evidence=?,runner=? WHERE id=?',('tested' if passes else 'test_failed',dump(e.model_dump()),i.actor,pid));self.audit(c,i,'test_evidence',pid);return self.detail(i,pid,c)
    def decide(self,i,pid,d):
        with self.tx() as c:
            p=self.prop(c,i.tenant,pid)
            if p['status']!='tested':raise HTTPException(409,'Passing test evidence required')
            if i.actor in (p['actor'],p['runner']):raise HTTPException(403,'Independent reviewer required')
            c.execute('UPDATE proposals SET status=?,reviewer=?,decision=? WHERE id=?',('approved' if d.approve else 'rejected',i.actor,dump(d.model_dump()),pid));self.audit(c,i,'decide',pid);return self.detail(i,pid,c)
    def history(self,i):
        with self.tx(False) as c:return [dict(r) for r in c.execute('SELECT * FROM audit WHERE tenant=? ORDER BY id DESC LIMIT 200',(i.tenant,))]
