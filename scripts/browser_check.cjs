// npm ci && npx playwright install chromium && npm run test:browser
// Verifica a dashboard dos três cenários: PostgreSQL puro, Redis otimizado e PostgreSQL + Redis.
const {chromium} = require('playwright');
const fs = require('node:fs');
const path = require('node:path');
const fmt = value => value.toLocaleString('pt-BR');
(async()=>{
 const browser=await chromium.launch({headless:true,...(process.env.CHROME_BIN?{executablePath:process.env.CHROME_BIN}:{}),args:['--no-sandbox']});
 const page=await browser.newPage({viewport:{width:1512,height:1100},deviceScaleFactor:1});
 const errors=[];page.on('pageerror',e=>errors.push(e.message));
 const calls=[];page.on('request',r=>{if(r.url().includes('/api/query'))calls.push(r.url());});
 const root=path.resolve(__dirname,'..');const evidence=path.join(root,'results/evidencias');fs.mkdirSync(evidence,{recursive:true});
 const meta=await (await fetch('http://localhost:8000/api/meta')).json();
 const records=meta.load.records;
 await page.goto('http://localhost:8000',{waitUntil:'networkidle'});
 await page.waitForFunction(n=>document.getElementById('count').textContent===n,fmt(records));
 await page.waitForFunction(()=>document.querySelectorAll('#results-latency .result-card').length===3&&document.querySelectorAll('#results-concurrency .result-card').length===3);
 const initial=await page.locator('#count').innerText();
 await page.screenshot({path:path.join(evidence,'dashboard_completo.png'),fullPage:true});
 await page.selectOption('#location','Biblioteca');
 await page.waitForFunction(n=>document.getElementById('count').textContent===n,fmt(records/10));
 const postgres=await page.locator('.metrics').innerText();
 for(const [source,label] of [['redis','Redis otimizado'],['cache','PostgreSQL + Redis']]) {
   await page.click(`[data-source=${source}]`);
   await page.waitForFunction(l=>document.getElementById('query-time').textContent.includes(l)&&!document.getElementById('query-time').textContent.includes('Consultando'),label);
   if(await page.locator('.metrics').innerText()!==postgres)throw new Error('Indicadores divergem no cenário '+label);
 }
 await page.selectOption('#sensor','2');
 await page.waitForFunction(n=>document.getElementById('count').textContent===n,fmt(records/1000));
 await page.fill('#end','2026-11-01T12:00');await page.click('#apply');
 await page.waitForFunction(()=>document.getElementById('count').textContent==='145');
 await page.screenshot({path:path.join(evidence,'dashboard_cache_filtrado.png'),fullPage:true});
 const compared={};
 for(const op of ['point','history','summary']) {
   await page.selectOption('#compare-op',op);
   await page.waitForFunction(()=>!document.getElementById('lookup').disabled&&document.querySelectorAll('#live-bars .bar-row').length===3);
   await page.waitForFunction(()=>document.getElementById('equivalence').textContent==='Resultados equivalentes');
   compared[op]=await page.locator('#live-bars').innerText();
 }
 await page.selectOption('#compare-op','point');
 await page.waitForFunction(()=>document.getElementById('equivalence').textContent==='Resultados equivalentes'&&!document.getElementById('lookup').disabled);
 await page.locator('#comparison').screenshot({path:path.join(evidence,'consulta_ao_vivo.png')});
 await page.locator('#results').screenshot({path:path.join(evidence,'resultados_tres_cenarios.png')});
 await page.setViewportSize({width:390,height:844});await page.screenshot({path:path.join(evidence,'dashboard_mobile.png'),fullPage:true});
 const overflow=await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1);
 if(overflow)throw new Error('Overflow horizontal na tela móvel');
 await page.setViewportSize({width:1512,height:1100});
 await page.fill('#reading-id','9000000000999');await page.click('#lookup');
 await page.waitForFunction(()=>document.getElementById('reading-detail').textContent.includes('nenhum cenário'));
 // Simula divergência de resposta sem modificar a massa do experimento.
 await page.route('**/api/compare?*',async route=>{
   const response=await route.fetch();const result=await response.json();
   result.results[0].data=null;result.equivalent=false;
   await route.fulfill({response,json:result});
 });
 await page.fill('#reading-id','500001');await page.click('#lookup');
 await page.waitForFunction(()=>document.getElementById('reading-detail').textContent.includes('Redis otimizado: registro encontrado'));
 const mismatch=await page.locator('#reading-detail').innerText();
 if(!mismatch.includes('PostgreSQL puro: leitura não encontrada'))throw new Error('Ausência em um cenário foi informada incorretamente');
 await page.unroute('**/api/compare?*');
 await page.fill('#end','2026-10-01T12:00');await page.click('#apply');
 await page.waitForFunction(()=>!document.getElementById('error').hidden&&document.getElementById('error').textContent.includes('Fim deve'));
 await page.fill('#end','2026-11-01T12:00');await page.click('#apply');
 await page.waitForFunction(()=>document.getElementById('error').hidden&&!document.getElementById('apply').disabled);
 if(errors.length)throw new Error(errors.join('\n'));
 const result={records,initial_count:initial,scenarios_equivalent:true,location_count:records/10,sensor_count:records/1000,
  filtered_count:145,compare_q1_q2_q3_equivalent:Object.keys(compared).length===3,results_tables:true,
  missing_reading_handled:true,divergent_sources_handled:true,invalid_dates_handled:true,query_requests:calls.length,
  console_errors:errors,mobile_horizontal_overflow:overflow,passed:true};
 fs.writeFileSync(path.join(root,'results/browser.json'),JSON.stringify(result,null,2)+'\n');console.log(result);
 await browser.close();
})().catch(e=>{console.error(e);process.exit(1);});
