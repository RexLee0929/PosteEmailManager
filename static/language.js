'use strict';
const language=localStorage.getItem('pem-language')==='zh'?'zh':'en';
const isEnglish=()=>language==='en';
const tr=(zh,en)=>isEnglish()?en:zh;
document.documentElement.lang=tr('zh-CN','en');
document.title=tr('PosteEmailManager · 邮局管理','PosteEmailManager · Mail administration');
const deviceZone=Intl.DateTimeFormat().resolvedOptions().timeZone||'UTC';
const zoneOptions=[...new Set(['UTC',deviceZone,...(Intl.supportedValuesOf?.('timeZone')||['Asia/Hong_Kong','Asia/Tokyo','Europe/London','America/New_York'])])];
const zoneChoice=localStorage.getItem('pem-timezone');
const displayZone=zoneOptions.includes(zoneChoice)?zoneChoice:deviceZone;
const clockFormat=new Intl.DateTimeFormat(tr('zh-CN','en-GB'),{timeZone:displayZone,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'});
const dayFormat=new Intl.DateTimeFormat('sv-SE',{timeZone:displayZone,year:'numeric',month:'2-digit',day:'2-digit'});
function time(value){
  const date=new Date(value);
  return value&&Number.isFinite(+date)?clockFormat.format(date):'—';
}
function dayText(value){
  if(typeof value==='string'&&/^\d{4}-\d\d-\d\d$/.test(value))return value;
  const date=new Date(value);
  return value&&Number.isFinite(+date)?dayFormat.format(date):'—';
}
