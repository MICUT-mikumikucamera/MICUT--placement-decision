// MiCut v0.6.0 pose engine. Extends v0.5.0 (scene.js, IK, hand frame, skirt/hair correction, floor bases, prop)
// with the B/T/L/A/W/H/N/C parts library (library.json). Every apply() rebuilds the pose from the rest pose,
// so values never accumulate. Coordinates: metre, +X = character LEFT, +Y up, +Z forward.
import {T,V,deg,renderer,scene,camera,controls,chair,library as legacy,profile,vrm,bone,pos,sync,rest,skirtRest,skirtReport,meshes,footBounds,originY,ankleY,baseHip,restBounds,worldQ,ikReports,ik,rotate} from './scene.js';
export {T,V,renderer,scene,camera,controls,vrm,bone,pos,profile};
export const LIB=await fetch('./library.json').then(r=>r.json());
import {setupSleeves,resetSleeves,fixSleeves,sleeveState,applySleeveState,cuffOcclusion,SLEEVE_CFG} from './sleeve.js';
export {cuffOcclusion,SLEEVE_CFG};
// Older saved combinations still resolve, without duplicating the menu entries.
Object.defineProperty(LIB.arms,'A_MV03',{value:LIB.arms.A13});
Object.defineProperty(LIB.wrists,'W_MV03',{value:LIB.wrists.W07});
const sides=['left','right'],sg=s=>s==='left'?1:-1,clone=x=>JSON.parse(JSON.stringify(x)),R2D=180/Math.PI;
const clamp=(v,a,b)=>Math.min(b,Math.max(a,v));
chair.visible=false;for(const[n]of skirtRest)n.matrixAutoUpdate=true;

// ------------------------------------------------------------------ environment (seat, wall, prop) — rotates with body yaw
export const env=new T.Group();scene.add(env);
const grey=new T.MeshStandardMaterial({color:0x777777,roughness:1});
const seat=new T.Group();env.add(seat);
const seatTop=new T.Mesh(new T.BoxGeometry(.43,.045,.39),grey);seat.add(seatTop);
const seatLegs=[-.18,.18].flatMap(x=>[-.17,.17].map(z=>{const m=new T.Mesh(new T.BoxGeometry(.025,1,.025),grey);m.userData={x,z};seat.add(m);return m;}));
const seatBack=new T.Mesh(new T.BoxGeometry(.43,.42,.025),grey);seat.add(seatBack);
const wall=new T.Mesh(new T.BoxGeometry(1.2,1.85,.035),new T.MeshStandardMaterial({color:0xc3c3c3,transparent:true,opacity:.55}));env.add(wall);
const personProxy=new T.Mesh(new T.CylinderGeometry(.16,.16,1.6,16),new T.MeshStandardMaterial({color:0xbbbbbb,transparent:true,opacity:.35}));personProxy.position.set(0,.8,1.2);env.add(personProxy);
const pointProxy=new T.Mesh(new T.SphereGeometry(.03,12,8),new T.MeshStandardMaterial({color:0xcc3333}));env.add(pointProxy);
const leek=new T.Group();scene.add(leek);{const white=new T.MeshStandardMaterial({color:0xe7f2d5,roughness:.7}),green=new T.MeshStandardMaterial({color:0x287844,roughness:.8});const st=new T.Mesh(new T.CylinderGeometry(.5,.5,.30,14),white);st.name='stalk';leek.add(st);for(let i=0;i<4;i++){/* 잎: 줄기 위끝(+.15)에서 V자로 벌어짐 */const L=.24-Math.abs(i-1.5)*.03,g=new T.CylinderGeometry(.005,.012,L,7);g.translate(0,L/2,0);const l=new T.Mesh(g,green);l.position.set((i-1.5)*.006,.14,(i%2-.5)*.008);l.rotation.z=-(i-1.5)*.2;l.rotation.x=(i%2-.5)*.25;leek.add(l);}}
function placeSeat(h,frontZ){seat.visible=true;seat.position.set(0,0,0);seatTop.position.set(0,h-.0225,frontZ-.195);for(const m of seatLegs){m.scale.y=h-.045;m.position.set(m.userData.x,(h-.045)/2,frontZ-.195+m.userData.z);}seatBack.position.set(0,h+.21,frontZ-.39);}

// ------------------------------------------------------------------ measured model constants (rest pose)
const L=(a,b)=>rest[a].world.distanceTo(rest[b].world);
const legLen=L('leftUpperLeg','leftLowerLeg')+L('leftLowerLeg','leftFoot'),thighLen=L('leftUpperLeg','leftLowerLeg'),shinLen=L('leftLowerLeg','leftFoot');
const armLen=L('leftUpperArm','leftLowerArm')+L('leftLowerArm','leftHand');
const SEAT_ABOVE=baseHip.y-.8125; // hips bone height above seat top (v0.5 chair calibration, constant across seat heights)
const hipHalf=Math.abs(rest.leftUpperLeg.world.x);
export const MODEL={legLen,thighLen,shinLen,armLen,SEAT_ABOVE,hipHalf,height:restBounds.max.y-restBounds.min.y};

// ------------------------------------------------------------------ helpers
const qE=(x,y,z,o='XYZ')=>new T.Quaternion().setFromEuler(new T.Euler(deg(x),deg(y),deg(z),o));
function setLocal(n,q){bone(n).quaternion.copy(q);scene.updateMatrixWorld(true);}
const wq=n=>bone(n).getWorldQuaternion(new T.Quaternion());
function tip(side,finger){return bone(side+finger+'Distal').localToWorld(finger==='Thumb'?V([sg(side)*.009,0,.009]):V([sg(side)*.014,0,0]));}
function palmCenter(side){return pos(side+'Hand').lerp(pos(side+'MiddleProximal'),.75);}
function setHandFrame(side,f,n){f=f.clone().normalize();n=n.clone().addScaledVector(f,-n.dot(f)).normalize();const x=f.clone().multiplyScalar(sg(side)),y=n.clone().negate(),z=x.clone().cross(y).normalize();worldQ(side+'Hand',new T.Quaternion().setFromRotationMatrix(new T.Matrix4().makeBasis(x,y,z)));return{fingerDirection:f.toArray(),palmNormal:n.toArray()};}

// params: fill defaults, clamp, record applied value and reason
let notices=[],applied={};
export function notice(text,type='info'){notices.push({type,text});}
function P(owner,controls,params={},label=''){const out={};for(const c of controls){let v=params[c.key];if(v===undefined||v===null||Number.isNaN(+v))v=c.default;else v=+v;const cl=clamp(v,c.min,c.max);if(cl!==v)notice(`${label} ${c.label}: 요청 ${fmt(v,c)} → 적용 ${fmt(cl,c)} (허용 범위 ${fmt(c.min,c)}~${fmt(c.max,c)})`,'limited');out[c.key]=cl;}applied[owner]=out;return out;}
function fmt(v,c){return c.unit==='m'?(v*100).toFixed(1)+'cm':c.unit==='deg'?v.toFixed(0)+'°':(+v).toFixed(2);}

// ------------------------------------------------------------------ default combo
const ctrlDefaults=cs=>Object.fromEntries((cs||[]).map(c=>[c.key,c.default]));
export function defaultCombo(){return{schema:'micut-pose-combo/0.6',version:LIB.version,model:profile.id,modelSha256:profile.sha256,
 base:{id:'B01',params:{}},wall:false,bodyYaw:0,torso:Object.fromEntries(Object.keys(LIB.torso).map(k=>[k,0])),
 legs:{left:{id:'L01',params:{}},right:{id:'L01',params:{}}},arms:{left:{id:'A01',params:{}},right:{id:'A01',params:{}}},
 wrists:{left:{id:'W05',params:{}},right:{id:'W05',params:{}}},fingers:{left:{id:'H01',params:{}},right:{id:'H01',params:{}}},
 head:{N01:0,N02:0,N03:0},gaze:{target:'camera',point:[0,1.3,1.5]},coop:{id:null,params:{}},expression:{id:'E00'},
 skirt:true,sleeveFix:true,camera:{view:'front',position:[0,.95,4]},reference:null,meta:{name:'',status:'미검증',notes:''}};}

// ------------------------------------------------------------------ rig state
const hairRest=new Map(),hairSamples=[];vrm.scene.traverse(n=>{if(/^Twintail[0-6]_[LR]$/.test(n.name)){n.matrixAutoUpdate=true;hairRest.set(n,n.quaternion.clone());}});
for(const m of meshes){const a=m.geometry.attributes;const ids=new Set(m.skeleton.bones.map((b,i)=>/^Twintail/.test(b.name)?i:-1).filter(i=>i>=0));for(let i=0;i<a.skinIndex.count;i++){let w=0;for(let k=0;k<4;k++)if(ids.has(a.skinIndex.getComponent(i,k)))w+=a.skinWeight.getComponent(i,k);if(w>.7){let dom=0,best=-1;for(let k=0;k<4;k++)if(a.skinWeight.getComponent(i,k)>best){best=a.skinWeight.getComponent(i,k);dom=a.skinIndex.getComponent(i,k);}hairSamples.push([m,i,m.skeleton.bones[dom].name.endsWith('_L')?'L':'R']);}}}
const lowerSamples=[];for(const m of meshes){const a=m.geometry.attributes;const idx=new Set(sides.flatMap(s=>['UpperLeg','LowerLeg','Foot','Toes'].map(n=>m.skeleton.bones.indexOf(vrm.humanoid.getRawBoneNode(s+n)))).filter(i=>i>=0));for(let i=0;i<a.skinIndex.count;i+=2){let w=0;for(let k=0;k<4;k++)if(idx.has(a.skinIndex.getComponent(i,k)))w+=a.skinWeight.getComponent(i,k);if(w>.7)lowerSamples.push([m,i]);}}
const hipSamples=[];for(const m of meshes){const a=m.geometry.attributes;const idx=new Set(['hips','leftUpperLeg','rightUpperLeg'].map(n=>m.skeleton.bones.indexOf(vrm.humanoid.getRawBoneNode(n))).filter(i=>i>=0));for(let i=0;i<a.skinIndex.count;i+=2){let w=0;for(let k=0;k<4;k++)if(idx.has(a.skinIndex.getComponent(i,k)))w+=a.skinWeight.getComponent(i,k);if(w>.6)hipSamples.push([m,i]);}}
const vtx=(m,i)=>m.getVertexPosition(i,new T.Vector3()).applyMatrix4(m.matrixWorld);
const minY=s=>{let y=Infinity;for(const[m,i]of s)y=Math.min(y,vtx(m,i).y);return y;};
let hairReport=null;setupSleeves(meshes);
// raw face morphs (not exposed as VRM expressions): set directly by morph target name
const RAW_MORPHS=[...new Set(Object.values(LIB.expressions).flatMap(e=>Object.keys(e.morphs||{})))];
function setRawMorphs(vals){for(const m of meshes){const d=m.morphTargetDictionary;if(!d)continue;for(const n of RAW_MORPHS)if(d[n]!==undefined)m.morphTargetInfluences[d[n]]=vals[n]||0;}}
function getRawMorphs(){const o={};for(const m of meshes){const d=m.morphTargetDictionary;if(!d)continue;for(const n of RAW_MORPHS)if(d[n]!==undefined)o[n]=m.morphTargetInfluences[d[n]];}return o;}
function resetRig(){resetSleeves();for(const[n,q]of hairRest)n.quaternion.copy(q);vrm.humanoid.resetNormalizedPose();vrm.scene.position.set(0,originY,0);vrm.scene.rotation.set(0,0,0);env.rotation.set(0,0,0);for(const[name,r]of Object.entries(rest)){bone(name).position.copy(r.position);bone(name).quaternion.copy(r.quaternion);}for(const[n,r]of skirtRest){n.position.copy(r.position);n.quaternion.copy(r.q);}ikReports.length=0;skirtReport.length=0;scene.updateMatrixWorld(true);}

// ------------------------------------------------------------------ compatibility
const famOf=id=>LIB.bases[id].family;
function legAllowed(base,leg,side,C){const d=LIB.legs[leg];if(!d)return false;return d.bases.includes(base);}
function defaultLeg(base,side,C,bp){const f=famOf(base);if(base==='B04')return side===supportSideOf(C,bp)?'L01':'L04';if(f==='stand')return'L01';if(base==='B05'||base==='B06')return'L08';if(base==='B07')return'L11';if(base==='B08')return'L01';return'BASE';}
const supportSideOf=(C,bp)=>bp.supportSide>=0?'left':'right';
function resolveLegs(C,bp,explicitBase){const base=C.base.id;for(const side of sides){let id=C.legs[side].id;const isB04raise=base==='B04'&&side!==supportSideOf(C,bp);
  if(base==='B04'){const lift=LIB.legs[id]?.lift;if(isB04raise&&!lift){const nid='L04';notice(`${side==='left'?'왼':'오른'}다리: B04는 지지하지 않는 다리를 들어야 합니다. ${id} → ${nid}(무릎 앞으로 들기)로 변경`,'limited');id=nid;C.legs[side]={id,params:{}};}
   else if(!isB04raise&&lift){notice(`${side==='left'?'왼':'오른'}다리: B04 지지 다리는 바닥 지지만 가능합니다. ${id} → L01`,'limited');id='L01';C.legs[side]={id,params:{}};}}
  if(id==='BASE'&&!LIB.legs.BASE.bases.includes(base)){id=defaultLeg(base,side,C,bp);C.legs[side]={id,params:{}};}
  if(id!=='BASE'&&!legAllowed(base,id,side,C)){const nid=defaultLeg(base,side,C,bp);notice(`${side==='left'?'왼':'오른'}다리 ${id}(${LIB.legs[id]?.name})는 ${base}(${LIB.bases[base].name})와 호환되지 않아 ${nid}로 변경했습니다. 상체·손 설정은 유지합니다.`,id==='L01'?'info':'limited');C.legs[side]={id:nid,params:{}};}}}

// ------------------------------------------------------------------ legs
function legTargets(C,bp,base,fam){const tg={},contact={},kneeX={},pole={},pitch={},knee={};const sup=supportSideOf(C,bp);
 for(const side of sides){const s=sg(side),leg=C.legs[side].id,def=LIB.legs[leg],lp=P('leg_'+side,def.controls,C.legs[side].params,(side==='left'?'왼':'오른')+'다리 '+leg);knee[side]=lp;
  let fx=.048,fz=0,fy=ankleY,kx=.055;pitch[side]=0;contact[side]=true;pole[side]=null;
  if(fam==='stand'){if(base==='B01'){fx+=bp.footGap/2;kx+=bp.footGap/2;}if(base==='B02')fx=.065;if(base==='B03'){const front=(bp.frontSide>=0?'left':'right')===side;fz+=front?bp.stride*.62:-bp.stride*.38;}}
  if(fam==='squat'){fx=.055+bp.footGap/2;fz=.04;kx=.055+bp.footGap/2+bp.kneeSpread;}
  if(fam==='chair'){fx=.05;kx=.053;fz=hipZ(base,bp)+.42;}
  let t=V([s*fx,fy,fz]);
  if(leg==='L01'){t.x+=s*lp.footX;t.z+=lp.footZ;kx-=lp.kneeIn||0;}if(lp.heel&&contact[side]){pitch[side]=lp.heel;t.y+=.085*Math.sin(deg(lp.heel));}/* 까치발: 발목을 세우고 발목 목표를 올림(발끝은 접지 보정이 바닥에 맞춤) */
  if(leg==='L02'){t.z+=lp.dist;t.x+=s*lp.spread;}
  if(leg==='L03'){t.x+=s*lp.dist;kx+=lp.dist*.7;}
  if(leg==='L07'){t.x=-s*(lp.cross);t.z+=lp.gapZ;kx=-s*lp.cross*.4*s;}
  if(leg==='L04'){t=V([s*fx,ankleY+lp.height,T.MathUtils.lerp(.26,.04,lp.knee)]);contact[side]=false;pitch[side]=-10;}
  if(leg==='L05'){t=V([s*(fx+.10+lp.height*.9-lp.knee*.08),ankleY+lp.height+lp.knee*.05,.02]);contact[side]=false;pitch[side]=-5;}
  if(leg==='L06'){t=V([s*fx,ankleY+.10+.22*lp.knee+(lp.heelLift||0),-(.10+lp.thigh)]);contact[side]=false;pitch[side]=lp.anklePitch ?? 18;}
  if(leg==='L08'){t.z+=lp.footZ;t.x+=s*lp.footX;}
  if(leg==='L09'&&fam==='chair'&&base!=='B07'){const hp=pos(side+'UpperLeg'),ang=T.MathUtils.lerp(40,8,lp.dist);t=hp.clone().add(V([0,-Math.sin(deg(ang)),Math.cos(deg(ang))]).multiplyScalar(legLen*(.98-.25*lp.knee)));contact[side]=false;pitch[side]=-20;}/* 발을 들어 앞으로 뻗기(허벅지 좌석 유지) */
  if(leg==='L10'){t.z-=lp.pull;t.y+=.035*lp.pull/.22;pitch[side]=25*lp.pull/.22;}
  if(fam==='air'||(base==='B07')){contact[side]=false;}
  tg[side]=t;kneeX[side]=s*kx;}
 return{tg,contact,kneeX,pole,pitch,knee};}
function seatPen(){if(!seat.visible)return 0;const box=new T.Box3().setFromObject(seatTop),top=box.max.y;let pen=0;for(const[m,i]of hipSamples){const p=vtx(m,i);if(p.x>box.min.x&&p.x<box.max.x&&p.z>box.min.z&&p.z<box.max.z-.08)pen=Math.max(pen,top-p.y);}return pen;}/* 좌석 앞끝 8cm 안쪽(엉덩이 영역)만: 다리를 뻗을 때 허벅지가 앞끝에 걸치는 것은 제외 */
function hipZ(base,bp){if(base==='B06')return-.12;return-.25;}

function solveDirectLegs(C,bp,base){const d=LIB.bases[base];const sup={B09:{left:[0,95,85],right:[0,95,85]},B10:{left:[-78,156,102],right:[-78,156,102]},B11:{left:[-90,3,0],right:[-90,3,0]},B12:{left:[-70,135,115],right:[-70,135,115]}}[base];
 for(const side of sides){const s=sg(side);let a=sup[side].slice(),q;
  if(base==='B09'){q=qE(0,0,s*bp.kneeGap/2).multiply(qE(a[0],0,0));setLocal(side+'UpperLeg',q);setLocal(side+'LowerLeg',qE(a[1],0,0));setLocal(side+'Foot',qE(a[2],0,0));continue;}
  if(base==='B10'){const up=bp.pelvisHeight;setLocal(side+'UpperLeg',qE(a[0]+up*.5,0,0));setLocal(side+'LowerLeg',qE(a[1]-up,0,0));setLocal(side+'Foot',qE(a[2]-up*.5,0,0));continue;}
  if(base==='B11'){let kb=bp.kneeBend,ux=a[0];const leg=C.legs[side];if(leg.id==='L09'){const lp=P('leg_'+side,LIB.legs.L09.controls,leg.params,'다리 L09');kb=lp.knee*90;ux=-90+(1-lp.dist)*25;}
   q=new T.Quaternion().setFromAxisAngle(V([0,1,0]),deg(s*bp.spread)).multiply(qE(ux+kb*.5,0,0));setLocal(side+'UpperLeg',q);setLocal(side+'LowerLeg',qE(kb,0,0));setLocal(side+'Foot',qE(-kb*.3,0,0));continue;}
  if(base==='B12'){const f=bp.foldSide>=0?1:-1;setLocal(side+'UpperLeg',qE(a[0],38*f,-18*f));setLocal(side+'LowerLeg',qE(a[1],0,0));setLocal(side+'Foot',qE(a[2],0,0));}}
 sync();const before=minY(lowerSamples);bone('hips').position.y-=before;sync();
 return{mode:'skinned lower-body floor alignment (v0.5 방식)',samples:lowerSamples.length,minY:minY(lowerSamples),hipY:pos('hips').y,physicalStability:false};}

// ------------------------------------------------------------------ arms / wrists / fingers
function anchorFrame(anchor,side){const s=sg(side);if(anchor==='head')return{o:pos('head'),q:wq('head')};if(anchor==='hips')return{o:pos('hips'),q:wq('hips')};if(anchor==='chest')return{o:pos('chest'),q:wq('chest')};return{o:pos(side+'UpperArm'),q:wq('chest')};}
function armTarget(side,def,ap,override){const s=sg(side),anchor=override?.anchor||def.anchor,off=V(override?.offset||def.offset);off.x*=s;off.x+=s*ap.side;off.y+=ap.up;off.z+=ap.fwd;const f=anchorFrame(anchor,side);return f.o.clone().add(off.applyQuaternion(f.q));}
function solveArm(side,def,ap,target){const s=sg(side),sh=pos(side+'UpperArm');let t=target.clone();if(ap.reach){t=sh.clone().add(t.clone().sub(sh).multiplyScalar(1+ap.reach));}
 if(seat.visible){const box=new T.Box3().setFromObject(seatTop).expandByScalar(.02);if(t.x>box.min.x&&t.x<box.max.x&&t.z>box.min.z&&t.z<box.max.z&&t.y<box.max.y+.035){const ny=box.max.y+.035;notice(`${side==='left'?'왼':'오른'}손 목표가 좌석 안이라 좌석 윗면 위로 ${((ny-t.y)*100).toFixed(1)}cm 올렸습니다.`,'limited');t.y=ny;}}
 const d=t.distanceTo(sh),max=armLen*.985;if(d>max){t=sh.clone().add(t.clone().sub(sh).setLength(max));notice(`${side==='left'?'왼':'오른'}팔: 손 목표가 팔 길이 밖이라 ${((d-max)*100).toFixed(1)}cm 당겼습니다.`,'limited');}
 const chestQ=wq('chest'),pv=V(def.pole);pv.x*=s;pv.applyQuaternion(chestQ);const axis=t.clone().sub(sh).normalize();if(ap.elbow)pv.applyAxisAngle(axis,deg(s*ap.elbow));/* + = 팔꿈치 바깥/위 (렌더 확인) */const pole=sh.clone().add(pv);
 ik(side+'UpperArm',side+'LowerArm',side+'Hand',t,pole);const el=pos(side+'LowerArm'),proj=sh.clone().addScaledVector(axis,el.clone().sub(sh).dot(axis)),bend=el.clone().sub(proj),pdir=pv.clone().addScaledVector(axis,-pv.dot(axis));
 return{target:t.toArray(),elbowAgainstPole:bend.length()>.01&&bend.dot(pdir)<0,elbow:el.toArray()};}
function wristFrame(side,armDef,W,wp,camRig){const s=sg(side),q=wq(armDef.dirFrame||(armDef.anchor==='hips'?'hips':'chest'));let n=V(W.normal.map(v=>v==='side'?s:v==='-side'?-s:v));n.applyQuaternion(q);
 const hand=pos(side+'Hand');if(wp.faceCamera>=.5)n=camRig.clone().sub(hand).normalize();
 let f=V(armDef.fingerDir);f.x*=s;f.applyQuaternion(q).normalize();if(armDef.dirPriority&&wp.faceCamera<.5){/* 손가락 방향 우선: 손바닥 법선을 손가락에 수직이 되게 눕힘(손목을 꺾는 자세용) */const n2=n.clone().addScaledVector(f,-n.dot(f));if(n2.length()>.2)n=n2.normalize();}let fo=f.clone().addScaledVector(n,-f.dot(n));
 if(fo.length()<.35){const fore=hand.clone().sub(pos(side+'LowerArm')).normalize();fo=fore.addScaledVector(n,-fore.dot(n));if(fo.length()<.2)fo=V([0,1,0]).addScaledVector(n,-n.y);}
 f=fo.normalize();
 if(wp.roll){/* + = 손가락이 몸 안쪽(-s X)으로 */const inward=V([-s,0,0]).applyQuaternion(q);const ang=deg(wp.roll);const f1=f.clone().applyAxisAngle(n,ang),f2=f.clone().applyAxisAngle(n,-ang);f=(f1.dot(inward)>=f2.dot(inward))?f1:f2;}
 if(wp.flex){const ax=f.clone().cross(n).normalize();f.applyAxisAngle(ax,deg(wp.flex));n.applyAxisAngle(ax,deg(wp.flex));}
 if(wp.dev){const thumb=n.clone().cross(f).multiplyScalar(-s).normalize();const ax=f.clone().cross(thumb).normalize();f.applyAxisAngle(ax,deg(wp.dev));}
 if(wp.pron)n.applyAxisAngle(f,deg(-s*wp.pron));
 setHandFrame(side,f,n);const lim=clampWrist(side);const hq=wq(side+'Hand');const fF=V([sg(side),0,0]).applyQuaternion(hq),nF=V([0,-1,0]).applyQuaternion(hq);const r={fingerDirection:fF.toArray(),palmNormal:nF.toArray(),wristLimit:lim};const fore=pos(side+'Hand').sub(pos(side+'LowerArm')).normalize();r.forearmAngle=Math.acos(clamp(fore.dot(fF),-1,1))*R2D;
 if(lim.adjustedDeg>3)notice(`${side==='left'?'왼':'오른'}손목: 요청 방향이 손목 가동 한계(굽힘 ${WRIST_LIMIT.swing}°, 전완 회전 ±${WRIST_LIMIT.twist}°)를 넘어 ${lim.adjustedDeg.toFixed(0)}° 조정했습니다(요청 굽힘 ${lim.swingDeg.toFixed(0)}°, 회전 ${lim.twistDeg.toFixed(0)}°).`,'limited');return r;}
export const WRIST_LIMIT={swing:80,twist:95};
function clampWrist(side){const la=wq(side+'LowerArm'),h=wq(side+'Hand');const Rq=la.clone().invert().multiply(h);let tw=new T.Quaternion(Rq.x,0,0,Rq.w);if(tw.lengthSq()<1e-12)tw.set(0,0,0,1);tw.normalize();const sw=Rq.clone().multiply(tw.clone().invert());
 let twA=2*Math.atan2(tw.x,tw.w)*R2D;if(twA>180)twA-=360;if(twA<-180)twA+=360;const swA=2*Math.acos(Math.min(1,Math.abs(sw.w)))*R2D;
 const twC=clamp(twA,-WRIST_LIMIT.twist,WRIST_LIMIT.twist),swS=swA>WRIST_LIMIT.swing?WRIST_LIMIT.swing/swA:1;const tw2=new T.Quaternion().setFromAxisAngle(V([1,0,0]),deg(twC)),sw2=new T.Quaternion().slerp(sw,swS);const R2=sw2.multiply(tw2);
 const adj=2*Math.acos(Math.min(1,Math.abs(R2.dot(Rq))))*R2D;if(adj>.01)worldQ(side+'Hand',la.clone().multiply(R2));return{swingDeg:swA,twistDeg:twA,adjustedDeg:adj};}
const FINGERS=['Thumb','Index','Middle','Ring','Little'],SUF=f=>f==='Thumb'?['Metacarpal','Proximal','Distal']:['Proximal','Intermediate','Distal'];
function fingerShape(H,hp,extra={}){const relax=LIB.fingers.H01.curls;const out={curls:{},spread:{},euler:null};const lerp=(a,b,t)=>a.map((v,i)=>v+(b[i]-v)*t);
 for(const f of FINGERS){let c=H.curls[f]?H.curls[f].slice():relax[f].slice(),sp=H.spread?.[f]||0;
  switch(H.id){case'H01':c=relax[f].map(v=>v*hp.amount);break;case'H02':c=lerp(relax[f],H.curls[f],hp.open);sp*=hp.open;break;case'H03':sp*=hp.spread;break;
   case'H04':if(f!=='Thumb')c=c.map(v=>v*hp.grip);else{c=lerp([30,40,25],[8,10,6],hp.thumb);sp=55-45*hp.thumb;}break;
   case'H05':if(f==='Index')sp=-hp.vSpread*.57;if(f==='Middle')sp=hp.vSpread*.43;break;
   case'H06':if(f==='Index')c=[70,80,55].map(v=>v*hp.indexCurl);else if(f!=='Thumb')c=c.map(v=>v*hp.fold);break;
   case'H07':if(['Middle','Ring','Little'].includes(f))sp*=hp.othersSpread;break;
   case'H08':sp*=hp.spread;if(f==='Thumb'){c=[30,40,25];sp=55;}break;
   case'H09':case'H10':if(f!=='Thumb')c=c.map(v=>v*hp.curve);break;
   case'H12':if(f!=='Thumb'){const k={Index:.55,Middle:.8,Ring:1,Little:1.15}[f],w=hp.wrap+(extra.fitExtra?.[f]||0);c=[c[0]+w*.35*k,c[1]+w*k,c[2]+w*.6*k].map(v=>Math.max(0,v));}break;
   case'H13':case'H15':case'H16':if(!(H.gesture||[]).includes(f))c=c.map(v=>v*hp.fold);break;case'H14':if(f!=='Thumb')c=[c[0]*(.6+.4*hp.curl),c[1]*hp.curl,c[2]*hp.curl];break;
   case'H11':{const k=(1+(.034-hp.diameter)*12)*hp.curl;if(f!=='Thumb')c=c.map(v=>v*k);break;}}
  if(extra.knuckleBend&&f!=='Thumb')c[0]+=extra.knuckleBend;
  out.curls[f]=c;out.spread[f]=sp;}
 if(H.thumbEuler)out.euler=clone(H.thumbEuler);return out;}
function applyFingers(side,shape){const s=sg(side);for(const f of FINGERS){const suf=SUF(f);for(let i=0;i<3;i++){const n=side+f+suf[i];const custom=f==='Thumb'&&shape.euler?.['Thumb'+suf[i]];rotate(n,custom?[custom[0],s*custom[1],s*custom[2]]:[0,s*(i===0?shape.spread[f]||0:0),-s*shape.curls[f][i]]);}}}
function solveOK(side,gap){// coordinate descent on thumb joints so thumb tip meets index tip (gap = target distance)
 const s=sg(side);let x=[60,-10,-30,-50,-40];const set=v=>{rotate(side+'ThumbMetacarpal',[v[0],s*v[1],s*v[2]]);rotate(side+'ThumbProximal',[0,0,s*v[3]]);rotate(side+'ThumbDistal',[0,0,s*v[4]]);bone(side+'Hand').updateMatrixWorld(true);};
 const cost=v=>{set(v);return Math.abs(tip(side,'Thumb').distanceTo(tip(side,'Index'))-gap);};let best=cost(x),step=16;
 const lim=[[0,100],[-45,30],[-70,20],[-100,10],[-90,10]];for(let it=0;it<60&&step>.5;it++){let improved=false;for(let k=0;k<5;k++)for(const d of[-step,step]){const y=x.slice();y[k]=clamp(y[k]+d,...lim[k]);const cst=cost(y);if(cst<best-1e-6){best=cst;x=y;improved=true;}}if(!improved)step/=2;}
 set(x);scene.updateMatrixWorld(true);return{thumbEuler:x,distance:tip(side,'Thumb').distanceTo(tip(side,'Index')),error:best};}

// ------------------------------------------------------------------ body capsules (penetration estimate)
function propClearance(o,ax,r,side){/* 대파 줄기(-15~+15cm)+잎(~+39cm) 축 표본 vs 머리·몸통 캡슐. 반환 min = 표면 간 최소 거리(음수=관통) */const hipC=pos('leftUpperLeg').lerp(pos('rightUpperLeg'),.5).add(V([0,.05,0]).applyQuaternion(wq('hips'))),neck=pos('neck'),headC=pos('head').add(V([0,.085,.01]).applyQuaternion(wq('head'))),chestP=pos('chest');const caps=[['몸통',hipC,chestP,.09],['몸통',chestP,neck,.075],['머리',headC,headC,.10]];let best={min:9,body:null,at:null};for(let i=0;i<=16;i++){const t=-.15+i*(.54/16),rr=t>.15?.012:r,p=o.clone().addScaledVector(ax,t);for(const[name,a,b,R]of caps){const d=segDist(p,a,b)-R-rr;if(d<best.min)best={min:+d.toFixed(4),body:name,at:+t.toFixed(3)};}}return best;}
function segDist(p,a,b){const ab=b.clone().sub(a),t=clamp(p.clone().sub(a).dot(ab)/ab.lengthSq(),0,1);return p.distanceTo(a.clone().addScaledVector(ab,t));}
function bodyChecks(contactSides){const hipC=pos('leftUpperLeg').lerp(pos('rightUpperLeg'),.5).add(V([0,.05,0]).applyQuaternion(wq('hips')));const neck=pos('neck');const headC=pos('head').add(V([0,.085,.01]).applyQuaternion(wq('head')));
 const chestP=pos('chest');const caps=[['몸통',hipC,chestP,.09],['몸통',chestP,neck,.075],['머리',headC,headC,.10],...sides.map(s=>[(s==='left'?'왼':'오른')+'허벅지',pos(s+'UpperLeg').lerp(pos(s+'LowerLeg'),.15),pos(s+'LowerLeg'),.05])];const res={};
 for(const side of sides){let worst={depth:-1};const el=pos(side+'LowerArm'),hd=pos(side+'Hand'),pts=[];for(let i=1;i<=4;i++)pts.push([el.clone().lerp(hd,i/4),.032,'전완']);pts.push([palmCenter(side),.025,'손바닥']);for(const f of['Index','Middle','Thumb','Little'])pts.push([tip(side,f),.008,f+' 끝']);
  for(const[p,r,label]of pts)for(const[name,a,b,R]of caps){let d=R+r-segDist(p,a,b);if(contactSides[side]?.includes(name)&&label!=='전완')d-=name.includes('허벅지')?.025:.012;if(d>worst.depth)worst={depth:d,part:label,body:name};}
  res[side]={maxPenetration:+worst.depth.toFixed(4),part:worst.part,body:worst.body};}
 const legs={kneeGap:pos('leftLowerLeg').distanceTo(pos('rightLowerLeg')),ankleGap:pos('leftFoot').distanceTo(pos('rightFoot'))};
 return{arms:res,legs,method:'캡슐 근사(몸통 하부 r9cm·상부 r7.5cm·머리 r10cm·허벅지 r5cm vs 전완 r3.2cm·손가락 끝 r0.8cm). 실제 메시 충돌 아님'};}
function skirtCheck(){const out=[];for(const[n]of skirtRest){if(!n.children[0])continue;const tipP=n.children[0].getWorldPosition(new T.Vector3()),side=n.name.endsWith('_L')?'left':'right';const d=segDist(tipP,pos(side+'UpperLeg'),pos(side+'LowerLeg'));out.push({bone:n.name,distanceToThighAxis:+d.toFixed(3),suspect:d<.045});}return out;}

// ------------------------------------------------------------------ skirt / hair (v0.5 logic)
function correctSkirt(fam){const blend=fam==='air'?(applied.base?.skirtFollow??1):1;if(blend<=0)return;if(!current.skirt||!['chair','squat','floor','air'].includes(fam))return;const cfg=legacy.garmentCorrection;for(const[n]of skirtRest){const kind=n.name.startsWith('Front')?'front':n.name.startsWith('Side')?'side':'back';if(kind==='back')continue;const side=n.name.endsWith('_L')?'left':'right',target=pos(side+'UpperLeg').lerp(pos(side+'LowerLeg'),kind==='front'?cfg.frontThighFraction:cfg.sideThighFraction);target.y+=kind==='front'?cfg.frontLift:cfg.sideLift;if(kind==='side')target.x+=sg(side)*cfg.sideOutset;const origin=n.getWorldPosition(new T.Vector3()),from=n.children[0].getWorldPosition(new T.Vector3()).sub(origin).normalize(),to=target.clone().sub(origin).normalize(),q=new T.Quaternion().setFromUnitVectors(from,to).multiply(n.getWorldQuaternion(new T.Quaternion()));n.quaternion.slerp(n.parent.getWorldQuaternion(new T.Quaternion()).invert().multiply(q),blend);scene.updateMatrixWorld(true);skirtReport.push({bone:n.name,target:target.toArray()});}sync();}
function correctHair(seatBox){const modified=[];const inSeat=p=>seatBox&&seatBox.containsPoint(p);const sideMin=side=>{let y=Infinity,seatHits=0;for(const[m,i,o]of hairSamples){if(o!==side)continue;const p=vtx(m,i);y=Math.min(y,p.y);if(inSeat(p))seatHits++;}return{y,seatHits};};
 for(const side of['L','R']){const node=[...hairRest.keys()].find(n=>n.name==='Twintail0_'+side);const q=node.getWorldQuaternion(new T.Quaternion());for(let a=0;a<=85;a+=5){const trial=new T.Quaternion().setFromAxisAngle(V([0,0,1]),deg((side==='L'?1:-1)*a)).multiply(q);node.quaternion.copy(node.parent.getWorldQuaternion(new T.Quaternion()).invert().multiply(trial));sync();const r=sideMin(side);if(r.y>=.005&&r.seatHits===0){if(a)modified.push({bone:node.name,angle:a});break;}}}
 sync();const l=sideMin('L'),r=sideMin('R');hairReport={modified,samples:hairSamples.length,minY:Math.min(l.y,r.y),seatHits:l.seatHits+r.seatHits,method:'트윈테일 본을 옆으로 회전하여 바닥·좌석 회피 (표본 검사)',notSolved:'몸통 관통·천 물리'};}

// ------------------------------------------------------------------ main apply
let current=defaultCombo(),lastGood=null,lastSleeveParams=null;export let inspection={};
export const getCombo=()=>clone(current);
let camRigCache=V([0,.95,4]);export function setCameraForRig(p){camRigCache=p.clone();}
export function apply(input={},opts={}){notices=[];applied={};const prev=clone(current);
 let C=opts.replace?mergeDeep(defaultCombo(),clone(input)):mergeDeep(clone(current),clone(input));
 try{
  if(!LIB.bases[C.base.id])throw Error('알 수 없는 기본 자세 '+C.base.id);
  // coop: install parts (coop owns listed slots); individual edits to owned slots release it
  if(C.coop?.id){const cs=LIB.coop[C.coop.id];if(!cs)throw Error('알 수 없는 협동 세트 '+C.coop.id);
   const edited=!opts.replace&&['arms','wrists','fingers'].some(g=>cs[g].some(x=>x)/* 세트가 소유한 슬롯만 */&&sides.some(s=>input[g]?.[s]?.id&&input[g][s].id!==prev[g]?.[s]?.id));
   if(edited&&!('coop'in input)){notice(`${cs.name}(${cs.id}): 세트가 소유한 팔·손목·손가락 ID를 바꿔 세트를 해제했습니다. 현재 파츠 값은 유지됩니다.`,'limited');C.coop={id:null,params:{}};}
   else{if(['C01','C03','C04','C05','C09','C10','C11'].includes(cs.id)){for(const side of sides){const o=side==='left'?'right':'left';if(input.arms?.[side]?.params&&!input.arms?.[o]?.params){C.arms[o].params={...C.arms[o].params,...clone(input.arms[side].params)};notice(`${cs.name}: 관계 유지를 위해 ${o==='left'?'왼':'오른'}팔에도 같은 조절값(좌우 대칭)을 적용했습니다.`,'info');}}}
    const cp=P('coop',cs.controls,C.coop.params,cs.id);const own=coopSides(cs,cp);for(const side of sides){const i=own[side];if(i===null)continue;for(const[g,key]of[['arms','arms'],['wrists','wrists'],['fingers','fingers']]){const id=cs[key][i];if(id&&C[g][side].id!==id)C[g][side]={id,params:(C[g][side].id===id?C[g][side].params:{})};}}}}
  const B=LIB.bases[C.base.id],fam=B.family,bp=P('base',B.controls,C.base.params,C.base.id);resolveLegs(C,bp,'base'in input);
  current=C;resetRig();
  // ---- pelvis
  const tv={};for(const[k,t]of Object.entries(LIB.torso))tv[k]=P('torso_'+k,[t.control],{value:C.torso[k]},k).value;
  let t3=clamp(tv.T03,B.pelvisRange[0],B.pelvisRange[1]);if(t3!==tv.T03)notice(`T03 골반 높이: ${B.id}에서는 ${(B.pelvisRange[0]*100).toFixed(0)}~${(B.pelvisRange[1]*100).toFixed(0)}cm만 허용 → ${(t3*100).toFixed(1)}cm 적용`,'limited');applied.torso_T03={value:t3};
  const off=V([0,-.003,0]);const sup=supportSideOf(C,bp);
  if(fam==='stand'){if(C.base.id==='B01')off.y-=bp.kneeBend;if(C.base.id==='B02')off.x+=sg(sup)*bp.shift;if(C.base.id==='B03')off.z+=bp.stride*.12;if(C.base.id==='B04')off.x+=sg(sup)*bp.balance;}
  if(fam==='squat')off.set(0,-.64+bp.pelvisHeight,-.10);
  if(fam==='chair'){const h=C.base.id==='B07'?bp.seatHeight:C.base.id==='B06'?.4725:bp.seatHeight;off.set(0,h+SEAT_ABOVE-baseHip.y,hipZ(C.base.id,bp)-baseHip.z);}
  // knee requests (L01 knee) -> contrapposto: lower pelvis by half and roll toward that side
  let rollAuto=0;if(fam==='stand'){const kl=C.legs.left.id==='L01'?applied.leg_left?.knee??0:0;}
  off.x+=tv.T01;off.z+=tv.T02;off.y+=t3;
  if(fam==='chair'){const seatFrontZ=C.base.id==='B06'?(off.z+baseHip.z)+bp.seatDepth:.015;placeSeat(C.base.id==='B07'?bp.seatHeight:C.base.id==='B06'?.4725:bp.seatHeight,seatFrontZ);}else seat.visible=false;
  bone('hips').position.add(off);
  const legsT=fam==='floor'?null:legTargets(C,bp,C.base.id,fam);
  if(legsT){const kn=sides.map(s=>C.legs[s].id==='L01'?legsT.knee[s].knee:0);const dk=kn[0]-kn[1];bone('hips').position.y-=Math.max(...kn)*.5+Math.min(...kn)*.5;rollAuto=-Math.asin(clamp(dk/(2*hipHalf),-.5,.5))*R2D;}
  const autoRollB=(C.base.id==='B02'?sg(sup)*3*bp.shift/.06:0);const hipsZ=-tv.T04+rollAuto+autoRollB;
  const hinge=fam==='stand'?clamp(Number(C.base.hingeBiasDeg)||tv.T09,0,50):0;
  const hipPivot=()=>pos('leftUpperLeg').add(pos('rightUpperLeg')).multiplyScalar(.5);
  const oldPivot=hinge?hipPivot():null;
  setLocal('hips',qE(tv.T05+hinge,0,hipsZ));
  if(oldPivot){const delta=oldPivot.sub(hipPivot());bone('hips').position.add(delta);sync();}
  // ---- legs
  let floorReport=null,autoDrop=0,air=null,seatLift=0;const contacts={left:false,right:false};
  if(fam==='floor')floorReport=solveDirectLegs(C,bp,C.base.id);
  else{const{tg,contact,kneeX,pitch}=legsT;
   if(fam==='air'){const hip=pos('hips');for(const side of sides){const s=sg(side),leg=C.legs[side].id;if(leg==='BASE'){tg[side]=V([s*.06,pos(side+'UpperLeg').y-legLen*(1-.42*bp.kneeBend),-bp.footBack]);pitch[side]=20*bp.kneeBend;}else{tg[side].y+=pos(side+'UpperLeg').y-legLen-ankleY+.02;}}}
   if(fam==='chair'&&C.base.id==='B07'){for(const side of sides){const s=sg(side),hp=pos(side+'UpperLeg');const kneeP=hp.clone().add(V([0,-.02,thighLen*.97]));let a=(1-bp.dangle)*50;const leg=C.legs[side].id;let ank=0;if(leg==='L11'){const lp=applied['leg_'+side];a-=lp.knee*35;ank=lp.ankle;}if(leg==='L09'){const lp=applied['leg_'+side];const ang=T.MathUtils.lerp(70,12,lp.dist);tg[side]=hp.clone().add(V([0,-Math.sin(deg(ang)),Math.cos(deg(ang))]).multiplyScalar(legLen*(.98-.25*lp.knee)));pitch[side]=-20;continue;}tg[side]=kneeP.add(V([0,-Math.cos(deg(a)),Math.sin(deg(a))]).multiplyScalar(shinLen));pitch[side]=-ank;}}
   for(const side of sides)contacts[side]=contact[side]&&fam!=='air'&&C.base.id!=='B07';
   if(fam==='stand'){const rises=sides.filter(sd=>contacts[sd]).map(sd=>.085*Math.sin(deg(applied['leg_'+sd]?.heel||0)));const r=rises.length?Math.min(...rises):0;if(r>0){bone('hips').position.y+=r;scene.updateMatrixWorld(true);notice(`까치발: 골반을 ${(r*100).toFixed(1)}cm 올렸습니다.`,'info');}}
   if(fam==='stand'||fam==='squat'){for(const side of sides){if(!contacts[side])continue;const hip=pos(side+'UpperLeg'),t=tg[side],h2=(hip.x-t.x)**2+(hip.z-t.z)**2,maxY=t.y+Math.sqrt(Math.max(0,(legLen-.0008)**2-h2));autoDrop=Math.max(autoDrop,hip.y-maxY);}
    if(autoDrop>.08)throw Error(`지지 발을 유지하려면 골반을 ${(autoDrop*100).toFixed(1)}cm 내려야 합니다(허용 8cm). 다리 거리·골반 이동을 줄이세요.`);
    if(autoDrop>0){bone('hips').position.y-=autoDrop;scene.updateMatrixWorld(true);notice(`발 접지를 유지하려고 골반을 ${(autoDrop*100).toFixed(1)}cm 자동으로 낮췄습니다.`,'limited');}}
   const legIK=()=>{ikReports.splice(0,ikReports.length,...ikReports.filter(r=>!/Leg$/.test(r.chain)));for(const side of sides){const hip=pos(side+'UpperLeg'),lifted=!contacts[side];const pole=V([kneeX[side],hip.y-.2,1.2]);if(C.legs[side].id==='L06')pole.set(kneeX[side],hip.y-.6,.8);
    ik(side+'UpperLeg',side+'LowerLeg',side+'Foot',tg[side],pole,(lifted||C.legs[side].id==='L07')?null:kneeX[side]);
    const toe=applied['leg_'+side]?.toe||0;const q=rest[side+'Foot'].worldQ.clone().premultiply(new T.Quaternion().setFromAxisAngle(V([0,1,0]),deg(sg(side)*toe))).multiply(new T.Quaternion().setFromEuler(new T.Euler(deg(pitch[side]),0,0)));worldQ(side+'Foot',q);}};legIK();
   const refineFeet=()=>{for(let it=0;it<2;it++){sync();let moved=false;for(const side of sides){if(!contacts[side])continue;const m=footBounds(side).min.y;if(Math.abs(m)>.002){tg[side].y-=m;moved=true;}}if(!moved)break;legIK();}};refineFeet();
   if(fam==='chair'){for(let it=0;it<4;it++){sync();const pen=Math.min(seatPen(),.10-seatLift);if(pen<=.004)break;bone('hips').position.y+=pen;scene.updateMatrixWorld(true);if(C.base.id==='B07'){for(const side of sides)tg[side].y+=pen;}legIK();refineFeet();seatLift+=pen;}sync();}
   if(fam==='air'){sync();const lo=minY(lowerSamples);bone('hips').position.y+=bp.airHeight-lo;sync();air={airHeight:bp.airHeight,lowest:minY(lowerSamples)};}}
  // ---- spine / chest (absolute)
  let lean=0,roll=0;/* roll: + = lean to character LEFT */if(['B05','B06','B09','B10','B13'].includes(C.base.id))lean=bp.lean;if(C.base.id==='B08')lean=27;if(C.base.id==='B04')roll=-sg(sup)*2*bp.balance/.05;if(C.base.id==='B12')roll=bp.balance;
  if(fam==='chair'&&C.base.id==='B07')lean=4;
  const zS=-(roll+tv.T07)-hipsZ*.5;
  setLocal('spine',qE((lean+tv.T06)*.45,tv.T08*.45,zS*.45));setLocal('chest',qE((lean+tv.T06)*.55,tv.T08*.55,zS*.55));
  // ---- arms pass (twice when gaze depends on hands)
  const camRig=V(C.camera?.position||[0,.95,4]).applyAxisAngle(V([0,1,0]),-deg(C.bodyYaw));/* 'camera' = 사진(촬영) 카메라 위치. 검토용 보기 카메라와 분리 */
  const cs=C.coop?.id?LIB.coop[C.coop.id]:null,cp=cs?applied.coop:null;let armInfo={},wristInfo={},okInfo={},coopInfo=null;const fingerFit={};
  {const E0=LIB.expressions[C.expression?.id||'E00'];if(E0&&E0.supported!==false){for(const k of Object.keys(vrm.expressionManager.expressionMap))vrm.expressionManager.setValue(k,0);for(const[k,v]of Object.entries(E0.values))vrm.expressionManager.setValue(k,v);vrm.expressionManager.update();setRawMorphs(E0.morphs||{});}}/* 얼굴 표면 측정 전에 표정(모프)을 먼저 적용: 결과가 이전 표정에 좌우되지 않게 */const headExtra={N01:0,N02:0};if(cs?.id==='C02')headExtra.N02=cp.tilt;if(cs?.id==='C06'){const hs=sg(coopSides(cs,cp).left!==null?'left':'right');headExtra.N02=hs*cp.tilt;headExtra.N01=-hs*cp.turn;}/* 볼콕: 손 쪽으로 갸웃 + 찌르는 볼이 보이게 살짝 돌림 */const doHead=()=>headPass(C,camRig,headExtra);doHead();
  const armPass=()=>{armInfo={};wristInfo={};for(const side of sides){const a0=LIB.arms[C.arms[side].id];if(!a0)throw Error('알 수 없는 팔 '+C.arms[side].id);const a=coopArmDef(cs,cp,side,a0);const ap=P('arm_'+side,a.controls,C.arms[side].params,(side==='left'?'왼':'오른')+'팔 '+a.id);const ov=cs?coopOverride(cs,cp,side,C):null;const t=armTarget(side,a,ap,ov);armInfo[side]=solveArm(side,a,ap,t);handPass(side,C,camRig);}
   if(cs)coopInfo=solveCoop(cs,cp,C,camRig);};
  const handPass=(side,C,camRig)=>{const a=coopHandDef(cs,cp,side,LIB.arms[C.arms[side].id]),W=LIB.wrists[C.wrists[side].id];if(!W)throw Error('알 수 없는 손목 '+C.wrists[side].id);const wp=P('wrist_'+side,W.controls,C.wrists[side].params,(side==='left'?'왼':'오른')+'손목 '+W.id);wristInfo[side]=wristFrame(side,a,W,wp,camRig);
   const H=LIB.fingers[C.fingers[side].id];if(!H)throw Error('알 수 없는 손가락 '+C.fingers[side].id);const hp=P('finger_'+side,H.controls,C.fingers[side].params,(side==='left'?'왼':'오른')+'손가락 '+H.id);const extra={};if(cs?.id==='C03'&&coopSides(cs,cp)[side]!==null)extra.knuckleBend=cp.bend;applyFingers(side,fingerShape(H,hp,extra));if(H.id==='H12'&&hp.fit>=.5)fingerFit[side]=fitFingersToFace(side,H,hp);if(H.id==='H07')okInfo[side]=solveOK(side,hp.ringGap);};
  armPass.hand=handPass;solveCoop.handPass=handPass;
  armPass();if(['leftHand','rightHand'].includes(C.gaze.target)){doHead();armPass();}
  // ---- expression
  const E=LIB.expressions[C.expression?.id||'E00'];if(!E)throw Error('알 수 없는 표정');if(E.supported===false)throw Error(`${E.name}: 모델에 좌우 눈 감기 바인딩이 없어 지원하지 않습니다.`);
  for(const k of Object.keys(vrm.expressionManager.expressionMap))vrm.expressionManager.setValue(k,0);for(const[k,v]of Object.entries(E.values))vrm.expressionManager.setValue(k,v);vrm.expressionManager.update();setRawMorphs(E.morphs||{});sync();
  // ---- garments
  correctSkirt(fam);
  const skirtTilt=C.skirtCounterTiltDeg ?? (tv.T09 * 4 / 3);
  if(C.skirt && hinge && skirtTilt){
    const pivot=pos('leftUpperLeg').lerp(pos('rightUpperLeg'),.5);
    const turn=new T.Quaternion().setFromAxisAngle(V([1,0,0]),-deg(clamp(skirtTilt,0,60)));
    for(const [panel] of skirtRest){
      const origin=panel.getWorldPosition(new T.Vector3()).sub(pivot).applyQuaternion(turn);
      origin.x*=1.08;
      origin.z*=1.14;
      const orientation=turn.clone().multiply(panel.getWorldQuaternion(new T.Quaternion()));
      panel.position.copy(panel.parent.worldToLocal(origin.add(pivot)));
      panel.quaternion.copy(panel.parent.getWorldQuaternion(new T.Quaternion()).invert().multiply(orientation));
    }
    sync();
  }
  const seatBox=seat.visible?new T.Box3().setFromObject(seatTop):null;correctHair(seatBox);
  // ---- environment toggles
  wall.visible=!!C.wall;let wallReport=null;if(C.wall){if(fam!=='stand')notice('벽 접촉 조건은 서기 계열(B01~B03)에서만 검토했습니다.','limited');const backZ=pos('chest').z-.085;wall.position.set(0,.925,backZ-.0175);wallReport={wallFrontZ:backZ,note:'가슴 본 뒤 8.5cm(등 표면 근사)에 제작용 벽 배치. 실제 등 메시 접촉 검증 아님'};}
  personProxy.visible=C.gaze.target==='person';pointProxy.visible=C.gaze.target==='point';pointProxy.position.fromArray(C.gaze.point);
  // ---- body yaw
  vrm.scene.rotation.y=deg(C.bodyYaw);env.rotation.y=deg(C.bodyYaw);sync();
  // ---- prop
  leek.visible=cs?.prop==='leek';let propInfo=null;if(leek.visible){const side=cp.side>=0?'left':'right',s=sg(side);const st=leek.getObjectByName('stalk');const r=(applied['finger_'+side]?.diameter||.034)/2;st.scale.set(2*r,1,2*r);const pc=palmCenter(side);const hq=wq(side+'Hand');const across=V([0,0,1]).applyQuaternion(hq);const palmN=V([0,-1,0]).applyQuaternion(hq);const gripC=pc.addScaledVector(palmN,r+.012);const dirL=across.clone().applyAxisAngle(palmN,deg(cp.tilt)).normalize();if(dirL.y<0)dirL.negate();/* 잎이 위로 */leek.quaternion.setFromUnitVectors(V([0,1,0]),dirL);const hold=cp.hold??.5;leek.position.copy(gripC).addScaledVector(dirL,(.5-hold)*.30);/* 줄기 길이 30cm 중 hold 지점을 손이 잡음 */leek.updateMatrixWorld(true);const ax=V([0,1,0]).applyQuaternion(leek.quaternion),gaps=['Index','Middle','Ring'].map(f=>{const tp=tip(side,f).sub(gripC);return Math.abs(tp.clone().sub(ax.clone().multiplyScalar(tp.dot(ax))).length()-r);});const grip=gaps.reduce((a,b)=>a+b,0)/gaps.length;const clr=propClearance(leek.position,ax,r,side);propInfo={side,diameter:r*2,gripCenter:gripC.toArray(),hold,clearance:clr,fingertipSurfaceGap:+grip.toFixed(4),method:'검지·중지·약지 끝과 대파 원통 표면 사이 평균 거리'};if(coopInfo&&cs.id==='C08'){coopInfo.relation.propInHand=grip;coopInfo.checks=coopInfo.checks.map(c=>c.key==='propInHand'?{...c,value:grip,pass:grip<=c.range[1]}:c);if(grip>.02)notice(`대파 잡기: 손가락 끝이 대파 표면에서 평균 ${(grip*100).toFixed(1)}cm 떨어져 있습니다.`,'problem');coopInfo.relation.propClearance=clr.min;coopInfo.checks=coopInfo.checks.map(c=>c.key==='propClearance'?{...c,value:clr.min,pass:clr.min>=c.range[0]}:c);}if(clr.min<-.01)notice(`대파가 ${clr.body}을(를) 약 ${(-clr.min*100).toFixed(1)}cm 관통합니다(캡슐 근사). 팔 파츠·대파 기울기·잡는 위치를 바꾸세요.`,'problem');}
  // ---- checks
  const feet=Object.fromEntries(sides.map(s=>{const b=footBounds(s);return[s,{min:b.min.toArray(),max:b.max.toArray(),ankle:pos(s+'Foot').toArray()}];}));
  const legIK=ikReports.filter(r=>/Leg$/.test(r.chain)),armIK=ikReports.filter(r=>/Arm$/.test(r.chain));
  const maxReach=Math.max(0,...ikReports.map(r=>r.error));const maxGround=Math.max(0,...sides.filter(s=>contacts[s]).map(s=>Math.abs(feet[s].min[1])));
  if(maxGround>.004)notice(`지지 발 바닥 오차 ${(maxGround*100).toFixed(1)}cm`,'problem');
  for(const r of legIK)if(r.error>.006)notice(`${r.chain} 발 목표 도달 오차 ${(r.error*100).toFixed(1)}cm (다리 길이 초과)`,contacts[r.chain.startsWith('left')?'left':'right']?'problem':'limited');
  for(const r of armIK)if(r.error>.006)notice(`${r.chain} 손 목표 도달 오차 ${(r.error*100).toFixed(1)}cm`,'limited');
  let seatInfo=null;if(seat.visible){const top=seatTop.position.y+.0225;let pen=0;const box=new T.Box3().setFromObject(seatTop);for(const[m,i]of hipSamples){const p=vtx(m,i);if(p.x>box.min.x&&p.x<box.max.x&&p.z>box.min.z&&p.z<box.max.z)pen=Math.max(pen,top-p.y);}seatInfo={seatTop:top,hipsAboveSeat:pos('hips').y-top,maxBodyBelowSeatTop:+pen.toFixed(4),autoSeatLift:+seatLift.toFixed(4),method:'엉덩이·허벅지 가중 정점 표본이 좌석 윗면 아래로 내려가면 골반을 그만큼 올리고 다리 IK 재계산'};if(seatLift>0)notice(`엉덩이가 좌석에 묻히지 않도록 골반을 ${(seatLift*100).toFixed(1)}cm 올렸습니다(정점 표본 기준).`,'info');if(pen>.03)notice(`엉덩이·허벅지 표본이 좌석 윗면 아래로 ${(pen*100).toFixed(1)}cm 들어갑니다(좌석 관통).`,'problem');}
  const contactParts={left:[],right:[]};if(cs)for(const side of sides)if(coopSides(cs,cp)[side]!==null){if(['C06','C02','C09'].includes(cs.id))contactParts[side].push('머리');if(['C07','C01','C04','C05','C08','C02'].includes(cs.id))contactParts[side].push('몸통');}
  for(const side of sides){const a=LIB.arms[C.arms[side].id];if(a.contact==='cheek'||a.contact==='chin')contactParts[side].push('머리');if(['hip','chest','back'].includes(a.contact))contactParts[side].push('몸통');if(a.contact==='head')contactParts[side].push('머리');if(['A01','A02'].includes(a.id))contactParts[side].push((side==='left'?'왼':'오른')+'허벅지');}
  const body=bodyChecks(contactParts);for(const side of sides){const b=body.arms[side];if(LIB.arms[C.arms[side].id].contact==='chin'&&b.body==='몸통'&&b.maxPenetration<.05)continue;/* 꽃받침: 손목·엄지가 턱 아래 목 앞에 모이는 자세(캡슐 근사 오탐) */if(b.maxPenetration>.015)notice(`${side==='left'?'왼':'오른'}팔 ${b.part}이(가) ${b.body}에 약 ${(b.maxPenetration*100).toFixed(1)}cm 겹칩니다(캡슐 근사).`,'problem');}
  const elbowBend=Object.fromEntries(armIK.filter(r=>r.chain.endsWith('UpperArm')).map(r=>[r.chain.startsWith('left')?'left':'right',+r.bendDegrees.toFixed(1)]));for(const[s,bd]of Object.entries(elbowBend))if(bd>145)notice(`${s==='left'?'왼':'오른'}팔꿈치 굽힘 ${bd.toFixed(0)}° — 팔토시·소매가 겹칠 수 있습니다.`,'limited');
  for(const side of sides){if(armInfo[side]?.elbowAgainstPole)notice(`${side==='left'?'왼':'오른'}팔꿈치가 지정 방향 반대로 뒤집혔습니다.`,'problem');const fa=wristInfo[side]?.forearmAngle;if(fa>80)notice(`${side==='left'?'왼':'오른'}손목이 전완 대비 ${fa.toFixed(0)}° 꺾였습니다(권장 80° 이하).`,'limited');}
  const knees=Object.fromEntries(legIK.filter(r=>r.chain.endsWith('UpperLeg')).map(r=>[r.chain.startsWith('left')?'left':'right',+r.bendDegrees.toFixed(1)]));
  if(C.legs.left.id==='L07'||C.legs.right.id==='L07'){if(body.legs.kneeGap<.10)notice(`다리 교차: 무릎 중심 간격 ${(body.legs.kneeGap*100).toFixed(1)}cm — 허벅지·무릎 겹침 가능(시각 확인 필요).`,'limited');}
  const skirt=skirtCheck();if(skirt.some(s=>s.suspect))notice(`치마 본 끝이 허벅지 축 4.5cm 안쪽입니다(치마 관통 의심: ${skirt.filter(s=>s.suspect).map(s=>s.bone).join(', ')}).`,'limited');
  if(hairReport.minY<-.003)notice('머리카락 바닥 관통이 남아 있습니다.','problem');if(hairReport.seatHits)notice(`머리카락 표본 ${hairReport.seatHits}개가 좌석 안에 있습니다.`,'problem');
  if(C.gaze.target==='camera')notice('시선: 눈동자 수평 추적 바인딩 없음 → 머리 회전으로 카메라를 봅니다.');
  sync();const camW=V(C.camera?.position||[0,.95,4]);const sleeves=fixSleeves(C.sleeveFix!==false,{camera:camW,fixed:(opts.quickSleeve&&lastSleeveParams)?lastSleeveParams:null,light:!!(opts.quickSleeve&&lastSleeveParams)});if(!(opts.quickSleeve&&lastSleeveParams))lastSleeveParams=C.sleeveFix===false?null:Object.fromEntries(sides.map(s=>[s,{k:sleeves[s].k,t:sleeves[s].t,s:sleeves[s].s,fa:sleeves[s].fa}]));for(const side of sides){const sv=sleeves[side];if(sv.pierce===undefined)continue;if(sv.rimBeyondMm>3.9)notice(`${side==='left'?'왼':'오른'}팔토시가 손목 평면을 ${sv.rimBeyondMm}mm 넘어 손을 덮습니다.`,'problem');if(sv.pierce.count>0)notice(`${side==='left'?'왼':'오른'}손 피부 정점 ${sv.pierce.count}개가 팔토시 표면을 뚫고 나옵니다(최대 ${sv.pierce.worstMm}mm).`,'problem');if(sv.twistOverLimit)notice(`${side==='left'?'왼':'오른'}손목 방향이 전완 회전 ${sv.twistDeg}°를 요구합니다(해부학 한계 약 90°). 손목 ID나 전완 회전 값을 바꾸세요.`,'limited');if(sv.enabled&&sv.retractCm>2.5)notice(`${side==='left'?'왼':'오른'}팔토시를 팔꿈치 쪽으로 ${sv.retractCm}cm 당겨 손이 가려지지 않게 했습니다.`,'info');}
  const status=notices.some(n=>n.type==='problem')?'문제 있음':notices.some(n=>n.type==='limited')?'보정·제한 적용':'수치 검사 통과';
  inspection={status,fingerFit,sleeves,contacts,feet,maxReach,maxGround,autoPelvisDrop:autoDrop,floor:floorReport,air,seat:seatInfo,wall:wallReport,hair:hairReport,skirt,body,elbowBend,kneeBend:knees,arms:armInfo,wrists:wristInfo,ok:okInfo,coop:coopInfo,prop:propInfo,applied:clone(applied),
   checks:['사지 IK 목표 오차','지지 발 바닥 표본 최저 y','좌석 관통(엉덩이 표본)','팔-몸 캡슐 겹침','팔꿈치 뒤집힘','팔꿈치 굽힘(팔토시)','손목 꺾임','치마 본-허벅지 거리','머리카락 바닥·좌석','협동 관계','팔토시가 손목 평면 넘음(손 가림)','손 피부의 팔토시 관통'],
   notImplemented:['무게중심 안정성','실제 메시 간 충돌','천·머리카락 물리','해부학적 전 관절 제한']};
  renderer.render(scene,camera);lastGood=snapshot();return{ok:true,status,notices:clone(notices),snapshot:lastGood};
 }catch(e){const msg=String(e.message||e);const keep=clone(notices);current=prev;if(lastGood){try{restore(lastGood,{quiet:true});}catch{}}notices=[...keep,{type:'error',text:msg}];inspection={...inspection,status:'적용 실패 · 이전 자세 유지'};return{ok:false,error:msg,notices:clone(notices),snapshot:lastGood};}}
export const getNotices=()=>clone(notices);

function headPass(C,camRig,ex={N01:0,N02:0}){const chestQ=wq('chest');let yaw=0,pitch=0;const tgt=C.gaze.target;let p=null;
 if(tgt==='camera')p=camRig.clone();if(tgt==='person')p=V([0,1.45,1.2]);if(tgt==='point')p=V(C.gaze.point);if(tgt==='leftHand'||tgt==='rightHand')p=pos(tgt==='leftHand'?'leftHand':'rightHand');
 if(p){const d=p.sub(pos('head')).applyQuaternion(chestQ.clone().invert());yaw=Math.atan2(d.x,d.z)*R2D;pitch=-Math.atan2(d.y,Math.hypot(d.x,d.z))*R2D;}
 const n=Object.fromEntries(['N01','N02','N03'].map(k=>[k,P('head_'+k,[LIB.head[k].control],{value:C.head[k]},k).value]));n.N01+=ex.N01||0;n.N02+=ex.N02||0;
 let Y=yaw+n.N01,X=pitch-n.N03,Z=-n.N02;const cy=clamp(Y,-60,60),cx=clamp(X,-50,40);if(cy!==Y||cx!==X)notice(`고개+시선 합성 회전이 한계(좌우 ±60°, 위 50°·아래 40°)를 넘어 제한했습니다. 요청 좌우 ${Y.toFixed(0)}°/상하 ${X.toFixed(0)}°`,'limited');
 const q=qE(cx,cy,Z,'YXZ');const qn=new T.Quaternion().slerp(q,.4);setLocal('neck',qn);setLocal('head',qn.clone().invert().multiply(q));
 // head local = neck^-1 * q  (both relative to chest frame since neck parent is chest)
 applied.gaze={target:tgt,yaw:+cy.toFixed(1),pitch:+cx.toFixed(1)};}

// ------------------------------------------------------------------ coop sets
function coopSides(cs,cp){if(cs.arms[1]!==null)return{left:0,right:1};if(cs.id==='C07'){if(cp.side===0)return{left:0,right:0};return cp.side>0?{left:0,right:null}:{left:null,right:0};}return cp.side>=0?{left:0,right:null}:{left:null,right:0};}
function coopOverride(cs,cp,side,C){const own=coopSides(cs,cp)[side];if(own===null)return null;const s=sg(side);
 switch(cs.id){case'C01':return{anchor:'chest',offset:[.035,.08+cp.height,.20+cp.fwd]};case'C03':return{anchor:'head',offset:[cp.gap/2,.20,.0]};case'C04':return{anchor:'chest',offset:[cp.gap/2+.012,.03+cp.height,.19]};
  case'C05':return{anchor:'hips',offset:[cp.gap/2+.02,.24+cp.height,.13]};case'C09':return{anchor:'head',offset:[.19+cp.gap,.0,.09]};case'C10':return{anchor:'hips',offset:[cp.gap/2+.04,.23+cp.height,-.11]};/* v0.6.5: 기본 위치가 팔 길이 안에 들도록 */case'C11':return{anchor:'head',offset:[.10+cp.gap,-.05+cp.height,.10]};default:return null;}}
function coopArmDef(cs,cp,side,a){if(!cs||coopSides(cs,cp)[side]===null)return a;if(cs.id==='C09')return{...a,pole:[.3,-.25,.0]};return a;}
function coopHandDef(cs,cp,side,a){if(!cs||coopSides(cs,cp)[side]===null)return a;if(cs.id==='C09')return{...a,fingerDir:[-1,.08,-.05],dirFrame:'head'};if(cs.id==='C02')return{...a,fingerDir:[a.fingerDir[0]+(cp.open-10)*.02,a.fingerDir[1],a.fingerDir[2]]};/* 세트 조절값 '손 벌림'만 반영. 나머지는 A07 파츠 기본값 *//* 꽃받침: 손바닥이 턱 옆을 감싸고 손가락은 볼을 따라 위·바깥 */return a;}
// face surface (顔 mesh) by raycast in the head frame: from -> to (head-local metres). Measured, not assumed.
const faceMeshes=meshes.filter(m=>[].concat(m.material).some(x=>x.name==='顔'));const _rc=new T.Raycaster();
function fitFingersToFace(side,H,hp){/* 손가락별로 굽힘을 조절해 손끝을 얼굴 표면 2mm 위에 얹음. 얼굴에서 5cm 넘게 떨어진 손가락은 그대로 */
 sync();for(const m of faceMeshes){m.computeBoundingSphere();m.computeBoundingBox();}const hq=wq('head'),ctr=pos('head').add(V([0,.045,.02]).applyQuaternion(hq));
 const gap=p=>{const d=p.clone().sub(ctr),r=d.length();d.normalize();_rc.set(ctr.clone().addScaledVector(d,.35),d.clone().negate());_rc.near=0;_rc.far=.35;const h=_rc.intersectObjects(faceMeshes,false)[0];return h?r-h.point.distanceTo(ctr):null;};
 const out={},fitExtra={};const setF=()=>applyFingers(side,fingerShape(H,hp,{fitExtra}));
 for(const f of['Index','Middle','Ring','Little']){fitExtra[f]=0;setF();const g0=gap(tip(side,f));if(g0===null||g0>.05){out[f]={skipped:true,gap:g0};continue;}
  let lo=-hp.wrap-12,hi=45;const ok=e=>{fitExtra[f]=e;setF();const g=gap(tip(side,f));return g===null||g>=.002;};
  if(!ok(lo)){fitExtra[f]=lo;out[f]={extra:lo,note:'가장 편 상태에서도 손끝이 얼굴 안쪽',gap:gap(tip(side,f))};continue;}
  if(ok(hi)){out[f]={extra:hi,gap:gap(tip(side,f))};continue;}
  for(let i=0;i<7;i++){const mid=(lo+hi)/2;if(ok(mid))lo=mid;else hi=mid;}fitExtra[f]=lo;setF();out[f]={extra:+lo.toFixed(1),gapMm:+((gap(tip(side,f))||0)*1000).toFixed(1)};}
 setF();return out;}
function faceHit(from,to){sync();/* 현재 포즈를 실제 메시 본에 반영한 뒤 측정 */const hq=wq('head'),hp=pos('head');const o=hp.clone().add(V(from).applyQuaternion(hq)),d=hp.clone().add(V(to).applyQuaternion(hq)).sub(o);const len=d.length();for(const m of faceMeshes){m.computeBoundingSphere();m.computeBoundingBox();}/* 포즈된 스킨 메시의 경계 갱신(숙인 자세에서 광선 누락 방지) */_rc.set(o,d.normalize());_rc.near=0;_rc.far=len;const h=_rc.intersectObjects(faceMeshes,false)[0];return h?{point:h.point.clone(),out:d.clone().negate()}:null;}
function solveCoop(cs,cp,C,camRig){const own=coopSides(cs,cp);const handPass=solveCoop.handPass;const rel={};const reIK=(side,t)=>{const a=coopArmDef(cs,cp,side,LIB.arms[C.arms[side].id]);const ap={...applied['arm_'+side],reach:0};solveArm(side,a,{...ap,side:0,up:0,fwd:0},t);handPass(side,C,camRig);};
 const H=n=>pos('head').add(V(n).applyQuaternion(wq('head')));
 if(cs.id==='C01'){for(let it=0;it<8;it++){const d=tip('left','Index').distanceTo(tip('right','Index'));if(d<.012)break;const mid=tip('left','Index').lerp(tip('right','Index'),.5);for(const side of sides){const e=mid.clone().sub(tip(side,'Index'));reIK(side,pos(side+'Hand').add(e.multiplyScalar(.9)));}}
  rel.indexTipDistance=tip('left','Index').distanceTo(tip('right','Index'));rel.thumbTipDistance=tip('left','Thumb').distanceTo(tip('right','Thumb'));}
 if(cs.id==='C06'){const side=own.left!==null?'left':'right',s=sg(side);const hit=faceHit([s*.22,.045,.20],[s*.02,.04,.03])||{point:H([s*.058,.03,.062]),out:V([s,0,.6]).applyQuaternion(wq('head')).normalize(),fallback:true};const cheek=hit.point,out=hit.out;
  const goal=cheek.clone().addScaledVector(out,.002-cp.press);for(let it=0;it<12;it++){const e=goal.clone().sub(tip(side,'Index'));if(e.length()<.0015)break;reIK(side,pos(side+'Hand').add(e));}rel.indexTipToCheek=tip(side,'Index').distanceTo(cheek);rel.cheekPoint=cheek.toArray();rel.cheekFromMesh=!hit.fallback;}
 if(cs.id==='C09'){for(const side of sides){const s=sg(side);const goal=H([s*(.02+cp.gap),.012+cp.height,.088]);const mid=()=>tip(side,'Index').lerp(tip(side,'Middle'),.5);for(let it=0;it<12;it++){const e=goal.clone().sub(mid());if(e.length()<.002)break;reIK(side,pos(side+'Hand').add(e));}const corner=faceHit([s*.02,.012,.3],[s*.02,.012,0])?.point||H([s*.02,.012,.08]);rel['tipToMouthCorner_'+side]=mid().distanceTo(corner);}rel.tipToMouthCorner=Math.max(rel.tipToMouthCorner_left,rel.tipToMouthCorner_right);rel.tipsApart=tip('left','Index').distanceTo(tip('right','Index'));}
 if(cs.id==='C07'){for(const side of sides){if(own[side]===null)continue;const s=sg(side);const hip=pos('hips').add(V([s*.13,.29,.0]).applyQuaternion(wq('hips')));for(let it=0;it<8;it++){const e=hip.clone().sub(palmCenter(side));if(e.length()<.003)break;reIK(side,pos(side+'Hand').add(e));}rel['palmToHip_'+side]=palmCenter(side).distanceTo(hip);}}
 if(cs.id==='C02'){const chin=(faceHit([0,-.25,.055],[0,.05,.055])?.point)||H([0,-.015,.06]);for(const side of sides){const s=sg(side);const goal=H([s*(.05+cp.open*.0004),.0+cp.height,.068-cp.height*.25]);/* 손바닥 중심이 턱선 옆·아래에 닿음. 손목은 턱 밑 가운데로 모임 */for(let it=0;it<8;it++){const e=goal.clone().sub(palmCenter(side));if(e.length()<.003)break;reIK(side,pos(side+'Hand').add(e));}}rel.handToChin=Math.max(...sides.map(s=>palmCenter(s).distanceTo(chin)));}
 if(cs.id==='C10'||cs.id==='C11')rel.handDistance=pos('leftHand').distanceTo(pos('rightHand'));
 if(cs.id==='C03'||cs.id==='C04'||cs.id==='C05'){rel.handDistance=pos('leftHand').distanceTo(pos('rightHand'));if(cs.id==='C03')rel.handsAboveHead=Math.min(pos('leftHand').y,pos('rightHand').y)-pos('head').y-.12;if(cs.id==='C05')rel.handsInFrontOfPelvis=(pos('leftHand').z+pos('rightHand').z)/2-pos('hips').z;}
 if(cs.id==='C08'){rel.propInHand=null;/* 소품 배치 후 측정 */}
 const checks=Object.entries(cs.relation||{}).map(([k,r])=>{const key=rel[k]!==undefined?k:Object.keys(rel).find(x=>x.startsWith(k));const v=key?rel[key]:null;return{key:k,range:r,value:v,pass:v===null?null:v>=r[0]-1e-6&&v<=r[1]+1e-6};});
 for(const c of checks)if(c.pass===false)notice(`${cs.name}: ${c.key} ${(c.value*100).toFixed(1)}cm가 유지 조건 ${(c.range[0]*100).toFixed(0)}~${(c.range[1]*100).toFixed(0)}cm를 벗어났습니다.`,'problem');
 return{id:cs.id,relation:rel,checks};}

// ------------------------------------------------------------------ snapshot / restore
export function snapshot(){sync();fixSleeves(current.sleeveFix!==false,{fixed:lastSleeveParams,light:true});return{rawArm:sleeveState(),rawMorphs:getRawMorphs(),version:LIB.version,model:profile.id,modelSha256:profile.sha256,combo:clone(current),pose:vrm.humanoid.getNormalizedPose(),rootPosition:vrm.scene.position.toArray(),rootYaw:vrm.scene.rotation.y,
 expressions:Object.fromEntries(Object.keys(vrm.expressionManager.expressionMap).map(k=>[k,vrm.expressionManager.getValue(k)])),rawHairRotations:Object.fromEntries([...hairRest].map(([n])=>[n.name,n.quaternion.toArray()])),rawSkirtPositions:Object.fromEntries([...skirtRest].map(([n])=>[n.name,n.position.toArray()])),rawSkirtRotations:Object.fromEntries([...skirtRest].map(([n])=>[n.name,n.quaternion.toArray()])),
 inspection:clone(inspection),notices:clone(notices),convention:LIB.convention};}
export function restore(saved,{quiet=false}={}){if(saved.modelSha256&&saved.modelSha256!==profile.sha256)throw Error('다른 모델의 스냅샷입니다.');current=clone(saved.combo);resetRig();vrm.humanoid.setNormalizedPose(saved.pose);vrm.scene.position.fromArray(saved.rootPosition);vrm.scene.rotation.y=saved.rootYaw||0;env.rotation.y=saved.rootYaw||0;for(const[k,v]of Object.entries(saved.expressions))vrm.expressionManager.setValue(k,v);vrm.expressionManager.update();setRawMorphs(saved.rawMorphs||{});sync();for(const[n,r]of skirtRest){n.position.fromArray(saved.rawSkirtPositions?.[n.name]||r.position.toArray());n.quaternion.fromArray(saved.rawSkirtRotations?.[n.name]||r.q.toArray());}for(const[n,q]of hairRest)n.quaternion.fromArray(saved.rawHairRotations?.[n.name]||q.toArray());sync();if(saved.rawArm)applySleeveState(saved.rawArm);else fixSleeves(current.sleeveFix!==false);inspection=clone(saved.inspection);notices=clone(saved.notices||[]);lastGood=saved;return saved;}

// legacy v0.5 selection -> v0.6 combo (meaning conversion, documented)
export function fromV05(sel){const A={A_DOWN:'A01',A_FACE:'A03',A_REACH:'A10',A_CHEST:'A08',A_MOUTH:'A06',A_UP:'A09',A_SIDE:'A11',A_CHEEK:'A05',A_CHIN:'A07'},H={H_RELAX:'H01',H_V:'H05',H_OPEN:'H02',H_INDEX:'H06',H_FIST:'H04',H_HALF:'H09',H_GYARU:'H05',H_HEART:'H10'},B={B_STAND:'B01',B_CHAIR:'B05',B_SQUAT:'B08',B_SHIFT:'B02',B_STEP:'B03',B_BEND:'B01',B_BALANCE:'B04',B_EDGE:'B06',B_HIGH:'B07',B_KNEEL:'B09',B_HEELS:'B10',B_FLOOR_FORWARD:'B11',B_FLOOR_SIDE:'B12',B_WALL:'B01'};
 const c=defaultCombo();c.base.id=B[sel.base]||'B01';if(sel.base==='B_WALL')c.wall=true;for(const s of sides){c.arms[s].id=A[sel[s+'Arm']]||'A01';c.fingers[s].id=H[sel[s+'Finger']]||'H01';}return c;}

function mergeDeep(a,b){if(Array.isArray(b)||typeof b!=='object'||b===null)return b;const o=(typeof a==='object'&&a&&!Array.isArray(a))?{...a}:{};for(const[k,v]of Object.entries(b))o[k]=(typeof v==='object'&&v!==null&&!Array.isArray(v)&&k!=='params')?mergeDeep(o[k],v):(k==='params'?{...(o[k]||{}),...v}:v);return o;}

// ------------------------------------------------------------------ views
export function view(name='front',side='right'){const yaw=deg(current.bodyYaw||0);let target=V([0,.83,0]),offset=V([0,.12,4]),span=1.9;
 if(name==='side')offset.set(4,.12,0);if(name==='back')offset.set(0,.12,-4);if(name==='angle')offset.set(3,.35,4);if(name==='sideR')offset.set(-4,.12,0);if(name==='high')offset.set(.6,2.4,3.2);/* 위에서 내려다보는 구도(셀카·피규어 사진) */
 if(name==='upper'){target=pos('head').add(V([0,-.12,0]));span=.95;offset.set(0,.04,3);}if(name==='face'){target=pos('head').add(V([0,.07,.02]));span=.45;offset.set(0,.02,3);}
 if(name.startsWith('hand')){target=pos(side+'Hand');span=.36;const w=inspection.wrists?.[side];const f=V(w?.fingerDirection||[0,1,0]),n=V(w?.palmNormal||[0,0,1]);target.addScaledVector(f,.045);offset=n.clone().multiplyScalar(name==='handBack'?-1:1).addScaledVector(f,.75);if(name==='handAngle')offset.add(n.clone().cross(f).multiplyScalar(.6));offset.setLength(2);}
 /* 보기 카메라는 월드 고정: 전신 회전(bodyYaw)은 화면에서 몸이 돌아간 것으로 보인다 */
 if(['front','side','back','angle','sideR','high'].includes(name)){const b=new T.Box3().setFromObject(vrm.scene);target.y=(b.min.y+b.max.y)/2;span=Math.max(1.9,(b.max.y-b.min.y)+.25);}
 camera.left=-span/2;camera.right=span/2;camera.top=span/2;camera.bottom=-span/2;camera.position.copy(target).add(offset);camera.updateProjectionMatrix();controls.target.copy(target);controls.update();renderer.render(scene,camera);}
export {sides,sg,clone};
