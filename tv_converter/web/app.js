'use strict';
const $=id=>document.getElementById(id);
const node=(tag,text)=>{const e=document.createElement(tag);if(text!==undefined)e.textContent=text;return e;};
let jobs=[],filter='all',selected=new Set(),detail=null,showLog=false,files=[],activeFile=null;
let browseTarget=null,browsePath=null,editing=null,selectionVersion=0,pendingSelection=Promise.resolve();
let languageChoices={audio:new Set(),subtitle:new Set()},options=null,loadingOptions=null;
const bitrates={ac3:[128000,192000,256000,384000,448000,640000],aac:[128000,192000,256000,320000,384000,512000,640000],eac3:[192000,256000,384000,448000,640000,768000,1024000],copy:[]};
async function api(path,data){
  const r=await fetch(path,{method:data===undefined?'GET':'POST',headers:data===undefined?{}:{'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)});
  let value;try{value=await r.json();}catch{throw Error('Server returned an invalid response.');}
  if(!r.ok){if(r.status===401&&path!='/api/login')connected(false);throw Error(value.error||'Request failed.');}return value;
}
function notify(message){$('notice').hidden=!message;$('notice').textContent=message;}
function connected(yes){$('app').hidden=!yes;$('login').hidden=yes;$('logout').hidden=!yes;}
function parentPath(path){const n=Math.max(path.lastIndexOf('/'),path.lastIndexOf('\\'));return path.slice(0,n===0||n===2&&path[1]===':'?n+1:n);}
function trackLabel(t){return t.label||[(options?.languages||{})[t.lang]||t.lang,(t.codec||'').toUpperCase(),t.layout||(t.channels?t.channels+' channels':''),t.title,...(t.flags||[]).filter(f=>['forced','hearing_impaired','comment'].includes(f)).map(f=>({forced:'Forced',hearing_impaired:'SDH',comment:'Commentary'})[f])].filter(Boolean).join(' · ');}
async function loadOptions(){if(!loadingOptions)loadingOptions=api('/api/options').then(v=>{options=v;Object.assign(bitrates,v.bitrates);audioOptions();}).catch(e=>{loadingOptions=null;throw e;});return loadingOptions;}
$('loginForm').onsubmit=async e=>{e.preventDefault();try{await api('/api/login',{password:$('password').value});$('password').value='';$('loginError').textContent='';connected(true);notify('');await refresh();}catch(e){$('loginError').textContent=e.message;}};
$('logout').onclick=async()=>{await api('/api/logout',{});connected(false);};
async function refresh(){try{
  const data=await api('/api/state');connected(true);await loadOptions();jobs=data.jobs;
  if(data.update_error)notify(data.update_error);
  $('version').textContent='Server · '+data.version;$('connection').textContent=data.paused?'Queue paused (current job continues)':'Connected';
  $('summary').textContent=`${jobs.length} jobs · ${jobs.filter(j=>j.state==='running').length} running · ${jobs.filter(j=>j.state==='queued').length} queued`;
  selected=new Set([...selected].filter(id=>jobs.some(j=>j.id===id)));renderJobs();if(detail)await renderDetail();
}catch(e){notify(e.message);}}
function renderJobs(){
  const filters=$('filters');filters.replaceChildren();
  for(const state of ['all','running','queued','complete','failed','cancelled','interrupted']){
    const b=node('button');b.append(node('span',state[0].toUpperCase()+state.slice(1)),node('span',jobs.filter(j=>state==='all'||j.state===state).length));
    b.classList.toggle('selected',state===filter);b.onclick=()=>{filter=state;renderJobs();};filters.append(b);
  }
  const body=$('jobs'),existing=new Map([...body.children].map(tr=>[tr.dataset.id,tr]));let index=0;
  for(const j of jobs.filter(j=>filter==='all'||j.state===filter)){
    let tr=existing.get(j.id);existing.delete(j.id);
    if(!tr){
      tr=node('tr');tr.dataset.id=j.id;
      const check=node('input');check.type='checkbox';check.setAttribute('aria-label','Select '+j.name);
      check.onclick=e=>{e.stopPropagation();check.checked?selected.add(j.id):selected.delete(j.id);};
      const first=node('td');first.append(check);const progress=node('td');const bar=node('progress');bar.max=1;progress.append(node('span'),bar,node('span'));
      tr.append(first,node('td'),progress,node('td'),node('td'));
      tr.onclick=()=>{detail=j.id;renderJobs();renderDetail();};
    }
    tr.classList.toggle('selected',detail===j.id);tr.children[0].firstChild.checked=selected.has(j.id);
    tr.children[1].textContent=j.name;const p=tr.children[2];p.children[0].textContent=(j.size/1024**3).toFixed(2)+' GB · ';p.children[1].value=j.progress;p.children[2].textContent=Math.round(j.progress*100)+'%';
    tr.children[3].textContent=j.state==='running'?j.message:j.state;tr.children[4].textContent=j.output;tr.children[4].title=j.output;
    if(body.children[index]!==tr)body.insertBefore(tr,body.children[index]||null);index++;
  }
  for(const tr of existing.values())tr.remove();$('empty').hidden=jobs.length>0;
}
async function renderDetail(){
  const j=jobs.find(j=>j.id===detail);if(!j){$('details').textContent='Select a job to see its details.';return;}
  const id=j.id,log=showLog;
  try{
    let text;
    if(log)text=(await api('/api/log?id='+encodeURIComponent(id))).text||'No execution log yet.';
    else{
      const p=await api('/api/job?id='+encodeURIComponent(id));
      const tracks=p.media.tracks.filter(t=>[...p.selection.audio,...p.selection.subtitles].includes(t.index)).map(t=>`${t.kind} #${t.index+1}: ${trackLabel(t)}${[p.selection.default_audio,p.selection.default_subtitle].includes(t.index)?' [default]':''}`);
      text=`${j.name}\n\nState: ${j.state}\n${j.message}\n\nInput: ${p.media.path}\nOutput: ${p.output}\nAudio: ${p.audio_options.codec.toUpperCase()}${p.audio_options.bitrate?' · '+p.audio_options.bitrate/1000+' kb/s':''} · ${p.audio_options.channels}\n\n${tracks.join('\n')}${p.warnings.length?'\n\n'+p.warnings.join('\n'):''}`;
    }
    if(detail===id&&showLog===log)$('details').textContent=text;
  }catch(e){if(detail===id)$('details').textContent=e.message;}
}
$('detailsTab').onclick=()=>{showLog=false;renderDetail();};$('logTab').onclick=()=>{showLog=true;renderDetail();};
$('copyDetails').onclick=async()=>{const text=$('details').textContent;try{await navigator.clipboard.writeText(text);}catch{const area=node('textarea');area.value=text;document.body.append(area);area.select();document.execCommand('copy');area.remove();}};
$('saveLog').onclick=async()=>{const j=jobs.find(j=>j.id===detail);if(!j){notify('Select a job first.');return;}try{const text=(await api('/api/log?id='+encodeURIComponent(j.id))).text;const url=URL.createObjectURL(new Blob([text],{type:'text/plain'}));const a=node('a');a.href=url;a.download=j.name.replace(/[\\/:*?"<>|]/g,'_')+'.log';document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);}catch(e){notify(e.message);}};
async function control(action){
  const ids=selected.size?[...selected]:(detail?[detail]:[]);
  if(action==='switch'&&jobs.some(j=>j.state==='running')&&!confirm('Switch now? The current conversion will restart from the beginning when its turn returns.'))return;
  notify('');try{await api('/api/control',{action,ids});await refresh();}catch(e){notify(e.message);}
}
for(const action of ['resume','pause','cancel','clear','retry','up','down','next','switch'])$(action).onclick=()=>control(action);
function openAdd(){
  editing=null;$('dialogTitle').textContent='Add conversions';$('enqueue').textContent='Add to queue';$('inputPath').disabled=false;$('browseInput').disabled=false;$('scan').disabled=false;
  $('advanced').checked=false;modeChanged();$('addError').textContent='';$('addDialog').showModal();
}
$('add').onclick=openAdd;
$('edit').onclick=async()=>{
  const ids=selected.size?[...selected]:(detail?[detail]:[]);
  if(ids.length!==1){notify('Select one queued job to edit.');return;}
  const j=jobs.find(j=>j.id===ids[0]);if(j?.state!=='queued'){notify('Only queued jobs can be edited. Pause the queue first.');return;}
  try{
    const p=await api('/api/job?id='+encodeURIComponent(j.id));openAdd();editing=j.id;
    files=[{...p.media,name:j.name,modified_ns:p.media.modified_ns,keep:true,...p.selection,custom:true}];activeFile=files[0];
    $('dialogTitle').textContent='Edit queued job';$('enqueue').textContent='Save job';$('inputPath').value=parentPath(p.media.path);$('inputPath').disabled=true;$('browseInput').disabled=true;$('scan').disabled=true;
    languageChoices={audio:new Set(p.media.tracks.filter(t=>p.selection.audio.includes(t.index)).map(t=>t.lang)),subtitle:new Set(p.media.tracks.filter(t=>p.selection.subtitles.includes(t.index)).map(t=>t.lang))};
    $('outputPath').value=parentPath(p.output);$('advanced').checked=true;$('codec').value=p.audio_options.codec;audioOptions();$('bitrate').value=p.audio_options.bitrate;$('channels').value=p.audio_options.channels;
    $('scanStatus').textContent='Changes apply to this queued job.';renderFiles();renderLanguages();modeChanged();
  }catch(e){notify(e.message);}
};
function selection(f){return {audio:f.audio,subtitles:f.subtitles,default_audio:f.default_audio,default_subtitle:f.default_subtitle};}
function syncSelections(reference=false){
  const generation=++selectionVersion,available=files.filter(f=>!f.error);
  if(!available.length)return Promise.resolve();
  const payload={files:available.map(f=>({path:f.path}))};
  if(reference)payload.reference=selection(available[0]);
  else{payload.audio_languages=[...languageChoices.audio];payload.subtitle_languages=[...languageChoices.subtitle];files.forEach(f=>f.custom=false);}
  const result=api('/api/selection',payload).then(data=>{
    if(generation!==selectionVersion)return;
    for(const value of data.files){const f=files.find(f=>f.path===value.path);if(!f||reference&&f.custom)continue;
      Object.assign(f,selection(value));f.selection_error=value.error||'';f.warnings=value.warnings||[];}
    renderFiles();renderTracks();
  }).catch(e=>{$('addError').textContent=e.message;});pendingSelection=result;return result;
}
$('scan').onclick=async()=>{
  $('scan').disabled=true;$('scanStatus').textContent='Scanning files on the server…';$('addError').textContent='';
  try{
    files=(await api('/api/scan',{path:$('inputPath').value})).files.map(f=>({...f,keep:!f.error,custom:false,audio:[],subtitles:[],default_audio:null,default_subtitle:null}));
    activeFile=files.find(f=>!f.error)||null;
    if(!$('outputPath').value)$('outputPath').value=$('inputPath').value.replace(/[\\/]$/,'')+'/converted';
    $('scanStatus').textContent=`${files.length} files · ${Math.round(files.reduce((n,f)=>n+(f.duration||0),0)/60)} minutes total`;
    const audio=[...new Set(files.flatMap(f=>(f.tracks||[]).filter(t=>t.kind==='audio').map(t=>t.lang)))];
    const subtitles=files.flatMap(f=>(f.tracks||[]).filter(t=>t.kind==='subtitle').map(t=>t.lang));
    languageChoices={audio:new Set(audio.includes('eng')?['eng']:audio.slice(0,1)),subtitle:new Set(subtitles.includes('eng')?['eng']:[])};
    renderFiles();renderLanguages();await syncSelections();modeChanged();
  }catch(e){$('scanStatus').textContent=e.message;}finally{$('scan').disabled=false;}
};
function renderFiles(){
  $('files').replaceChildren();
  for(const f of files){
    const row=node('div');row.className='file';row.classList.toggle('active',f===activeFile);
    const c=node('input');c.type='checkbox';c.checked=f.keep;c.disabled=!!f.error;c.setAttribute('aria-label','Keep '+f.name);c.onclick=e=>{e.stopPropagation();f.keep=c.checked;updateCount();};
    const label=node('span',f.name+ (f.error?' — '+f.error:f.selection_error?' — '+f.selection_error:''));
    row.append(c,label);row.onclick=()=>{activeFile=f;renderFiles();renderTracks();};$('files').append(row);
  }
  updateCount();
}
function updateCount(){$('fileCount').textContent=`${files.filter(f=>f.keep).length} of ${files.length} selected`;}
function changedTrack(f){
  f.selection_error='';
  if(f===files.find(f=>!f.error)){f.custom=false;syncSelections(true);}else f.custom=true;
  renderTracks();renderFiles();
}
function renderTracks(){
  const box=$('tracks');box.replaceChildren();if(!activeFile)return;
  const f=activeFile,reference=files.find(f=>!f.error);
  $('resetReference').disabled=f===reference||!f.custom;
  $('trackHint').textContent=f.selection_error||(f.custom?'Custom selection for this file.':f===reference?'First file: selections are matched across the batch by language, title and track role.':'Matched from the first file. Edits here apply only to this file.');
  for(const kind of ['audio','subtitle']){
    box.append(node('h3',kind==='audio'?'Audio tracks':'Subtitles'));
    const key=kind==='audio'?'audio':'subtitles',def=kind==='audio'?'default_audio':'default_subtitle';let count=0;
    for(const t of (f.tracks||[]).filter(t=>t.kind===kind)){
      const row=node('div');row.className='track';const label=node('label'),keep=node('input');keep.type='checkbox';keep.checked=f[key].includes(t.index);
      keep.onchange=()=>{f[key]=keep.checked?[...f[key],t.index]:f[key].filter(i=>i!==t.index);if(!keep.checked&&f[def]===t.index)f[def]=null;changedTrack(f);};
      label.append(keep,document.createTextNode(`${kind==='audio'?'Audio':'Subtitle'} ${++count}: ${trackLabel(t)}`));label.title=`Source stream #${t.index}`;
      const d=node('input');d.type='checkbox';d.title='Default track';d.setAttribute('aria-label',`Default ${kind} ${count}`);d.checked=f[def]===t.index;
      d.onchange=()=>{f[def]=d.checked?t.index:null;if(d.checked&&!f[key].includes(t.index))f[key].push(t.index);changedTrack(f);};row.append(label,node('span','Default'),d);box.append(row);
    }
  }
}
$('resetReference').onclick=()=>{if(activeFile){activeFile.custom=false;syncSelections(true);}};
function renderLanguages(){
  const box=$('languages');box.replaceChildren();
  for(const kind of ['audio','subtitle']){
    const section=node('div');section.append(node('strong',kind==='audio'?'Audio languages: ':'Subtitle languages: '));
    const langs=[...new Set(files.flatMap(f=>(f.tracks||[]).filter(t=>t.kind===kind).map(t=>t.lang)))];
    for(const lang of langs){const label=node('label'),c=node('input');c.type='checkbox';c.value=lang;c.checked=languageChoices[kind].has(lang);
      c.onchange=()=>{c.checked?languageChoices[kind].add(lang):languageChoices[kind].delete(lang);syncSelections();};
      label.append(c,document.createTextNode((options?.languages||{})[lang]||lang));section.append(label);}
    box.append(section);
  }
  box.append(node('p','Selected languages apply to all selected files. English SDH subtitles are preferred as default; use Advanced Track Selection for explicit choices.'));
}
function modeChanged(){const advanced=$('advanced').checked;$('languages').hidden=advanced;$('trackPanel').hidden=!advanced;document.querySelector('.selection').classList.toggle('simple',!advanced);renderTracks();}
$('advanced').onchange=modeChanged;
$('filesAll').onclick=()=>{files.forEach(f=>f.keep=!f.error);renderFiles();};$('filesNone').onclick=()=>{files.forEach(f=>f.keep=false);renderFiles();};
function audioOptions(){const codec=$('codec').value;$('bitrate').replaceChildren(...bitrates[codec].map(n=>new Option(n/1000+' kb/s',n)));$('bitrate').value=640000;$('bitrate').disabled=codec==='copy';$('channels').disabled=codec==='copy';if(codec==='copy')$('channels').value='auto';}
$('codec').onchange=audioOptions;audioOptions();
$('enqueue').onclick=async()=>{
  $('enqueue').disabled=true;$('addError').textContent='';
  try{
    await pendingSelection;
    const payload={output:$('outputPath').value,files:files.filter(f=>f.keep).map(f=>({path:f.path,size:f.size,modified_ns:f.modified_ns,...selection(f)})),options:{codec:$('codec').value,bitrate:$('codec').value==='copy'?null:Number($('bitrate').value),channels:$('channels').value}};
    if(!$('advanced').checked){payload.audio_languages=[...languageChoices.audio];payload.subtitle_languages=[...languageChoices.subtitle];}
    if(editing){payload.id=editing;await api('/api/job',payload);}else await api('/api/jobs',payload);
    $('addDialog').close();await refresh();
  }catch(e){$('addError').textContent=e.message;}finally{$('enqueue').disabled=false;}
};
async function browse(path){try{
  const value=await api('/api/browse'+(path?'?path='+encodeURIComponent(path):''));browsePath=value.path||null;$('folderEntry').value=browsePath||'';
  $('folderPath').textContent=browsePath||'Server locations';$('folderChoose').disabled=!browsePath;$('folderNew').disabled=!browsePath;$('folderUp').disabled=!value.parent;$('folderUp').onclick=()=>browse(value.parent);$('folderList').replaceChildren();
  for(const d of value.directories||value.roots.map(p=>({name:p,path:p}))){const b=node('button','📁 '+d.name);b.onclick=()=>browse(d.path);$('folderList').append(b);}
  for(const f of value.files||[])$('folderList').append(node('p','📄 '+f.name+' · '+(f.size/1024**2).toFixed(1)+' MB'));
}catch(e){$('folderPath').textContent=e.message;}}
function openBrowser(target,path){browseTarget=target;$('folderChoose').hidden=!target;browse(path||(target?$(target).value:null));$('folderDialog').showModal();}
$('outputFolder').onclick=()=>{const j=jobs.find(j=>j.id===detail);if(j)openBrowser(null,parentPath(j.output));else notify('Select a job first.');};
$('browseInput').onclick=()=>openBrowser('inputPath');$('browseOutput').onclick=()=>openBrowser('outputPath');$('folderHome').onclick=()=>browse();$('folderGo').onclick=()=>browse($('folderEntry').value);
$('folderNew').onclick=async()=>{const name=prompt('New folder name');if(!name)return;try{const result=await api('/api/mkdir',{path:browsePath,name});await browse(result.path);}catch(e){$('folderPath').textContent=e.message;}};
$('folderCancel').onclick=()=>$('folderDialog').close();$('folderChoose').onclick=()=>{$(browseTarget).value=browsePath;$('folderDialog').close();};
const updateButton=node('button','Check for updates');document.querySelector('nav').append(updateButton);
updateButton.onclick=async()=>{updateButton.disabled=true;notify('');try{
  const data=await api('/api/update-check',{});
  if(!data.update)notify('No newer server release.');
  else if(!data.update.asset_name)notify('A newer release exists, but no server package is published for this platform.');
  else if(data.installable){if(confirm(`Install server ${data.update.version} and restart? Pause the queue first.`)){await api('/api/update-install',{});notify('Restarting server…');}}
  else notify('New release '+data.update.version+' available; update this source installation with Git.');
}catch(e){notify(e.message);}finally{updateButton.disabled=false;}};
connected(false);refresh();setInterval(()=>{if(!$('app').hidden)refresh();},1500);
