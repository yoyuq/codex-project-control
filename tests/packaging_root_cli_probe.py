import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

root=Path.cwd()
with tempfile.TemporaryDirectory() as folder:
    repo=Path(folder)
    for file,text in {
        'lib/pkg/__init__.py':'from pkg.sub import Thing\n',
        'lib/pkg/sub.py':'class Thing: pass\n',
        'setup.cfg':'[options]\npackage_dir =\n    = lib\n',
    }.items():
        p=repo/file;p.parent.mkdir(exist_ok=True,parents=True);p.write_text(text)
    env={**os.environ,'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null','GIT_ALLOW_PROTOCOL':'file'}
    def git(*a):
        subprocess.check_call(['git','-C',str(repo),'-c','user.name=Fixture','-c','user.email=fixture@example.invalid',*a],env=env)
    def commit():
        git('add','.');git('commit','-qm','freeze')
    def scan(*scope):
        return json.loads(subprocess.check_output([sys.executable,'-B','-m','roadmap.organize','scan',str(repo),
                                                    *[y for x in scope for y in ('--scope',x)]],cwd=root,env=env))
    git('init','-q');commit()
    baseline=scan('lib')
    assert not baseline.get('package_root_evidence')
    mapped=scan('lib','setup.cfg')
    assert mapped['package_root_evidence'][0]['root']=='lib'
    assert 'lib/pkg/sub.py' in [p for m in mapped['modules'].values() for p in m['paths']]
    assert len(mapped['contracts'])==1 and len(baseline['contracts'])==0
    (repo/'pyproject.toml').write_text('[tool.setuptools.package-dir]\n""="alt"\n');commit()
    collision=scan('lib','setup.cfg','pyproject.toml')
    assert not collision.get('package_root_evidence') and len(collision['contracts'])==0
    assert sum(u['reason']=='conflicting_package_root' for u in collision['unknown'])==2
    (repo/'setup.py').write_text('from setuptools import setup\nraise RuntimeError("must not execute")\nsetup(package_dir={"":"lib"})\n');commit()
    assert scan('lib','setup.py')['package_root_evidence'][0]['root']=='lib'
    (repo/'setup.py').write_text('from setuptools import setup\nsetup=lambda **k: None\nsetup(package_dir={"":"lib"})\n');commit()
    invalid=scan('lib','setup.py')
    assert not invalid.get('package_root_evidence') and any(u['reason']=='package_root_declaration_unresolved' for u in invalid['unknown'])
    (repo/'setup.cfg').write_text('[options]\npackage_dir =\n    = ../lib\n');commit()
    assert not scan('lib','setup.cfg').get('package_root_evidence')
    assert not scan('lib','pyproject.toml').get('package_root_evidence')
    print('7 CLI scenarios passed (source only, literal INI, conflict, inert setup.py, shadow, outside path, absent approved root)')
