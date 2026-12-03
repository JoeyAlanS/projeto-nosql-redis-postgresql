const $ = id => document.getElementById(id);
const n = value => Number(value).toLocaleString('pt-BR');
const dec = (value, digits = 2) => Number(value).toLocaleString('pt-BR', {minimumFractionDigits: digits, maximumFractionDigits: digits});
const ms = value => `${dec(value, 3)} ms`;
const state = {source: 'postgres', sensors: [], load: null, controller: null};
const SOURCE_LABEL = {postgres: 'PostgreSQL puro', redis: 'Redis otimizado', cache: 'PostgreSQL + Redis'};
const REDIS_MODE = 'optimized'; // os três cenários: PostgreSQL puro, Redis otimizado e PostgreSQL com Redis
const cacheNote = r => r.cache ? (r.cache === 'hit' ? ' · acerto no cache' : ' · falta, buscou no PostgreSQL') : '';
const datetime = ts => new Date(ts * 1000).toISOString().slice(0,16);
const epoch = id => Math.floor(Date.parse($(id).value + ':00Z') / 1000);
const error = message => { $('error').hidden = !message; $('error').textContent = message || ''; };
async function api(path, signal) {
  const res = await fetch(path, {signal});
  if (!res.ok) { let message = `Erro ${res.status}`; try { const b = await res.json(); message = typeof b.detail === 'string' ? b.detail : 'Confira os filtros informados.'; } catch {} throw new Error(message); }
  return res.json();
}
function sensors() {
  const selected = $('sensor').value;
  const list = state.sensors.filter(s => !$('location').value || s.location === $('location').value);
  $('sensor').replaceChildren(new Option('Todos os sensores',''), ...list.map(s => new Option(s.name, s.id)));
  if (list.some(s => String(s.id) === selected)) $('sensor').value = selected;
}
function filters() {
  const p = new URLSearchParams({source: state.source, start: epoch('start'), end: epoch('end'), redis_mode: REDIS_MODE});
  if ($('location').value) p.set('location', $('location').value);
  if ($('sensor').value) p.set('sensor_id', $('sensor').value);
  return p;
}
function chart(rows) {
  if (!rows.length) { $('chart').innerHTML = '<p class="empty">Nenhuma leitura neste intervalo.</p>'; return; }
  const w=1020,h=230,left=38,right=18,top=12,bottom=28;
  const values = rows.map(r => r.temperature_centi/100);
  const min = Math.floor(Math.min(...values)-1), max = Math.ceil(Math.max(...values)+1);
  const xmin=rows[0].ts, xmax=rows.at(-1).ts;
  const x = ts => left+(ts-xmin)/(xmax-xmin||1)*(w-left-right);
  const y = v => top+(max-v)/(max-min||1)*(h-top-bottom);
  const points=rows.map((r,i)=>`${x(r.ts)},${y(values[i])}`).join(' ');
  const ticks=Array.from({length:5},(_,i)=>min+(max-min)*i/4);
  const grid=ticks.map(v=>`<line x1="${left}" x2="${w-right}" y1="${y(v)}" y2="${y(v)}" stroke="#edf1f3"/><text x="${left-9}" y="${y(v)+4}" text-anchor="end">${dec(v,0)}°</text>`).join('');
  const labels=Array.from({length:5},(_,i)=>{const ts=xmin+(xmax-xmin)*i/4;return `<text x="${x(ts)}" y="${h-4}" text-anchor="${i===0?'start':i===4?'end':'middle'}">${new Date(ts*1000).toISOString().slice(5,16).replace('T',' ')} UTC</text>`;}).join('');
  $('chart').innerHTML=`<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="Temperatura por instante de leitura"><defs><linearGradient id="area" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#49b89a" stop-opacity=".14"/><stop offset="1" stop-color="#49b89a" stop-opacity="0"/></linearGradient></defs>${grid}<polygon points="${left},${h-bottom} ${points} ${x(rows.at(-1).ts)},${h-bottom}" fill="url(#area)"/><polyline points="${points}" fill="none" stroke="#16846d" stroke-width="2"/>${labels}</svg>`;
}
async function refresh() {
  if (state.controller) state.controller.abort();
  state.controller = new AbortController();
  const signal = state.controller.signal;
  error(''); $('query-time').textContent='Consultando…'; $('apply').disabled=true;
  try {
    const p=filters();
    if (!Number.isFinite(epoch('start')) || !Number.isFinite(epoch('end'))) throw new Error('Informe as duas datas.');
    const available=state.sensors.filter(s=>!$('location').value||s.location===$('location').value);
    const sid=$('sensor').value || available[0]?.id;
    const hp=new URLSearchParams(p); hp.set('sensor_id',sid); hp.set('operation','history');
    p.set('operation','summary');
    const [summary,history]=await Promise.all([api('/api/query?'+p,signal),api('/api/query?'+hp,signal)]);
    const d=summary.data;
    $('count').textContent=n(d.count); $('temperature').textContent=d.count?`${dec(d.temperature_sum/d.count/100)} °C`:'—';
    $('sensor-count').textContent=n(d.sensors); $('alerts').textContent=n(d.alerts);
    $('alert-percentage').textContent=`${dec(d.count?d.alerts/d.count*100:0,1)}% das leituras acima de 32 °C`;
    $('temperature-range').textContent=d.count?`Mín. ${dec(d.minimum/100,1)}° / Máx. ${dec(d.maximum/100,1)}°`:'Sem leituras';
    $('scope').textContent=`${$('location').value||'Todos os locais'} · ${$('sensor').selectedOptions[0].textContent}`;
    $('query-time').textContent=`Resumo · ${SOURCE_LABEL[state.source]} · ${ms(summary.elapsed_ms)}${cacheNote(summary)}`;
    $('history-time').textContent=ms(history.elapsed_ms); $('history-title').textContent=`Histórico · Sensor ${String(sid).padStart(4,'0')}`;
    $('history-note').textContent=`Primeiras ${n(history.data.length)} leituras no período · até 200 pontos`;
    chart(history.data);
  } catch(e) { if(e.name!=='AbortError') {error(e.message);$('query-time').textContent='Consulta não concluída';} }
  finally {if(!signal.aborted)$('apply').disabled=false;}
}
function bars(results) {
  const max=Math.max(...results.map(r=>r.elapsed_ms),0.001);
  return results.map(r=>`<div class="bar-row"><span>${SOURCE_LABEL[r.source]}${r.cache?` <small>(${r.cache==='hit'?'acerto':'falta'})</small>`:''}</span><div class="bar-track"><div class="bar-fill ${r.source}" style="width:${r.elapsed_ms/max*100}%"></div></div><span class="bar-value">${ms(r.elapsed_ms)}</span></div>`).join('');
}
const COMPARE_TITLE = {point: 'Q1 · Busca por ID', history: 'Q2 · Histórico (200 leituras)', summary: 'Q3 · Resumo de todas as leituras'};
function readingCard(row) {
  const label=document.createElement('div');label.textContent=`Leitura #${n(row.id)} · Sensor ${String(row.sensor_id).padStart(4,'0')}`;
  const values=document.createElement('div');values.className='reading-values';
  values.innerHTML=`<div><strong>${dec(row.temperature_centi/100)}°</strong><small>Temperatura</small></div><div><strong>${dec(row.humidity_centi/100,1)}%</strong><small>Umidade relativa</small></div>`;
  const date=document.createElement('div');date.textContent=new Date(row.ts*1000).toISOString().replace('T',' ').replace('.000Z',' UTC');
  return [label,values,date];
}
async function lookup() {
  $('lookup').disabled=true;error('');
  try {
    const op=$('compare-op').value;
    $('compare-title').textContent=COMPARE_TITLE[op];
    const p=new URLSearchParams({operation:op,redis_mode:REDIS_MODE});
    if(op==='point') {
      const id=Number($('reading-id').value);
      if(!Number.isSafeInteger(id)||id<1) throw new Error('Informe um ID inteiro positivo.');
      p.set('reading_id',id);
    } else if(state.load) {
      p.set('start',state.load.start);p.set('end',state.load.end);
      if(op==='history') {p.set('sensor_id',Math.min(501,state.load.sensors));p.set('limit',200);}
    }
    const r=await api('/api/compare?'+p);
    $('live-bars').innerHTML=bars(r.results);
    $('equivalence').textContent=r.equivalent?'Resultados equivalentes':'Resultados diferentes';
    const d=r.results[0].data;
    if(op==='point') {
      if(r.results.every(result=>!result.data)) { $('reading-detail').textContent='Leitura não encontrada em nenhum cenário.'; return; }
      if(r.equivalent) { $('reading-detail').replaceChildren(...readingCard(d)); return; }
      $('reading-detail').replaceChildren();
      for(const result of r.results) {
        const source=document.createElement('p');
        source.textContent=`${SOURCE_LABEL[result.source]}: ${result.data?'registro encontrado':'leitura não encontrada'}`;
        $('reading-detail').append(source,...(result.data?readingCard(result.data):[]));
      }
    } else if(op==='history') {
      const label=document.createElement('div');label.textContent=`Sensor ${String(d[0]?.sensor_id??'').padStart(4,'0')} · primeiras ${n(d.length)} leituras do período`;
      const values=document.createElement('div');values.className='reading-values';
      const temps=d.map(x=>x.temperature_centi/100);
      values.innerHTML=d.length?`<div><strong>${n(d.length)}</strong><small>Leituras</small></div><div><strong>${dec(Math.min(...temps),1)}° a ${dec(Math.max(...temps),1)}°</strong><small>Faixa de temperatura</small></div>`:'';
      $('reading-detail').replaceChildren(label,values);
    } else {
      const label=document.createElement('div');label.textContent=`Todos os locais · ${n(d.sensors||0)} sensores`;
      const values=document.createElement('div');values.className='reading-values';
      values.innerHTML=`<div><strong>${n(d.count||0)}</strong><small>Leituras</small></div><div><strong>${d.count?dec(d.temperature_sum/d.count/100):'—'}°</strong><small>Temperatura média</small></div><div><strong>${n(d.alerts||0)}</strong><small>Leituras em alerta</small></div>`;
      $('reading-detail').replaceChildren(label,values);
    }
  } catch(e) {error(e.message);} finally {$('lookup').disabled=false;}
}
function resultsTable(headers, rows, best) {
  const table=document.createElement('table');table.className='scale-table results-table';
  const head=table.createTHead().insertRow();
  for(const title of headers) {const cell=document.createElement('th');cell.scope='col';cell.textContent=title;head.append(cell);}
  const body=table.createTBody();
  rows.forEach((values,i)=>{const row=body.insertRow();values.forEach((value,j)=>{const cell=row.insertCell();cell.textContent=value;if(j===best[i])cell.className='best';});});
  return table;
}
async function results() {
  try {
    const r=await api('/api/tres-cenarios');
    const queries=[['Q1','Busca por ID'],['Q2','Histórico (200)'],['Q3','Resumo de tudo']];
    const lat=queries.map(([q,name])=>{const L=r.latency[q];return [L.postgres.p50_ms,L.redis_optimized.p50_ms,L.cache_hit.p50_ms,L.cache_miss.p50_ms];});
    $('results-latency').replaceChildren(resultsTable(['Consulta','PostgreSQL puro','Redis otimizado','PG + Redis (acerto)','PG + Redis (falta)'],
      queries.map(([q,name],i)=>[`${q} · ${name}`,...lat[i].map(ms)]),
      lat.map(v=>1+v.slice(0,3).indexOf(Math.min(...v.slice(0,3))))));
    const top=Math.max(...r.clients);
    const conc=queries.map(([q])=>['postgres','redis_optimized','cache_aside'].map(v=>r.concurrency[q][v][top].ops_per_second));
    $('results-concurrency').replaceChildren(resultsTable(['Consulta','PostgreSQL puro','Redis otimizado','PG + Redis'],
      queries.map(([q,name],i)=>[`${q} · ${name}`,...conc[i].map(v=>dec(v,v<10?1:0))]),
      conc.map(v=>1+v.indexOf(Math.max(...v)))));
    $('results-description').textContent=`${n(r.records)} leituras · mediana de ${r.rounds} rodadas · ${r.reps} consultas por cenário com 1 cliente · ${r.clients.join(', ')} clientes simultâneos, ${dec(r.seconds,0)} s por medição · respostas conferidas antes de medir`;
  } catch(e) { $('results-description').textContent=e.message; }
}
function sectionSpy() {
  const links=[...document.querySelectorAll('aside .nav')];
  const setActive=hash=>links.forEach(a=>a.classList.toggle('active',a.getAttribute('href')===hash));
  const observer=new IntersectionObserver(entries=>{for(const e of entries)if(e.isIntersecting)setActive('#'+e.target.id);},{rootMargin:'-15% 0px -70% 0px'});
  for(const a of links){const target=document.querySelector(a.getAttribute('href'));if(target)observer.observe(target);}
}
async function init() {
  try {
    await api('/api/health'); $('connection').textContent='PostgreSQL e Redis conectados';
    const meta=await api('/api/meta');state.sensors=meta.sensors;
    for(const l of [...new Set(state.sensors.map(s=>s.location))])$('location').add(new Option(l,l));
    sensors();
    if(!meta.load) throw new Error('A massa ainda não foi carregada.');
    $('start').value=datetime(meta.load.start);$('end').value=datetime(meta.load.end);
    $('reading-id').value=Math.min(500001,meta.load.records);state.load=meta.load;
    $('dataset-info').textContent=`Massa sintética determinística · ${n(meta.load.records)} leituras · ${n(meta.load.sensors)} sensores · seed ${meta.load.seed} · Intervalo de 5 minutos · Horários em UTC`;
    await Promise.all([refresh(),lookup(),results()]);
  }catch(e){$('connection').textContent='Conexão não concluída';error(e.message);}
}
document.querySelectorAll('[data-source]').forEach(button=>button.addEventListener('click',()=>{state.source=button.dataset.source;document.querySelectorAll('[data-source]').forEach(b=>b.setAttribute('aria-pressed',String(b===button)));refresh();}));
$('location').addEventListener('change',()=>{sensors();refresh();});
$('sensor').addEventListener('change',refresh);
$('apply').addEventListener('click',refresh);$('refresh').addEventListener('click',refresh);$('lookup').addEventListener('click',lookup);$('compare-op').addEventListener('change',()=>{$('reading-id').disabled=$('compare-op').value!=='point';lookup();});
sectionSpy();
init();
