import os,json,hmac
from pathlib import Path
from fastapi import FastAPI,Request,HTTPException,Depends
from fastapi.responses import JSONResponse,FileResponse
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from .models import Identity,Ingest,Query,Proposal,ManualProposal,TestEvidence,Decision
from .store import Store
from .rag import answer
class BodyLimit:
    def __init__(self,app):self.app=app
    async def __call__(self,scope,receive,send):
        if scope['type']!='http' or scope['method']!='POST':return await self.app(scope,receive,send)
        chunks=[];size=0
        while True:
            msg=await receive()
            if msg['type']=='http.disconnect':return
            chunk=msg.get('body',b'');size+=len(chunk)
            if size>3000000:return await JSONResponse({'detail':'Body limit exceeded'},413)(scope,receive,send)
            chunks.append(chunk)
            if not msg.get('more_body'):break
        sent=False
        async def replay():
            nonlocal sent
            if not sent:sent=True;return {'type':'http.request','body':b''.join(chunks),'more_body':False}
            return await receive()
        await self.app(scope,replay,send)
def create_app(db=None,tokens=None):
    db=db or os.getenv('CODEIQ_DB','state/codeiq.db')
    if tokens is None:
        raw=json.loads(os.getenv('CODEIQ_TOKENS','{}'))
        if not raw or any(len(k)<32 for k in raw):raise ValueError('Configure valid token map')
        tokens={k:Identity.model_validate(v) for k,v in raw.items()}
    store=Store(db);app=FastAPI(title='AISX CodeIQ',version='1.0.0',docs_url=None,redoc_url=None,openapi_url=None)
    app.state.store=store;app.add_middleware(BodyLimit)
    @app.exception_handler(RequestValidationError)
    async def invalid(req,exc):return JSONResponse({'detail':'Schema validation failed'},422)
    @app.middleware('http')
    async def headers(req,call_next):
        r=await call_next(req);r.headers['Cache-Control']='no-store';r.headers['X-Content-Type-Options']='nosniff';r.headers['Content-Security-Policy']="default-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'";return r
    def auth(req:Request):
        a=req.headers.get('authorization','')
        if a.startswith('Bearer '):
            for k,v in tokens.items():
                if hmac.compare_digest(k.encode(),a[7:].encode()):return v
        raise HTTPException(401,'Bearer token required')
    def require(*roles):
        def check(i=Depends(auth)):
            if i.role not in roles:raise HTTPException(403,'Role denied')
            return i
        return check
    @app.get('/health')
    def health():return {'status':'ok'}
    @app.get('/ready')
    def ready():
        with store.tx(False) as c:c.execute('SELECT 1 FROM repos LIMIT 1')
        return {'status':'ready','scope':'storage'}
    @app.get('/v1/me')
    def me(i=Depends(auth)):return i
    @app.get('/v1/schema')
    def schema(i=Depends(auth)):return app.openapi()
    @app.post('/v1/repos')
    def ingest(r:Ingest,i=Depends(require('developer'))):return store.ingest(i,r)
    @app.get('/v1/repos')
    def repos(i=Depends(auth)):return store.list(i)
    @app.get('/v1/repos/{rid}')
    def repo(rid:str,i=Depends(auth)):return store.review(i,rid)
    @app.post('/v1/repos/{rid}/search')
    def search(rid:str,q:Query,i=Depends(auth)):return store.search(i,rid,q)
    @app.post('/v1/repos/{rid}/ask')
    def ask(rid:str,q:Query,i=Depends(auth)):
        try:return answer(q.query,store.search(i,rid,q))
        except HTTPException:raise
        except Exception:raise HTTPException(502,'Configured model failed; use local search') from None
    @app.post('/v1/repos/{rid}/proposals')
    def propose(rid:str,r:Proposal,i=Depends(require('developer'))):return store.create(i,rid,r)
    @app.post('/v1/repos/{rid}/manual-proposals')
    def manual(rid:str,r:ManualProposal,i=Depends(require('developer'))):return store.create(i,rid,r,True)
    @app.get('/v1/proposals')
    def proposals(i=Depends(auth)):return store.proposals(i)
    @app.get('/v1/proposals/{pid}')
    def detail(pid:str,i=Depends(auth)):return store.detail(i,pid)
    @app.get('/v1/proposals/{pid}/bundle')
    def bundle(pid:str,i=Depends(require('runner','reviewer'))):return store.bundle(i,pid)
    @app.post('/v1/proposals/{pid}/evidence')
    def evidence(pid:str,e:TestEvidence,i=Depends(require('runner'))):return store.evidence(i,pid,e)
    @app.post('/v1/proposals/{pid}/decision')
    def decision(pid:str,d:Decision,i=Depends(require('reviewer'))):return store.decide(i,pid,d)
    @app.get('/v1/audit')
    def audit(i=Depends(require('reviewer'))):return store.history(i)
    static=Path(__file__).parent/'static'
    app.mount('/static',StaticFiles(directory=static),name='static')
    @app.get('/')
    def home():return FileResponse(static/'index.html')
    return app
