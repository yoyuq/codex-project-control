"""Local project-control entrypoint. No implicit dispatch on load or approval."""
import sys,argparse
from views import build,serve
from runner import execute
from compact import summary,inbox,verify_batch,prepare_revision,approved_cycle
from dispatch import wave,route_plan,checked_handoff
from quality import grade,advise,impact
from core import *
import ledger

def main():
    parser=argparse.ArgumentParser(description='项目总控 '+VERSION+'')
    parser.add_argument('--root',type=Path,default=Path.cwd())
    subs=parser.add_subparsers(dest='op',required=True)
    for name,fields in {'packet':'file','light':'file','native-open':'file','native-close':'file','native-recent':'','worklog':'ticket epoch phase text','digest':'module','drive':'digest epoch','authorize-drive':'digest epoch signature','signal':'','capacity':'file','sync':'','issue':'task digest epoch','receive':'ticket sid','here':'title owner file mode','pulse':'epoch','hold-change':'digest files','policy-replay':'','redirect-impact':'files','assess':'file','recall':'file','classify':'file','focus':'files','resume':'','prepare':'file','rate':'file','suggest-profile':'','peer-request':'file','peer':'file signature','estimate':'file','scope':'files','suite':'file','preflight':'file','meter-full':'epoch','receipts':'','next':'','snapshot':'source','inherit':'source digest','incident':'file','cost-links':'','critique':'file','review':'file','launch':'title controller model owner file','objective':'','exam':'key file','redirect-request':'file','redirect':'file signature','meter-open':'epoch','meter-close':'epoch','release-check':'file','economics':'file','compare':'file','doctor':'','merge-draft':'file keys','observe':'key module text source','learn':'','replay':'file','git-patch':'','guide':'key','inspect':'','trace':'query','init':'title controller model owner','request':'action','transfer-request':'controller model',
            'integrate':'digest epoch signature','rollback':'digest epoch signature','discard':'digest epoch signature',
            'recover':'digest epoch mode','adopt':'ticket digest epoch','plan':'file','approve':'digest ref','wave':'digest epoch','brief':'','delta':'cursor','cycle':'digest epoch','gate':'digest epoch','revision':'file','handoff':'epoch controller model key file signature','run':'task digest epoch','verify':'ticket epoch',
            'finish':'digest epoch','experience':'digest ref epoch','pause':'','takeover':'epoch controller model signature','view':'','serve':'port',
            'fact':'key text files','pref':'key text scope','status':'','audit':'file','grade':'key file','impact':'files','history':'mode','facts':'','check':'file','route':'file'}.items():
        sub=subs.add_parser(name)
        for f in fields.split():sub.add_argument(f,type=int if f in ('epoch','port') else str)
    for name in ('query','cursor','model'):subs.choices['digest'].add_argument('--'+name,default='')
    subs.choices['signal'].add_argument('cursor',nargs='?')
    subs.choices['resume'].add_argument('cursor',nargs='?')
    a=parser.parse_args();op=a.op;c=Project(a.root);result=None
    import mission
    load=lambda f:json.loads(Path(f).read_text('utf-8-sig'))
    import continuity
    if op in ('packet','light','native-open','native-close','native-recent'):
        import light40
        p=load(a.file) if op!='native-recent' else {}
        import hybrid41
        if op in ('light','packet'):
            print(dump(hybrid41.route(c,p) if op=='light' else hybrid41.packet(c,p)));return
        if op=='native-open':
            result=hybrid41.packet(c,p)
            row=light40.record(c,'open',p,result)
            row.update(route=result['route'],cardHash=result['digest'])
        else:row=light40.record(c,op[7:],p)
        print(dump(row));return
    if op=='digest':print(dump(__import__('brief34').digest(c,a.module,a.query,a.cursor,a.model)));return
    if op=='worklog':
        row=__import__('journal34').progress(c,a.ticket,a.epoch,a.phase,a.text)
        __import__('native_bridge').refresh(c)
        print(dump(row));return
    if op=='signal':print(dump(__import__('coordinator').delta(c,a.cursor)));return
    if op in ('drive','authorize-drive'):
        result=__import__('coordinator').drive(c,a.digest,a.epoch,getattr(a,'signature',None))
        print(dump(result))
        if result['outcome']=='exception':sys.exit(3)
        return
    if op=='capacity':
        recordset=load(a.file)
        cost=__import__('isolation').budget(recordset['rows'],recordset['controllers'],recordset['workers'])
        print(dump(cost))
        if cost['hardStop']:sys.exit(3)
        return
    if op=='sync':print(dump(__import__('native_bridge').refresh(c)));return
    if op in ('here','pulse','issue','receive'):
        import native_bridge
        result=native_bridge.run(c,a)
        __import__('native_bridge').refresh(c)
        print(dump(result));return
    if op=='hold-change':
        msg=__import__('strategy').hold(c,a.files.split(','),a.digest)
        __import__('native_bridge').refresh(c)
        print(dump(msg));return
    elif op=='policy-replay':print(dump(__import__('strategy').replay(c.read())));return
    elif op=='redirect-impact':print(dump(__import__('strategy').redirect(c,c.status(),a.files.split(','))));return
    elif op=='assess':print(dump(__import__('strategy').inspect(c,c.read(),load(a.file))));return
    elif op=='recall':print(dump(__import__('strategy').recall(c,c.read(),load(a.file))));return
    elif op=='classify':print(dump(__import__('strategy').level(load(a.file))));return
    elif op=='focus':print(dump(__import__('desk').focus(c,a.files.split(','))));return
    elif op=='resume':print(dump(__import__('desk').resume(c,a.cursor)));return
    elif op=='prepare':
        result=__import__('desk').prepare(c,load(a.file))
        __import__('native_bridge').refresh(c)
        print(dump(result));return
    elif op=='suggest-profile':print(dump(__import__('experience').export(c.read())));return
    elif op=='rate':result=__import__('experience').rate(c,load(a.file))
    elif op=='peer-request':print(dump(__import__('peer').request(c.read(),load(a.file))));return
    elif op=='peer':result=__import__('peer').submit(c,load(a.file),a.signature)
    elif op=='estimate':
        v=load(a.file)
        print(dump(__import__('portfolio').estimate(route_plan(c,v['plan']),v['rows'],v['controllers'],v['limit'])));return
    elif op=='scope':print(dump(__import__('retrieve').scope(c,a.files.split(','))));return
    elif op=='preflight':
        print(dump(__import__('integration').preflight(**load(a.file))));return
    elif op=='suite':result=__import__('integration').attach(c,a.file)
    elif op=='receipts':print(dump(__import__('certify').receipts(c)));return
    elif op=='next':print(dump(__import__('steer').recommend(c)));return
    elif op=='snapshot':
        snap=continuity.snapshot(Path(a.source))
        print(dump(dict(snapshot=snap,digest=mission.digest(snap))));return
    elif op=='inherit':result=continuity.inherit(c,Path(a.source),a.digest)
    elif op=='incident':result=continuity.incident(c,load(a.file))
    elif op=='cost-links':print(dump(__import__('scheduler').attribution(c.read())));return
    elif op=='critique':
        import review
        a1=review.inspect(c,c.read(),load(a.file))
        print(dump(a1))
        if a1['issues']:sys.exit(3)
        return
    elif op=='review':result=__import__('review').attach(c,load(a.file),Path(a.file).resolve().parent)
    elif op=='launch':c.init(a.title,a.controller,a.model,a.owner,load(a.file))
    elif op=='objective':print(dump(mission.brief(c.read())));return
    elif op=='exam':
        outcome=mission.assess(c,load(a.key),load(a.file))
        print(dump(outcome))
        if not outcome['passed']:sys.exit(3)
        return
    elif op=='redirect-request':
        mission.validate(load(a.file))
        print(dump(authority.request(c.read(),'redirect',load(a.file))));return
    elif op=='redirect':mission.redirect(c,load(a.file),a.signature)
    elif op=='init':c.init(a.title,a.controller,a.model,a.owner)
    elif op in ('request','transfer-request'):
        if op=='transfer-request':
            body=authority.request(c.read(),'takeover',dict(controller=a.controller,model=a.model,cap=authority.fingerprint(c.token)))
        else:body=authority.request(c.read(),a.action)
        print(dump(body));return
    elif op=='integrate':result=c.integrate(a.digest,a.epoch,'' if a.signature=='plan' else a.signature)
    elif op=='rollback':result=c.rollback(a.digest,a.epoch,a.signature)
    elif op=='discard':c.discard(a.digest,a.epoch,a.signature)
    elif op=='adopt':c.adopt(a.ticket,a.digest,a.epoch)
    elif op=='recover':
        from versions import recover
        check(a.mode in ('complete','abort'),'恢复方式须为 complete 或 abort')
        result=recover(c,a.digest,a.epoch,a.mode=='abort')
    elif op in ('meter-open','meter-close','meter-full'):
        import host
        result=host.stop(c,a.epoch) if op=='meter-close' else host.start(c,a.epoch,op=='meter-full')
    elif op in ('economics','release-check'):
        import host
        table=json.loads(Path(a.file).read_text('utf-8-sig'))
        result=host.economics(table) if op=='economics' else __import__('native_bridge').formal(table,a.file,__import__('native_bridge').tree_hash(Path(__file__).resolve().parents[1]))
        print(dump(result))
        if op=='release-check' and not result['passed']:sys.exit(3)
        return
    elif op=='compare':
        from compare import compare
        print(dump(compare(json.loads(Path(a.file).read_text('utf-8-sig')))));return
    elif op=='doctor':
        import adapters
        for key in adapters.GUIDES:adapters.guide(key)
        print(dump(dict(version=VERSION,guides=len(adapters.GUIDES),python=sys.version.split()[0],tools={x:bool(shutil.which(x)) for x in ('node','javac','java','g++','git','codex')},modelCalls=0)))
        return
    elif op=='merge-draft':
        import scheduler
        p=scheduler.merge(json.loads(Path(a.file).read_text('utf-8-sig')),a.keys.split(','))
        print(dump(route_plan(c,p)));return
    elif op=='observe':
        import learning
        learning.observe(c,a.key,a.module,a.text,a.source)
    elif op=='learn':
        import learning
        s=c.status()
        print(dump(dict(outcomes=__import__('experience').review(s),candidates=learning.candidates(s),lessons=learning.lessons(s))));return
    elif op=='replay':
        import learning
        print(dump(learning.audit(json.loads(Path(a.file).read_text('utf-8-sig')))));return
    elif op=='guide':
        import adapters
        print(adapters.guide(a.key));return
    elif op=='git-patch':
        import adapters
        print(adapters.patch(c));return
    elif op=='inspect':
        from knowledge import inventory
        print(dump(inventory(c,c.status())));return
    elif op=='trace':
        s=c.status()
        print(dump(list(ledger.lookup(s,c.event(None),a.query))));return
    elif op=='view':pass
    elif op in ('status','brief'):
        print(dump(summary(c)));return
    elif op=='delta':
        print(dump(inbox(c,a.cursor)));return
    elif op=='cycle':
        result=approved_cycle(c,a.digest,a.epoch)
        __import__('native_bridge').refresh(c)
        print(dump(result))
        if result.get('blocked') or result['summary']['issues']:sys.exit(3)
        return
    elif op=='gate':
        output=verify_batch(c,a.digest,a.epoch)
        __import__('native_bridge').refresh(c)
        print(dump(output))
        if output['state'] not in ('已验收','待体验'):sys.exit(3)
        return
    elif op=='revision':
        draft=prepare_revision(c,json.loads(Path(a.file).read_text(encoding='utf-8-sig')))
        print(dump(draft));return
    elif op=='serve':return serve(c,a.port)
    elif op=='plan' or op=='check' or op=='route':
        p=json.loads(Path(a.file).read_text(encoding='utf-8-sig'))
        p=route_plan(c,p)
        if op!='plan':
            validate(c.root,p)
            ledger.contract_guard(c.read(),p)
            from knowledge import review
            print(dump(dict(context=__import__('retrieve').preview(c.root,p),sessions=__import__('lifecycle').bind(c,c.read(),p),routes={k:t.get('routing',t['model']) for k,t in p['tasks'].items()},analysis=review(c.status(),p),mode=route(p),tasks=list(p['tasks']),delivery=p.get('delivery','inline'))));return
        result=c.plan(p)
        # Do not echo the entire plan, fingerprint map and summary twice.
        result=dict(oneCall=p.get('oneCall',False),models={k:t['model'] for k,t in p['tasks'].items() if t.get('model')},preview='views/rounds/R'+str(c.read()['rev'])+'/plan.md')
    elif op=='approve':c.approve(a.digest,a.ref)
    elif op=='pause':c.pause()
    elif op=='takeover':c.takeover(a.epoch,a.controller,a.model,a.signature)
    elif op=='handoff':
        result=checked_handoff(c,a.epoch,a.controller,a.model,*[json.loads(Path(f).read_text(encoding='utf-8-sig')) for f in (a.key,a.file)],signature=a.signature)
    elif op=='wave':result=wave(c,a.digest,a.epoch)
    elif op=='run':
        result=execute(c,a.task,a.digest,a.epoch)
        a0=c.read()['attempts'][result]
        if a0['state']!='待复验':print(dump({k:a0.get(k) for k in ('state','feedback','reason')}))
    elif op=='verify':result=c.verify(a.ticket,a.epoch)
    elif op=='finish':result=c.finish(a.digest,expected_epoch=a.epoch)
    elif op=='experience':result=c.finish(a.digest,a.ref,a.epoch)
    elif op=='fact':c.fact(a.key,a.text,a.files.split(','))
    elif op=='pref':c.pref(a.key,a.text,a.scope)
    elif op=='grade':
        print(dump(grade(*[json.loads(Path(f).read_text(encoding='utf-8-sig')) for f in (a.key,a.file)])));return
    elif op=='history':
        print(dump(advise(c.status(),a.mode)));return
    elif op=='impact':
        s=c.status();files=a.files.split(',')
        print(dump(dict(inferred=__import__('review').impact(c,s,files),current=impact(s,files),accepted=ledger.impact(s,files),review=ledger.suggest(c.root,s,files))));return
    elif op=='facts':
        print(dump(c.status()['facts']));return
    elif op=='audit':
        rows=json.loads(Path(a.file).read_text(encoding='utf-8-sig'))
        book={}
        for e in rows:record(book,e['session'],e['seq'],e['usage'],e.get('category','工程'))
        print(dump(summarize(book)));return
    __import__('native_bridge').refresh(c)
    snapshot=summary(c)
    if op in ('plan','approve','fact','pref','view','init','verify','run') and not any(snapshot[k] for k in ('issues','missing','expiredCount')) and '待核实' not in snapshot['state']:
        fields=['cursor','epoch','round','state','known','version','delivery']
        if op=='plan':fields+=['hash']
        snapshot={k:snapshot[k] for k in fields}
    print(dump(dict(result=result,summary=snapshot)))
    if op=='handoff' and not result['passed']:sys.exit(3)
    if op=='wave' and any('blocked' in x or c.read()['attempts'][x['ticket']]['state']!='待复验' for x in result):sys.exit(3)
    if op=='run' and c.read()['attempts'][result]['state']!='待复验' or op=='verify' and result!='复验通过':sys.exit(3)

if __name__=='__main__':
    try:main()
    except (ValueError,OSError,KeyError,TypeError,IndexError,sqlite3.Error,subprocess.SubprocessError) as e:
        print('未执行或需核对 · '+str(e),file=sys.stderr);sys.exit(2)
