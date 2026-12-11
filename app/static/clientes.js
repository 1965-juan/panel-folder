/* ---------- Clientes: todas las compras de un cliente en un sitio + enviar albaranes por email ---------- */
let CL = { id: null, D: null, f: 'todo' };
const CL_T = { pedido: '🧾 Pedido', albaran: '📦 Albarán', ticket: '🏪 Ticket tienda', factura: '💶 Factura' };

function clOpen() {
  const B = $('#cl-l');
  if (!$('#cl-q').dataset.ok) {
    $('#cl-q').dataset.ok = 1;
    let t; $('#cl-q').oninput = e => { clearTimeout(t); const q = e.target.value.trim(); t = setTimeout(() => clBuscar(q), 300); };
  }
  if (CL.id) clCargar(CL.id); else B.innerHTML = '<p class="muted">Busca un cliente por nombre, NIF o email para ver todo lo que ha comprado: pedidos, albaranes, tickets de las tiendas y facturas.</p>';
}

async function clBuscar(q) {
  const R = $('#cl-r');
  if (q.length < 2) { R.innerHTML = ''; return; }
  try {
    const r = await api(`/api/cliente/buscar?q=${encodeURIComponent(q)}`);
    R.innerHTML = r.length ? r.map(c => `<button class="lnk" data-c="${c.id}" style="display:block;text-align:left;padding:4px 0"><b>${escH(c.nombre)}</b> <small class="muted">${escH(c.nif)} ${escH(c.ciudad)}</small></button>`).join('')
      : '<p class="muted">No encuentro ese cliente.</p>';
    R.querySelectorAll('[data-c]').forEach(b => b.onclick = () => { R.innerHTML = ''; $('#cl-q').value = b.textContent.trim(); clCargar(+b.dataset.c); });
  } catch (e) { R.innerHTML = `<p class="err">${escH(e.message)}</p>`; }
}

async function clCargar(id) {
  CL.id = id;
  const B = $('#cl-l'); B.innerHTML = '<p class="muted">Cargando todo lo del cliente…</p>';
  const desde = $('#cl-desde').value || '';
  try { CL.D = await api(`/api/cliente/${id}/historial${desde ? '?desde=' + desde : ''}`); } catch (e) { B.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  clPinta();
}

function clPinta() {
  const B = $('#cl-l'), D = CL.D, c = D.cliente;
  const ms = D.movimientos.filter(m => CL.f === 'todo' || m.tipo === CL.f);
  const n = t => D.movimientos.filter(m => m.tipo === t).length;
  const eur2 = v => v == null ? '' : (+v).toLocaleString('es-ES', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + ' €';
  B.innerHTML = `<div class="ti-card"><div class="ti-h"><b style="font-size:1.1em">${escH(c.nombre)}</b><span class="muted">${escH(c.nif)} · pago: ${escH(c.pago)}</span></div>
      <small class="muted">${escH(c.direccion)}${c.email ? ' · ✉️ ' + escH(c.email) : ''}${c.telefono ? ' · ☎️ ' + escH(c.telefono) : ''}</small></div>
    <div style="display:flex;gap:6px;flex-wrap:wrap;margin:10px 0">
      ${[['todo', `Todo (${D.movimientos.length})`], ['pedido', `Pedidos (${n('pedido')})`], ['albaran', `Albaranes (${n('albaran')})`], ['ticket', `Tickets de tienda (${n('ticket')})`]]
        .concat(D.ve_facturas ? [['factura', `Facturas (${n('factura')})`]] : [])
        .map(([k, t]) => `<button class="btn ${CL.f === k ? '' : 'ghost'}" data-f="${k}">${t}</button>`).join('')}
    </div>
    ${ms.length ? `<table class="co-t"><thead><tr><th>Fecha</th><th>Tipo</th><th>Documento</th><th>Empresa</th><th>Ref. / tienda</th><th class="num">Importe</th><th>Estado</th><th></th></tr></thead><tbody>
      ${ms.map((m, i) => `<tr><td>${escH((m.fecha || '').slice(0, 10).split('-').reverse().join('/'))}</td><td>${CL_T[m.tipo] || m.tipo}</td>
        <td><a href="${m.url}" target="_blank" rel="noopener"><b>${escH(m.doc)}</b></a></td><td>${escH(m.empresa)}</td><td><small>${escH(m.ref)}</small></td>
        <td class="num">${eur2(m.importe)}</td><td><small>${escH(m.estado)}</small></td>
        <td>${m.picking_id ? `<button class="lnk" data-env="${i}">✉️ enviar albarán</button>` : ''}</td></tr>`).join('')}</tbody></table>`
      : '<p class="empty">No hay nada en este periodo.</p>'}`;
  B.querySelectorAll('[data-f]').forEach(b => b.onclick = () => { CL.f = b.dataset.f; clPinta(); });
  B.querySelectorAll('[data-env]').forEach(b => b.onclick = () => clEnviar(ms[+b.dataset.env], c.email));
}

async function clEnviar(m, email) {
  const para = prompt(`Enviar el albarán valorado de ${m.doc} por email.\nSale desde info@foldercastellon.es con el PDF del albarán.\n\nEmail del cliente (varios separados por coma):`, email || '');
  if (!para) return;
  try { const r = await jpost('/api/albaran/enviar', { picking_id: m.picking_id, email: para }); alertBox(`✅ Albarán ${r.albaran} enviado a ${r.para}`); }
  catch (e) { alertBox(e.message); }
}
