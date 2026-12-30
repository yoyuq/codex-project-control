"""Read-only Git evidence. Project-local cache never stores decisions or grants."""
import ast
import hashlib
from pathlib import PurePosixPath
import sys

from .organization_dynamic import scoped_loaders
from .knowledge import direct_import_targets
from .requirement_intake import read_blobs
from .task import atomic, read_json, sha, need

VERSION = ['python-literal-v4', *sys.version_info[:2]]


class Snapshot:
    def __init__(self, directory, repo_id, enabled=True):
        self.root=directory/sha([repo_id,VERSION])
        self.enabled=enabled
        self.stats=dict(blob_reads=0,hits=0,analyzed=0,reused=0,unknown=[],enabled=enabled)
        if enabled:
            self.root.mkdir(parents=True,exist_ok=True)

    def get(self,key):
        if self.enabled:
            try:
                entry=read_json(self.root/key)
                if sha([key,entry['value']])==entry['seal']:
                    return entry['value']
            except (OSError,ValueError,TypeError,KeyError):
                pass

    def put(self,key,value):
        if self.enabled:
            atomic(self.root/key,dict(value=value,seal=sha([key,value])))

    @staticmethod
    def facts(path,data):
        package=path.endswith('/__init__.py')
        module=path[:-3].replace('/','.').removesuffix('.__init__')
        imports=[]
        unknown=False
        dynamic=[]
        try:
            tree=ast.parse(data.decode('utf8'))
            for target in scoped_loaders(tree,path).values():
                if target is None:
                    unknown=True
                else:
                    dynamic.append(target)
            for n in ast.walk(tree):
                if isinstance(n,ast.Import):
                    imports.extend([0,a.name,[]] for a in n.names)
                elif isinstance(n,ast.ImportFrom):
                    imports.append([n.level,n.module or '',[a.name for a in n.names]])
                    unknown |= any(a.name=='*' for a in n.names)
        except (UnicodeError,SyntaxError,ValueError):
            unknown=True
        return dict(module=module,imports=imports,package=package,unknown=unknown,dynamic=dynamic)

    def read(self,repo,pin,selected):
        self.stats['pin']=pin
        self.oids={p:h for p,h,_ in selected}
        missing=[]
        data={}
        facts={}
        for row in selected:
            p,h,size=row
            cached=self.get('b-'+h)
            if isinstance(cached,str):
                try:
                    raw=bytes.fromhex(cached)
                except ValueError:
                    missing.append(row)
                    continue
                if len(raw)==size and hashlib.new('sha1' if len(h)==40 else 'sha256',
                        b'blob '+str(size).encode()+b'\0'+raw).hexdigest()==h:
                    data[p]=raw
                    self.stats['hits']+=1
                    continue
            missing.append(row)
        self.stats['blob_reads']=len(missing)
        for (path,h,_),raw in zip(missing,read_blobs(repo,missing)):
            self.put('b-'+h,raw.hex())
            data[path]=raw
        for path,h in self.oids.items():
            key='i-'+sha([path,h])
            row=self.get(key)
            if not row:
                row=self.facts(path,data[path])
                self.put(key,row)
            facts[path]=row
        paths={f['module']:p for p,f in facts.items()}
        self.edges={p:{paths[m] for m in direct_import_targets(f,paths)} for p,f in facts.items()}
        for p,deps in self.edges.items():
            for target in facts[p]['dynamic']:
                candidates=[q for q,f in facts.items() if f['module']==target]
                if len(candidates)==1:
                    deps.add(candidates[0])
                else:
                    facts[p]['unknown']=True
            deps.update(str(parent/'__init__.py') for parent in PurePosixPath(p).parents
                        if parent.parts and str(parent/'__init__.py') in facts and str(parent/'__init__.py')!=p)
        self.stats['unknown']=sorted(p for p,f in facts.items() if f['unknown'])
        return [data[p] for p,_,_ in selected]

    def options(self,path,text,files,analyze):
        companion='tests/test_'+PurePosixPath(path).stem+'.py'
        closure={path,companion}
        while True:
            new={x for p in closure for x in self.edges.get(p,())}-closure
            if not new:
                break
            closure.update(new)
        key='o-'+sha([path,sorted((p,self.oids.get(p)) for p in closure)])
        reusable=not closure.intersection(self.stats['unknown'])
        rows=self.get(key) if reusable else None
        if rows is None:
            self.stats['analyzed']+=1
            rows=analyze(path,text,files)
            if reusable:
                self.put(key,rows)
        else:
            self.stats['reused']+=1
        return rows
