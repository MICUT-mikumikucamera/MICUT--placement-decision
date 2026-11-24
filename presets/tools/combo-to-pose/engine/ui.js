// v0.6.0 editor UI on top of engine.js. Controls are generated from library.json.
import {LIB,apply,getCombo,getNotices,defaultCombo,snapshot,restore,view,inspection as _i,setCameraForRig,fromV05,sides,clone,camera,controls,renderer,scene,MODEL} from './engine.js';
import * as E from './engine.js';
const $=s=>document.querySelector(s),el=(t,a={},...k)=>{const e=document.createElement(t);for(const[x,y]of Object.entries(a)){if(x==='class')e.className=y;else if(x.startsWith('on'))e[x]=y;else e.setAttribute(x,y);}for(const c of k)e.append(c);return e;};
const SIDE={left:'왼',right:'오른'};
let mvIndex={items:[]},mvCurrent=null,library=[],pending=null,lastResult=null,currentView='front';
try{mvIndex=await fetch('./mv/index.json').then(r=>r.json());}catch{}

function run(input,opts){lastResult=apply(input,opts);refresh();return lastResult;}
let rafInput=null,fullTimer=null;function runSoon(input){rafInput=rafInput?deepMerge(rafInput,input):input;if(pending)return;pending=requestAnimationFrame(()=>{const i=rafInput;rafInput=null;pending=null;run(i,{quickSleeve:true});view(currentView);clearTimeout(fullTimer);fullTimer=setTimeout(()=>{run({});view(currentView);},350);/* 드래그 중엔 이전 팔토시 값 재사용, 멈추면 전체 탐색 */});}
function deepMerge(a,b){if(typeof b!=='object'||!b||Array.isArray(b))return b;const o={...a};for(const[k,v]of Object.entries(b))o[k]=deepMerge(a?.[k],v);return o;}
const fmt=(v,c)=>c.unit==='m'?(v*100).toFixed(1)+'cm':c.unit==='deg'?(+v).toFixed(0)+'°':c.unit==='side'?(v>0?(c.dirs?.[0]||'+'):v<0?(c.dirs?.[1]||'-'):(c.dirs?.[2]||'0')):(+v).toFixed(2);

// ------------------------------------------------------------------ control row
function controlRow(c,getReq,getApplied,set){const row=el('div',{class:'ctrl'});const val=el('span',{class:'val'});const head=el('div',{class:'ch'},el('span',{},c.label+(c.note?' ⓘ':'')),val);if(c.note)head.title=c.note;row.append(head);
 if(c.kind==='choice'){const g=el('div',{class:'btns'});const opts=c.unit==='bool'?[[0,'끔'],[1,'켬']]:(c.dirs||[]).map((d,i)=>[c.dirs.length===3?[1,-1,0][i]:(i===0?1:-1),d]);for(const[v,t]of opts)g.append(el('button',{onclick:()=>set(v),'data-v':v},t));row.append(g);row._sync=()=>{const r=getReq();for(const b of g.children)b.classList.toggle('on',+b.dataset.v===+r);val.textContent=fmt(r,c);};return row;}
 const g=el('div',{class:'btns'});let dirBtns=[];if(c.signed&&c.dirs){for(const[i,d]of c.dirs.entries()){const b=el('button',{class:'dir',onclick:()=>{const r=getReq();const mag=Math.abs(r)||c.levels.weak;set((i===0?1:-1)*mag);}},d);dirBtns.push(b);g.append(b);}}
 const lv=[['기본',null],['약','weak'],['중','mid'],['강','strong']];for(const[t,k]of lv)g.append(el('button',{class:'lv',onclick:()=>{if(!k)return set(c.default);const r=getReq();const sign=c.signed?(r<0?-1:1):1;set(sign*c.levels[k]);}},t));
 const range=el('input',{type:'range',min:c.min,max:c.max,step:(c.max-c.min)/200});range.oninput=()=>set(+range.value);row.append(g,range);
 row._sync=()=>{const r=getReq(),a=getApplied();range.value=r;val.textContent=fmt(r,c)+(a!==undefined&&Math.abs(a-r)>1e-9?` → 적용 ${fmt(a,c)}`:'');val.classList.toggle('lim',a!==undefined&&Math.abs(a-r)>1e-9);dirBtns.forEach((b,i)=>b.classList.toggle('on',i===0?r>0:r<0));
  for(const b of g.querySelectorAll('.lv')){const k={약:'weak',중:'mid',강:'strong'}[b.textContent];b.classList.toggle('on',k?Math.abs(Math.abs(r)-c.levels[k])<1e-9&&r!==c.default:Math.abs(r-c.default)<1e-9);}};
 return row;}

// ------------------------------------------------------------------ part block: select + controls
const syncers=[];
function partBlock(container,title,group,side,items,getId,setId,controlsFor,reqParams,appliedKey,resetFn){const box=el('div',{class:'part'});const sel=el('select');for(const[id,d]of Object.entries(items))sel.add(new Option(`${id} ${d.name}`,id));sel.onchange=()=>setId(sel.value);
 const rs=el('button',{class:'reset',title:'이 항목 초기화',onclick:resetFn},'↺');box.append(el('div',{class:'ph'},el('b',{},title),sel,rs));const ctl=el('div',{class:'ctls'});box.append(ctl);let builtFor=null,rows=[];
 const sync=()=>{const id=getId();sel.value=id;for(const o of sel.options){o.disabled=!!(group==='legs'&&!LIB.legs[o.value].bases.includes(getCombo().base.id));}
  if(builtFor!==id){ctl.replaceChildren();rows=[];for(const c of controlsFor(id)){const r=controlRow(c,()=>{const p=reqParams()[c.key];return p===undefined?c.default:p;},()=>_ins().applied?.[appliedKey]?.[c.key],v=>setParam(group,side,c.key,v));rows.push(r);ctl.append(r);}builtFor=id;}
  rows.forEach(r=>r._sync());};
 syncers.push(sync);container.append(box);}
const _ins=()=>E.inspection;
function setParam(group,side,key,v){const c=getCombo();if(group==='base')return runSoon({base:{params:{[key]:v}}});if(group==='coop')return runSoon({coop:{params:{[key]:v}}});runSoon({[group]:{[side]:{params:{[key]:v}}}});}

function section(title,open=true){const d=el('details',{class:'sec'});if(open)d.open=true;d.append(el('summary',{},title));$('#parts').append(d);return d;}

// base
const sBase=section('기본 자세 · 환경');
partBlock(sBase,'기본 자세','base',null,LIB.bases,()=>getCombo().base.id,id=>run({base:{id,params:{}}}),id=>LIB.bases[id].controls,()=>getCombo().base.params,'base',()=>run({base:{id:getCombo().base.id,params:{}}}));
{const r=el('div',{class:'row'});const wall=el('input',{type:'checkbox'});wall.onchange=()=>run({wall:wall.checked});const sk=el('input',{type:'checkbox'});sk.onchange=()=>run({skirt:sk.checked});const sv=el('input',{type:'checkbox'});sv.onchange=()=>run({sleeveFix:sv.checked});r.append(el('label',{},wall,' 벽 기대기(벽 접촉 조건)'),el('label',{},sk,' 치마 보정'),el('label',{},sv,' 팔토시 보정'));sBase.append(r);
 const yaw={key:'bodyYaw',label:'전신 방향(전체 회전)',unit:'deg',min:-180,max:180,default:0,levels:{weak:15,mid:45,strong:90},signed:true,dirs:['왼쪽','오른쪽'],kind:'rotation'};const yr=controlRow(yaw,()=>getCombo().bodyYaw,()=>undefined,v=>runSoon({bodyYaw:v}));sBase.append(yr);syncers.push(()=>{wall.checked=!!getCombo().wall;sk.checked=getCombo().skirt!==false;sv.checked=getCombo().sleeveFix!==false;yr._sync();});}
// torso
const sTorso=section('골반 · 몸통 (T01~T09)',false);
for(const[k,t]of Object.entries(LIB.torso)){const r=controlRow({...t.control,label:`${k} ${t.name}`,note:(t.control.note||'')+' · '+t.corrects},()=>getCombo().torso[k]||0,()=>_ins().applied?.['torso_'+k]?.value,v=>runSoon({torso:{[k]:v}}));sTorso.append(r);syncers.push(r._sync);}
sTorso.append(el('button',{onclick:()=>run({torso:Object.fromEntries(Object.keys(LIB.torso).map(k=>[k,0]))})},'골반·몸통 초기화'));
// legs / arms / wrists / fingers
for(const[group,title,items,ctrls]of[['legs','다리 (L01~L11)',LIB.legs,id=>LIB.legs[id].controls],['arms','팔 (A01~A17)',LIB.arms,id=>LIB.arms[id].controls],['wrists','손목 (W01~W07)',LIB.wrists,id=>LIB.wrists[id].controls],['fingers','손가락 (H01~H16)',LIB.fingers,id=>LIB.fingers[id].controls]]){
 const s=section(title,group!=='legs');const cols=el('div',{class:'cols'});s.append(cols);
 for(const side of sides){const col=el('div');cols.append(col);partBlock(col,SIDE[side]+(group==='legs'?'다리':group==='arms'?'팔':group==='wrists'?'손목':'손가락'),group,side,items,()=>getCombo()[group][side].id,id=>run({[group]:{[side]:{id,params:{}}}}),ctrls,()=>getCombo()[group][side].params,{legs:'leg_',arms:'arm_',wrists:'wrist_',fingers:'finger_'}[group]+side,()=>run({[group]:{[side]:{id:getCombo()[group][side].id,params:{}}}}));}
 if(group!=='legs')s.append(el('button',{onclick:()=>{const c=getCombo();const o=clone(c[group].left);run({[group]:{right:o}});}},'왼쪽 값을 오른쪽에 좌우 반전 적용'));}
// head / gaze / expression
const sHead=section('머리 · 시선 · 표정 (N01~N03)');
for(const[k,h]of Object.entries(LIB.head)){const r=controlRow({...h.control,label:`${k} ${h.name}`},()=>getCombo().head[k]||0,()=>_ins().applied?.['head_'+k]?.value,v=>runSoon({head:{[k]:v}}));sHead.append(r);syncers.push(r._sync);}
{const gz=el('select');for(const[k,v]of Object.entries(LIB.gazeTargets))gz.add(new Option(v,k));gz.onchange=()=>run({gaze:{target:gz.value}});const ex=el('select');for(const[k,v]of Object.entries(LIB.expressions))ex.add(new Option(`${k} ${v.name}`,k));ex.onchange=()=>run({expression:{id:ex.value}});
 const pt=el('div',{class:'row'});const ins=[0,1,2].map(i=>{const x=el('input',{type:'number',step:'.1',title:'지정 사물 '+'XYZ'[i]});x.onchange=()=>{const p=getCombo().gaze.point.slice();p[i]=+x.value;run({gaze:{target:'point',point:p}});};pt.append(x);return x;});
 sHead.append(el('label',{class:'row'},'시선 대상 ',gz),el('button',{onclick:()=>run({camera:{position:camera.position.toArray().map(v=>+v.toFixed(3))}}),title:'카메라 시선·손바닥 카메라 향하기의 기준 위치'},'현재 보기 위치를 촬영 카메라로'),pt,el('label',{class:'row'},'표정 ',ex));syncers.push(()=>{const c=getCombo();gz.value=c.gaze.target;ex.value=c.expression.id;ins.forEach((x,i)=>x.value=c.gaze.point[i]);});}
// coop
const sCoop=section('협동·접촉 세트 (C01~C11)');
{const cs=el('select');cs.add(new Option('없음 · 개별 선택',''));for(const[k,v]of Object.entries(LIB.coop))cs.add(new Option(`${k} ${v.name}`,k));cs.onchange=()=>run({coop:{id:cs.value||null,params:{}}});const hint=el('small',{class:'hint'});const ctl=el('div');sCoop.append(cs,hint,ctl);let built=null,rows=[];
 syncers.push(()=>{const c=getCombo();cs.value=c.coop?.id||'';const d=c.coop?.id?LIB.coop[c.coop.id]:null;hint.textContent=d?`유지 조건: ${d.keep}. 세트가 소유한 팔·손목·손가락 ID를 바꾸면 세트가 해제되고, 대칭 세트에서 팔 조절값을 바꾸면 반대쪽도 함께 움직입니다.`:'개별 선택 중';
  if(built!==(d?.id||null)){ctl.replaceChildren();rows=[];if(d)for(const k of d.controls){const r=controlRow(k,()=>{const p=getCombo().coop.params[k.key];return p===undefined?k.default:p;},()=>_ins().applied?.coop?.[k.key],v=>setParam('coop',null,k.key,v));rows.push(r);ctl.append(r);}built=d?.id||null;}rows.forEach(r=>r._sync());});}

// ------------------------------------------------------------------ top bar: library, save/load, views, reference
function download(name,obj){const a=el('a');a.href=URL.createObjectURL(new Blob([JSON.stringify(obj,null,2)],{type:'application/json'}));a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);}
async function serverSave(name,obj){try{const r=await fetch('./api/save?name='+encodeURIComponent(name),{method:'POST',body:JSON.stringify(obj,null,2)});return r.ok?(await r.json()).path:null;}catch{return null;}}
const comboFile=()=>{const s=snapshot();return{...s.combo,_snapshot:{rawArm:s.rawArm,pose:s.pose,rootPosition:s.rootPosition,rootYaw:s.rootYaw,expressions:s.expressions,rawHairRotations:s.rawHairRotations,rawSkirtRotations:s.rawSkirtRotations},_inspection:{status:s.inspection.status,notices:s.notices}};};
{const bar=$('#bar');const mv=el('select',{id:'mvSel'});mv.add(new Option('— 자세 불러오기 · MV / 컬렉션 —',''));for(const it of mvIndex.items)mv.add(new Option(`${it.id} ${it.name}`,it.file));mv.onchange=async()=>{if(!mv.value)return;const c=await fetch('./mv/'+mv.value).then(r=>r.json());loadCombo(c);};
 const lib=el('select',{id:'libSel'});const refreshLib=()=>{lib.replaceChildren(new Option('— 작업 목록(이번 세션) —',''));library.forEach((c,i)=>lib.add(new Option(c.meta?.name||('조합 '+(i+1)),i)));};lib.onchange=()=>{if(lib.value!=='')loadCombo(library[+lib.value]);};
 const name=el('input',{id:'comboName',placeholder:'조합 이름'});
 bar.append(mv,lib,name,
  el('button',{onclick:()=>{const c=comboFile();c.meta={...c.meta,name:name.value||c.meta?.name||'조합'};library.push(c);refreshLib();msg(`작업 목록에 저장: ${c.meta.name}`);}},'목록에 저장'),
  el('button',{onclick:()=>{const c=comboFile();c.meta={...c.meta,name:(c.meta?.name||'조합')+' 복제'};library.push(c);refreshLib();loadCombo(c);msg('복제했습니다: '+c.meta.name);}},'복제'),
  el('button',{onclick:async()=>{const c=comboFile();const n=(name.value||c.meta?.name||'combo').replace(/[^\w가-힣.-]+/g,'_');c.meta={...c.meta,name:name.value||c.meta?.name||n};const p=await serverSave(n,c);if(p)msg('파일 저장: '+p);else{download(n+'.json',c);msg('서버 저장 불가 → 다운로드로 저장했습니다.');}}},'파일 저장'),
  el('label',{class:'file'},'불러오기',Object.assign(el('input',{type:'file',accept:'.json'}),{onchange:async e=>{const c=JSON.parse(await e.target.files[0].text());loadCombo(c);}})),
  el('button',{onclick:()=>{mvCurrent=null;run(defaultCombo(),{replace:true});}},'전체 초기화'));
 const vw=$('#views');for(const[k,t]of[['front','정면'],['side','측면(왼쪽)'],['sideR','측면(오른쪽)'],['back','후면'],['angle','사선'],['high','위에서'],['upper','상체'],['face','얼굴']])vw.append(el('button',{onclick:()=>{currentView=k;view(k);}},t));
 for(const s of sides)for(const[k,t]of[['handPalm','손바닥'],['handBack','손등'],['handAngle','사선']])vw.append(el('button',{onclick:()=>{currentView=k;view(k,s);}},SIDE[s]+'손 '+t));
 $('#refToggle').onchange=e=>document.body.classList.toggle('compare',e.target.checked);}
function loadCombo(c){if(c.schema?.startsWith('micut-pose-combo')||c.base||c.arms||c.coop||c.meta?.id){/* 부분 조합(기본값 생략)도 기본값 위에 합쳐서 불러옴 */mvCurrent=c;const r=run(c,{replace:true});view(c.camera?.view||'front');currentView=c.camera?.view||'front';refreshRef(c);msg(`불러옴: ${c.meta?.id||''} ${c.meta?.name||''}`);if(c._snapshot){const s=snapshot();const d=maxPoseDiff(s.pose,c._snapshot.pose);msg(`불러옴: ${c.meta?.name||c.id||''} · 저장 자세와 최대 회전 차이 ${d.toExponential(2)}`);}return r;}
 if(c.selection){msg('v0.5 스냅샷을 v0.6 파츠로 의미 변환했습니다(동일 재현 아님).');return run(fromV05(c.selection),{replace:true});}msg('알 수 없는 형식');}
function maxPoseDiff(a,b){let m=0;for(const k of Object.keys(a))if(b?.[k]?.rotation)m=Math.max(m,...a[k].rotation.map((v,i)=>Math.abs(Math.abs(v)-Math.abs(b[k].rotation[i]))));return m;}
function refreshRef(c){const box=$('#ref');box.replaceChildren();const ref=c?.reference;if(!ref){box.append(el('small',{},'참고 이미지 없음 (MV 조합을 불러오면 표시)'));return;}box.append(el('b',{},ref.title||''),el('small',{},`Figma ${ref.figmaNode||''} · ${ref.memo||''}`));for(const f of ref.images||[])box.append(el('img',{src:'./references/'+f,title:f}));if(ref.imageVsMemo)box.append(el('p',{class:'diff'},'이미지·메모 차이: '+ref.imageVsMemo));if(c.meta)box.append(el('p',{class:'st'},`상태: ${c.meta.status||''} · ${c.meta.notes||''}`),el('p',{class:'st'},`남은 문제: ${c.meta.remaining||'-'}`));if(c.camera?.framing)box.append(el('p',{class:'st'},`카메라 연출(관절과 별도): ${c.camera.framing} ${c.camera.note||''}`));}
function msg(t){$('#msg').textContent=t;}
function refresh(){for(const s of syncers)s();const ins=E.inspection;$('#state').textContent=(lastResult?.ok?'':'적용 실패 · ')+ (ins.status||'');$('#state').className=ins.status==='문제 있음'||!lastResult?.ok?'bad':ins.status==='수치 검사 통과'?'good':'warn';
 const nb=$('#notices');nb.replaceChildren();for(const n of (lastResult?.notices||[]))nb.append(el('p',{class:n.type},n.text));
 const c=getCombo();const summary={기본자세:`${c.base.id} ${JSON.stringify(ins.applied?.base||{})}`,골반몸통:Object.entries(c.torso).filter(([,v])=>v).map(([k,v])=>`${k}=${v}`).join(' ')||'기본',다리:sides.map(s=>`${SIDE[s]} ${c.legs[s].id}`).join(' / '),팔:sides.map(s=>`${SIDE[s]} ${c.arms[s].id}`).join(' / '),손목:sides.map(s=>`${SIDE[s]} ${c.wrists[s].id}`).join(' / '),손가락:sides.map(s=>`${SIDE[s]} ${c.fingers[s].id}`).join(' / '),머리:Object.entries(c.head).filter(([,v])=>v).map(([k,v])=>`${k}=${v}`).join(' ')||'기본',시선:`${c.gaze.target} (yaw ${ins.applied?.gaze?.yaw}°, pitch ${ins.applied?.gaze?.pitch}°)`,협동:c.coop?.id||'없음',표정:c.expression.id,전신방향:c.bodyYaw+'°'};
 $('#summary').replaceChildren(...Object.entries(summary).map(([k,v])=>el('div',{},el('b',{},k),' ',v)));}

window.workshop={apply:(i,o)=>run(i,o),view:(v,s)=>{currentView=v;view(v,s);},snapshot,restore,getCombo,defaultCombo,LIB,MODEL,loadCombo,comboFile,debug:E,inspection:()=>E.inspection};
run(defaultCombo(),{replace:true});view('front');window.ready=true;
renderer.setAnimationLoop(()=>{controls.update();renderer.render(scene,camera);});
