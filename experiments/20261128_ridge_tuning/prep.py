# 离线重算 R6+R7 的多普勒谱，按多组 (thresh_db, search_hz) 预先算出每帧脊宽，存 npz
import os, sys, time, numpy as np
HERE=os.path.dirname(os.path.abspath(__file__)); ROOT=os.path.abspath(os.path.join(HERE,'..','..'))
ARC=os.path.join(ROOT,'data_archive','20261128')   # 仓库里的归档（实验室和家里都能用）
sys.path.insert(0, os.path.join(ROOT,'debug')); from load_h import load_h
P=lambda s: time.mktime(time.strptime('2026-11-28 '+s,'%Y-%m-%d %H:%M:%S'))
d=load_h(os.path.join(ARC,'h_logs','h_20261128_193433'))
t=d['t']; h=d['h']; ok=d['ok']
A,B=P('19:34:40'),P('20:34:30'); i0,i1=np.searchsorted(t,A),np.searchsorted(t,B)
h=h[i0:i1].astype(np.complex64); t=t[i0:i1]; ok=ok[i0:i1]
N=200; STEP=20; NFFT=256; win=np.blackman(N).astype(np.float32)
starts=np.arange(0,len(h)-N+1,STEP); tf=t[starts+N-1]; okf=ok[starts+N-1]
freqs=np.fft.fftshift(np.fft.fftfreq(NFFT,d=1/1000.)); c=int(np.argmin(np.abs(freqs))); bin_hz=freqs[1]-freqs[0]
DBS=[3,4,5,6]; SEARCH=[100,150,200]
out={f'r_{db}_{s}':np.zeros(len(starts),np.float32) for db in DBS for s in SEARCH}
for k0 in range(0,len(starts),20000):
    st=starts[k0:k0+20000]
    fr=np.lib.stride_tricks.sliding_window_view(h,N)[st]*win
    p=np.abs(np.fft.fftshift(np.fft.fft(fr,NFFT,axis=1),axes=1))**2
    med=np.median(p,axis=1,keepdims=True)
    for db in DBS:
        ab=p>med*10**(db/10)
        for s in SEARCH:
            K=int(np.floor(s/bin_hz+1e-9))
            r=np.cumprod(ab[:,c+1:c+1+K],axis=1).sum(1); l=np.cumprod(ab[:,c-K:c][:,::-1],axis=1).sum(1)
            out[f'r_{db}_{s}'][k0:k0+len(st)]=(r+l)*bin_hz
np.savez(os.path.join(HERE,'ridges.npz'), tf=tf, okf=okf, **out)
print('frames', len(starts), 'from', time.strftime('%H:%M:%S',time.localtime(tf[0])), 'to', time.strftime('%H:%M:%S',time.localtime(tf[-1])))
