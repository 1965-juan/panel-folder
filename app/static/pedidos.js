/* ---------- Nuevo pedido de cliente (presupuesto o pedido en Odoo) y buscador de Artículos ---------- */
let PE = { cli: null, lin: [] };
try { const g = JSON.parse(localStorage.getItem('pf_pedido') || 'null'); if (g && Array.isArray(g.lin)) PE = g; } catch (_) { }
const peGuarda = () => { try { localStorage.setItem('pf_pedido', JSON.stringify(PE)); } catch (_) { } };
let PE_EMPS = null;

async function peOpen() {
  if (!PE_EMPS) {
    try { PE_EMPS = await api('/api/empresas'); } catch (e) { PE_EMPS = []; }
    const sel = $('#pe-emp'); sel.innerHTML = '';
    PE_EMPS.forEach(e => { const o = document.createElement('option'); o.value = e.id; o.textContent = e.name; sel.appendChild(o); });
    if (PE.emp && PE_EMPS.some(e => e.id == PE.emp)) sel.value = PE.emp;
    // almacén y compras venden siempre con DISTRIPLUS: no se pregunta
    const dis = PE_EMPS.find(e => /DISTRIPLUS/i.test(e.name));
    const soloDis = !ADMIN || ['almacen', 'compras'].includes((window.YO || {}).usuario);
    if (soloDis && dis) { sel.value = dis.id; PE.emp = dis.id; }
    $('#pe-emp-l').hidden = soloDis;
    sel.onchange = () => { PE.emp = sel.value; peGuarda(); pePinta(); };
  }
  $('#pe-ref').value = PE.ref || ''; $('#pe-nota').value = PE.nota || ''; $('#pe-nent').value = PE.nent || '';
  pePinta(); peDirs();
}

// direcciones de entrega del cliente elegido (la de entrega primero, como en Odoo)
async function peDirs() {
  const l = $('#pe-dir-l'), sel = $('#pe-dir');
  $('#pe-hist').disabled = !PE.cli; $('#pe-hist').title = PE.cli ? '' : 'Elige primero el cliente'; if (!PE.cli) { $('#pe-hbox').hidden = true; }
  if (!PE.cli) { l.hidden = true; return; }
  try {
    const d = await api(`/api/pedidos/cliente/${PE.cli.id}`);
    sel.innerHTML = d.direcciones.map(x => `<option value="${x.id}">${escH((x.entrega ? '🚚 ' : '') + x.nombre + (x.direccion ? ' — ' + x.direccion : ''))}</option>`).join('');
    if (PE.dir && d.direcciones.some(x => x.id == PE.dir)) sel.value = PE.dir; else PE.dir = d.direcciones[0] ? d.direcciones[0].id : null;
    l.hidden = d.direcciones.length < 2;
    sel.onchange = () => { PE.dir = +sel.value; peGuarda(); };
  } catch (e) { l.hidden = true; }
}

// histórico de compras del cliente: un clic lo añade al presupuesto
$('#pe-hist').onclick = async () => {
  const bx = $('#pe-hbox');
  if (!bx.hidden) { bx.hidden = true; return; }
  bx.hidden = false; bx.innerHTML = '<p class="muted">Cargando lo que ha comprado…</p>';
  try {
    const d = await api(`/api/pedidos/historico/${PE.cli.id}`);
    // una sola fila por referencia: la de la última compra (sumando veces y unidades)
    const por = {};
    d.articulos.forEach(a => { const k = a.ref || ('#' + a.product_id), x = por[k];
      if (!x) por[k] = { ...a };
      else { x.veces += a.veces; x.cantidad += a.cantidad; if (a.ultima > x.ultima) Object.assign(x, { product_id: a.product_id, nombre: a.nombre, ultima: a.ultima, precio: a.precio, pvp: a.pvp, dto: a.dto }); } });
    const r = Object.values(por);
    if (!r.length) { bx.innerHTML = '<p class="muted">No ha comprado nada en los últimos 12 meses.</p>'; return; }
    let orden = 'az';
    const pinta = () => {
      const l = r.slice().sort(orden === 'az' ? (a, b) => a.nombre.localeCompare(b.nombre, 'es') : orden === 'veces' ? (a, b) => b.veces - a.veces || a.nombre.localeCompare(b.nombre, 'es') : (a, b) => b.ultima.localeCompare(a.ultima));
      const q = ($('#pe-hq') ? $('#pe-hq').value : '').toLowerCase();
      bx.querySelector('table').innerHTML = l.map(a => `<tr data-n="${escH((a.nombre + ' ' + a.ref).toLowerCase())}" ${q && !(a.nombre + ' ' + a.ref).toLowerCase().includes(q) ? 'hidden' : ''}><td><b>${escH(a.nombre)}</b><br><small class="muted">${escH(a.ref)} · ${a.veces} ${a.veces === 1 ? 'vez' : 'veces'} · ${+a.cantidad} ud. · último ${fdate(a.ultima)} a ${eur(a.precio)}${a.dto ? ` −${+a.dto}%` : ''}</small></td>
        <td><button class="btn" data-p="${a.product_id}">${PE.lin.some(x => x.product_id === a.product_id) ? '✔' : '＋'}</button></td></tr>`).join('');
      bx.querySelectorAll('[data-p]').forEach(b => b.onclick = () => { const a = r.find(x => x.product_id === +b.dataset.p); peAnade({ id: a.product_id, nombre: a.nombre, ref: a.ref, pvp: a.pvp, dto: a.dto || 0, ultima: a.ultima, precio_hist: a.precio }); b.textContent = '✔'; });
      bx.querySelectorAll('[data-o]').forEach(b => b.classList.toggle('on', b.dataset.o === orden));
    };
    bx.innerHTML = `<div class="pe-hh"><b>Lo que ha comprado en 12 meses (${r.length})</b> <input id="pe-hq" type="search" placeholder="filtrar…">
      <span class="pe-ord">Ordenar: <a href="#" data-o="az">A-Z</a> <a href="#" data-o="veces">más pedidos</a> <a href="#" data-o="ultima">más recientes</a></span> <a href="#" class="lnk" id="pe-hx">cerrar</a></div>
      <table class="pe-t"></table>`;
    bx.querySelectorAll('[data-o]').forEach(b => b.onclick = e => { e.preventDefault(); orden = b.dataset.o; pinta(); });
    $('#pe-hx').onclick = e => { e.preventDefault(); bx.hidden = true; };
    $('#pe-hq').oninput = () => pinta();
    pinta();
  } catch (e) { bx.innerHTML = `<p class="err">${escH(e.message)}</p>`; }
};

function pePinta() {
  $('#pe-cli').innerHTML = PE.cli ? `<b>${escH(PE.cli.nombre)}</b>${PE.cli.nif ? ' · ' + escH(PE.cli.nif) : ''}${PE.cli.email ? `<br><small class="muted">${escH(PE.cli.email)}</small>` : ''} <a href="#" id="pe-cx" class="lnk">cambiar</a>` : '<span class="muted">Ningún cliente elegido</span>';
  const cx = $('#pe-cx'); if (cx) cx.onclick = e => { e.preventDefault(); PE.cli = null; PE.dir = null; peGuarda(); pePinta(); peDirs(); $('#pe-cq').focus(); };
  // aviso de forma de pago incompleta (solo cuando cambia el cliente o la empresa)
  let pb = $('#pe-pago'); if (!pb) { $('#pe-cli').insertAdjacentHTML('afterend', '<div id="pe-pago"></div>'); pb = $('#pe-pago'); }
  const kp = PE.cli ? `${PE.cli.id}|${PE.emp || ''}` : '';
  if (kp !== pb.dataset.k) { pb.dataset.k = kp; pb.innerHTML = ''; if (PE.cli) pagoAviso(pb, PE.cli.id, `company=${PE.emp || 'all'}`); }
  const tb = $('#pe-lin'); tb.innerHTML = '';
  const mover = (i, d) => { const j = i + d; if (j < 0 || j >= PE.lin.length) return; [PE.lin[i], PE.lin[j]] = [PE.lin[j], PE.lin[i]]; peGuarda(); pePinta(); };
  const botones = i => `<td style="white-space:nowrap"><button class="tb-x pe-up" title="Subir">↑</button><button class="tb-x pe-dw" title="Bajar">↓</button><button class="tb-x pe-del" title="Quitar">✕</button></td>`;
  PE.lin.forEach((l, i) => {
    const tr = document.createElement('tr');
    if (l.tipo === 'nota' || l.tipo === 'seccion') {
      tr.innerHTML = `<td colspan="4"><input class="pe-tx" style="width:100%;${l.tipo === 'seccion' ? 'font-weight:700;background:#f3f0f7' : 'font-style:italic'}" placeholder="${l.tipo === 'seccion' ? 'Título de la sección (p. ej. «Imprenta»)' : 'Nota: sale como texto en el presupuesto y el pedido'}"></td>${botones(i)}`;
      tr.querySelector('.pe-tx').value = l.texto || '';
    } else if (l.tipo === 'libre') {
      tr.innerHTML = `<td${l.validar ? ' style="background:#fff4e0"' : ''}><textarea class="pe-tx" rows="2" style="width:100%" placeholder="Descripción del trabajo (p. ej. 50 carteles A3 «En Nadal al teu poble 2026»)"></textarea><br>
        ${l.validar ? `<small style="color:#a35a00;font-weight:600">⚠️ por validar${l.codigo ? ' · ref. cliente ' + escH(l.codigo) : ''}</small> <a href="#" class="lnk pe-bv">🔎 buscar el artículo y cambiarlo</a>${(l.opciones || []).length ? `<select class="pe-op" style="max-width:100%;margin-top:3px"><option value="">— o elige una opción (${l.opciones.length}) —</option>${l.opciones.map((o, k) => `<option value="${k}">${escH(o.ref)} · ${escH(o.nombre.slice(0, 50))} · stock ${o.stock}</option>`).join('')}</select>` : ''}`
          : '<small class="muted">línea libre · TRABAJOS IMPRENTA</small>'}</td>
        <td><input type="number" min="0" step="any" value="${l.cantidad}" class="pe-n"></td><td><input type="number" min="0" step="0.01" value="${l.precio ?? ''}" placeholder="precio" class="pe-p"></td>
        <td><input type="number" min="0" max="100" step="0.01" value="${l.dto || ''}" placeholder="0" class="pe-d" style="width:70px"></td>${botones(i)}`;
      tr.querySelector('.pe-tx').value = l.texto || '';
    } else {
      tr.innerHTML = `<td><b></b><br><small class="muted"></small> <a href="#" class="lnk pe-cm" style="font-size:.85em">${l.texto ? '' : '💬 añadir comentario'}</a>
          <textarea class="pe-tx" rows="2" style="width:100%;margin-top:4px;${l.texto ? '' : 'display:none'}" placeholder="Comentario debajo de la línea (medidas, colores, modelo, entrega…)"></textarea></td>
        <td><input type="number" min="0" step="any" value="${l.cantidad}" class="pe-n"></td>
        <td><input type="number" min="0" step="0.01" value="${l.precio ?? ''}" placeholder="${l.pvp ? (+l.pvp).toFixed(2) : ''}" class="pe-p">${l.precio_hist != null ? `<br><small class="muted" title="Precio de su última compra">últ. ${eur(l.precio_hist)}${l.fecha_hist ? ' · ' + fdate(l.fecha_hist) : ''}</small> ${l.precio == null ? '<a href="#" class="lnk pe-uh" style="font-size:.8em">usar</a>' : (+l.precio === +l.precio_hist ? '' : '<a href="#" class="lnk pe-uh" style="font-size:.8em">usar</a>')} ${l.precio != null ? '<a href="#" class="lnk pe-ut" style="font-size:.8em">tarifa</a>' : ''}` : ''}</td>
        <td><input type="number" min="0" max="100" step="0.01" value="${l.dto || ''}" placeholder="0" class="pe-d" style="width:70px">${l.dto_hist ? `<br><small class="muted" title="Descuento de la última compra">últ. ${fdate(l.dto_hist)}</small>` : ''}</td>${botones(i)}`;
      tr.querySelector('b').textContent = l.nombre; tr.querySelector('small').textContent = [l.ref, l.ref_fab].filter(Boolean).join(' · ');
      tr.querySelector('.pe-tx').value = l.texto || '';
      tr.querySelector('.pe-cm').onclick = e => { e.preventDefault(); e.target.textContent = ''; const t = tr.querySelector('.pe-tx'); t.style.display = ''; t.focus(); };
    }
    const bv = tr.querySelector('.pe-bv'); if (bv) bv.onclick = e => { e.preventDefault(); PE.reemplazar = i; const q = $('#pe-aq'); q.value = l.descripcion || l.texto || ''; q.scrollIntoView({ block: 'center' }); q.focus(); q.dispatchEvent(new Event('input')); alertBox('Elige el artículo en el buscador: sustituirá a esa línea'); };
    const op = tr.querySelector('.pe-op'); if (op) op.onchange = e => { if (e.target.value === '') return; PE.reemplazar = i; peAnade(l.opciones[+e.target.value]); };
    const tx = tr.querySelector('.pe-tx'); if (tx) tx.oninput = e => { l.texto = e.target.value; peGuarda(); };
    const n = tr.querySelector('.pe-n'); if (n) n.onchange = e => { l.cantidad = +e.target.value || 0; peGuarda(); };
    const p = tr.querySelector('.pe-p'); if (p) p.onchange = e => { l.precio = e.target.value === '' ? null : +e.target.value; peGuarda(); };
    const uh = tr.querySelector('.pe-uh'); if (uh) uh.onclick = e => { e.preventDefault(); l.precio = +l.precio_hist; peGuarda(); pePinta(); };
    const ut = tr.querySelector('.pe-ut'); if (ut) ut.onclick = e => { e.preventDefault(); l.precio = null; peGuarda(); pePinta(); };
    const dd = tr.querySelector('.pe-d'); if (dd) dd.onchange = e => { l.dto = e.target.value === '' ? 0 : Math.max(0, Math.min(100, +e.target.value)); peGuarda(); };
    tr.querySelector('.pe-del').onclick = () => { PE.lin.splice(i, 1); peGuarda(); pePinta(); };
    tr.querySelector('.pe-up').onclick = () => mover(i, -1);
    tr.querySelector('.pe-dw').onclick = () => mover(i, 1);
    tr.dataset.i = i;
    tb.appendChild(tr);
    if (peEsIngraf() && (l.tipo === 'libre' || (!l.tipo && l.product_id))) peGpFila(l, i, tr, tb);
  });
  let mas = $('#pe-mas');
  if (!mas) {
    $('#pe-lin').closest('table').insertAdjacentHTML('afterend', `<div id="pe-mas" style="display:flex;gap:6px;flex-wrap:wrap;margin:8px 0">
      <button class="btn" data-m="art">＋ Otro artículo</button><button class="btn" data-m="libre">＋ Línea libre (escrita a mano)</button>
      <button class="btn" data-m="nueva">＋ Artículo nuevo (darlo de alta)</button><button class="btn" data-m="lista" style="background:#4c1d70;color:#fff">📋 Pegar la lista del cliente (referencias)</button><button class="btn" data-m="nota">＋ Nota</button><button class="btn" data-m="seccion">＋ Sección</button></div>`);
    mas = $('#pe-mas');
    mas.querySelectorAll('[data-m]').forEach(b => b.onclick = () => {
      const m = b.dataset.m;
      if (m === 'art') { $('#pe-aq').scrollIntoView({ block: 'center' }); $('#pe-aq').focus(); return; }
      if (m === 'lista') return peLista();
      if (m === 'nueva') { $('#pe-aq').scrollIntoView({ block: 'center' }); peNuevoArt($('#pe-aq').value.trim()); return; }
      PE.lin.push(m === 'libre' ? { tipo: 'libre', texto: '', cantidad: 1, precio: null } : { tipo: m, texto: '' });
      peGuarda(); pePinta();
      const ult = $('#pe-lin').lastElementChild; if (ult) ult.querySelector('.pe-tx').focus();
    });
  }
  $('#pe-vacio').hidden = !!PE.lin.length;
  const nArt = PE.lin.filter(l => l.tipo !== 'nota' && l.tipo !== 'seccion').length;
  const sgb = $('#pe-sg'); if (sgb) { sgb.hidden = !PE.sg; if (PE.sg) { sgb.innerHTML = `📥 Presupuesto para el correo de <b>${escH(PE.sg.cliente || PE.sg.de)}</b>: «${escH(PE.sg.asunto || '')}»${PE.sg.que ? ' — ' + escH(PE.sg.que) : ''} <a href="#" class="lnk" id="pe-sgx">quitar</a>`; $('#pe-sgx').onclick = e => { e.preventDefault(); PE.sg = null; peGuarda(); pePinta(); }; } }
  const env = $('#pe-env'); env.hidden = !PE.sg || !!PE.sg.alm;
  const et = $('#pe-env-to'), ek = PE.sg ? PE.sg.clave || PE.sg.de || '' : '';
  if (et.dataset.k !== ek) { et.dataset.k = ek; et.value = PE.sg ? (PE.sg.de || '') : ''; }   // cada correo con su remitente (no el del anterior)
  const mailCli = PE.sg ? ($('#pe-env-to').value || PE.sg.de) : (PE.cli && PE.cli.email);
  $('#pe-avi').disabled = !(PE.cli && mailCli);
  $('#pe-avi-e').textContent = PE.cli ? (mailCli ? `(${mailCli})` : '(el cliente no tiene email)') : '';
  $('#pe-pre').textContent = PE.sg && $('#pe-env-ck').checked ? '💾 Guardar presupuesto y enviárselo' : '💾 Guardar como presupuesto';
  const n = document.querySelector('.side nav a[data-v="pedidos"]');
  if (n) n.textContent = nArt ? `Nuevo pedido (${nArt})` : 'Nuevo pedido';
}

// ---- pedir a proveedor (GestProv) desde Nuevo pedido: se deja preparado en la línea y se crea al guardar el presupuesto/pedido ----
let PE_GPROV = null; const PE_GFILES = new WeakMap();
const peEsIngraf = () => { const e = $('#pe-emp'); return !!e && /INGRAF/i.test(e.options[e.selectedIndex]?.text || ''); };
function peGpFila(l, i, tr, tb) {
  const fila = document.createElement('tr'); fila.className = 'd-gp';
  const g = l.gp;
  const pn = g && PE_GPROV ? (PE_GPROV.find(p => String(p.id) === String(g.prov)) || {}).nombre : '';
  fila.innerHTML = `<td colspan="5" style="font-size:.9em;padding-top:0"><a href="#" class="lnk pe-gpt">🏭 ${g ? `Se pedirá precio a <b>${escH(pn || 'proveedor')}</b> al guardar${(PE_GFILES.get(l) || []).length ? ` · 📎 ${PE_GFILES.get(l).length}` : ''} (cambiar)` : 'Pedir precio a proveedor (GestProv)'}</a>
    ${g ? ' <a href="#" class="lnk pe-gpq">quitar</a>' : ''}<div class="gp-f" hidden style="border:1px solid #d9cde8;border-radius:10px;padding:8px 10px;margin:6px 0;background:#faf7fd"><small class="muted">Cargando proveedores…</small></div></td>`;
  tb.appendChild(fila);
  const f = fila.querySelector('.gp-f');
  fila.querySelector('.pe-gpt').onclick = async e => {
    e.preventDefault(); f.hidden = !f.hidden; if (f.hidden) return;
    if (!PE_GPROV) { try { PE_GPROV = (await api('/api/gestprov/proveedores')).proveedores; } catch (er) { f.innerHTML = `<p class="err">${escH(er.message)}</p>`; return; } }
    const cli = ((PE.cli && PE.cli.nombre) || '').split(/[ ,]/)[0].toUpperCase();
    const desc = g ? g.desc : `${cli} :${l.cantidad} ${l.tipo === 'libre' ? (l.texto || '') : l.nombre}${l.tipo !== 'libre' && l.texto ? ' · ' + l.texto : ''}`.replace(/\s+/g, ' ');
    f.innerHTML = `<label>Proveedor <select class="gp-p">${PE_GPROV.map(p => `<option value="${p.id}" ${g && String(g.prov) === String(p.id) ? 'selected' : ''}>${escH(p.nombre)}${p.categoria ? ' · ' + escH(p.categoria) : ''}</option>`).join('')}</select></label>
      <label style="display:block;margin:4px 0">Trabajo <input class="gp-d" style="width:100%;box-sizing:border-box"></label>
      <label>Fecha límite <input type="date" class="gp-fl" value="${g ? g.fl : new Date(Date.now() + 7 * 864e5).toISOString().slice(0, 10)}"></label>
      <label>Prioridad <select class="gp-pr">${['normal', 'alta', 'urgente'].map(x => `<option ${g && g.pr === x ? 'selected' : ''}>${x}</option>`).join('')}</select></label>
      <label style="display:block;margin:4px 0">Notas para el proveedor <input class="gp-n" style="width:100%;box-sizing:border-box" placeholder="medidas, papel, acabados…"></label>
      ${gpExtraHtml()}
      <button class="ac-go gp-ok">✔ Dejarlo preparado</button> <small class="muted">Se crea en GestProv y se avisa al proveedor cuando guardes el presupuesto o el pedido.</small>`;
    f.querySelector('.gp-d').value = desc; f.querySelector('.gp-n').value = g ? g.notas || '' : '';
    if (g) f.querySelector('.gp-via').value = g.via || 'email';
    f.querySelector('.gp-ok').onclick = () => {
      l.gp = { prov: f.querySelector('.gp-p').value, desc: f.querySelector('.gp-d').value, fl: f.querySelector('.gp-fl').value, pr: f.querySelector('.gp-pr').value,
        notas: f.querySelector('.gp-n').value, via: f.querySelector('.gp-via').value };
      const fs = [...(f.querySelector('.gp-fi').files || [])]; if (fs.length) PE_GFILES.set(l, fs);
      peGuarda(); pePinta();
    };
  };
  const q = fila.querySelector('.pe-gpq'); if (q) q.onclick = e => { e.preventDefault(); delete l.gp; PE_GFILES.delete(l); peGuarda(); pePinta(); };
  if (g && !PE_GPROV) api('/api/gestprov/proveedores').then(r => { PE_GPROV = r.proveedores; pePinta(); }).catch(() => {});
}
async function peGpCrear(r) {
  const out = [];
  for (const [k, l] of PE.lin.entries()) {
    if (!l.gp) continue;
    const ln = (r.lineas || []).find(x => x.k === k);
    if (!ln) { out.push(`⚠️ ${l.gp.desc}: no encuentro la línea, pídelo desde Ventas`); continue; }
    try {
      const g = await jpost('/api/gestprov/pedir', { line_id: ln.id, proveedor_id: +l.gp.prov, descripcion: l.gp.desc, fecha_limite: l.gp.fl, prioridad: l.gp.pr, notas: l.gp.notas });
      const m = await gpDespues(g, PE_GFILES.get(l) || [], l.gp.via || 'email');
      out.push(`🏭 ${g.ref} creado.${m}`);
    } catch (e) { out.push(`⚠️ ${l.gp.desc}: ${e.message}`); }
  }
  return out;
}

// tras elegir un artículo: se cierra el buscador y se va a su línea con las unidades listas para escribir
function peFocoLinea(pid) {
  const i = PE.lin.map((l, k) => [l, k]).reverse().find(([l]) => !l.tipo && l.product_id === pid);
  const tr = i && $('#pe-lin').querySelector(`tr[data-i="${i[1]}"]`);
  if (!tr) return;
  tr.scrollIntoView({ block: 'center', behavior: 'smooth' });
  tr.style.transition = 'background 1.5s'; tr.style.background = '#fff3c4'; setTimeout(() => tr.style.background = '', 1600);
  const n = tr.querySelector('.pe-n'), p = tr.querySelector('.pe-p');
  if (n) { setTimeout(() => { n.focus(); n.select(); }, 250);
    n.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); n.dispatchEvent(new Event('change')); if (p) { p.focus(); p.select(); } } };
    if (p) p.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); p.dispatchEvent(new Event('change')); $('#pe-aq').scrollIntoView({ block: 'center' }); $('#pe-aq').focus(); } };
  }
}
function peAnade(a) {
  if (PE.reemplazar != null && PE.lin[PE.reemplazar]) {   // cambiar una línea «por validar» por el artículo elegido, con su cantidad
    const v = PE.lin[PE.reemplazar]; PE.reemplazar = null;
    Object.assign(v, { tipo: '', product_id: a.id, nombre: a.nombre, ref: a.ref, ref_fab: a.ref_fab, pvp: a.pvp, precio: null, texto: '', validar: false });
    peGuarda(); pePinta(); return;
  }
  const ya = PE.lin.find(l => !l.tipo && l.product_id === a.id && !l.texto);
  if (ya) ya.cantidad = (+ya.cantidad || 0) + 1;
  else {
    const nl = { product_id: a.id, nombre: a.nombre, ref: a.ref, ref_fab: a.ref_fab, pvp: a.pvp, cantidad: 1, precio: null, dto: a.dto || 0, dto_hist: a.dto ? a.ultima : '',
      precio_hist: a.precio_hist ?? null, fecha_hist: a.ultima || '' };
    PE.lin.push(nl);
    // precio y descuento de la última vez que lo compró: el descuento se pone solo; el precio se enseña para elegir (tarifa nueva o el de antes)
    if (PE.cli && a.precio_hist == null) api(`/api/pedidos/ultimo/${PE.cli.id}/${a.id}`).then(u => {
      if (!u || u.precio == null) return;
      nl.precio_hist = u.precio; nl.fecha_hist = u.fecha;
      if (u.dto > 0 && !nl.dto) { nl.dto = u.dto; nl.dto_hist = u.fecha; }
      peGuarda(); pePinta(); }).catch(() => {});
  }
  peGuarda(); pePinta();
}

document.addEventListener('click', e => {
  if (e.target && e.target.id === 'pe-dtoall') {
    e.preventDefault();
    const v = prompt('Descuento (%) para todas las líneas de artículos:', '');
    if (v === null) return;
    const d = Math.max(0, Math.min(100, +String(v).replace(',', '.') || 0));
    PE.lin.forEach(l => { if (l.tipo !== 'nota' && l.tipo !== 'seccion') l.dto = d; });
    peGuarda(); pePinta();
  }
});

// artículo que no existe: alta rápida en Odoo (nombre, ref y precio) y al pedido; el resto se completa luego en Odoo
function peNuevoArt(q) {
  const box = $('#pe-asug');
  box.innerHTML = `<div style="padding:10px;background:#e6f4ea;border-radius:8px">
    <b>➕ Artículo nuevo</b> <small class="muted">· queda creado en Odoo sin publicar en la web; proveedor, EAN, foto… los completas luego allí</small>
    <div style="display:grid;grid-template-columns:auto 1fr;gap:6px 8px;align-items:center;margin-top:8px">
      <label>Nombre</label><input id="pn-nom" value="${escH(q)}">
      <label>Referencia</label><input id="pn-ref" placeholder="opcional">
      <label>PVP sin IVA</label><input id="pn-pvp" type="number" step="any" min="0" placeholder="0,00">
      <label>Coste</label><input id="pn-cos" type="number" step="any" min="0" placeholder="opcional"></div>
    <div style="margin-top:8px"><button class="btn" id="pn-ok">Crear y añadir al pedido</button> <a href="#" id="pn-no">cancelar</a></div></div>`;
  $('#pn-nom').focus();
  $('#pn-no').onclick = e => { e.preventDefault(); box.innerHTML = ''; };
  $('#pn-ok').onclick = async () => {
    const b = $('#pn-ok'); b.disabled = true; b.textContent = 'Creando…';
    try {
      const r = await jpost('/api/correo/articulos/crear', { nombre: $('#pn-nom').value, ref: $('#pn-ref').value, pvp: $('#pn-pvp').value, coste: $('#pn-cos').value });
      peAnade({ id: r.product_id, nombre: r.articulo, ref: $('#pn-ref').value.trim(), ref_fab: '', pvp: r.pvp });
      box.innerHTML = ''; $('#pe-aq').value = '';
      alertBox(`Artículo «${r.articulo}» creado en Odoo y añadido al pedido. Acuérdate de completar su ficha en Odoo.`);
    } catch (e) { alertBox(e.message); b.disabled = false; b.textContent = 'Crear y añadir al pedido'; }
  };
}

// buscadores con espera (no lanzar una búsqueda por tecla)
const peDebounce = (fn, ms = 300) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };

$('#pe-cq').oninput = peDebounce(async () => {
  const q = $('#pe-cq').value.trim(), box = $('#pe-csug');
  if (q.length < 2) { box.innerHTML = ''; return; }
  try {
    const r = await api(`/api/pedidos/clientes?q=${encodeURIComponent(q)}`);
    box.innerHTML = r.map((c, i) => `<a href="#" data-i="${i}"><b>${escH(c.nombre)}</b> <small class="muted">${escH([c.nif, c.ciudad].filter(Boolean).join(' · '))}</small></a>`).join('') || '<small class="muted">Ningún cliente con ese nombre</small>';
    box.querySelectorAll('a').forEach(a => a.onclick = e => { e.preventDefault(); PE.cli = r[+a.dataset.i]; PE.dir = null; peGuarda(); box.innerHTML = ''; $('#pe-cq').value = ''; pePinta(); peDirs(); });
  } catch (e) { box.innerHTML = `<small class="err">${escH(e.message)}</small>`; }
});

$('#pe-aq').oninput = peDebounce(async () => {
  const q = $('#pe-aq').value.trim(), box = $('#pe-asug');
  if (q.length < 2) { box.innerHTML = ''; return; }
  try {
    const r = (await api(`/api/articulos?q=${encodeURIComponent(q)}`)).articulos;
    box.innerHTML = (r.map((a, i) => `<a href="#" data-i="${i}"><b>${escH(a.nombre)}</b> <small class="muted">${escH(a.ref)}${a.ref_fab ? ' · ' + escH(a.ref_fab) : ''} · ${eur(a.pvp)} · stock ${a.stock.map(s => `${s.donde.replace('Tienda ', 'T')} ${+s.hay}`).join(' / ')}</small></a>`).join('') || '<small class="muted">Ningún artículo</small>')
      + `<a href="#" data-nuevo="1" style="color:#1e8e3e"><b>➕ Crear artículo nuevo «${escH(q)}»</b> <small class="muted">si no lo tenemos dado de alta (luego se completa en Odoo)</small></a>`;
    box.querySelectorAll('a[data-i]').forEach(x => x.onclick = e => { e.preventDefault(); const art = r[+x.dataset.i]; peAnade(art); box.innerHTML = ''; $('#pe-aq').value = ''; peFocoLinea(art.id); });
    box.querySelector('a[data-nuevo]').onclick = e => { e.preventDefault(); peNuevoArt(q); };
  } catch (e) { box.innerHTML = `<small class="err">${escH(e.message)}</small>`; }
});
$('#pe-aq').onkeydown = e => { if (e.key === 'Escape') { $('#pe-asug').innerHTML = ''; } };
$('#pe-ref').onchange = e => { PE.ref = e.target.value; peGuarda(); };
$('#pe-nota').onchange = e => { PE.nota = e.target.value; peGuarda(); };
$('#pe-nent').onchange = e => { PE.nent = e.target.value; peGuarda(); };
$('#pe-borra').onclick = () => { if (!PE.lin.length && !PE.cli) return; if (!confirm('¿Vaciar el pedido que estás haciendo?')) return; PE = { cli: null, lin: [], emp: PE.emp }; peGuarda(); peOpen(); $('#pe-res').innerHTML = ''; };

async function peCrea(confirmar) {
  if (!PE.cli) return alertBox('Elige primero el cliente');
  if (!PE.lin.length) return alertBox('Añade algún artículo');
  const pv = PE.lin.filter(l => l.validar).length;
  if (pv && !confirm(`Quedan ${pv} línea(s) ⚠️ por validar. Si sigues, irán como línea de texto con su descripción (sin artículo). ${confirmar ? '¿Confirmar el pedido igualmente?' : '¿Guardar el presupuesto igualmente?'}`)) return;
  const emp = $('#pe-emp'), nomEmp = emp.options[emp.selectedIndex]?.text || '';
  const para = PE.sg ? $('#pe-env-to').value.split(/[,;\s]+/).map(x => x.trim()).filter(x => x.includes('@')) : [];
  const mail = para.length ? para.join(', ') : PE.cli.email;
  const avi = confirmar && $('#pe-avi').checked && mail;
  const envPre = !confirmar && PE.sg && !PE.sg.alm && $('#pe-env-ck').checked;
  if (envPre && !para.length) return alertBox('Pon el email al que enviar el presupuesto');
  if (!confirm(`¿${confirmar ? 'Crear el PEDIDO' + (avi ? ' y enviar la confirmación a ' + mail : '') : 'Guardar el PRESUPUESTO' + (envPre ? ' y enviárselo a ' + mail : '')} de ${PE.cli.nombre} (${PE.lin.length} artículos) en ${nomEmp}?`)) return;
  const bs = [$('#pe-pre'), $('#pe-ped')]; bs.forEach(b => b.disabled = true);
  try {
    const r = await jpost('/api/pedidos/crear', { empresa: +emp.value, partner_id: PE.cli.id, ref: $('#pe-ref').value, nota: $('#pe-nota').value, confirmar,
      entrega: PE.dir || 0, nota_entrega: $('#pe-nent').value, avisar: !!avi, email: para.join(','),
      lineas: PE.lin.map((l, k) => ({ k, tipo: l.tipo || '', product_id: l.product_id || 0, cantidad: l.cantidad, precio: l.precio, dto: l.dto || 0, texto: l.texto || '' })) });
    $('#pe-res').innerHTML = `<div class="pe-ok"><b>✅ ${r.estado === 'sale' ? 'Pedido' : 'Presupuesto'} ${escH(r.nombre)} creado</b>${r.avisado ? ' · 📧 confirmación enviada al cliente' : ''}${r.aviso ? ' · ⚠️ ' + escH(r.aviso) : ''} · ${escH(PE.cli.nombre)} · ${eur(r.base)} + IVA = <b>${eur(r.total)}</b>
      <table class="pe-t">${r.lineas.map(l => l.nota ? `<tr><td colspan="4"><i>${escH(l.articulo)}</i></td></tr>` : `<tr><td>${escH(l.articulo)}</td><td>${+l.cantidad}</td><td>${eur(l.precio)}${l.dto ? ` −${l.dto}%` : ''}</td><td>${eur(l.subtotal)}</td></tr>`).join('')}</table>
      <a class="btn" target="_blank" rel="noopener" href="${r.odoo}">Abrir en Odoo ↗</a> <a class="btn" href="#ventas">Ver en Ventas</a></div>`;
    if (PE.lin.some(l => l.gp)) {   // lo que se dejó preparado para pedir a proveedor
      const gp = await peGpCrear(r);
      if (gp.length) $('#pe-res').querySelector('.pe-ok').insertAdjacentHTML('beforeend', `<div style="margin-top:6px">${gp.map(escH).join('<br>')}</div>`);
    }
    if (envPre) {   // el presupuesto en PDF al que escribió el correo
      try { await jpost(`/api/ventas/${r.id}/email?company=${r.cid}`, { tipo: 'presupuesto', para, nota: $('#pe-env-nota').value });
        $('#pe-res').querySelector('.pe-ok b').insertAdjacentHTML('afterend', ` · 📧 enviado a ${escH(para.join(', '))}`); }
      catch (e) { alertBox('El presupuesto está creado, pero no se pudo enviar: ' + e.message + '\nEnvíalo desde Ventas.'); }
    }
    $('#pe-env-to').value = ''; $('#pe-env-nota').value = '';
    if (PE.sg) { try { await jpost(PE.sg.alm ? '/api/seg/almacen/marca' : '/api/seg/marca', { claves: [PE.sg.clave], estado: 'hecho', nota: `${r.estado === 'sale' ? 'Pedido' : 'Presupuesto'} ${r.nombre}` }); } catch (_) { } }
    PE = { cli: null, lin: [], emp: PE.emp }; peGuarda(); $('#pe-ref').value = ''; $('#pe-nota').value = ''; $('#pe-nent').value = ''; $('#pe-hbox').hidden = true; pePinta(); peDirs();
  } catch (e) { alertBox(e.message); }
  bs.forEach(b => b.disabled = false);
}
$('#pe-pre').onclick = () => peCrea(false);
$('#pe-env-ck').onchange = () => pePinta();
$('#pe-env-to').oninput = () => { const t = $('#pe-avi-e'); if (t && PE.cli) t.textContent = `(${$('#pe-env-to').value})`; };
$('#pe-ped').onclick = () => peCrea(true);

/* ---------- Artículos ---------- */
function arOpen() { $('#ar-q').focus(); if (!$('#ar-list').innerHTML) $('#ar-list').innerHTML = '<p class="muted">Escribe al menos 2 letras: nombre, ref. Folder, ref. fabricante o código de barras.</p>'; }

$('#ar-q').oninput = peDebounce(async () => {
  const q = $('#ar-q').value.trim(), box = $('#ar-list');
  if (q.length < 2) return;
  $('#ar-info').textContent = 'Buscando…';
  try {
    const d = await api(`/api/articulos?q=${encodeURIComponent(q)}`), r = d.articulos;
    $('#ar-info').textContent = r.length >= 40 ? 'Hay más de 40: afina la búsqueda' : `${r.length} artículos`;
    box.innerHTML = r.map((a, i) => `<div class="ar-c">
      <div class="ar-h"><b>${escH(a.nombre)}</b><span>PVP <b>${eur(a.pvp)}</b>${a.coste ? ` · coste ${eur(a.coste)}` : ''}</span></div>
      <div class="muted">Ref. Folder <b>${escH(a.ref || '—')}</b>${a.ref_fab ? ` · Ref. fabricante <b>${escH(a.ref_fab)}</b>` : ''}${a.ean ? ' · EAN ' + escH(a.ean) : ''} · ${escH(a.ud)}${a.venta ? '' : ' · <span class="err">no se vende</span>'}</div>
      <div class="ar-st">${a.stock.map(s => `<span class="${s.hay - s.reservado > 0 ? 'si' : 'no'}">${escH(s.donde)}: <b>${+s.hay}</b>${s.reservado ? ` <small>(${+s.reservado} res.)</small>` : ''}</span>`).join('')}</div>
      ${a.proveedores.length ? `<div class="ar-pr">${a.proveedores.map(p => `<span>${escH(p.proveedor)} ${p.precio ? eur(p.precio) : ''}${p.ref ? ` <small>(${escH(p.ref)})</small>` : ''}</span>`).join('')}</div>` : '<div class="ar-pr muted">Sin proveedor en la ficha</div>'}
      <div class="ar-b"><button class="btn" data-i="${i}">＋ Añadir al pedido</button> <a class="lnk" target="_blank" rel="noopener" href="${d.odoo_url}/odoo/action-sale.product_template_action/${a.tmpl_id}">abrir en Odoo ↗</a></div>
    </div>`).join('') || '<p class="muted">Ningún artículo.</p>';
    box.querySelectorAll('[data-i]').forEach(b => b.onclick = () => { peAnade(r[+b.dataset.i]); b.textContent = `✔ En el pedido (${PE.lin.find(l => l.product_id === r[+b.dataset.i].id).cantidad})`; });
  } catch (e) { $('#ar-info').textContent = ''; box.innerHTML = `<p class="err">${escH(e.message)}</p>`; }
}, 400);

pePinta();

// si el panel se abrió directamente en #pedidos o #articulos antes de cargar este archivo
if (location.hash.startsWith('#pedidos')) peOpen(); else if (location.hash.startsWith('#articulos')) arOpen();

// lista de artículos que manda el cliente (correo con referencias Folder): se lee entera y entra al pedido; lo que no se encuentra queda «por validar»
async function peLista() {
  let box = $('#pe-lista');
  if (!box) { $('#pe-mas').insertAdjacentHTML('afterend', '<div id="pe-lista" style="background:#f3f0f7;border-radius:10px;padding:10px 12px;margin:8px 0"></div>'); box = $('#pe-lista'); }
  box.innerHTML = `<b>📋 Lista del cliente</b> <small class="muted">pega el texto del correo tal cual: se buscan las referencias y lo que no aparezca entra «por validar» con su descripción</small>
    <textarea id="pe-ltx" rows="8" style="width:100%;margin-top:6px" placeholder="-PAPEL FOTOCOPIADORA ECONOMY. REFERENCIA: 1610113. 2 UNIDADES&#10;-ROTULADOR PERMANENTE. REFERENCIA:1110505+300+02 1 UNIDAD…"></textarea>
    <div style="display:flex;gap:6px;margin-top:6px"><button class="ac-go" id="pe-lgo">Leer y meter en el pedido</button><button class="btn" id="pe-lx">Cerrar</button><span id="pe-lmsg" style="align-self:center;font-weight:600"></span></div>`;
  $('#pe-lx').onclick = () => box.remove();
  if (PE.sg && PE.sg.asunto) {   // si el pedido viene de un correo, se trae su texto
    try { const t = await api(`/api/cuadre/correo?asunto=${encodeURIComponent(PE.sg.asunto)}&de=${encodeURIComponent(PE.sg.de || '')}`);
      const m = (t.mensajes || t || []).slice ? (t.mensajes || t) : []; const ult = m[m.length - 1];
      if (ult && (ult.texto || '').length > 20) $('#pe-ltx').value = ult.texto; } catch (_) { }
  }
  $('#pe-ltx').focus();
  $('#pe-lgo').onclick = async () => {
    const msg = $('#pe-lmsg'), b = $('#pe-lgo'); b.disabled = true; msg.style.color = '#4c1d70'; msg.textContent = 'Leyendo la lista y buscando las referencias…';
    try {
      const r = await jpost('/api/pedidos/leer_lista', { texto: $('#pe-ltx').value, company: $('#pe-emp') ? $('#pe-emp').value : 'all' });
      let ok = 0, val = 0;
      r.items.forEach(x => {
        if (x.producto) { ok++; PE.lin.push({ product_id: x.producto.id, nombre: x.producto.nombre, ref: x.producto.ref, ref_fab: x.producto.ref_fab, pvp: x.producto.pvp, cantidad: +x.cantidad || 1, precio: null, stock: x.producto.stock }); }
        else { val++; PE.lin.push({ tipo: 'libre', validar: true, codigo: x.codigo, descripcion: x.descripcion, opciones: x.opciones, texto: `${x.descripcion}${x.codigo ? ' (ref. ' + x.codigo + ')' : ''}`, cantidad: +x.cantidad || 1, precio: null }); }
      });
      peGuarda(); pePinta();
      const sin = r.items.filter(x => x.producto && x.producto.stock < (+x.cantidad || 1)).map(x => `${x.producto.ref} (hay ${x.producto.stock}, pide ${x.cantidad})`);
      box.innerHTML = `<b>📋 Lista leída:</b> ✅ ${ok} encontrados por referencia${val ? ` · <span style="color:#a35a00">⚠️ ${val} por validar</span> (en naranja en las líneas: elige la opción o pulsa 🔎 buscar)` : ''}
        ${sin.length ? `<div style="margin-top:4px;color:#c92a2a"><b>Sin stock suficiente (${sin.length}):</b> ${escH(sin.join(' · '))}</div>` : ''} <a href="#" class="lnk" id="pe-lx2">cerrar</a>`;
      $('#pe-lx2').onclick = e => { e.preventDefault(); box.remove(); };
    } catch (e) { msg.style.color = '#c92a2a'; msg.textContent = e.message; b.disabled = false; }
  };
}
