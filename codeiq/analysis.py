import ast,hashlib,importlib.util,re,difflib
from pathlib import PurePosixPath
def sha(text):return hashlib.sha256(text.encode()).hexdigest()
def fid(path,line,code):return sha(f'{path}:{line}:{code}')[:24]
def finding(path,line,code,severity,message,supported=False):
    return dict(id=fid(path,line,code),path=path,line=line,code=code,severity=severity,message=message,auto_fix=supported)
def eligible(node):
    # Restricted regression: module-level pure append/return function with exactly two args.
    if not isinstance(node,ast.FunctionDef) or node.decorator_list or node.args.posonlyargs or node.args.vararg or node.args.kwarg or node.args.kwonlyargs or len(node.args.args)!=2 or len(node.args.defaults)!=1:return False
    a,b=[x.arg for x in node.args.args];d=node.args.defaults[0]
    if not isinstance(d,ast.List) or d.elts or len(node.body)!=2:return False
    x,y=node.body
    return isinstance(x,ast.Expr) and isinstance(x.value,ast.Call) and isinstance(x.value.func,ast.Attribute) and isinstance(x.value.func.value,ast.Name) and x.value.func.value.id==b and x.value.func.attr=='append' and len(x.value.args)==1 and isinstance(x.value.args[0],ast.Name) and x.value.args[0].id==a and not x.value.keywords and isinstance(y,ast.Return) and isinstance(y.value,ast.Name) and y.value.id==b and node.col_offset==0
def analyze(files):
    result={'findings':[],'symbols':[],'imports':[],'dependencies':[],'parse_errors':0,'tree_sitter':[]}
    paths=set(files)
    modules={}
    for path in paths:
        if path.endswith('.py'):
            mod=path[:-3].replace('/','.');modules[mod.removesuffix('.__init__')]=path
    for path,text in sorted(files.items()):
        if not path.endswith('.py'):continue
        try:tree=ast.parse(text,filename=path)
        except (SyntaxError,RecursionError) as e:
            result['parse_errors']+=1;result['findings'].append(finding(path,getattr(e,'lineno',None) or 1,'SYNTAX','high','Python syntax cannot be parsed'));continue
        top={id(n) for n in tree.body}
        for n in ast.walk(tree):
            line=getattr(n,'lineno',1)
            if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
                result['symbols'].append(dict(path=path,name=n.name,kind=type(n).__name__,line=line,end_line=n.end_lineno))
            if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and any(isinstance(d,(ast.List,ast.Dict,ast.Set)) for d in list(n.args.defaults)+list(n.args.kw_defaults)):
                result['findings'].append(finding(path,line,'MUTABLE_DEFAULT','high','Mutable default persists across calls; review state leakage',id(n) in top and eligible(n) and all(x.isidentifier() for x in path[:-3].split('/'))))
            if isinstance(n,ast.ExceptHandler) and n.type is None:result['findings'].append(finding(path,line,'BARE_EXCEPT','medium','Bare except hides cancellation and unexpected failures'))
            if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id in ('eval','exec'):result['findings'].append(finding(path,line,'DYNAMIC_EXEC','high','Dynamic execution requires trust-boundary review'))
            if isinstance(n,ast.Import):
                targets=[a.name for a in n.names]
            elif isinstance(n,ast.ImportFrom):
                if n.level:
                    package=path.split('/')[:-1];prefix=package[:max(0,len(package)-n.level+1)];base='.'.join(prefix+([n.module] if n.module else []));targets=[base+'.'+a.name if base else a.name for a in n.names]
                else:targets=[n.module or '']
            else:continue
            for target in targets:
                parts=target.split('.');resolved=next((modules['.'.join(parts[:i])] for i in range(len(parts),0,-1) if '.'.join(parts[:i]) in modules),None)
                result['imports'].append(dict(source=path,target=target,resolved=resolved,line=line))
                if resolved:result['dependencies'].append(dict(source=path,target=resolved))
        # optional parser, no fallback claims
        try:
            from tree_sitter import Language,Parser
            import tree_sitter_python
            root=Parser(Language(tree_sitter_python.language())).parse(text.encode()).root_node
            result['tree_sitter'].append({'path':path,'has_error':root.has_error})
        except ImportError:pass
    # unique directed edges
    result['dependencies']=[dict(source=a,target=b) for a,b in sorted({(x['source'],x['target']) for x in result['dependencies']})]
    # cycle detection bounded DFS
    adj={p:[] for p in modules.values()}
    for x in result['dependencies']:
        if x['source']!=x['target']:adj.setdefault(x['source'],[]).append(x['target'])
    seen=set();active=set();cycles=set()
    def visit(n):
        seen.add(n);active.add(n)
        for other in adj.get(n,[]):
            if other in active:cycles.add((n,other))
            elif other not in seen:visit(other)
        active.remove(n)
    for n in adj:
        if n not in seen:visit(n)
    for a,b in sorted(cycles):result['findings'].append(finding(a,1,'IMPORT_CYCLE','medium','Potential import cycle involving '+b))
    return result
def propose(files,f):
    if not f['auto_fix']:raise ValueError('No supported automatic repair')
    path=f['path'];text=files[path];tree=ast.parse(text)
    node=next((n for n in tree.body if getattr(n,'lineno',None)==f['line'] and eligible(n)),None)
    if node is None:raise ValueError('Finding no longer supported')
    arg=node.args.args[1].arg;default=node.args.defaults[0]
    # AST byte offsets converted to string offsets safely via utf8 byte slicing
    lines=text.splitlines(keepends=True);i=default.lineno-1
    if default.lineno!=default.end_lineno or node.body[0].lineno<=node.lineno:raise ValueError('Unsupported layout')
    raw=lines[i].encode();lines[i]=(raw[:default.col_offset]+b'None'+raw[default.end_col_offset:]).decode()
    bodyline=node.body[0].lineno-1;indent=' '*node.body[0].col_offset
    if not lines[bodyline].startswith(indent) or '\t' in lines[bodyline][:node.body[0].col_offset]:raise ValueError('Unsupported indentation')
    lines.insert(bodyline,indent+f'if {arg} is None:\n'+indent+f'    {arg} = []\n')
    new=''.join(lines);ast.parse(new)
    module=path[:-3].replace('/','.');test_path='codeiq_regression_'+f['id']+'.py'
    # Pytest discovers test_*.py, use fixed generated path.
    test_path='tests/test_codeiq_'+f['id']+'.py'
    if test_path in files:raise ValueError('Generated test already exists')
    test=f'from {module} import {node.name}\n\ndef test_fresh_default():\n    assert {node.name}(1) == [1]\n    assert {node.name}(2) == [2]\n\ndef test_preserves_explicit_list():\n    target = [0]\n    assert {node.name}(3, target) is target\n    assert target == [0, 3]\n'
    return {path:new,test_path:test}
def patch_diff(files,changes):
    return ''.join(''.join(difflib.unified_diff(files.get(p,'').splitlines(keepends=True),t.splitlines(keepends=True),fromfile='a/'+p if p in files else '/dev/null',tofile='b/'+p)) for p,t in sorted(changes.items()))
