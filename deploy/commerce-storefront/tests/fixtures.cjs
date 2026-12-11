/* Explicit synthetic API fixtures for frontend-only regression. Never deployed. */
const rows=[
 ['SKU-BUILDINGS-ACCESS-ONE','QA Access One — no es una oferta real','ent_pcdoctor',false],
 ['QA-BRAIN','QA Second Brain — no es una oferta real','ent_innerchispa',false],
 ['SKU-CONNECT-ESS-MONTHLY','QA InnerOS Connect Essentials','ent_innerchispa',true],
 ['QA-CONNECT-BUSINESS','QA InnerOS Connect Business','ent_innerchispa',true],
 ['QA-MINI-CLOUD','QA Mini Cloud','ent_innerchispa',false],
 ['QA-CREATOR','QA CreatorCore','ent_innerchispa',false],
 ['QA-WEB-FACTORY','QA Web Factory','ent_innerchispa',false],
 ['QA-LOCAL-AI','QA Local AI','ent_pcdoctor',false],
 ['QA-ACADEMY','QA AI Business Academy','ent_pcdoctor',false],
 ['QA-HOSTING','QA Hosting','ent_innerchispa',false],
 ...Array.from({length:24},(_,i)=>['QA-EQUIPMENT-'+i,'QA Equipo sintético '+i,'ent_pcdoctor',false])
].map(([sku,title,seller,order])=>({sku,title,seller,unit_price:order?'1.00':null,price_tbd:!order,currency:'USD',commercial_status:order?'approved':'quote_only',permissions:{can_publish:true,can_request_quote:true,can_place_order:order,can_checkout_test:false,can_checkout_live:false},'qué_incluye':['Datos sintéticos para QA, sin alcance comercial.']}));
module.exports=async(page)=>{
 await page.route('**/__commerce/api/commerce/**',async route=>{const req=route.request(),u=new URL(req.url()),p=u.pathname;
 if(p.includes('/catalog/'))return route.fulfill({json:{items:rows.filter(x=>p.endsWith(x.seller))}});
 if(p.endsWith('/payment-methods'))return route.fulfill({json:{coordinated_transfer:{enabled:true},stripe:{environments:['test']}}});
 if(req.method()==='POST'){
  const d=req.postDataJSON();
  if(p.endsWith('/quotes'))return route.fulfill({json:{ok:true,reference_code:'QA-NOT-A-REAL-QUOTE',quote:{quote_id:'qa_quote',status:'submitted'}}});
  if(p.endsWith('/orders'))return route.fulfill({json:{ok:true,order:{order_id:'qa_order',status:'pending_payment',total:'1.00',currency:'USD'},order_access_token:'qa-not-a-real-credential'}});
 }
 if(p.includes('/orders/'))return route.fulfill(req.headers()['x-commerce-order-token']==='qa-not-a-real-credential'?{json:{status:'pending_payment'}}:{status:404,json:{detail:'not_found'}});
 return route.fulfill({json:{ok:true}});
 });
};
