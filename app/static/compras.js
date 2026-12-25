/* ---------- Compras: subir PDF, recepciones, facturas para Mayte y recurrentes ---------- */
let CO_TAB = null, CO_RECS = [], CO_MES = new Date().toISOString().slice(0, 7), CO_ALB = null;
const coEmpNombre = () => { const o = $('#company').selectedOptions[0]; return o ? o.textContent : ''; };
const coDate = s => s ? s.slice(8, 10) + '/' + s.slice(5, 7) + '/' + s.slice(0, 4) : '';
async function coBadge() {
  if (typeof MODS !== 'undefined' && MODS.length && !MODS.includes('facturacion')) { const b = $('#nb-co'); if (b) b.hidden = true; return null; }
  try { const f = await api(`/api/compras/facturas?company=${company}`); const n = f.filter(x => x.estado !== 'leyendo' && x.entrada_ok).length;
    const b = $('#nb-co'); b.textContent = n; b.hidden = !n; return f; } catch (e) { return null; }
}
function coTab(t) {
  CO_TAB = t;
  document.querySelectorAll('.co-tabs button').forEach(b => b.classList.toggle('on', b.dataset.t === t));
  ['cua', 'subir', 'rec', 'fac', 'recu', 'ban'].forEach(k => $('#co-' + k).hidden = k !== t);
  ({ cua: tpOpen, subir: coDocs, rec: coRec, fac: coFac, recu: coRecu, ban: bnPend })[t]();
}
document.querySelectorAll('.co-tabs button').forEach(b => b.onclick = () => coTab(b.dataset.t));
function coSoloAlbaranes() {   // almacén (sin facturación): solo subir albaranes y recepciones
  const solo = MODS.length && !MODS.includes('facturacion');
  document.querySelectorAll('.co-tabs button').forEach(b => b.hidden = (solo && !['subir', 'rec'].includes(b.dataset.t)) || (b.dataset.t === 'cua' && !ADMIN));
  const df = document.querySelector('.drop.d-fac'); if (df) df.hidden = solo;
  return solo;
}
function coLlegDefecto() {
  let v = null; try { v = localStorage.getItem('pf_co_lleg'); } catch (_) { }
  if (v === null) v = (MODS.length && !MODS.includes('facturacion')) ? '1' : '0';
  const r = document.querySelector(`input[name="co-lleg"][value="${v}"]`); if (r && !document.querySelector('input[name="co-lleg"]:checked')) r.checked = true;
}
function coOpen() {
  coLlegDefecto();
  if (coSoloAlbaranes()) return coTab(CO_TAB && ['subir', 'rec'].includes(CO_TAB) ? CO_TAB : 'subir');
  // Mayte (solo compras) entra directamente en Facturas
  coTab(CO_TAB && (CO_TAB !== 'cua' || ADMIN) ? CO_TAB : (ADMIN ? 'cua' : 'fac'));
}
/* --- subir --- */
async function coSubir(files, tipo) {
  if (!files.length) return;
  const fd = new FormData(); fd.append('tipo', tipo); fd.append('company', company);
  if (tipo === 'albaran') {
    const l = document.querySelector('input[name="co-lleg"]:checked');
    if (!l) { alertBox('Indica primero si la mercancía ya está aquí o llegará después'); return; }
    fd.append('llegado', l.value); try { localStorage.setItem('pf_co_lleg', l.value); } catch (_) { }
  }
  [...files].forEach(f => fd.append('archivos', f));
  const box = $('#co-docs'); box.insertAdjacentHTML('afterbegin', `<p class="co-up">Subiendo ${files.length} ${tipo === 'albaran' ? 'albarán(es)' : 'factura(s)'}…</p>`);
  try {
    const r = await fetch('/api/compras/subir', { method: 'POST', body: fd, credentials: 'same-origin' });
    const j = await r.json(); if (!r.ok) throw new Error(j.detail || r.statusText);
    const err = j.filter(x => x.error);
    const ok = j.length - err.length;
    alertBox((ok ? `✓ ${ok} subido(s). Se están leyendo: en unos segundos aparecen abajo en la Bandeja con lo que falta hacer. No hace falta volver a subirlos.` : '')
      + (err.length ? (ok ? ' · ' : '') + err.map(x => `${x.nombre}: ${x.error}`).join(' · ') : ''));
  } catch (e) { alertBox(e.message); }
  coDocs(); coBadge();
}
document.querySelectorAll('.drop').forEach(d => {
  const inp = d.querySelector('input');
  inp.onchange = () => { coSubir(inp.files, inp.dataset.tipo); inp.value = ''; };
  d.ondragover = e => { e.preventDefault(); d.classList.add('over'); };
  d.ondragleave = () => d.classList.remove('over');
  d.ondrop = e => { e.preventDefault(); d.classList.remove('over');
    const todos = [...e.dataTransfer.files], pdf = todos.filter(f => /pdf$/i.test(f.name) || f.type === 'application/pdf');
    if (todos.length && pdf.length < todos.length) alertBox(`Solo se pueden subir PDF: ${todos.filter(f => !pdf.includes(f)).map(f => f.name).join(', ')} no ${todos.length - pdf.length > 1 ? 'son PDF' : 'es PDF'}. Si es una foto o un correo, guárdalo primero como PDF.`);
    if (!todos.length) alertBox('No ha llegado ningún archivo. Si lo arrastras desde el correo, guárdalo antes en el ordenador y arrástralo desde la carpeta.');
    coSubir(pdf, inp.dataset.tipo); };
});
const CO_EST = { pendiente: ['Por recibir', 'b-warn'], recibido: ['Recibido', 'b-ok'], en_odoo: ['En Odoo (borrador)', 'b-prov'], contabilizada: ['Contabilizada', 'b-ok'], error: ['Error', 'b-bad'], descartado: ['Descartado', ''] };
let CO_BJ_T = null;
const BJ_PASO = { leyendo: ['⏳ Leyendo', 'b-warn'], pendiente: ['Falta hacer algo', 'b-bad'], espera: ['Esperando almacén', 'b-warn'], sin_factura: ['📦 Recibido · falta la factura', 'b-prov'],
  ok: ['En borrador para Mayte', 'b-ok'], terminado: ['✓ Terminado', 'b-ok'], error: ['Error', 'b-bad'] };
async function coDocs() {
  clearTimeout(CO_BJ_T);
  let l;
  try { l = await api(`/api/compras/bandeja?company=${company}`); } catch (e) { showErr(e.message); return; }
  // las facturas ya metidas en Odoo se deciden en ⚖️ Cuadre (una sola lista); aquí solo lo que aún se está leyendo o le falta el proveedor
  const enCuadre = x => x.tipo === 'factura' && x.odoo_id && x.paso !== 'leyendo' && !(x.acciones || []).includes('proveedor') && !/proveedor/i.test(x.aviso || '');
  const pend = l.filter(x => !['terminado', 'sin_factura'].includes(x.paso) && !enCuadre(x)), fin = l.filter(x => x.paso === 'terminado'), esp = l.filter(x => x.paso === 'sin_factura');
  const nCua = l.filter(x => !['terminado', 'sin_factura'].includes(x.paso) && enCuadre(x)).length;
  if ($('#bj-esp')) $('#bj-esp').hidden = true;   // los albaranes esperando factura están en ⚖️ Cuadre
  const n = k => pend.filter(x => x.paso === k).length;
  $('#bj-res').textContent = (pend.length ? `${n('pendiente')} por hacer${n('espera') ? ' · ' + n('espera') + ' esperando almacén' : ''}${n('leyendo') ? ' · ' + n('leyendo') + ' leyendo' : ''}` : 'Nada por hacer') + ` · ${esp.length} albaranes esperando su factura`;
  const eu2 = v => v || v === 0 ? eur(+v) : '';
  const card = x => {
    const [pt, pc] = BJ_PASO[x.paso] || [x.paso, ''];
    const tipo = x.tipo === 'albaran' ? '📦 Albarán' : '🧾 Factura';
    const btn = { cruzar: `<button class="ac-go" data-a="cruzar">🔗 Cruzar con sus albaranes</button>`, validar: `<button class="lnk" data-a="validar">✓ Validar sin cruzar</button>`,
      ocultar: `<button class="lnk" data-a="ocultar">🧹 Quitar de la lista</button>`, proveedor: `<button class="ac-go" data-a="proveedor">🔎 Poner el proveedor a mano</button>`,
      cuadrar: x.tipo === 'factura' ? `<button class="lnk" data-a="cuadrar">⇄ Sin albarán: crear el pedido desde el PDF</button>` : `<button class="ac-go" data-a="cuadrar">⇄ Cuadrar con pedido</button>`, cuadrar_factura: `<button class="lnk" data-a="cuadrar_factura">🔗 Enlazar con pedido existente</button>`,
      gasto: `<button class="lnk" data-a="gasto">🧾 Es un gasto (sin entrada)</button>`, recibido: `<button class="lnk" data-a="recibido">📦 Material recibido</button>`,
      ok: `<button class="ac-go" data-a="ok">✓ OK, contabilizar</button>`, quitar_marca: `<button class="lnk" data-a="quitar_marca">quitar marca</button>`,
      fichas: `<button class="lnk" data-a="fichas">📷 Fichas</button>`, auto: `<button class="ac-go" data-a="auto">🤖 Terminar automático</button>`, releer: `<button class="lnk" data-a="releer">volver a leer</button>`,
      descartar: `<button class="lnk del" data-a="descartar">🗑 Eliminar</button>` };
    return `<div class="bj-card p-${x.paso}" data-id="${x.id}"><div class="bj-1"><span>${tipo}</span><b>${escH(x.proveedor || x.nombre)}</b>
        ${x.tipo === 'albaran' ? (x.llegado ? '<span class="bdg" style="background:#e6f4ea;color:#1e6b34">📦 mercancía aquí: se da entrada</span>' : '<span class="bdg" style="background:#f1f3f5;color:#495057">📄 llegará después</span>') : ''}
        <span class="bdg ${pc}">${pt}</span></div>
      <div class="bj-2">${x.numero ? 'Nº ' + escH(x.numero) : ''} ${x.fecha ? '· ' + coDate(x.fecha) : ''} ${x.total ? '· <b>' + eu2(x.total) + '</b>' : ''}
        ${x.tipo_leido && x.tipo_leido !== (x.tipo === 'albaran' ? 'albaran' : 'factura') ? `<small class="muted">(el PDF parece ${escH(x.tipo_leido)})</small>` : ''}
        · <a target="_blank" rel="noopener" href="/api/compras/pdf/${x.id}">${escH(x.nombre)}</a> <small class="muted">${escH(x.usuario)} · ${hora(x.subido)}</small></div>
      <div class="bj-3">${escH(x.texto || '')}${x.aviso ? `<div class="pc-aviso">⚠️ ${escH(x.aviso)}</div>` : ''}</div>
      <div class="bj-4">${x.aviso && /proveedor/i.test(x.aviso) ? `<button class="ac-go" data-a="prov">＋ Buscar o crear el proveedor del PDF</button>` : ''}${(x.acciones || []).map(a => btn[a] || '').join(' ')}
        ${x.tipo === 'albaran' && (x.compra || x.recepcion) ? '<button class="lnk" data-a="informe">📄 Informe</button>' : ''}
        ${(x.acciones || []).includes('descartar') ? '' : '<button class="lnk del" data-a="descartar">🗑 Eliminar</button>'}
        ${x.odoo_id ? `<a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/action-account.action_move_in_invoice_type/${x.odoo_id}">Abrir en Odoo</a>` : ''}</div></div>`;
  };
  $('#co-docs').innerHTML = (nCua ? `<p class="muted">🧾 ${nCua} factura(s) ya leída(s): se deciden en <a href="#" onclick="coTab('cua');return false">⚖️ Cuadre por proveedor</a>.</p>` : '') + (pend.length ? pend.map(card).join('') : '<p class="empty">No hay nada pendiente. Arrastra arriba los PDF de albaranes o facturas.</p>');
  $('#bj-nfin').textContent = fin.length; $('#bj-fin-l').innerHTML = fin.map(card).join('');
  api('/api/compras/corte').then(c => { const t = $('#bj-corte-t'); if (t) t.textContent = c.fecha ? `Se ocultan los anteriores al ${coDate(c.fecha)}${c.ocultos ? ' y ' + c.ocultos + ' quitados a mano' : ''}` : (c.ocultos ? c.ocultos + ' quitados a mano' : ''); }).catch(() => { });
  $('#bj-nesp').textContent = esp.length; $('#bj-esp-l').innerHTML = esp.length ? esp.map(card).join('') : '<p class="empty">Ninguno</p>';
  document.querySelectorAll('.bj-card [data-a]').forEach(b => b.onclick = async () => {
    const x = l.find(y => y.id === b.closest('.bj-card').dataset.id), a = b.dataset.a;
    try {
      if (a === 'cuadrar') return coPasar(x.id);
      if (a === 'cruzar') return coCruzar(x);
      if (a === 'proveedor') return coProvMano(x, b.closest('.bj-card'));
      if (a === 'validar') { if (!confirm('¿Validar esta factura sin cruzarla con albaranes? Sale del panel y queda en los borradores de Odoo para Mayte.')) return; await jpost(`/api/compras/facturas/${x.odoo_id}/marcar`, { tipo: 'validada' }); return coDocs(); }
      if (a === 'ocultar') { if (!confirm('¿Quitar este albarán de la lista de espera de factura? (no toca Odoo)')) return; await jpost('/api/compras/pedidos/ocultar', { pedido_ids: [x.compra.pedido_id] }); return coDocs(); }
      if (a === 'auto') { b.disabled = true; b.textContent = 'Buscando y cuadrando…'; await jpost(`/api/compras/docs/${x.id}/auto`, {}); setTimeout(coDocs, 1500); return; }
      if (a === 'prov') { if (!confirm(`¿Crear en Odoo el proveedor «${x.proveedor}» con el CIF de la factura?`)) return; const r = await jpost(`/api/compras/docs/${x.id}/proveedor_nuevo`, {}); alertBox(`Proveedor ${r.nombre} listo. Vuelvo a cuadrar el documento…`); setTimeout(coDocs, 8000); return coDocs(); }
      if (a === 'informe') return window.open('/compras/informe/' + x.id, '_blank');
      if (a === 'recibir') return coRecibirDe(x.compra.recepciones || [], x.id, x.compra.pedido);
      if (a === 'fichas') return coFichas({ pedido: x.compra.pedido });
      if (a === 'cuadrar_factura') return coFacCuadrar({ id: x.odoo_id, proveedor: x.proveedor, base: +x.base || 0 });
      if (a === 'releer') { await jpost(`/api/compras/docs/${x.id}/releer`, {}); return coDocs(); }
      if (a === 'descartar') { if (!confirm('¿Eliminar este documento de la bandeja? (por ejemplo si se subió uno que no era). No borra nada de Odoo.')) return; await fetch('/api/compras/docs/' + x.id, { method: 'DELETE' }); return coDocs(); }
      if (a === 'recibido' && !confirm('¿Confirmas que el material de esta factura ha llegado? Quedará apuntado a tu nombre.')) return;
      if (a === 'gasto' || a === 'recibido' || a === 'quitar_marca') { await jpost(`/api/compras/facturas/${x.odoo_id}/marcar`, { tipo: a === 'quitar_marca' ? '' : a }); return coDocs(); }
      if (a === 'ok') { b.disabled = true; b.textContent = 'Contabilizando…'; await jpost(`/api/compras/facturas/${x.odoo_id}/ok?company=${company}`, {}); alertBox('Factura contabilizada'); coBadge(); return coDocs(); }
    } catch (e) { alertBox(e.message); coDocs(); }
  });
  if (pend.some(x => x.paso === 'leyendo' || x.trabajando) && !$('#co-subir').hidden) CO_BJ_T = setTimeout(coDocs, 6000);
}
/* --- cuadrar un albarán/factura con el pedido de compra abierto del proveedor --- */
async function coPasar(did, opts = {}) {
  const db = $('#co-db');
  db.innerHTML = `<h3>Cuadrar con el pedido</h3><p class="muted">Leyendo el PDF y cruzándolo con los pedidos de compra… (tarda unos segundos)</p>`;
  $('#co-drawer').hidden = false;
  let d;
  const qs = new URLSearchParams(); if (opts.releer) qs.set('releer', 1); if (opts.pedido) qs.set('pedido', opts.pedido);
  try { d = await jpost(`/api/compras/docs/${did}/cuadrar?${qs}`, opts.partner_id ? { partner_id: opts.partner_id } : {}); }
  catch (e) { db.innerHTML = `<h3>Cuadrar con el pedido</h3><p class="err">${escH(e.message)}</p>`; return; }
  const lec = d.lectura || {};
  const eu = n => (Math.round((+n || 0) * 100) / 100).toLocaleString('es-ES', { minimumFractionDigits: 2 }) + ' €';
  const fiBtn = (ref) => { db.insertAdjacentHTML('beforeend', `<button class="ac-go" id="pc-fi">📷 Completar fichas (fotos y datos del fabricante)</button>`); $('#pc-fi').onclick = () => coFichas(ref); };
  if (d.compra) { db.innerHTML = `<h3>Ya está cuadrado</h3><div class="ac-docs">Pedido <b>${escH(d.compra.pedido)}</b> · entrada ${escH((d.compra.recepciones || []).join(', ') || '—')}${d.compra.pendiente ? ` · lo que no vino está en ${escH(d.compra.pendiente)}` : ''}</div>
    ${(d.compra.recepciones || []).length ? '<button class="ac-go" id="pc-rec">📦 Recibir la mercancía ahora</button>' : ''}`;
    const br = $('#pc-rec'); if (br) br.onclick = () => coRecibirDe(d.compra.recepciones || [], did, d.compra.pedido);
    fiBtn({ pedido: d.compra.pedido }); return; }
  if (d.ya_cuadrado) { db.innerHTML = `<h3>Ya está en compras</h3><div class="ac-docs">El documento ${escH(lec.numero)} ya está en el pedido confirmado <b>${escH(d.ya_cuadrado)}</b>. Recíbelo desde Recepciones.</div>`; fiBtn({ pedido: d.ya_cuadrado }); return; }
  const L = d.lineas || [];
  const cab = `<h3>Cuadrar con el pedido · ${escH(d.doc.nombre)}</h3>
    <p class="muted">${escH(lec.proveedor || '')} · nº ${escH(lec.numero || '?')} · ${coDate(lec.fecha || '')} · base ${eu(lec.base)} · <a href="#" id="pc-rel">volver a leer el PDF</a></p>
    <iframe class="co-pdf" src="/api/compras/pdf/${d.doc.id}#view=FitH"></iframe>`;
  const busProv = `<div><input id="pc-qprov" placeholder="Buscar proveedor por nombre o CIF"><div id="pc-lprov"></div></div>`;
  const bindProv = () => { let tp; const q = $('#pc-qprov'); if (!q) return; q.oninput = e => { clearTimeout(tp); tp = setTimeout(async () => {
    const r = await api(`/api/compras/proveedores?q=${encodeURIComponent(e.target.value)}`);
    $('#pc-lprov').innerHTML = r.map(p => `<a href="#" class="pc-opt" data-id="${p.id}">${escH(p.display_name)} <small>${escH(p.vat || '')}</small></a>`).join('');
    $('#pc-lprov').querySelectorAll('a').forEach(a => a.onclick = ev => { ev.preventDefault(); coPasar(did, { partner_id: +a.dataset.id }); });
  }, 300); }; };
  if (!d.proveedor) { db.innerHTML = cab + `<p class="err-t">No encuentro el proveedor (${escH(lec.proveedor || '?')} ${escH(lec.nif_proveedor || '')}). Búscalo:</p>` + busProv; bindProv();
    $('#pc-rel').onclick = e => { e.preventDefault(); coPasar(did, { releer: 1 }); }; return; }
  const prov = d.proveedor, po = d.pedido;
  const ESTADO = l => {
    if (l.saltar) return ['⏭ No se mete', 'pc-skip'];
    if (!l.product_id && l.crear) return [/\d{8,}/.test(l.ean || '') ? '＋ Artículo nuevo (se crea con su EAN)' : '＋ Artículo nuevo (se crea con la ref. del proveedor)', 'pc-new'];
    if (!l.product_id) return ['? Sin identificar', 'pc-que'];
    if (!l.po_line) return ['＋ Se añade al pedido', 'pc-new'];
    const dq = +l.cantidad !== +l.pedido_cant, dp = Math.abs(+l.precio - +l.pedido_precio) > 0.0005 || (+l.descuento || 0) !== (+l.pedido_dto || 0);
    return dq || dp ? ['≠ Se ajusta ' + [dq ? `cant. ${l.pedido_cant}→${l.cantidad}` : '', dp ? `precio ${l.pedido_precio}→${l.precio}` : ''].filter(Boolean).join(', '), 'pc-adj'] : ['✓ Cuadra', 'pc-ok'];
  };
  const pinta = () => {
    const faltan = L.filter(l => !l.product_id && !l.saltar && !l.crear).length;
    const base = L.filter(l => (l.product_id || l.crear) && !l.saltar).reduce((a, l) => a + Math.round((+l.cantidad || 0) * (+l.precio || 0) * (1 - (+l.descuento || 0) / 100) * 100) / 100, 0);
    db.innerHTML = cab + `
      <div class="pc-prov"><b>Proveedor:</b> ${escH(prov.display_name)} <small class="muted">${escH(prov.vat || '')}</small> <a href="#" id="pc-cprov">cambiar</a><div id="pc-bprov" hidden>${busProv}</div></div>
      <div class="pc-prov"><b>Pedido:</b> ${po ? `<b>${escH(po.name)}</b> ${po.lanzado ? '<span class="bdg b-warn">lanzado, esperando mercancía</span>' : ''} <small class="muted">${escH(po.origen)}</small>` : `<span class="pc-new">${d.doc && /factura/i.test(d.lectura && d.lectura.tipo || '') ? '📭 Nada pedido a este proveedor: ' : ''}no hay pedido abierto: se crea uno nuevo con lo identificado</span>`}
        ${d.pedidos_abiertos.length > 1 ? `<select id="pc-po">${d.pedidos_abiertos.map(p => `<option value="${p.id}" ${po && p.id === po.id ? 'selected' : ''}>${escH(p.name)} · ${coDate(p.fecha)} · ${eu(p.base)} ${escH(p.origen)}</option>`).join('')}</select>` : ''}</div>
      ${d.confirmados && d.confirmados.length ? `<div class="pc-aviso">Este proveedor también tiene pedidos ya confirmados esperando mercancía: <b>${d.confirmados.map(escH).join(', ')}</b>. Si el documento es de uno de ellos, no lo cuadres aquí: recíbelo en Recepciones.</div>` : ''}
      <table class="co-t pc-t"><thead><tr><th>Ref. / EAN</th><th>Documento</th><th>Cant.</th><th>Precio</th><th>Dto</th><th>Artículo en Odoo</th><th>Qué pasa</th></tr></thead><tbody>
      ${L.map((l, i) => { const [et, ec] = ESTADO(l); return `<tr class="${l.saltar ? 'pc-off' : ''}"><td>${escH(l.ref)}<br><small class="muted">${escH(l.ean)}</small></td><td>${escH(l.descripcion)}${l.conversion ? `<br><small style="color:${/⚠️/.test(l.conversion) ? '#b00020' : '#1e7a3c'};font-weight:600">${/⚠️/.test(l.conversion) ? '' : '🔁 '}${escH(l.conversion)}</small>` : ''}</td>
        <td><input type="number" step="any" min="0" data-i="${i}" data-k="cantidad" value="${l.cantidad}"></td>
        <td><input type="number" step="any" min="0" data-i="${i}" data-k="precio" value="${l.precio}"></td>
        <td>${l.descuento ? l.descuento + '%' : ''}</td>
        <td>${l.product_id ? `${escH(l.producto)} <small class="muted">(${escH(l.como || '')})</small>` : ''} <a href="#" data-cam="${i}">${l.product_id ? 'cambiar' : '🔎 buscar'}</a>
          ${l.product_id && l.margen !== undefined ? `<br><small style="${l.margen_bajo ? 'color:#b00020;font-weight:600' : 'color:#1e7a3c'}" title="PVP del artículo sin IVA frente a este precio de compra. Mínimo 30 % salvo catálogo Folder">${l.margen_bajo ? '⚠️ ' : ''}PVP ${eu(l.pvp)} · margen ${l.margen == null ? '—' : l.margen + ' %'}${l.cat_folder ? ' · catálogo Folder' : ''}${l.margen_bajo ? ` · PVP mínimo ${eu(l.pvp_minimo)} <a href="#" class="pc-pvp" data-i="${i}" title="Cambia el PVP del artículo en Odoo">↑ subir PVP</a>` : ''}</small>` : ''}
          ${!l.product_id && !l.saltar ? ` · <a href="#" class="pc-sal" data-i="${i}">no meter</a>` : ''}
          ${!l.product_id && !l.saltar ? ` · <a href="#" class="pc-crea2" data-i="${i}">${l.crear ? 'no crear' : '＋ es nuevo, crearlo'}</a>` : ''}
          ${l.ia ? `<br><small class="muted">🌐 ${l.ia.error ? 'web: ' + escH(l.ia.error) : escH([l.ia.nombre, l.ia.ean && 'EAN ' + l.ia.ean, l.ia.nota].filter(Boolean).join(' · '))}${l.ia.url_ficha ? ` <a target="_blank" rel="noopener" href="${escH(l.ia.url_ficha)}">ficha</a>` : ''}</small>` : ''}${l.saltar ? ` · <a href="#" class="pc-sal" data-i="${i}">meter</a>` : ''}
          <div class="pc-bus" data-b="${i}" hidden><input placeholder="Nombre, ref. o EAN"><div></div></div></td>
        <td class="${ec}">${et}</td></tr>`; }).join('')}
      </tbody></table>
      ${d.no_vienen && d.no_vienen.length ? `<h4>En el pedido pero no vienen en el documento (${d.no_vienen.length})</h4>
        <div class="co-falta"><label><input type="radio" name="pc-nv" value="pendiente" checked> <b>Dejarlo pendiente</b>: se pasa a un pedido nuevo en borrador «Pendiente de ${escH(po.name)}» para reclamarlo o lanzarlo</label>
          <label><input type="radio" name="pc-nv" value="cancelar"> <b>No vendrá: cancelarlo</b> (se quita del pedido y no se vuelve a pedir)</label></div>
        <table class="co-t pc-t"><tbody>${d.no_vienen.map(x => `<tr><td>${escH(x.producto)}</td><td>${x.cantidad}</td><td>${x.precio}</td></tr>`).join('')}</tbody></table>` : ''}
      <p>Base con lo identificado: <b>${eu(base)}</b> · base del documento: <b>${eu((+lec.base || 0) - (+lec.portes || 0))}</b>${Math.abs(base - ((+lec.base || 0) - (+lec.portes || 0))) > 0.03 ? ' <span class="err-t" style="display:inline">no cuadra todavía</span>' : ' ✓'}</p>
      ${faltan ? `<p class="pc-aviso">Quedan <b>${faltan}</b> líneas sin identificar: búscalas en Odoo, márcalas como nuevas (solo si de verdad no existen en Odoo) o "no meter". O pulsa «🤖 Terminar automático» en la bandeja para que las busque en la web del fabricante.</p>` : ''}
      <p class="muted">Al cuadrar: el pedido queda igual que el documento (cantidades, precios y descuentos), se pone el nº ${escH(lec.numero || '')} como referencia del proveedor y se confirma.${d.doc && lec.tipo !== 'factura' ? ' Si es un albarán, <b>se da entrada al material</b> con lo que trae y queda esperando su factura.' : ''} También se actualizan las líneas de proveedor de las fichas y el coste si estaba a 0.</p>
      <button class="ac-go" id="pc-go" ${faltan ? 'disabled' : ''}>✓ Cuadrar y confirmar pedido</button><div id="pc-res"></div>`;
    bindProv();
    $('#pc-rel').onclick = e => { e.preventDefault(); coPasar(did, { releer: 1 }); };
    $('#pc-cprov').onclick = e => { e.preventDefault(); $('#pc-bprov').hidden = false; $('#pc-qprov').focus(); };
    const sel = $('#pc-po'); if (sel) sel.onchange = () => coPasar(did, { pedido: +sel.value, partner_id: prov.id });
    db.querySelectorAll('input[data-k]').forEach(inp => inp.onchange = () => { L[inp.dataset.i][inp.dataset.k] = parseFloat(inp.value) || 0; pinta(); });
    db.querySelectorAll('.pc-pvp').forEach(a => a.onclick = async e => { e.preventDefault(); const l = L[a.dataset.i];
      const v = prompt(`Nuevo PVP sin IVA de «${l.producto}»\n(ahora ${eu(l.pvp)}; compra ${eu(l.precio)}; mínimo con 30 %: ${eu(l.pvp_minimo)})`, String(l.pvp_minimo).replace('.', ','));
      if (v === null) return; const n = parseFloat(v.replace(',', '.')); if (!(n > 0)) return alertBox('Precio no válido');
      try { await jpost('/api/compras/pvp', { product_id: l.product_id, pvp: n }); const c = l.precio * (1 - (l.descuento || 0) / 100);
        l.pvp = n; l.margen = Math.round((n - c) / c * 1000) / 10; l.margen_bajo = l.margen < 30 && !l.cat_folder; pinta(); }
      catch (err) { alertBox(err.message); } });
    db.querySelectorAll('.pc-sal').forEach(a => a.onclick = e => { e.preventDefault(); const l = L[a.dataset.i]; l.saltar = !l.saltar; pinta(); });
    db.querySelectorAll('.pc-crea2').forEach(a => a.onclick = e => { e.preventDefault(); const l = L[a.dataset.i]; l.crear = !l.crear; pinta(); });
    db.querySelectorAll('[data-cam]').forEach(a => a.onclick = e => {
      e.preventDefault(); const i = a.dataset.cam, box = db.querySelector(`[data-b="${i}"]`); box.hidden = false;
      const inp = box.querySelector('input'), out = box.querySelector('div'); inp.value = L[i].ref || ''; inp.focus(); let t;
      const busca = async () => {
        const r = await api(`/api/ac/productos?q=${encodeURIComponent(inp.value)}`);
        out.innerHTML = r.length ? r.map(p => `<a href="#" class="pc-opt" data-id="${p.id}">${escH(p.display_name)}</a>`).join('') : '<small class="muted">Nada. Prueba con el EAN o parte del nombre.</small>';
        out.querySelectorAll('[data-id]').forEach(o => o.onclick = ev => { ev.preventDefault(); const p = r.find(x => x.id == o.dataset.id);
          Object.assign(L[i], { product_id: p.id, producto: p.display_name, como: 'elegido', saltar: false });
          pinta(); });
      };
      inp.oninput = () => { clearTimeout(t); t = setTimeout(busca, 300); }; if (inp.value.length >= 2) busca();
    });
    $('#pc-go').onclick = async () => {
      if (!confirm(`¿Cuadrar ${po ? po.name : 'un pedido nuevo'} con este documento y confirmarlo?`)) return;
      $('#pc-go').disabled = true; $('#pc-go').textContent = 'Cuadrando en Odoo…';
      try {
        const r = await jpost(`/api/compras/docs/${did}/cuadrar/aplicar`, { partner_id: prov.id, pedido_id: po ? po.id : 0, lineas: L, no_vienen: (db.querySelector('input[name=pc-nv]:checked') || {}).value });
        $('#pc-res').innerHTML = `<div class="ac-docs"><b>✓ ${escH(r.pedido)} cuadrado y confirmado</b> (base ${eu(r.base)}, total ${eu(r.total)}).<br>
          ${r.recibido ? '<b>✓ Entrada hecha con el albarán</b>: el material ya está en stock. El albarán queda esperando su factura.' : `Entrada para almacén: <b>${escH(r.recepciones.join(', ') || '—')}</b> → pestaña Recepciones.`}
          ${r.pendiente ? `<br>Lo que no ha venido queda en <b>${escH(r.pendiente)}</b> (borrador).` : ''}
          ${r.anadidas.length ? `<br>Añadidas al pedido: ${r.anadidas.map(escH).join(', ')}.` : ''}
          ${r.factura ? '<br>' + escH(r.factura) : ''}${r.avisos.map(a => `<br>⚠️ ${escH(a)}`).join('')}</div>
          <a class="btn" target="_blank" href="/compras/informe/${did}">📄 Informe para almacén (cambios y pendiente)</a>
          ${r.recepciones.length && !r.recibido ? '<button class="ac-go" id="pc-rec">📦 Recibir la mercancía ahora</button>' : ''}
          <button class="ac-go" id="pc-fi">📷 Completar fichas (fotos y datos del fabricante)</button>`;
        $('#pc-fi').onclick = () => coFichas({ pedido_id: r.pedido_id });
        const br = $('#pc-rec'); if (br) br.onclick = () => coRecibirDe(r.recepciones, did, r.pedido);
        $('#pc-go').remove(); coDocs();
      } catch (e) { alertBox(e.message); $('#pc-go').disabled = false; $('#pc-go').textContent = '✓ Cuadrar y confirmar pedido'; }
    };
  };
  pinta();
}
/* --- completar fichas desde la web del fabricante --- */
async function coFichas(ref) {
  const db = $('#co-db'); $('#co-drawer').hidden = false;
  db.innerHTML = `<h3>Completar fichas</h3><p class="muted">Cargando artículos…</p>`;
  let d; try { d = await jpost('/api/fichas/de_pedido', ref); } catch (e) { db.innerHTML = `<h3>Completar fichas</h3><p class="err">${escH(e.message)}</p>`; return; }
  const P = d.productos, W = {};
  P.forEach(p => p.marcar = !p.tiene_foto || !p.ean);
  const pinta = (estado) => {
    db.innerHTML = `<h3>Completar fichas · ${escH(d.pedido)}</h3><p class="muted">${escH(d.proveedor)} · ${P.length} artículos. Se busca la ficha del fabricante y solo se rellena lo que esté vacío.</p>
      ${estado || ''}
      <table class="co-t pc-t"><thead><tr><th></th><th>Ahora en Odoo</th><th>Encontrado en la web</th></tr></thead><tbody>
      ${P.map((p, i) => { const w = W[p.product_id]; return `<tr><td><input type="checkbox" data-m="${i}" ${p.marcar ? 'checked' : ''}></td>
        <td>${p.tiene_foto ? `<img class="fi-img" src="/api/fichas/foto_odoo/${p.product_id}">` : '<span class="pc-que">sin foto</span>'}<br><b>${escH(p.nombre)}</b><br>
          <small>EAN: ${escH(p.ean) || '<span class="pc-que" style="display:inline">falta</span>'} · Ref.: ${escH(p.ref_interna) || '<span class="pc-que" style="display:inline">falta</span>'}${p.cod_proveedor ? ' · Cód. prov.: ' + escH(p.cod_proveedor) : ''}</small></td>
        <td>${!w ? '<small class="muted">—</small>' : w.error ? `<span class="err-t">${escH(w.error)}</span><small class="muted">${escH(w.nota || '')}</small>` : `
          ${w.foto_id ? `<img class="fi-img big" src="/api/fichas/foto/${w.foto_id}">` : `<span class="pc-que">sin foto válida</span>`}
          ${w.seguro === false ? '<div class="pc-aviso">⚠️ No está seguro de que sea el mismo: revísalo</div>' : ''}
          <div class="fi-d"><b>${escH(w.marca || '')} ${escH(w.nombre || '')}</b>
          ${w.url_ficha ? `<a target="_blank" rel="noopener" href="${escH(w.url_ficha)}">ver ficha</a>` : ''}<br>
          ${[['foto', w.foto_id && (p.tiene_foto ? 'cambiar foto' : 'poner foto')], ['ean', w.ean && !p.ean && 'EAN ' + w.ean], ['ref', !p.ref_interna && p.cod_proveedor && 'ref. ' + p.cod_proveedor],
             ['descripcion', w.descripcion && !p.descripcion && 'descripción'], ['proveedor', p.x_proveedor === false && 'proveedor'], ['tpv', p.en_tpv === false && 'disponible en TPV']]
            .filter(x => x[1]).map(([k, txt]) => `<label class="fi-op"><input type="checkbox" data-o="${i}" data-k="${k}" ${k === 'foto' && p.tiene_foto ? '' : 'checked'}> ${escH(txt)}</label>`).join('')}
          ${w.descripcion ? `<small class="muted">${escH(w.descripcion)}</small>` : ''}<small class="muted">${escH(w.nota || '')}</small></div>`}</td></tr>`; }).join('')}
      </tbody></table>
      <button class="ac-go" id="fi-bus">🔎 Buscar en la web los marcados</button> <button class="ac-go" id="fi-ap" ${Object.keys(W).length ? '' : 'hidden'}>✓ Guardar en Odoo lo marcado</button><div id="fi-res"></div>`;
    db.querySelectorAll('input[data-m]').forEach(c => c.onchange = () => P[c.dataset.m].marcar = c.checked);
    $('#fi-bus').onclick = async () => {
      const sel = P.filter(p => p.marcar); if (!sel.length) return alertBox('Marca algún artículo');
      $('#fi-bus').disabled = true; $('#fi-bus').textContent = 'Buscando…';
      try {
        const { trabajo } = await jpost('/api/fichas/buscar', { productos: sel });
        const tick = async () => {
          const t = await api('/api/fichas/trabajo/' + trabajo); Object.assign(W, t.res);
          if (!t.fin) { pinta(`<p class="pc-aviso">Buscando en las webs de los fabricantes: ${t.hechos} de ${t.total}… (tarda un poco, puedes dejarlo abierto)</p>`); $('#fi-bus').disabled = true; setTimeout(tick, 4000); }
          else pinta(`<p class="muted">Búsqueda terminada. Revisa y marca lo que quieras guardar.</p>`);
        };
        tick();
      } catch (e) { alertBox(e.message); $('#fi-bus').disabled = false; }
    };
    $('#fi-ap').onclick = async () => {
      const items = [];
      P.forEach((p, i) => { const w = W[p.product_id]; if (!w || w.error) return; const it = { product_id: p.product_id };
        db.querySelectorAll(`input[data-o="${i}"]:checked`).forEach(c => { const k = c.dataset.k;
          if (k === 'foto') { it.foto_id = w.foto_id; it.pisar_foto = p.tiene_foto; } if (k === 'ean') it.ean = w.ean; if (k === 'ref') it.ref = p.cod_proveedor;
          if (k === 'descripcion') it.descripcion = w.descripcion; if (k === 'proveedor') it.proveedor = d.proveedor; if (k === 'tpv') it.tpv = true; });
        if (Object.keys(it).length > 1) items.push(it); });
      if (!items.length) return alertBox('No hay nada marcado para guardar');
      $('#fi-ap').disabled = true;
      try { const r = await jpost('/api/fichas/aplicar', { items });
        $('#fi-res').innerHTML = `<div class="ac-docs"><b>✓ Guardado en Odoo</b>${r.hechos.map(h => '<br>' + escH(h)).join('')}${r.avisos.map(a => '<br>⚠️ ' + escH(a)).join('')}</div>`;
      } catch (e) { alertBox(e.message); $('#fi-ap').disabled = false; }
    };
  };
  pinta();
}
/* --- recepciones --- */
async function coRec() {
  try {
    const [albs, recs] = await Promise.all([api(`/api/compras/docs?tipo=albaran&estado=pendiente&company=${company}`), api(`/api/compras/recepciones?company=${company}`)]);
    CO_RECS = recs;
    $('#co-albs').innerHTML = albs.length ? '' : '<p class="empty">No hay albaranes esperando. Súbelos en "Subir PDF".</p>';
    albs.forEach(a => {
      const d = document.createElement('div'); d.className = 'co-alb' + (CO_ALB && CO_ALB.id === a.id ? ' on' : '');
      const nt = (a.nota || '').replace(/^✅ Cuadrado con (\S+): pendiente de que almacén cuente lo que llega y lo reciba \(Recepciones → ([^)]+)\)/, '⏳ SIN RECIBIR · falta contar el material y pulsar Recibir en $2 (ya está cruzado con el pedido $1)'),
        aviso = /^(NO HACE FALTA|YA RECIBIDO)/.test(nt);
      d.innerHTML = `<span class="ic">${aviso ? '⚠️' : '📦'}</span><div><b></b><small class="muted">${hora(a.subido)} · ${escH(a.usuario)}</small>${nt ? `<br><small style="color:${aviso ? '#c92a2a' : '#8a5a00'};font-weight:${aviso ? 600 : 400}">${escH(nt)}</small>` : ''}</div>
        <a class="lnk" target="_blank" rel="noopener" href="/api/compras/pdf/${a.id}">Ver</a><button class="lnk sel">${CO_ALB && CO_ALB.id === a.id ? 'Elegido ✓' : 'Recibir con este'}</button><button class="lnk del" title="Descartar">×</button>`;
      d.querySelector('b').textContent = a.nombre;
      d.querySelector('.sel').onclick = () => { CO_ALB = CO_ALB && CO_ALB.id === a.id ? null : a; coRec(); if (CO_ALB) alertBox('Ahora elige a la derecha el pedido que corresponde a este albarán'); };
      d.querySelector('.del').onclick = async () => { if (!confirm('¿Descartar este albarán? (no borra nada de Odoo)')) return; await fetch('/api/compras/docs/' + a.id, { method: 'DELETE' }); if (CO_ALB && CO_ALB.id === a.id) CO_ALB = null; coRec(); };
      $('#co-albs').appendChild(d);
    });
    coRecRender();
    coRecibidas();
  } catch (e) { showErr(e.message); }
}
async function coRecibidas() {   // lo que ya entró estos días (también lo que se recibió solo al subir el albarán): para quién es
  let box = $('#co-recib');
  if (!box) { $('#co-recs').insertAdjacentHTML('afterend', '<h3 style="margin-top:16px">✅ Recibido estos días</h3><div id="co-recib"></div>'); box = $('#co-recib'); }
  try {
    const l = await api(`/api/compras/recibidas?company=${company}`);
    const hh = s => { const d = new Date(s.replace(' ', 'T') + 'Z'); return d.toLocaleDateString('es-ES', { day: '2-digit', month: '2-digit' }) + ' ' + d.toLocaleTimeString('es-ES', { hour: '2-digit', minute: '2-digit' }); };
    box.innerHTML = l.map(r => `<div class="card" data-p="${r.id}" style="padding:8px 10px">
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap"><b>${escH(r.proveedor)}</b> <span class="muted">${escH(r.ref)} · ${escH(r.pedido)} · ${hh(r.cuando)}</span>
        ${r.solo ? '<span class="bdg b-ok" title="Se dio entrada sola al subir la foto del albarán">entrada automática con el albarán</span>' : ''}
        <span style="margin-left:auto"></span><button class="btn co-pq">🚚 Para quién es</button>${r.doc ? `<a class="lnk" target="_blank" href="/compras/informe/${r.doc}">📄 Informe</a>` : ''}</div>
      <div class="co-pqb"></div></div>`).join('') || '<p class="empty">Nada recibido estos días</p>';
    box.querySelectorAll('[data-p]').forEach(c => c.querySelector('.co-pq').onclick = async () => {
      const b = c.querySelector('.co-pqb');
      if (b.innerHTML) { b.innerHTML = ''; return; }
      b.innerHTML = '<p class="muted">Buscando quién lo esperaba…</p>';
      try { const sp = await api('/api/compras/servir_picking/' + c.dataset.p); b.innerHTML = sp.length ? coServirHTML(sp) : '<p class="muted">Nadie lo esperaba: es para stock (o ya está servido).</p>'; }
      catch (e) { b.innerHTML = `<p class="err">${escH(e.message)}</p>`; }
    });
  } catch (e) { box.innerHTML = `<p class="err">${escH(e.message)}</p>`; }
}
function coRecRender() {
  const q = ($('#co-rq').value || '').toLowerCase(), box = $('#co-recs'); box.innerHTML = '';
  const l = CO_RECS.filter(r => !q || [r.proveedor, r.ref, r.pedido, r.origen, ...r.lineas.map(x => x.producto)].join(' ').toLowerCase().includes(q));
  if (!l.length) box.innerHTML = '<p class="empty">No hay nada pendiente de llegar</p>';
  l.forEach(r => {
    const d = document.createElement('div'); d.className = 'card co-rcard' + (r.dias > 7 ? ' tarde' : '');
    d.innerHTML = `<div class="c1"><span class="ref"></span><span>${r.dias > 0 ? `<span class="bdg ${r.dias > 7 ? 'b-bad' : 'b-warn'}">${r.dias} días</span>` : `<span class="bdg b-ok">Previsto ${coDate(r.fecha)}</span>`}</span></div>
      <div class="cli"><b></b></div><div class="c3"><span>${escH(r.pedido || r.origen)}${r.pendiente_de ? ' · resto de ' + escH(r.pendiente_de) : ''}</span><span>${r.lineas.length} artículo${r.lineas.length > 1 ? 's' : ''}</span></div>
      ${r.doc ? `<div style="margin-top:4px;padding:4px 8px;border-radius:6px;background:#e6f4ea;color:#1e6b34;font-size:.88em;font-weight:600">📄 Albarán ya contrastado · NO subir el albarán: solo comprobar lo que ha llegado y Recibir</div>`
              : r.pendiente_de ? `<div style="margin-top:4px;padding:4px 8px;border-radius:6px;background:#fff4e0;color:#8a5a00;font-size:.88em;font-weight:600">⏳ Es lo que faltaba de ${escH(r.pendiente_de)}: comprobar y Recibir</div>`
              : `<div style="margin-top:4px;padding:4px 8px;border-radius:6px;background:#f1f3f5;color:#495057;font-size:.88em">📦 Sin albarán: al llegar, sube la foto del albarán en «Subir PDF»</div>`}`;
    d.querySelector('.ref').textContent = r.ref; d.querySelector('.cli b').textContent = r.proveedor;
    d.insertAdjacentHTML('beforeend', '<button class="lnk del co-rdel" title="No va a llegar: cancelar esta entrada en Odoo">🗑 Eliminar</button>');
    d.querySelector('.co-rdel').onclick = async ev => {
      ev.stopPropagation();
      if (!confirm(`¿Eliminar la entrada ${r.ref} de ${r.proveedor} (${r.pedido || r.origen})? Se cancela en Odoo: ya no se espera ese material. El pedido de compra no se borra.`)) return;
      try { await jpost(`/api/compras/recepciones/${r.id}/cancelar`, {}); CO_RECS = CO_RECS.filter(x => x.id !== r.id); coRecRender(); }
      catch (e) { alertBox(e.message); }
    };
    d.onclick = () => coRecibirOpen(r);
    box.appendChild(d);
  });
}
$('#co-rq').oninput = coRecRender;
function coServirHTML(sp) {   // tarjetas: clientes que salen enteros, tiendas, y clientes con más cosas pendientes; cada una abre el Panel AC aparte
  const t = x => `<a class="sv ${x.completo ? 'ok' : 'pa'}" href="/?r=sv#ac?q=${encodeURIComponent(x.ref)}" target="_blank" rel="noopener"><div class="sv-h"><b>${escH(x.quien)}</b><span>${escH(x.ref)} ↗</span></div>
    <ul>${x.llegan.map(l => `<li>${escH(l.producto)} <b>×${l.pendiente}</b></li>`).join('')}</ul>
    ${!x.completo ? `<div class="sv-f">Le falta: ${x.faltan.map(l => `${escH(l.producto.slice(0, 40))} ×${l.pendiente}`).join(', ')}</div>` : x.otras ? `<div class="sv-o">+ ${x.otras} artículo(s) más ya en stock: sale entero</div>` : ''}</a>`;
  const g = [['🟢 Clientes que ya se pueden servir enteros', sp.filter(x => x.tipo === 'cliente' && x.completo)], ['🏬 Tiendas', sp.filter(x => x.tipo === 'tienda')],
    ['🟠 Clientes con más cosas pendientes', sp.filter(x => x.tipo === 'cliente' && !x.completo)]];
  return '<h4>🚚 Ya se puede servir <small class="muted">(pulsa para abrir el pedido en el Panel AC, aparte)</small></h4>' +
    g.filter(([, l]) => l.length).map(([tt, l]) => `<h5>${tt} (${l.length})</h5><div class="svg">${l.map(t).join('')}</div>`).join('');
}
async function coRecibirDe(refs, did, pedido) {   // abrir la recepción de un pedido recién cuadrado, con su albarán
  try {
    const recs = await api(`/api/compras/recepciones?company=${company}`); CO_RECS = recs;
    const r = recs.find(x => refs.includes(x.ref)) || (pedido && recs.find(x => (x.pedido || '').split(' ')[0] === pedido));
    if (!r) { alertBox('Esa entrada ya no está pendiente de recibir'); return; }
    if (did) { const d = (await api(`/api/compras/docs?company=${company}`)).find(x => x.id === did); if (d) CO_ALB = d; }
    coRecibirOpen(r);
  } catch (e) { alertBox(e.message); }
}
function coRecibirOpen(r) {
  // el albarán elegido antes (de otra recepción) no se arrastra: si está cuadrado con OTRO pedido, fuera
  if (CO_ALB) {
    let cp = CO_ALB.compra; try { if (typeof cp === 'string') cp = JSON.parse(cp); } catch (e) { cp = null; }
    const ped = (r.pedido || '').split(' ')[0];
    if ((cp && cp.pedido && ped && cp.pedido !== ped) || (r.doc && CO_ALB.id !== r.doc.id)) CO_ALB = null;
  }
  if (!CO_ALB && r.doc) CO_ALB = r.doc;
  const db = $('#co-db');
  db.innerHTML = `<h3>${escH(r.ref)} · ${escH(r.proveedor)}</h3><p class="muted">${escH(r.pedido || r.origen)} · ${escH(r.empresa)}${CO_ALB ? ` · albarán: <a target="_blank" rel="noopener" href="/api/compras/pdf/${CO_ALB.id}">${escH(CO_ALB.nombre)}</a>` : ''}</p>
    ${CO_ALB ? `<iframe class="co-pdf" src="/api/compras/pdf/${CO_ALB.id}#view=FitH"></iframe>` : '<p class="hint">Consejo: elige primero el PDF en "Albaranes subidos sin recibir" y quedará adjunto a la recepción en Odoo.</p>'}
    ${r.doc ? '<p style="background:#e6f4ea;color:#1e6b34;padding:6px 10px;border-radius:6px;font-weight:600">📄 Este pedido ya está contrastado con su albarán (lo de la izquierda). Cuenta lo que ha llegado: cambia solo lo que falte y pulsa Recibir. No hace falta subir otra vez el albarán.</p>' : ''}
    <label class="co-alb-n">Nº de albarán del proveedor <input id="co-an" placeholder="A-695686"></label>
    <div class="co-q"><span class="muted">Viene puesto lo pedido: cambia solo lo que no haya llegado y pulsa Recibir.</span> <button class="lnk" id="co-todo" hidden>Ha llegado todo</button><button class="lnk" id="co-nada">Poner todo a 0</button> <span id="co-avq" class="bdg b-ok" hidden></span></div>
    <table class="co-t"><thead><tr><th>Artículo</th><th>Pedido</th><th>Ha llegado</th><th>Si no ha llegado todo</th></tr></thead><tbody>${r.lineas.map(l => `<tr><td></td><td>${l.pedido}</td>
      <td><input type="number" min="0" step="any" data-m="${l.move_id}" value="${l.pedido}"></td><td><select class="co-dst" data-d="${l.move_id}" hidden></select></td></tr>`).join('')}</tbody></table>
    <div class="co-ex"><b>➕ ¿Ha llegado algo que no está en el pedido?</b> <span class="muted">(material pedido de más para stock, o algo que no se leyó bien del albarán)</span>
      <div style="display:flex;gap:8px;margin:6px 0"><input id="co-exq" placeholder="Buscar artículo por nombre, referencia o código de barras" style="flex:1"></div>
      <div id="co-exr"></div><table class="co-t" id="co-ext" hidden><thead><tr><th>Artículo añadido</th><th>Ha llegado</th><th></th></tr></thead><tbody></tbody></table></div>
    <div class="co-falta"><b>Lo que no haya llegado</b> <span class="muted">(se puede cambiar línea a línea)</span>: <select id="co-dg"></select></div>
    <button id="co-ok" class="ac-go">✓ Recibir en Odoo</button><div id="co-res"></div>`;
  db.querySelectorAll('tbody tr').forEach((tr, i) => tr.firstChild.textContent = r.lineas[i].producto);
  let OPC = [['pendiente', 'Sigue pendiente en este pedido (llegará más tarde)'], ['nuevo', 'Dejar para el próximo pedido (nuevo, sin lanzar)'], ['cancelar', 'No vendrá: eliminarlo']];
  const opts = v => OPC.map(([k, t]) => `<option value="${k}" ${k === v ? 'selected' : ''}>${escH(t)}</option>`).join('');
  const dg = $('#co-dg');
  const refresca = () => db.querySelectorAll('tbody tr').forEach((tr, k) => {
    const i = tr.querySelector('input[data-m]'), s = tr.querySelector('select[data-d]'), falta = i.value !== '' && (parseFloat(i.value) || 0) < r.lineas[k].pedido;
    if (falta && s.hidden) { s.innerHTML = opts(dg.value); } s.hidden = !falta; tr.classList.toggle('co-falta-l', falta);
  });
  dg.innerHTML = opts('pendiente');
  {   // añadir a mano artículos que han llegado y no están en el pedido
    const q = $('#co-exq'), res = $('#co-exr'), tb = $('#co-ext');
    let tmo;
    q.oninput = () => { clearTimeout(tmo); const t = q.value.trim(); if (t.length < 2) { res.innerHTML = ''; return; }
      tmo = setTimeout(async () => {
        try { const ps = await api(`/api/ac/productos?q=${encodeURIComponent(t)}&company=${company}`);
          res.innerHTML = ps.length ? ps.map(p => `<button class="lnk" style="display:block;text-align:left" data-p="${p.id}">${escH(p.display_name)}</button>`).join('') : '<span class="muted">No encuentro ese artículo</span>';
          res.querySelectorAll('[data-p]').forEach(bt => bt.onclick = () => {
            if (tb.querySelector(`[data-x="${bt.dataset.p}"]`)) return;
            tb.hidden = false; const tr = document.createElement('tr');
            tr.innerHTML = `<td></td><td><input type="number" min="0" step="any" data-x="${bt.dataset.p}" value="1"></td><td><button class="lnk" style="color:#b00020">quitar</button></td>`;
            tr.firstChild.textContent = bt.textContent; tr.querySelector('button').onclick = () => { tr.remove(); tb.hidden = !tb.querySelector('tbody tr'); };
            tb.querySelector('tbody').appendChild(tr); tr.querySelector('input').focus(); tr.querySelector('input').select();
            res.innerHTML = ''; q.value = '';
          });
        } catch (e) { res.innerHTML = `<span class="err">${escH(e.message)}</span>`; }
      }, 300); };
  }
  dg.onchange = () => db.querySelectorAll('select[data-d]').forEach(s => { s.innerHTML = opts(dg.value); });
  db.querySelectorAll('input[data-m]').forEach(i => i.oninput = refresca);
  api(`/api/compras/recibir/destinos?picking_id=${r.id}&company=${company}`).then(ps => {
    if (!ps.length) return;
    const bor = ps.filter(p => !p.lanzado), lan = ps.filter(p => p.lanzado);
    OPC = [OPC[0]].concat(bor.map(p => ['po:' + p.id, `Dejar para el próximo pedido ${p.name} (sin lanzar, ${eur(p.base)})`]),
      bor.length ? [] : [OPC[1]], lan.map(p => ['po:' + p.id, `Pasar a ${p.name} (ya lanzado, ${eur(p.base)})`]), [OPC[OPC.length - 1]]);
    const v = dg.value; dg.innerHTML = opts(v);
    db.querySelectorAll('select[data-d]').forEach(s => { const x = s.value; s.innerHTML = opts(x); });
  }).catch(() => {});
  const avisa = t => { const b = $('#co-avq'); b.textContent = t; b.hidden = false; clearTimeout(b._t); b._t = setTimeout(() => b.hidden = true, 2500); };
  $('#co-todo').onclick = () => { db.querySelectorAll('input[data-m]').forEach((i, k) => i.value = r.lineas[k].pedido); refresca(); avisa(`✓ Marcado como llegado todo (${r.lineas.length} líneas)`); };
  $('#co-nada').onclick = () => { db.querySelectorAll('input[data-m]').forEach(i => i.value = 0); refresca(); avisa('Todo a 0: pon lo que ha llegado'); };
  $('#co-ok').onclick = async () => {
    const vac = [...db.querySelectorAll('input[data-m]')].filter(i => i.value === '').length;
    if (false && vac && !confirm(`Hay ${vac} línea(s) sin rellenar: se tomarán como NO llegadas. ¿Seguir? (Si ha llegado todo, pulsa «Ha llegado todo»)`)) return;
    const cant = {}, destinos = {}; db.querySelectorAll('input[data-m]').forEach(i => cant[i.dataset.m] = parseFloat(i.value) || 0);
    const extras = [...db.querySelectorAll('input[data-x]')].map(i => ({ product_id: +i.dataset.x, qty: parseFloat(i.value) || 0 })).filter(x => x.qty > 0);
    db.querySelectorAll('select[data-d]').forEach(s => { if (!s.hidden) destinos[s.dataset.d] = s.value; });
    db.querySelectorAll('input[data-m]').forEach(i => { if (i.value === '') destinos[i.dataset.m] = dg.value; });
    const nd = Object.values(destinos).filter(v => v === 'cancelar').length;
    if (nd && !confirm(`${nd} línea(s) que no han llegado se eliminarán del pedido. ¿Seguir?`)) return;
    $('#co-ok').disabled = true; $('#co-ok').textContent = 'Recibiendo…';
    try {
      const res = await jpost(`/api/compras/recibir?company=${company}`, { picking_id: r.id, cantidades: cant, extras, albaran: $('#co-an').value.trim(), doc_id: CO_ALB && CO_ALB.id, faltan: dg.value === 'cancelar' ? 'cancelar' : 'pendiente', destinos });
      CO_ALB = null;
      if (res.informe) window.open('/compras/informe/' + res.informe, '_blank');
      $('#co-res').innerHTML = `<div class="ac-docs"><b>✓ Recibido en Odoo.</b> ${res.queda_pendiente ? 'Lo que faltaba queda pendiente de recibir.' : 'No queda nada pendiente de esta entrada.'}
        ${(res.faltas || []).length ? '<br>' + res.faltas.map(f => `${escH(f.articulo)} (${f.cant}) → ${f.a === 'eliminado' ? 'eliminado' : escH(f.a)}`).join('<br>') : ''}
        <br>📄 El albarán queda guardado para que Mayte lo cuadre con la factura.
        ${res.informe ? `<br><a class="btn" target="_blank" href="/compras/informe/${res.informe}">📄 Ver el informe del albarán</a>` : ''}</div>
        ${(res.servir_pedidos || []).length ? `<div id="co-sv">${coServirHTML(res.servir_pedidos)}</div>` : res.servir.length ? '<p>Hay cosas que servir: <a class="btn" href="#ac">Panel AC</a></p>' : '<p class="muted">Nadie lo tenía pedido: queda en stock.</p>'}`;
      $('#co-ok').remove(); coRec();
      if (res.informe && (res.servir_pedidos || []).length) {   // al volver del Panel AC se actualiza: lo ya servido desaparece
        const upd = async () => { const b = $('#co-sv'); if (!b || document.visibilityState !== 'visible') return;
          try { const sp = await api('/api/compras/servir/' + res.informe); b.innerHTML = sp.length ? coServirHTML(sp) : '<p class="muted">✓ Ya está todo servido.</p>'; } catch (e) { } };
        document.addEventListener('visibilitychange', upd); window.addEventListener('focus', upd);
        const iv = setInterval(() => { if (!$('#co-sv')) return clearInterval(iv); upd(); }, 30000);
      }
    } catch (e) { alertBox(e.message); $('#co-ok').disabled = false; $('#co-ok').textContent = '✓ Recibir en Odoo'; }
  };
  $('#co-drawer').hidden = false;
}
$('#co-x').onclick = () => $('#co-drawer').hidden = true;
$('#co-drawer').onclick = e => { if (e.target.id === 'co-drawer') $('#co-drawer').hidden = true; };
/* --- facturas (Mayte) --- */
async function coFac() {
  const f = await coBadge(); if (!f) return;
  // un solo camino: se cuadran/validan en ⚖️ Cuadre; aquí solo lo ya validado, para contabilizar
  const lee = f.filter(x => x.estado === 'leyendo'), listas = f.filter(x => x.estado !== 'leyendo' && x.entrada_ok);
  const esp = f.filter(x => x.estado !== 'leyendo' && !x.entrada_ok);
  const ok = listas.filter(x => x.estado === 'ok'), dif = listas.filter(x => x.estado !== 'ok');
  $('#kf-o').textContent = ok.length; $('#kf-d').textContent = dif.length; $('#kf-e').textContent = esp.length; $('#kf-en').textContent = esp.length;
  $('#kf-oe').textContent = eur(ok.reduce((a, x) => a + x.total, 0));
  $('#kf-esp').hidden = true;   // lo que aún no has decidido no se enseña aquí: solo en ⚖️ Cuadre
  $('#kf-esp-l').innerHTML = (ADMIN ? '<p><button class="ac-go" onclick="coTab(\'cua\')">⚖️ Ir al Cuadre por proveedor</button></p>' : '<p class="muted">Las está cuadrando el administrador. En cuanto las valide aparecerán arriba para contabilizar.</p>')
    + esp.map(x => `<div class="fac-esp-r"><b>${escH(x.proveedor || 'Sin proveedor')}</b> · ${x.numero ? 'Nº ' + escH(x.numero) : '<i>sin nº</i>'} · ${coDate(x.fecha) || ''} · <b>${eur(x.total)}</b>
      ${x.pdf ? ` · <a class="lnk" target="_blank" rel="noopener" href="${ODOO}/web/content/${x.pdf}">PDF</a>` : ''}</div>`).join('');
  coAcr();
  const pinta = (k, l) => {
    const box = document.querySelector(`.col[data-k="${k}"] .cards`); box.innerHTML = l.length ? '' : '<p class="empty">Nada por aquí</p>';
    document.querySelector(`.col[data-k="${k}"] .n`).textContent = l.length;
    l.forEach(x => {
      const d = document.createElement('div'); d.className = 'card fcard ' + x.estado;
      const MARCA = { gasto: '🧾 Gasto sin entrada', recibido: '📦 Marcado como recibido', pedido: '⇄ Cruzada con pedido del almacén', validada: '⚖️ Cuadrada con sus albaranes', sin_cruzar: '✓ Validada sin cruzar' };
      const chipEntrada = x.marca && x.marca.tipo !== 'pedido' ? `<span class="chip verde" title="${escH(x.marca.usuario)}">${MARCA[x.marca.tipo]} · ${escH(x.marca.usuario)}</span>`
        : x.recepcion === 'recibido' ? '<span class="chip verde">✓ Material recibido</span>'
        : x.recepcion === 'pendiente' ? '<span class="chip rojo">Almacén no lo ha recibido todo</span>' : '<span class="chip rojo">Sin cuadrar con albarán / pedido</span>';
      d.innerHTML = `<div class="c1"><span class="ref"></span><b>${eur(x.total)}</b></div>
        <div class="cli">${x.numero ? 'Nº ' + escH(x.numero) : '<i>sin nº</i>'} · ${coDate(x.fecha) || '<i>sin fecha</i>'}${x.abono ? ' · <b>ABONO</b>' : ''}</div>
        <div class="chips">${x.pedidos.map(p => `<span class="chip">${escH(p)}</span>`).join('')}
          ${x.estado === 'leyendo' ? '' : chipEntrada}</div>
        ${x.estado !== 'leyendo' && x.marca && ADMIN ? `<div class="fent"><button class="lnk" data-a="quitar" title="Quita la validación y la devuelve a ⚖️ Cuadre por proveedor">↩ Devolver al Cuadre</button></div>` : ''}
        <div class="avs"></div>
        <div class="c3"><span class="emp"></span><span>${x.vence ? 'vence ' + coDate(x.vence) : ''}</span></div>
        <div class="fbtn">${x.pdf ? `<a class="lnk" target="_blank" rel="noopener" href="${ODOO}/web/content/${x.pdf}">Ver PDF</a>` : ''}
          <a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/action-account.action_move_in_invoice_type/${x.id}">Abrir en Odoo</a>
          ${x.estado !== 'leyendo' ? `<button class="okb">✓ OK, contabilizar</button>` : ''}</div>`;
      d.querySelector('.ref').textContent = x.proveedor; d.querySelector('.emp').textContent = x.empresa;
      const avs = d.querySelector('.avs');
      [...(x.estado !== 'leyendo' && x.faltan.length ? ['Falta: ' + x.faltan.join(', ')] : []), ...x.avisos].forEach(a => { const v = document.createElement('div'); v.className = 'av'; v.textContent = '⚠ ' + a; avs.appendChild(v); });
      d.querySelectorAll('.fent [data-a]').forEach(bt => bt.onclick = async () => {
        const a = bt.dataset.a;
        if (a === 'cuadrar') return coFacCuadrar(x);
        if (a === 'recibido' && !confirm('¿Confirmas que el material de esta factura ha llegado? Quedará apuntado a tu nombre.')) return;
        try { await jpost(`/api/compras/facturas/${x.id}/marcar`, { tipo: a === 'quitar' ? '' : a }); coFac(); } catch (e) { alertBox(e.message); }
      });
      const b = d.querySelector('.okb');
      if (b && !x.entrada_ok) { b.disabled = true; b.title = 'Primero: cuadrarla con su pedido, que almacén reciba el material, o marcarla como gasto / recibido'; }
      if (b) b.onclick = async () => {
        if (x.estado === 'diferencias' && !confirm('Esta factura tiene diferencias:\n\n' + [...x.faltan.map(f => 'Falta ' + f), ...x.avisos].join('\n') + '\n\n¿Contabilizarla igualmente?')) return;
        b.disabled = true; b.textContent = 'Contabilizando…';
        try { await jpost(`/api/compras/facturas/${x.id}/ok?company=${company}`, {}); alertBox(`Factura de ${x.proveedor} contabilizada`); coFac(); }
        catch (e) { alertBox(e.message); b.disabled = false; b.textContent = '✓ OK, contabilizar'; }
      };
      box.appendChild(d);
    });
  };
  pinta('f-ok', ok); pinta('f-dif', dif); pinta('f-lee', lee);
}
async function coFacCuadrar(x) {
  const db = $('#co-db'); $('#co-drawer').hidden = false;
  db.innerHTML = `<h3>Cuadrar factura · ${escH(x.proveedor)}</h3><p class="muted">Buscando pedidos de este proveedor…</p>`;
  try {
    const d = await api(`/api/compras/facturas/${x.id}/pedidos`);
    db.innerHTML = `<h3>Cuadrar factura · ${escH(x.proveedor)}</h3><p class="muted">Factura ${escH(d.factura.ref || '')} · base ${eur(d.factura.base)}. Marca el albarán o los albaranes (pedidos) que incluye esta factura: sus líneas pasan a ser lo recibido de ellos y se comprueba con lo que ha llegado.</p>
      ${d.pedidos.length ? d.pedidos.map(p => `<label class="co-alb ${p.coincide ? 'on' : ''}"><input type="checkbox" data-p="${p.id}" data-b="${p.base}" ${p.coincide ? 'checked' : ''}><span class="ic">🛒</span><div><b>${escH(p.name)}</b> ${p.ref ? `· albarán <b>${escH(p.ref)}</b>` : ''} ${p.coincide ? '<span class="bdg b-ok">mismo nº de documento</span>' : ''}
        <small class="muted">${escH(p.empresa || '')} · ${coDate(p.fecha)} · base ${eur(p.base)} · ${p.recibido === 'full' ? 'recibido' : p.recibido === 'partial' ? 'recibido en parte' : 'sin recibir'}</small></div></label>`).join('')
        + `<p id="fc-sum" class="muted"></p><button class="ac-go" id="fc-go">✓ Cuadrar la factura con los marcados</button>`
      : '<p class="empty">Este proveedor no tiene pedidos pendientes de facturar. Si es material, primero súbelo como albarán y cuádralo con su pedido; si es un gasto, márcala como gasto.</p>'}`;
    const chk = () => [...db.querySelectorAll('input[data-p]:checked')];
    const suma = () => { const s = chk().reduce((a, i) => a + (+i.dataset.b), 0), dif = Math.round((d.factura.base - s) * 100) / 100;
      $('#fc-sum') && ($('#fc-sum').innerHTML = chk().length ? `Marcados: ${chk().length} · suman ${eur(s)} · factura ${eur(d.factura.base)} · ${Math.abs(dif) < 0.02 ? '<b style="color:#1F7A4D">cuadra</b>' : `<b style="color:#b42318">diferencia ${eur(dif)}</b>`}` : 'Marca al menos uno'); };
    db.querySelectorAll('input[data-p]').forEach(i => i.onchange = suma); suma();
    const go = $('#fc-go'); if (go) go.onclick = async () => {
      const ids = chk().map(i => +i.dataset.p); if (!ids.length) return alertBox('Marca al menos un albarán');
      go.disabled = true;
      try { const r = await jpost(`/api/compras/facturas/${x.id}/enlazar`, { pedido_ids: ids });
        db.insertAdjacentHTML('beforeend', `<div class="ac-docs">✓ Factura cuadrada con ${escH(r.pedido)} · base ${eur(r.base)} (la del PDF era ${eur(x.base)}). Revisa la diferencia si la hay.</div>`); go.remove(); coFac(); coDocs();
      } catch (e) { alertBox(e.message); go.disabled = false; }
    };
  } catch (e) { db.innerHTML += `<p class="err">${escH(e.message)}</p>`; }
}
/* --- facturar albaranes (asistente de Nextdoo, con la empresa por defecto de cada cliente) --- */
let FA = null, FA_SIN = {}, FA_GIM = null;   // FA_SIN: encargos de tienda aún no entregados (pedido → texto)
async function faCargar() {
  $('#fa-l').innerHTML = '<p class="muted">Cargando albaranes…</p>'; $('#fa-out').innerHTML = '';
  try { FA = await api('/api/facturar/albaranes'); } catch (e) { $('#fa-l').innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  FA_TAR = {};
  if (!FA_GIM) { try { FA_GIM = new Set((await api('/api/ords/pide_ord')).ids); } catch (e) { FA_GIM = new Set(); } }
  try { FA_SIN = {}; (await api('/api/tienda/llegados_todos')).forEach(x => FA_SIN[x.ref] = x.directo ? 'sin albarán firmado' : 'sin recoger en ' + x.tienda_nombre); } catch (e) { }
  FA.grupos.forEach(g => g.albaranes.forEach(a => a.marcado = false));
  $('#fa-emp').innerHTML = '<option value="">la de cada cliente</option>' + FA.empresas.map(e => `<option value="${e.id}">${escH(e.nombre.split(' ')[0])}</option>`).join('');
  if (!$('#fa-fecha').value) $('#fa-fecha').value = new Date().toISOString().slice(0, 10);
  if (window.FA_ABRIR) {   // venimos del panel de Ventas: se deja solo ese cliente y se marcan sus albaranes
    const ab = window.FA_ABRIR; window.FA_ABRIR = null; const refs = new Set(ab.refs || []);
    let hay = false;
    FA.grupos.forEach(g => g.albaranes.forEach(a => { if (refs.has(a.ref) || refs.has(a.pedido)) { a.marcado = true; hay = true; } }));
    const g = FA.grupos.find(g => g.albaranes.some(a => a.marcado));
    $('#fa-q').value = g ? g.cliente : ab.cliente;
    if (!hay) $('#fa-q').value = ab.cliente;
  }
  faPinta();
}
// vuelve a leer los albaranes sin perder lo marcado ni la empresa elegida; marca los indicados y reabre uno
async function faRecargar(marcar = [], abrir = null) {
  const antes = {}, emp = {};
  (FA ? FA.grupos : []).forEach(g => { emp[g.partner_id] = g.empresa; g.albaranes.forEach(a => antes[a.id] = a.marcado); });
  try { FA = await api('/api/facturar/albaranes'); } catch (e) { return alertBox(e.message); }
  FA.grupos.forEach(g => { if (emp[g.partner_id]) g.empresa = emp[g.partner_id]; g.albaranes.forEach(a => a.marcado = !!antes[a.id] || marcar.includes(a.id)); });
  faPinta();
  if (abrir) { const l = document.querySelector(`.fa-ver[data-id="${abrir}"]`); if (l) faVer(abrir, l); }
}
let FA_TAB = 'alb';
function faTab(t) {
  FA_TAB = t;
  document.querySelectorAll('.fa-tabs button').forEach(b => b.classList.toggle('on', b.dataset.t === t));
  ['alb', 'env', 'ent'].forEach(k => $('#co-' + k).hidden = k !== t);
  ({ alb: faCargar, env: feCargar, ent: enCargar })[t]();
}
document.querySelectorAll('.fa-tabs button').forEach(b => b.onclick = () => faTab(b.dataset.t));
function faOpen() { faTab(window.FA_ABRIR ? 'alb' : FA_TAB); }
$('#fa-emp').onchange = () => { const v = +$('#fa-emp').value; if (!v) return; FA.grupos.forEach(g => { if (g.albaranes.some(a => a.marcado)) g.empresa = v; }); $('#fa-emp').value = ''; faPinta(); };
let FE = [];
async function feCargar() {
  const marc = new Set(FE.filter(f => f.marcado).map(f => f.id));
  try { FE = await api('/api/facturar/sin_enviar'); FE.forEach(f => { if (marc.has(f.id) && f.email) f.marcado = true; }); } catch (e) { $('#fe-l').innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  $('#fe-n').textContent = FE.length;
  $('#fe-l').innerHTML = FE.length ? `<table class="co-t pc-t"><tbody>${FE.map((f, i) => `<tr><td><input type="checkbox" data-f="${i}" ${f.marcado ? 'checked' : ''}></td>
    <td><a href="#" class="lnk fe-ver" data-v="${i}"><b>${escH(f.nombre)}</b></a>${f.abono ? ' <span class="bdg b-warn">abono</span>' : ''}</td><td>${escH(f.cliente)}</td><td>${f.email ? escH(f.email) : `<a href="#" class="lnk fe-ver" data-v="${i}"><span class="err-t" style="display:inline">sin email · añadir</span></a>`}</td>
    <td>${coDate(f.fecha)}</td><td>${escH(f.empresa)}</td><td>${eur(f.total)}</td></tr><tr class="fe-det" id="fe-det-${i}" hidden><td colspan="7"></td></tr>`).join('')}</tbody></table>` : '<p class="empty">Todas las facturas están enviadas</p>';
  $('#fe-l').querySelectorAll('[data-f]').forEach(c => c.onchange = () => FE[c.dataset.f].marcado = c.checked);
  $('#fe-l').querySelectorAll('.fe-ver').forEach(a => a.onclick = e => { e.preventDefault(); feVer(+a.dataset.v); });
}
async function feVer(i) {
  const tr = $('#fe-det-' + i), td = tr.firstElementChild, f = FE[i];
  if (!tr.hidden) { tr.hidden = true; return; }
  tr.hidden = false; td.innerHTML = '<p class="muted">Cargando…</p>';
  try {
    const d = await api(`/api/facturar/factura/${f.id}`);
    td.innerHTML = `<div class="det-box"><div class="det-top"><b>${escH(d.nombre)}</b> · ${escH(d.cliente)} · ${coDate(d.fecha)}${d.origen ? ' · ' + escH(d.origen) : ''}
        <a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/action-account.action_move_out_invoice_type/${d.id}">abrir en Odoo ↗</a></div>
      <div class="det-mail">✉️ Email del cliente <input type="email" value="${escH(d.email)}" placeholder="facturas@cliente.es"><button class="ac-go">Guardar email</button><span class="muted"></span></div>
      <table class="co-t"><thead><tr><th>Concepto</th><th class="num">Cant.</th><th class="num">Precio</th><th class="num">Dto.</th><th class="num">Importe</th></tr></thead><tbody>
      ${d.lineas.map(l => `<tr><td>${escH(l.articulo)}</td><td class="num">${+l.cantidad}</td><td class="num">${eur(l.precio)}</td><td class="num">${l.dto ? l.dto + '%' : ''}</td><td class="num">${eur(l.importe)}</td></tr>`).join('')}
      </tbody></table><div class="det-tot">Base ${eur(d.base)} · IVA ${eur(d.iva)} · <b>Total ${eur(d.total)}</b></div></div>`;
    const inp = td.querySelector('input'), msg = td.querySelector('.det-mail .muted');
    td.querySelector('.det-mail button').onclick = async () => {
      try { const r = await jpost('/api/facturar/email', { partner_id: d.partner_id, email: inp.value });
        FE.filter(x => x.cliente === f.cliente).forEach(x => { x.email = r.email; x.marcado = true; });
        msg.textContent = '✅ guardado en la ficha del cliente'; setTimeout(() => feCargar(), 900);
      } catch (e) { msg.textContent = '❌ ' + e.message; }
    };
  } catch (e) { td.innerHTML = `<p class="err">${escH(e.message)}</p>`; }
}
$('#fe-all').onchange = e => { FE.forEach(f => f.marcado = !!f.email && e.target.checked); feCargar2(); };
function feCargar2() { $('#fe-l').querySelectorAll('[data-f]').forEach(c => c.checked = !!FE[c.dataset.f].marcado); }
$('#fe-ya').onclick = async () => {
  const ids = FE.filter(f => f.marcado).map(f => f.id); if (!ids.length) return alertBox('Marca alguna factura');
  if (!confirm(`¿Dar por enviada${ids.length > 1 ? 's' : ''} ${ids.length} factura(s)? No se manda nada; solo salen de esta lista.`)) return;
  try { const r = await jpost('/api/facturar/dar_enviada', { ids }); $('#fe-res').textContent = `${r.n} dada(s) por enviada(s)`; await feCargar(); }
  catch (e) { alertBox(e.message); }
};
$('#fe-go').onclick = async () => {
  const ids = FE.filter(f => f.marcado && f.email).map(f => f.id); if (!ids.length) return alertBox('Marca alguna factura con email');
  if (!confirm(`¿Enviar ${ids.length} factura(s) por email a sus clientes?`)) return;
  $('#fe-go').disabled = true; $('#fe-res').textContent = 'Enviando…';
  try { const r = await jpost('/api/facturar/enviar', { ids });
    $('#fe-res').textContent = `${r.enviadas.length} enviadas` + (r.errores.length ? ` · ${r.errores.length} con problema: ${r.errores.join(' | ')}` : '');
    await feCargar();
  } catch (e) { alertBox(e.message); } finally { $('#fe-go').disabled = false; }
};
function faPinta() {
  const q = ($('#fa-q').value || '').toLowerCase();
  const opt = sel => FA.empresas.map(e => `<option value="${e.id}" ${e.id === sel ? 'selected' : ''}>${escH(e.nombre.split(' ')[0])}</option>`).join('');
  const ftr = $('#fa-ftr') && $('#fa-ftr').checked, fco = $('#fa-fco') && $('#fa-fco').checked, fsi = $('#fa-fsi') && $('#fa-fsi').checked;
  const gs = FA.grupos.filter(g => !q || (g.cliente + ' ' + g.albaranes.map(a => a.ref + ' ' + a.pedido + ' ' + (a.entrega || '') + ' ' + (a.ord || '')).join(' ')).toLowerCase().includes(q))
    .filter(g => !ftr || (FA_FP[g.partner_id + ':' + g.empresa] || {}).tipo === 'Transferencia')
    .filter(g => { if (!fco && !fsi) return true; if (!faPide(g)) return false; const falta = g.albaranes.some(a => !a.ord); return (fco && !falta) || (fsi && falta); });
  $('#fa-l').innerHTML = gs.length ? gs.map(g => { const i = FA.grupos.indexOf(g); return `<div class="fa-g">
      <div class="fa-h"><label><input type="checkbox" data-g="${i}" ${g.albaranes.every(a => a.marcado) ? 'checked' : ''}></label> <a href="#" class="fa-cli" data-g="${i}" title="Ver o cambiar la forma de pago" style="font-weight:700;color:inherit">${escH(g.cliente)}</a>
        ${faFp(g)}${faPend(g)}${typeof tareaMarca === 'function' ? tareaMarca(FA_TAR['cli:' + g.partner_id]) : ''}<span>${eur(g.total)}</span><select data-e="${i}">${opt(g.empresa)}</select><small class="muted">${g.ultima ? 'última: ' + escH(g.ultima) : 'sin facturas anteriores'}</small></div>
      ${g.albaranes.map((a, k) => `<div class="fa-arow"><label class="fa-a"><input type="checkbox" data-g="${i}" data-k="${k}" ${a.marcado ? 'checked' : ''}> ${escH(a.ref)} · ${escH(a.pedido)} · ${coDate(a.fecha)} · ${eur(a.importe)}
        ${a.almacen.startsWith('AC') ? '' : `<span class="bdg b-warn">sale de ${escH(a.almacen)}</span>`}${(FA_SIN || {})[a.pedido] ? `<span class="bdg b-warn" title="Encargo de tienda: aún no consta entregado al cliente">⏳ ${escH(FA_SIN[a.pedido])}</span>` : ''}</label> <a href="#" class="lnk fa-ver" data-id="${a.id}">ver qué lleva</a>
        ${a.entrega || (a.ord && !faPide(g)) ? `<div style="margin:1px 0 0 26px;font-size:.86em;color:#355">${a.entrega ? '📍 ' + escH(a.entrega) : ''}${a.ord && !faPide(g) ? ` <b style="color:#7a4a00">· ORD ${escH(a.ord)}</b>` : ''}</div>` : ''}
        ${faPide(g) ? `<div class="fa-ordrow" data-id="${a.id}" data-p="${g.partner_id}" style="margin:3px 0 2px 26px;display:flex;gap:6px;align-items:center;flex-wrap:wrap;font-size:.9em">
          ${a.ord ? `<span style="background:#e6f4ea;color:#1e8e3e;border:1px solid #1e8e3e;border-radius:6px;padding:1px 8px;font-weight:700">✅ ORD ${escH(a.ord)}</span>`
                  : `<span style="background:#fdecea;color:#b00020;border:1px solid #b00020;border-radius:6px;padding:1px 8px;font-weight:700">❌ SIN ORD</span>`}
          <input class="fa-oi" placeholder="ORD…" value="${escH(a.ord || '')}" style="width:130px"><button class="btn fa-og">Guardar</button>
          <button class="lnk fa-ob">🔍 buscar en correos</button><span class="fa-or"></span></div>` : ''}
        <div class="fa-det" id="fa-det-${a.id}" hidden></div></div>`).join('')}
      <div class="fa-tarea" data-g="${i}" data-k="fa${i}" style="text-align:right;margin-top:4px"></div></div>`; }).join('')
    : '<p class="empty">No hay albaranes pendientes de facturar</p>';
  $('#fa-l').querySelectorAll('.fa-ver').forEach(x => x.onclick = e => { e.preventDefault(); faVer(+x.dataset.id, x); });
  if (typeof tareaRapida === 'function') $('#fa-l').querySelectorAll('.fa-tarea').forEach(h => { const g = FA.grupos[h.dataset.g];
    const tienda = { T1: 'tienda1', T2: 'tienda2', T3: 'tiendalogipaper', VP: 'tiendalogipaper' }[((g.albaranes.find(a => !a.almacen.startsWith('AC')) || {}).almacen || '').split('/')[0]];
    tareaRapida(h, `${g.cliente} · ${g.albaranes.map(a => a.ref + ' (' + a.pedido + ', ' + eur(a.importe) + ')').join(', ')}:\n`, tienda, 'cli:' + g.partner_id,
      () => { delete FA_TAR._ok; faTarCarga(); }); });
  faTarCarga();
  $('#fa-l').querySelectorAll('.fa-cli').forEach(x => x.onclick = e => { e.preventDefault(); faCliFp(FA.grupos[x.dataset.g], x); });
  faFpCarga(); faPendCarga();
  $('#fa-l').querySelectorAll('.fa-ordrow').forEach(r => {
    const id = +r.dataset.id, out = r.querySelector('.fa-or');
    const guardar = async o => { o = (o || '').trim(); if (!o) return alertBox('Escribe la ORD');
      try { await jpost(`/api/facturar/albaran/${id}/cambiar`, { ord: o });
        FA.grupos.forEach(g => g.albaranes.forEach(a => { if (a.id === id) a.ord = o; })); faPinta(); } catch (e) { alertBox(e.message); } };
    r.querySelector('.fa-og').onclick = () => guardar(r.querySelector('.fa-oi').value);
    r.querySelector('.fa-ob').onclick = async () => { out.innerHTML = '<span class="muted">buscando…</span>';
      try { const L = await api('/api/ords/de_cliente?partner_id=' + r.dataset.p);
        out.innerHTML = L.length ? '<div style="width:100%">' + L.map(x => `<div style="margin:2px 0"><button class="btn" data-o="${escH(x.ord)}">usar ${escH(x.ord)}</button>
            <small>${escH(x.fecha)} · ${escH(x.de)} · ${escH(x.asunto || '')}${x.ya_usada ? ` · <b style="color:#b00020">ya puesta en ${escH(x.ya_usada)}</b>` : ''}</small></div>`).join('') + '</div>'
          : '<span class="muted">No ha llegado ninguna ORD de este cliente en los últimos 45 días</span>';
        out.querySelectorAll('[data-o]').forEach(b => b.onclick = () => guardar(b.dataset.o)); }
      catch (e) { out.innerHTML = `<span class="err">${escH(e.message)}</span>`; } };
  });
  $('#fa-l').querySelectorAll('select[data-e]').forEach(s => s.onchange = () => { FA.grupos[s.dataset.e].empresa = +s.value; faPinta(); });
  $('#fa-l').querySelectorAll('input[data-g]').forEach(c => c.onchange = () => {
    const g = FA.grupos[c.dataset.g];
    if (c.dataset.k === undefined) g.albaranes.forEach(a => a.marcado = c.checked); else g.albaranes[c.dataset.k].marcado = c.checked;
    faPinta();
  });
  faRes();
}
async function faVer(id, enl) {
  const box = $('#fa-det-' + id);
  if (!box.hidden) { box.hidden = true; enl.textContent = 'ver qué lleva'; return; }
  box.hidden = false; enl.textContent = 'ocultar'; box.innerHTML = '<p class="muted">Cargando…</p>';
  try {
    const d = await api(`/api/facturar/albaran/${id}`);
    box.innerHTML = `<div class="det-box"><div class="det-top"><b>${escH(d.nombre)}</b> · ${escH(d.pedido)} · ${coDate(d.fecha)} · sale de ${escH(d.almacen)}
        <a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/action-stock.action_picking_tree_all/${d.id}">abrir en Odoo ↗</a></div>
      ${d.entrega ? `<div style="margin:4px 0;font-size:.92em">📍 <b>Entrega:</b> ${escH(d.entrega)}</div>` : ''}
      ${d.sale_id ? `<div style="margin:6px 0;display:flex;gap:6px;align-items:center;flex-wrap:wrap"><b>📄 ORD / nº pedido cliente</b>
        <input class="fa-ord" value="${escH(d.ord || '')}" placeholder="Ej. ORD12345" style="min-width:180px"> <button class="btn fa-ord-ok">Guardar ORD</button> <span class="muted fa-msg"></span></div>` : ''}
      <table class="co-t"><thead><tr><th>Artículo</th><th class="num">Cant.</th><th class="num">Precio</th><th class="num">Dto. %</th><th class="num">Importe</th></tr></thead><tbody>
      ${d.lineas.map(l => `<tr><td>${escH(l.articulo)}${l.detalle ? `<div style="color:#5a4a7a;font-style:italic;white-space:pre-wrap;font-size:.92em">📝 ${escH(l.detalle)}</div>` : ''}</td><td class="num">${+l.cantidad} ${escH(l.ud)}</td>
        <td class="num">${l.sale_line_id ? `<input type="number" min="0" step="0.0001" value="${+l.precio || ''}" placeholder="precio" data-slp="${l.sale_line_id}" style="width:84px;text-align:right${+l.precio ? '' : ';border-color:#e8590c;background:#fff4e6'}">` : (l.precio ? eur(l.precio) : '—')}</td>
        <td class="num">${l.sale_line_id ? `<input type="number" min="0" max="100" step="0.01" value="${+l.dto || 0}" data-sl="${l.sale_line_id}" style="width:64px;text-align:right">` : (l.dto ? l.dto + '%' : '')}</td>
        <td class="num">${eur(l.importe)} ${l.sale_line_id && d.sale_id ? `<a href="#" class="fa-del" data-sl="${l.sale_line_id}" data-n="${escH(l.articulo)}" title="Quitar esta línea del pedido" style="text-decoration:none;margin-left:4px">🗑</a>` : ''}</td></tr>`).join('')}
      </tbody></table><div class="det-tot"><b>Total sin IVA ${eur(d.total)}</b></div>
      ${d.sale_id ? `<div class="fa-add" style="margin-top:8px;border-top:1px dashed #ddd;padding-top:6px"><b>➕ Añadir un artículo que se quedó sin poner</b> <small class="muted">(se añade al pedido ${escH(d.pedido)} y se factura junto)</small>
        <input class="fa-aq" placeholder="nombre, referencia o código de barras" autocomplete="off" style="width:100%;box-sizing:border-box;margin-top:4px"><div class="fa-as"></div></div>` : ''}</div>`;
    const aq = box.querySelector('.fa-aq');
    if (aq) { let ta; const as = box.querySelector('.fa-as');
      aq.oninput = () => { clearTimeout(ta); ta = setTimeout(async () => {
        const q = aq.value.trim(); if (q.length < 2) return as.innerHTML = '';
        try { const r = (await api(`/api/articulos?q=${encodeURIComponent(q)}`)).articulos || [];
          as.innerHTML = r.slice(0, 10).map(p => `<div style="display:flex;justify-content:space-between;gap:8px;align-items:center;padding:3px 0;border-bottom:1px dashed #eee">
            <span><b>${escH(p.nombre)}</b> <small class="muted">${escH(p.ref || '')}</small></span>
            <span style="white-space:nowrap">cant. <input type="number" class="q" min="0" step="any" value="1" style="width:56px"> precio <input type="number" class="pr" step="0.0001" placeholder="${p.pvp ?? ''}" title="Vacío = el precio que le toca al cliente" style="width:76px">
            <button class="btn" data-p="${p.id}">Añadir</button></span></div>`).join('') || '<small class="muted">Nada</small>';
          as.querySelectorAll('[data-p]').forEach(bt => bt.onclick = async () => {
            const sp = bt.parentElement; bt.disabled = true; bt.textContent = 'Añadiendo…';
            try {
              const r = await jpost(`/api/facturar/albaran/${id}/anadir`, { product_id: +bt.dataset.p, qty: sp.querySelector('.q').value, precio: sp.querySelector('.pr').value });
              alertBox(r.servicio ? 'Añadido. Es un servicio: entrará en la factura de este albarán.' : `Añadido y entregado en el albarán ${r.albaran}, que queda marcado para facturarse junto.`);
              await faRecargar([id, ...(r.picking_ids || [])], id);
            } catch (e) { alertBox(e.message); bt.disabled = false; bt.textContent = 'Añadir'; }
          });
        } catch (e) { as.innerHTML = `<small class="err">${escH(e.message)}</small>`; } }, 300); };
    }
    const ok = box.querySelector('.fa-ord-ok');
    if (ok) ok.onclick = async () => { ok.disabled = true;
      try { await jpost(`/api/facturar/albaran/${id}/cambiar`, { ord: box.querySelector('.fa-ord').value }); box.querySelector('.fa-msg').textContent = '✅ ORD guardada'; }
      catch (e) { alertBox(e.message); } ok.disabled = false; };
    const recarga = async () => {
      box.hidden = true; await faVer(id, enl);
      const nd = await api(`/api/facturar/albaran/${id}`);
      FA.grupos.forEach(g => g.albaranes.forEach(a => { if (a.id === id) { a.importe = nd.total; g.total = g.albaranes.reduce((s, x) => s + x.importe, 0); } }));
      faRes();
    };
    box.querySelectorAll('input[data-slp]').forEach(i => i.onchange = async () => {
      const dto = box.querySelector(`input[data-sl="${i.dataset.slp}"]`);
      try { await jpost(`/api/facturar/albaran/${id}/cambiar`, { sale_line_id: +i.dataset.slp, precio: i.value, dto: dto ? dto.value : 0 }); await recarga(); }
      catch (e) { alertBox(e.message); }
    });
    box.querySelectorAll('.fa-del').forEach(a => a.onclick = async e => { e.preventDefault();
      if (!confirm(`¿Quitar «${a.dataset.n}» del pedido ${d.pedido}?\n\nYa está servida: se deshace su entrega y no se facturará.`)) return;
      try { await jpost(`/api/ventas/${d.sale_id}/lineas`, { accion: 'quitar', line_id: +a.dataset.sl }); await recarga(); }
      catch (er) { alertBox(er.message); }
    });
    box.querySelectorAll('input[data-sl]').forEach(i => i.onchange = async () => {
      try { await jpost(`/api/facturar/albaran/${id}/cambiar`, { sale_line_id: +i.dataset.sl, dto: i.value });
        box.hidden = true; await faVer(id, enl);
        const nd = await api(`/api/facturar/albaran/${id}`);
        FA.grupos.forEach(g => g.albaranes.forEach(a => { if (a.id === id) { a.importe = nd.total; g.total = g.albaranes.reduce((s, x) => s + x.importe, 0); } }));
        faRes(); }
      catch (e) { alertBox(e.message); }
    });
  } catch (e) { box.innerHTML = `<p class="err">${escH(e.message)}</p>`; }
}
function faRes() {
  const por = {};
  FA.grupos.forEach(g => g.albaranes.filter(a => a.marcado).forEach(a => { const e = FA.empresas.find(x => x.id === g.empresa); const k = e ? e.nombre.split(' ')[0] : g.empresa; por[k] = (por[k] || 0) + a.importe; }));
  $('#fa-res').textContent = Object.keys(por).length ? 'Marcado: ' + Object.entries(por).map(([k, v]) => `${k} ${eur(v)}`).join(' · ') + ' (sin IVA)' : 'Marca los albaranes que quieras facturar';
}
$('#fa-q').oninput = () => FA && faPinta();
['#fa-ftr', '#fa-fco', '#fa-fsi'].forEach(x => { const c = $(x); if (c) c.onchange = () => FA && faPinta(); });
// Forma de pago del cliente (en la empresa que factura): Transferencia / Banco / Contado
let FA_FP = {};
function faFp(g) { const f = FA_FP[g.partner_id + ':' + g.empresa]; if (!f) return '<span class="fa-fp muted" style="font-size:.85em">…</span>';
  const col = { Contado: '#b45309', Banco: '#1a73e8', Transferencia: '#1e8e3e', Tarjeta: '#6a1b9a' }[f.tipo] || '#b00020';
  return `<span title="${escH(f.nombre || 'Sin forma de pago en la ficha')}" style="font-size:.85em;font-weight:700;color:${col};border:1px solid ${col};border-radius:6px;padding:0 6px">💳 ${escH(f.tipo)}</span>`; }
async function faFpCarga() {
  const falta = [...new Set(FA.grupos.map(g => g.partner_id + ':' + g.empresa).filter(k => !FA_FP[k]))];
  if (!falta.length) return;
  try { Object.assign(FA_FP, await api('/api/clientes/forma_pago?q=' + falta.join(','))); falta.forEach(k => FA_FP[k] = FA_FP[k] || { tipo: 'Sin forma de pago', nombre: '' }); faPinta(); } catch (e) { }
}
async function faCliFp(g, el) {
  const k = g.partner_id + ':' + g.empresa, f = FA_FP[k] || {};
  let T; try { T = await api('/api/clientes/terminos?empresa=' + g.empresa); } catch (e) { return alertBox(e.message); }
  const box = document.createElement('div');
  box.style.cssText = 'margin:6px 0 4px 26px;padding:8px;border:1px solid #ddd;border-radius:8px;background:#fafafa;display:flex;gap:6px;align-items:center;flex-wrap:wrap';
  box.innerHTML = `<b>💳 Forma de pago de ${escH(g.cliente)}</b> <small class="muted">(en ${escH((FA.empresas.find(e => e.id === g.empresa) || {}).nombre || '')})</small>
    <select>${T.map(t => `<option value="${t.id}" ${t.id === f.id ? 'selected' : ''}>${escH(t.nombre)} · ${escH(t.tipo)}</option>`).join('')}${f.id ? '' : '<option selected disabled>— sin forma de pago —</option>'}</select>
    <button class="ac-go">Guardar</button> <button class="lnk">cerrar</button>
    <a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/contacts/${g.partner_id}">ficha en Odoo ↗</a>`;
  const prev = el.closest('.fa-g').querySelector('.fa-fpbox'); if (prev) { prev.remove(); return; }
  box.className = 'fa-fpbox'; el.closest('.fa-h').after(box);
  box.querySelector('.lnk').onclick = () => box.remove();
  box.querySelector('.ac-go').onclick = async () => { const tid = +box.querySelector('select').value; if (!tid) return;
    try { const r = await jpost('/api/clientes/forma_pago', { partner_id: g.partner_id, empresa: g.empresa, term_id: tid }); FA_FP[k] = r; faPinta(); }
    catch (e) { alertBox(e.message); } };
}
// Tareas ya pedidas sobre cada cliente
let FA_TAR = {};
async function faTarCarga() {
  if (FA_TAR._ok) return;
  try { const r = await api('/api/tareas/refs?refs=' + [...new Set(FA.grupos.map(g => 'cli:' + g.partner_id))].join(','));
    // las pedidas antes de que se guardara el cliente: se reconocen por el texto («Cliente · albaranes…»)
    try { const D = await api('/api/tareas'); const nom = Object.fromEntries((D.destinos || []).map(d => [d.u, d.nombre]));
      D.tareas.filter(t => !t.ref && t.para).forEach(t => { const g = FA.grupos.find(g => t.texto.startsWith(g.cliente + ' · ')); if (!g) return;
        (r['cli:' + g.partner_id] = r['cli:' + g.partner_id] || []).push({ id: t.id, para: nom[t.para] || t.para, texto: t.texto, estado: t.estado, creada: t.creada,
          msgs: (t.msgs || []).map(m => ({ de: nom[m.de] || (m.de === 'administrador' ? 'Juan' : m.de), texto: m.texto })) }); }); } catch (e) { }
    FA_TAR = Object.assign(r, { _ok: true }); faPinta(); } catch (e) { FA_TAR = { _ok: true }; }
}
// Más material del cliente sin servir (pedidos) o presupuestos vivos: por si conviene esperar y facturar todo junto
let FA_PEND = {};
function faPend(g) { const d = FA_PEND[g.partner_id]; if (!d) return '';
  const mios = new Set(g.albaranes.map(a => a.pedido));
  const ped = d.pedidos.filter(p => !mios.has(p.nombre) || p.parcial), pre = d.presupuestos;
  const t = (l) => l.map(p => `${p.nombre} · ${p.fecha.split('-').reverse().join('/')} · ${eur(p.importe)}${p.parcial ? ' (servido en parte)' : ''}`).join('\n');
  return (ped.length ? `<a class="fa-pd" href="#" onclick="event.preventDefault();alertBox(this.title)" title="${escH('Pedidos sin servir del todo:\n' + t(ped))}" style="font-size:.85em;font-weight:700;color:#7a4a00;border:1px solid #e0a800;background:#fff8e1;border-radius:6px;padding:0 6px;text-decoration:none">📦 ${ped.length} pedido${ped.length > 1 ? 's' : ''} sin servir · ${eur(ped.reduce((a, p) => a + p.importe, 0))}</a>` : '')
    + (pre.length ? ` <span onclick="alertBox(this.title)" title="${escH('Presupuestos vivos:\n' + t(pre))}" style="cursor:pointer;font-size:.85em;font-weight:700;color:#5a3e8a;border:1px solid #b39ddb;background:#f3eefc;border-radius:6px;padding:0 6px">📝 ${pre.length} presupuesto${pre.length > 1 ? 's' : ''} · ${eur(pre.reduce((a, p) => a + p.importe, 0))}</span>` : '');
}
async function faPendCarga() {
  const falta = [...new Set(FA.grupos.map(g => g.partner_id).filter(p => !FA_PEND[p]))];
  if (!falta.length) return;
  try { Object.assign(FA_PEND, await api('/api/clientes/pendientes?ids=' + falta.join(','))); falta.forEach(p => FA_PEND[p] = FA_PEND[p] || { pedidos: [], presupuestos: [] }); faPinta(); } catch (e) { falta.forEach(p => FA_PEND[p] = { pedidos: [], presupuestos: [] }); }
}
function faPide(g) { return !!(FA_GIM && FA_GIM.has(g.partner_id)); }
async function faFacturar(modo) {
  const sin = FA.grupos.filter(faPide).flatMap(g => g.albaranes.filter(a => a.marcado && !a.ord).map(a => `${g.cliente}: ${a.ref} (${a.pedido})`));
  if (sin.length && !confirm(`⚠️ Estos albaranes de clientes que piden ORD no la llevan y el Grupo Gimeno rechazará la factura:\n${sin.join('\n')}\n\n¿Facturar igualmente?`)) return;
  const grupos = FA.grupos.map(g => ({ empresa: g.empresa, picking_ids: g.albaranes.filter(a => a.marcado).map(a => a.id) })).filter(g => g.picking_ids.length);
  if (!grupos.length) return alertBox('Marca algún albarán');
  const fch = $('#fa-fecha').value ? coDate($('#fa-fecha').value) : 'hoy';
  if (!confirm((modo === 'directo' ? '¿Facturar y contabilizar directamente los albaranes marcados' : '¿Crear las facturas en borrador') + ` con fecha ${fch}?`)) return;
  $('#fa-out').innerHTML = '<p class="muted">Facturando en Odoo…</p>';
  try {
    const r = await jpost('/api/facturar/albaranes', { grupos, modo, fecha: $('#fa-fecha').value });
    $('#fa-out').innerHTML = `<div class="ac-docs"><b>✓ Hecho</b>${r.hechos.map(h => h.facturas.map(f => `<br>${escH(f.nombre)} · ${escH(f.cliente)} · ${eur(f.total)} ${f.estado === 'draft' ? '(borrador)' : ''}
      <a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/action-account.action_move_out_invoice_type/${f.id}">abrir</a>`).join('') + (h.errores || []).map(e => `<br>⚠️ ${escH(e)}`).join('')).join('')}
      ${modo === 'directo' ? '<br><button class="ac-go" id="fa-env-ya" style="margin-top:6px">✉️ Enviarlas ahora por email a los clientes</button> <span class="muted" id="fa-env-r">(o más tarde en «✉ Enviar facturas»)</span>' : ''}</div>`;
    const ids = r.hechos.flatMap(h => h.facturas.filter(f => f.estado !== 'draft').map(f => f.id));
    const pinta = () => { const b = $('#fa-env-ya'); if (!b) return; b.onclick = async () => {
      if (!confirm(`¿Enviar por email ${ids.length} factura(s) a sus clientes?`)) return;
      b.disabled = true; $('#fa-env-r').textContent = 'Enviando…';
      try { const e = await jpost('/api/facturar/enviar', { ids }); $('#fa-env-r').textContent = `✅ ${e.enviadas.length} enviada(s)` + (e.errores.length ? ` · ⚠️ ${e.errores.join(' | ')}` : ''); }
      catch (er) { $('#fa-env-r').textContent = '❌ ' + er.message; b.disabled = false; } }; };
    const out = $('#fa-out').innerHTML; await faCargar(); $('#fa-out').innerHTML = out; pinta();
  } catch (e) { $('#fa-out').innerHTML = `<p class="err">${escH(e.message)}</p>`; }
}
$('#fa-bor').onclick = () => faFacturar('borrador'); $('#fa-dir').onclick = () => faFacturar('directo');
/* --- cuentas entre empresas --- */
let EN_MES = (() => { const d = new Date(); d.setDate(0); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0'); })();
$('#en-prev').onclick = () => { const [y, m] = EN_MES.split('-').map(Number); const d = new Date(y, m - 2, 1); EN_MES = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0'); enCargar(); };
$('#en-next').onclick = () => { const [y, m] = EN_MES.split('-').map(Number); const d = new Date(y, m, 1); EN_MES = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0'); enCargar(); };
async function enCargar() {
  const box = $('#en-box'); box.innerHTML = '<p class="muted">Calculando…</p>';
  let d; try { d = await api('/api/entre_empresas?mes=' + EN_MES); } catch (e) { box.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  $('#en-mes').textContent = d.texto_mes.charAt(0).toUpperCase() + d.texto_mes.slice(1);
  const tarjeta = (sentido, tit, sub, importe, n) => { const h = d.hechas[sentido]; return `<div class="kpi en-k"><span>${tit}</span><b>${eur(importe)}</b><small>${sub} · ${n} líneas · sin IVA</small>
    <div class="fa-bar"><a class="lnk" target="_blank" rel="noopener" href="/api/entre_empresas/pdf?mes=${d.mes}&sentido=${sentido}">Ver PDF del detalle</a>
    ${h ? `<span class="bdg b-ok">Facturas creadas (${escH(h.usuario)})</span> <a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/action-account.action_move_out_invoice_type/${h.venta_id}">venta</a> <a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/action-account.action_move_in_invoice_type/${h.compra_id}">compra</a>`
        : importe > 0 ? `<button class="ac-go" data-s="${sentido}">Crear las dos facturas (borrador)</button>` : ''}</div></div>`; };
  box.innerHTML = `<section class="kpis">${tarjeta('distri_a_logi', 'Distriplus factura a Logipaper', 'material del almacén central que vendió Logipaper', d.distri_a_logi, d.ventas.length)}
    ${tarjeta('logi_a_distri', 'Logipaper factura a Distriplus', 'compras de Logipaper que entraron en el almacén central', d.logi_a_distri, d.compras.length)}</section>
    <p class="muted">Cada liquidación crea la factura de venta en una empresa y la de compra en la otra, en borrador, con una sola línea "Venta general mes de ${escH(d.texto_mes)} según PDF adjunto" y el PDF del detalle adjunto. Lo que se venden entre ellas como cliente (Tienda 3) va aparte y no entra aquí.</p>
    <details><summary>Detalle: material vendido por Logipaper (${d.ventas.length})</summary><table class="co-t pc-t"><thead><tr><th>Fecha</th><th>Factura</th><th>Cliente</th><th>Artículo</th><th>Cant.</th><th>Últ. compra</th><th>Importe</th></tr></thead><tbody>
      ${d.ventas.map(v => `<tr><td>${coDate(v.fecha)}</td><td>${escH(v.factura)}</td><td>${escH(v.cliente)}</td><td>${escH(v.producto)}</td><td>${v.cantidad}</td><td title="${escH(v.origen_coste)}">${eur(v.coste)}</td><td>${eur(v.importe)}</td></tr>`).join('')}</tbody></table></details>
    <details><summary>Detalle: compras de Logipaper entradas en el almacén central (${d.compras.length})</summary><table class="co-t pc-t"><thead><tr><th>Fecha</th><th>Factura proveedor</th><th>Proveedor</th><th>Pedido</th><th>Base</th><th>Importe</th></tr></thead><tbody>
      ${d.compras.map(x => `<tr><td>${coDate(x.fecha)}</td><td>${escH(x.factura)}</td><td>${escH(x.proveedor)}</td><td>${escH(x.pedido)}</td><td>${eur(x.base)}</td><td>${eur(x.importe)}</td></tr>`).join('')}</tbody></table></details>`;
  box.querySelectorAll('[data-s]').forEach(b => b.onclick = async () => {
    if (!confirm('¿Crear en borrador la factura de venta y la de compra de esta liquidación?')) return;
    b.disabled = true;
    try { await jpost('/api/entre_empresas/crear', { mes: d.mes, sentido: b.dataset.s }); enCargar(); } catch (e) { alertBox(e.message); b.disabled = false; }
  });
}
/* --- recurrentes --- */
function coMes(delta) { const [y, m] = CO_MES.split('-').map(Number); const d = new Date(y, m - 1 + delta, 1); CO_MES = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0'); coRecu(); }
$('#rc-prev').onclick = () => coMes(-1); $('#rc-next').onclick = () => coMes(1);
async function coRecu() {
  const [y, m] = CO_MES.split('-').map(Number);
  const t = new Date(y, m - 1, 1).toLocaleDateString('es-ES', { month: 'long', year: 'numeric' }); $('#rc-mes').textContent = t.charAt(0).toUpperCase() + t.slice(1);
  try {
    const d = await api(`/api/compras/recurrentes?mes=${CO_MES}&company=${company}`), l = d.lista;
    const ok = l.filter(x => x.llegada), falta = l.filter(x => !x.llegada);
    $('#rc-bar').style.width = (l.length ? ok.length / l.length * 100 : 0) + '%';
    $('#rc-txt').textContent = l.length ? `${ok.length} de ${l.length} recibidas` : 'Todavía no hay recurrentes: añade la lista de Mayte';
    const fila = (x, llegada) => {
      const e = document.createElement('div'); e.className = 'rc ' + (llegada ? 'ok' : x.retraso ? 'tarde' : '');
      e.innerHTML = `<div><b></b><small class="muted"></small></div><span class="imp">${x.importe ? '≈ ' + eur(x.importe) : ''}</span>
        <span class="st">${llegada ? (x.factura ? `<a target="_blank" rel="noopener" href="${ODOO}/odoo/action-account.action_move_in_invoice_type/${x.factura.id}">✓ ${escH(x.factura.numero || 'factura')} · ${eur(x.factura.total)}${x.factura.borrador ? ' (borrador)' : ''}</a>` : '✓ ' + escH(x.manual))
          : (x.retraso ? `<span class="bdg b-bad">Reclamar · llega el ${x.dia}</span>` : `<span class="bdg b-warn">Suele llegar el ${x.dia || '?'}</span>`)}</span>
        <span class="acc">${llegada ? (x.manual ? '<button class="lnk un">Desmarcar</button>' : '') : '<button class="lnk mk">Marcar recibida</button>'}<button class="lnk ed">✎</button><button class="lnk del">×</button></span>`;
      e.querySelector('b').textContent = x.partner_nombre + (x.concepto ? ' · ' + x.concepto : '');
      e.querySelector('small').textContent = x.empresa_nombre;
      const mk = e.querySelector('.mk'); if (mk) mk.onclick = async () => { const n = prompt('Nota (opcional): por ejemplo "llegó por correo, pendiente de subir"', ''); if (n === null) return; await jpost(`/api/compras/recurrentes/${x.id}/marca`, { mes: CO_MES, nota: n || 'Marcada a mano' }); coRecu(); };
      const un = e.querySelector('.un'); if (un) un.onclick = async () => { await jpost(`/api/compras/recurrentes/${x.id}/marca`, { mes: CO_MES, quitar: 1 }); coRecu(); };
      e.querySelector('.ed').onclick = () => coRecForm(x);
      e.querySelector('.del').onclick = async () => { if (!confirm('¿Quitar de la lista de recurrentes?')) return; await fetch('/api/compras/recurrentes/' + x.id, { method: 'DELETE' }); coRecu(); };
      return e;
    };
    $('#rc-faltan').innerHTML = falta.length ? '' : '<p class="empty">✓ No falta ninguna</p>'; falta.forEach(x => $('#rc-faltan').appendChild(fila(x, false)));
    $('#rc-ok').innerHTML = ok.length ? '' : '<p class="empty">Todavía no ha llegado ninguna este mes</p>'; ok.forEach(x => $('#rc-ok').appendChild(fila(x, true)));
  } catch (e) { showErr(e.message); }
}
$('#rc-add').onclick = () => coRecForm({});
function coRecForm(x) {
  const emps = [...$('#company').options].filter(o => o.value !== 'all');
  $('#co-db').innerHTML = `<h3>${x.id ? 'Editar' : 'Nueva'} factura recurrente</h3>
    <label class="co-f">Proveedor<input id="rf-p" placeholder="Escribe para buscar en Odoo…" autocomplete="off" value="${escH(x.partner_nombre || '')}"></label><div id="rf-pr"></div>
    <label class="co-f">Concepto<input id="rf-c" placeholder="Alquiler Tienda 1, luz, teléfono…" value="${escH(x.concepto || '')}"></label>
    <label class="co-f">Empresa<select id="rf-e">${emps.map(o => `<option value="${o.value}" ${String(x.empresa) === o.value ? 'selected' : ''}>${escH(o.textContent)}</option>`).join('')}</select></label>
    <div class="co-row"><label class="co-f">Importe aproximado<input id="rf-i" type="number" step="any" value="${x.importe || ''}"></label>
    <label class="co-f">Día del mes en que suele llegar<input id="rf-d" type="number" min="1" max="31" value="${x.dia || ''}"></label></div>
    <button id="rf-ok" class="ac-go">Guardar</button>`;
  let pid = x.partner_id || null, pn = x.partner_nombre || '';
  let t; $('#rf-p').oninput = () => { pid = null; clearTimeout(t); t = setTimeout(async () => {
    const l = await api(`/api/compras/proveedores?q=${encodeURIComponent($('#rf-p').value)}&company=${company}`);
    $('#rf-pr').innerHTML = ''; l.forEach(p => { const b = document.createElement('button'); b.className = 'ac-pick'; b.innerHTML = `<span></span><small>${escH(p.vat || '')}</small>`; b.firstChild.textContent = p.display_name;
      b.onclick = () => { pid = p.id; pn = p.display_name; $('#rf-p').value = pn; $('#rf-pr').innerHTML = ''; }; $('#rf-pr').appendChild(b); });
  }, 300); };
  $('#rf-ok').onclick = async () => {
    if (!pid) return alertBox('Elige el proveedor de la lista (tiene que existir en Odoo)');
    const e = $('#rf-e');
    try { await jpost('/api/compras/recurrentes', { id: x.id, partner_id: pid, partner_nombre: pn, concepto: $('#rf-c').value, empresa: e.value, empresa_nombre: e.selectedOptions[0].textContent, importe: $('#rf-i').value, dia: $('#rf-d').value });
      $('#co-drawer').hidden = true; coRecu(); } catch (er) { alertBox(er.message); }
  };
  $('#co-drawer').hidden = false;
}
/* --- usuarios (solo el administrador) --- */
$('#usr-btn').onclick = async () => {
  const l = await api('/api/usuarios');
  const MOD_N = { ventas: 'Ventas', web: 'Web', whatsapp: 'WhatsApp', presupuestos: 'Presupuestos', ac: 'Panel AC', compras: 'Albaranes/Facturas', facturacion: 'Facturación',
    correo: 'Correo', vencimientos: 'Vencimientos', etiquetas: 'Etiquetas', tablero: 'Compras', tienda: 'Mi tienda' };
  $('#co-db').innerHTML = `<h3>Usuarios del panel</h3><p class="muted">Con <b>👁 Ver como</b> entras en el panel tal como lo ve ese usuario, para probarlo. Para volver, usa el enlace de abajo a la izquierda.</p>
    <table class="co-t"><thead><tr><th>Usuario</th><th>Empresas</th><th>Ve</th><th>Contraseña</th><th></th></tr></thead><tbody>
    ${l.map(u => `<tr><td><b>${escH(u.nombre || u.usuario)}</b></td><td>${escH(u.empresas.join(', ').replace('*', 'todas'))}</td><td>${u.modulos.map(m => MOD_N[m] || m).join(', ')}</td>
      <td>${u.tiene_clave ? 'puesta' : '<i>la elige el primero que entre</i>'}</td>
      <td style="white-space:nowrap">${u.usuario !== 'administrador' ? `<button class="ac-go" data-vc="${u.usuario}">👁 Ver como</button>` : ''}
        ${u.tiene_clave && u.usuario !== 'administrador' ? `<button class="lnk" data-bc="${u.usuario}">borrar contraseña</button>` : ''}</td></tr>`).join('')}</tbody></table>
    <p class="muted">«Borrar contraseña»: el primero que entre con ese usuario elige la nueva. Tu propia contraseña la cambias con «🔑 Cambiar mi contraseña».</p>`;
  $('#co-db').querySelectorAll('[data-vc]').forEach(b => b.onclick = async () => { await jpost('/api/ver_como', { usuario: b.dataset.vc }); location.href = '/'; });
  $('#co-db').querySelectorAll('[data-bc]').forEach(b => b.onclick = async () => {
    if (!confirm(`¿Borrar la contraseña de ${b.dataset.bc}? El primero que entre con ese usuario pondrá la nueva.`)) return;
    try { await jpost('/api/usuarios/borrar_clave', { usuario: b.dataset.bc }); $('#usr-btn').click(); } catch (e) { alertBox(e.message); } });
  $('#co-drawer').hidden = false;
};
$('#mi-clave').onclick = async e => {
  e.preventDefault();
  const n = prompt('Nueva contraseña (mínimo 6 caracteres):'); if (n === null) return;
  const r = prompt('Repite la nueva contraseña:'); if (r === null) return;
  try { await jpost('/api/mi_clave', { nueva: n, repetir: r }); alertBox('Contraseña cambiada. La próxima vez entra con la nueva.'); } catch (er) { alertBox(er.message); }
};

/* --- bancos --- */
const bnDrop = document.querySelector('.d-ban');
bnDrop.ondragover = e => { e.preventDefault(); bnDrop.classList.add('over'); };
bnDrop.ondragleave = () => bnDrop.classList.remove('over');
bnDrop.ondrop = e => { e.preventDefault(); bnDrop.classList.remove('over'); bnLeer([...e.dataTransfer.files]); };
$('#bn-f').onchange = () => { bnLeer([...$('#bn-f').files]); $('#bn-f').value = ''; };
async function bnLeer(files, diario) {
  for (const f of files) {
    const fd = new FormData(); fd.append('archivo', f); if (diario) fd.append('diario', diario);
    const box = document.createElement('div'); box.className = 'bn-box'; box.innerHTML = `<p class="muted">Leyendo ${escH(f.name)}…</p>`; $('#bn-prev').prepend(box);
    try {
      const r = await fetch('/api/bancos/leer', { method: 'POST', body: fd, credentials: 'same-origin' }); const d = await r.json(); if (!r.ok) throw new Error(d.detail || r.statusText);
      bnPinta(box, d, f);
    } catch (e) { box.innerHTML = `<p class="err">${escH(f.name)}: ${escH(e.message)}</p>`; }
  }
}
function bnPinta(box, d, file) {
  const nuevas = d.filas.filter(x => !x.ya_en_odoo), ya = d.filas.length - nuevas.length;
  box.innerHTML = `<div class="bn-h"><b>${escH(d.archivo)}</b>
    <label>Cuenta: <select>${d.diario ? '' : '<option value="">— elige la cuenta —</option>'}${d.diarios.map(j => `<option value="${j.id}" ${d.diario && d.diario.id === j.id ? 'selected' : ''}>${escH(j.nombre)} · ${escH(j.empresa.split(' ')[0])} · …${escH(j.iban.slice(-4))}</option>`).join('')}</select></label>
    <span class="bdg b-ok">${nuevas.length} nuevos</span>${ya ? `<span class="bdg">${ya} ya en Odoo</span>` : ''}</div>
    <table class="co-t bn-t"><thead><tr><th>Fecha</th><th>Concepto</th><th>Más datos</th><th>Importe</th><th></th></tr></thead><tbody>${d.filas.map(x => `<tr class="${x.ya_en_odoo ? 'ya' : ''}"><td>${coDate(x.fecha)}</td><td>${escH(x.concepto)}</td><td>${escH(x.empresa)}</td>
      <td class="${x.importe < 0 ? 'neg' : 'pos'}">${eur(x.importe)}</td><td>${x.ya_en_odoo === undefined ? '' : x.ya_en_odoo ? 'ya está' : 'nuevo'}</td></tr>`).join('')}</tbody></table>
    ${d.diario ? (nuevas.length ? `<button class="ac-go bn-go">Meter ${nuevas.length} movimientos en Odoo</button>` : '<p class="muted">✓ Todo este extracto ya está en Odoo.</p>') : '<p class="err">No reconozco la cuenta: elígela arriba.</p>'}`;
  box.querySelector('select').onchange = e => { box.remove(); bnLeer([file], e.target.value); };
  const b = box.querySelector('.bn-go');
  if (b) b.onclick = async () => {
    b.disabled = true; b.textContent = 'Metiendo…';
    try { const r = await jpost('/api/bancos/importar', { diario: d.diario.id, filas: d.filas }); box.innerHTML = `<div class="ac-docs"><b>✓ ${escH(d.diario.nombre)}:</b> ${r.creadas} movimientos metidos en Odoo.</div>`; bnPend(); }
    catch (e) { alertBox(e.message); b.disabled = false; b.textContent = 'Reintentar'; }
  };
}
async function bnPend() {
  const box = $('#bn-pend'); box.innerHTML = '<p class="muted">Cargando…</p>';
  try {
    const d = await api('/api/bancos/pendientes'); $('#bn-odoo').href = d.odoo_url + '/odoo/accounting';
    if (!d.lineas.length) { box.innerHTML = '<p class="empty">✓ No queda nada sin conciliar en los bancos</p>'; return; }
    const g = {}; d.lineas.forEach(l => (g[l.cuenta] = g[l.cuenta] || []).push(l));
    box.innerHTML = Object.entries(g).map(([c, ls]) => `<h4>${escH(c)} <span class="muted">(${ls.length})</span></h4>` + ls.map(l => `<div class="bn-l"><span>${coDate(l.fecha)}</span><span class="cc"><b>${escH(l.concepto)}</b> <small>${escH(l.empresa)}</small></span>
      <span class="${l.importe < 0 ? 'neg' : 'pos'}">${eur(l.importe)}</span>
      <span class="sg">${l.sugerencias.length ? l.sugerencias.map(s => `<a target="_blank" rel="noopener" href="${d.odoo_url}/odoo/action-account.action_move_${l.importe > 0 ? 'out' : 'in'}_invoice_type/${s.id}">💡 ${escH(s.factura)} · ${escH(s.cliente)}</a>`).join('') : '<small class="muted">sin factura que cuadre por importe</small>'}</span></div>`).join('')).join('');
  } catch (e) { box.innerHTML = `<p class="err">${escH(e.message)}</p>`; }
}

/* --- cruzar una factura con sus albaranes (de cualquier empresa) y elegir dónde se factura --- */
async function coCruzar(x) {
  const db = $('#co-db');
  db.innerHTML = '<h3>Cruzar la factura con sus albaranes</h3><p class="muted">Buscando los albaranes del proveedor sin facturar…</p>';
  $('#co-drawer').hidden = false;
  let d;
  try { d = await api(`/api/compras/facturas/${x.odoo_id}/cruce`); } catch (e) { db.innerHTML = `<h3>Cruzar la factura</h3><p class="err">${escH(e.message)}</p>`; return; }
  const F = d.factura, A = d.albaranes;
  const sel = new Set(A.filter(a => F.numero && a.albaran && a.albaran.toLowerCase() === F.numero.toLowerCase()).map(a => a.id));
  let emp = F.empresa_id;
  const pinta = () => {
    const suma = A.filter(a => sel.has(a.id)).reduce((t, a) => t + a.base, 0), dif = Math.round((F.base - suma) * 100) / 100;
    const emps = [...new Set(A.filter(a => sel.has(a.id)).map(a => a.empresa))];
    db.innerHTML = `<h3>Cruzar con sus albaranes · ${escH(F.proveedor)}</h3>
      <p class="muted">Factura ${escH(F.numero || 's/n')} · ${coDate(F.fecha)} · base <b>${eur(F.base)}</b> · total ${eur(F.total)}</p>
      <iframe class="co-pdf" src="/api/compras/pdf/${x.id}#view=FitH"></iframe>
      ${A.length ? `<table class="co-t pc-t"><thead><tr><th></th><th>Albarán</th><th>Pedido</th><th>Fecha</th><th>Empresa del pedido</th><th class="num">Sin facturar</th></tr></thead><tbody>
        ${A.map(a => `<tr><td><input type="checkbox" data-id="${a.id}" ${sel.has(a.id) ? 'checked' : ''}></td><td><b>${escH(a.albaran || '—')}</b></td><td>${escH(a.pedido)}</td><td>${coDate(a.fecha)}</td>
          <td>${escH(a.empresa)}</td><td class="num">${eur(a.base)}</td><td><a href="#" class="lnk" data-oc="${a.id}" title="Ya facturado o atrasado: que no salga más">quitar</a></td></tr>`).join('')}</tbody></table>`
        : '<p class="pc-aviso">Este proveedor no tiene albaranes recibidos sin facturar. Si es un gasto, márcala como gasto; si trae material sin albarán, usa «Sin albarán: crear el pedido desde el PDF».</p>'}
      <p>Marcados: <b>${eur(suma)}</b> · factura: <b>${eur(F.base)}</b> ${sel.size ? (Math.abs(dif) <= 0.05 ? '<span class="ok-t">✓ cuadra</span>' : `<span class="err-t" style="display:inline">diferencia ${eur(dif)}</span>`) : ''}</p>
      ${emps.length > 1 ? '<p class="pc-aviso">Has marcado albaranes de pedidos de varias empresas.</p>' : ''}
      <label class="pe-l">Se factura en <select id="cz-emp">${d.empresas.map(e => `<option value="${e.id}" ${e.id === emp ? 'selected' : ''}>${escH(e.nombre)}</option>`).join('')}</select></label>
      <p class="muted">${emp !== F.empresa_id ? `La factura está ahora en ${escH(F.empresa)}: se hará el borrador en la empresa elegida (con su PDF) y se anulará el de ${escH(F.empresa)}. ` : ''}Al cruzar, la factura sale del panel y queda en los borradores de Odoo para que Mayte la valide.</p>
      <button class="ac-go" id="cz-go" ${sel.size ? '' : 'disabled'}>🔗 Cruzar ${sel.size} albarán(es)</button> <button class="lnk" id="cz-val">✓ Validar sin cruzar</button> <button class="lnk" id="cz-gasto">🧾 Es un gasto (sin material)</button><div id="cz-res"></div>`;
    $('#cz-val').onclick = async () => { if (!confirm('¿Validar la factura sin cruzarla? Sale del panel y queda en los borradores de Odoo para Mayte.')) return;
      await jpost(`/api/compras/facturas/${x.odoo_id}/marcar`, { tipo: 'validada' }); $('#co-drawer').hidden = true; coDocs(); };
    db.querySelectorAll('[data-oc]').forEach(o => o.onclick = async ev => { ev.preventDefault(); await jpost('/api/compras/pedidos/ocultar', { pedido_ids: [+o.dataset.oc] });
      const i = A.findIndex(a => a.id === +o.dataset.oc); if (i >= 0) A.splice(i, 1); sel.delete(+o.dataset.oc); pinta(); });
    db.querySelectorAll('input[data-id]').forEach(c => c.onchange = () => { c.checked ? sel.add(+c.dataset.id) : sel.delete(+c.dataset.id); pinta(); });
    $('#cz-emp').onchange = e => { emp = +e.target.value; pinta(); };
    $('#cz-gasto').onclick = async () => { if (!confirm('¿Marcar esta factura como gasto (no lleva material)?')) return;
      await jpost(`/api/compras/facturas/${x.odoo_id}/marcar`, { tipo: 'gasto' }); $('#co-drawer').hidden = true; coDocs(); };
    $('#cz-go').onclick = async () => {
      const en = d.empresas.find(e => e.id === emp).nombre;
      if (!confirm(`¿Cruzar la factura con ${sel.size} albarán(es) y facturarla en ${en}?`)) return;
      $('#cz-go').disabled = true; $('#cz-go').textContent = 'Cruzando…';
      try { const r = await jpost(`/api/compras/facturas/${x.odoo_id}/cruzar`, { pedido_ids: [...sel], empresa: emp });
        $('#cz-res').innerHTML = `<div class="ac-docs">✓ Cruzada con <b>${escH(r.pedido)}</b> en ${escH(r.empresa)} · base ${eur(r.base)}${r.base_pedido ? ' (albaranes ' + eur(r.base_pedido) + ')' : ''}. Ya está en los borradores de Odoo para Mayte.</div>`;
        coDocs();
      } catch (e) { alertBox(e.message); $('#cz-go').disabled = false; $('#cz-go').textContent = `🔗 Cruzar ${sel.size} albarán(es)`; }
    };
  };
  pinta();
}

async function coCorte() {
  let c = {}; try { c = await api('/api/compras/corte'); } catch (_) { }
  const f = prompt('Lo atrasado deja de salir para cruzar: albaranes y pedidos de compra ANTERIORES a esta fecha (AAAA-MM-DD). No toca nada en Odoo. Déjalo vacío para quitar el corte.', c.fecha || new Date().toISOString().slice(0, 10));
  if (f === null) return;
  try { await jpost('/api/compras/corte', { fecha: f.trim() }); coDocs(); } catch (e) { alertBox(e.message); }
}

/* --- factura que no se ha leído: proveedor, empresa, nº y fecha a mano --- */
function coProvMano(x, card) {
  let box = card.querySelector('.bj-prov');
  if (box) { box.remove(); return; }
  card.insertAdjacentHTML('beforeend', `<div class="bj-prov pc-prov"><input class="bp-q" placeholder="Buscar proveedor por nombre o CIF" value="${escH(x.proveedor || '')}"><div class="bp-l"></div>
    <div class="bp-sel muted">Ningún proveedor elegido</div>
    <label>Empresa <select class="bp-e"><option value="1">DISTRIPLUS</option><option value="4">LOGIPAPER</option><option value="5">INGRAF</option></select></label>
    <label>Nº factura <input class="bp-n" value="${escH(x.numero || '')}"></label><label>Fecha <input class="bp-f" type="date" value="${escH(x.fecha || '')}"></label>
    <button class="ac-go bp-go" disabled>Guardar</button> <a target="_blank" rel="noopener" href="/api/compras/pdf/${x.id}">ver el PDF</a></div>`);
  box = card.querySelector('.bj-prov');
  if (x.empresa) box.querySelector('.bp-e').value = String(x.empresa);
  if (x.odoo_id) box.querySelector('.bp-e').closest('label').hidden = true;   // ya está en Odoo: sigue en su empresa (se cambia al cruzar)
  let elegido = null, t;
  const q = box.querySelector('.bp-q');
  const busca = async () => {
    if (q.value.trim().length < 2) return;
    const r = await api(`/api/compras/proveedores?q=${encodeURIComponent(q.value.trim())}`);
    box.querySelector('.bp-l').innerHTML = r.length ? r.map(p => `<a href="#" class="pc-opt" data-id="${p.id}">${escH(p.display_name)} <small>${escH(p.vat || '')}</small></a>`).join('') : '<small class="muted">Ninguno. Prueba con el CIF o parte del nombre.</small>';
    box.querySelectorAll('.bp-l a').forEach(a => a.onclick = ev => { ev.preventDefault(); elegido = r.find(p => p.id == a.dataset.id);
      box.querySelector('.bp-sel').innerHTML = `Proveedor: <b>${escH(elegido.display_name)}</b>`; box.querySelector('.bp-l').innerHTML = ''; box.querySelector('.bp-go').disabled = false; });
  };
  q.oninput = () => { clearTimeout(t); t = setTimeout(busca, 300); }; q.focus(); busca();
  box.querySelector('.bp-go').onclick = async () => {
    const bt = box.querySelector('.bp-go'); bt.disabled = true; bt.textContent = 'Guardando…';
    try { const r = await jpost(`/api/compras/docs/${x.id}/poner_proveedor`, { partner_id: elegido.id, empresa: +box.querySelector('.bp-e').value,
        numero: box.querySelector('.bp-n').value, fecha: box.querySelector('.bp-f').value });
      alertBox(`✓ Factura de ${r.proveedor} en ${r.empresa}. Ahora ya la puedes cruzar con sus albaranes o validarla.`); coDocs();
    } catch (e) { alertBox(e.message); bt.disabled = false; bt.textContent = 'Guardar'; }
  };
}


// ── Acreedores de gastos fijos (luz, teléfono, asesoría…): sus facturas pasan directas a contabilidad, sin el OK de Juan ──
async function coAcr() {
  let box = $('#kf-acr');
  if (!box) { const e = $('#kf-esp'); if (!e) return; box = document.createElement('details'); box.id = 'kf-acr'; box.className = 'fac-esp'; e.parentNode.insertBefore(box, e); }
  let D; try { D = await api('/api/compras/acreedores'); } catch (e) { box.hidden = true; return; }
  const abierto = box.open;
  box.innerHTML = `<summary>⭐ Acreedores de gastos fijos (${D.lista.length}) · sus facturas pasan directas a contabilidad, sin esperar el OK de Juan</summary>
    <div style="padding:6px 4px">
      ${D.lista.length ? D.lista.map(a => `<span class="chip verde" style="margin:2px">${escH(a.nombre)} <button class="lnk" data-q="${a.partner_id}" title="Quitar">✕</button></span>`).join('') : '<p class="muted">Todavía no hay ninguno.</p>'}
      ${D.sugeridos.length ? `<p class="muted" style="margin:8px 0 4px">Proveedores con varias facturas este año y sin pedidos de compra (gastos, no mercadería). Marca los de gasto fijo:</p>
        ${D.sugeridos.map(a => `<button class="btn" style="margin:2px" data-a="${a.partner_id}" data-n="${escH(a.nombre)}">+ ${escH(a.nombre)} <small class="muted">${a.n} fact.</small></button>`).join('')}` : ''}
    </div>`;
  box.open = abierto;
  box.querySelectorAll('[data-a]').forEach(b => b.onclick = async () => {
    if (!confirm(`¿${b.dataset.n} es un gasto fijo? Sus facturas pasarán directas a contabilidad sin el OK de Juan (también las que ya están en borrador).`)) return;
    try { const r = await jpost('/api/compras/acreedores', { partner_id: +b.dataset.a, nombre: b.dataset.n }); if (r.pasadas) alertBox(`${r.pasadas} factura(s) en borrador pasadas ya a contabilidad`); box.open = true; coFac(); } catch (e) { alertBox(e.message); } });
  box.querySelectorAll('[data-q]').forEach(b => b.onclick = async () => {
    try { await jpost('/api/compras/acreedores', { partner_id: +b.dataset.q, quitar: true }); box.open = true; coAcr(); } catch (e) { alertBox(e.message); } });
}
