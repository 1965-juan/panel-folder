/* ---------- Traspasos de tiendas: lo que el almacén pide a las tiendas y cómo llega ---------- */
const TR_N = { T1: 'Tienda 1', T2: 'Tienda 2', T3: 'Tienda Logipaper' };
const trH = h => h >= 24 ? `<b style="color:#b00020">⏰ hace ${Math.floor(h / 24)} día(s)</b>` : `<span class="muted">hace ${h < 1 ? 'menos de 1 h' : Math.round(h) + ' h'}</span>`;
const trQ = n => (+n || 0).toLocaleString('es-ES', { maximumFractionDigits: 2 });
const trPara = r => r.destino === 'directo' ? `🚚 directo a <b>${escH(r.para)}</b>` : r.destino === 'repartidor' ? `🚚 lo recoge el repartidor · ${escH(r.para)}` : `🏬 para el almacén · ${escH(r.para)}`;

async function trOpen() {
  if (typeof acCompCarga === 'function') acCompCarga();   // revisión de stock de las tiendas (antes en el Panel AC)
  trEncargos();
  let DR = document.getElementById('tr-difrec');
  if (!DR) { DR = document.createElement('div'); DR.id = 'tr-difrec'; DR.hidden = true; DR.style.cssText = 'margin:0 0 12px;padding:10px 12px;border-radius:10px;background:#fff3df;border-left:4px solid #f39200'; const v = document.getElementById('v-tr'); v.insertBefore(DR, v.firstChild); }
  if (typeof difRecPinta === 'function') difRecPinta(DR, trOpen);
  trPrepBox();
  const B = $('#tr-l');
  B.innerHTML = '<p class="muted">Cargando…</p>';
  let D; try { D = await api('/api/traspasos/almacen'); } catch (e) { B.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  const alm = D.es_almacen;
  const tabla = (rs, opts) => `<table class="co-t"><thead><tr>${opts.ck ? '<th></th>' : ''}<th>Tienda</th><th>Artículo</th><th class="num">Cant.</th><th>Para</th><th>Cuándo</th>${opts.acc ? '<th></th>' : ''}</tr></thead><tbody>
    ${rs.map(r => `<tr data-id="${r.id}">${opts.ck ? `<td><input type="checkbox" class="tr-ck" ${alm ? '' : 'disabled'}></td>` : ''}
      <td><b>${escH(TR_N[r.tienda] || r.tienda)}</b></td><td>${r.ref ? `[${escH(r.ref)}] ` : ''}${escH(r.producto)}${r.aviso ? `<br><small style="color:#b00020">⚠️ ${escH(r.aviso)}</small>` : ''}</td>
      <td class="num"><b>${trQ(r.estado === 'preparado' ? r.qty_prep : r.qty)}</b>${r.estado === 'preparado' && r.qty_prep < r.qty ? `<small class="muted"> de ${trQ(r.qty)}</small>` : ''}</td>
      <td>${trPara(r)}</td><td>${trH(r.horas)}</td>${opts.acc ? `<td>${opts.acc(r)}</td>` : ''}</tr>`).join('')}</tbody></table>`;
  const listos = D.listos.filter(r => !(r.destino === 'directo' && r.para_tipo !== 'cliente'));
  const aTienda = D.listos.filter(r => r.destino === 'directo' && r.para_tipo !== 'cliente');
  let h = '';
  // avisos
  if (D.avisos.length) h += `<div class="tr-b" style="border:2px solid #b00020;border-radius:12px;padding:10px 12px;margin-bottom:12px;background:#fff5f5">
    <h3 style="margin:0 0 6px">⚠️ Las tiendas no tienen todo lo pedido (${D.avisos.length})</h3>
    <p class="muted" style="margin:0 0 6px">El stock ya se movió al pedirlo, pero la tienda no tenía todo. <b>Quitar del almacén</b> descuenta del almacén lo que no ha llegado. Si además quieres dejar bien la tienda, pon cuántas tienen de verdad y pulsa <b>Corregir tienda</b>. Si no hace falta nada, <b>Cerrar aviso</b>. Lo directo ya se sirvió: corrígelo en su pedido.</p>
    ${tabla(D.avisos, { acc: r => alm ? `${r.destino === 'almacen' && r.qty > (r.qty_prep || 0) ? `<button class="btn" data-av="${r.id}" data-x="ac">Quitar del almacén ${trQ(r.qty - (r.qty_prep || 0))}</button> ` : ''}<input type="number" min="0" step="any" class="tr-real" placeholder="stock real tienda" style="width:110px"> <button class="btn ghost" data-av="${r.id}" data-x="fix">Corregir tienda</button> <button class="lnk" data-av="${r.id}" data-x="cerrar">Cerrar aviso</button>` : '<span class="muted">lo corrige almacén</span>' })}</div>`;
  // listos para recoger
  h += `<div class="tr-b" style="border:1px solid #e4e1da;border-radius:12px;padding:10px 12px;margin-bottom:12px;background:#fff">
    <h3 style="margin:0 0 6px">✅ Preparado en las tiendas: recoger y comprobar (${listos.length})</h3>
    <p class="muted" style="margin:0 0 6px">El stock ya se movió al pedirlo. Cuando llegue al almacén (o el repartidor lo entregue si es directo a cliente), marcadlo y pulsad <b>📥 Recibido / entregado</b>: es solo la comprobación de que ha llegado.${alm ? '' : ' <b>Solo lo puede marcar el usuario almacén.</b>'}</p>
    ${listos.length ? tabla(listos, { ck: true }) + (alm ? `<p style="margin:8px 0 0"><button class="btn" id="tr-rec">📥 Recibido en almacén / entregado</button> <button class="lnk" id="tr-todos">marcar todo</button></p>` : '') : '<p class="empty">Nada preparado ahora mismo</p>'}</div>`;
  // pendientes de preparar
  h += `<div class="tr-b" style="border:1px solid #e4e1da;border-radius:12px;padding:10px 12px;margin-bottom:12px;background:#fff">
    <h3 style="margin:0 0 6px">⏳ Pedido a las tiendas (stock ya movido), pendiente de que lo preparen (${D.pendientes.length})</h3>
    ${D.pendientes.length ? tabla(D.pendientes, { acc: r => `<button class="lnk" data-an="${r.id}">anular</button>` }) : '<p class="empty">No hay nada pendiente</p>'}</div>`;
  if (aTienda.length) h += `<div class="tr-b" style="border:1px solid #e4e1da;border-radius:12px;padding:10px 12px;margin-bottom:12px;background:#fff">
    <h3 style="margin:0 0 6px">🚚 Directo de tienda a tienda: lo da por recibido la tienda que lo recibe (${aTienda.length})</h3>${tabla(aTienda, {})}</div>`;
  if (D.hechos.length) h += `<details style="margin-bottom:12px"><summary class="muted">📋 Hecho en los últimos 3 días (${D.hechos.length})</summary>${tabla(D.hechos.slice().reverse(), { acc: r => `<small class="muted">${escH(r.estado)} · ${escH(r.picking || '')}</small>` })}</details>`;
  if (D.telefonos) h += `<details id="tr-cfg"><summary class="muted">⚙️ Avisos a las tiendas por Telegram (solo administrador)</summary><div style="display:grid;gap:8px;max-width:560px;margin-top:8px">
    <small class="muted">1) Cada tienda y el almacén abren en su móvil el bot de Telegram del panel y le escriben «hola». 2) Pulsa <b>Buscar chats</b> y elige el de cada uno. 3) <b>Guardar</b> y <b>Probar</b>. Telegram es gratis y no tiene límites. Si alguno no tiene Telegram, se le puede poner su móvil para WhatsApp.</small>
    <button class="btn ghost" id="tr-tgb" style="justify-self:start">🔎 Buscar chats que han escrito al bot</button>
    ${['T1', 'T2', 'T3', 'AC'].map(k => `<div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap"><b style="width:130px">${k === 'AC' ? 'Almacén' : TR_N[k]}</b>
      <select class="tr-tg" data-k="${k}" style="min-width:200px"><option value="">— sin Telegram —</option>${D.telegram[k] ? `<option value="${escH(D.telegram[k])}" selected>chat ${escH(D.telegram[k])}</option>` : ''}</select>
      <input class="tr-tel" data-k="${k}" value="${escH(D.telefonos[k] || '')}" placeholder="o móvil WhatsApp" style="width:130px">
      <button class="lnk" data-pr="${k}">probar</button></div>`).join('')}
    <label>Plantilla de WhatsApp (solo si se usa WhatsApp) <input id="tr-pl" value="${escH(D.plantilla || '')}" placeholder="nombre de la plantilla aprobada"></label>
    <button class="btn" id="tr-gcfg" style="justify-self:start">Guardar</button></div></details>`;
  B.innerHTML = h;
  trMoverBox(); trIcBox();
  // acciones
  const rec = $('#tr-rec');
  if (rec) rec.onclick = async () => {
    const ids = [...B.querySelectorAll('.tr-ck:checked')].map(c => +c.closest('tr').dataset.id);
    if (!ids.length) return alertBox('Marca lo que ha llegado');
    if (!confirm(`¿Dar por recibido/entregado ${ids.length} línea(s)? (El stock ya se movió al pedirlo: esto es solo la comprobación.)`)) return;
    rec.disabled = true; rec.textContent = 'Guardando…';
    try { await jpost('/api/traspasos/recibir', { ids }); alertBox('✅ Comprobado'); trOpen(); trContador(); }
    catch (e) { alertBox(e.message); rec.disabled = false; rec.textContent = '📥 Recibido en almacén / entregado'; }
  };
  const td = $('#tr-todos'); if (td) td.onclick = () => B.querySelectorAll('.tr-ck').forEach(c => c.checked = true);
  B.querySelectorAll('[data-an]').forEach(a => a.onclick = async () => { if (!confirm('¿Anular esta petición? El material vuelve al stock de la tienda y se le avisa.')) return;
    try { const r = await jpost('/api/traspasos/anular', { id: +a.dataset.an }); alertBox('↩️ Anulado: vuelve a la tienda con ' + r.documento); trOpen(); } catch (e) { alertBox(e.message); } });
  B.querySelectorAll('[data-av]').forEach(a => a.onclick = async () => {
    const real = a.dataset.x === 'fix' ? a.closest('tr').querySelector('.tr-real').value : null;
    if (a.dataset.x === 'fix' && real === '') return alertBox('Pon cuántas hay de verdad en la tienda');
    if (a.dataset.x === 'ac' && !confirm('¿Quitar del stock del almacén lo que la tienda no tenía?')) return;
    try { const r = await jpost('/api/traspasos/aviso', { id: +a.dataset.av, stock_real: real, quitar_ac: a.dataset.x === 'ac' }); alertBox('✅ ' + r.nota); trOpen(); trContador(); } catch (e) { alertBox(e.message); }
  });
  const g = $('#tr-gcfg'); if (g) g.onclick = async () => {
    const telefonos = {}, telegram = {};
    B.querySelectorAll('.tr-tel').forEach(i => telefonos[i.dataset.k] = i.value.trim());
    B.querySelectorAll('.tr-tg').forEach(i => telegram[i.dataset.k] = i.value);
    try { await jpost('/api/traspasos/config', { telefonos, telegram, plantilla: $('#tr-pl').value }); alertBox('Guardado'); } catch (e) { alertBox(e.message); }
  };
  const tgb = $('#tr-tgb'); if (tgb) tgb.onclick = async () => {
    try { const ch = await api('/api/wa/telegram/buscar');
      if (!ch.length) return alertBox('Nadie ha escrito todavía al bot. Que cada tienda le escriba «hola» desde Telegram y vuelve a buscar.');
      B.querySelectorAll('.tr-tg').forEach(sel => { const v = sel.value;
        sel.innerHTML = '<option value="">— sin Telegram —</option>' + ch.map(c => `<option value="${c.id}">${escH(c.nombre)}</option>`).join('');
        if (v && !ch.some(c => String(c.id) === v)) sel.insertAdjacentHTML('beforeend', `<option value="${escH(v)}">chat ${escH(v)}</option>`);
        sel.value = v; });
      alertBox(`${ch.length} chat(s) encontrados: elige el de cada tienda y pulsa Guardar.`);
    } catch (e) { alertBox(e.message); }
  };
  B.querySelectorAll('[data-pr]').forEach(a => a.onclick = async () => { try { await jpost('/api/traspasos/prueba', { destino: a.dataset.pr }); alertBox('Enviado (guarda antes si has cambiado algo)'); } catch (e) { alertBox(e.message); } });
}

// ---------- en «Mi tienda» ----------
async function tiTraspasos() {
  const B = $('#ti-tras'); if (!B) return;
  let D; try { D = await api(`/api/traspasos/tienda?t=${TI ? TI.tienda : ''}`); } catch (e) { B.hidden = true; return; }
  const P = D.preparar || [], L = D.llega || [];
  B.hidden = !P.length && !L.length;
  if (B.hidden) { B.innerHTML = ''; return; }
  let h = '';
  if (P.length) h += `<h3>📦 Te piden preparar (${P.length})</h3>
    <p class="muted ti-ay">El almacén se lleva esto de vuestra tienda (ya está descontado de vuestro stock). Cogedlo, comprobad la cantidad (si tenéis menos, cambiad el número; si no tenéis, poned 0) y pulsad <b>Listo para recoger</b>: se avisa al almacén. Dejadlo apartado con la hoja para el repartidor. <b>No lo vendáis.</b></p>
    <table class="co-t ti-t"><thead><tr><th>Artículo</th><th class="num">Piden</th><th class="num">Preparado</th><th>Para</th><th></th></tr></thead><tbody>
    ${P.map(r => `<tr data-id="${r.id}"><td>${r.ref ? `<b>[${escH(r.ref)}]</b> ` : ''}${escH(r.producto)}</td><td class="num"><b>${trQ(r.qty)}</b></td>
      <td class="num"><input type="number" min="0" max="${r.qty}" step="any" class="tp-q" value="${r.qty}" style="width:70px"></td><td>${trPara(r)}</td><td>${trH(r.horas)}</td></tr>`).join('')}</tbody></table>
    <p><button class="ac-go" id="tp-ok">✅ Listo para recoger</button> <button class="lnk" id="tp-hoja">🖨 Hoja para el repartidor</button></p>`;
  if (L.length) h += `<h3>🚚 Os llega directo de otra tienda (${L.length})</h3>
    <p class="muted ti-ay">Ya está en vuestro stock. Cuando el repartidor os lo dé, comprobad que es para vosotros y que está todo, y pulsad <b>Recibido</b>.</p>
    <table class="co-t ti-t"><tbody>${L.map(r => `<tr data-id="${r.id}"><td><input type="checkbox" class="tl-ck" checked></td><td>${r.ref ? `<b>[${escH(r.ref)}]</b> ` : ''}${escH(r.producto)}</td>
      <td class="num"><b>${trQ(r.qty_prep)}</b></td><td>de ${escH(TR_N[r.tienda] || r.tienda)}</td></tr>`).join('')}</tbody></table>
    <p><button class="ac-go" id="tl-ok">📥 Recibido</button></p>`;
  B.innerHTML = h;
  const ok = $('#tp-ok'); if (ok) ok.onclick = async () => {
    const lineas = [...B.querySelectorAll('tr[data-id] .tp-q')].map(i => ({ id: +i.closest('tr').dataset.id, qty: i.value === '' ? 0 : +i.value }));
    const ceros = lineas.filter(l => !l.qty).length;
    if (!confirm(`¿Está todo preparado y apartado?${ceros ? `\n\n${ceros} línea(s) a 0: se avisa al almacén de que no las tenéis.` : ''}`)) return;
    ok.disabled = true;
    try { const r = await jpost('/api/traspasos/preparado', { t: TI ? TI.tienda : '', lineas }); alertBox(`✅ Avisado al almacén${r.avisos ? ` · ${r.avisos} aviso(s) de que falta algo` : ''}`); tiTraspasos(); trContador(); }
    catch (e) { alertBox(e.message); ok.disabled = false; }
  };
  const hj = $('#tp-hoja'); if (hj) hj.onclick = () => {
    const w = window.open('', '_blank');
    w.document.write(`<html><head><title>Para el repartidor</title><style>body{font:14px Arial;margin:20px}td,th{border-bottom:1px solid #ccc;padding:6px;text-align:left}table{border-collapse:collapse;width:100%}h2{margin:0 0 4px}</style></head><body>
      <h2>📦 ${escH(TR_N[D.tienda] || D.tienda)} → recoger</h2><p>${new Date().toLocaleString('es-ES')}</p><table><tr><th>Ref.</th><th>Artículo</th><th>Cant.</th><th>Para</th></tr>
      ${P.map(r => `<tr><td>${escH(r.ref || '')}</td><td>${escH(r.producto)}</td><td><b>${trQ(B.querySelector(`tr[data-id="${r.id}"] .tp-q`).value)}</b></td><td>${r.destino === 'directo' ? 'DIRECTO a ' + escH(r.para) : r.destino === 'repartidor' ? 'REPARTIDOR · ' + escH(r.para) : 'ALMACÉN'}</td></tr>`).join('')}</table>
      <script>print()<\/script></body></html>`); w.document.close();
  };
  const tl = $('#tl-ok'); if (tl) tl.onclick = async () => {
    const ids = [...B.querySelectorAll('.tl-ck:checked')].map(c => +c.closest('tr').dataset.id);
    if (!ids.length) return;
    tl.disabled = true;
    try { await jpost('/api/traspasos/recibido_tienda', { t: TI ? TI.tienda : '', ids }); alertBox('✅ Comprobado, gracias'); tiTraspasos(); trContador(); }
    catch (e) { alertBox(e.message); tl.disabled = false; }
  };
}

// aviso rojo en el menú (Mi tienda / Traspasos tiendas)
async function trContador() {
  let dif = 0;
  const nac = document.querySelector('a[data-v="ac"]');
  if (nac && !nac.hidden && !(typeof YO !== 'undefined' && YO && YO.tienda)) {   // almacén / administración: diferencias de las tiendas por revisar
    try { dif = (await api('/api/tienda/recepciones/diferencias?dias=15')).filter(r => !r.revisado).length; } catch (e) { }
    const b = $('#nb-ac'); if (b) { b.textContent = dif; b.hidden = !dif; }
  }
  try { const r = await api('/api/traspasos/contador');
    const b = $('#nb-tr'); if (b) { b.textContent = r.n + dif; b.hidden = !(r.n + dif); }
    const t = $('#nb-ti'); if (t) { t.textContent = r.n; t.hidden = !r.n; } } catch (e) { }
}
setTimeout(trContador, 3000); setInterval(trContador, 120000);


// 📦 encargos de las tiendas ya servidos y sin entregar al cliente (para almacén y para facturar)
async function trEncargos() {
  const cont = document.getElementById('v-tr'); if (!cont) return;
  let B = document.getElementById('tr-enc');
  if (!B) { B = document.createElement('div'); B.id = 'tr-enc'; const rev = document.getElementById('ac-rev'); cont.insertBefore(B, rev ? rev.nextSibling : cont.firstChild); }
  let L; try { L = await api('/api/tienda/llegados_todos'); } catch (e) { B.innerHTML = ''; return; }
  B.innerHTML = L.length ? `<details open style="margin:0 0 12px;padding:8px 12px;border-radius:10px;background:#f3f7ff;border-left:4px solid #1d4ed8">
    <summary style="cursor:pointer;font-weight:700">📦 Encargos de tiendas servidos y sin entregar al cliente (${L.length})</summary>
    <small class="muted">Hasta que la tienda los marca entregados o sube el albarán firmado. Ojo al facturar: el cliente aún no lo tiene.</small>
    <table class="co-t" style="margin-top:6px"><thead><tr><th>Tienda</th><th>Pedido</th><th>Cliente</th><th>Cómo</th><th>Salió</th><th>Avisos</th></tr></thead><tbody>
    ${L.map(x => `<tr><td>${escH(x.tienda_nombre)}</td><td><b>${escH(x.ref)}</b></td><td>${escH(x.cliente)}</td>
      <td>${x.directo ? '🚚 reparto · <b style="color:#b00020">sin albarán firmado</b>' : '🏬 recoger en tienda'}</td>
      <td>${coDate(x.llego.slice(0, 10))}</td><td>${x.directo ? '—' : x.avisos.length ? '✔ ' + x.avisos.length : '<span style="color:#b00020">sin avisar</span>'}</td></tr>`).join('')}
    </tbody></table></details>` : '';
}


// ── 🔀 Mover material entre tiendas por decisión nuestra (Marta / almacén): el stock cambia al momento y se avisa a las dos tiendas ──
const TR_S = { AC: 'Almacén central', T1: 'Tienda 1', T2: 'Tienda 2', T3: 'Tienda 3 / VP' };
let TRM = { de: 'T1', a: 'T2', lineas: [] };
function trMoverBox() {
  const v = document.getElementById('v-tr'); if (!v) return;
  let M = document.getElementById('tr-mov');
  if (!M) { M = document.createElement('details'); M.id = 'tr-mov'; M.open = true; M.style.cssText = 'margin:0 0 12px;padding:10px 12px;border-radius:12px;background:#f4fbf6;border-left:5px solid #16a34a'; v.insertBefore(M, v.firstChild); }
  const sel = (id, val) => `<select id="${id}">${Object.entries(TR_S).map(([k, n]) => `<option value="${k}" ${k === val ? 'selected' : ''}>${n}</option>`).join('')}</select>`;
  M.innerHTML = `<summary style="cursor:pointer;font-weight:700">🔀 Mover material entre tiendas</summary>
    <p class="muted" style="margin:6px 0">Busca el artículo, mira su stock en cada sitio y añade lo que quieras mover. Al pulsar <b>Mover</b> el stock cambia ya; la tienda que lo da recibe el aviso para prepararlo (con hoja para imprimir) y la que lo recibe, lo que le va a llegar. Entre Distriplus y Logipaper no se hace albarán: se factura a fin de mes a coste + 5 %.</p>
    <div class="tb-barra"><label>De ${sel('trm-de', TRM.de)}</label><label>A ${sel('trm-a', TRM.a)}</label>
      <input id="trm-q" type="search" placeholder="Buscar artículo (nombre, código o EAN)" style="flex:1" autocomplete="off"></div>
    <div id="trm-r"></div>
    <div id="trm-l"></div>`;
  $('#trm-de').onchange = e => { TRM.de = e.target.value; trmLista(); }; $('#trm-a').onchange = e => { TRM.a = e.target.value; trmLista(); };
  let t; $('#trm-q').oninput = e => { clearTimeout(t); t = setTimeout(() => trmBuscar(e.target.value), 300); };
  $('#trm-q').onkeydown = e => { if (e.key === 'Enter') { clearTimeout(t); trmBuscar(e.target.value, true); } };
  trmLista();
}
async function trmBuscar(q, enter) {
  const R = $('#trm-r'); if ((q || '').trim().length < 2) { R.innerHTML = ''; return; }
  let L; try { L = await api('/api/traspasos/buscar?q=' + encodeURIComponent(q.trim())); } catch (e) { R.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  if (!L.length) { R.innerHTML = '<p class="muted">No encuentro ese artículo</p>'; return; }
  R.innerHTML = `<table class="co-t"><thead><tr><th>Artículo</th>${Object.values(TR_S).map(n => `<th class="num">${n}</th>`).join('')}<th>Mover</th></tr></thead><tbody>
    ${L.map((p, i) => `<tr><td>${p.ref ? `<b>[${escH(p.ref)}]</b> ` : ''}${escH(p.nombre.replace(/^\[[^\]]*\]\s*/, ''))}${p.ean ? `<br><small class="muted">${escH(p.ean)}</small>` : ''}</td>
      ${Object.keys(TR_S).map(k => `<td class="num" style="${k === TRM.de ? 'font-weight:700' : ''}">${trQ(p.stock[k])}</td>`).join('')}
      <td style="white-space:nowrap"><input type="number" min="0" step="any" class="trm-n" data-i="${i}" style="width:64px" placeholder="cant."> <button class="btn" data-add="${i}">+ añadir</button></td></tr>`).join('')}</tbody></table>`;
  const add = i => { const p = L[i], n = +R.querySelector(`.trm-n[data-i="${i}"]`).value; if (!(n > 0)) return alertBox('Pon la cantidad');
    if (n > (p.stock[TRM.de] || 0) && !confirm(`En ${TR_S[TRM.de]} solo constan ${trQ(p.stock[TRM.de])}. ¿Mover ${n} igualmente?`)) return;
    const ya = TRM.lineas.find(l => l.product_id === p.id); if (ya) ya.qty += n; else TRM.lineas.push({ product_id: p.id, producto: p.nombre, ref: p.ref, qty: n });
    R.innerHTML = ''; $('#trm-q').value = ''; $('#trm-q').focus(); trmLista(); };
  R.querySelectorAll('[data-add]').forEach(b => b.onclick = () => add(+b.dataset.add));
  R.querySelectorAll('.trm-n').forEach(inp => inp.onkeydown = e => { if (e.key === 'Enter') add(+inp.dataset.i); });
  if (enter && L.length === 1) { const n = R.querySelector('.trm-n'); n.value = 1; n.focus(); n.select(); }
}
function trmLista() {
  const D = $('#trm-l'); if (!D) return;
  if (!TRM.lineas.length) { D.innerHTML = ''; return; }
  D.innerHTML = `<h4 style="margin:10px 0 4px">${TR_S[TRM.de]} → ${TR_S[TRM.a]} · ${TRM.lineas.length} artículo(s)</h4>
    <table class="co-t"><tbody>${TRM.lineas.map((l, i) => `<tr><td>${l.ref ? `<b>[${escH(l.ref)}]</b> ` : ''}${escH(l.producto.replace(/^\[[^\]]*\]\s*/, ''))}</td><td class="num"><b>${trQ(l.qty)}</b></td><td><button class="lnk" data-q="${i}">quitar</button></td></tr>`).join('')}</tbody></table>
    <p><button class="ac-go" id="trm-ok">🔀 Mover ya</button> <button class="lnk" id="trm-x">vaciar</button></p>`;
  D.querySelectorAll('[data-q]').forEach(b => b.onclick = () => { TRM.lineas.splice(+b.dataset.q, 1); trmLista(); });
  $('#trm-x').onclick = () => { TRM.lineas = []; trmLista(); };
  $('#trm-ok').onclick = async () => {
    if (TRM.de === TRM.a) return alertBox('El origen y el destino son el mismo sitio');
    if (!confirm(`¿Mover ${TRM.lineas.length} artículo(s) de ${TR_S[TRM.de]} a ${TR_S[TRM.a]}? El stock cambia ya y se avisa a las tiendas.`)) return;
    const b = $('#trm-ok'); b.disabled = true; b.textContent = 'Moviendo…';
    try { const r = await jpost('/api/traspasos/mover', { de: TRM.de, a: TRM.a, lineas: TRM.lineas }); alertBox('✅ Movido: ' + (r.documentos || []).join(', ')); TRM.lineas = []; trOpen(); }
    catch (e) { alertBox(e.message); b.disabled = false; b.textContent = '🔀 Mover ya'; }
  };
}

// ── 🧾 Factura mensual entre empresas (solo administración) ──
async function trIcBox() {
  if (typeof ADMIN === 'undefined' || !ADMIN) return;
  const v = document.getElementById('v-tr'); if (!v) return;
  let I = document.getElementById('tr-ic');
  if (!I) { I = document.createElement('details'); I.id = 'tr-ic'; I.style.cssText = 'margin:0 0 12px;padding:10px 12px;border-radius:12px;background:#fff;border:1px solid #e4e1da'; v.appendChild(I); }
  const mes = I.dataset.mes || new Date().toISOString().slice(0, 7);
  let D; try { D = await api('/api/traspasos/ic?mes=' + mes); } catch (e) { I.innerHTML = ''; return; }
  const abierto = I.open;
  I.innerHTML = `<summary style="cursor:pointer;font-weight:700">🧾 Factura mensual entre empresas (coste + 5 %)</summary>
    <div class="tb-barra" style="margin-top:6px"><label>Mes <input type="month" id="tric-m" value="${mes}"></label></div>
    ${D.grupos.length ? `<table class="co-t"><thead><tr><th>De → a</th><th class="num">Líneas</th><th class="num">Base (coste + 5 %)</th><th class="num">Sin facturar</th><th>Facturas</th><th></th></tr></thead><tbody>
      ${D.grupos.map(g => `<tr><td><b>${escH(g.de)} → ${escH(g.a)}</b></td><td class="num">${g.lineas}</td><td class="num">${eur(g.base)}</td><td class="num">${eur(g.pendiente)}</td>
        <td><small>${g.facturas.map(escH).join(', ') || '—'}</small></td><td>${g.pendiente > 0 ? `<button class="btn" data-f="${g.de_emp}-${g.a_emp}">Crear factura (borrador)</button>` : ''}</td></tr>`).join('')}</tbody></table>`
      : '<p class="muted">Nada pasado entre Distriplus y Logipaper este mes.</p>'}
    <p class="muted" style="margin:6px 0 0">La factura sale en borrador en Odoo con fecha del último día del mes, agrupada por artículo: revísala y valídala.</p>`;
  I.open = abierto;
  $('#tric-m').onchange = e => { I.dataset.mes = e.target.value; I.open = true; trIcBox(); };
  I.querySelectorAll('[data-f]').forEach(b => b.onclick = async () => { const [de, a] = b.dataset.f.split('-').map(Number);
    if (!confirm('¿Crear la factura del mes en borrador?')) return; b.disabled = true;
    try { const r = await jpost('/api/traspasos/ic/facturar', { de_emp: de, a_emp: a, mes }); alertBox(`Factura ${r.factura || ''} creada en borrador (${eur(r.base)} + IVA, ${r.lineas} artículos)`); I.open = true; trIcBox(); }
    catch (e) { alertBox(e.message); b.disabled = false; } });
}

// ── 📦 Lo validado para cada tienda que aún no han confirmado: el almacén lo puede corregir si no tenía algo ──
async function trPrepBox() {
  const v = document.getElementById('v-tr'); if (!v) return;
  let B = document.getElementById('tr-prep');
  if (!B) { B = document.createElement('details'); B.id = 'tr-prep'; B.style.cssText = 'margin:0 0 12px;padding:10px 12px;border-radius:10px;background:#eef6ff;border-left:4px solid #1a73e8';
    const dr = document.getElementById('tr-difrec'); v.insertBefore(B, dr ? dr.nextSibling : v.firstChild); }
  let L; try { L = await api('/api/tienda/preparados'); } catch (e) { B.hidden = true; return; }
  B.hidden = false;
  const abierto = B.open;
  const n = L.filter(p => p.id).length;
  const tiendas = ['T1', 'T2', 'T3'];
  B.innerHTML = `<summary style="cursor:pointer"><b>📦 Validado para las tiendas, pendiente de que lo confirmen</b> · ${n} reposiciones <span class="muted">(si no tenías algo o la cantidad, corrígelo aquí antes de que llegue)</span></summary>
    ${tiendas.map(t => { const ps = L.filter(p => p.tienda === t && p.id); const err = L.find(p => p.tienda === t && p.error);
      return `<h4 style="margin:10px 0 4px">${escH(TR_N[t])} <small class="muted">(${ps.length})</small></h4>${err ? `<p class="err">${escH(err.error)}</p>` : ''}
      ${ps.length ? ps.map(p => `<div class="card" style="padding:8px 10px;margin:6px 0" data-p="${p.id}" data-t="${t}">
        <div style="display:flex;justify-content:space-between;gap:6px;flex-wrap:wrap"><div><b>${escH(p.ref)}</b> · <small class="muted">validado ${p.fecha ? new Date(p.fecha.replace(' ', 'T') + ':00Z').toLocaleString('es-ES', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : ''}</small>${p.corregido ? ' <span class="bdg b-warn">corregido</span>' : ''}</div>
          ${p.editable ? `<div><button class="ac-go" data-g="${p.id}">💾 Guardar cambios</button> <button class="lnk del" data-x="${p.id}">🗑 no se envía nada</button></div>` : '<small class="muted">Logipaper: se corrige en Odoo, en el albarán a Logipaper</small>'}</div>
        <table class="co-t" style="margin-top:4px"><tbody>${p.lineas.map(l => `<tr><td>${escH(l.articulo)}</td><td style="width:150px;text-align:right">${p.editable
          ? `<input type="number" min="0" step="any" value="${+l.enviado}" data-prod="${l.product_id}" data-orig="${+l.enviado}" style="width:70px"> <button class="lnk del" data-q0="${l.product_id}" title="Quitar">✕</button>`
          : `<b>${trQ(l.enviado)}</b>`}</td></tr>`).join('')}</tbody></table></div>`).join('') : '<p class="muted" style="margin:0">Nada pendiente.</p>'}`; }).join('')}`;
  B.open = abierto;
  B.querySelectorAll('[data-q0]').forEach(x => x.onclick = () => { const i = x.parentElement.querySelector('input'); i.value = 0; i.style.background = '#ffe4e4'; });
  B.querySelectorAll('input[data-prod]').forEach(i => i.oninput = () => i.style.background = (+i.value !== +i.dataset.orig) ? '#fff3c4' : '');
  const guardar = async (card, todo0) => {
    const cant = {}; card.querySelectorAll('input[data-prod]').forEach(i => { const q = todo0 ? 0 : +i.value; if (q !== +i.dataset.orig) cant[i.dataset.prod] = q; });
    if (!Object.keys(cant).length) return alertBox('No has cambiado nada');
    const txt = [...card.querySelectorAll('input[data-prod]')].filter(i => cant[i.dataset.prod] !== undefined).map(i => `• ${i.closest('tr').firstChild.textContent}: ${i.dataset.orig} → ${cant[i.dataset.prod]}`).join('\n');
    if (!confirm(`¿Corregir lo que se manda a ${TR_N[card.dataset.t]}?\n${txt}\n\nLo que no se manda vuelve al stock del almacén y la tienda verá la cantidad corregida.`)) return;
    try { const r = await jpost('/api/tienda/preparados/corregir', { t: card.dataset.t, picking_id: +card.dataset.p, cantidades: cant });
      alertBox(`Corregido (${r.cambios} artículo/s)` + (r.ajuste.length ? ` · ajuste ${r.ajuste.join(', ')}` : '')); B.open = true; trPrepBox(); }
    catch (e) { alertBox(e.message); } };
  B.querySelectorAll('[data-g]').forEach(b => b.onclick = () => guardar(b.closest('[data-p]'), false));
  B.querySelectorAll('[data-x]').forEach(b => b.onclick = () => guardar(b.closest('[data-p]'), true));
}
