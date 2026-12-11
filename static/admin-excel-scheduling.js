'use strict';
(() => {
  const card=document.getElementById('excelCard'),file=document.getElementById('excelFile');
  if(!card||!file)return;
  const button=card.querySelector('button[onclick="uploadExcel()"]');if(!button)return;
  const panel=document.createElement('div');panel.className='excel-schedule-panel';
  panel.innerHTML='<label for="excelPublishMode">Cuándo publicar</label><select id="excelPublishMode"><option value="now">Publicar ahora</option><option value="scheduled">Programar</option></select><div id="excelScheduleDate" hidden><label for="excelPublishAt">Fecha y hora · Ciudad de México</label><input id="excelPublishAt" type="datetime-local"><p>El archivo se guarda ahora y reemplaza los picks visibles a la hora elegida. El servidor debe estar activo; revisa el estado de la publicación.</p></div>';
  button.before(panel);button.id='excelPublishButton';
  const list=document.createElement('section');list.className='excel-schedule-list';
  list.innerHTML='<h3>Cargas y publicaciones programadas</h3><p>Horarios de Ciudad de México. Se muestran las 100 cargas más recientes.</p><button type="button" class="btn" id="excelScheduleRefresh">Actualizar lista</button><p id="excelScheduleStatus" role="status"></p><div id="excelScheduleItems"></div>';
  card.append(list);
  const mode=panel.querySelector('select'),date=panel.querySelector('input'),dateBox=panel.querySelector('#excelScheduleDate');
  const status=list.querySelector('#excelScheduleStatus'),items=list.querySelector('#excelScheduleItems');
  let busy=false,key=null,loading=false;
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const format=timestamp=>new Date(timestamp*1000).toLocaleString('es-MX',{timeZone:'America/Mexico_City',dateStyle:'medium',timeStyle:'short'});
  const names={scheduled:'Programada',published:'Publicada',cancelled:'Cancelada',failed:'No publicada'};
  const headers=()=>({'Authorization':'Bearer '+getAdminToken()});
  function sync(){dateBox.hidden=mode.value!=='scheduled';date.required=mode.value==='scheduled';button.textContent=mode.value==='scheduled'?'Guardar y programar':'Subir Excel y publicar ahora';}
  for(const input of [file,mode,date])input.addEventListener('change',()=>{key=null;sync();});sync();
  async function refresh(){
    if(loading||!getAdminToken()||card.classList.contains('hidden'))return;
    loading=true;
    try{
      const response=await fetch(API_BASE+'/admin/excel-publications',{headers:headers(),cache:'no-store'});const data=await response.json();
      if(!response.ok)throw Error(typeof data.detail==='string'?data.detail:'No se pudo consultar la lista.');
      // Do not render responses after logout.
      if(!getAdminToken()||card.classList.contains('hidden')){items.replaceChildren();return;}
      items.innerHTML=data.items.map(p=>'<article class="excel-schedule-item"><strong>'+esc(p.filename)+'</strong><p>'+esc(format(p.due))+' · '+esc(names[p.status]||p.status)+'</p><p>Fecha del Excel: '+esc(p.date)+'</p>'+(p.reason?'<p>'+esc(p.reason)+'</p>':'')+(p.status==='scheduled'?'<button type="button" class="btn" data-cancel-excel="'+esc(p.id)+'">Cancelar programación</button>':'')+'</article>').join('');
      status.textContent=data.items.length?'':'Todavía no hay cargas en esta lista.';
    }catch(error){status.textContent=error.message;}finally{loading=false;}
  }
  list.querySelector('#excelScheduleRefresh').addEventListener('click',refresh);
  items.addEventListener('click',async e=>{
    const b=e.target.closest('[data-cancel-excel]');if(!b)return;b.disabled=true;
    try{const r=await fetch(API_BASE+'/admin/excel-publications/'+encodeURIComponent(b.dataset.cancelExcel)+'/cancel',{method:'POST',headers:headers()});const d=await r.json();if(!r.ok)throw Error(d.detail||'No se pudo cancelar.');await refresh();}
    catch(error){status.textContent=error.message;b.disabled=false;}
  });
  window.uploadExcel=async()=>{
    if(busy)return;hideMessage('excelMessage');document.getElementById('excelSummary').classList.add('hidden');
    if(!file.files[0]){showMessage('excelMessage','Selecciona un archivo Excel.','error');return;}
    if(mode.value==='scheduled'&&!date.value){showMessage('excelMessage','Indica fecha y hora de Ciudad de México.','error');date.focus();return;}
    busy=true;button.disabled=true;for(const el of [file,mode,date])el.disabled=true;
    key ||= crypto.randomUUID?.() || ('load_'+Date.now()+'_'+Math.random().toString(36).slice(2));
    const form=new FormData();form.append('file',file.files[0]);form.append('mode',mode.value);form.append('publish_at',date.value);form.append('request_key',key);
    showMessage('excelMessage','Validando y guardando Excel…','warning');
    try{
      const r=await fetch(API_BASE+'/admin/excel-publications',{method:'POST',headers:headers(),body:form});const d=await r.json();
      if(!r.ok||d.status!=='ok')throw Error(typeof d.detail==='string'?d.detail:d.message||'No se pudo completar la carga.');
      showMessage('excelMessage',d.message,'success');
      const p=d.publication;document.getElementById('excelSummary').innerHTML='<strong>Archivo:</strong> '+esc(d.source_file)+'<br><strong>Fecha del Excel:</strong> '+esc(d.date)+'<br><strong>Estado:</strong> '+esc(names[p.status]||p.status)+'<br><strong>Publicación:</strong> '+esc(format(p.due))+' · Ciudad de México<br><br>'+Object.entries(d.counts||{}).map(([name,n])=>esc(name)+': '+esc(n)).join('<br>');
      document.getElementById('excelSummary').classList.remove('hidden');key=null;file.value='';await refresh();
    }catch(error){showMessage('excelMessage',error.message+' Si se perdió la conexión, consulta la lista antes de reintentar.','error');}
    finally{busy=false;button.disabled=false;for(const el of [file,mode,date])el.disabled=false;}
  };
  new MutationObserver(()=>{if(card.classList.contains('hidden')){items.replaceChildren();status.textContent='';key=null;}else refresh();}).observe(card,{attributes:true,attributeFilter:['class']});
  setInterval(()=>{if(!document.hidden)refresh();},30000);refresh();
})();
