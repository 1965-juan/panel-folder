/* ---------- Panel comercial (Marta): resumen de stocks y cajas, vendidos por tienda y estadística de un artículo ---------- */
let CM_T = 'resumen', CM_V = null, CM_ORD = { k: 'importe', asc: false };
const CM_TN = { AC: 'Almacén', T1: 'Tienda 1', T2: 'Tienda 2', T3: 'Tienda 3' };
const cmQ = n => (+n || 0).toLocaleString('es-ES', { maximumFractionDigits: 2 });

function cmOpen() {
  const B = $('#cm');
  { const cj = document.getElementById('cj'); if (cj && cj.closest('#cm')) document.getElementById('v-cj').appendChild(cj);   // se devuelven a su sitio antes de repintar
    const ci = document.getElementById('ci'); if (ci && ci.closest('#cm')) document.getElementById('v-ci').appendChild(ci); }
  B.innerHTML = `<div class="wa-tabs sg-tabs">${[['resumen', '📊 Resumen'], ['cajas', '💶 Cajas de tiendas'], ['cierres', '🧾 Cierres de caja del día'], ['vendidos', '🧾 Vendidos por tienda'], ['articulo', '🔎 Estadística de un artículo']]
    .map(([k, n]) => `<button data-t="${k}" class="${CM_T === k ? 'on' : ''}">${n}</button>`).join('')}</div><div id="cm-b"></div>`;
  B.querySelectorAll('[data-t]').forEach(b => b.onclick = () => { CM_T = b.dataset.t; cmOpen(); });
  ({ resumen: cmResumen, cajas: cmCajas, cierres: cmCierres, vendidos: cmVendidos, articulo: cmArticulo })[CM_T]();
}

function cmCajas() {   // la pantalla de Cajas de tiendas, dentro de Comercial
  const cj = document.getElementById('cj'); if (!cj) return;
  $('#cm-b').appendChild(cj); cjOpen();
}

function cmCierres() {   // los cierres de caja del día, dentro de Comercial
  const ci = document.getElementById('ci'); if (!ci) return;
  $('#cm-b').appendChild(ci); cieOpen();
}

async function cmResumen() {
  const B = $('#cm-b'); B.innerHTML = '<p class="muted">Cargando…</p>';
  let D; try { D = await api('/api/comercial/resumen'); } catch (e) { B.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  B.innerHTML = `<h3 style="margin:10px 0 6px">📦 Stock en almacenes y tiendas</h3>
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:10px">
    ${Object.entries(D.stock).map(([k, s]) => `<div class="card" style="padding:12px"><b>${escH(s.nombre)}</b>
      <div style="font-size:24px;font-weight:700;margin:4px 0">${eur(s.valor)} <small class="muted" style="font-size:12px">a coste</small></div>
      <small class="muted">${cmQ(s.unidades)} uds. · ${cmQ(s.articulos)} artículos con stock${s.sin_coste ? ` · ${s.sin_coste} sin coste` : ''}</small>
      ${s.negativos ? `<br><button class="lnk" data-neg="${k}" style="color:#b00020;padding:0">⚠️ ${s.negativos} en negativo (${eur(s.valor_neg)}) → ver y regularizar</button>` : ''}</div>`).join('')}</div>
    <div id="cm-neg"></div>
    <h3 style="margin:18px 0 6px">💶 Cajas de las tiendas</h3>
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px">
    ${D.cajas.map(c => `<div class="card" style="padding:12px"><b>${escH(c.tienda)}</b> ${c.abierta ? '<small style="color:#2e7d32">● abierta</small>' : '<small class="muted">cerrada</small>'}
      ${c.abierta ? `<div style="margin:4px 0">Vendido hoy: <b>${eur(c.ventas_hoy)}</b> · efectivo ahora: <b>${eur(c.efectivo_ahora)}</b></div>` : ''}
      <table class="co-t" style="margin-top:6px"><thead><tr><th>Cierre</th><th class="num">Contado</th><th class="num">Debería</th><th class="num">Dif.</th></tr></thead><tbody>
      ${c.cierres.map(x => { const d = Math.round((x.contado - x.teorico) * 100) / 100;
        return `<tr><td><small>${x.cerrada ? x.cerrada.slice(8, 10) + '/' + x.cerrada.slice(5, 7) + ' ' + x.cerrada.slice(11, 16) : ''}</small></td><td class="num">${eur(x.contado)}</td><td class="num">${eur(x.teorico)}</td>
          <td class="num" style="color:${Math.abs(d) >= 1 ? '#b00020' : '#2e7d32'}">${d ? eur(d) : '✓'}</td></tr>`; }).join('')}</tbody></table></div>`).join('')}</div>`;
  B.querySelectorAll('[data-neg]').forEach(b => b.onclick = () => cmNegativos(b.dataset.neg));
}

// ⚠️ Artículos en negativo de un sitio: regularizar a mano o pedir a las tiendas que los recuenten
async function cmNegativos(sitio) {
  const W = $('#cm-neg'); W.innerHTML = '<p class="muted">Buscando los artículos en negativo…</p>'; W.scrollIntoView({ behavior: 'smooth', block: 'start' });
  let D; try { D = await api('/api/comercial/negativos?sitio=' + sitio); } catch (e) { W.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  const sitios = ['AC', 'T1', 'T2', 'T3'];
  const tienda = sitio !== 'AC';
  W.innerHTML = `<div class="card" style="padding:12px;margin-top:12px;border-left:4px solid #b00020">
    <div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap;align-items:center"><h3 style="margin:0">⚠️ En negativo en ${escH(D.nombre)} (${D.lineas.length})</h3>
      <div><button class="ac-go" id="cmn-regm">✔️ Regularizar los marcados</button> ${tienda ? `<span style="display:inline-flex;gap:6px;align-items:center;border:1px solid #ddd;border-radius:8px;padding:3px 8px">🔍 Pedir recuento a: ${['T1', 'T2', 'T3'].map(t => `<label><input type="checkbox" class="cmn-t" value="${t}" ${t === sitio ? 'checked' : ''}> ${CM_TN[t]}</label>`).join(' ')} <button class="btn" id="cmn-rec">Pedir</button></span> ` : ''}<button class="lnk" id="cmn-x">✕ cerrar</button></div></div>
    <p class="muted" style="margin:4px 0 8px">Marca los artículos, escribe el stock real (vacío = 0) y pulsa <b>Regularizar los marcados</b>${tienda ? ', o marca los artículos y pide a las 3 tiendas que los cuenten: lo veréis en el Panel AC → Revisión de stock y desde ahí se pone el stock real' : ''}.</p>
    <div style="overflow:auto"><table class="co-t"><thead><tr><th><input type="checkbox" id="cmn-all"></th><th style="text-align:left">Artículo</th>${sitios.map(x => `<th class="num">${CM_TN[x]}</th>`).join('')}<th class="num">Coste</th><th>Stock real</th><th></th></tr></thead>
    <tbody>${D.lineas.map(l => `<tr data-p="${l.product_id}"><td>${l.recontando ? '⏳' : `<input type="checkbox" class="cmn-c">`}</td>
      <td style="text-align:left">${escH(l.nombre)}${l.recontando ? ' <small class="bdg b-warn">recontando</small>' : ''}</td>
      ${sitios.map(x => { const q = (l.stock || {})[x] || 0; return `<td class="num" style="${x === sitio ? 'font-weight:700;color:#b00020' : q < 0 ? 'color:#b00020' : ''}">${cmQ(q)}</td>`; }).join('')}
      <td class="num">${eur(l.coste)}</td><td><input type="number" min="0" step="any" placeholder="0" style="width:70px" class="cmn-q"></td>
      <td><button class="btn" data-reg="${l.product_id}">Regularizar</button></td></tr>`).join('') || `<tr><td colspan="9" class="muted">Ya no hay nada en negativo.</td></tr>`}</tbody></table></div></div>`;
  $('#cmn-x').onclick = () => W.innerHTML = '';
  W.querySelectorAll('[data-reg]').forEach(b => b.onclick = async () => {
    const tr = b.closest('tr'), q = tr.querySelector('.cmn-q').value || 0, n = tr.children[1].textContent.trim();
    if (!confirm(`¿Poner ${q} unidades de «${n}» en ${D.nombre}? Se ajusta el stock en Odoo.`)) return;
    b.disabled = true;
    try { await jpost('/api/comercial/regularizar', { sitio, product_id: +b.dataset.reg, cantidad: q }); tr.remove(); }
    catch (e) { alertBox(e.message); b.disabled = false; } });
  $('#cmn-all').onchange = e => W.querySelectorAll('.cmn-c').forEach(c => c.checked = e.target.checked);
  W.querySelectorAll('.cmn-q').forEach(i => i.oninput = () => { const c = i.closest('tr').querySelector('.cmn-c'); if (c) c.checked = true; });
  $('#cmn-regm').onclick = async () => {
    const trs = [...W.querySelectorAll('.cmn-c:checked')].map(c => c.closest('tr')).filter(tr => tr.style.opacity !== '0.4');
    if (!trs.length) return alertBox('Marca los artículos que quieres regularizar');
    if (!confirm(`¿Regularizar ${trs.length} artículo(s) en ${D.nombre}? Los que estén vacíos se ponen a 0.`)) return;
    let ok = 0, mal = [];
    for (const tr of trs) { const b = tr.querySelector('[data-reg]');
      try { await jpost('/api/comercial/regularizar', { sitio, product_id: +tr.dataset.p, cantidad: tr.querySelector('.cmn-q').value || 0 }); tr.style.opacity = .4; b.textContent = '✓ hecho'; b.disabled = true; ok++; }
      catch (e) { mal.push(tr.children[1].textContent.trim() + ': ' + e.message); } }
    alertBox(`✅ ${ok} regularizado(s)` + (mal.length ? `\n⚠️ ${mal.join('\n')}` : ''));
    cmNegativos(sitio);   // se vuelve a cargar: lo regularizado desaparece de la lista
  };
  if (tienda) {
    $('#cmn-rec').onclick = async () => {
      const ls = [...W.querySelectorAll('.cmn-c:checked')].map(c => { const tr = c.closest('tr'); const l = D.lineas.find(x => x.product_id === +tr.dataset.p);
        return { product_id: l.product_id, nombre: l.nombre, codigo: l.codigo, origen: 'Negativos ' + D.nombre, stock: { 34: l.stock.T1 || 0, 40: l.stock.T2 || 0, 46: l.stock.T3 || 0 } }; });
      if (!ls.length) return alertBox('Marca los artículos que quieres que recuenten');
      const ts = [...W.querySelectorAll('.cmn-t:checked')].map(c => c.value);
      if (!ts.length) return alertBox('Marca a qué tienda(s) se lo pides');
      if (!confirm(`¿Pedir a ${ts.map(t => CM_TN[t]).join(', ')} que cuenten ${ls.length} artículo(s)? Les llega a su panel y por Telegram.`)) return;
      try { const r = await jpost('/api/comprobar/pedir', { lineas: ls, tiendas: ts }); alertBox(`✅ Pedido: ${r.pedidas} artículo(s)` + (r.ya_estaban ? ` · ${r.ya_estaban} ya se estaban contando` : '')); cmNegativos(sitio); }
      catch (e) { alertBox(e.message); } };
  }
}

async function cmVendidos() {
  const B = $('#cm-b'), hoy = new Date().toISOString().slice(0, 10);
  const f = CM_V ? CM_V.filtros : { desde: hoy, hasta: hoy, tienda: '', q: '' };
  B.innerHTML = `<div class="tb-barra" style="margin-top:8px"><label>Desde <input type="date" id="cm-d" value="${f.desde}"></label><label>Hasta <input type="date" id="cm-h" value="${f.hasta}"></label>
    <select id="cm-t"><option value="">Todas las tiendas</option>${Object.entries(CM_TN).map(([k, n]) => `<option value="${k}" ${f.tienda === k ? 'selected' : ''}>${n}</option>`).join('')}</select>
    <button class="ac-go" id="cm-go">Ver</button><input id="cm-q" type="search" placeholder="Filtrar por artículo o familia" value="${escH(f.q)}" style="flex:1"><button class="btn ghost" id="cm-xls">⬇️ Excel</button></div><div id="cm-r"></div>`;
  const carga = async () => {
    const fl = { desde: $('#cm-d').value, hasta: $('#cm-h').value || $('#cm-d').value, tienda: $('#cm-t').value, q: $('#cm-q').value };
    $('#cm-r').innerHTML = '<p class="muted">Cargando…</p>';
    try { const D = await api(`/api/comercial/vendidos?desde=${fl.desde}&hasta=${fl.hasta}&tienda=${fl.tienda}`); CM_V = { filtros: fl, D }; cmVPinta(); }
    catch (e) { $('#cm-r').innerHTML = `<p class="err">${escH(e.message)}</p>`; }
  };
  $('#cm-go').onclick = carga;
  $('#cm-q').oninput = () => { if (CM_V) { CM_V.filtros.q = $('#cm-q').value; cmVPinta(); } };
  $('#cm-xls').onclick = () => {
    if (!CM_V) return alertBox('Primero pulsa Ver');
    const L = cmVFiltra(), ts = CM_V.D.tiendas;
    const csv = [['Ref', 'Artículo', 'Familia', 'Unidades', ...ts.map(t => CM_TN[t] || t), 'Tickets', 'Importe sin IVA'].join(';'),
      ...L.map(x => [x.ref, '"' + x.nombre.replace(/"/g, '""') + '"', x.familia, cmQ(x.qty), ...ts.map(t => cmQ(x.por[t] || 0)), x.tickets, String(x.importe).replace('.', ',')].join(';'))].join('\n');
    const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob(['\ufeff' + csv], { type: 'text/csv' })); a.download = `vendidos_${CM_V.filtros.desde}_${CM_V.filtros.hasta}.csv`; a.click();
  };
  if (CM_V) cmVPinta(); else carga();
}
function cmVFiltra() {
  const q = (CM_V.filtros.q || '').toLowerCase().trim(), k = CM_ORD.k;
  const L = CM_V.D.lineas.filter(x => !q || (x.nombre + ' ' + x.ref + ' ' + x.familia).toLowerCase().includes(q));
  const val = x => k === 'nombre' || k === 'familia' ? (x[k] || '').toLowerCase() : k.startsWith('por_') ? (x.por[k.slice(4)] || 0) : x[k];
  return L.sort((a, b) => { const va = val(a), vb = val(b); return (va > vb ? 1 : va < vb ? -1 : 0) * (CM_ORD.asc ? 1 : -1); });
}
function cmVPinta() {
  const R = $('#cm-r'), D = CM_V.D, ts = D.tiendas, L = cmVFiltra();
  const th = (k, n, num) => `<th class="${num ? 'num' : ''}" data-o="${k}" style="cursor:pointer">${n}${CM_ORD.k === k ? (CM_ORD.asc ? ' ▲' : ' ▼') : ''}</th>`;
  const tot = L.reduce((a, x) => a + x.importe, 0), uds = L.reduce((a, x) => a + x.qty, 0);
  R.innerHTML = `<p class="muted" style="margin:6px 0">${L.length} artículos · ${cmQ(uds)} unidades · <b>${eur(tot)}</b> sin IVA · del ${D.desde.split('-').reverse().join('/')} al ${D.hasta.split('-').reverse().join('/')}. Pulsa en una columna para ordenar.</p>
    <table class="co-t"><thead><tr>${th('nombre', 'Artículo')}${th('familia', 'Familia')}${th('qty', 'Uds.', 1)}${ts.map(t => th('por_' + t, CM_TN[t] || t, 1)).join('')}${th('tickets', 'Tickets', 1)}${th('importe', 'Importe', 1)}</tr></thead><tbody>
    ${L.slice(0, 1500).map(x => `<tr><td>${x.ref ? `<b>[${escH(x.ref)}]</b> ` : ''}${escH(x.nombre.replace(/^\[[^\]]*\]\s*/, ''))} <button class="lnk" data-a="${x.id}" title="Estadística">📈</button></td><td><small>${escH(x.familia)}</small></td>
      <td class="num"><b>${cmQ(x.qty)}</b></td>${ts.map(t => `<td class="num">${x.por[t] ? cmQ(x.por[t]) : ''}</td>`).join('')}<td class="num">${x.tickets}</td><td class="num">${eur(x.importe)}</td></tr>`).join('')}</tbody></table>`;
  R.querySelectorAll('[data-o]').forEach(h => h.onclick = () => { const k = h.dataset.o; CM_ORD = { k, asc: CM_ORD.k === k ? !CM_ORD.asc : (k === 'nombre' || k === 'familia') }; cmVPinta(); });
  R.querySelectorAll('[data-a]').forEach(b => b.onclick = () => { CM_T = 'articulo'; cmOpen(); cmArtVer(+b.dataset.a); });
}

function cmArticulo() {
  const B = $('#cm-b');
  B.innerHTML = `<div class="tb-barra" style="margin-top:8px"><input id="cm-aq" type="search" placeholder="Buscar artículo (nombre, código o EAN)" style="flex:1" autocomplete="off"></div><div id="cm-al"></div><div id="cm-av"></div>`;
  let t; $('#cm-aq').oninput = e => { clearTimeout(t); t = setTimeout(async () => {
    const q = e.target.value.trim(); if (q.length < 2) { $('#cm-al').innerHTML = ''; return; }
    let L = []; try { L = await api('/api/comercial/articulo?q=' + encodeURIComponent(q)); } catch (_) {}
    $('#cm-al').innerHTML = L.map(p => `<button class="btn ghost" style="margin:2px" data-p="${p.id}">${escH(p.nombre)}</button>`).join('') || '<p class="muted">No encuentro ese artículo</p>';
    $('#cm-al').querySelectorAll('[data-p]').forEach(b => b.onclick = () => { $('#cm-al').innerHTML = ''; cmArtVer(+b.dataset.p); });
  }, 300); };
}
async function cmArtVer(id) {
  const V = $('#cm-av'); V.innerHTML = '<p class="muted">Cargando…</p>';
  let D; try { D = await api('/api/comercial/articulo?id=' + id); } catch (e) { V.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  const p = D.producto, max = Math.max(1, ...D.meses.map(m => m.tiendas + m.clientes));
  const MES = ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'];
  V.innerHTML = `<h3 style="margin:12px 0 2px">${escH(p.nombre)}</h3>
    <p class="muted" style="margin:0 0 10px">${p.ref ? 'Ref. ' + escH(p.ref) + ' · ' : ''}${p.ean ? 'EAN ' + escH(p.ean) + ' · ' : ''}${escH(p.familia)} · PVP ${eur(p.pvp)}${D.ultima_venta ? ' · última venta en tienda ' + D.ultima_venta.split('-').reverse().join('/') : ' · sin ventas en tienda'}</p>
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:8px">
      ${Object.entries(D.stock).map(([k, q]) => `<div class="card" style="padding:10px"><small class="muted">Stock ${CM_TN[k]}</small><div style="font-size:20px;font-weight:700;${q < 0 ? 'color:#b00020' : ''}">${cmQ(q)}</div>
        <small class="muted">vendido 12 meses: ${cmQ(D.por_tienda[k] || 0)}</small></div>`).join('')}</div>
    <h4 style="margin:14px 0 4px">Ventas por mes (últimos 12 meses)</h4>
    ${D.meses.length ? `<table class="co-t"><thead><tr><th>Mes</th><th class="num">En tiendas</th><th class="num">A clientes (pedidos)</th><th class="num">Importe</th><th style="width:40%"></th></tr></thead><tbody>
      ${D.meses.map(m => `<tr><td>${MES[+m.mes.slice(5, 7) - 1]} ${m.mes.slice(2, 4)}</td><td class="num">${cmQ(m.tiendas)}</td><td class="num">${cmQ(m.clientes)}</td><td class="num">${eur(m.importe)}</td>
        <td><div style="display:flex;height:10px"><div style="width:${m.tiendas / max * 100}%;background:#4A2991"></div><div style="width:${m.clientes / max * 100}%;background:#f39200"></div></div></td></tr>`).join('')}</tbody></table>
      <small class="muted"><span style="color:#4A2991">■</span> tiendas · <span style="color:#f39200">■</span> pedidos de clientes</small>` : '<p class="muted">Sin ventas en los últimos 12 meses.</p>'}`;
}
