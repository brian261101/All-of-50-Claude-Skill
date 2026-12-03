"""Moving flow: pathlines with the CFD travel time, drawn as comets that run downstream at the true local speed.

flow(...) writes output/anim/<name>_flow.html (one self-contained file: WebGL2, orbit, speed and explode sliders, works offline),
output/anim/lines.npz (read by fc_animate.py: the same motion live in FreeCAD) and, with video=True, <name>_flow.mp4 (PyAV).
Both engines call it; the pathlines come from vtkio.trace (arrays Temperature_C, Speed_m_s, IntegrationTime in ms, cell SeedIds).
"""
import base64
import json
import os

import numpy as np
import vtk
from vtk.util.numpy_support import numpy_to_vtk, vtk_to_numpy

import vtkio as V


# ------------------------------------------------------------------------------------------------------ pathlines
def load_lines(path, step, min_len):
    """[(points (m, 3) mm, time (m) s, T (m) C, speed (m) m/s)], backward and forward halves of a seed joined"""
    rd = vtk.vtkXMLPolyDataReader(); rd.SetFileName(path); rd.Update()
    o = rd.GetOutput()
    if not o.GetNumberOfLines():
        return []
    P = vtk_to_numpy(o.GetPoints().GetData()).astype(float)
    pd = o.GetPointData()
    t, T, sp = (vtk_to_numpy(pd.GetArray(n)).astype(float) for n in ("IntegrationTime", "Temperature_C", "Speed_m_s"))
    sid = o.GetCellData().GetArray("SeedIds")
    sid = vtk_to_numpy(sid) if sid else np.arange(o.GetNumberOfLines())
    con = vtk_to_numpy(o.GetLines().GetConnectivityArray())
    off = vtk_to_numpy(o.GetLines().GetOffsetsArray())
    halves = {}
    for i in range(len(off) - 1):
        ids = con[off[i]:off[i + 1]]
        if len(ids) > 1:
            halves.setdefault(int(sid[i]), []).append(ids)
    out = []
    for s, hs in halves.items():
        back = [h for h in hs if t[h[-1]] < t[h[0]]]
        fwd = [h for h in hs if t[h[-1]] >= t[h[0]]]
        ids = np.concatenate([back[0][::-1] if back else np.zeros(0, int), (fwd[0][1:] if back else fwd[0]) if fwd else np.zeros(0, int)]).astype(int)
        if len(ids) < 3:
            continue
        p, q = P[ids], t[ids] / 1000.0
        d = np.concatenate([[0], np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))])
        if d[-1] < min_len:
            continue
        n = max(3, int(d[-1] / step) + 1)
        x = np.linspace(0, d[-1], n)
        keep = np.concatenate([[True], np.diff(d) > 1e-9])
        f = lambda v: np.interp(x, d[keep], v[keep])  # noqa: E731
        out.append((np.column_stack([f(p[:, j]) for j in range(3)]), np.maximum.accumulate(f(q)), f(T[ids]), f(sp[ids])))
    return out


# ------------------------------------------------------------------------------------------------------ body meshes
def tri(pd, reduce=0.0):
    c = vtk.vtkTriangleFilter(); c.SetInputData(pd)
    k = vtk.vtkCleanPolyData(); k.SetInputConnection(c.GetOutputPort()); k.Update()
    o = k.GetOutput()
    if reduce > 0 and o.GetNumberOfPolys() > 3000:
        q = vtk.vtkQuadricDecimation(); q.SetInputData(o); q.SetTargetReduction(reduce); q.Update()
        o = q.GetOutput()
    if not o.GetNumberOfPolys():
        return None
    return vtk_to_numpy(o.GetPoints().GetData()).astype(np.float32), vtk_to_numpy(o.GetPolys().GetData()).reshape(-1, 4)[:, 1:].astype(np.uint32)


def stl_mesh(path, x0=None, x1=None, target=9000):
    r = vtk.vtkSTLReader(); r.SetFileName(path); r.Update()
    pd = r.GetOutput()
    if x0 is not None:
        c = vtk.vtkClipPolyData(); c.SetInputData(pd); c.SetClipFunction(V.box(x0, x1, -1e5, 1e5, -1e5, 1e5)); c.InsideOutOn(); c.Update()
        pd = c.GetOutput()
    n = pd.GetNumberOfPolys()
    return tri(pd, max(0.0, 1 - target / n) if n > target else 0.0) if n else None


# ------------------------------------------------------------------------------------------------------ html
def b64(a):
    return base64.b64encode(np.ascontiguousarray(a).tobytes()).decode()


def quant(p):
    lo, hi = p.min(0), p.max(0)
    s = np.maximum(hi - lo, 1e-6)
    return [float(x) for x in lo], [float(x) for x in s], np.round((p - lo) / s * 65535).astype(np.uint16)


def html(path, meta, meshes, streams):
    M, S = [], []
    for m in meshes:
        lo, s, q = quant(m["p"])
        e = {k: m[k] for k in ("name", "group", "part", "color", "opacity")}
        e.update(lo=lo, s=s, np=len(m["p"]), nt=len(m["t"]), pos=b64(q), idx=b64(m["t"].astype(np.uint32)), vis=m.get("vis", True))
        if m.get("T") is not None:
            a, b = meta["T"]
            e["T"] = b64(np.clip((m["T"] - a) / (b - a) * 255, 0, 255).astype(np.uint8))
        M.append(e)
    for st in streams:
        L = st["lines"]
        if not L:
            continue
        p = np.concatenate([x[0] for x in L])
        lo, s, q = quant(p)
        a, b = meta["T"]
        sp = np.concatenate([x[3] for x in L])
        S.append(dict(name=st["name"], w=st.get("w", 1.0), a=st.get("a", .95), label=st["label"], part=st["part"], period=st["period"], vmax=st["vmax"], lo=lo, s=s, n=[len(x[0]) for x in L], pos=b64(q),
                      t=b64(np.concatenate([x[1] for x in L]).astype(np.float32)), T=b64(np.clip((np.concatenate([x[2] for x in L]) - a) / (b - a) * 255, 0, 255).astype(np.uint8)),
                      v=b64(np.clip(sp / st["vmax"] * 255, 0, 255).astype(np.uint8))))
    doc = HTML.replace("/*DATA*/", json.dumps(dict(meta, meshes=M, streams=S), ensure_ascii=False)).replace("@TITLE@", meta["title"])
    open(path, "w", encoding="utf-8", newline="\n").write(doc)
    print("  %s: %d kB, %d meshes, %s" % (os.path.basename(path), os.path.getsize(path) // 1024, len(M), ", ".join("%s %d lines" % (s["name"], len(s["n"])) for s in S)))


HTML = r"""<!doctype html><html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>@TITLE@</title><style>
:root{--bg:#f3f5f8;--fg:#1b2430;--card:rgba(255,255,255,.90);--line:#cfd7e0;--acc:#16324f}
body.dark{--bg:#10151d;--fg:#e8edf3;--card:rgba(24,31,42,.90);--line:#334050;--acc:#8fb8e6}
html,body{margin:0;height:100%;overflow:hidden;background:var(--bg);color:var(--fg);font:14px/1.4 "Segoe UI",Arial,sans-serif}
canvas{position:fixed;inset:0;width:100vw;height:100vh;display:block;touch-action:none}
#p{position:fixed;left:14px;top:14px;width:250px;max-height:calc(100vh - 28px);overflow:auto;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 14px;box-sizing:border-box}
#p h1{font-size:16px;margin:0 0 2px;color:var(--acc)}#p small{display:block;color:inherit;opacity:.75;margin-bottom:8px}
#p label{display:flex;align-items:center;gap:8px;margin:5px 0;cursor:pointer}#p .r{display:block;margin:9px 0 2px}#p .r span{float:right;opacity:.8;font-variant-numeric:tabular-nums}
#p input[type=range]{width:100%;accent-color:var(--acc)}#p input[type=checkbox]{accent-color:var(--acc);width:16px;height:16px}
#p .b{display:flex;flex-wrap:wrap;gap:6px;margin-top:9px}#p button{flex:1 1 30%;font:inherit;padding:5px 6px;border:1px solid var(--line);border-radius:6px;background:transparent;color:inherit;cursor:pointer}
#p button:hover,#p button:focus-visible{border-color:var(--acc);outline:none}#p hr{border:0;border-top:1px solid var(--line);margin:9px 0}
#g{position:fixed;right:18px;bottom:18px;background:var(--card);border:1px solid var(--line);border-radius:8px;padding:9px 12px;width:min(360px,60vw);box-sizing:border-box}
#g canvas{position:static;width:100%;height:14px;border-radius:3px}#g div{display:flex;justify-content:space-between;font-size:12px;font-variant-numeric:tabular-nums}
.l{position:fixed;left:0;top:0;font-weight:600;font-size:13px;white-space:nowrap;pointer-events:none;background:var(--card);padding:1px 7px;border-radius:5px;will-change:transform}
#n{position:fixed;left:50%;bottom:10px;transform:translateX(-50%);font-size:12px;opacity:.7}
@media(max-width:700px){#p{width:200px;font-size:12px}#n{display:none}}
</style></head><body><canvas id="c"></canvas><div id="p"><h1 id="h"></h1><small id="s"></small><div id="tg"></div>
<div class="r">Tốc độ <span id="vs"></span></div><input id="sp" type="range" min="0" max="3" step="0.05" value="1" aria-label="Tốc độ">
<div class="r">Tách rời assembly <span id="ve"></span></div><input id="ex" type="range" min="0" max="1" step="0.01" value="0" aria-label="Tách rời">
<div class="r">Độ dày vệt <span id="vw"></span></div><input id="wd" type="range" min="1" max="6" step="0.25" value="2.5" aria-label="Độ dày">
<div class="b"><button id="pl">Dừng</button><button id="cm">Màu: nhiệt độ</button><button id="ar">Tự xoay</button></div>
<div class="b"><button data-v="iso">Iso</button><button data-v="front">Trước</button><button data-v="top">Trên</button><button data-v="left">Trái</button><button id="dk">Nền tối</button></div></div>
<div id="g"><div><span id="gt"></span></div><canvas id="gc" width="256" height="1"></canvas><div id="gl"></div></div><div id="n">Kéo chuột: xoay · Cuộn: phóng · Chuột phải: dời</div><div id="lb"></div>
<script>
const D=/*DATA*/;
const $=i=>document.getElementById(i),cv=$('c'),gl=cv.getContext('webgl2',{antialias:true,alpha:false});
if(!gl){document.body.innerHTML='<p style="padding:30px">Trình duyệt này không hỗ trợ WebGL2. Hãy mở bằng Edge hoặc Chrome mới.</p>';throw 0}
const buf=s=>{const b=atob(s),u=new Uint8Array(b.length);for(let i=0;i<b.length;i++)u[i]=b.charCodeAt(i);return u.buffer};
const TURBO=`vec3 turbo(float x){vec4 k=vec4(1.,x,x*x,x*x*x);vec2 j=k.zw*k.z;return clamp(vec3(dot(k,vec4(.13572138,4.6153926,-42.66032258,132.13108234))+dot(j,vec2(-152.94239396,59.28637943)),dot(k,vec4(.09140261,2.19418839,4.84296658,-14.18503333))+dot(j,vec2(4.27729857,2.82956604)),dot(k,vec4(.1066733,12.64194608,-60.58204836,110.36276771))+dot(j,vec2(-89.90310912,27.34824973))),0.,1.);}
vec3 viri(float t){vec3 a=vec3(.2777,.0054,.3341),b=vec3(.1051,1.4046,1.3846),c=vec3(-.3309,.2148,.0951),d=vec3(-4.6342,-5.7991,-19.3324),e=vec3(6.2283,14.1799,56.6906),f=vec3(4.7764,-13.7451,-65.353),g=vec3(-5.4355,4.6459,26.3124);return clamp(a+t*(b+t*(c+t*(d+t*(e+t*(f+t*g))))),0.,1.);}
vec3 cmap(int m,float t){return m==0?turbo(mix(.06,.96,t)):viri(t);}`;
const prog=(v,f)=>{const p=gl.createProgram();for(const[t,s]of[[gl.VERTEX_SHADER,v],[gl.FRAGMENT_SHADER,f]]){const o=gl.createShader(t);gl.shaderSource(o,'#version 300 es\nprecision highp float;precision highp int;\n'+s);gl.compileShader(o);if(!gl.getShaderParameter(o,gl.COMPILE_STATUS))throw gl.getShaderInfoLog(o);gl.attachShader(p,o)}gl.linkProgram(p);if(!gl.getProgramParameter(p,gl.LINK_STATUS))throw gl.getProgramInfoLog(p);const u={};for(let i=0;i<gl.getProgramParameter(p,gl.ACTIVE_UNIFORMS);i++){const n=gl.getActiveUniform(p,i).name;u[n]=gl.getUniformLocation(p,n)}return{p,u}};
const pm=prog(`in vec3 aP;in float aT;uniform mat4 uV,uM;uniform vec3 uO;out vec3 vP;out float vT;void main(){vec4 q=uV*vec4(aP+uO,1.);vP=q.xyz;vT=aT;gl_Position=uM*q;}`,
TURBO+`in vec3 vP;in float vT;uniform vec4 uC;uniform int uUse;out vec4 o;void main(){vec3 n=normalize(cross(dFdx(vP),dFdy(vP)));float d=abs(dot(n,normalize(-vP)));vec3 c=uUse==1?cmap(0,vT):uC.rgb;float a=uC.a;if(a<.99){a=a*(.22+2.6*pow(1.-d,2.4));o=vec4(c*(.75+.25*d),min(a,.85));}else o=vec4(c*(.42+.58*d),1.);}`);
const pl=prog(`in vec3 aP,aG;in float aD,aS,aT,aV,aH;uniform mat4 uV,uM;uniform vec3 uO;uniform vec2 uR;uniform float uW;out float vS,vT,vVv,vH,vD;void main(){mat4 m=uM*uV;vec4 p=m*vec4(aP+uO,1.),q=m*vec4(aP+uO+aG*uW*0.+aG*8.,1.);vec2 d=(q.xy/q.w-p.xy/p.w)*uR;float l=length(d);d=l>1e-5?d/l:vec2(1.,0.);p.xy+=vec2(-d.y,d.x)*aD*uW*2./uR*p.w;vS=aS;vT=aT;vVv=aV;vH=aH;vD=aD;gl_Position=p;}`,
TURBO+`in float vS,vT,vVv,vH,vD;uniform float uTm,uP,uB,uA;uniform int uMd;out vec4 o;void main(){float f=fract((vS-uTm)/uP+vH);float h=f<.74?pow(f/.74,1.7):0.;float e=1.-smoothstep(.5,1.,abs(vD));float a=(uB+(1.-uB)*h)*e*uA;if(a<.015)discard;vec3 c=cmap(uMd,uMd==0?vT:vVv);o=vec4(mix(c,vec3(1.),.35*smoothstep(.62,.74,f)*step(f,.74)),a);}`);
const vb=(d,loc,n,type,norm,p)=>{const b=gl.createBuffer();gl.bindBuffer(gl.ARRAY_BUFFER,b);gl.bufferData(gl.ARRAY_BUFFER,d,gl.STATIC_DRAW);const l=gl.getAttribLocation(p.p,loc);if(l>=0){gl.enableVertexAttribArray(l);gl.vertexAttribPointer(l,n,type,norm,0,0)}};
const dq=(m,n)=>{const q=new Uint16Array(buf(m.pos)),o=new Float32Array(n*3);for(let i=0;i<n*3;i++)o[i]=m.lo[i%3]+q[i]/65535*m.s[i%3];return o};
for(const m of D.meshes){m.vao=gl.createVertexArray();gl.bindVertexArray(m.vao);vb(dq(m,m.np),'aP',3,gl.FLOAT,false,pm);if(m.T)vb(new Uint8Array(buf(m.T)),'aT',1,gl.UNSIGNED_BYTE,true,pm);const ib=gl.createBuffer();gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,ib);gl.bufferData(gl.ELEMENT_ARRAY_BUFFER,new Uint32Array(buf(m.idx)),gl.STATIC_DRAW);m.pos=m.idx=null}
for(const s of D.streams){const N=s.n.reduce((a,b)=>a+b,0),P=dq(s,N),t=new Float32Array(buf(s.t)),T=new Uint8Array(buf(s.T)),v=new Uint8Array(buf(s.v));
const aP=new Float32Array(N*6),aG=new Float32Array(N*6),aD=new Float32Array(N*2),aS=new Float32Array(N*2),aT=new Uint8Array(N*2),aV=new Uint8Array(N*2),aH=new Float32Array(N*2);const I=new Uint32Array((N-s.n.length)*6);let k=0,w=0;
for(const c of s.n){const ph=Math.random();for(let i=0;i<c;i++){const a=(k+Math.max(i-1,0))*3,b=(k+Math.min(i+1,c-1))*3;let gx=P[b]-P[a],gy=P[b+1]-P[a+1],gz=P[b+2]-P[a+2];const L=Math.hypot(gx,gy,gz)||1;for(let e=0;e<2;e++){const j=(k+i)*2+e;aP.set([P[(k+i)*3],P[(k+i)*3+1],P[(k+i)*3+2]],j*3);aG.set([gx/L,gy/L,gz/L],j*3);aD[j]=e?1:-1;aS[j]=t[k+i]-t[k];aT[j]=T[k+i];aV[j]=v[k+i];aH[j]=ph}if(i<c-1){const j=(k+i)*2;I.set([j,j+1,j+2,j+1,j+3,j+2],w);w+=6}}k+=c}
s.vao=gl.createVertexArray();gl.bindVertexArray(s.vao);vb(aP,'aP',3,gl.FLOAT,false,pl);vb(aG,'aG',3,gl.FLOAT,false,pl);vb(aD,'aD',1,gl.FLOAT,false,pl);vb(aS,'aS',1,gl.FLOAT,false,pl);vb(aT,'aT',1,gl.UNSIGNED_BYTE,true,pl);vb(aV,'aV',1,gl.UNSIGNED_BYTE,true,pl);vb(aH,'aH',1,gl.FLOAT,false,pl);const ib=gl.createBuffer();gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER,ib);gl.bufferData(gl.ELEMENT_ARRAY_BUFFER,I,gl.STATIC_DRAW);s.ni=w;s.vis=true;s.pos=s.t=null}
gl.bindVertexArray(null);
const off=p=>(D.parts[p]||[0,0,0]);const mul=(a,b)=>{const o=new Float32Array(16);for(let i=0;i<4;i++)for(let j=0;j<4;j++){let s=0;for(let k=0;k<4;k++)s+=a[k*4+j]*b[i*4+k];o[i*4+j]=s}return o};
const hash=new URLSearchParams(location.hash.slice(1));
let az=-118,elv=24,dist=.78,cx=.10,cy=0,tm=+(hash.get('t')||0),run=!hash.has('pause'),spd=1,ex=+(hash.get('e')||0),wd=2.5,md=0,auto=false,last=0;
const VW={iso:[-118,24],front:[-90,4],top:[-90,89],left:[180,6]};if(hash.get('v'))[az,elv]=VW[hash.get('v')]||[az,elv];
const bb=D.bbox;function view(){const e=ex,c=[0,1,2].map(i=>(bb.lo[i]+bb.hi[i])/2*(1-e)+(bb.elo[i]+bb.ehi[i])/2*e),r=.5*Math.hypot(...[0,1,2].map(i=>(bb.hi[i]-bb.lo[i])*(1-e)+(bb.ehi[i]-bb.elo[i])*e));const A=az*Math.PI/180,E=elv*Math.PI/180,d=[Math.cos(E)*Math.cos(A),Math.cos(E)*Math.sin(A),Math.sin(E)];
const z=d,x0=Math.hypot(z[1],z[0])||1e-9,x=[-z[1]/x0,z[0]/x0,0],y=[z[1]*x[2]-z[2]*x[1],z[2]*x[0]-z[0]*x[2],z[0]*x[1]-z[1]*x[0]];const asp=cv.width/cv.height,f=1/Math.tan(13*Math.PI/180),R=r*dist/Math.min(1,asp/1.35)*f*1.02;
const o=[0,1,2].map(i=>c[i]+z[i]*R),dt=(u)=>u[0]*o[0]+u[1]*o[1]+u[2]*o[2];const Vw=new Float32Array([x[0],y[0],z[0],0,x[1],y[1],z[1],0,x[2],y[2],z[2],0,-dt(x)+cx*r,-dt(y)+cy*r,-dt(z),1]);const n=R*.02,fa=R+r*6;const M=new Float32Array([f/asp,0,0,0,0,f,0,0,0,0,(fa+n)/(n-fa),-1,0,0,2*fa*n/(n-fa),0]);return[Vw,M]}
function draw(now){const dt=Math.min(.1,(now-last)/1000||0);last=now;if(run)tm+=dt*spd;if(auto)az+=dt*7;const W=cv.clientWidth*devicePixelRatio|0,H=cv.clientHeight*devicePixelRatio|0;if(cv.width!=W||cv.height!=H){cv.width=W;cv.height=H}
gl.viewport(0,0,W,H);const bg=document.body.classList.contains('dark')?[.063,.082,.114]:[.953,.961,.973];gl.clearColor(...bg,1);gl.clear(gl.COLOR_BUFFER_BIT|gl.DEPTH_BUFFER_BIT);gl.enable(gl.DEPTH_TEST);const[Vw,M]=view();
const mesh=op=>{gl.useProgram(pm.p);gl.uniformMatrix4fv(pm.u.uV,false,Vw);gl.uniformMatrix4fv(pm.u.uM,false,M);for(const m of D.meshes){if(!m.vis||((m.opacity>=.99)!=op))continue;const o=off(m.part);gl.uniform3f(pm.u.uO,o[0]*ex,o[1]*ex,o[2]*ex);gl.uniform4f(pm.u.uC,...m.color,m.opacity);gl.uniform1i(pm.u.uUse,m.T?1:0);gl.bindVertexArray(m.vao);gl.drawElements(gl.TRIANGLES,m.nt*3,gl.UNSIGNED_INT,0)}};
gl.disable(gl.BLEND);gl.depthMask(true);mesh(true);gl.enable(gl.BLEND);gl.blendFunc(gl.SRC_ALPHA,gl.ONE_MINUS_SRC_ALPHA);gl.depthMask(false);
gl.useProgram(pl.p);gl.uniformMatrix4fv(pl.u.uV,false,Vw);gl.uniformMatrix4fv(pl.u.uM,false,M);gl.uniform2f(pl.u.uR,W,H);gl.uniform1f(pl.u.uW,wd*devicePixelRatio);gl.uniform1i(pl.u.uMd,md);gl.uniform1f(pl.u.uB,.09);gl.uniform1f(pl.u.uA,.95);
for(const s of D.streams){if(!s.vis)continue;const o=off(s.part);gl.uniform3f(pl.u.uO,o[0]*ex,o[1]*ex,o[2]*ex);gl.uniform1f(pl.u.uTm,tm);gl.uniform1f(pl.u.uP,s.period);gl.uniform1f(pl.u.uW,wd*devicePixelRatio*(s.w||1));gl.uniform1f(pl.u.uA,s.a||.95);gl.bindVertexArray(s.vao);gl.drawElements(gl.TRIANGLES,s.ni,gl.UNSIGNED_INT,0)}
mesh(false);gl.depthMask(true);const VP=mul(M,Vw);for(const l of D.labels){const o=off(l.part),p=l.p.map((v,i)=>v+o[i]*ex),x=VP[0]*p[0]+VP[4]*p[1]+VP[8]*p[2]+VP[12],y=VP[1]*p[0]+VP[5]*p[1]+VP[9]*p[2]+VP[13],w=VP[3]*p[0]+VP[7]*p[1]+VP[11]*p[2]+VP[15];l.el.style.transform=`translate(${(x/w*.5+.5)*cv.clientWidth}px,${(.5-y/w*.5)*cv.clientHeight}px) translate(-50%,-50%)`;l.el.style.display=lab&&w>0?'':'none'}
requestAnimationFrame(draw)}
let lab=true;$('h').textContent=D.title;$('s').textContent=D.subtitle;
for(const l of D.labels){l.el=document.createElement('div');l.el.className='l';l.el.style.color=l.color;l.el.textContent=l.text;$('lb').appendChild(l.el)}
const tog=(t,on,f)=>{const l=document.createElement('label'),i=document.createElement('input');i.type='checkbox';i.checked=on;i.onchange=()=>f(i.checked);l.append(i,t);$('tg').append(l)};
for(const s of D.streams)tog(s.label,true,v=>s.vis=v);$('tg').append(document.createElement('hr'));
for(const[g,t]of D.groups){const ms=D.meshes.filter(m=>m.group==g);if(ms.length)tog(t,ms[0].vis,v=>ms.forEach(m=>m.vis=v))}tog('Nhãn nozzle',true,v=>lab=v);
const bind=(i,o,f,fm)=>{const e=$(i),h=()=>{f(+e.value);$(o).textContent=fm(+e.value)};e.oninput=h;h()};
if(hash.has('e'))$('ex').value=ex;bind('sp','vs',v=>spd=v,v=>v==1?'1× (thời gian thực)':v.toFixed(2)+'×');bind('ex','ve',v=>ex=v,v=>Math.round(v*100)+' %');bind('wd','vw',v=>wd=v,v=>v.toFixed(1)+' px');
$('pl').onclick=e=>{run=!run;e.target.textContent=run?'Dừng':'Chạy'};$('ar').onclick=()=>auto=!auto;$('dk').onclick=()=>document.body.classList.toggle('dark');
function leg(){$('cm').textContent=md?'Màu: vận tốc':'Màu: nhiệt độ';$('gt').textContent=md?'Vận tốc (m/s), thang riêng mỗi dòng':'Nhiệt độ (°C)';const g=$('gc').getContext('2d'),im=g.createImageData(256,1);for(let i=0;i<256;i++){const c=md?vir(i/255):tur(.06+.9*i/255);im.data.set([c[0]*255,c[1]*255,c[2]*255,255],i*4)}g.putImageData(im,0,0);const a=md?['0',...D.streams.map(s=>s.name+' '+s.vmax.toFixed(2))]:[0,1,2,3,4].map(i=>(D.T[0]+(D.T[1]-D.T[0])*i/4).toFixed(0));$('gl').replaceChildren(...a.map(t=>Object.assign(document.createElement('span'),{textContent:t})))}
const cl=x=>Math.min(1,Math.max(0,x)),tur=x=>{const k=[1,x,x*x,x**3,x**4,x**5];return[[.13572138,4.6153926,-42.66032258,132.13108234,-152.94239396,59.28637943],[.09140261,2.19418839,4.84296658,-14.18503333,4.27729857,2.82956604],[.1066733,12.64194608,-60.58204836,110.36276771,-89.90310912,27.34824973]].map(c=>cl(c.reduce((s,v,i)=>s+v*k[i],0)))};
const vir=t=>[[.2777,.1051,-.3309,-4.6342,6.2283,4.7764,-5.4355],[.0054,1.4046,.2148,-5.7991,14.1799,-13.7451,4.6459],[.3341,1.3846,.0951,-19.3324,56.6906,-65.353,26.3124]].map(c=>cl(c.reduce((s,v,i)=>s+v*t**i,0)));
$('cm').onclick=()=>{md^=1;leg()};leg();document.querySelectorAll('[data-v]').forEach(b=>b.onclick=()=>{[az,elv]=VW[b.dataset.v];dist=.78;cx=.10;cy=0});
let dr=null;cv.oncontextmenu=e=>e.preventDefault();cv.onpointerdown=e=>{dr=[e.clientX,e.clientY,e.button==2||e.shiftKey];cv.setPointerCapture(e.pointerId)};cv.onpointerup=()=>dr=null;cv.onpointermove=e=>{if(!dr)return;const x=e.clientX-dr[0],y=e.clientY-dr[1];dr[0]=e.clientX;dr[1]=e.clientY;if(dr[2]){cx+=x/cv.clientHeight*2*dist;cy-=y/cv.clientHeight*2*dist}else{az-=x*.35;elv=Math.max(-89,Math.min(89,elv+y*.35))}};
cv.onwheel=e=>{e.preventDefault();dist=Math.max(.08,Math.min(4,dist*Math.exp(e.deltaY*.001)))};window.READY=1;requestAnimationFrame(draw);
</script></body></html>"""


# ------------------------------------------------------------------------------------------------------ video
def video(path, meta, meshes, streams, seconds=14.0, fps=25, size=(1600, 900), speed=1.0):
    """assembled -> explode -> exploded, comets moving all the time (VTK frames, PyAV H.264)"""
    import av
    lo, hi = meta["T"]
    import matplotlib
    cm = matplotlib.colormaps["turbo"]
    ren = vtk.vtkRenderer(); ren.SetBackground(.953, .961, .973)
    acts = []
    for m in meshes:
        if not m.get("vis", True):
            continue
        pd = vtk.vtkPolyData()
        q = vtk.vtkPoints(); q.SetData(numpy_to_vtk(m["p"], deep=1)); pd.SetPoints(q)
        ca = vtk.vtkCellArray(); ca.ImportLegacyFormat(numpy_to_vtk(np.column_stack([np.full(len(m["t"]), 3), m["t"]]).astype(np.int64).ravel(), deep=1, array_type=vtk.VTK_ID_TYPE)); pd.SetPolys(ca)
        n = vtk.vtkPolyDataNormals(); n.SetInputData(pd); n.SetFeatureAngle(30)
        mp = vtk.vtkPolyDataMapper(); mp.SetInputConnection(n.GetOutputPort()); mp.ScalarVisibilityOff()
        a = vtk.vtkActor(); a.SetMapper(mp); a.GetProperty().SetColor(*m["color"]); a.GetProperty().SetOpacity(1.0 if m["opacity"] >= .99 else min(.32, m["opacity"] + .04))
        acts.append((a, np.array(meta["parts"].get(m["part"], [0, 0, 0]), float)))
        ren.AddActor(a)
    L = []
    rng = np.random.default_rng(1)
    for s in streams:
        if not s["lines"]:
            continue
        P = np.concatenate([x[0] for x in s["lines"]]).astype(np.float32)
        n = [len(x[0]) for x in s["lines"]]
        t = np.concatenate([x[1] - x[1][0] for x in s["lines"]])
        ph = np.repeat(rng.random(len(n)), n)
        T = np.clip((np.concatenate([x[2] for x in s["lines"]]) - lo) / (hi - lo), 0, 1)
        rgb = (cm(.06 + .9 * T)[:, :3] * 255).astype(np.uint8)
        pd = vtk.vtkPolyData()
        q = vtk.vtkPoints(); q.SetData(numpy_to_vtk(P, deep=1)); pd.SetPoints(q)
        k, con = 0, []
        for c in n:
            con.append(np.concatenate([[c], np.arange(k, k + c)]))
            k += c
        ca = vtk.vtkCellArray(); ca.ImportLegacyFormat(numpy_to_vtk(np.concatenate(con).astype(np.int64), deep=1, array_type=vtk.VTK_ID_TYPE)); pd.SetLines(ca)
        col = np.zeros((len(P), 4), np.uint8)
        col[:, :3] = rgb
        arr = numpy_to_vtk(col, deep=0, array_type=vtk.VTK_UNSIGNED_CHAR); arr.SetName("rgba"); pd.GetPointData().SetScalars(arr)
        mp = vtk.vtkPolyDataMapper(); mp.SetInputData(pd); mp.SetColorModeToDirectScalars()
        a = vtk.vtkActor(); a.SetMapper(mp); a.GetProperty().SetLineWidth(3.2); a.GetProperty().LightingOff(); a.ForceTranslucentOn()
        acts.append((a, np.array(meta["parts"].get(s["part"], [0, 0, 0]), float)))
        ren.AddActor(a)
        L.append((t, ph, s["period"], col, arr, pd))
    tx = vtk.vtkTextActor(); tx.SetInput(meta["title"] + "\n" + meta["subtitle"]); V.font(tx.GetTextProperty(), 24, True); tx.GetPositionCoordinate().SetCoordinateSystemToNormalizedViewport(); tx.SetPosition(.02, .90)
    ren.AddViewProp(tx)
    tl = vtk.vtkTextActor(); V.font(tl.GetTextProperty(), 22); tl.GetPositionCoordinate().SetCoordinateSystemToNormalizedViewport(); tl.SetPosition(.02, .03); ren.AddViewProp(tl)
    b = vtk.vtkScalarBarActor(); b.SetLookupTable(V.lut(lo, hi, "T")); b.SetOrientationToHorizontal(); b.SetTitle("Nhiệt độ (°C)"); b.SetNumberOfLabels(6); b.SetLabelFormat("%.0f")
    b.SetPosition(.56, .03); b.SetWidth(.4); b.SetHeight(.10); b.UnconstrainedFontSizeOn(); V.font(b.GetTitleTextProperty(), 22); V.font(b.GetLabelTextProperty(), 20)
    ren.AddViewProp(b)
    w = vtk.vtkRenderWindow(); w.SetOffScreenRendering(1); w.SetMultiSamples(4); w.SetSize(*size); w.AddRenderer(ren)
    cam = ren.GetActiveCamera(); cam.ParallelProjectionOn(); cam.SetViewUp(0, 0, 1)
    bb = meta["bbox"]
    g = vtk.vtkWindowToImageFilter(); g.SetInput(w); g.ReadFrontBufferOff()
    out = av.open(path, "w")
    codec = next((c for c in ("libx264", "libopenh264", "h264_mf", "mpeg4") if c in av.codecs_available), "mpeg4")
    vs = out.add_stream(codec, rate=fps)
    vs.width, vs.height, vs.pix_fmt = size[0], size[1], "yuv420p"
    vs.bit_rate = 7_000_000
    N = int(seconds * fps)
    asp = size[0] / size[1]
    for f in range(N):
        u = f / N
        e = 0.0 if u < .45 else (1.0 if u > .70 else (lambda x: x * x * (3 - 2 * x))((u - .45) / .25))
        tm = f / fps * speed
        for a, o in acts:
            a.SetPosition(*(o * e))
        for t, ph, per, col, arr, pd in L:
            q = np.mod((t - tm) / per + ph, 1.0)
            col[:, 3] = np.where(q < .74, 18 + 237 * (q / .74) ** 1.7, 18).astype(np.uint8)
            arr.Modified(); pd.Modified()
        c = [(bb["lo"][i] + bb["hi"][i]) / 2 * (1 - e) + (bb["elo"][i] + bb["ehi"][i]) / 2 * e for i in range(3)]
        hx = [(bb["hi"][i] - bb["lo"][i]) / 2 * (1 - e) + (bb["ehi"][i] - bb["elo"][i]) / 2 * e for i in range(3)]
        az = np.radians(-118 + 16 * np.sin(2 * np.pi * u))
        el = np.radians(24 - 4 * e)
        d = np.array([np.cos(el) * np.cos(az), np.cos(el) * np.sin(az), np.sin(el)])
        right = np.array([-np.sin(az), np.cos(az), 0])
        up = np.cross(d, right)
        need = max(sum(abs(up[i]) * hx[i] for i in range(3)), sum(abs(right[i]) * hx[i] for i in range(3)) / asp)
        cam.SetFocalPoint(*(np.array(c) - up * need * .10)); cam.SetPosition(*(np.array(c) - up * need * .10 + d * 20000)); cam.SetParallelScale(need * 1.22); cam.SetViewUp(0, 0, 1)
        ren.ResetCameraClippingRange()
        tl.SetInput("t = %.1f s (thời gian thực × %.1f)" % (tm, speed))
        w.Render(); g.Modified(); g.Update()
        im = g.GetOutput()
        a = vtk_to_numpy(im.GetPointData().GetScalars()).reshape(size[1], size[0], -1)[::-1, :, :3]
        for pk in vs.encode(av.VideoFrame.from_ndarray(np.ascontiguousarray(a), format="rgb24")):
            out.mux(pk)
    for pk in vs.encode():
        out.mux(pk)
    out.close()
    print("  %s: %d kB, %d frames, %s" % (os.path.basename(path), os.path.getsize(path) // 1024, N, codec))


def encode(folder, path, fps):
    """PNG frames -> H.264 mp4 (white margins common to all frames are trimmed)"""
    import av
    from PIL import Image, ImageChops
    fs = sorted(f for f in os.listdir(folder) if f.endswith(".png"))
    bb = None
    for f in fs[:: max(1, len(fs) // 12)] + fs[-1:]:
        im = Image.open(os.path.join(folder, f)).convert("RGB")
        q = ImageChops.difference(im, Image.new("RGB", im.size, "white")).getbbox()
        bb = q if bb is None else (min(bb[0], q[0]), min(bb[1], q[1]), max(bb[2], q[2]), max(bb[3], q[3]))
    W, H = im.size
    bb = (max(0, bb[0] - 12), max(0, bb[1] - 12), min(W, bb[2] + 12), min(H, bb[3] + 12))
    w, h = (bb[2] - bb[0]) // 2 * 2, (bb[3] - bb[1]) // 2 * 2
    out = av.open(path, "w")
    vs = out.add_stream(next((c for c in ("libx264", "libopenh264", "h264_mf", "mpeg4") if c in av.codecs_available), "mpeg4"), rate=fps)
    vs.width, vs.height, vs.pix_fmt, vs.bit_rate = w, h, "yuv420p", 6_000_000
    for f in fs:
        im = Image.open(os.path.join(folder, f)).convert("RGB").crop((bb[0], bb[1], bb[0] + w, bb[1] + h))
        for pk in vs.encode(av.VideoFrame.from_image(im)):
            out.mux(pk)
    for pk in vs.encode():
        out.mux(pk)
    out.close()
    print("  %s: %d frames %dx%d, %d kB" % (os.path.basename(path), len(fs), w, h, os.path.getsize(path) // 1024))


def bounds(meshes, streams, parts):
    """assembled and exploded bounding boxes"""
    lo, hi, elo, ehi = [], [], [], []
    for x in [(m["p"], m["part"]) for m in meshes if m.get("vis", True)] + [(np.concatenate([q[0] for q in s["lines"]]), s["part"]) for s in streams if s["lines"]]:
        o = np.array(parts.get(x[1], [0, 0, 0]), float)
        lo.append(x[0].min(0)); hi.append(x[0].max(0)); elo.append(x[0].min(0) + o); ehi.append(x[0].max(0) + o)
    f = lambda a, g: [float(v) for v in g(np.array(a), axis=0)]  # noqa: E731
    return dict(lo=f(lo, np.min), hi=f(hi, np.max), elo=f(elo, np.min), ehi=f(ehi, np.max))


def flow(out, meta, meshes, streams, with_video=False):
    """streams: [dict(name, label, part, lines=[...])]"""
    d = os.path.join(out, "anim")
    os.makedirs(d, exist_ok=True)
    meta["bbox"] = bounds(meshes, streams, meta["parts"])
    size = float(np.linalg.norm(np.array(meta["bbox"]["hi"]) - meta["bbox"]["lo"]))
    arr = {}
    for s in streams:
        sp = np.concatenate([x[3] for x in s["lines"]]) if s["lines"] else np.array([1.0])
        s["vmax"] = float(np.percentile(sp, 98))
        s["period"] = float(0.055 * size / 1000.0 / max(np.median(sp), 1e-6))          # comet spacing about 5 % of the equipment at the median speed
        if s["lines"]:
            arr.update({s["name"] + "_p": np.concatenate([x[0] for x in s["lines"]]).astype(np.float32), s["name"] + "_t": np.concatenate([x[1] - x[1][0] for x in s["lines"]]).astype(np.float32),
                        s["name"] + "_T": np.concatenate([x[2] for x in s["lines"]]).astype(np.float32), s["name"] + "_n": np.array([len(x[0]) for x in s["lines"]], np.int32)})
    np.savez_compressed(os.path.join(d, "lines.npz"), **arr)
    json.dump(dict(name=meta["name"], T=meta["T"], parts=meta["parts"], streams=[dict(name=s["name"], label=s["label"], part=s["part"], period=s["period"], vmax=s["vmax"]) for s in streams if s["lines"]]),
              open(os.path.join(d, "lines.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    html(os.path.join(d, meta["name"] + "_flow.html"), meta, meshes, streams)
    if with_video:
        video(os.path.join(d, meta["name"] + "_flow.mp4"), meta, meshes, streams)
