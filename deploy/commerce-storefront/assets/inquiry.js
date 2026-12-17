/* Product inquiries are stored by Commerce; opening an email app is not a submission. */
(() => {
 'use strict';
 const en=document.body.dataset.lang==='en',t=(a,b)=>en?b:a;
 const products=window.COMMERCE_PLAIN?.(t)||{};
 const webBriefHTML=(product)=>product!=='web'?'':`<details class="inquiry-extra" open><summary>${t('Información para armar tu web','Information to build your website')}</summary><div class="inquiry-fields"><label>${t('Nombre del negocio','Business name')}<input name="businessName" maxlength="160" required></label><label>${t('Actividad','Activity')}<input name="activity" maxlength="200" required></label><label>${t('Público objetivo','Target audience')}<input name="audience" maxlength="300"></label><label>${t('Objetivo principal','Main goal')}<input name="goals" maxlength="300"></label></div><label>${t('Servicios o productos','Services or products')}<textarea name="services" rows="3" maxlength="1200"></textarea></label><div class="inquiry-fields inquiry-fields"><label>${t('Idioma','Language')}<select name="language"><option value="es">${t('Español','Spanish')}</option><option value="en">${t('Inglés','English')}</option></select></label><label>${t('CTA principal','Main CTA')}<input name="cta" maxlength="200" placeholder="${t('Ej. Solicitar cotización','e.g. Request a quote')}"></label></div><label>${t('Colores o referencia visual','Colors or visual reference')}<input name="visualPreferences" maxlength="300"></label><label>${t('Misión/visión (opcional)','Mission/vision (optional)')}<textarea name="mission" rows="2" maxlength="600"></textarea></label><label>${t('Enlace a logo o fotos (opcional)','Link to logo or photos (optional)')}<input name="assetsLink" maxlength="300" placeholder="${t('Drive, Dropbox o sitio web','Drive, Dropbox or website')}"></label><p class="small muted">${t('No subas contraseñas ni información confidencial. Puedes enviar logo y fotos después.','Do not upload passwords or confidential information. You can send logo and photos later.')}</p></details>`;
 const formHTML=(product)=>`<form class="inquiry-form" data-product="${product}">
 <p class="small">${t('No necesitas una ficha técnica. Cuéntanos el problema y te ayudamos a definir el alcance.','You do not need a technical brief. Tell us the problem and we will help define the scope.')}</p>
 <div class="inquiry-fields"><label>${t('Tu nombre','Your name')}<input name="name" autocomplete="name" minlength="2" maxlength="120" required></label><label>${t('Correo para responderte','Reply email')}<input name="email" type="email" autocomplete="email" maxlength="254" required></label></div>
 <label>${t('¿Qué necesitas resolver?','What do you need to solve?')}<textarea name="needs" rows="4" minlength="15" maxlength="3000" placeholder="${products[product]?.example||t('Por ejemplo: quiero una web para mostrar mis servicios y recibir consultas.','For example: I need a website to present my services and receive inquiries.')}" required></textarea></label>
 ${webBriefHTML(product)}
 <details class="inquiry-extra"><summary>${t('Añadir empresa y ubicación (opcional)','Add company and location (optional)')}</summary><div class="inquiry-fields"><label>${t('Empresa o proyecto','Company or project')}<input name="company" autocomplete="organization" maxlength="160"></label><label>${t('País y ciudad','Country and city')}<input name="location" autocomplete="address-level2" maxlength="160"></label></div></details>
 <label class="inquiry-trap" aria-hidden="true">Website<input name="website" tabindex="-1" autocomplete="off" maxlength="200"></label>
 <label class="inquiry-consent"><input name="consent" type="checkbox" required><span>${t('He leído la','I have read the')} <a href="https://www.innerchispa.us/${en?'en/':''}privacy-notice.html" target="_blank" rel="noopener">${t('política de privacidad','privacy policy')}</a> ${t('y autorizo que me contacten para atender esta solicitud.','and agree to be contacted about this request.')}</span></label>
 <button class="button primary" type="submit">${t('Enviar solicitud de cotización','Send quote request')} ↗</button><p class="small muted">${t('Se guarda al enviarla. Precio y alcance se acuerdan contigo; este formulario no realiza cobros.','Saved when submitted. We agree scope and price with you; this form takes no payment.')}</p>
 <div class="inquiry-status" role="status" tabindex="-1"></div></form>`;
 const channel=()=>{try{const p=new URLSearchParams(location.search).get('brand')||sessionStorage.getItem('commerce.brand');return ['innerchispa','pcdoctor','creatorcore'].includes(p)?p:'innerchispa'}catch{return 'innerchispa'}};
 function mount(){
  for(const host of document.querySelectorAll('[data-inquiry-product]:not([data-inquiry-ready])')){
   host.dataset.inquiryReady='true';
   if(window.INNEROS_COMMERCE?.contactOnly){
    const link=document.createElement('a');link.className='button primary';link.href='mailto:info@innerchispa.us?subject='+encodeURIComponent(t('Consulta sobre ','Inquiry about ')+host.dataset.inquiryProduct);link.textContent=t('Abrir mi correo para consultar','Open my email to enquire');host.append(link);continue;
   }
   host.innerHTML=formHTML(host.dataset.inquiryProduct);
   const form=host.querySelector('form'),status=form.querySelector('.inquiry-status'),button=form.querySelector('button[type=submit]');let requestId='',lastBody='',busy=false;
   form.addEventListener('submit',async event=>{
    event.preventDefault();if(busy||!form.reportValidity())return;
    const fields=Object.fromEntries(new FormData(form));
    let needs=fields.needs.trim();
    if(form.dataset.product==='web'){
      const brief=[
        fields.businessName&&`Negocio: ${fields.businessName.trim()}`,
        fields.activity&&`Actividad: ${fields.activity.trim()}`,
        fields.audience&&`Público objetivo: ${fields.audience.trim()}`,
        fields.goals&&`Objetivo principal: ${fields.goals.trim()}`,
        fields.services&&`Servicios/productos: ${fields.services.trim()}`,
        fields.language&&`Idioma: ${fields.language}`,
        fields.cta&&`CTA principal: ${fields.cta.trim()}`,
        fields.visualPreferences&&`Referencia visual: ${fields.visualPreferences.trim()}`,
        fields.mission&&`Misión/visión: ${fields.mission.trim()}`,
        fields.assetsLink&&`Enlaces de assets: ${fields.assetsLink.trim()}`,
      ].filter(Boolean).join('\n');
      if(brief) needs=(needs+'\n\n--- Brief web ---\n'+brief).slice(0,3000);
    }
    const payload={product:form.dataset.product,channel:channel(),language:en?'en':'es',name:fields.name.trim(),email:fields.email.trim(),company:fields.company.trim(),location:fields.location.trim(),needs,consent:fields.consent==='on',website:fields.website};
    const fingerprint=JSON.stringify(payload);if(fingerprint!==lastBody){requestId=crypto.randomUUID();lastBody=fingerprint}
    busy=true;button.disabled=true;status.textContent=t('Enviando…','Sending…');
    const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),20000);
    try{
     const cfg=window.INNEROS_COMMERCE||{},url=new URL(String(cfg.apiBase||'').replace(/\/$/,'')+'/api/commerce/inquiries',location.origin);
     if(url.protocol!=='https:'&&url.hostname!=='127.0.0.1'&&url.hostname!=='localhost')throw Error('origin');
     const response=await fetch(url,{method:'POST',credentials:'omit',signal:controller.signal,headers:{'Content-Type':'application/json',Accept:'application/json'},body:JSON.stringify({...payload,request_id:requestId})});
     if(!response.ok)throw Error(response.status===429?'rate':'request');
     const data=await response.json();if(!data.ok||!/^ICQ-\d{8}-[A-F0-9]{10}$/.test(data.reference))throw Error('receipt');
     status.replaceChildren();const title=document.createElement('strong');title.textContent=t('Solicitud recibida.','Request received.');const reference=document.createElement('p');reference.textContent=t('Tu referencia: ','Your reference: ')+data.reference;const next=document.createElement('p');next.textContent=t('Revisaremos lo que necesitas y utilizaremos el correo que indicaste para continuar. Conserva esta referencia.','We will review your needs and use the email you provided to follow up. Keep this reference.');status.append(title,reference,next);status.classList.add('inquiry-success');
     for(const control of form.elements)control.disabled=true;
    }catch(error){status.textContent=error.message==='rate'?t('Has enviado varias solicitudes. Espera un minuto e inténtalo de nuevo.','You have sent several requests. Wait a minute and try again.'):t('No pudimos confirmar la recepción. Tus datos siguen aquí: puedes volver a intentar o escribir a info@innerchispa.us.','We could not confirm receipt. Your details remain here: retry or email info@innerchispa.us.');button.disabled=false;
    }finally{clearTimeout(timer);busy=false;status.focus()}
   });
  }
 }
 mount();new MutationObserver(mount).observe(document.querySelector('main')||document.body,{subtree:true,childList:true});
})();
