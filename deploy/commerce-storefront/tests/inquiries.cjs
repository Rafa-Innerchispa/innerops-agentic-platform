const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
module.exports=async()=>{
 const b=await chromium.launch({...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH?{executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH}:{})});
 const p=await b.newPage(),posts=[];let checks=0;
 const check=(x,message)=>{if(!x)throw Error(message);checks++};
 try{
  await require('./fixtures.cjs')(p);
  await p.route('**/__commerce/api/commerce/inquiries',async route=>{posts.push(JSON.parse(route.request().postData()));await route.fulfill({status:posts.length===1?503:201,contentType:'application/json',body:JSON.stringify(posts.length===1?{ok:false}:{ok:true,reference:'ICQ-20261211-123456789A',duplicate:true})})});
  await p.goto('http://127.0.0.1:8767/commerce/solution.html?family=brain&brand=pcdoctor',{waitUntil:'domcontentloaded'});
  const form=p.locator('.inquiry-form');await form.waitFor();
  await form.locator('[name=name]').fill('QA Browser');await form.locator('[name=email]').fill('qa@example.com');await form.locator('[name=needs]').fill('Organizar los documentos y procedimientos de nuestro equipo.');
  check(!await form.locator('[name=consent]').isChecked(),'Consent must start unchecked');
  await form.locator('button[type=submit]').click();check(posts.length===0,'Consent is required before sending');
  await form.locator('[name=consent]').check();await form.locator('button[type=submit]').click();await p.waitForFunction(()=>document.querySelector('.inquiry-status').textContent.includes('No pudimos'));
  check(await form.locator('[name=needs]').inputValue().then(x=>x.startsWith('Organizar')),'Failure preserves customer input');
  check(await form.locator('.inquiry-success').count()===0,'Failure must not claim receipt');
  check(!await form.locator('button[type=submit]').isDisabled(),'Retry remains available');
  await form.locator('button[type=submit]').click();await p.waitForSelector('.inquiry-success');
  check(posts.length===2,'Exactly two attempts were sent');check(posts[0].request_id===posts[1].request_id,'Retry retains idempotency key');
  check(posts[1].channel==='pcdoctor','Brand origin is retained');check(posts[1].product==='brain','Product context is retained');check(posts[1].consent===true,'Explicit consent is sent');
  check(await form.locator('.inquiry-success').textContent().then(x=>x.includes('ICQ-20261211-123456789A')),'Show server reference');check(await form.locator('button[type=submit]').isDisabled(),'Successful submission cannot be sent again');
  console.log(checks+' inquiry failure/retry checks PASS; synthetic contract only');
 }finally{await b.close()}
};
