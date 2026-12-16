"""Cumulative session checkpoints. Only accept known baselines, never sum overlapping sources."""
def check(ok, msg):
    if not ok:
        raise ValueError(msg)

def record(book, sid, seq, usage, category='Engineering', owner=''):
    check(sid and type(seq) is int and seq >= 0 and category in ('Management','Engineering','Review'), 'Invalid usage ID')
    item=book.setdefault(sid,dict(events={},owner=owner,category=category))
    row=[usage.get(k) for k in ('input_tokens','output_tokens','cached_input_tokens')] if isinstance(usage,dict) else None
    valid=row and all(type(x) is int and x>=0 for x in row) and row[2]<=row[0]
    if not valid:
        row=None
    old=item['events'].get(str(seq))
    if old is not None and old!=row or item['owner']!=owner or item['category']!=category:
        item['conflict']=True
    else:
        item['events'][str(seq)]=row
    return summarize(book)

def summarize(book):
    missing=[]
    parts={}
    for sid,item in book.items():
        rows=sorted((int(k),v) for k,v in item['events'].items())
        if item.get('conflict') or len(rows)<2 or any(k!=i or not v for i,(k,v) in enumerate(rows)):
            missing.append(sid)
            continue
        diffs=[[b-a for a,b in zip(x,y)] for (_,x),(_,y) in zip(rows,rows[1:])]
        if any(min(r)<0 or r[2]>r[0] for r in diffs):
            missing.append(sid)
            continue
        inp,out,cache=map(sum,zip(*diffs))
        parts[sid]=dict(input=inp,output=out,cached=cache,total=inp+out,owner=item['owner'],category=item['category'])
    known=sum(p['total'] for p in parts.values())
    return dict(known=known,total=known if not missing and parts else None,missing=missing,parts=parts)

ZERO=dict(input_tokens=0,output_tokens=0,cached_input_tokens=0)
