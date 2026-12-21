from typing import Literal,Annotated
from pydantic import BaseModel,Field,ConfigDict,model_validator
from pathlib import PurePosixPath
import re
class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
Name=Annotated[str,Field(pattern=r'^[A-Za-z0-9_.-]{1,80}$')]
Sha=Annotated[str,Field(pattern=r'^[0-9a-f]{40}$')]
Digest=Annotated[str,Field(pattern=r'^[0-9a-f]{64}$')]
ALLOWED={'.py','.md','.txt','.toml','.json','.yaml','.yml','.js','.ts','.jsx','.tsx','.sql','.ini','.cfg'}
BLOCKED={'.git','.github','.venv','venv','node_modules','__pycache__','build','dist','.pytest_cache','.ssh','.aws','.env','secrets','credentials'}
def validate_path(path):
    if not re.fullmatch(r'[A-Za-z0-9_./-]{1,240}',path):raise ValueError('Unsafe path')
    p=PurePosixPath(path)
    if p.is_absolute() or p.as_posix()!=path or any(x in ('.','..') or x.lower() in BLOCKED or x.startswith('.') for x in p.parts):raise ValueError('Unsafe path')
    if p.suffix.lower() not in ALLOWED or any(x in p.name.lower() for x in ('secret','credential','private_key','id_rsa','.env')):raise ValueError('Unsupported path')
    return path
class Identity(Strict):
    tenant:Name;actor:Name;role:Literal['developer','reviewer','runner','reader']
class SourceFile(Strict):
    path:str
    content:str=Field(max_length=100000)
    @model_validator(mode='after')
    def valid(self):
        validate_path(self.path)
        if '\0' in self.content or len(self.content.encode('utf-8'))>100000:raise ValueError('Invalid source file')
        return self
class Ingest(Strict):
    name:Name
    classification:Literal['public','synthetic']
    base_sha:Sha|None=None
    github_repo:str|None=Field(default=None,pattern=r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$',max_length=150)
    base_branch:str|None=Field(default=None,pattern=r'^[A-Za-z0-9_-][A-Za-z0-9_./-]{0,99}$')
    files:list[SourceFile]=Field(min_length=1,max_length=500)
    @model_validator(mode='after')
    def valid(self):
        paths=[f.path for f in self.files]
        if len(set(paths))!=len(paths) or sum(len(f.content.encode()) for f in self.files)>2_000_000:raise ValueError('Duplicate paths or source budget exceeded')
        if any(a.startswith(b+'/') for a in paths for b in paths if a!=b):raise ValueError('File-directory collision')
        if bool(self.github_repo)!=bool(self.base_branch) or self.github_repo and not self.base_sha:raise ValueError('GitHub target requires base branch and SHA')
        return self
class Query(Strict):
    query:str=Field(min_length=1,max_length=500)
    top_k:int=Field(default=6,ge=1,le=12)
class Proposal(Strict):
    finding_id:str=Field(pattern=r'^[0-9a-f]{24}$')
class ManualProposal(Strict):
    title:Name
    changes:list[SourceFile]=Field(min_length=1,max_length=5)
    @model_validator(mode='after')
    def valid(self):
        if len({f.path for f in self.changes})!=len(self.changes) or any(not f.path.endswith('.py') for f in self.changes):raise ValueError('Only unique Python file changes allowed')
        return self
class TestEvidence(Strict):
    manifest:Digest
    image:str=Field(pattern=r'^[a-z0-9./:_-]+@sha256:[0-9a-f]{64}$',max_length=250)
    baseline_exit:int=Field(ge=-1,le=255)
    candidate_exit:int=Field(ge=-1,le=255)
    baseline_log_sha:Digest
    candidate_log_sha:Digest
    baseline_log:str=Field(max_length=16000)
    candidate_log:str=Field(max_length=16000)
    @model_validator(mode='after')
    def valid(self):
        import hashlib
        for value,digest in ((self.baseline_log,self.baseline_log_sha),(self.candidate_log,self.candidate_log_sha)):
            if hashlib.sha256(value.encode()).hexdigest()!=digest:raise ValueError('Log digest mismatch')
        return self
class Decision(Strict):
    approve:bool
    reason:str=Field(min_length=1,max_length=500)
