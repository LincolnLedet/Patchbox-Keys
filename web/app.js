'use strict';
const $ = s => document.querySelector(s);
const escHtml = s => String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');

let state = {}, catalog = [], filtered = [], editNote = null;
let overlayOpen = false, interacting = false, busyT = null;
let pt = {loaded:'', params:[]};   // live Pianoteq tone state (loaded preset)
let toneOpen = false;
try{ toneOpen = localStorage.getItem('tone-open')==='true'; }catch{}

const AKAI  = ['104','105','106','107'];
const CASIO = ['100','101','102','103'];

// Hammond organ (setBfree) — mirror of padmap's ORGAN_DEFAULT
const ORGAN_DEFAULT = {drawbars:[8,8,8,8,0,0,0,0,0],leslie:'slow',perc:'off',
  perc_vol:'soft',perc_decay:'fast',vibrato:'off',overdrive:'off',reverb:0};
// footage label + Hammond drawbar colour (brown / white / black)
const DRAWBARS = [['16′','br'],['5⅓′','br'],['8′','wh'],['4′','wh'],
  ['2⅔′','bl'],['2′','wh'],['1⅗′','bl'],['1⅓′','bl'],['1′','wh']];
const ORGAN_REGS = [['888800000','Jazz'],['888000000','Mellow'],['800000008','Blues'],
  ['688600000','Gospel'],['868868888','Full'],['080000000','Flute']];

// ── data ──────────────────────────────────────────────────────────────────
async function refresh(){
  try{
    state = await fetch('/api/state').then(r=>r.json());
    $('#status').textContent = ''; $('#status').classList.remove('err');
    render();
  }catch{
    $('#status').textContent = 'offline'; $('#status').classList.add('err');
  }
}
async function ensureCatalog(){
  if(!catalog.length) catalog = await fetch('/api/catalog').then(r=>r.json());
}
async function refreshPt(){
  try{ pt = await fetch('/api/pianoteq_params').then(r=>r.json()); }catch{ pt={loaded:'',params:[]}; }
}

// the level/reverb trims live against the SOUND, so they follow it between pads
function presetKey(p){ return (p.type||'')+':'+(p.preset||p.name||''); }
function padGain(p){ const v=(state.preset_gains||{})[presetKey(p)]; return v===undefined?100:v; }
function padReverb(p){ const v=(state.preset_reverb||{})[presetKey(p)]; return v===undefined?null:v; }

function subLabel(p){
  if(p.type==='setbfree') return 'Organ';
  if(p.type==='zyn')      return p.name||'Synth';
  if(p.type==='fluid')    return 'Sampled';
  if(p.type==='bristol')  return 'ARP Odyssey';
  return p.preset||p.name||'Piano';
}
function engineLabel(p){
  return ({pianoteq:'Pianoteq',setbfree:'Organ',zyn:'ZynAddSubFX',
           fluid:'FluidR3',bristol:'ARP Odyssey'})[p.type]||p.type;
}

// ── render ────────────────────────────────────────────────────────────────
function render(){
  renderGrid('akai-grid',  AKAI,  state.akai_pad);
  renderGrid('casio-grid', CASIO, state.casio_pad);
  renderCtl('akai',  state.akai_pad);
  renderCtl('casio', state.casio_pad);
}

function renderGrid(id, notes, activeNote){
  $('#'+id).innerHTML = notes.map(n=>{
    const p = (state.pads||{})[n] || {};
    if(!p.type){
      return `<div class="pad empty" onclick="openEdit('${n}')">
        <div class="plus">+</div><div class="psub">Add sound</div></div>`;
    }
    const active = activeNote===n;
    return `<div class="pad${active?' active':''}" onclick="tap('${n}')">
      <span class="edit" onclick="event.stopPropagation();openEdit('${n}')">&#9998;</span>
      <div class="pname">${escHtml(p.name||('Pad '+n))}</div>
      <div class="psub">${escHtml(subLabel(p))}</div>
      <div class="pbadge">${padGain(p)}%</div>
    </div>`;
  }).join('');
}

function renderCtl(kb, note){
  const el = $('#'+kb+'-ctl');
  const p = (state.pads||{})[note];
  if(!p || !p.type){
    el.innerHTML = '<div class="ctlcard blank">Tap a pad above to activate a sound</div>';
    return;
  }
  const g = padGain(p);
  let h = `<div class="ctlcard">
    <div class="ctltitle">Now playing <b>${escHtml(p.name||'—')}</b>
      <span class="ctltype">${escHtml(engineLabel(p))}</span></div>
    <div class="srow">
      <div class="slabel"><span>Volume</span><span class="sval">${g}%</span></div>
      <input type="range" min="0" max="200" step="1" value="${g}"
        oninput="slBusy();lbl(this)" onchange="setGain('${note}',this.value)">
    </div>`;
  if(p.type==='pianoteq'){
    const rv = padReverb(p), auto = rv===null, val = auto?55:rv;
    h += `<div class="srow reverb">
      <div class="slabel"><span>Reverb</span>
        <span class="sval">${auto?'Auto':val+'%'}</span></div>
      <input type="range" min="0" max="100" step="1" value="${val}"
        class="${auto?'isauto':''}"
        oninput="slBusy();lbl(this)" onchange="setReverb('${note}',this.value)">
      <div class="revtools">
        <button class="tbtn${auto?' on':''}" onclick="setReverb('${note}',null)">Auto (preset)</button>
        <button class="tbtn${(!auto&&val===0)?' on':''}" onclick="setReverb('${note}',0)">Dry / Off</button>
      </div>
      <div class="shint">0 = dry · 55% ≈ factory · higher = wetter</div>
    </div>`;
    h += renderTone(p, note);
  } else if(p.type==='setbfree'){
    h += renderOrgan(note, p);
  }
  el.innerHTML = h + '</div>';
}

// ── Hammond organ panel ─────────────────────────────────────────────────────
function organSettings(p){ return {...ORGAN_DEFAULT, ...((state.preset_organ||{})[presetKey(p)]||{})}; }
function renderOrgan(note, p){
  const s = organSettings(p);
  const bars = DRAWBARS.map((L,i)=>{
    const d = s.drawbars[i] ?? 0;
    return `<div class="db ${L[1]}">
      <div class="dbval">${d}</div>
      <input type="range" min="0" max="8" step="1" value="${d}" orient="vertical"
        oninput="slBusy();this.closest('.db').querySelector('.dbval').textContent=this.value"
        onchange="setDrawbars('${note}')">
      <div class="dblab">${L[0]}</div>
    </div>`;
  }).join('');
  const seg=(field,opts)=>`<div class="segs">`+opts.map(o=>
    `<button class="seg${s[field]===o[0]?' on':''}" onclick="setOrgan('${note}','${field}','${o[0]}')">${o[1]}</button>`
    ).join('')+`</div>`;
  const chips=ORGAN_REGS.map(([r,nm])=>`<button class="ochip" onclick="setDrawbarStr('${note}','${r}')">${nm}</button>`).join('');
  return `<div class="organ">
    <div class="ohdr">Drawbars <span class="ohint">pull down = louder</span></div>
    <div class="chips">${chips}</div>
    <div class="drawbars">${bars}</div>
    <div class="orow"><span>Leslie</span>${seg('leslie',[['stop','Stop'],['slow','Slow'],['fast','Fast']])}</div>
    <div class="orow"><span>Percussion</span>${seg('perc',[['off','Off'],['on','On']])}</div>
    <div class="orow sub"><span>volume</span>${seg('perc_vol',[['soft','Soft'],['normal','Norm']])}</div>
    <div class="orow sub"><span>decay</span>${seg('perc_decay',[['fast','Fast'],['slow','Slow']])}</div>
    <div class="orow"><span>Vibrato</span>${seg('vibrato',[['off','Off'],['v1','V1'],['v2','V2'],['v3','V3'],['c1','C1'],['c2','C2'],['c3','C3']])}</div>
    <div class="orow"><span>Overdrive</span>${seg('overdrive',[['off','Off'],['on','On']])}</div>
  </div>`;
}
function setDrawbars(note){
  const vals=[...document.querySelectorAll('#'+(+note>=104?'akai':'casio')+'-ctl .db input')].map(i=>+i.value);
  setOrgan(note,'drawbars',vals);
}
function setDrawbarStr(note,str){ setOrgan(note,'drawbars',str.split('').map(c=>+c)); }
async function setOrgan(note,field,value){
  await fetch('/api/organ',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({pad:note,field,value})});
  interacting=false; refresh();
}

// Tone panel — only for the Pianoteq preset that's actually LOADED (one shared
// engine), driven by live /api/pianoteq_params. Each param: normalized 0-100
// slider; absent override = Auto (sits at the authored value).
function renderTone(p, note){
  if((p.preset||'') !== pt.loaded)
    return `<div class="shint tonehint">Tap this pad to load it, then shape its tone.</div>`;
  if(!pt.params.length) return '';
  const ov = (state.preset_params||{})[presetKey(p)] || {};
  const rows = pt.params.map(pr=>{
    const has = ov[pr.id]!==undefined;
    const val = has ? ov[pr.id] : Math.round(pr.norm*100);
    const disp = has ? val+'%' : (pr.text + (pr.unit?(' '+pr.unit):''));
    return `<div class="srow tone">
      <div class="slabel"><span>${escHtml(pr.label)}</span>
        <span class="sval">${escHtml(disp)}${has?` · <a class="autolink" onclick="setParam('${note}','${pr.id}',null)">auto</a>`:''}</span></div>
      <input type="range" min="0" max="100" step="1" value="${val}" class="${has?'':'isauto'}"
        oninput="slBusy();lbl(this)" onchange="setParam('${note}','${pr.id}',this.value)">
    </div>`;
  }).join('');
  return `<div class="tonewrap">
    <div class="tonehdr" onclick="toggleTone()">Tone <span id="tonearrow">${toneOpen?'▴':'▾'}</span></div>
    <div class="tonebody${toneOpen?' open':''}">${rows}</div>
  </div>`;
}

// live-update the value label as a slider moves (no network)
function lbl(inp){ inp.closest('.srow').querySelector('.sval').textContent = inp.value+'%'; }
function slBusy(){ interacting=true; clearTimeout(busyT); busyT=setTimeout(()=>interacting=false,1500); }

// ── actions ───────────────────────────────────────────────────────────────
async function tap(n){
  await fetch('/api/activate',{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify({pad:n})});
  await refreshPt();   // loaded preset just changed
  refresh();
}
async function setParam(n,id,val){
  await fetch('/api/pianoteq_param',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({pad:n,id,value:val===null?null:+val})});
  interacting=false;
  await refreshPt();   // reflect the new authored/override value + text
  refresh();
}
function toggleTone(){
  toneOpen=!toneOpen;
  try{localStorage.setItem('tone-open',toneOpen);}catch{}
  const b=$('.tonebody'), a=$('#tonearrow');
  if(b) b.classList.toggle('open',toneOpen);
  if(a) a.textContent=toneOpen?'▴':'▾';
}
async function setGain(n,val){
  await fetch('/api/gain',{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify({pad:n,gain:+val})});
  interacting=false; refresh();
}
async function setReverb(n,val){
  await fetch('/api/reverb',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({pad:n,reverb:val===null?null:+val})});
  interacting=false; refresh();
}

// ── assign overlay ──────────────────────────────────────────────────────────
async function openEdit(n){
  editNote = n;
  const num = parseInt(n);
  const kb = num>=104 ? 'Akai' : 'Casio';
  $('#stitle').textContent = `Assign — ${kb} pad ${num>=104?num-103:num-99}`;
  $('#search').value = '';
  await ensureCatalog();
  filter();
  $('#overlay').classList.add('open'); overlayOpen = true;
}
function closeSheet(){ $('#overlay').classList.remove('open'); overlayOpen=false; editNote=null; }

function clsFor(p){
  return 'pitem' + ({setbfree:' organ',zyn:' zyn',fluid:' fluid',bristol:' bristol'}[p.itype]||'');
}
function filter(){
  const q = $('#search').value.toLowerCase();
  filtered = catalog
    .filter(p=>(p.name+' '+(p.bank||'')).toLowerCase().includes(q))
    .slice(0,200);
  $('#plist').innerHTML = filtered.map((p,i)=>
    `<div class="${clsFor(p)}" data-i="${i}">
       <span>${escHtml(p.name)}</span><span class="bank">${escHtml(p.bank||'')}</span>
     </div>`).join('');
}
async function assign(p){
  // preset value stored per engine: pianoteq→name, zyn→file path, fluid/bristol→number
  const preset = p.itype==='pianoteq' ? p.name
               : p.itype==='zyn'      ? (p.path||'')
               : (p.preset||'');
  await fetch('/api/assign',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({pad:editNote,type:p.itype,preset,name:p.name})});
  catalog=[]; closeSheet(); refresh();
}
async function clearPad(){
  await fetch('/api/assign',{method:'POST',
    headers:{'Content-Type':'application/json'},
    body:JSON.stringify({pad:editNote,type:null,preset:'',name:''})});
  closeSheet(); refresh();
}

// ── Steinway variant chips ──────────────────────────────────────────────────
let swOpen = false;
try{ swOpen = localStorage.getItem('sw-open')==='true'; }catch{}
function applySW(){ $('#swbody').classList.toggle('open',swOpen); $('#swarrow').textContent = swOpen?'▴':'▾'; }
function toggleSW(){ swOpen=!swOpen; try{localStorage.setItem('sw-open',swOpen);}catch{} applySW(); }
async function renderSW(){
  await ensureCatalog();
  const akaiPad = (state.pads||{})[state.akai_pad||''];
  const activePreset = (akaiPad&&akaiPad.preset)||'';
  const chips = (id,prefix)=>{
    $('#'+id).innerHTML = catalog
      .filter(p=>p.itype==='pianoteq'&&p.name.startsWith(prefix))
      .map(p=>{
        const label = p.name.slice(prefix.length).trim()||p.name;
        return `<div class="chip${p.name===activePreset?' active':''}"
          onclick="loadVariant('${p.name.replace(/'/g,"\\'")}')">${escHtml(label)}</div>`;
      }).join('');
  };
  chips('ny-chips','NY Steinway D ');
  chips('hb-chips','HB Steinway D ');
  applySW();
}
async function loadVariant(preset){
  await fetch('/api/variant',{method:'POST',
    headers:{'Content-Type':'application/json'},body:JSON.stringify({preset})});
  await refreshPt(); await refresh(); renderSW();
}

// ── wiring ──────────────────────────────────────────────────────────────────
$('#swhead').addEventListener('click',toggleSW);
$('#search').addEventListener('input',filter);
$('#clearbtn').addEventListener('click',clearPad);
$('#cancelbtn').addEventListener('click',closeSheet);
$('#plist').addEventListener('click',e=>{
  const d=e.target.closest('.pitem'); if(!d) return;
  assign(filtered[+d.dataset.i]);
});
$('#overlay').addEventListener('click',e=>{ if(e.target===$('#overlay')) closeSheet(); });

// don't let the 6s poll rebuild the DOM mid-drag or while assigning
refreshPt().then(()=>refresh()).then(renderSW);
setInterval(()=>{ if(interacting||overlayOpen) return; refresh().then(renderSW); }, 6000);
