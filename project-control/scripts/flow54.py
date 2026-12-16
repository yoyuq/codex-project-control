"""Local state exchange for approved RC48-compatible plans. No CLI models."""
from long48 import *
import secrets
def put_once(path,data):
    tmp=path.with_name('.'+uuid.uuid4().hex)
    try:
        tmp.write_text(dump(data),'utf8')
        os.link(tmp,path)
    finally:tmp.unlink(missing_ok=True)
def validate_id(x):
    check(isinstance(x,str) and re.fullmatch('[a-z][a-z0-9_-]{0,32}',x),'lane')
    return x
class Channel:
    def __init__(self,d):
        self.d=Path(d).resolve(strict=True)
    def hand(self,k):
        return local(self.d,'out-'+validate_id(k)+'.json')
    def ack(self,ticket):
        check(re.fullmatch('[a-f0-9]{16}',ticket),'ticket')
        return local(self.d,'in-'+ticket+'.json')
    def send(self,k,card):
        path=self.hand(k);tmp=path.with_name('.'+uuid.uuid4().hex)
        tmp.write_text(dump(card),'utf8')
        for n in range(80):
            try:os.replace(tmp,path);return
            except PermissionError:
                if n==79:raise
                time.sleep(.05)
    def exchange(self,k,token=None,note=None,timeout=420):
        path=self.hand(k)
        if token:
            cur=read(path)
            check(cur.get('ticket')==token and cur['lane']==k,'stale')
            text=clean(note);check(text,'invalid note')
            put_once(self.ack(token),dict(ticket=token,lane=k,note=text))
        end=time.monotonic()+timeout
        while time.monotonic()<end:
            if path.is_file():
                v=read(path)
                if not token or v.get('ticket')!=token:return v
            time.sleep(.35)
        raise TimeoutError('check driver before retry')


class Coordinator(Channel):
    def __init__(self,d):
        super().__init__(d)
        self.service=Service(self.d)
        self.plan=self.service.plan
    def collect(self,cards,limit):
        end=time.monotonic()+limit;got={};last=None
        while len(got)<len(cards):
            check(time.monotonic()<end,'missing receipt')
            for k,t in cards.items():
                if k in got:continue
                path=self.ack(t)
                if not path.exists():continue
                r=read(path);check(r['lane']==k and r['ticket']==t,'invalid receipt')
                last=self.service.submit(k,t,r['note']);got[k]=r
                self.service.render()
            if len(got)<len(cards):time.sleep(.25)
        check(last and last['status'] in ('pass','retry','blocked'),'barrier mismatch')
        return last
    def close_channels(self,keys,status):
        for k in keys:self.send(k,dict(status=status))
    def run(self,epoch,last,timeout=900):
        svc=self.service
        with svc.transaction() as (rows,_):
            i,leases,_,lead,_=svc.context(rows)
            check(not leases and i<last<=len(self.plan['rounds']) and lead['epoch']==epoch,'stale run')
        keys=list(self.plan['rounds'][i]['work'])
        check(all(set(w['work'])==set(keys) for w in self.plan['rounds'][i:last]),'split at lane change')
        fault=''
        try:
            while i<last:
                cards={k:svc.claim(k,lead['lead']+'.'+k,epoch) for k in keys}
                for k,c in cards.items():self.send(k,self.message(k,c,fault))
                result=self.collect({k:c['ticket'] for k,c in cards.items()},timeout)
                if result['status']=='blocked':raise ValueError('repair limit')
                fault=result.get('tail','')
                if result['status']=='pass':i+=1
            state='closed' if last==len(self.plan['rounds']) else 'handoff'
            if state=='closed':svc.verify()
            self.close_channels(keys,state)
            return dict(status=state,through=i)
        except Exception:
            self.close_channels(keys,'stop');raise
    def message(self,k,c,fault):
        return dict(lane=k,**c,fault=fault)


    def excerpts(self,t,known):
        out=[];seen={}
        for q in t.get('focus',[]):
            f=q['file']
            check(f in {x for m in self.plan['modules'].values() for x in m['paths']},'undeclared source')
            p=local(self.service.root,f)
            if not p.exists():continue
            lines=p.read_text('utf8').splitlines()
            matches=[i for i,line in enumerate(lines) if q['anchor'] in line]
            check(len(matches)==1,'source anchor mismatch '+f)
            j=matches[0];before=q.get('before',2);after=q.get('after',8)
            check(0<=before<=40 and 0<=after<=60,'oversized focus')
            text='\n'.join(lines[max(0,j-before):j+after+1])
            sig=sha(text.encode());key=f+'#'+q['anchor'];seen[key]=sig
            if known.get(key)!=sig:out.append([f,text])
        check(len(dump(out).encode())<=6000,'focus exceeds budget')
        return out,seen
class Compact(Coordinator):
    def message(self,k,c,fault):
        card=dict(c);ticket=card.pop('ticket');i=card['round']-1
        task=self.plan['rounds'][i]['work'][k]
        if not hasattr(self,'seen'):self.seen={}
        old=self.seen.get(k,{}) if not fault else {}
        excerpts,hashes=self.excerpts(task,old.get('hashes',{}))
        rules=card['rules']
        card['rules']={n:v for n,v in rules.items() if old.get('rules',{}).get(n)!=v}
        dropped=sorted(set(old.get('rules',{}))-rules.keys())
        if dropped:card['outOfScope']=dropped
        self.seen[k]=dict(hashes=hashes,rules=rules)
        msg=dict(lane=k,ticket=ticket,**card)
        if excerpts:msg['source']=excerpts
        if fault:msg['repair']=fault
        return msg

def ledger(rows,plan):
    m=memory(rows);modules=plan['modules']
    events=[];owners={}
    for r in rows:
        if r['kind']!='pass':continue
        i=r['round'];wave=plan['rounds'][i-1]
        for lane,t in wave['work'].items():
            for mod in t['modules']:
                owners.setdefault(mod,[]).append([i,r['work'][lane]['owner'],r['proof']])
        events.append(dict(round=i,affected=r['affected'],edges=r['edges'],proof=r['hash'],decisions=r['decisions'],version=sha(dump(r['base']).encode())))
    return dict(active=m['active'],issues=m['issues'],history=events,modules={k:dict(paths=v['paths'],maintainers=owners.get(k,[])) for k,v in modules.items()})
class Durable(Compact):
    def hand(self,k):
        return local(self.d,'epoch-'+str(int(self.epoch))+'-'+validate_id(k)+'.json')
    def checkpoint(self):
        with self.service.transaction() as (rows,_):
            self.service.context(rows)
            for r in rows:
                if 'proof' in r:check(digest(local(self.d,r['proof']))==r['hash'],'changed proof')
            data=ledger(rows,self.plan)
            data['events']=len(rows);data['head']=sha(dump(rows[-1]).encode())
            persist(self.d/'architecture.json',dump(data))
            return data
    def collect(self,cards,limit):
        out=super().collect(cards,limit)
        self.checkpoint()
        return out
    def run(self,epoch,last,timeout=900):
        self.epoch=epoch
        self.checkpoint()
        return super().run(epoch,last,timeout)

def route(p,start=0):
    check(0<=start<len(p['rounds']),'bad start')
    if p.get('risk')!='ordinary' or p.get('breaking') or p.get('migration') or not p.get('confirmed'):return dict(mode='review')
    first=p['rounds'][start];keys=sorted(first['work'])
    if len(keys)>2 or not keys:return dict(mode='split')
    end=start
    for w in p['rounds'][start:]:
        if sorted(w['work'])!=keys:break
        occupied=set()
        for task in w['work'].values():
            paths={x.casefold() for x in task['writes']}
            if occupied&paths:return dict(mode='split')
            occupied.update(paths)
        end+=1
        if w.get('handoff') or w.get('complexity')=='high' or end-start>=p.get('maxBlock',3):break
    return dict(mode=('parallel' if len(keys)>1 else 'single'),lanes=keys,through=end,lifetime='reuse' if end-start>1 else 'short')
class Driver(Durable):
    def execute(self,timeout=900):
        with self.service.transaction() as (rows,_):
            i,_,_,lead,_=self.service.context(rows)
        strategy=route(self.plan,i)
        check(strategy['mode'] in ('parallel','single'),'requires review or split')
        persist(self.d/('route-'+str(lead['epoch'])+'.json'),dump(strategy))
        return self.run(lead['epoch'],strategy['through'],timeout)
def bridge(folder,epoch,lane,*args):
    c=object.__new__(Durable);Channel.__init__(c,folder);c.epoch=int(epoch)
    check(len(args) in (0,2),'expected ticket and note together')
    return c.exchange(lane,*args)


if __name__=='__main__':
    d,op,*args=sys.argv[1:]
    if op=='exchange':out=bridge(d,*args)
    else:
        driver=Driver(d);svc=driver.service
        if op=='drive':out=driver.execute()
        elif op=='route':
            with svc.transaction() as (rows,_):out=route(driver.plan,svc.context(rows)[0])
        elif op in ('start','verify','brief','render','handoff','recover'):
            out=getattr(svc,op)(*args);svc.render();driver.checkpoint()
        else:raise ValueError('invalid operation')
    print(dump(out))

