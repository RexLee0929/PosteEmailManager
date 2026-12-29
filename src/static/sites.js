'use strict';
const pemSite=(()=>{
  const requested=new URLSearchParams(location.search).get('site');
  let id=/^(default|[0-9a-f]{16})$/.test(requested)?requested:'';
  function url(path,site=id){
    const target=new URL(path,location.origin);
    if(site)target.searchParams.set('site',site);
    else target.searchParams.delete('site');
    return target.pathname+target.search+target.hash;
  }
  function bind(data){
    const current=data.site||'';
    const target=url(location.href,current);
    if(id&&id!==current){location.replace(target);return false;}
    id=current;
    history.replaceState(history.state,'',target);
    return true;
  }
  function picker(select,data,path){
    for(const site of data.sites||[])select.add(new Option(site.label,site.id,site.id===id,site.id===id));
    select.autocomplete='off';
    select.onchange=()=>{
      const next=select.value;
      if(!next||next===id)return;
      document.querySelectorAll('input[type=password]').forEach(field=>field.value='');
      select.value=id;
      if(select.nextElementSibling?.classList.contains('choice'))labelChoice(select);
      location.assign(url(path,next));
    };
  }
  return {get id(){return id;},url,bind,picker,key:name=>`${name}:${id}`};
})();
