"""Local text-only catalog for approved, tool-free, read-only Codex workers."""
import json,subprocess,tempfile,hashlib
from pathlib import Path
from contextlib import contextmanager
def catalog(exe='codex'):
    p=subprocess.run([exe,'debug','models','--bundled'],capture_output=True,check=True,timeout=25)
    original=json.loads(p.stdout)
    models=[]
    for m in original['models']:
        if m['slug'] in ('gpt-6.3-astra','gpt-6.2-sol'):
            models.append(dict(m,experimental_supported_tools=[],supports_search_tool=False,tool_mode=None,apply_patch_tool_type=None,shell_type='disabled'))
    if len(models)!=2:raise ValueError('Host model catalog changed')
    return dict(models=models)
def encoded():
    return json.dumps(catalog(),sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()
def identity():
    return hashlib.sha256(encoded()).hexdigest()
@contextmanager
def text_only(expected=None):
    body=encoded()
    if expected and hashlib.sha256(body).hexdigest()!=expected:raise ValueError('Runtime model catalog changed')
    with tempfile.TemporaryDirectory() as tmp:
        f=Path(tmp)/'text-only.json'
        f.write_bytes(body)
        yield ['-c','model_catalog_json='+json.dumps(f.as_posix())]

