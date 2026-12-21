import unittest,tempfile,hashlib,subprocess,os
from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient
from codeiq.api import create_app
from codeiq.models import Identity,Ingest
from codeiq.store import digest
from codeiq.analysis import analyze,propose
from codeiq.cli import snapshot
from codeiq.sandbox import evaluate,verify
from codeiq.github import Publisher,git_blob
D='d'*40;T='t'*40;R='r'*40;X='x'*40;S='s'*40
FIXTURE='def add_item(item, bucket=[]):\n    bucket.append(item)\n    return bucket\n'
def auth(t):return {'Authorization':'Bearer '+t}
def evidence(manifest,base=1,cand=0):
    log1='fixture baseline failure';log2='fixture candidate success'
    return {'manifest':manifest,'image':'registry.example/test@sha256:'+'a'*64,'baseline_exit':base,'candidate_exit':cand,'baseline_log':log1,'candidate_log':log2,'baseline_log_sha':hashlib.sha256(log1.encode()).hexdigest(),'candidate_log_sha':hashlib.sha256(log2.encode()).hexdigest()}
class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.db=str(Path(self.tmp.name)/'code.db')
        self.tokens={D:Identity(tenant='a',actor='dev',role='developer'),T:Identity(tenant='a',actor='runner',role='runner'),R:Identity(tenant='a',actor='review',role='reviewer'),X:Identity(tenant='b',actor='other',role='developer'),S:Identity(tenant='a',actor='dev',role='reviewer')}
        self.client=TestClient(create_app(self.db,self.tokens))
    def tearDown(self):self.client.close();self.tmp.cleanup()
    def post(self,p,j,t=D):return self.client.post(p,json=j,headers=auth(t))
    def get(self,p,t=D):return self.client.get(p,headers=auth(t))
    def ingest(self,files=None,t=D,**kw):
        return self.post('/v1/repos',{'name':'demo','classification':'synthetic','files':files or [{'path':'inventory.py','content':FIXTURE},{'path':'service.py','content':'from inventory import add_item\n'}],**kw},t)
    def proposal(self):
        rid=self.ingest().json()['id'];f=self.get('/v1/repos/'+rid).json()['analysis']['findings'][0];return self.post('/v1/repos/'+rid+'/proposals',{'finding_id':f['id']}).json()
    def test_health_auth(self):
        self.assertEqual(self.client.get('/health').status_code,200);self.assertEqual(self.client.get('/ready').status_code,200);self.assertEqual(self.client.get('/v1/repos').status_code,401)
    def test_schema_static(self):self.assertEqual(self.get('/v1/schema').status_code,200);self.assertEqual(self.client.get('/').status_code,200)
    def test_ingest_roles(self):self.assertEqual(self.ingest(t=R).status_code,403)
    def test_tenant_isolation(self):
        rid=self.ingest().json()['id'];self.assertEqual(self.get('/v1/repos/'+rid,X).status_code,404);self.assertEqual(self.post('/v1/repos/'+rid+'/search',{'query':'add_item'},X).status_code,404)
    def test_path_safety(self):
        for p in ('../x.py','/x.py','.git/x.py','a/../x.py','a\\x.py','secrets.py','.github/x.py','a//b.py','id_rsa.txt'):
            self.assertEqual(self.ingest([{'path':p,'content':'x=1'}]).status_code,422,p)
    def test_colliding_paths(self):
        self.assertEqual(self.ingest([{'path':'a.py','content':'x=1'},{'path':'a.py/b.py','content':'x=1'}]).status_code,422)
    def test_duplicate_path(self):self.assertEqual(self.ingest([{'path':'a.py','content':'x=1'},{'path':'a.py','content':'x=2'}]).status_code,422)
    def test_body_limit(self):self.assertEqual(self.client.post('/v1/repos',content=b'x'*3000001,headers=auth(D)).status_code,413)
    def test_ast_dependencies(self):
        rid=self.ingest().json()['id'];a=self.get('/v1/repos/'+rid).json()['analysis'];self.assertTrue(any(f['code']=='MUTABLE_DEFAULT' and f['auto_fix'] for f in a['findings']));self.assertEqual(a['dependencies'],[{'source':'service.py','target':'inventory.py'}])
    def test_review_rules(self):
        a=analyze({'a.py':'try:\n    eval("1")\nexcept:\n    pass\n','b.py':'def broken(:\n','c.py':'import d\n','d.py':'import c\n'})
        self.assertEqual({x['code'] for x in a['findings']},{'DYNAMIC_EXEC','BARE_EXCEPT','SYNTAX','IMPORT_CYCLE'})
    def test_search(self):
        rid=self.ingest().json()['id'];hits=self.post('/v1/repos/'+rid+'/search',{'query':'add_item bucket'}).json();self.assertTrue(hits);self.assertIn('inventory.py',[h['path'] for h in hits]);self.assertEqual(hits[0]['start_line'],1)
    def test_query_injection(self):
        rid=self.ingest().json()['id'];self.assertEqual(self.post('/v1/repos/'+rid+'/search',{'query':'" OR * -- foo'}).status_code,200)
    def test_rag_extractive(self):
        rid=self.ingest().json()['id'];out=self.post('/v1/repos/'+rid+'/ask',{'query':'add_item'}).json();self.assertEqual(out['mode'],'extractive');self.assertTrue(out['citations'])
    def test_proposal_patch(self):
        p=self.proposal();self.assertEqual(p['status'],'proposed');self.assertIn('bucket=None',p['changes']['inventory.py']);self.assertTrue(any(x.startswith('tests/test_codeiq_') for x in p['changes']));self.assertIn('--- a/inventory.py',p['diff'])
    def test_trusted_fixture_regression(self):
        # Built-in known fixture ONLY, never arbitrary ingested repository code.
        a=analyze({'inventory.py':FIXTURE});changes=propose({'inventory.py':FIXTURE},a['findings'][0])
        old={};new={};exec(FIXTURE,old);exec(changes['inventory.py'],new)
        self.assertEqual(old['add_item'](1),[1]);self.assertEqual(old['add_item'](2),[1,2])
        self.assertEqual(new['add_item'](1),[1]);self.assertEqual(new['add_item'](2),[2]);target=[0];self.assertIs(new['add_item'](3,target),target)
    def test_manual_validation(self):
        rid=self.ingest().json()['id'];self.assertEqual(self.post('/v1/repos/'+rid+'/manual-proposals',{'title':'fix','changes':[{'path':'inventory.py','content':'def bad(:'}]}).status_code,422)
    def test_manifest_gate(self):
        p=self.proposal();self.assertEqual(self.post('/v1/proposals/'+p['id']+'/evidence',evidence('b'*64),T).status_code,409);self.assertEqual(self.post('/v1/proposals/'+p['id']+'/decision',{'approve':True,'reason':'reviewed'},R).status_code,409)
    def test_runner_role(self):
        p=self.proposal();self.assertEqual(self.post('/v1/proposals/'+p['id']+'/evidence',evidence(p['manifest']),D).status_code,403)
    def test_failed_tests_block(self):
        p=self.proposal();r=self.post('/v1/proposals/'+p['id']+'/evidence',evidence(p['manifest'],1,1),T);self.assertEqual(r.json()['status'],'test_failed');self.assertEqual(self.post('/v1/proposals/'+p['id']+'/decision',{'approve':True,'reason':'review'},R).status_code,409)
    def test_approval_independence(self):
        p=self.proposal();path='/v1/proposals/'+p['id'];self.assertEqual(self.post(path+'/evidence',evidence(p['manifest']),T).json()['status'],'tested');self.assertEqual(self.post(path+'/decision',{'approve':True,'reason':'self'},S).status_code,403);self.assertEqual(self.post(path+'/decision',{'approve':True,'reason':'independent'},R).json()['status'],'approved');self.assertEqual(self.post(path+'/decision',{'approve':False,'reason':'change'},R).status_code,409)
    def test_evidence_hash(self):
        p=self.proposal();ev=evidence(p['manifest']);ev['candidate_log']='changed';self.assertEqual(self.post('/v1/proposals/'+p['id']+'/evidence',ev,T).status_code,422)
    def test_bundle_verification(self):
        p=self.proposal();b=self.get('/v1/proposals/'+p['id']+'/bundle',T).json();verify(b);b['changes']['inventory.py']='x=1';self.assertRaises(ValueError,verify,b)
    def test_sandbox_requires_explicit(self):
        p=self.proposal();b=self.get('/v1/proposals/'+p['id']+'/bundle',T).json();self.assertRaises(ValueError,evaluate,b,'image',False)
    def test_sandbox_mock_contract(self):
        p=self.proposal();b=self.get('/v1/proposals/'+p['id']+'/bundle',T).json()
        def fake(image,root):
            self.assertTrue(list(Path(root,'tests').glob('test_codeiq_*')));return (1,'fail') if 'bucket=[]' in Path(root,'inventory.py').read_text() else (0,'pass')
        with patch('codeiq.sandbox.run_docker',side_effect=fake):ev=evaluate(b,'fixture',True)
        self.assertEqual((ev['baseline_exit'],ev['candidate_exit']),(1,0))
    def test_git_snapshot_committed(self):
        root=Path(self.tmp.name)/'repo';root.mkdir()
        def git(*args):subprocess.run(['git','-C',str(root),*args],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        git('init');git('config','user.email','test@example.invalid');git('config','user.name','Fixture');(root/'inventory.py').write_text(FIXTURE);git('add','.');git('commit','-m','fixture');(root/'inventory.py').write_text('x=2')
        data,skipped=snapshot(root,'fixture','synthetic');self.assertEqual(data['files'][0]['content'],FIXTURE);self.assertEqual(len(data['base_sha']),40)
    def test_github_gate(self):
        p=self.proposal();b=self.get('/v1/proposals/'+p['id']+'/bundle',R).json();pub=Publisher('fake');self.assertRaises(ValueError,pub.publish,b,'a/b',True);pub.client.close()
    def test_github_mock_draft(self):
        files={'inventory.py':FIXTURE};changes={'inventory.py':'def add_item(item,bucket=None):\n    return [item]\n'};ds=digest(files);manifest=digest({'snapshot':ds,'changes':changes,'kind':'manual'})
        b={'id':'a'*32,'files':files,'changes':changes,'kind':'manual','snapshot_digest':ds,'manifest':manifest,'status':'approved','decision':{'approve':True},'evidence':{'candidate_exit':0},'github_repo':'owner/repo','base_branch':'main','base_sha':'b'*40}
        calls=[]
        def call(method,path,body=None):
            calls.append((method,path,body))
            if '/git/ref/heads/' in path:return {'object':{'sha':'b'*40}}
            if '/git/commits/' in path:return {'tree':{'sha':'c'*40}}
            if '?recursive=1' in path:return {'tree':[{'path':'inventory.py','type':'blob','mode':'100644','sha':git_blob(FIXTURE)}],'truncated':False}
            if path.endswith('/git/trees'):return {'sha':'d'*40}
            if path.endswith('/git/commits'):return {'sha':'e'*40}
            if path.endswith('/git/refs'):return {}
            if path.endswith('/pulls'):return {'html_url':'https://example.invalid/pr/1','number':1}
            self.fail(path)
        pub=Publisher('fake');pub.call=call;out=pub.publish(b,'owner/repo',True);pub.client.close()
        self.assertTrue(calls[-1][2]['draft']);self.assertEqual(calls[-2][2]['ref'],'refs/heads/codeiq/'+b['id']);self.assertEqual(out['number'],1)
    def test_persistence(self):
        rid=self.ingest().json()['id'];other=TestClient(create_app(self.db,self.tokens));self.assertEqual(other.get('/v1/repos/'+rid,headers=auth(D)).status_code,200);other.close()
if __name__=='__main__':unittest.main()
