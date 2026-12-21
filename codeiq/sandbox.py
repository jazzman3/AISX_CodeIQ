"""Operator-only Docker runner. No execution in API process; no local fallback."""
import os,re,subprocess,tempfile,time,threading,uuid,hashlib
from pathlib import Path
from .models import validate_path
from .store import digest
def verify(bundle):
    if digest(bundle['files'])!=bundle['snapshot_digest'] or digest({'snapshot':bundle['snapshot_digest'],'changes':bundle['changes'],'kind':bundle['kind']})!=bundle['manifest']:raise ValueError('Bundle digest mismatch')
    for p in list(bundle['files'])+list(bundle['changes']):validate_path(p)
def materialize(root,files):
    for p,content in files.items():
        validate_path(p);dest=Path(root)/p;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_text(content,encoding='utf-8')
def run_docker(image,root,timeout=60):
    if not re.fullmatch(r'[a-z0-9./:_-]+@sha256:[0-9a-f]{64}',image):raise ValueError('Use a reviewed digest-pinned test image')
    name='codeiq-test-'+uuid.uuid4().hex
    cmd=['docker','run','--rm','--name',name,'--pull','never','--network','none','--read-only','--cap-drop','ALL','--security-opt','no-new-privileges','--pids-limit','128','--memory','512m','--cpus','1','--user','65534:65534','--tmpfs','/tmp:rw,noexec,nosuid,size=64m','--mount',f'type=bind,src={Path(root).resolve()},dst=/workspace,readonly','--workdir','/workspace','--env','PYTHONDONTWRITEBYTECODE=1','--env','PYTEST_DISABLE_PLUGIN_AUTOLOAD=1','--env','PYTHONPATH=/workspace','--entrypoint','python',image,'-m','pytest','-q','-p','no:cacheprovider']
    try:
        p=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL)
    except OSError:raise RuntimeError('Docker unavailable; no unsafe execution fallback') from None
    data=bytearray();overflow=threading.Event()
    def read():
        while True:
            part=p.stdout.read(4096)
            if not part:break
            room=16000-len(data);data.extend(part[:max(0,room)])
            if len(part)>room:overflow.set();break
    th=threading.Thread(target=read,daemon=True);th.start()
    deadline=time.monotonic()+timeout;aborted=False
    try:
        while p.poll() is None:
            if overflow.is_set() or time.monotonic()>=deadline:aborted=True;break
            time.sleep(.05)
        if aborted:
            subprocess.run(['docker','rm','-f',name],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10,check=False)
            p.kill()
        p.wait(timeout=5);th.join(timeout=2)
        aborted=aborted or overflow.is_set()
    finally:
        if p.poll() is None:p.kill()
        p.stdout.close()
    return (-1 if aborted else p.returncode),bytes(data).decode('utf-8','replace')[:16000]
def evaluate(bundle,image,execute=False):
    if not execute:raise ValueError('Explicit execution confirmation required')
    verify(bundle)
    if bundle['status']!='proposed':raise ValueError('Not awaiting tests')
    original=bundle['files'];changes=bundle['changes']
    baseline={**original,**{p:v for p,v in changes.items() if p.startswith('tests/') and p not in original}}
    candidate={**original,**changes}
    with tempfile.TemporaryDirectory(prefix='codeiq-') as d:
        roots=[Path(d)/'baseline',Path(d)/'candidate']
        for r,f in zip(roots,(baseline,candidate)):
            r.mkdir(mode=0o755);materialize(r,f)
            for p in r.rglob('*'):p.chmod(0o755 if p.is_dir() else 0o644)
        a,al=run_docker(image,roots[0]);b,bl=run_docker(image,roots[1])
    return {'manifest':bundle['manifest'],'image':image,'baseline_exit':a,'candidate_exit':b,'baseline_log':al,'candidate_log':bl,'baseline_log_sha':hashlib.sha256(al.encode()).hexdigest(),'candidate_log_sha':hashlib.sha256(bl.encode()).hexdigest()}
