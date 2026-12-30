'use strict';
(() => {
  const WM=window.WM, MiB=1024*1024, requests=[];
  let busy=false;

  function batches(files){
    const groups=[];
    let group=[], size=0;
    for(const file of files){
      if(!/\.eml$/i.test(file.name)){
        groups.push([file]);group=[];size=0;
        continue;
      }
      if(!group.length || group.length===100 || size+file.size>20*MiB){
        group=[];groups.push(group);size=0;
      }
      group.push(file);size+=file.size;
    }
    return groups;
  }

  function read(file){
    return new Promise((resolve,reject)=>{
      const reader=new FileReader();
      reader.onload=()=>resolve({name:file.name,raw:reader.result.split(',')[1]});
      reader.onerror=reader.onabort=()=>reject(new Error(tr('文件读取失败','Could not read file')));
      reader.readAsDataURL(file);
    });
  }

  async function throttle(status){
    while(requests.length>=30){
      const delay=requests[0]+61000-Date.now();
      if(delay<=0){requests.shift();continue;}
      const seconds=Math.ceil(delay/1000);
      status.textContent=tr(`等待导入额度，${seconds} 秒后继续…`,`Waiting for rate limit, continuing in ${seconds}s…`);
      await new Promise(resolve=>setTimeout(resolve,Math.min(delay,1000)));
    }
    requests.push(Date.now());
  }

  async function run(files,folder,dialog){
    const groups=batches(files), target=document.getElementById('wmTitle')?.textContent || folder;
    const size=(files.reduce((sum,file)=>sum+file.size,0)/MiB).toFixed(2);
    dialog.setAttribute('aria-labelledby','wmImportTitle');
    dialog.style.cssText='width:32rem;overflow-wrap:anywhere';
    dialog.innerHTML=`<div class="dialog-scroll" tabindex="0"><h2 id="wmImportTitle">${tr('导入邮件','Import messages')}</h2>
      <p style="margin:.75rem 0">${WM.esc(tr(`将 ${files.length} 个文件（${size} MiB）合并导入「${target}」`,`Merge ${files.length} file(s) (${size} MiB) into ${target}`))}</p>
      <small>${tr('支持 EML、Mbox 和 ZIP（含 Maildir 的 cur/new）。每批最多 100 个 EML 或 1 个 Mbox / ZIP，20 MiB、200 封；每个 IP 每分钟 30 批。ZIP 最多 1000 项，解压后 64 MiB，单项压缩比 ≤ 100:1。',
        'EML, Mbox and ZIP (including Maildir cur/new). Each batch: up to 100 EML files or 1 Mbox / ZIP, 20 MiB and 200 messages. 30 batches/min per IP. ZIP: 1,000 entries, 64 MiB expanded, up to 100:1 per entry.')}</small>
      <section style="margin-top:1rem" aria-live="polite"><p></p><progress style="width:100%;accent-color:var(--green)" max="${groups.length}" value="0" aria-label="${tr('批次进度','Batch progress')}"></progress><strong></strong></section>
      <ul hidden style="max-height:25vh;overflow:auto;color:var(--red);padding-left:1.4rem"></ul>
      <div class="wm-buttons"><button>${tr('取消','Cancel')}</button><button class="primary" autofocus>${tr('确认导入','Import')}</button></div></div>`;
    const [cancel,confirm]=dialog.querySelectorAll('button');
    const section=dialog.querySelector('section'), status=section.querySelector('p'), progress=section.querySelector('progress');
    const summary=section.querySelector('strong'), errors=dialog.querySelector('ul');
    section.hidden=true;
    if(WM.prefs.confirmImport!==false){
      const approved=await new Promise(resolve=>{
        cancel.onclick=()=>resolve(false);
        confirm.onclick=()=>resolve(true);
        dialog.oncancel=event=>{event.preventDefault();resolve(false);};
        dialog.showModal();confirm.focus();
      });
      if(!approved){dialog.close();return false;}
    }
    dialog.oncancel=event=>event.preventDefault();
    cancel.parentElement.hidden=true;section.hidden=false;
    if(!dialog.open) dialog.showModal();
    let imported=0, failed=0, rejected=0, skipped=0, uncertain=false;
    function report(text){
      const row=document.createElement('li');row.textContent=text;errors.append(row);errors.hidden=false;
    }
    function update(){
      summary.textContent=tr(`成功 ${imported} 封 · 失败 ${failed} 封 · 跳过 ${skipped} 封 · 文件失败 ${rejected} 个`,
        `Imported: ${imported} · Failed: ${failed} · Skipped: ${skipped} · Failed files: ${rejected}`);
    }
    update();
    for(const [index,group] of groups.entries()){
      const label=tr(`第 ${index+1}/${groups.length} 批`,`Batch ${index+1}/${groups.length}`);
      status.textContent=`${label} · ${tr('正在读取…','Reading…')}`;
      const payload=[];
      for(const file of group){
        if(!file.size || file.size>20*MiB){
          rejected++;report(`${file.name}: ${tr('文件为空或超过 20 MiB','Empty file or over 20 MiB')}`);continue;
        }
        try{payload.push(await read(file));}
        catch(error){rejected++;report(`${file.name}: ${error.message}`);}
      }
      if(payload.length){
        await throttle(status);
        status.textContent=`${label} · ${tr('正在导入','Importing')} ${payload[0].name}${payload.length>1?'…':''}`;
        try{
          const result=await WM.api('import',{folder,files:payload});
          if(result.rejected){
            rejected+=payload.length;report(`${label} · ${payload[0].name}: ${result.rejected}`);
          }else{
            imported+=result.imported;failed+=result.failures.length;skipped+=result.skipped;
            for(const item of result.failures) report(`${item.name}: ${item.reason}`);
            if(result.uncertain){uncertain=true;break;}
          }
        }catch(error){
          report(`${label} · ${payload[0].name}: ${error.message}`);uncertain=true;break;
        }
      }
      progress.value=index+1;update();
    }
    update();
    if(uncertain){
      status.textContent=tr(`第 ${progress.value+1}/${groups.length} 批结果待核对，已停止。请检查目标文件夹，避免重复导入。`,
        `Stopped at batch ${progress.value+1}/${groups.length}. Check the target folder before retrying to avoid duplicates.`);
    }else status.textContent=tr(`已处理 ${groups.length} 批`,`Processed ${groups.length} batch(es)`);
    if(errors.hidden){
      dialog.close();WM.notify(tr(`已导入 ${imported} 封邮件`,`Imported ${imported} message(s)`));
    }else{
      dialog.oncancel=null;cancel.hidden=true;confirm.parentElement.hidden=false;
      confirm.textContent=tr('关闭','Close');confirm.onclick=()=>dialog.close();confirm.focus();
    }
    return imported>0 || uncertain;
  }

  WM.importFiles=async (files,folder)=>{
    if(busy || !files?.length) return false;
    busy=true;
    const dialog=document.createElement('dialog');
    dialog.onclose=()=>dialog.remove();document.body.append(dialog);
    try{return await run(Array.from(files),folder,dialog);}
    catch(error){dialog.remove();WM.notify(error.message);return false;}
    finally{busy=false;}
  };
})();
