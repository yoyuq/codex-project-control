"""Optional, local only. A hook cannot authorize a dispatch or accept a candidate."""
import json,sys,os
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent/'project-control/scripts'))
from core import Project
from native_bridge import refresh

def handle(root,stream):
    raw=stream.read(65537)
    if len(raw)>65536:return False
    e=json.loads(raw)
    if not isinstance(e,dict) or e.get('hook_event_name') not in ('SubagentStop','Stop','PostModelRequest'):return False
    if not e.get('cwd') or Path(e['cwd']).resolve(strict=True)!=root:return False
    c=Project(root)
    if not c.db.is_file():return False
    s=c.read()
    if not s.get('window') or not e.get('session_id') or e['session_id']!=s['controller']:return False
    return refresh(c)['changed']
if __name__=='__main__':
    try:
        if len(sys.argv)!=2 or not Path(sys.argv[1]).is_absolute():sys.exit(2)
        handle(Path(sys.argv[1]).resolve(strict=True),sys.stdin.buffer)
    except Exception:
        print('View out of date, Use sync to verify. ',file=sys.stderr)
        sys.exit(1)

