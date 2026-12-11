(() => {
  'use strict';
  const en=document.documentElement.lang==='en';
  const menu=document.querySelector('.menu-button');
  const nav=document.querySelector('#primary-nav');
  const close=()=>{nav?.classList.remove('open');menu?.setAttribute('aria-expanded','false');};
  menu?.addEventListener('click',()=>{const open=menu.getAttribute('aria-expanded')!=='true';menu.setAttribute('aria-expanded',String(open));nav.classList.toggle('open',open);});
  nav?.addEventListener('click',event=>{if(event.target.closest('a'))close();});
  document.addEventListener('keydown',event=>{if(event.key==='Escape'&&nav?.classList.contains('open')){close();menu.focus();}});
  const tabs=[...document.querySelectorAll('[data-scenario]')];
  tabs.forEach((tab,index)=>{
    const activate=()=>{tabs.forEach(item=>{const selected=item===tab;item.setAttribute('aria-selected',String(selected));item.tabIndex=selected?0:-1;document.querySelector('#'+item.getAttribute('aria-controls')).hidden=!selected;});};
    tab.addEventListener('click',activate);
    tab.addEventListener('keydown',event=>{let next;if(event.key==='ArrowRight')next=(index+1)%tabs.length;else if(event.key==='ArrowLeft')next=(index+tabs.length-1)%tabs.length;else if(event.key==='Home')next=0;else if(event.key==='End')next=tabs.length-1;else return;event.preventDefault();tabs[next].click();tabs[next].focus();});
  });
  const search=document.querySelector('#project-search');
  search?.addEventListener('input',()=>{const query=search.value.normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase().trim();let count=0;document.querySelectorAll('[data-project]').forEach(card=>{const text=card.textContent.normalize('NFD').replace(/[\u0300-\u036f]/g,'').toLowerCase();card.hidden=!text.includes(query);if(!card.hidden)count++;});document.querySelector('#search-count').textContent=en?`${count} ${count===1?"project":"projects"} shown`:`${count} ${count===1?"proyecto mostrado":"proyectos mostrados"}`;document.querySelector('#search-empty').hidden=count!==0;});
  const form=document.querySelector('#project-form');
  form?.addEventListener('submit',event=>{
    event.preventDefault();if(!form.reportValidity())return;
    const v=Object.fromEntries(new FormData(form));
    const recipients={pcdoctor:'info@pcdoctor.ai',creatorcore:'rlopez@innerchispa.us',innerspark:'info@innerspark.live',ecuador:'info@pcdoctor.com.ec',general:'info@innerchispa.us',alliances:'info@innerchispa.us'};
    const recipient=recipients[v.area]||recipients.general;
    const text=(en?'InnerChispa project inquiry':'Consulta de proyecto InnerChispa')+'\n\n'+(en?'Name: ':'Nombre: ')+v.name+'\n'+(en?'Organization: ':'Organización: ')+(v.company||'')+'\n'+(en?'Email: ':'Correo: ')+v.email+'\n'+(en?'Country: ':'País: ')+v.country+'\n'+(en?'Area: ':'Área: ')+form.elements.area.options[form.elements.area.selectedIndex].text+'\n\n'+v.message;
    const result=document.querySelector('#form-result');
    document.querySelector('#prepared-text').value=text;
    document.querySelector('#prepared-recipient').textContent=recipient;
    document.querySelector('#prepared-email').href='mailto:'+recipient+'?subject='+encodeURIComponent(en?'InnerChispa — project inquiry':'InnerChispa — consulta de proyecto')+'&body='+encodeURIComponent(text);
    result.hidden=false;result.querySelector('h3').focus();result.scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth',block:'center'});
    window.innerchispaMeasure?.('contact_prepare',{contact_method:'email'});
  });
  document.querySelector('#copy-prepared')?.addEventListener('click',async event=>{
    const text=document.querySelector('#prepared-text');try{await navigator.clipboard.writeText(text.value);event.target.textContent=en?'Copied':'Copiado';}catch{text.focus();text.select();event.target.textContent=en?'Select and copy the text':'Selecciona y copia el texto';}
  });
})();
