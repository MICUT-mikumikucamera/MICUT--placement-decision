// Arm-warmer (팔토시) correction for Appearance Miku (VRM 1.0).
// Raw rig: Elbow_X(lowerArm) -> HandTwist_X -> Wrist_X(hand) and Elbow_X -> Sleeve_X.
// The flared cuff is skinned to Sleeve_X (+Elbow_X/ArmTwist_X), the forearm skin to HandTwist_X. The normalized humanoid
// rotates only Wrist_X, so the cuff never follows the hand: the hand pierces the cuff wall or the flare covers the palm.
// Correction (raw bones only, applied after humanoid.update; hand world rotation is preserved exactly):
//   1) twist share  : part of the hand twist about the forearm axis goes to HandTwist_X (forearm skin twists with it)
//   2) cuff pose    : per side, search  follow k (0 = cuff stays on forearm, 1 = cuff rigid with the hand, pivot = wrist)
//                     x retract t (slide toward the elbow) x stretch s (scale of the cuff bone)
//      cost = 3*pierce + 0.5*rimMm(over rest allowance) + 40*occlusion(over rest) + 10*t + 4*(s-1)
//        pierce   : skin samples whose segment from the wrist joint / forearm axis crosses an arm-warmer triangle by > 3 mm
//        rim      : cuff vertices beyond the plane through the wrist joint perpendicular to the hand (rest allowance + 3.5 mm)
//        occlusion: hand samples (1.2 cm past the wrist) hidden by the own arm-warmer from the palm side / photo camera
import * as T from 'three';
import {vrm} from './scene.js';
const sides=['left','right'],V=a=>new T.Vector3(...a);
const CANDS=[];for(const t of[0,.015,.03,.045,.06,.075,.09,.105,.12])for(const sc of[1,.9,1.1,.8,1.2,.7,1.3])for(const k of[1,.75,.5,.25,0])CANDS.push([k,t,sc]);const vc=([k,t,sc])=>10*t+4*Math.abs(sc-1);CANDS.sort((a,b)=>vc(a)-vc(b)||b[0]-a[0]);/* 외형 변화(당김·늘임/오므림) 작은 순 *//* 외형 변화 작은 순, 같은 값이면 손에 붙은 팔토시 우선 */
export const SLEEVE_CFG={forearmOpts:[[.5,.85],[.5,.72],[.3,.72],[.3,.6]],occlMax:.12,foreShrink:.85,retracts:[0,.01,.02,.03,.045,.06],occlSlack:.05,maxEvals:200,twistShare:.5,twistShares:[.5,.35,.2,0],coarse:{k:[0,.5,1],t:[0,.025,.05],s:[1,1.1]},fine:{dk:.25,dt:.0125,s:[1,1.05,1.1,1.15]},allowance:.0036,pierceDepth:.003,twistLimit:95,
 w:{pierce:3,rimMm:.5,occl:40,retract:10,stretch:4}};
const SL={};
const wsum=(m,i,set)=>{const a=m.geometry.attributes;let w=0;for(let k=0;k<4;k++)if(set.has(a.skinIndex.getComponent(i,k)))w+=a.skinWeight.getComponent(i,k);return w;};
const vtx=(m,i,o=new T.Vector3())=>m.getVertexPosition(i,o).applyMatrix4(m.matrixWorld);
export function setupSleeves(meshes){for(const side of sides){const S=side==='left'?'L':'R';const el=vrm.humanoid.getRawBoneNode(side+'LowerArm'),wr=vrm.humanoid.getRawBoneNode(side+'Hand');const tw=vrm.scene.getObjectByName('HandTwist_'+S),sl=vrm.scene.getObjectByName('Sleeve_'+S);const mid=vrm.scene.getObjectByName('MiddleFinger1_'+S);
  for(const b of[el,wr,tw,sl])b.matrixAutoUpdate=true;
  const s=SL[side]={S,el,wr,tw,sl,mid,tw0:tw.quaternion.clone(),tw0s:tw.scale.clone(),wr0s:wr.scale.clone(),wr0p:wr.position.clone(),sl0q:sl.quaternion.clone(),sl0p:sl.position.clone(),sl0s:sl.scale.clone(),wr0:wr.quaternion.clone(),hand:[],fore:[],tris:[]};
  for(const m of meshes){const bones=m.skeleton.bones,id=n=>bones.findIndex(b=>b.name===n);const sleeveSet=new Set([id('Sleeve_'+S)].filter(i=>i>=0)),warm=new Set([id('Sleeve_'+S),id('Elbow_'+S),id('ArmTwist_'+S)].filter(i=>i>=0));
   const handSet=new Set(bones.map((b,i)=>new RegExp(`^(Wrist|Thumb\\d|IndexFinger\\d|MiddleFinger\\d|RingFinger\\d|LittleFinger\\d)_${S}$`).test(b.name)?i:-1).filter(i=>i>=0)),foreSet=new Set([id('HandTwist_'+S)].filter(i=>i>=0));
   const isSkin=[].concat(m.material).some(x=>x.name==='肌');const a=m.geometry.attributes;const warmIdx=new Map();
   for(let i=0;i<a.position.count;i++){if(isSkin){if(handSet.size&&wsum(m,i,handSet)>.6&&i%2===0)s.hand.push([m,i]);if(foreSet.size&&wsum(m,i,foreSet)>.5&&i%2===0)s.fore.push([m,i]);}else if(warm.size&&wsum(m,i,warm)>.5)warmIdx.set(i,wsum(m,i,sleeveSet));}
   if(warmIdx.size&&m.geometry.index){const ix=m.geometry.index.array;for(let t=0;t<ix.length;t+=3)if(warmIdx.has(ix[t])&&warmIdx.has(ix[t+1])&&warmIdx.has(ix[t+2]))s.tris.push([m,ix[t],ix[t+1],ix[t+2],Math.max(warmIdx.get(ix[t]),warmIdx.get(ix[t+1]),warmIdx.get(ix[t+2]))]);}}}
 vrm.scene.updateMatrixWorld(true);
 for(const side of sides){const s=SL[side];const c=buildCtx(side);s.m0=rim(c);s.oc0=occl(c,[palmNormal(side),V([0,0,1])]);const wq=s.wr.getWorldQuaternion(new T.Quaternion()),wp=s.wr.getWorldPosition(new T.Vector3());s.relQ=wq.clone().invert().multiply(s.sl.getWorldQuaternion(new T.Quaternion()));s.relP=s.sl.getWorldPosition(new T.Vector3()).sub(wp).applyQuaternion(wq.clone().invert());}}
function resetSide(side){const s=SL[side];s.tw.quaternion.copy(s.tw0);s.tw.scale.copy(s.tw0s);s.wr.scale.copy(s.wr0s);s.wr.position.copy(s.wr0p);s.sl.quaternion.copy(s.sl0q);s.sl.position.copy(s.sl0p);s.sl.scale.copy(s.sl0s);}
export function resetSleeves(){for(const side of sides){const s=SL[side];if(!s)continue;s.tw.scale.copy(s.tw0s);s.wr.scale.copy(s.wr0s);s.wr.position.copy(s.wr0p);s.tw.quaternion.copy(s.tw0);s.sl.quaternion.copy(s.sl0q);s.sl.position.copy(s.sl0p);s.sl.scale.copy(s.sl0s);}}
const palmNormal=side=>V([0,-1,0]).applyQuaternion(vrm.humanoid.getNormalizedBoneNode(side+'Hand').getWorldQuaternion(new T.Quaternion())).normalize();/* 정규화 손 본 기준(손바닥 = -Y). raw Wrist 축은 모델마다 달라 쓰지 않음 */
// ---- per-pose cache: static skin samples + arm-warmer vertices near the wrist (only cuff-weighted ones move per candidate)
function buildCtx(side,opt={}){const s=SL[side];const w=s.wr.getWorldPosition(new T.Vector3()),e=s.el.getWorldPosition(new T.Vector3()),f=s.mid.getWorldPosition(new T.Vector3()).sub(w).normalize();const ax=w.clone().sub(e),L=ax.length();ax.normalize();
 const near=s.tris.filter(([m,a])=>vtx(m,a).distanceTo(w)<(opt.full?.17:.14));const key=new Map(),verts=[];const K=(m,i)=>{const k=m.id*1e6+i;if(!key.has(k)){key.set(k,verts.length);verts.push({m,i,p:vtx(m,i),dyn:false});}return key.get(k);};
 const tris=near.map(([m,a,b,c,sw])=>{const t=[K(m,a),K(m,b),K(m,c)];if(sw>.001)for(const j of t)verts[j].dyn=true;return t;});
 const flare=[];for(let j=0;j<verts.length;j++)if(verts[j].dyn)flare.push(j);
 const segs=[];const st=opt.full?2:3;for(let j=0;j<s.hand.length;j+=st){const p=vtx(...s.hand[j]);if(p.distanceTo(w)<.11)segs.push([w.clone(),p,'hand']);}
 for(let j=0;j<s.fore.length;j+=(opt.full?1:2)){const p=vtx(...s.fore[j]);const k=Math.min(L,Math.max(0,p.clone().sub(e).dot(ax)));if(k>L-.12)segs.push([e.clone().addScaledVector(ax,k),p,'fore']);}
 const occ=[];for(let j=0;j<s.hand.length;j+=(opt.full?3:6)){const p=vtx(...s.hand[j]);if(p.clone().sub(w).dot(f)>.012)occ.push(p);}
 const ctx={side,w,e,f,verts,tris,flare,segs,occ};boxes(ctx);return ctx;}
function refresh(c){for(const v of c.verts)if(v.dyn)vtx(v.m,v.i,v.p);boxes(c);}
function boxes(c){const n=c.tris.length;if(!c.bb||c.bb.length!==n*6)c.bb=new Float32Array(n*6);const P=c.verts,B=c.bb;for(let i=0;i<n;i++){const[a,b,d]=c.tris[i];const A=P[a].p,Bv=P[b].p,D=P[d].p;B[i*6]=Math.min(A.x,Bv.x,D.x);B[i*6+1]=Math.min(A.y,Bv.y,D.y);B[i*6+2]=Math.min(A.z,Bv.z,D.z);B[i*6+3]=Math.max(A.x,Bv.x,D.x);B[i*6+4]=Math.max(A.y,Bv.y,D.y);B[i*6+5]=Math.max(A.z,Bv.z,D.z);}}
function segHits(c,o,p,cb){/* 선분 o→p 와 AABB가 겹치는 삼각형만 정밀 검사 */const B=c.bb,P=c.verts;const x0=Math.min(o.x,p.x),y0=Math.min(o.y,p.y),z0=Math.min(o.z,p.z),x1=Math.max(o.x,p.x),y1=Math.max(o.y,p.y),z1=Math.max(o.z,p.z);for(let i=0;i<c.tris.length;i++){const j=i*6;if(B[j]>x1||B[j+3]<x0||B[j+1]>y1||B[j+4]<y0||B[j+2]>z1||B[j+5]<z0)continue;const[a,b,d]=c.tris[i];if(cb(P[a].p,P[b].p,P[d].p))return true;}return false;}
function rim(c){let m=-Infinity;for(const j of c.flare)m=Math.max(m,c.verts[j].p.clone().sub(c.w).dot(c.f));return m===-Infinity?0:m;}
const ray=new T.Ray(),hit=new T.Vector3();
function pierce(c){let n=0,nh=0,worst=0;for(const[o,p,src]of c.segs){const d=p.clone().sub(o),len=d.length();if(len<1e-4)continue;ray.origin.copy(o);ray.direction.copy(d).divideScalar(len);segHits(c,o,p,(A,B,C)=>{if(ray.intersectTriangle(A,B,C,false,hit)){const t=hit.distanceTo(o);if(t<len-SLEEVE_CFG.pierceDepth){n++;if(src==='hand')nh++;worst=Math.max(worst,len-t);return true;}}return false;});}return{count:n,hand:nh,forearm:n-nh,worstMm:+(worst*1000).toFixed(1),samples:c.segs.length};}
function occl(c,dirs){if(!c.occ.length)return 0;let worst=0;const far=new T.Vector3();for(const d of dirs){let h=0;for(const p of c.occ){far.copy(p).addScaledVector(d,.3);ray.origin.copy(far);ray.direction.copy(d).negate();if(segHits(c,far,p,(A,B,C)=>ray.intersectTriangle(A,B,C,false,hit)&&hit.distanceTo(ray.origin)<.296))h++;}worst=Math.max(worst,h/c.occ.length);}return worst;}
const slerpI=(q,t)=>new T.Quaternion().slerp(q,t);
function twistAbout(q,a){const d=V([q.x,q.y,q.z]),p=a.clone().multiplyScalar(d.dot(a));const t=new T.Quaternion(p.x,p.y,p.z,q.w);return t.lengthSq()<1e-12?new T.Quaternion():t.normalize();}
// opts: {camera: Vector3 world, fixed: {left:{k,t,s}, right:{...}} -> skip search}
export function fixSleeves(enabled=true,opts={}){const rep={};resetSleeves();vrm.scene.updateMatrixWorld(true);
 if(!enabled){for(const side of sides){const c=buildCtx(side,{full:true});rep[side]={enabled:false,rimBeyondMm:+((rim(c)-SL[side].m0)*1000).toFixed(1),pierce:pierce(c),occlusion:+occl(c,[palmNormal(side)]).toFixed(3)};}return rep;}
 const C=SLEEVE_CFG;
 for(const side of sides){const s=SL[side];const elW=s.el.getWorldQuaternion(new T.Quaternion()),wrW=s.wr.getWorldQuaternion(new T.Quaternion());
  const D=wrW.clone().multiply(elW.clone().multiply(s.tw0).multiply(s.wr0).invert());const e=s.el.getWorldPosition(new T.Vector3()),wP=s.wr.getWorldPosition(new T.Vector3()),a=wP.clone().sub(e).normalize();
  const tw=twistAbout(D,a);const twistDeg=2*Math.acos(Math.min(1,Math.abs(tw.w)))*180/Math.PI;
  // 1) twist share + forearm-skin shrink (HandTwist uniform scale, Wrist compensated so the hand keeps world pose/size)
  const setForearm=([sh,fs])=>{const twW=slerpI(tw,sh).multiply(elW.clone().multiply(s.tw0));s.tw.quaternion.copy(elW.clone().invert().multiply(twW));s.tw.scale.copy(s.tw0s).multiplyScalar(fs);s.tw.updateMatrixWorld(true);
   s.wr.scale.copy(s.wr0s).divideScalar(fs);s.wr.position.copy(s.wr0p).divideScalar(fs);s.wr.quaternion.copy(twW.clone().invert().multiply(wrW));s.wr.updateMatrixWorld(true);};
  // 2) cuff pose candidates, ordered by visual change (retract, stretch), preferring the cuff attached to the hand (k=1)
  const q0=elW.clone().multiply(s.sl0q),p0=s.el.localToWorld(s.sl0p.clone()),qRigid=wrW.clone().multiply(s.relQ),pRigid=wP.clone().add(s.relP.clone().applyQuaternion(wrW)),dirE=e.clone().sub(wP).normalize();
  const setSleeve=(k,t,sc)=>{const q=q0.clone().slerp(qRigid,k),p=p0.clone().lerp(pRigid,k).addScaledVector(dirE,t);s.sl.quaternion.copy(elW.clone().invert().multiply(q));s.sl.position.copy(s.el.worldToLocal(p));s.sl.scale.copy(s.sl0s).multiplyScalar(sc);s.sl.updateMatrixWorld(true);};
  const camDir=opts.camera?opts.camera.clone().sub(wP).normalize():V([0,0,1]);const pn=palmNormal(side);const dirs=[camDir];if(pn.dot(camDir)>.2)dirs.push(pn);/* 손바닥이 카메라 쪽일 때만 손바닥 방향 가림도 검사 */const F=opts.fixed?.[side];
  if(opts.light&&F){setForearm(C.forearmOpts[F.fa||0]);setSleeve(F.k,F.t,F.s);rep[side]={enabled:true,k:F.k,t:F.t,s:F.s,fa:F.fa||0};continue;}
  let fin,n=0,fa=0,c;const ev=(k,t,sc)=>{setSleeve(k,t,sc);refresh(c);const over=rim(c)-s.m0,pc=pierce(c),oc=occl(c,dirs);const ok=pc.count===0&&over<=C.allowance+3e-4&&oc<=C.occlMax+.005;/* 가림 0.5%p, 0.3mm: 재배치 시 부동소수 오차 허용 */return{k,t,sc,over,pc,oc,ok,cost:30*pc.count+5*Math.max(0,(over-C.allowance)*1000)+400*Math.max(0,oc-C.occlMax)+10*t+4*Math.abs(sc-1)};};/* 기준 위반은 외형 변화(당김·늘임)보다 훨씬 비싸게 */
  if(F){fa=F.fa||0;setForearm(C.forearmOpts[fa]);c=buildCtx(side,{full:true});fin=ev(F.k,F.t,F.s);fin.fa=fa;}
  else{for(let i=0;i<C.forearmOpts.length;i++){setForearm(C.forearmOpts[i]);setSleeve(1,0,1);c=buildCtx(side,{full:true});let best=null,m=0;for(const[k,t,sc]of CANDS){const r=ev(k,t,sc);n++;if(!best||r.cost<best.cost)best=r;if(r.ok)break;if(++m>=(i===0?C.maxEvals:60))break;}best.fa=i;if(!fin||best.cost<fin.cost)fin=best;if(fin.ok||best.pc.forearm===0)break;/* 전완 관통이 남을 때만 다음 전완 옵션 */}
   fa=fin.fa;setForearm(C.forearmOpts[fa]);c=buildCtx(side,{full:true});const f2=ev(fin.k,fin.t,fin.sc);f2.fa=fa;fin=f2;}
  const t=fin.t;
  rep[side]={enabled:true,k:fin.k,t,s:fin.sc,fa,ok:fin.ok,evals:n,forearmOption:C.forearmOpts[fa],follow:fin.k,retractCm:+(t*100).toFixed(2),stretch:fin.sc,twistDeg:+twistDeg.toFixed(1),twistShare:C.forearmOpts[fa][0],foreShrink:C.forearmOpts[fa][1],twistOverLimit:twistDeg>C.twistLimit,rimBeyondMm:+(fin.over*1000).toFixed(1),pierce:fin.pc,occlusion:+fin.oc.toFixed(3)};}
 return rep;}
export function sleeveState(){const o={};for(const side of sides){const s=SL[side];o[side]={HandTwistScale:s.tw.scale.toArray(),WristScale:s.wr.scale.toArray(),WristPos:s.wr.position.toArray(),HandTwist:s.tw.quaternion.toArray(),Wrist:s.wr.quaternion.toArray(),Sleeve:s.sl.quaternion.toArray(),SleevePos:s.sl.position.toArray(),SleeveScale:s.sl.scale.toArray()};}return o;}
export function applySleeveState(st){for(const side of sides){const s=SL[side],x=st?.[side];if(!x)continue;s.tw.quaternion.fromArray(x.HandTwist);s.wr.quaternion.fromArray(x.Wrist);s.sl.quaternion.fromArray(x.Sleeve);s.sl.position.fromArray(x.SleevePos);if(x.SleeveScale)s.sl.scale.fromArray(x.SleeveScale);if(x.HandTwistScale){s.tw.scale.fromArray(x.HandTwistScale);s.wr.scale.fromArray(x.WristScale);s.wr.position.fromArray(x.WristPos);}}vrm.scene.updateMatrixWorld(true);}
// verification: own/any arm-warmer occlusion of hand samples along a view direction (all warmer triangles, no distance cut)
export function cuffOcclusion(cam,dir){const out={};const all=[];for(const side of sides)for(const[m,a,b,c]of SL[side].tris)all.push([side,vtx(m,a),vtx(m,b),vtx(m,c)]);
 for(const side of sides){const s=SL[side];const w=s.wr.getWorldPosition(new T.Vector3()),f=s.mid.getWorldPosition(new T.Vector3()).sub(w).normalize();const pts=[];for(let j=0;j<s.hand.length;j+=2){const p=vtx(...s.hand[j]);if(p.clone().sub(w).dot(f)>.012)pts.push(p);}
  let hid=0,own=0;for(const p of pts){const o=dir?p.clone().addScaledVector(dir,10):cam.clone();ray.origin.copy(o);ray.direction.copy(p.clone().sub(o).normalize());const dist=o.distanceTo(p);let by=null;for(const[s2,A,B,C]of all){if(ray.intersectTriangle(A,B,C,false,hit)&&o.distanceTo(hit)<dist-.004){by=s2;if(s2===side)break;}}if(by){hid++;if(by===side)own++;}}
  out[side]={samples:pts.length,hiddenByAnyCuff:+(hid/Math.max(1,pts.length)).toFixed(3),hiddenByOwnCuff:+(own/Math.max(1,pts.length)).toFixed(3)};}
 return out;}
export {SL};
