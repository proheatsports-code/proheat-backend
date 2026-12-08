fetch('/community-config', {cache:'no-store'}).then(r=>r.ok?r.json():{}).then(data=>{
  const link=document.getElementById('communityHomeLink');
  if(link)link.hidden=!data.enabled;
}).catch(()=>{});
