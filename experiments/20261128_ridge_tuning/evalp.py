import csv, os, time, numpy as np, itertools, sys
HERE=os.path.dirname(os.path.abspath(__file__)); ROOT=os.path.abspath(os.path.join(HERE,'..','..'))
P=lambda s: time.mktime(time.strptime('2026-11-28 '+s,'%Y-%m-%d %H:%M:%S'))
L=os.path.join(ROOT,'data_archive','20261128','sessions_raw')+'/'   # bridge 会话 / NTG / 六状态 / ping（归档里叫 sessions_raw）
R=np.load(os.path.join(HERE,'ridges.npz')); tf=R['tf']   # ridges.npz 先跑 prep.py 生成
# 真值
n=list(csv.DictReader(open(L+'ntg_20261128_193435.csv'))); nout=[]; cur=None
for r in n:
    u=float(r['unix_time']); bad=r['master_valid']=='0'
    if bad and cur is None: cur=u
    if not bad and cur is not None: nout.append(cur); cur=None
dp=list(csv.DictReader(open(L+'dataplane_20261128_193435.csv'))); okp=[float(r['unix_time']) for r in dp if r['ok']=='1']
pgap=[a for a,b in zip(okp,okp[1:]) if b-a>=3]
st=[r for r in csv.DictReader(open(L+'ntgstate_20261128_193435.csv')) if r['ok']=='1']; down=[]; cur=None
for r in st:
    u=float(r['unix_time']); good=(r['modem_sync_status']=='同期中' and r['auth_status']=='認証中' and r['signal_rx_status']=='正常')
    if not good and cur is None: cur=u
    if good and cur is not None: down.append((cur,u)); cur=None
slots=[]
for a,b,ex in [('19:39:30','19:57:00',[]),('20:06:30','20:24:00',[('20:19:30','20:20:30')])]:
    S=P(a)
    while S<=P(b)+0.1:
        if not any(x<=S-3 and y>=S for x,y in down) and not any(P(p)<=S<=P(q) for p,q in ex): slots.append(S)
        S+=30
win_mask=np.zeros(len(tf),bool)
for a,b in [('19:39:25','19:57:25'),('20:06:25','20:24:25')]: win_mask|=(tf>=P(a))&(tf<P(b))
evN=[x for x in nout if any(S-5<=x<S+25 for S in slots)]; evP=[x for x in pgap if any(S-5<=x<S+25 for S in slots)]
def accum(r,thr,W=8,enter=200,ex_=20,hold=4,cap=100):
    e=np.clip(r-thr,0,cap); E=np.convolve(e,np.ones(W),'full')[:len(e)]
    on=np.zeros(len(e),bool); pres=False; low=0
    El=E.tolist(); 
    for i,v in enumerate(El):
        if pres:
            low=low+1 if v<ex_ else 0
            if low>=hold: pres=False; low=0
        elif v>=enter: pres=True; low=0
        on[i]=pres
    return on
def metrics(on):
    onset=tf[1:][on[1:]&~on[:-1]]
    def leads(evs):
        out=[]
        for x in evs:
            before=onset[(onset<=x)&(onset>=x-10)]
            if len(before): out.append(x-before[-1])
            else:
                after=onset[(onset>x)&(onset<=x+3)]
                out.append(-(after[0]-x) if len(after) else np.nan)
        return np.array(out)
    lp=leads(evP); ln=leads(evN)
    duty=on[win_mask].mean(); epm=((onset>=P('19:39:25'))&(onset<P('19:57:25'))|(onset>=P('20:06:25'))&(onset<P('20:24:25'))).sum()/((18+18)*1.0)
    return lp,ln,duty,epm,onset
if __name__=='__main__':
    # 1) 复现性检查
    import numpy as np
    z=np.load(L+'isac_20261128_193435_p001.npz',allow_pickle=True); live=np.array([a/1000 for a,s in zip(z['det_t_ms'],z['det_state']) if s==1])
    lp,ln,duty,epm,onset=metrics(accum(R['r_6_100'],90))
    m=[np.min(np.abs(live-o)) for o in onset if (o>=P('19:39:25'))&(o<P('20:24:25'))]
    print(f'复现检查：离线默认参数的报警起点 {len(m)} 个，其中与线上相差 <0.1 s 的 {np.mean(np.array(m)<0.1)*100:.0f}%，中位差 {np.median(m)*1000:.0f} ms')
    print(f'有效排定 {len(slots)} 个；其中 ping 中断 {len(evP)} 次、NTG 失步 {len(evN)} 次')
    def row(name,lp,ln,duty,epm):
        g=lambda a: a[~np.isnan(a)]
        return (f"{name:30s} 对ping 中位 {np.nanmedian(lp):+.2f}s ≥0.5s {np.mean(g(lp)>=0.5)*100:3.0f}% ≥1s {np.mean(g(lp)>=1)*100:3.0f}% 漏/晚 {np.sum(np.isnan(lp)|(lp<0)):2d} | "
                f"对NTG 中位 {np.nanmedian(ln):+.2f}s ≥1s {np.mean(g(ln)>=1)*100:3.0f}% | 报警占时 {duty*100:4.1f}% 报警次数/分钟 {epm:4.1f}")
    print(row('默认 6dB/±100/90Hz/W8/200', lp,ln,duty,epm))
    res=[]
    for db,s,thr in itertools.product([3,4,5,6],[100,150,200],[40,50,60,70,80,90,110,130]):
        if thr>=2*s: continue
        lp,ln,duty,epm,_=metrics(accum(R[f'r_{db}_{s}'],thr)); res.append(((db,s,thr),lp,ln,duty,epm))
    np.save(os.path.join(HERE,'res1.npy'), np.array([(k[0],k[1],k[2],np.nanmedian(lp),np.mean(lp[~np.isnan(lp)]>=1),np.sum(np.isnan(lp)|(lp<0)),np.nanmedian(ln),duty,epm) for k,lp,ln,duty,epm in res]))
    print('\n按"报警占时"分档，每档里对 ping 提前量中位最大的参数：')
    for lo,hi in [(0,5),(5,10),(10,15),(15,20),(20,30),(30,50),(50,101)]:
        cand=[x for x in res if lo<=x[3]*100<hi and np.sum(np.isnan(x[1])|(x[1]<0))<=3]
        if not cand: continue
        best=max(cand,key=lambda x: np.nanmedian(x[1]))
        k=best[0]; print(row(f'[{lo:2d}-{hi:3d}%] {k[0]}dB/±{k[1]}/{k[2]}Hz', best[1],best[2],best[3],best[4]))
