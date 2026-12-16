/* ---------- Correo integrado ---------- */
let MA_E = 'pendientes', MA_L = [], MA_SEL = null, MA_T = null, MA_MK = new Set(), MA_F = '';
const MA_CLASE = { pedido: ['🛒 Pedido', 'b-ok'], presupuesto: ['📝 Presupuesto', 'b-warn'], copia_factura: ['📄 Pide copia de factura', 'b-warn'], factura_proveedor: ['🧾 Factura proveedor', ''], albaran_proveedor: ['📦 Albarán proveedor', ''],
  consulta: ['❓ Consulta', ''], reclamacion: ['⚠️ Reclamación', 'b-bad'], publicidad: ['Publicidad', ''], otro: ['Otro', ''],
  subsanacion: ['🚩 Subsanación factura Gimeno', 'b-bad'], vencimiento_proveedor: ['📅 Recibo / vencimiento proveedor', ''], llamada: ['📞 Llamada', 'b-warn'] };
const MA_URG = { alta: ['Muy urgente', 'b-bad'], media: ['Normal', ''], baja: ['Sin prisa', ''] };
document.querySelectorAll('.ma-tabs button').forEach(b => b.onclick = () => { MA_E = b.dataset.e; document.querySelectorAll('.ma-tabs button').forEach(x => x.classList.toggle('on', x === b)); maOpen(); });
$('#ma-q').oninput = () => maLista();
async function maOpen() {
  clearTimeout(MA_T);
  try { MA_L = await api('/api/correo?estado=' + MA_E); } catch (e) { $('#ma-list').innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  maLista();
  api('/api/correo/cuentas').then(cs => { $('#ma-cts').innerHTML = cs.length ? (() => { const mal = cs.filter(c => c.ok === false);   // solo se listan las que fallan; las buenas, en un resumen
      return `<span title="${escH(cs.map(c => (c.ok === false ? '🔴 ' : '🟢 ') + c.cuenta).join('\n'))}">🟢 ${cs.length - mal.length} cuentas leyéndose</span>`
        + mal.map(c => ` · <span title="${escH(c.error || '')}">🔴 ${escH(c.cuenta)}</span>`).join(''); })()
    : 'Sin cuentas de correo: rellena el archivo <b>correo_cuentas.txt</b> en la carpeta de datos del panel en el NAS.'; }).catch(() => {});
  const nb = $('#nb-ma'); if (nb && MA_E === 'pendientes') { const n = MA_L.filter(m => m.clase === 'pedido' || m.urgencia === 'alta').length; nb.textContent = n; nb.hidden = !n; }
  if (MA_L.some(m => m.estado === 'clasificando') && !$('#v-ma').hidden) MA_T = setTimeout(maOpen, 8000);
  if (MA_E === 'pendientes' || MA_E === 'otros') maYa();
}
/* correos que ya están metidos en Odoo como presupuesto o pedido: se pueden quitar de golpe */
let MA_YA = [];
async function maYa() {
  let box = $('#ma-ya');
  if (!box) { box = document.createElement('div'); box.id = 'ma-ya'; $('#ma-list').before(box); }
  try { MA_YA = await api('/api/correo_ya_en_odoo'); } catch (e) { box.innerHTML = ''; return; }
  if (!MA_YA.length) { box.innerHTML = ''; return; }
  const fila = x => `<label style="display:flex;gap:6px;align-items:flex-start;padding:4px 0;border-top:1px solid #0001">
      <input type="checkbox" class="ya-ck" data-id="${escH(x.id)}" ${x.seguro ? 'checked' : ''}>
      <span><b>${escH(x.de)}</b> · ${escH(x.asunto || '(sin asunto)')} <small>(${escH(x.recibido)})</small><br>
      <small>→ ${x.tipo === 'pedido' ? '🛒 Pedido' : '📝 Presupuesto'} <b>${escH(x.pedido)}</b> de ${escH(x.cliente)} · ${eur(x.base)} · hecho ${escH(x.fecha.slice(8, 10) + '/' + x.fecha.slice(5, 7))}${x.quien ? ' por ' + escH(x.quien) : ''}${x.seguro ? '' : ' · <i>revisar, pasaron varios días</i>'}</small></span></label>`;
  box.innerHTML = `<div class="card" style="background:#eef7ee;padding:10px;margin-bottom:8px">
    <div style="display:flex;justify-content:space-between;gap:8px;align-items:center;cursor:pointer" id="ya-tit"><b>🧹 ${MA_YA.length} correo${MA_YA.length > 1 ? 's' : ''} ya ${MA_YA.length > 1 ? 'están' : 'está'} en presupuestos o pedidos</b><span>Ver ▾</span></div>
    <div id="ya-det" hidden>${MA_YA.map(fila).join('')}
      <div style="margin-top:8px;display:flex;gap:8px"><button class="btn" id="ya-ok">✔ Quitar los marcados de la lista</button></div></div></div>`;
  $('#ya-tit').onclick = () => { $('#ya-det').hidden = !$('#ya-det').hidden; };
  $('#ya-ok').onclick = async () => {
    const ids = [...box.querySelectorAll('.ya-ck:checked')].map(x => x.dataset.id);
    if (!ids.length) return alertBox('No has marcado ninguno');
    const items = MA_YA.filter(x => ids.includes(String(x.id))).map(x => ({ id: x.id, pedido: x.pedido }));
    try { const r = await jpost('/api/correo_ya_en_odoo/descartar', { items }); MA_L = MA_L.filter(m => !ids.includes(String(m.id))); maLista(); maYa();
      alertBox(`${r.n} correo${r.n === 1 ? '' : 's'} pasado${r.n === 1 ? '' : 's'} a hechos`); }
    catch (e) { alertBox(e.message); }
  };
}
function maLista() {
  const q = ($('#ma-q').value || '').toLowerCase();
  maChips();
  const l = MA_L.filter(m => (!q || (m.nombre + m.de + m.asunto + (m.resumen || '')).toLowerCase().includes(q)) && (!MA_F || (MA_F === 'recordar' ? m.estado === 'recordar' : m.clase === MA_F)));
  $('#ma-list').innerHTML = l.length ? l.map(m => { const [ct, cc] = MA_CLASE[m.clase] || ['⏳ Clasificando', 'b-warn']; const [ut, uc] = MA_URG[m.urgencia] || ['', ''];
    const act = MA_E !== 'hechos';
    return `<div class="ma-i ${m.id === MA_SEL ? 'on' : ''} u-${m.urgencia || ''}" data-id="${m.id}"><div class="ma-i1">${act ? `<input type="checkbox" class="ma-ck" ${MA_MK.has(String(m.id)) ? 'checked' : ''} title="Marcar">` : ''}<b>${escH(m.nombre || m.de)}</b><small>${hora(m.recibido)}</small>${act ? (m.adjuntos.some(a => /\.pdf$/i.test(a.nombre)) && ['factura_proveedor', 'albaran_proveedor'].includes(m.clase) ? '<button class="ma-bc" title="Pasar el PDF a Compras y dar por hecho">🧾</button>' : '') + '<button class="ma-brec" title="Recordar otro día">⏰</button><button class="ma-bx" title="Hecho: quitar de la lista">✕</button>' : ''}</div>
      <div class="ma-i2">${escH(m.asunto || '(sin asunto)')}</div><div class="ma-i3">${m.estado === 'clasificando' ? '<span class="bdg b-warn">⏳ Leyendo</span>' : `<span class="bdg ${cc} ma-cl" title="Cambiar el tipo">${ct}</span>`}
      ${ut && m.urgencia !== 'media' ? `<span class="bdg ${uc}">${ut}</span>` : ''}${m.adjuntos.length ? `<span class="bdg">📎 ${m.adjuntos.length}</span>` : ''}${m.pedido ? `<span class="bdg b-ok">${escH(m.pedido)}</span>` : ''}${m.respondido ? `<span class="bdg b-ok" title="${escH(m.respondido)}">✉️ Contestado</span>` : ''}${m.estado === 'recordar' && m.recordar ? `<span class="bdg b-warn">⏰ ${fdate(m.recordar)}</span>` : ''}</div></div>`; }).join('')
    : `<p class="empty">${MA_E === 'pendientes' ? 'No hay correos por hacer. Llegan solos desde n8n.' : 'Nada todavía'}</p>`;
  $('#ma-list').querySelectorAll('.ma-i').forEach(d => d.onclick = () => maVer(d.dataset.id));
  $('#ma-list').querySelectorAll('.ma-cl').forEach(x => x.onclick = ev => { ev.stopPropagation(); maClase(x.closest('.ma-i').dataset.id, x); });
  $('#ma-list').querySelectorAll('.ma-ck').forEach(x => { x.onclick = ev => ev.stopPropagation(); x.onchange = () => { const id = x.closest('.ma-i').dataset.id; x.checked ? MA_MK.add(id) : MA_MK.delete(id); maBarra(); }; });
  $('#ma-list').querySelectorAll('.ma-brec').forEach(x => x.onclick = ev => { ev.stopPropagation(); maRecordar([x.closest('.ma-i').dataset.id], x); });
  maBarra();
  $('#ma-list').querySelectorAll('.ma-bc').forEach(x => x.onclick = async ev => {   // factura/albarán de proveedor -> Compras
    ev.stopPropagation(); const d = x.closest('.ma-i'), id = d.dataset.id;
    d.style.opacity = .3; d.style.pointerEvents = 'none';
    try { const r = await jpost(`/api/correo/${id}/a_compras`, {}); MA_L = MA_L.filter(m => String(m.id) !== String(id)); d.remove();
      if (!r.pasados.length) alertBox('Ese PDF ya estaba en Compras: el correo queda como hecho'); }
    catch (e) { d.style.opacity = 1; d.style.pointerEvents = ''; alertBox(e.message); }
  });
  $('#ma-list').querySelectorAll('.ma-bx').forEach(x => x.onclick = async ev => {   // hecho sin abrirlo
    ev.stopPropagation(); const d = x.closest('.ma-i'), id = d.dataset.id;
    d.style.opacity = .3; d.style.pointerEvents = 'none';
    try { await jpost(`/api/correo/${id}/estado`, { estado: 'hecho' }); MA_L = MA_L.filter(m => String(m.id) !== String(id)); d.remove();
      if (String(MA_SEL) === String(id)) { MA_SEL = null; $('#ma-c').innerHTML = '<p class="empty">Elige un correo de la lista</p>'; } }
    catch (e) { d.style.opacity = 1; d.style.pointerEvents = ''; alertBox(e.message); }
  });
}
async function maVer(id) {
  MA_SEL = id; maLista();
  const c = $('#ma-c'); c.innerHTML = '<p class="muted">Cargando…</p>';
  let m; try { m = await api('/api/correo/' + id); } catch (e) { c.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  const [ct, cc] = MA_CLASE[m.clase] || ['⏳ Clasificando', 'b-warn'];
  c.innerHTML = `<div class="ma-h"><h3>${escH(m.asunto || '(sin asunto)')}</h3><div class="muted">De <b>${escH(m.nombre)}</b> &lt;${escH(m.de)}&gt; · ${escH(m.fecha || '')} ${m.cuenta ? '· a ' + escH(m.cuenta) : ''}</div></div>
    <div class="ma-r"><span class="bdg ${cc}">${ct}</span> ${m.urgencia ? `<span class="bdg ${(MA_URG[m.urgencia] || [])[1] || ''}">${(MA_URG[m.urgencia] || [m.urgencia])[0]}</span>` : ''}
      ${m.resumen ? `<p><b>Qué pasa:</b> ${escH(m.resumen)}</p>` : ''}${m.respondido ? `<p class="bdg b-ok" style="display:block;padding:6px 10px">✉️ ${escH(m.respondido)}</p>` : ''}${m.que_hacer ? `<p><b>Qué hacer:</b> ${escH(m.que_hacer)}</p>` : ''}
      ${m.datos && m.datos.llamada ? (L => `<div style="border:1px solid #e4e1da;border-left:5px solid #e37400;border-radius:8px;padding:10px 12px;margin:8px 0;background:#fffaf3">
        <div style="font-size:16px">📞 ${L.clientes.length ? `<b>${escH(L.clientes[0].nombre)}</b> <small class="muted">(encontrado por ${escH(L.clientes[0].por)}${L.clientes[0].contacto !== L.clientes[0].nombre ? ' · ' + escH(L.clientes[0].contacto) : ''})</small>
            · <a target="_blank" rel="noopener" href="${ODOO}/odoo/res.partner/${L.clientes[0].id}">ver ficha en Odoo</a>`
          : `<b>${escH(L.empresa || L.nombre || 'Número desconocido')}</b> <small class="muted">· no está en Odoo</small>`}</div>
        <div style="margin-top:4px">Llama desde: <b>${L.telefono ? `<a href="tel:${escH(L.telefono)}">${escH(L.telefono)}</a>` : '—'}</b>${L.telefono_dictado ? ` · Pide que le llamen al <b><a href="tel:${escH(L.telefono_dictado)}">${escH(L.telefono_dictado)}</a></b>` : ''}</div>
        <div style="margin-top:4px">${L.whatsapp ? `<a class="btn" target="_blank" rel="noopener" href="https://wa.me/${escH(L.whatsapp)}">💬 WhatsApp${L.es_movil ? '' : ' al móvil de ' + escH(L.whatsapp_de)}</a>` : ''}
          ${L.telefono && !L.es_movil ? `<span class="bdg">☎️ Es un fijo${L.whatsapp ? '' : ': no tiene móvil en Odoo, hay que llamarle'}</span>` : ''}
          ${L.email && !L.whatsapp ? `<a class="btn ghost" href="mailto:${escH(L.email)}">✉️ ${escH(L.email)}</a>` : ''}</div>
        ${L.clientes.length > 1 ? `<small class="muted">También podría ser: ${L.clientes.slice(1).map(c => escH(c.nombre)).join(' · ')}</small>` : ''}</div>`)(m.datos.llamada) : ''}
      <div class="fa-bar">${['pedido', 'presupuesto', 'consulta', 'reclamacion', 'otro', 'llamada'].includes(m.clase) && !m.pedido ? `<button class="ac-go" id="ma-prep">🛒 Preparar pedido</button>` : ''}
        ${m.clase === 'presupuesto' ? `<a class="btn" href="/presupuestos" target="_blank">📝 Abrir Presupuestador</a>` : ''}
        ${['copia_factura', 'consulta', 'reclamacion', 'otro'].includes(m.clase) ? `<button class="${m.clase === 'copia_factura' ? 'ac-go' : 'btn'}" id="ma-copia">📄 Enviar facturas</button>` : ''}
        ${m.pedido ? `<span class="bdg b-ok">Pedido ${escH(m.pedido)} creado</span>` : ''}
        ${m.clase === 'subsanacion' ? (n => n ? `<a class="ac-go" href="#cruce?n=${encodeURIComponent(n[1].toUpperCase())}">🚩 Ir a subsanar ${escH(n[1].toUpperCase())}</a>` : '')((m.asunto || '').match(/\[Subsanaci[oó]n\s+([A-Z0-9]+\/\d{4}\/\d+)\]/i)) : ''}
        ${m.clase === 'publicidad' && /secretaria\s*ia/i.test(m.nombre || '') ? `<button class="btn" id="ma-venc" title="Busca de qué cliente es la llamada">📞 Buscar cliente de la llamada</button>` : ''}
        ${['factura_proveedor', 'vencimiento_proveedor', 'otro', 'consulta'].includes(m.clase) ? `<button class="btn" id="ma-venc" title="Lee de nuevo el correo, lo apunta en Vencimientos y comprueba que las facturas estén en Odoo">📅 Apuntar en Vencimientos</button>` : ''}
        ${m.estado === 'hecho' || m.estado === 'descartado' ? `<button class="lnk" data-st="nuevo">volver a "por hacer"</button>` : `<button class="btn" data-st="hecho">✓ Hecho</button><button class="lnk del" data-st="descartado">descartar</button>`}</div>
      ${m.adjuntos.length ? `<div class="ma-adj">${m.adjuntos.map(a => `<a target="_blank" rel="noopener" href="/api/correo/${m.id}/adjunto/${a.i}">📎 ${escH(a.nombre)}</a>${a.doc ? ' <span class="bdg b-ok">en Compras</span>' : ''}`).join(' ')}</div>` : ''}</div>
    <div class="ma-txt">${escH(m.texto || '').replace(/\n/g, '<br>')}</div><div id="ma-pp"></div>`;
  c.querySelectorAll('[data-st]').forEach(b => b.onclick = async () => { await jpost(`/api/correo/${m.id}/estado`, { estado: b.dataset.st }); MA_SEL = null; c.innerHTML = '<p class="empty">Hecho. Elige otro correo.</p>'; maOpen(); });
  const pb = $('#ma-prep'); if (pb) pb.onclick = () => maPreparar(m);
  const cb = $('#ma-copia'); if (cb) cb.onclick = () => maCopia(m);
  if (m.datos && m.datos.enviadas && m.datos.enviadas.length) $('#ma-pp').innerHTML = `<p class="pc-aviso">✅ Facturas ya enviadas: <b>${m.datos.enviadas.map(escH).join(', ')}</b></p>`;
  else if (m.clase === 'copia_factura' && m.estado !== 'hecho') maCopia(m);
  const vb = $('#ma-venc'); if (vb) vb.onclick = async () => {
    vb.disabled = true; vb.textContent = 'Leyendo…';
    try { const r = await jpost(`/api/correo/${m.id}/releer`, {}); alertBox(r.que_hacer || r.resumen || 'Hecho'); MA_SEL = null; maOpen(); }
    catch (e) { alertBox(e.message); vb.disabled = false; vb.textContent = '📅 Apuntar en Vencimientos'; }
  };
  if (m.datos && m.datos.lineas && !m.pedido) maPintaPedido(m, m.datos);
}
async function maPreparar(m, partner_id) {
  const box = $('#ma-pp'); box.innerHTML = '<p class="pc-aviso">Mirando el histórico del cliente y buscando los artículos… (unos segundos)</p>'; box.scrollIntoView({ behavior: 'smooth' });
  try { const d = await jpost(`/api/correo/${m.id}/preparar`, partner_id ? { partner_id } : {}); maPintaPedido(m, d); }
  catch (e) { box.innerHTML = `<p class="err">${escH(e.message)}</p>`; }
}
function maPintaPedido(m, d) {
  const box = $('#ma-pp'), L = d.lineas || [];
  const eu = v => v || v === 0 ? eur(+v) : '';
  const pinta = () => {
    box.innerHTML = `<div class="ma-pp"><h3>🛒 Preparar pedido</h3>
      <div class="pc-prov"><b>Cliente:</b> ${d.partner_id ? escH(d.cliente) : '<span class="err-t" style="display:inline">sin identificar</span>'}
        ${(d.clientes || []).length > 1 ? `<select id="mp-cli">${d.clientes.map(c => `<option value="${c.id}" ${c.id === d.partner_id ? 'selected' : ''}>${escH(c.nombre)}</option>`).join('')}</select>` : ''}
        <a href="#" id="mp-ccli">buscar otro</a><div id="mp-bcli" hidden><input placeholder="Nombre o CIF del cliente"><div></div></div></div>
      ${d.aviso ? `<p class="pc-aviso">${escH(d.aviso)}</p>` : ''}
      ${L.map((l, i) => `<div class="mp-l"><div class="mp-p"><b>Pide:</b> «${escH(l.pide)}» <label>Cant. <input type="number" min="0" step="any" data-c="${i}" value="${l.cantidad || 1}"></label>
          ${l.duda ? `<span class="pc-que" style="display:inline">· ${escH(l.duda)}</span>` : ''}</div>
        <div class="mp-ops">${(l.opciones || []).map(o => `<label class="mp-o ${l.elegido === o.product_id ? 'on' : ''}"><input type="radio" name="mp${i}" data-i="${i}" value="${o.product_id}" ${l.elegido === o.product_id ? 'checked' : ''}>
            <span><b>${escH(o.articulo)}</b><small>${escH(o.motivo)}${o.veces ? ` · comprado ${o.veces} veces, último ${coDate(o.ultima_fecha)} a ${eu(o.ultimo_precio)}` : ` · PVP ${eu(o.pvp)}`} · stock AC: ${o.stock_ac}</small></span></label>`).join('')}
          <label class="mp-o ${!l.elegido ? 'on' : ''}"><input type="radio" name="mp${i}" data-i="${i}" value="" ${!l.elegido ? 'checked' : ''}><span>No meter esta línea</span></label>
          <a href="#" data-b="${i}">🔎 buscar otro artículo</a><div class="pc-bus" data-bb="${i}" hidden><input placeholder="Nombre, referencia o EAN"><div></div></div></div></div>`).join('')}
      <p><a href="#" id="mp-add">＋ añadir otra línea</a></p>
      ${d.nota_cliente ? `<p><b>Nota del cliente:</b> ${escH(d.nota_cliente)}</p>` : ''}
      ${d.pregunta_al_cliente ? `<p class="pc-aviso"><b>Habría que preguntarle:</b> ${escH(d.pregunta_al_cliente)}</p>` : ''}
      ${(d.historial || []).length ? `<details><summary>Lo que suele comprar este cliente (${d.historial.length})</summary><table class="co-t pc-t"><tbody>${d.historial.map(h => `<tr><td>${escH(h.articulo)}</td><td>${h.veces} veces</td><td>${coDate(h.ultima_fecha)}</td><td>${eu(h.ultimo_precio)}</td></tr>`).join('')}</tbody></table></details>` : ''}
      <div class="fa-bar"><button class="ac-go" id="mp-go" ${d.partner_id ? '' : 'disabled'}>Crear pedido en borrador (Distriplus)</button><a href="#" id="mp-re">volver a interpretar</a></div><div id="mp-res"></div></div>`;
    const sc = $('#mp-cli'); if (sc) sc.onchange = () => maPreparar(m, +sc.value);
    $('#mp-re').onclick = e => { e.preventDefault(); maPreparar(m, d.partner_id); };
    $('#mp-ccli').onclick = e => { e.preventDefault(); const bx = $('#mp-bcli'); bx.hidden = false; const inp = bx.querySelector('input'); inp.focus(); let t;
      inp.oninput = () => { clearTimeout(t); t = setTimeout(async () => { const r = await api('/api/correo/clientes/buscar?q=' + encodeURIComponent(inp.value));
        bx.querySelector('div').innerHTML = r.map(c => `<a href="#" class="pc-opt" data-id="${c.id}">${escH(c.nombre)}</a>`).join('');
        bx.querySelectorAll('[data-id]').forEach(a => a.onclick = ev => { ev.preventDefault(); maPreparar(m, +a.dataset.id); }); }, 300); }; };
    box.querySelectorAll('input[data-c]').forEach(x => x.onchange = () => L[x.dataset.c].cantidad = parseFloat(x.value) || 0);
    box.querySelectorAll('input[type=radio]').forEach(x => x.onchange = () => { L[x.dataset.i].elegido = x.value ? +x.value : null; pinta(); });
    box.querySelectorAll('[data-b]').forEach(a => a.onclick = e => { e.preventDefault(); const i = a.dataset.b, bx = box.querySelector(`[data-bb="${i}"]`); bx.hidden = false;
      const inp = bx.querySelector('input'); inp.focus(); let t;
      inp.oninput = () => { clearTimeout(t); t = setTimeout(async () => { const r = await api('/api/correo/articulos/buscar?q=' + encodeURIComponent(inp.value));
        bx.querySelector('div').innerHTML = (r.map(p => `<a href="#" class="pc-opt" data-id="${p.product_id}">${escH(p.articulo)} · ${eu(p.pvp)}</a>`).join('') || '<small class="muted">Nada</small>')
          + ` <a href="#" class="pc-opt" data-nuevo="1" style="color:#1e8e3e">➕ Crear artículo nuevo «${escH(inp.value.trim() || L[i].pide)}»</a>`;
        bx.querySelector('[data-nuevo]').onclick = async ev => { ev.preventDefault();
          const nom = prompt('Nombre del artículo nuevo (luego completas la ficha en Odoo):', inp.value.trim() || L[i].pide); if (!nom) return;
          const pvp = prompt('PVP sin IVA (puedes dejarlo en 0 y ponerlo en el pedido):', '0'); if (pvp === null) return;
          try { const p = await jpost('/api/correo/articulos/crear', { nombre: nom, pvp });
            L[i].opciones = [{ product_id: p.product_id, articulo: p.articulo, motivo: 'creado nuevo', pvp: p.pvp, stock_ac: 0 }, ...(L[i].opciones || [])];
            L[i].elegido = p.product_id; pinta(); } catch (e) { alertBox(e.message); } };
        bx.querySelectorAll('[data-id]').forEach(o => o.onclick = ev => { ev.preventDefault(); const p = r.find(x => x.product_id == o.dataset.id);
          L[i].opciones = [{ product_id: p.product_id, articulo: p.articulo, motivo: 'elegido a mano', pvp: p.pvp, stock_ac: '?' }, ...(L[i].opciones || []).filter(x => x.product_id !== p.product_id)];
          L[i].elegido = p.product_id; pinta(); }); }, 300); }; });
    $('#mp-add').onclick = e => { e.preventDefault(); L.push({ pide: '(añadida a mano)', cantidad: 1, opciones: [], elegido: null }); pinta(); box.querySelector(`[data-b="${L.length - 1}"]`).click(); };
    $('#mp-go').onclick = async () => {
      const lineas = L.filter(l => l.elegido && l.cantidad > 0).map(l => ({ product_id: l.elegido, cantidad: l.cantidad }));
      if (!lineas.length) return alertBox('Elige al menos un artículo');
      $('#mp-go').disabled = true;
      try { const r = await jpost(`/api/correo/${m.id}/pedido`, { partner_id: d.partner_id, lineas, nota: d.nota_cliente || '' });
        $('#mp-res').innerHTML = `<div class="ac-docs">✓ Pedido <b>${escH(r.pedido)}</b> creado en borrador (${eur(r.base)} sin IVA). <a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/sale.order/${r.id}">Abrir en Odoo</a> para revisarlo y confirmarlo.</div>`;
        maOpen();
      } catch (e) { alertBox(e.message); $('#mp-go').disabled = false; }
    };
  };
  pinta();
}

// marcar varios: hecho o recordar de golpe
function maBarra() {
  let b = $('#ma-bar');
  if (!b) { $('#ma-list').insertAdjacentHTML('beforebegin', '<div id="ma-bar" class="ma-bar" hidden></div>'); b = $('#ma-bar'); }
  const n = [...MA_MK].filter(id => MA_L.some(m => String(m.id) === id)).length;
  b.hidden = !n || MA_E === 'hechos';
  b.innerHTML = `<b>${n}</b> marcados: <button class="lnk" id="ma-bh">✓ Hecho</button><button class="lnk" id="ma-br">⏰ Recordar</button><button class="lnk" id="ma-bn">quitar marcas</button>`;
  if (!n) return;
  const ids = () => [...MA_MK].filter(id => MA_L.some(m => String(m.id) === id));
  $('#ma-bh').onclick = async () => { const l = ids(); await jpost(`/api/correo/${l[0]}/estado`, { estado: 'hecho', ids: l }); MA_MK.clear(); maOpen(); };
  $('#ma-br').onclick = ev => maRecordar(ids(), ev.target);
  $('#ma-bn').onclick = () => { MA_MK.clear(); maLista(); };
}
function maRecordar(ids, ancla) {
  document.querySelectorAll('.ma-pop').forEach(p => p.remove());
  const dia = n => { const d = new Date(Date.now() + n * 864e5); return d.toISOString().slice(0, 10); };
  ancla.insertAdjacentHTML('afterend', `<div class="ma-pop">Recordar ${ids.length > 1 ? ids.length + ' correos' : ''}: ${[[1, 'mañana'], [3, '3 días'], [7, '1 semana'], [15, '15 días']].map(([n, t]) => `<button class="lnk" data-d="${dia(n)}">${t}</button>`).join('')}
    <input type="date" value="${dia(2)}"><button class="ac-go" data-ok>OK</button></div>`);
  const p = ancla.nextElementSibling; p.onclick = ev => ev.stopPropagation();
  const va = async f => { await jpost(`/api/correo/${ids[0]}/estado`, { estado: 'recordar', recordar: f, ids }); ids.forEach(i => MA_MK.delete(i)); p.remove(); maOpen(); };
  p.querySelectorAll('[data-d]').forEach(b => b.onclick = () => va(b.dataset.d));
  p.querySelector('[data-ok]').onclick = () => va(p.querySelector('input').value);
}

// filtrar por tipo (y por recordatorios) con un clic
function maChips() {
  let b = $('#ma-chips');
  if (!b) { $('#ma-q').insertAdjacentHTML('afterend', '<div id="ma-chips" class="ma-chips"></div>'); b = $('#ma-chips'); }
  const cuenta = k => MA_L.filter(m => k === 'recordar' ? m.estado === 'recordar' : m.clase === k).length;
  const ks = ['subsanacion', 'llamada', 'pedido', 'presupuesto', 'copia_factura', 'factura_proveedor', 'vencimiento_proveedor', 'albaran_proveedor', 'consulta', 'reclamacion', 'otro', 'publicidad'].filter(k => cuenta(k));
  if (MA_L.some(m => m.estado === 'recordar')) ks.unshift('recordar');
  b.innerHTML = `<button class="${!MA_F ? 'on' : ''}" data-f="">Todos ${MA_L.length}</button>` + ks.map(k => `<button class="${MA_F === k ? 'on' : ''}" data-f="${k}">${k === 'recordar' ? '⏰ Recordar' : (MA_CLASE[k] || [k])[0]} ${cuenta(k)}</button>`).join('');
  b.querySelectorAll('button').forEach(x => x.onclick = () => { MA_F = x.dataset.f; maLista(); });
}
// cambiar el tipo que ha puesto la IA
function maClase(id, ancla) {
  document.querySelectorAll('.ma-pop').forEach(p => p.remove());
  ancla.insertAdjacentHTML('afterend', `<div class="ma-pop">Es: ${Object.entries(MA_CLASE).map(([k, v]) => `<button class="lnk" data-c="${k}">${v[0]}</button>`).join('')}</div>`);
  const p = ancla.nextElementSibling; p.onclick = ev => ev.stopPropagation();
  p.querySelectorAll('[data-c]').forEach(b => b.onclick = async () => { await jpost(`/api/correo/${id}/clase`, { clase: b.dataset.c });
    const m = MA_L.find(x => String(x.id) === String(id)); if (m) m.clase = b.dataset.c; p.remove(); maLista(); });
}

/* ---------- un cliente pide copia de sus facturas: marcar y enviar ---------- */
async function maCopia(m, partner_id, q) {
  const box = $('#ma-pp'); box.innerHTML = '<p class="pc-aviso">Buscando las facturas del cliente…</p>';
  let d; try { d = await api(`/api/correo/${m.id}/copia?partner_id=${partner_id || 0}&q=${encodeURIComponent(q || '')}`); }
  catch (e) { box.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  const P = d.peticion || {}, pide = [...(P.numeros || []), ...(P.pedidos || []), ...(P.meses || []).map(x => 'mes ' + x.slice(5, 7) + '/' + x.slice(0, 4)), ...(P.importes || []).map(x => eur(x)), P.ultima ? 'la última' : ''].filter(Boolean);
  const fila = f => `<label class="cp-f" style="display:flex;gap:8px;align-items:center;padding:6px 8px;border-top:1px solid #0001;${f.sugerida ? 'background:#fff7e0' : ''}">
      <input type="checkbox" value="${f.id}" ${f.sugerida ? 'checked' : ''}><b style="min-width:120px">${escH(f.num)}</b><span style="min-width:80px">${fdate(f.fecha)}</span>
      <span style="min-width:80px;text-align:right">${eur(f.total)}</span><small class="muted" style="flex:1">${escH(f.empresa)}${f.origen ? ' · ' + escH(f.origen) : ''}${d.clientes.length > 1 ? ' · ' + escH(f.cliente) : ''}</small>
      ${f.pagada ? '<span class="bdg b-ok">pagada</span>' : '<span class="bdg b-warn">pendiente</span>'}${f.sugerida ? '<span class="bdg b-warn">la que pide</span>' : ''}</label>`;
  box.innerHTML = `<div class="card" style="padding:12px;margin-top:10px;border-left:5px solid #5B2D82">
    <div style="font-size:16px;font-weight:bold;margin-bottom:4px">📄 Enviar copia de facturas</div>
    ${pide.length ? `<div>Pide: <b>${pide.map(escH).join(' · ')}</b></div>` : ''}
    <div>Cliente: ${d.clientes.length ? d.clientes.map(c => `<b>${escH(c.nombre)}</b>`).join(' · ') : '<i>no encontrado</i>'}
      ${d.clientes.length && !d.verificado ? ' <span class="bdg b-bad" title="El email que escribe no está en la ficha del cliente">⚠️ su email no está en la ficha: comprueba que es del cliente</span>' : ''}</div>
    <div style="margin:6px 0;display:flex;gap:6px;align-items:center"><input id="cp-q" placeholder="Buscar otro cliente (nombre o CIF)" style="flex:1"><button class="btn" id="cp-b">🔍</button></div>
    ${(d.otros || []).length ? `<div style="margin-bottom:6px">${d.otros.map(o => `<button class="lnk" data-p="${o.id}">${escH(o.nombre)}</button>`).join(' · ')}</div>` : ''}
    <div style="max-height:340px;overflow:auto;border:1px solid #0001;border-radius:6px">${d.facturas.length ? d.facturas.map(fila).join('') : '<p class="muted" style="padding:8px">Sin facturas en los dos últimos años</p>'}</div>
    <div style="margin-top:8px;display:flex;gap:8px;align-items:center;flex-wrap:wrap">Enviar a: <input id="cp-para" value="${escH(d.para)}" style="flex:1;min-width:220px">
      <button class="ac-go" id="cp-env">📤 Enviar las marcadas</button></div>
    <small class="muted">Sale desde info@foldercastellon.es con el diseño de Folder, las facturas en PDF y el recuadro de la Zona VIP${d.vip ? ' (ya tiene acceso)' : ' (no tiene acceso: se le ofrece)'}. Queda anotado en cada factura.</small></div>`;
  $('#cp-b').onclick = () => maCopia(m, 0, $('#cp-q').value);
  $('#cp-q').onkeydown = e => { if (e.key === 'Enter') maCopia(m, 0, $('#cp-q').value); };
  box.querySelectorAll('[data-p]').forEach(b => b.onclick = () => maCopia(m, +b.dataset.p));
  $('#cp-env').onclick = async () => {
    const ids = [...box.querySelectorAll('.cp-f input:checked')].map(x => +x.value);
    if (!ids.length) return alertBox('Marca alguna factura');
    const bt = $('#cp-env'); bt.disabled = true; bt.textContent = 'Enviando…';
    try { const r = await jpost(`/api/correo/${m.id}/copia_enviar`, { ids, para: $('#cp-para').value });
      alertBox(`Enviado a ${r.para}: ${r.enviadas.join(', ')}`); MA_SEL = null; $('#ma-c').innerHTML = '<p class="empty">Hecho. Elige otro correo.</p>'; maOpen(); }
    catch (e) { alertBox(e.message); bt.disabled = false; bt.textContent = '📤 Enviar las marcadas'; }
  };
}
