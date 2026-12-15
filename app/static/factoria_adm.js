// Factoría Creativa · gestión del área de clientes de imprenta (solo administrador)
let FC = { cl: [], com: 0, arts: [] };
async function fcOpen() {
  const box = $('#fc-cl');
  box.innerHTML = '<p class="muted">Cargando clientes de INGRAF…</p>';
  try { FC.cl = await api('/api/fc/clientes'); } catch (e) { box.innerHTML = `<p class="muted">${escH(e.message)}</p>`; return; }
  fcPintaClientes();
  fcActividad();
}
function fcPintaClientes() {
  const q = ($('#fc-q').value || '').trim().toLowerCase();
  const ls = FC.cl.filter(c => !q || c.nombre.toLowerCase().includes(q));
  $('#fc-cl').innerHTML = ls.map(c => `<div class="fc-c ${c.com === FC.com ? 'on' : ''}" data-c="${c.com}">
    <b>${escH(c.nombre)}</b>${c.bloqueado ? ' <span class="t-bad">sin acceso</span>' : ''}<br>
    <small class="muted">${c.facturas} fact. · ${acNum(c.total)} €${c.ultima_entrada ? ' · entró ' + new Date(c.ultima_entrada * 1000).toLocaleDateString('es-ES') : ''}</small></div>`).join('') || '<p class="muted">Ninguno</p>';
  $('#fc-cl').querySelectorAll('[data-c]').forEach(d => d.onclick = () => fcCliente(+d.dataset.c));
}
async function fcCliente(com) {
  FC.com = com; fcPintaClientes();
  const c = FC.cl.find(x => x.com === com), box = $('#fc-ar');
  box.innerHTML = '<p class="muted">Cargando artículos…</p>';
  try { FC.arts = await api('/api/fc/articulos?com=' + com); } catch (e) { box.innerHTML = escH(e.message); return; }
  const conM = FC.arts.filter(a => a.muestra).length;
  box.innerHTML = `<div class="tb-barra" style="align-items:center;gap:8px;flex-wrap:wrap"><h3 style="margin:0">${escH(c.nombre)}</h3>
      <span class="muted">${FC.arts.length} artículos · ${conM} con muestra</span>
      <button class="btn" id="fc-ver">👁 Ver como este cliente</button>
      <label class="muted"><input type="checkbox" id="fc-bl" ${c.bloqueado ? 'checked' : ''}> Sin acceso</label></div>
    <p class="muted" style="margin:4px 0 10px">Escalados: <code>desde:precio</code> separados por <code>;</code> (ej. <code>1:0,50; 500:0,40; 1000:0,32</code>). Vacío = último precio facturado. La muestra (PDF, JPG o PNG) se reduce a baja resolución con marca de agua antes de subirla.</p>
    <table class="act fc-t"><thead><tr><th>Muestra</th><th class="l">Artículo (nombre que ve el cliente)</th><th>Último</th><th class="l">Escalados</th><th>Oculto</th></tr></thead><tbody>
    ${FC.arts.map(a => `<tr data-p="${a.id}" class="${a.oculto ? 'fc-oc' : ''}">
      <td class="fc-m">${a.muestra ? `<img src="/fc/api/muestra/${a.id}.jpg?v=${a.muestra}">` : ''}<label class="btn ghost">${a.muestra ? 'Cambiar' : '⬆ Subir'}<input type="file" accept="application/pdf,image/*" hidden data-f="${a.id}"></label>${a.muestra ? `<button class="btn ghost" data-qm="${a.id}" title="Quitar muestra">✕</button>` : ''}</td>
      <td class="l"><input class="fc-n" value="${escH(a.nombre)}" data-n="${a.id}"><div class="muted">${escH(a.ref)} ${escH(a.desc).slice(0, 160)}</div></td>
      <td><b>${acNum(a.ult_precio)} €</b><br><small class="muted">${acNum(a.ult_cant)} ${escH(a.ud)} · ${escH(a.ult_fecha)} · ${a.veces}×</small></td>
      <td class="l"><input class="fc-tr" placeholder="último precio" value="${a.escalado ? a.precios.map(([d, p]) => `${String(d).replace('.', ',')}:${String(p).replace('.', ',')}`).join('; ') : ''}" data-t="${a.id}"></td>
      <td><input type="checkbox" data-o="${a.id}" ${a.oculto ? 'checked' : ''}></td></tr>`).join('')}</tbody></table>`;
  const guarda = async (pid, v) => { try { await jpost('/api/fc/articulo', { com, product_id: pid, ...v }); } catch (e) { alertBox(e.message); } };
  box.querySelectorAll('[data-n]').forEach(i => i.onchange = () => guarda(+i.dataset.n, { nombre: i.value }));
  box.querySelectorAll('[data-o]').forEach(i => i.onchange = () => { guarda(+i.dataset.o, { oculto: i.checked }); i.closest('tr').classList.toggle('fc-oc', i.checked); });
  box.querySelectorAll('[data-t]').forEach(i => i.onchange = () => {
    const t = i.value.trim() ? i.value.split(/[;\n]+/).map(x => x.trim()).filter(Boolean).map(x => x.split(':').map(y => parseFloat(y.replace(',', '.')))) : [];
    if (t.some(x => x.length !== 2 || isNaN(x[0]) || isNaN(x[1]))) return alertBox('Formato: desde:precio; desde:precio (ej. 1:0,50; 500:0,40)');
    guarda(+i.dataset.t, { tramos: t });
  });
  box.querySelectorAll('[data-f]').forEach(i => i.onchange = async () => { if (!i.files[0]) return; const lb = i.closest('label'); lb.firstChild.textContent = '…';
    try { const jpg = await fcMuestra(i.files[0]); await jpost('/api/fc/muestra', { product_id: +i.dataset.f, jpg }); fcCliente(com); } catch (e) { alertBox('No se pudo: ' + e.message); lb.firstChild.textContent = '⬆ Subir'; } });
  box.querySelectorAll('[data-qm]').forEach(b => b.onclick = async () => { if (!confirm('¿Quitar la muestra de este artículo?')) return; await jpost('/api/fc/muestra', { product_id: +b.dataset.qm, jpg: '' }); fcCliente(com); });
  $('#fc-ver').onclick = async () => { const w = window.open('', '_blank'); await jpost('/api/fc/ver_como', { com }); w.location = '/fc'; };
  $('#fc-bl').onchange = async e => { await jpost('/api/fc/bloquear', { com, bloqueado: e.target.checked }); c.bloqueado = e.target.checked; fcPintaClientes(); };
}
// convierte el PDF / imagen en una muestra JPG pequeña con marca de agua (no sirve para imprimir)
async function fcMuestra(file) {
  let src;
  if (file.type === 'application/pdf' || /\.pdf$/i.test(file.name)) {
    if (!window.pdfjsLib) await new Promise((ok, ko) => { const s = document.createElement('script'); s.src = 'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.min.js'; s.onload = ok; s.onerror = () => ko(new Error('no se pudo cargar el lector de PDF')); document.head.appendChild(s); });
    pdfjsLib.GlobalWorkerOptions.workerSrc = 'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js';
    const pdf = await pdfjsLib.getDocument({ data: await file.arrayBuffer() }).promise, pg = await pdf.getPage(1);
    const v0 = pg.getViewport({ scale: 1 }), sc = 1400 / Math.max(v0.width, v0.height), vp = pg.getViewport({ scale: sc });
    src = document.createElement('canvas'); src.width = vp.width; src.height = vp.height;
    const cx = src.getContext('2d'); cx.fillStyle = '#fff'; cx.fillRect(0, 0, src.width, src.height);
    await pg.render({ canvasContext: cx, viewport: vp }).promise;
  } else {
    src = await new Promise((ok, ko) => { const im = new Image(); im.onload = () => ok(im); im.onerror = () => ko(new Error('imagen no válida')); im.src = URL.createObjectURL(file); });
  }
  const W = src.width, H = src.height, k = 700 / Math.max(W, H), c = document.createElement('canvas');
  c.width = Math.round(W * Math.min(1, k)); c.height = Math.round(H * Math.min(1, k));
  const x = c.getContext('2d'); x.fillStyle = '#fff'; x.fillRect(0, 0, c.width, c.height); x.drawImage(src, 0, 0, c.width, c.height);
  x.save(); x.translate(c.width / 2, c.height / 2); x.rotate(-Math.PI / 6); x.font = `bold ${Math.round(c.width / 18)}px Arial`; x.textAlign = 'center';
  x.fillStyle = 'rgba(228,0,124,0.16)';
  for (let yy = -c.height; yy < c.height; yy += Math.round(c.width / 7)) x.fillText('MUESTRA · FACTORÍA CREATIVA', 0, yy);
  x.restore();
  return c.toDataURL('image/jpeg', 0.55);
}
async function fcActividad() {
  try {
    const a = await api('/api/fc/actividad?dias=30');
    $('#fc-act').innerHTML = a.length ? '<b>Actividad (30 días)</b>' + a.slice(0, 40).map(r => `<div><small>${new Date(r.cuando * 1000).toLocaleString('es-ES')}</small> · ${r.tipo === 'pedido' ? '🛒' : '🔑'} ${escH(r.empresa)} · ${escH(r.persona)} ${escH(r.detalle)}</div>`).join('') : '<span class="muted">Todavía no ha entrado ningún cliente.</span>';
  } catch (e) {}
}

// ---------- Artículos imprenta: limpiar y unificar el catálogo (solo apunta; los cambios en Odoo los hace Claude cuando Juan lo diga) ----------
let IA = { rows: [], sel: new Set(), ord: 'imp', asc: false };
const IA_ACC = { '': '—', mantener: '✅ Mantener', unificar: '🔗 Unificar con…', eliminar: '🗑 Eliminar', revisar: '❓ Revisar' };
async function iaOpen(recargar) {
  $('#ia-t').innerHTML = '<p class="muted">Cargando artículos de imprenta de Odoo… (tarda unos segundos)</p>';
  try { IA.rows = await api('/api/fc/imprenta' + (recargar ? '?recargar=1' : '')); } catch (e) { $('#ia-t').innerHTML = escH(e.message); return; }
  $('#ia-dl').innerHTML = IA.rows.map(r => `<option value="${escH((r.ref ? '[' + r.ref + '] ' : '') + r.nombre)} #${r.id}">`).join('');
  iaPinta();
}
function iaNorm(s) { return (s || '').toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/[^a-z0-9 ]/g, ' ').split(/\s+/).filter(w => w.length > 2).slice(0, 2).join(' '); }
function iaPinta() {
  const q = ($('#ia-q').value || '').trim().toLowerCase(), g = $('#ia-g').value, a = $('#ia-a').value, sv = $('#ia-sv').checked;
  const par = {}; IA.rows.forEach(r => { const k = iaNorm(r.nombre); par[k] = (par[k] || 0) + 1; });
  let ls = IA.rows.filter(r => (!q || [r.ref, r.nombre, r.proveedores, r.clientes].join(' ').toLowerCase().includes(q)) && (!g || r.grupo === g)
    && (!a || (a === 'sin' ? !(r.marca && r.marca.accion) : r.marca && r.marca.accion === a)) && (!sv || !r.veces));
  const k = IA.ord; ls.sort((x, y) => { const vx = x[k] ?? '', vy = y[k] ?? ''; const c = typeof vx === 'number' && typeof vy === 'number' ? vx - vy : String(vx).localeCompare(String(vy)); return IA.asc ? c : -c; });
  const n = acc => IA.rows.filter(r => r.marca && r.marca.accion === acc).length;
  $('#ia-res').innerHTML = `${ls.length} de ${IA.rows.length} artículos · ✅ ${n('mantener')} · 🔗 ${n('unificar')} · 🗑 ${n('eliminar')} · ❓ ${n('revisar')} · sin marcar ${IA.rows.filter(r => !(r.marca && r.marca.accion)).length}`;
  const nom = id => { const r = IA.rows.find(x => x.id === id); return r ? (r.ref ? '[' + r.ref + '] ' : '') + r.nombre : '#' + id; };
  const th = (c, t) => `<th data-o="${c}" style="cursor:pointer">${t}${IA.ord === c ? (IA.asc ? ' ▲' : ' ▼') : ''}</th>`;
  $('#ia-t').innerHTML = `<table class="act ia-t"><thead><tr><th><input type="checkbox" id="ia-all"></th>${th('ref', 'Ref')}${th('nombre', 'Artículo')}<th>Proveedor / última compra</th>${th('coste', 'Coste')}${th('veces', 'Ventas')}${th('imp', 'Vendido €')}${th('ult_venta', 'Última venta')}<th>Clientes</th><th>Qué hacer</th><th>Precio prov. nuevo</th><th>Nota</th></tr></thead><tbody>
  ${ls.slice(0, 600).map(r => { const m = r.marca || {}, dup = par[iaNorm(r.nombre)] > 1;
    return `<tr data-id="${r.id}" class="ia-${m.accion || 'no'}"><td><input type="checkbox" data-s="${r.id}" ${IA.sel.has(r.id) ? 'checked' : ''}></td>
    <td><small>${escH(r.ref) || '<span class="muted">—</span>'}</small><br><small class="muted">${escH(r.grupo)}</small></td>
    <td class="l"><b>${escH(r.nombre)}</b>${dup ? ` <a href="#" class="ia-par" data-par="${escH(iaNorm(r.nombre))}" title="Ver los que se llaman parecido">parecidos ${par[iaNorm(r.nombre)]}</a>` : ''}<br><small class="muted">${escH(r.ud)}${r.activo ? '' : ' · ARCHIVADO'}${r.solo_ingraf ? ' · solo Ingraf' : ''}</small></td>
    <td class="l"><small>${escH(r.proveedores) || '<span class="muted">sin proveedor</span>'}${r.ult_compra ? '<br>🛒 ' + escH(r.ult_compra) : ''}</small></td>
    <td>${acNum(r.coste)}</td><td>${r.veces}<br><small class="muted">${acNum(r.uds)} ${escH(r.ud)}</small></td><td><b>${acNum(r.imp)}</b>${r.ult_precio !== '' ? `<br><small class="muted">últ. ${acNum(r.ult_precio)}</small>` : ''}</td>
    <td><small>${escH(r.ult_venta)}</small></td><td class="l"><small>${r.ncli ? r.ncli + ': ' + escH(r.clientes) : '<span class="muted">—</span>'}</small></td>
    <td class="l"><select data-a="${r.id}">${Object.entries(IA_ACC).map(([v, t]) => `<option value="${v}" ${(m.accion || '') === v ? 'selected' : ''}>${t}</option>`).join('')}</select>
      ${m.accion === 'unificar' ? `<input list="ia-dl" class="ia-dest" data-d="${r.id}" placeholder="buscar el artículo bueno…" value="${m.destino ? escH(nom(m.destino)) + ' #' + m.destino : ''}">` : ''}</td>
    <td><input class="ia-p" data-p="${r.id}" value="${m.precio_prov ?? ''}" placeholder="€"><input class="ia-pv" data-pv="${r.id}" value="${escH(m.proveedor || '')}" placeholder="proveedor"></td>
    <td><input class="ia-n" data-n="${r.id}" value="${escH(m.nota || '')}"></td></tr>`; }).join('')}</tbody></table>${ls.length > 600 ? '<p class="muted">Se muestran 600: filtra para ver el resto.</p>' : ''}`;
  const T = $('#ia-t'), guarda = async (id, v) => { const r = IA.rows.find(x => x.id === id); try { await jpost('/api/fc/imprenta/marcar', { product_id: id, ...v }); r.marca = Object.assign({}, r.marca || {}, v); } catch (e) { alertBox(e.message); } };
  T.querySelectorAll('[data-o]').forEach(h => h.onclick = () => { IA.asc = IA.ord === h.dataset.o ? !IA.asc : false; IA.ord = h.dataset.o; iaPinta(); });
  T.querySelectorAll('[data-a]').forEach(s => s.onchange = async () => { await guarda(+s.dataset.a, { accion: s.value }); iaPinta(); });
  T.querySelectorAll('[data-d]').forEach(i => i.onchange = () => { const m = i.value.match(/#(\d+)\s*$/); if (!m) return alertBox('Elige el artículo de la lista'); if (+m[1] === +i.dataset.d) return alertBox('No puede unificarse consigo mismo'); guarda(+i.dataset.d, { accion: 'unificar', destino: +m[1] }); });
  T.querySelectorAll('[data-p]').forEach(i => i.onchange = () => guarda(+i.dataset.p, { precio_prov: i.value.trim() ? parseFloat(i.value.replace(',', '.')) : null }));
  T.querySelectorAll('[data-pv]').forEach(i => i.onchange = () => guarda(+i.dataset.pv, { proveedor: i.value.trim() }));
  T.querySelectorAll('[data-n]').forEach(i => i.onchange = () => guarda(+i.dataset.n, { nota: i.value.trim() }));
  T.querySelectorAll('[data-s]').forEach(c => c.onchange = () => { c.checked ? IA.sel.add(+c.dataset.s) : IA.sel.delete(+c.dataset.s); $('#ia-nsel').textContent = IA.sel.size; });
  T.querySelectorAll('.ia-par').forEach(x => x.onclick = e => { e.preventDefault(); $('#ia-q').value = x.dataset.par; iaPinta(); });
  $('#ia-all').onchange = e => { ls.slice(0, 600).forEach(r => e.target.checked ? IA.sel.add(r.id) : IA.sel.delete(r.id)); iaPinta(); };
  $('#ia-nsel').textContent = IA.sel.size;
}
async function iaLote() {
  const acc = $('#ia-lote').value; if (!IA.sel.size || acc === 'x') return alertBox('Marca artículos con la casilla y elige qué hacer');
  await jpost('/api/fc/imprenta/marcar', { ids: [...IA.sel], accion: acc });
  IA.rows.forEach(r => { if (IA.sel.has(r.id)) r.marca = Object.assign({}, r.marca || {}, { accion: acc || null }); }); IA.sel.clear(); iaPinta();
}
