/* ---------- Panel AC ---------- */
let AC = null, ACF = 'todos', ACV = 'todos', ACSEL = {}, ACADD = null;
const acNum = n => (Math.round((n || 0) * 100) / 100).toLocaleString('es-ES');
function acLocs() { return (AC.locations || []); }
function acAvail(l) { return acLocs().filter(x => !x.read_only).reduce((a, x) => a + Math.max(0, l.stock_by_loc[String(x.id)] || 0), 0); }
function acCat(l) {
  if (l.pending_print_docs) return 'imprimir';
  const a = acAvail(l);
  if (a >= l.qty_pending && l.qty_pending > 0) return 'stock';
  if (l.prov_requested) return 'prov';
  return a > 0 ? 'falta' : 'sin';
}
const AC_FILTROS = [['todos', 'Todos'], ['stock', 'Se puede servir'], ['falta', 'Falta stock'], ['sin', 'Sin stock'], ['prov', 'Pedido a prov.'], ['imprimir', 'Pend. imprimir']];
const AC_CAT = { stock: ['Stock', 'b-ok'], falta: ['Falta stock', 'b-warn'], sin: ['Sin stock', 'b-bad'], prov: ['Ped. prov.', 'b-prov'], imprimir: ['Pend. imprimir', 'b-prov'] };
function acGroups() {
  const g = [];
  // los pedidos a LOGIPAPER son la reposición de la Tienda Logipaper (otra empresa: por detrás es una venta Distriplus → Logipaper): se ven como una tienda más
  (AC.orders || []).forEach(o => { const tl = /logipaper/i.test(o.partner_name || ''); g.push({ tipo: 'cliente', tl, id: o.order_id, ref: o.order_name, nombre: tl ? 'Tienda Logipaper' : o.partner_name, fecha: o.date, o, lines: o.lines }); });
  (AC.reposicion || []).forEach(p => g.push({ tipo: 'reposicion', id: p.picking_id, ref: p.picking_name, nombre: p.store_name, fecha: p.date, o: p, lines: p.lines.map(l => ({ ...l, line_id: l.move_id })) }));
  return g;
}
function acPass(g, l) {
  if (ACF === 'todos') return true;
  if (ACF === 'stock' && g.tipo === 'cliente') return g.lines.every(x => acCat(x) === 'stock');   // clientes: solo pedidos completos
  return acCat(l) === ACF;
}
function acMatch(g, l, q) {
  if (!q) return true;
  return [g.ref, g.nombre, g.o.ref_cliente, l.product_name, l.product_code, l.product_barcode].some(t => String(t || '').toLowerCase().includes(q));
}
// tienda de cada pedido de reposición, para los botones T1 / T2 / TL
function acTienda(n) {
  n = String(n || '').toLowerCase();
  if (/tienda ?1\b|^t1/.test(n)) return 'T1';
  if (/tienda ?2\b|^t2/.test(n)) return 'T2';
  if (/logipaper|tienda ?3\b|^t3|^vp/.test(n)) return 'TL';
  if (/almac/.test(n)) return 'AC';
  return '';
}
// pedidos que nos hace Logipaper (cliente LOGIPAPER): van con las tiendas, en TL, no con los clientes
const acEsTL = g => g.tipo === 'reposicion' ? acTienda(g.nombre) === 'TL' : /logipaper/i.test(g.nombre || '');
const acEsCli = g => g.tipo === 'cliente' && !/logipaper/i.test(g.nombre || '');
function acChips() {
  const gs = acGroups(), cnt = {};
  AC_FILTROS.forEach(([k]) => cnt[k] = 0);
  gs.forEach(g => g.lines.forEach(l => { cnt.todos++; if (acPass({ ...g }, l) || true) { const c = acCat(l); cnt[c] = (cnt[c] || 0) + 1; } }));
  cnt.stock = gs.reduce((a, g) => a + (g.tipo === 'cliente' ? (g.lines.every(x => acCat(x) === 'stock') ? g.lines.length : 0) : g.lines.filter(x => acCat(x) === 'stock').length), 0);
  $('#ac-f').innerHTML = AC_FILTROS.map(([k, t]) => `<button data-f="${k}" class="${ACF === k ? 'on' : ''}">${t} (${cnt[k] || 0})</button>`).join('');
  $('#ac-f').querySelectorAll('button').forEach(b => b.onclick = () => { ACF = b.dataset.f; acRender(); });
  const nc = (AC.orders || []).length, nt = (AC.reposicion || []).length;
  const gsAll = acGroups(), nTi = k => k === 'TL' ? gsAll.filter(acEsTL).length : (AC.reposicion || []).filter(p => acTienda(p.store_name) === k).length;
  const ncli = gsAll.filter(acEsCli).length;
  $('#ac-ver').innerHTML = '<span class="muted">Ver:</span>' + [['todos', `Todos (${nc + nt})`], ['cliente', `Clientes (${ncli})`], ['AC', `Almacén (${nTi('AC')})`],
    ['T1', `T1 (${nTi('T1')})`], ['T2', `T2 (${nTi('T2')})`], ['TL', `TL (${nTi('TL')})`]]
    .map(([k, t]) => `<button data-v="${k}" class="${ACV === k ? 'on' : ''}">${t}</button>`).join('');
  $('#ac-ver').querySelectorAll('button').forEach(b => b.onclick = () => { ACV = b.dataset.v; acRender(); });
}
function acSelCount() { return Object.values(ACSEL).filter(s => Object.values(s.t).some(v => v > 0)).length; }
function acRender() {
  acChips();
  const q = $('#ac-q').value.trim().toLowerCase(), box = $('#ac-list'), locs = acLocs();
  const ncol = 7 + locs.length;
  box.innerHTML = `<table class="act"><colgroup><col class="c-ck"><col class="c-art"><col class="c-n"><col class="c-n"><col class="c-n"><col class="c-est">
    ${locs.map(x => `<col class="c-loc">`).join('')}<col class="c-acc"></colgroup>
    <thead><tr><th></th><th class="l">Artículo</th><th>Pedido</th><th>Entreg.</th><th>Pend.</th><th>Estado</th>
    ${locs.map(x => `<th class="${x.read_only ? 'ro' : ''}${x.is_central ? ' cen' : ''}" title="${escH(x.name)}">${escH(x.code)}</th>`).join('')}<th></th></tr></thead><tbody></tbody></table>`;
  const tb = box.querySelector('tbody');
  let n = 0;
  acGroups().forEach(g => {
    if (ACV === 'TL') { if (!acEsTL(g)) return; }
    else if (['T1', 'T2', 'AC'].includes(ACV)) { if (g.tipo !== 'reposicion' || acTienda(g.nombre) !== ACV) return; }
    else if (ACV === 'cliente') { if (!acEsCli(g)) return; }
    else if (ACV !== 'todos' && g.tipo !== ACV) return;
    const lines = g.lines.filter(l => acPass(g, l) && acMatch(g, l, q));
    if (!lines.length) return;
    n++;
    const o = g.o, h = document.createElement('tr'); h.className = 'ord ' + (g.tl ? 'reposicion' : g.tipo);
    const tags = g.tl ? '<span class="t-tie">Reposición tienda</span>' : g.tipo === 'cliente'
      ? `${o.delivery_label ? `<span class="t-del">${escH(o.delivery_label)}</span>` : ''}${!o.has_payment_term ? '<span class="t-bad">Sin condiciones de pago</span>' : ''}${o.ref_cliente ? `<span class="t-cli">👤 ${escH(o.ref_cliente)}</span>` : ''}`
      : '<span class="t-tie">Reposición tienda</span>';
    const odooHref = g.tipo === 'cliente' ? `${ODOO}/odoo/sale.order/${g.id}` : `${ODOO}/odoo/action-stock.action_picking_tree_all/${g.id}`;
    h.innerHTML = `<td colspan="${ncol}"><div class="ordin"><b>${escH(g.ref)}</b><span class="nm">${escH(g.nombre)}</span><span class="muted">${escH(g.fecha)}</span>${tags}
      <span class="muted">${g.lines.length} línea${g.lines.length > 1 ? 's' : ''}</span>
      ${acDocsDe(g).length ? `<span class="ac-pr">${acDocsDe(g).map(x => `<a class="lnk" data-pr="${x.id}" target="_blank" rel="noopener" href="${ODOO}/report/pdf/${encodeURIComponent(x.report_name)}/${x.id}">🖨 ${escH(x.name)}</a>`).join(' ')}<button class="lnk" data-oc title="Quitar del panel sin imprimir">✓ Ya impreso</button></span>` : ''}
      <span class="sp">${g.tipo === 'cliente' && !g.tl ? `<button class="lnk" data-pt title="El cliente pasará a pagarlo (y recogerlo) por una tienda">${AC_PT[g.id] ? '🏪 Paga en ' + escH(AC_PT[g.id]) : '🏪 Paga en tienda'}</button><button class="lnk" data-mail title="Mandar un correo al cliente con una consulta sobre este pedido">✉️ Correo al cliente</button>` : ''}<button class="lnk" data-add>+ Añadir artículo</button><button class="lnk" data-auto>Rellenar desde stock</button><a class="lnk" target="_blank" rel="noopener" href="${odooHref}">Abrir en Odoo</a></span></div></td>`;
    h.querySelector('[data-add]').onclick = () => acAddOpen(g);
    { const bm = h.querySelector('[data-mail]'); if (bm) bm.onclick = () => acCorreoCliente(g); }
    { const bp = h.querySelector('[data-pt]'); if (bp) bp.onclick = () => pagarEnTienda(g.id, g.ref, g.nombre, g.o && g.o.company_id ? g.o.company_id : 1, () => { acPtCarga().then(acRender); }); }
    h.querySelectorAll('[data-pr]').forEach(a => a.addEventListener('click', () => setTimeout(() => acImpreso([+a.dataset.pr]), 300)));
    const oc = h.querySelector('[data-oc]'); if (oc) oc.onclick = () => acImpreso(acDocsDe(g).map(x => x.id));
    h.querySelector('[data-auto]').onclick = () => { lines.forEach(l => acAuto(g, l)); acRender(); };
    tb.appendChild(h);
    lines.forEach((l, i) => tb.appendChild(acLine(g, l, locs, i)));
  });
  if (!n) tb.insertAdjacentHTML('beforeend', `<tr><td colspan="${ncol}" class="empty" style="padding:14px">No hay nada con este filtro</td></tr>`);
  const c = acSelCount(); $('#ac-ok').disabled = !c; $('#ac-ok').textContent = c ? `✓ Validar selección (${c})` : '✓ Validar selección';
}
function acKey(g, l) { return g.tipo + ':' + l.line_id; }
// albaranes pendientes de imprimir de un pedido (los da el Panel AC de Odoo); al imprimirlos o marcarlos se quitan del panel
function acDocsDe(g) { const m = new Map(); g.lines.forEach(l => (l.pending_print_docs || []).forEach(x => m.set(x.id, x))); return [...m.values()]; }
async function acImpreso(ids) {
  const tiene = l => (l.pending_print_docs || []).some(x => ids.includes(x.id));
  const lineas = [], movimientos = [];
  (AC.orders || []).forEach(o => o.lines.forEach(l => { if (tiene(l)) lineas.push(l.line_id); }));
  (AC.reposicion || []).forEach(o => o.lines.forEach(l => { if (tiene(l)) movimientos.push(l.move_id); }));
  try { await jpost(`/api/ac/impreso?company=${company}`, { picking_ids: ids, lineas, movimientos }); } catch (e) { return alertBox(e.message); }
  const quita = o => { o.lines.forEach(l => { if (l.pending_print_docs) l.pending_print_docs = l.pending_print_docs.filter(x => !ids.includes(x.id)); });
    o.lines = o.lines.filter(l => l.qty_pending > 0 || (l.pending_print_docs || []).length); };
  (AC.orders || []).forEach(quita); (AC.reposicion || []).forEach(quita);
  AC.orders = AC.orders.filter(o => o.lines.length); AC.reposicion = AC.reposicion.filter(o => o.lines.length);
  acRender(); setTimeout(acLoad, 1500);
}
function acAuto(g, l) {
  let falta = l.qty_pending; const t = {};
  const locs = acLocs().filter(x => !x.read_only).sort((a, b) => (b.is_central - a.is_central) || ((a.vp ? 1 : 0) - (b.vp ? 1 : 0)));
  for (const x of locs) { if (falta <= 0) break; const s = Math.max(0, l.stock_by_loc[String(x.id)] || 0); const q = Math.min(s, falta); if (q > 0) { t[x.id] = q; falta -= q; } }
  if (Object.keys(t).length) ACSEL[acKey(g, l)] = { tipo: g.tipo, id: l.line_id, t };
}
function acLine(g, l, locs, i) {
  const r = document.createElement('tr');
  const k = acKey(g, l), sel = (ACSEL[k] || {}).t || {}, cat = acCat(l), [bt, bc] = AC_CAT[cat];
  r.className = 'ln ' + cat + (i % 2 ? ' odd' : '');
  r.innerHTML = `<td class="ckc"><input type="checkbox" class="ck" ${Object.values(sel).some(v => v > 0) ? 'checked' : ''}></td>
    <td class="art"></td>
    <td class="n qe" title="Pulsa para cambiar la cantidad"><b>${acNum(l.qty_ordered)}</b> <span class="ed">✎</span></td>
    <td class="n">${acNum(l.qty_delivered)}</td><td class="n pend">${acNum(l.qty_pending)}</td>
    <td class="est" title="Ver pedidos a proveedor y pedir"><span class="bdg ${bc}">${bt}</span>${((AC.pet || {})[k] || []).map(p => `<small class="oo" style="color:#4c1d70" title="${p.destino === 'directo' ? 'Directo' : 'Pasa por almacén'}">📦 ${acNum(p.qty)} ${p.estado === 'preparado' ? 'preparado en' : 'pedido a'} ${escH(p.tienda === 'T3' ? 'TL' : p.tienda)}</small>`).join('')}${l.qty_on_order ? `<small class="oo">${acNum(l.qty_on_order)} pedidas</small>` : ''}${l.qty_on_order_grupo && !l.qty_on_order && acCat(l) !== 'stock' ? `<small class="oo" title="Logipaper lo tiene en su pedido a Distriplus, pero no está pedido a ningún proveedor">⚠️ sin pedir a proveedor</small>` : ''}</td>
    ${locs.map(x => { const s = l.stock_by_loc[String(x.id)] || 0, max = Math.max(0, Math.min(s, l.qty_pending));
      return `<td class="loc ${x.read_only ? 'ro' : ''}${x.is_central ? ' cen' : ''}">
      <span data-fill="${x.id}" class="stk ${s > 0 ? (x.read_only ? 'vp' : 'si can') : 'no'}" title="Stock en ${escH(x.name)}${s > 0 && !x.read_only ? ' · pulsa para coger' : ''}">${acNum(s)}</span>
      ${x.read_only ? '<span class="hueco"></span>' : `<input type="number" min="0" step="any" data-loc="${x.id}" value="${sel[x.id] || 0}" ${s > 0 ? '' : 'disabled'}>`}</td>`; }).join('')}
    <td class="acts"><button class="prv" title="Pedir a proveedor">Prov.</button><button class="del" title="Quitar la línea">🗑</button><button class="val">Validar</button></td>`;
  // nombre limpio (sin «[referencia]» delante) y la referencia / código de barras debajo, en pequeño
  { const art = r.querySelector('.art'), ref = l.product_code || '', nm = String(l.product_name || '').replace(/^\[[^\]]*\]\s*/, '');
    art.textContent = nm;
    const sub = [ref, l.product_barcode && l.product_barcode !== ref ? l.product_barcode : ''].filter(Boolean).join(' · ');
    if (sub) { const s = document.createElement('small'); s.style.cssText = 'display:block;color:#3b3b3b;font-size:.9em;font-weight:600;line-height:1.2;overflow:hidden;text-overflow:ellipsis;white-space:nowrap'; s.textContent = sub; art.appendChild(s); } }
  acCompMarca(r, g, l, k);
  r.querySelector('.art').title = l.product_name + (l.product_barcode ? ' · ' + l.product_barcode : '');
  // revisado: lo marcan compras y el administrador; los demás lo ven
  const rv = (AC.revisados || {})[k], esCompras = window.YO && (YO.usuario === 'compras' || (YO.admin && !YO.viendo_como));
  const rb = document.createElement('span');
  rb.className = 'ac-rev' + (rv ? ' on' : '');
  rb.title = rv ? `Revisado por ${rv.quien === 'compras' ? 'compras' : 'administración'} el ${new Date(rv.cuando * 1000).toLocaleString('es-ES', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })}` : (esCompras ? 'Marcar como revisado' : 'Sin revisar por compras');
  rb.textContent = rv ? '✔' : (esCompras ? '○' : '');
  if (esCompras) rb.onclick = async e => { e.stopPropagation(); const on = !rv;
    try { await jpost('/api/ac/revisado', { clave: k, on }); AC.revisados = AC.revisados || {}; if (on) AC.revisados[k] = { quien: YO.usuario, cuando: Date.now() / 1000 }; else delete AC.revisados[k]; acRender(); }
    catch (er) { alertBox(er.message); } };
  if (rv || esCompras) r.querySelector('.art').prepend(rb);
  if (rv) r.classList.add('revisada');
  const save = () => {
    const t = {}; r.querySelectorAll('input[data-loc]').forEach(i => { const v = parseFloat(i.value); if (v > 0) t[i.dataset.loc] = v; });
    if (Object.keys(t).length) ACSEL[k] = { tipo: g.tipo, id: l.line_id, t }; else delete ACSEL[k];
    r.querySelector('.ck').checked = !!Object.keys(t).length;
    const c = acSelCount(); $('#ac-ok').disabled = !c; $('#ac-ok').textContent = c ? `✓ Validar selección (${c})` : '✓ Validar selección';
  };
  r.querySelectorAll('input[data-loc]').forEach(i => i.oninput = save);
  r.querySelectorAll('.stk.can').forEach(s => s.onclick = () => {
    const i = r.querySelector(`input[data-loc="${s.dataset.fill}"]`);
    const ya = [...r.querySelectorAll('input[data-loc]')].filter(x => x !== i).reduce((a, x) => a + (parseFloat(x.value) || 0), 0);
    i.value = Math.max(0, Math.min(parseFloat(s.textContent.replace(',', '.')) || 0, l.qty_pending - ya)); save();
  });
  r.querySelector('.ck').onchange = e => { if (e.target.checked) { acAuto(g, l); acRender(); } else { delete ACSEL[k]; acRender(); } };
  const qe = r.querySelector('.qe');
  qe.onclick = () => {
    if (qe.querySelector('input')) return;
    qe.innerHTML = `<input class="qin" type="number" min="0.01" step="any" value="${l.qty_ordered}">`;
    const inp = qe.querySelector('input'); inp.focus(); inp.select();
    let hecho = false;
    const guardar = async () => {
      if (hecho) return; hecho = true;
      const qty = parseFloat(String(inp.value).replace(',', '.'));
      if (!(qty > 0) || qty === l.qty_ordered) { if (qty <= 0) alertBox('Para quitar la línea usa la papelera'); return acRender(); }
      try { await jpost(`/api/ac/cantidad?company=${company}`, { tipo: g.tipo, id: l.line_id, qty }); acLoad(); } catch (e) { alertBox(e.message); acRender(); }
    };
    inp.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); guardar(); } else if (e.key === 'Escape') { hecho = true; acRender(); } };
    inp.onblur = guardar;
  };
  // Enter en una casilla de ubicación valida esa línea
  r.querySelectorAll('input[data-loc]').forEach(i => i.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); save(); if (ACSEL[k]) acValidar([k]); } }));
  r.querySelector('.est').onclick = r.querySelector('.prv').onclick = () => acProv(g, l);
  r.querySelector('.del').onclick = async () => {
    if (!await pregunta(`¿Quitar del pedido ${g.ref}?\n${l.product_name}`, '🗑 Quitar')) return;
    await acQuitarLinea(g, l); delete ACSEL[k]; acLoad();
  };
  { const a = document.createElement('div'); a.className = 'ac-lacc';
    a.innerHTML = '<button class="lnk" data-q title="Quitar esta línea del pedido">🗑 quitar</button> <button class="lnk" data-c title="No llega o no es el bueno: elegir otro artículo y quitar este">🔁 cambiar por otro</button>';
    a.querySelector('[data-q]').onclick = e => { e.stopPropagation(); r.querySelector('.del').click(); };
    a.querySelector('[data-c]').onclick = e => { e.stopPropagation(); acAddOpen(g, l); };
    r.querySelector('.art').appendChild(a); }
  r.querySelector('.val').onclick = () => { if (!ACSEL[k]) acAuto(g, l); if (!ACSEL[k]) return alertBox('No hay stock que coger para esta línea'); acValidar([k]); };
  return r;
}
// lo que se coge de una tienda (T1, T2, Logipaper) no mueve stock al momento: es una petición a la tienda, que lo prepara
function acElegirDestino(n) {
  return new Promise(res => {
    const d = document.createElement('div');
    d.style.cssText = 'position:fixed;inset:0;background:rgba(0,0,0,.35);z-index:9999;display:flex;align-items:center;justify-content:center';
    d.innerHTML = `<div style="background:#fff;border-radius:14px;padding:18px 20px;max-width:440px;font-size:15px">
      <b>📦 ${n} línea(s) se cogen de tiendas</b><p style="margin:8px 0 12px">Sale <b>ya</b> del stock de la tienda y entra en el almacén; a la tienda le llega el aviso para que lo prepare. ¿Cómo llega?</p>
      <div style="display:grid;gap:8px"><button class="btn" data-d="almacen">🏬 Pasa por el almacén (lo normal): el resto del pedido espera y, cuando llegue, sale todo en un albarán</button>
      <button class="btn ghost" data-d="directo">🚚 Directo: el repartidor lo recoge en la tienda; se sirve ya junto con el resto, en un albarán</button>
      <button class="lnk" data-d="">Cancelar</button></div></div>`;
    d.querySelectorAll('[data-d]').forEach(b => b.onclick = () => { d.remove(); res(b.dataset.d || null); });
    document.body.appendChild(d);
  });
}
async function acValidar(keys) {
  const cen = acLocs().find(x => x.is_central);
  // Odoo no deja validar pedidos de clientes sin condiciones de pago: se avisa antes, con el nombre del cliente
  const sinPago = [...new Set(keys.map(k => ACSEL[k]).filter(s => s && s.tipo === 'cliente')
    .flatMap(s => AC.orders.filter(o => o.lines.some(l => l.line_id === s.id) && !o.has_payment_term).map(o => `${o.order_name} · ${o.partner_name}`)))];
  if (sinPago.length) return alertBox('⚠️ No se puede validar: estos clientes no tienen condiciones de pago en su ficha de Odoo (contado, 30 días, recibo…). Pónselas y vuelve a validar:\n\n' + sinPago.join('\n'));
  // 1) lo de las tiendas -> peticiones
  const items = [];
  keys.forEach(k => { const s = ACSEL[k]; if (!s) return;
    const coll = s.tipo === 'cliente' ? AC.orders : AC.reposicion;
    let lin = null, ord = null;
    coll.forEach(o => o.lines.forEach(l => { if ((s.tipo === 'cliente' ? l.line_id : l.move_id) === s.id) { lin = l; ord = o; } }));
    Object.entries(s.t).forEach(([loc, q]) => { if (cen && +loc === cen.id || !(q > 0) || !lin) return;
      items.push({ k, loc: +loc, qty: q, tipo: s.tipo, id: s.id, product_id: lin.product_id, producto: lin.product_name, ref: lin.product_code || '',
        para: s.tipo === 'cliente' ? `${ord.order_name || ''} · ${ord.partner_name || 'Cliente'}` : `${ord.picking_name || ''} · ${ord.store_name || 'Tienda'}`,
        para_tienda: s.tipo === 'cliente' ? '' : acTienda(ord.store_name) }); });
  });
  // como antes: todo se valida de una vez en Odoo (un solo albarán); a las tiendas solo les llega el aviso de preparar lo suyo para el repartidor
  const vp = acLocs().find(x => x.vp);
  const body = { lineas: [], reposicion: [], vp: vp ? vp.id : 0, central: cen ? cen.id : 0 };
  keys.forEach(k => { const s = ACSEL[k]; if (s) (s.tipo === 'cliente' ? body.lineas : body.reposicion).push({ id: s.id, transfers: s.t }); });
  if (!body.lineas.length && !body.reposicion.length) return;
  // lo que se va a servir, agrupado por destino (tienda o cliente), para la hoja de reparto
  const hoja = {};
  keys.forEach(k => { const s = ACSEL[k]; if (!s) return; const q = Object.values(s.t).reduce((a, v) => a + v, 0); if (!q) return;
    const coll = s.tipo === 'cliente' ? AC.orders : AC.reposicion;
    coll.forEach(o => o.lines.forEach(l => { if ((s.tipo === 'cliente' ? l.line_id : l.move_id) === s.id) {
      // pedido de cliente hecho en una tienda («Traspaso a Tienda 2»): la mercancía va a esa tienda, así que sale en la hoja de reparto de la tienda
      const tras = s.tipo === 'cliente' && o.delivery_type === 'traspaso' ? (o.delivery_label || '').replace(/^Traspaso a\s*/i, '') : '';
      const dest = tras ? `${tras} · para ${o.partner_name || 'cliente'}` : s.tipo === 'cliente' ? (/logipaper/i.test(o.partner_name || '') ? 'Tienda Logipaper' : (o.partner_name || 'Cliente')) : (o.store_name || 'Tienda');
      (hoja[dest] = hoja[dest] || { tipo: s.tipo, tras: !!tras, refs: new Set(), lineas: [] }).refs.add(o.order_name || o.picking_name);
      hoja[dest].lineas.push({ codigo: l.product_code || '', ean: l.product_barcode || '', nombre: l.product_name, cant: q }); } })); });
  const b = $('#ac-ok'); b.disabled = true; b.textContent = 'Validando…';
  // la ventana de impresión se abre ya (con el clic) para que el navegador no la bloquee; se rellena al validar
  const wImp = (Object.keys(hoja).length) ? window.open('', '_blank') : null;
  if (wImp) wImp.document.write('<p style="font-family:Arial">Validando…</p>');
  try {
    const r = await jpost(`/api/ac/validar?company=${company}`, body);
    if (items.length) jpost('/api/traspasos/pedir', { items, solo_aviso: true, docs: (r.picking_names || []) }).catch(e => alertBox('Validado, pero el aviso a la tienda falló: ' + e.message));
    // los albaranes nuevos no se quedan en «pendiente de imprimir»: se imprime (o no) la hoja de reparto y ya está
    if ((r.documents || []).length) acImpreso(r.documents.map(x => x.id)).catch(() => {});
    window._acHoja = hoja;
    keys.forEach(k => {
      const s = ACSEL[k]; delete ACSEL[k]; if (!s) return;
      const q = Object.values(s.t).reduce((a, v) => a + v, 0);
      const coll = s.tipo === 'cliente' ? AC.orders : AC.reposicion;
      coll.forEach(o => o.lines.forEach(l => { if ((l.line_id || l.move_id) === s.id || l.move_id === s.id) { l.qty_delivered += q; l.qty_pending = Math.max(0, l.qty_pending - q); } }));
      coll.forEach(o => o.lines = o.lines.filter(l => l.qty_pending > 0));
    });
    AC.orders = AC.orders.filter(o => o.lines.length); AC.reposicion = AC.reposicion.filter(o => o.lines.length);
    acRender();
    const d = $('#ac-docs');
    d.innerHTML = `<b>✓ Validado.</b> ${r.picking_names.length ? 'Traspasos: ' + r.picking_names.map(escH).join(', ') : ''}
      ${Object.values(hoja).some(h => h.tipo !== 'cliente') ? '<button class="lnk" id="ac-hoja">🖨 volver a imprimir la hoja</button>' : ''}<button class="x2" onclick="this.parentNode.hidden=true">×</button>`;
    const bh = $('#ac-hoja'); if (bh) bh.onclick = () => acHojaReparto(Object.fromEntries(Object.entries(hoja).filter(([, h]) => h.tipo !== 'cliente')), r.picking_names || []);
    // tiendas: hoja de reparto unificada · clientes: su albarán de Odoo (como siempre)
    const hojaT = Object.fromEntries(Object.entries(hoja).filter(([, h]) => h.tipo !== 'cliente'));
    const hayTras = Object.values(hoja).some(h => h.tras);   // pedido de cliente hecho en tienda: albarán del cliente + traspaso a la tienda
    const docsCli = (r.documents || []).filter(x => x.type !== 'reposicion' && (!x.store || hayTras));
    const pdf = x => `${ODOO}/report/pdf/${encodeURIComponent(x.report_name)}/${x.id}`;
    let w = wImp;
    if (Object.keys(hojaT).length) { acHojaReparto(hojaT, r.picking_names || [], w); w = null; }
    if (w && docsCli.length > 1) {   // todos en un solo PDF (albarán del cliente y traspaso), en la ventana ya abierta: se imprime de una vez
      w.location.href = `${ODOO}/report/pdf/stock.report_deliveryslip/${docsCli.map(x => x.id).join(',')}`; w = null;
    } else docsCli.forEach(x => { if (w) { w.location.href = pdf(x); w = null; } else window.open(pdf(x), '_blank'); });
    if (w) w.close();
    if (docsCli.length) d.insertAdjacentHTML('beforeend', ' ' + docsCli.map(x => `<a class="lnk" target="_blank" rel="noopener" href="${pdf(x)}">🖨 ${escH(x.name)}</a>`).join(' '));
    d.hidden = false; clearTimeout(d._t); d._t = setTimeout(() => { d.hidden = true; }, 8000);
    acLoad();
  } catch (e) { if (wImp) wImp.close(); const d = $('#ac-docs'); if (d) { d.innerHTML = `<b style="color:#b00020">✗ No se ha validado:</b> ${escH(e.message)} <button class="x2" onclick="this.parentNode.hidden=true">×</button>`; d.hidden = false; clearTimeout(d._t); }
    b.disabled = false; b.textContent = 'Validar'; alertBox(e.message); acRender(); }
}
$('#ac-ok').onclick = () => acValidar(Object.keys(ACSEL));
let acT; $('#ac-q').oninput = () => { clearTimeout(acT); acT = setTimeout(acRender, 200); };
let acCargando = false;
async function acLoad() {
  if (acCargando) return; acCargando = true; $('#ac-list').classList.add('cargando');
  try { const d = await api(`/api/ac/datos?company=${company}`); AC = d; await acPtCarga();
    try { AC.pet = await api('/api/traspasos/abiertas'); } catch (e) { AC.pet = {}; }
    // VP (almacén de Logipaper) se puede usar como una tienda más: lo que se coja de ahí se hace venta de Logipaper a Distriplus
    (AC.locations || []).forEach(x => { if (x.read_only && /VP/i.test(x.code + ' ' + x.name)) { x.read_only = false; x.vp = true; x.name = x.name + ' · se hace venta Logipaper → Distriplus'; } });
    acRender(); } catch (e) { showErr(e.message); }
  acPendProv();
  difRecPinta($('#ac-difrec'), acLoad);
  acCargando = false; $('#ac-list').classList.remove('cargando');
}
async function acProv(g, l) {
  const box = $('#ac-prov-b'); $('#ac-prov-t').textContent = l.product_name; box.innerHTML = '<p class="muted">Cargando…</p>'; $('#ac-prov').hidden = false;
  try {
    const d = await api(`/api/ac/proveedor/${l.product_id}?company=${company}`), e = d.estado || {}, pv = d.proveedores || [];
    const falta = Math.max(1, (e.demand_total || l.qty_pending) - (e.total_on_order || 0));
    box.innerHTML = `<p><b>Lo necesitan:</b> ${acNum(e.demand_total)} (pedidos ${acNum(e.demand_orders)} · tiendas ${acNum(e.demand_repos)}) · <b>ya pedido:</b> ${acNum(e.total_on_order)}</p>
      <h4>Pedidos a proveedor en curso</h4>
      ${(e.po_lines || []).length ? `<table><thead><tr><th>Pedido</th><th>Proveedor</th><th>Estado</th><th>Pedido</th><th>Recibido</th><th>Pend.</th><th>Previsto</th></tr></thead><tbody>${e.po_lines.map(p => `<tr>
        <td><a target="_blank" rel="noopener" href="${ODOO}/odoo/purchase/${p.po_id}">${escH(p.po_name)}</a>${p.lineas > 1 ? ` <b style="color:#b00020" title="Este artículo está ${p.lineas} veces en el mismo pedido">⚠️ ${p.lineas} líneas</b>` : ''}</td><td>${escH(p.partner_name)}</td><td>${escH(p.state_label)}</td>
        <td>${acNum(p.qty_ordered)}</td><td>${acNum(p.qty_received)}</td><td><b>${acNum(p.qty_pending)}</b></td><td>${escH(p.date_planned || '')}</td></tr>`).join('')}</tbody></table>` : '<p class="muted">No hay nada pendiente de llegar de este artículo.</p>'}
      <h4>Pedir a proveedor</h4>
      ${pv.length ? `<div class="pv">${pv.map((p, i) => `<label><input type="radio" name="pv" value="${p.partner_id}" ${i ? '' : 'checked'}> ${escH(p.partner_name)} <b>${acNum(p.price)} ${escH(p.currency_symbol || '€')}</b></label>`).join('')}</div>
        <label class="qp">Cantidad <input id="ac-pq" type="number" min="1" step="any" value="${falta}"></label>
        <button id="ac-pgo" class="ac-go">Pedir</button>
        <p class="muted">Si ya hay un pedido en borrador a ese proveedor, se añade ahí.</p>` : '<p class="muted">Este artículo no tiene proveedores todavía.</p>'}
      <details class="ac-np" ${pv.length ? '' : 'open'}><summary>＋ Añadir otro proveedor</summary>
        <input id="ac-npq" placeholder="Buscar proveedor…" autocomplete="off"><div id="ac-nps"></div>
        <div id="ac-npf" hidden><b id="ac-npn"></b> · precio de compra <input id="ac-npp" type="number" min="0" step="0.01" placeholder="€" style="width:90px">
          <button class="ac-go" id="ac-npok">Añadir a la ficha</button></div></details>`;
    let npId = 0, npT;
    $('#ac-npq').oninput = () => { clearTimeout(npT); npT = setTimeout(async () => {
      const q = $('#ac-npq').value.trim(); if (q.length < 2) return $('#ac-nps').innerHTML = '';
      try { const r = await api(`/api/tablero/proveedores?q=${encodeURIComponent(q)}`);
        $('#ac-nps').innerHTML = r.map(p => `<a href="#" data-id="${p.id}">${escH(p.nombre)}</a>`).join('') || '<small class="muted">Nada</small>';
        $('#ac-nps').querySelectorAll('a').forEach(a => a.onclick = e => { e.preventDefault(); npId = +a.dataset.id; $('#ac-npn').textContent = a.textContent;
          $('#ac-npf').hidden = false; $('#ac-nps').innerHTML = ''; $('#ac-npp').focus(); });
      } catch (x) { $('#ac-nps').innerHTML = `<small class="err">${escH(x.message)}</small>`; } }, 300); };
    $('#ac-npok').onclick = async () => {
      if (!npId) return;
      try { await jpost(`/api/ac/proveedor_ficha?company=${company}`, { product_id: l.product_id, partner_id: npId, price: $('#ac-npp').value }); acProv(g, l); }
      catch (x) { alertBox(x.message); } };
    if ($('#ac-pgo')) $('#ac-pgo').onclick = async () => {
      const pid = box.querySelector('input[name=pv]:checked').value, qty = parseFloat($('#ac-pq').value);
      try { const r = await jpost(`/api/ac/pedir?company=${company}`, { product_id: l.product_id, partner_id: pid, qty, line_id: g.tipo === 'cliente' ? l.line_id : null });
        alertBox(r.is_new ? `Pedido de compra ${r.po_name} creado` : `Añadido al borrador ${r.po_name}`); $('#ac-prov').hidden = true; acLoad();
      } catch (x) { alertBox(x.message); }
    };
  } catch (x) { box.innerHTML = `<p class="err">${escH(x.message)}</p>`; }
}
$('#ac-prov-x').onclick = () => $('#ac-prov').hidden = true;
$('#ac-prov').onclick = e => { if (e.target.id === 'ac-prov') $('#ac-prov').hidden = true; };
async function acQuitarLinea(g, l) {
  try { if ((l.qty_delivered || 0) > 0) await jpost(`/api/ac/cantidad?company=${company}`, { tipo: g.tipo, id: l.line_id, qty: l.qty_delivered });
    else await jpost(`/api/ac/borrar?company=${company}`, { tipo: g.tipo, id: l.line_id }); return true; }
  catch (e) { alertBox(e.message); return false; }
}
let ACREP = null;   // línea que se cambia por otro artículo
function acAddOpen(g, rep) {
  ACADD = g; ACREP = rep || null;
  $('#ac-add-t').textContent = rep ? `Cambiar «${String(rep.product_name || '').replace(/^\[[^\]]*\]\s*/, '')}» por… (${g.ref})` : `Añadir artículo a ${g.ref} · ${g.nombre}`;
  $('#ac-add-q').value = ''; $('#ac-add-n').value = rep ? (rep.qty_pending || rep.qty_ordered || 1) : 1; $('#ac-add-r').innerHTML = '<p class="muted">Escribe al menos 2 letras o pasa el código de barras</p>';
  $('#ac-modal').hidden = false; setTimeout(() => $('#ac-add-q').focus(), 50);
}
$('#ac-add-x').onclick = () => $('#ac-modal').hidden = true;
$('#ac-modal').onclick = e => { if (e.target.id === 'ac-modal') $('#ac-modal').hidden = true; };
let acQ; $('#ac-add-q').oninput = () => { clearTimeout(acQ); acQ = setTimeout(async () => {
  const l = await api(`/api/ac/productos?company=${company}&q=${encodeURIComponent($('#ac-add-q').value)}`);
  const box = $('#ac-add-r'); box.innerHTML = l.length ? '' : '<p class="muted">No hay artículos con ese texto (no se crea ninguno nuevo)</p>';
  l.forEach(p => { const b = document.createElement('button'); b.className = 'ac-pick';
    b.innerHTML = `<span></span><b>${eur(p.lst_price)}</b>`; b.firstChild.textContent = p.display_name;
    b.onclick = async () => { try { await jpost(`/api/ac/anadir?company=${company}`, { tipo: ACADD.tipo, id: ACADD.id, product_id: p.id, qty: parseFloat($('#ac-add-n').value) || 1 }); if (ACREP) await acQuitarLinea(ACADD, ACREP); ACREP = null; $('#ac-modal').hidden = true; acLoad(); } catch (e) { alertBox(e.message); } };
    box.appendChild(b); });
}, 300); };

// Hoja de reparto: todo lo validado de una vez, una hoja por tienda / cliente (como el Panel AC de Odoo)
function acHojaReparto(hoja, traspasos, wYa) {
  const hoy = new Date().toLocaleString('es-ES', { dateStyle: 'short', timeStyle: 'short' });
  const pag = Object.entries(hoja).map(([dest, h]) => `<section><h1>${escH(dest)}</h1>
    <p class="m">${h.tipo === 'cliente' ? 'Pedido' : 'Reposición'}: ${[...h.refs].map(escH).join(', ')} · ${hoy}</p>
    <table><thead><tr><th>Ref.</th><th>Artículo</th><th>EAN</th><th class="n">Cant.</th><th class="c">✓</th></tr></thead><tbody>
    ${h.lineas.map(l => `<tr><td>${escH(l.codigo)}</td><td>${escH(l.nombre.replace(/^\[[^\]]*\]\s*/, ''))}</td><td>${escH(l.ean)}</td><td class="n"><b>${l.cant}</b></td><td class="c">☐</td></tr>`).join('')}
    </tbody></table><p class="t">${h.lineas.length} líneas · ${h.lineas.reduce((a, l) => a + l.cant, 0)} unidades</p>
    <p class="f">Preparado por: ______________ &nbsp;&nbsp; Recibido en ${escH(dest)}: ______________</p></section>`).join('');
  const w = wYa || window.open('', '_blank');
  if (!w) return alertBox('El navegador ha bloqueado la ventana: permite ventanas emergentes para el panel');
  w.document.open();
  w.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>Hoja de reparto</title><style>
    body{font-family:Arial,sans-serif;margin:16px;color:#111}section{page-break-after:always}section:last-child{page-break-after:auto}
    h1{font-size:20px;margin:0 0 2px}.m{color:#555;font-size:12px;margin:0 0 10px}table{width:100%;border-collapse:collapse;font-size:12px}
    th,td{border:1px solid #bbb;padding:4px 6px;text-align:left}th{background:#eee}.n{text-align:right}.c{text-align:center;width:24px}
    .t{font-size:12px;margin-top:6px}.f{margin-top:28px;font-size:12px}</style></head><body>${pag}
    <script>window.onafterprint=()=>close();window.onload=()=>setTimeout(()=>print(),300)<\/script></body></html>`);
  w.document.close();
}


// ✉️ consulta al cliente sobre su pedido (sale desde info@ y queda anotado en el pedido de Odoo)
async function acCorreoCliente(g) {
  let info; try { info = await api('/api/ac/correo_cliente?order_id=' + g.id); } catch (e) { alertBox(e.message); return; }
  const M = document.createElement('div'); M.className = 'drawer';
  M.innerHTML = `<div class="drawer-in" style="max-width:620px"><button class="x">×</button><h3>✉️ Correo a ${escH(g.nombre)} · ${escH(g.ref)}</h3>
    <label>Para <input id="cc-to" value="${escH(info.email || '')}" style="width:100%" placeholder="email del cliente"></label>
    ${(info.otros || []).length ? `<small class="muted">Otros emails de la ficha: ${info.otros.map(e => `<a href="#" class="lnk cc-o">${escH(e)}</a>`).join(' · ')}</small>` : ''}
    <label style="display:block;margin-top:8px">Asunto <input id="cc-as" value="Consulta sobre su pedido ${escH(g.ref)}${g.o.ref_cliente ? ' (' + escH(g.o.ref_cliente) + ')' : ''}" style="width:100%"></label>
    <label style="display:block;margin-top:8px">Mensaje <textarea id="cc-tx" rows="7" style="width:100%" placeholder="Ej.: del artículo X no tenemos el color azul, ¿le enviamos el negro?"></textarea></label>
    <small class="muted">Sale desde info@foldercastellon.es con la firma de Folder Castellón. La respuesta del cliente llega a info@.</small>
    <div style="margin-top:10px;display:flex;gap:8px"><button class="ac-go" id="cc-go">Enviar</button><button class="btn" id="cc-no">Cancelar</button></div></div>`;
  document.body.appendChild(M);
  const fuera = () => M.remove(); M.querySelector('.x').onclick = fuera; M.querySelector('#cc-no').onclick = fuera;
  M.querySelectorAll('.cc-o').forEach(a => a.onclick = ev => { ev.preventDefault(); M.querySelector('#cc-to').value = a.textContent; });
  M.querySelector('#cc-tx').focus();
  M.querySelector('#cc-go').onclick = async () => {
    const to = M.querySelector('#cc-to').value.trim(), tx = M.querySelector('#cc-tx').value.trim();
    if (!to || !tx) { alertBox('Falta el email o el mensaje'); return; }
    try { await jpost('/api/ac/correo_cliente', { order_id: g.id, email: to, asunto: M.querySelector('#cc-as').value.trim(), mensaje: tx });
      fuera(); alertBox('✅ Correo enviado a ' + to + '. Queda anotado en el pedido.'); }
    catch (e) { alertBox(e.message); }
  };
}

// ---------- «Paga en tienda»: el cliente (pedido web, teléfono, correo o nave) pasará a pagar y recoger por una tienda ----------
let AC_PT = {};
async function acPtCarga() { try { const l = await api('/api/tienda/pagar_en'); AC_PT = {}; l.forEach(r => AC_PT[r.so_id] = ({ T1: 'Tienda 1', T2: 'Tienda 2', T3: 'Tienda Logipaper' })[r.tienda] || r.tienda); } catch (e) {} }
function pagarEnTienda(soId, ref, cliente, empresa, hecho) {
  const ops = (empresa === 4 ? [['T3', 'Tienda Logipaper']] : [['T1', 'Tienda 1'], ['T2', 'Tienda 2']]);
  const d = document.createElement('div'); d.className = 'drawer';
  d.innerHTML = `<div class="drawer-in" style="max-width:460px"><button class="x" data-x>×</button><h3>🏪 ¿En qué tienda pagará?</h3>
    <p class="muted">${escH(ref)} · ${escH(cliente)}<br>Le saldrá a esa tienda en «Servido pendiente de cobrar» y le llega un aviso. Cuando el cliente pase, lo cobran desde allí (efectivo o tarjeta) y la factura se le envía sola.</p>
    <div style="display:flex;gap:8px;flex-wrap:wrap;margin:12px 0">${ops.map(([k, n]) => `<button class="ac-go" data-t="${k}">${n}</button>`).join('')}
    <button class="btn" data-t="">Quitar la marca</button></div></div>`;
  document.body.appendChild(d);
  d.querySelector('[data-x]').onclick = () => d.remove(); d.onclick = e => { if (e.target === d) d.remove(); };
  d.querySelectorAll('[data-t]').forEach(b => b.onclick = async () => {
    try { const r = await jpost('/api/tienda/pagar_en', { so_id: soId, tienda: b.dataset.t }); d.remove(); alertBox(b.dataset.t ? `Marcado: pagará en ${r.tienda}. La tienda ya lo tiene en su lista y le ha llegado el aviso.` : 'Marca quitada'); if (hecho) hecho(); }
    catch (e) { alertBox(e.message); }
  });
}

// reposiciones que una tienda ha confirmado con diferencias: salen en Panel AC y en Traspasos tiendas, con aviso rojo en el menú
async function difRecPinta(bx, recargar) {
  if (!bx) return;
  try {
    const D = (await api('/api/tienda/recepciones/diferencias?dias=15')).filter(r => !r.revisado);
    bx.hidden = !D.length;
    bx.innerHTML = D.length ? `<b>⚠️ Las tiendas han recibido distinto de lo enviado</b> (${D.length} por revisar). El stock no se ha tocado: si la tienda tiene razón, pulsa <b>Ajustar stock</b>; si no, <b>Cerrar sin tocar</b>.` +
      D.map(r => `<div style="margin-top:8px;padding-top:6px;border-top:1px dashed #f3c27a"><b>${escH(r.picking)}</b> · ${escH(({T1:'Tienda 1',T2:'Tienda 2',T3:'Tienda Logipaper'})[r.tienda] || r.tienda)} · ${new Date(r.cuando * 1000).toLocaleString('es-ES', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })}<br><small>${escH(r.diferencias).replace(/\n/g, '<br>')}</small>
        <br><button class="btn" data-dr="${r.picking_id}" data-aj="1">Ajustar stock</button> <button class="lnk" data-dr="${r.picking_id}" data-aj="">Cerrar sin tocar</button></div>`).join('') : '';
    bx.querySelectorAll('[data-dr]').forEach(b => b.onclick = async () => {
      const aj = !!b.dataset.aj;
      if (aj && !confirm('¿Ajustar el stock? Lo que no llegó vuelve al almacén y lo que llegó de más sale del almacén.')) return;
      b.disabled = true;
      try { const r = await jpost('/api/tienda/recepciones/ajustar', { picking_id: +b.dataset.dr, ajustar: aj }); alertBox(aj ? '✅ Ajustado' + (r.ajuste.length ? ': ' + r.ajuste.join(', ') : '') : 'Cerrado sin tocar el stock'); recargar && recargar(); if (typeof trContador === 'function') trContador(); }
      catch (e) { alertBox(e.message); b.disabled = false; }
    });
  } catch (e) { }
}

// lo que no han traído los proveedores (recuadro rojo de Compras), para que almacén lo tenga a la vista
async function acPendProv() {
  const B = $('#ac-pprov'); if (!B) return;
  let d; try { d = await api(`/api/ac/pendientes_prov?company=${company}`); } catch (e) { B.hidden = true; return; }
  const n = d.reduce((a, p) => a + p.pedidos.reduce((b, x) => b + x.lineas.length, 0), 0);
  if (!n) { B.hidden = true; return; }
  B.hidden = false;
  B.querySelector('summary').textContent = `⏳ Pendiente de proveedor: ${n} artículo${n > 1 ? 's' : ''} que no han llegado (${d.map(p => p.proveedor.replace(/,.*$/, '')).join(', ')})`;
  B.querySelector('div').innerHTML = d.map(p => `<div style="margin:8px 0"><b>${escH(p.proveedor)}</b>${p.pedidos.map(x => `<div style="margin:4px 0 0 10px;font-size:.92em"><span class="muted">${escH(x.origen.replace(/^Pendiente de /, 'no vino con '))} · desde ${escH(x.desde.split('-').reverse().join('/'))}</span><ul style="margin:2px 0 0;padding-left:18px">${x.lineas.map(l => `<li>${acNum(l.qty)} × ${escH(String(l.producto).replace(/^\[[^\]]*\]\s*/, ''))}</li>`).join('')}</ul></div>`).join('')}</div>`).join('') +
    '<p class="muted" style="font-size:.85em;margin:6px 0 0">Si llega con un albarán, se recibe normal. Volver a pedirlo o quitarlo lo decide Juan en Compras.</p>';
}
