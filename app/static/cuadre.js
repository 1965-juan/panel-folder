// Cuadre imprenta: lo que los repasos (correos de FACSA y GestProv) encuentran sin facturar, para ir marcándolo
let CU = { filas: [], filtro: 'pendientes', q: '' };
const CU_MARCAS = [
  ['', '— sin revisar —'],
  ['facturar', '🧾 Hay que facturarlo'],
  ['facturado', '✅ Ya estaba facturado'],
  ['no_se_hizo', '🚫 No se llegó a hacer'],
  ['duda', '❓ Lo miro'],
  ['creado', '📦 Pedido creado · a Facturación'],
];

async function cuOpen() {
  const box = $('#cu');
  box.innerHTML = '<p class="muted">Cargando…</p>';
  try { CU.filas = (await api('/api/cuadre')).filas || []; } catch (e) { box.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  cuPinta();
}

function cuPinta() {
  const box = $('#cu');
  const cuenta = k => CU.filas.filter(r => (r.marca || '') === k).length;
  const q = CU.q.toLowerCase();
  const vis = CU.filas.filter(r => (CU.filtro === 'todas' || (CU.filtro === 'pendientes' ? !r.marca || r.marca === 'facturar' || r.marca === 'duda' : r.marca === CU.filtro))
    && (!q || [r.cliente, r.que, r.ord, r.origen, r.nota, r.odoo, r.asunto].join(' ').toLowerCase().includes(q)));
  box.innerHTML = `<div style="margin:4px 0 10px">
      <p class="muted" style="margin:0 0 8px">Pedidos que llegaron por correo (FACSA) o se encargaron al proveedor (GestProv) y que <b>no aparecen facturados en Odoo</b>.
      Revisa cada uno y márcalo: lo marcado se queda guardado.</p>
      <div class="marcas" style="gap:6px;flex-wrap:wrap">
        ${[['pendientes', `Por resolver (${CU.filas.filter(r => !r.marca || r.marca === 'facturar' || r.marca === 'duda').length})`], ['facturar', `🧾 Facturar (${cuenta('facturar')})`],
           ['facturado', `✅ Ya facturado (${cuenta('facturado')})`], ['creado', `📦 Creados (${cuenta('creado')})`], ['no_se_hizo', `🚫 No se hizo (${cuenta('no_se_hizo')})`], ['todas', `Todas (${CU.filas.length})`]]
          .map(([k, t]) => `<button class="btn cu-f" data-f="${k}" style="${CU.filtro === k ? 'background:#f08c00;color:#fff;border-color:#f08c00;box-shadow:0 0 0 3px #ffd8a8' : 'background:#fff;color:#4c1d70;border:1px solid #c9b8dc'}">${t}</button>`).join('')}
        <input id="cu-q" placeholder="buscar población, artículo, ORD…" value="${escH(CU.q)}" style="flex:1;min-width:200px">
      </div></div>
    <h3 style="margin:6px 0 8px">${{ pendientes: '⏳ Por resolver: lo que falta por hacer', facturar: '🧾 Marcados para facturar (aún sin factura en Odoo)', facturado: '✅ YA FACTURADOS: no hay que hacer nada', creado: '📦 Pedido creado: pendiente de facturar en Facturación', no_se_hizo: '🚫 No se llegó a hacer: no hay que hacer nada', todas: 'Todas' }[CU.filtro]} <small class="muted">(${vis.length})</small></h3>
    <div style="display:flex;flex-direction:column;gap:8px">
    ${vis.map(r => `<div class="cu-r" data-k="${escH(r.clave)}" style="background:#fff;border:1px solid #e4e1da;border-left:4px solid ${r.marca === 'facturar' ? '#e8590c' : r.marca === 'facturado' ? '#1e9e4a' : r.marca === 'no_se_hizo' ? '#999' : '#4c1d70'};border-radius:10px;padding:10px 12px;display:grid;grid-template-columns:minmax(0,1fr) 230px;gap:12px;align-items:start">
      <div style="min-width:0">
        <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:baseline">
          <b style="font-size:1.05em">${escH(r.cliente)}</b>
          <span class="muted">${escH(fdate(r.fecha))} · ${escH(r.origen)}</span>
          ${r.ord ? `<span class="mk mk-env">${escH(r.ord)}</span>` : ''}
          ${r.coste != null && r.coste !== '' ? `<span class="mk">coste proveedor ${eur(+r.coste)}</span>` : ''}
          ${cuEstado(r)}
        </div>
        <div style="margin-top:4px">${escH(r.que)}</div>
        ${r.odoo ? `<div style="margin-top:2px;font-size:.9em">🔗 Odoo: <b>${escH(r.odoo)}</b></div>` : ''}
        ${r.nota ? `<div class="muted" style="margin-top:2px;font-size:.88em">${escH(r.nota)}</div>` : ''}
        ${r.asunto ? `<div style="margin-top:4px;font-size:.88em"><a href="#" class="lnk cu-mail-b">✉️ Ver el correo</a> <span class="muted">· ${escH(r.asunto)}</span></div><div class="cu-mail"></div>` : ''}
        ${['creado', 'facturado', 'no_se_hizo'].includes(r.marca) ? '' : r.situacion === 'en_odoo_sin_facturar' && /S\d{4,}/.test(r.odoo || '')
          ? `<div style="margin-top:6px;font-size:.9em">Ya está en Odoo como <b>${escH(r.odoo.match(/S\d{4,}/)[0])}</b>: dale «Dar por servido» en su ficha de Ventas y factúralo desde <a href="#facturacion">Facturación</a>.</div>`
          : `<button class="ac-go cu-crear" style="margin-top:8px">➕ Crear el pedido para facturarlo</button><div class="cu-form"></div>`}
      </div>
      <div><select class="cu-m" style="width:100%">${CU_MARCAS.map(([k, t]) => `<option value="${k}" ${(r.marca || '') === k ? 'selected' : ''}>${t}</option>`).join('')}</select>
        <input class="cu-n" placeholder="nota (p.ej. S03110 o factura)" value="${escH(r.mi_nota)}" style="width:100%;box-sizing:border-box;margin-top:4px"></div>
    </div>`).join('') || '<p class="muted">Nada en este filtro</p>'}
    </div>`;
  box.querySelectorAll('.cu-f').forEach(b => b.onclick = () => { CU.filtro = b.dataset.f; cuPinta(); });
  const qi = $('#cu-q'); qi.oninput = () => { CU.q = qi.value; clearTimeout(qi._t); qi._t = setTimeout(() => { const p = qi.selectionStart; cuPinta(); const n = $('#cu-q'); n.focus(); n.setSelectionRange(p, p); }, 350); };
  box.querySelectorAll('.cu-r[data-k]').forEach(tr => {
    const r = CU.filas.find(x => x.clave === tr.dataset.k);
    const guarda = async () => {
      r.marca = tr.querySelector('.cu-m').value; r.mi_nota = tr.querySelector('.cu-n').value;
      try { await jpost('/api/cuadre/marca', { clave: r.clave, estado: r.marca, nota: r.mi_nota }); } catch (e) { alertBox(e.message); }
    };
    tr.querySelector('.cu-m').onchange = async () => { await guarda(); cuPinta(); };
    tr.querySelector('.cu-n').onchange = guarda;
    const bm = tr.querySelector('.cu-mail-b');
    if (bm) bm.onclick = e => { e.preventDefault(); cuCorreo(tr.querySelector('.cu-mail'), r, bm); };
    const bc = tr.querySelector('.cu-crear');
    if (bc) bc.onclick = () => cuForm(tr, r);
  });
}

// formulario para crear en INGRAF el pedido de un trabajo que no estaba en Odoo
function cuForm(tr, r) {
  const f = tr.querySelector('.cu-form');
  if (f.innerHTML) { f.innerHTML = ''; return; }
  const esFacsa = r.origen === 'Correo FACSA';
  f.innerHTML = `<div style="margin-top:8px;padding:10px;border:1px dashed #c9b8dc;border-radius:8px;background:#faf8fc">
    <label style="display:block">Factura a <input class="cf-cli" placeholder="busca el cliente" value="${esFacsa ? 'FACSA Sociedad de Fomento' : escH((r.cliente || '').split(/[(:]/)[0].trim())}" style="width:100%;box-sizing:border-box"></label>
    <div class="cf-cli-r"></div>
    <label style="display:block;margin-top:6px">Punto de entrega <small class="muted">(opcional: la población que lo pidió)</small> <input class="cf-ent" placeholder="p.ej. FACSA ONDA" value="${esFacsa ? escH('FACSA ' + (r.cliente || '').replace(/^FACSA\s*/i, '').split(/[(,]/)[0].trim()) : ''}" style="width:100%;box-sizing:border-box"></label>
    <div class="cf-ent-r"></div>
    <div style="display:flex;gap:8px;margin-top:6px;flex-wrap:wrap">
      <label>ORD <input class="cf-ord" value="${escH((r.ord || '').split(/[;\s(]/)[0])}" style="width:130px"></label>
      <label>Fecha del pedido <input type="date" class="cf-fec" value="${new Date().toISOString().slice(0, 10)}"></label> <small class="muted" style="align-self:center">(lo pidieron el ${escH(fdate(r.fecha))})</small>
      ${r.coste ? `<span class="muted" style="align-self:center">coste proveedor ${eur(+r.coste)}</span>` : ''}</div>
    <div class="cf-lin" style="margin-top:6px"></div>
    <a href="#" class="lnk cf-add">+ otra línea</a>
    <div style="margin-top:8px;display:flex;gap:6px;flex-wrap:wrap">
      <button class="ac-go cf-go" data-s="1">📦 Crear pedido servido (pasa a Facturación)</button>
      <button class="btn cf-go" data-s="0">Crear solo el pedido (lo reviso antes)</button></div>
    <div class="cf-msg" style="margin-top:6px;font-weight:600"></div>
    <small class="muted">Escribe en cada línea para buscar un artículo dado de alta (te sale el último precio a este cliente). Si no existe, la línea queda escrita a mano con el artículo genérico «TRABAJOS IMPRENTA». Lo escrito es lo que sale en la factura.</small></div>`;
  const sel = { cli: null, ent: null };
  const linea = (n = '', c = 1, p = '') => { const d = document.createElement('div'); d.style.cssText = 'margin-top:6px';
    d.innerHTML = `<div style="display:flex;gap:6px"><input class="l-n" placeholder="busca un artículo o escribe la línea a mano" value="${escH(n)}" style="flex:1;min-width:0" autocomplete="off"><input class="l-c" type="number" step="any" value="${c}" style="width:70px" title="cantidad"><input class="l-p" type="number" step="0.0001" value="${p}" placeholder="precio" style="width:85px" title="precio unidad sin IVA"><a href="#" class="l-x" title="quitar línea" style="align-self:center;text-decoration:none">🗑</a></div>
      <div class="l-tag" style="font-size:.8em;color:#777;margin-top:2px">línea a mano (artículo genérico TRABAJOS IMPRENTA)</div><div class="l-sug"></div>`;
    f.querySelector('.cf-lin').appendChild(d);
    const ni = d.querySelector('.l-n'), sug = d.querySelector('.l-sug'), tag = d.querySelector('.l-tag');
    d.querySelector('.l-x').onclick = e => { e.preventDefault(); d.remove(); };
    let t;
    ni.oninput = () => { delete d.dataset.pid; tag.textContent = 'línea a mano (artículo genérico TRABAJOS IMPRENTA)'; tag.style.color = '#777'; clearTimeout(t); t = setTimeout(async () => {
      const q = ni.value.trim(); if (q.length < 3) { sug.innerHTML = ''; return; }
      try { const L = await api(`/api/cuadre/articulos?q=${encodeURIComponent(q)}&partner_id=${sel.cli || 0}`);
        sug.innerHTML = L.length ? `<div style="border:1px solid #e4e1da;border-radius:8px;background:#fff;margin-top:2px;max-height:220px;overflow:auto">${L.map(x => `<a href="#" data-id="${x.id}" style="display:flex;justify-content:space-between;gap:8px;padding:4px 8px;text-decoration:none;color:inherit;border-bottom:1px solid #f0eef3">
            <span>${escH(x.nombre)}</span><span style="white-space:nowrap">${x.ultimo ? `<b style="color:#1e7a3c">${eur(x.ultimo.precio)}</b> <small class="muted">último a este cliente (${escH(x.ultimo.pedido)})</small>` : x.pvp ? `<small class="muted">PVP ${eur(x.pvp)}</small>` : ''}</span></a>`).join('')}
            <a href="#" class="l-man" style="display:block;padding:4px 8px;font-size:.85em">✍️ No es ninguno: dejar la línea escrita a mano</a></div>` : '';
        sug.querySelectorAll('[data-id]').forEach(a => a.onclick = ev => { ev.preventDefault(); const x = L.find(y => y.id === +a.dataset.id);
          d.dataset.pid = x.id; ni.value = x.nombre.replace(/^\[[^\]]*\]\s*/, ''); d.querySelector('.l-p').value = x.ultimo ? x.ultimo.precio : (x.pvp || '');
          tag.textContent = '✓ artículo de Odoo: ' + x.nombre; tag.style.color = '#1e7a3c'; sug.innerHTML = ''; });
        const man = sug.querySelector('.l-man'); if (man) man.onclick = ev => { ev.preventDefault(); sug.innerHTML = ''; };
      } catch (e) { sug.innerHTML = ''; } }, 350); };
  };
  linea(r.que || '');
  f.querySelector('.cf-add').onclick = e => { e.preventDefault(); linea(); };
  const buscador = (inp, out, k) => {
    const busca = async () => { const q = inp.value.trim(); if (q.length < 2) { out.innerHTML = ''; return; }
      try { const L = await api(`/api/cuadre/clientes?q=${encodeURIComponent(q)}`);
        out.innerHTML = L.map(x => `<a href="#" class="lnk" data-id="${x.id}" style="display:block;font-size:.9em">${escH(x.nombre)}${x.ciudad ? ' · ' + escH(x.ciudad) : ''}${x.empresa ? ` <small class="muted">(${escH(x.empresa)})</small>` : ''}</a>`).join('') || '<small class="muted">no lo encuentro</small>';
        out.querySelectorAll('[data-id]').forEach(a => a.onclick = ev => { ev.preventDefault(); sel[k] = +a.dataset.id; inp.value = a.textContent.replace(/\s*\(.*\)$/, ''); out.innerHTML = `<small style="color:#1e7a3c">✓ elegido</small>`; });
        if (L.length === 1 || (auto && L.length && k === 'cli')) out.querySelector('[data-id]').click();
        auto = false;
      } catch (e) { out.innerHTML = `<small class="err">${escH(e.message)}</small>`; } };
    let t, auto = true; inp.oninput = () => { sel[k] = null; auto = false; clearTimeout(t); t = setTimeout(busca, 350); }; if (inp.value.trim()) busca();
  };
  buscador(f.querySelector('.cf-cli'), f.querySelector('.cf-cli-r'), 'cli');
  buscador(f.querySelector('.cf-ent'), f.querySelector('.cf-ent-r'), 'ent');
  f.querySelectorAll('.cf-go').forEach(b => b.onclick = async () => {
    const msg = (t, ok) => { const m = f.querySelector('.cf-msg'); m.style.color = ok ? '#1e7a3c' : '#b00020'; m.textContent = t; };
    if (!sel.cli) return msg('⚠️ Elige el cliente: pulsa sobre su nombre en la lista de debajo de «Factura a»');
    const lineas = [...f.querySelectorAll('.cf-lin > div')].map(d => ({ product_id: +d.dataset.pid || 0, nombre: d.querySelector('.l-n').value, cant: d.querySelector('.l-c').value, precio: d.querySelector('.l-p').value }));
    if (lineas.some(l => l.nombre.trim() && !(+l.precio > 0))) return msg('⚠️ Pon el precio de cada línea antes de crear el pedido');
    if (!sel.ent && f.querySelector('.cf-ent').value.trim() && !confirm('No has elegido el punto de entrega de la lista. ¿Crear el pedido sin punto de entrega?')) return;
    b.disabled = true; b.textContent = 'Creando…';
    try {
      const x = await jpost('/api/cuadre/crear', { clave: r.clave, origen: r.origen, partner_id: sel.cli, shipping_id: sel.ent, ord: f.querySelector('.cf-ord').value, fecha: f.querySelector('.cf-fec').value, lineas, servir: b.dataset.s === '1', coste: r.coste || 0 });
      msg(`✅ Pedido ${x.pedido} creado${b.dataset.s === '1' ? ' y servido: ya lo tienes en Facturación' : ''}${x.aviso || ''}`, true);
      alertBox(`Pedido ${x.pedido} creado${b.dataset.s === '1' ? ' y servido: ya lo tienes en Facturación' : ''}${x.aviso || ''}`);
      setTimeout(cuOpen, 2500);
    } catch (e) { msg('⚠️ ' + e.message); b.disabled = false; b.textContent = b.dataset.s === '1' ? '📦 Crear pedido servido (pasa a Facturación)' : 'Crear solo el pedido (lo reviso antes)'; }
  });
}

// la conversación de correo de la ficha, desplegada ahí mismo
async function cuCorreo(box, r, b) {
  if (box.innerHTML) { box.innerHTML = ''; b.textContent = '✉️ Ver el correo'; return; }
  b.textContent = '✉️ Ocultar el correo';
  box.innerHTML = '<small class="muted">Cargando…</small>';
  try {
    const L = await api(`/api/cuadre/correo?asunto=${encodeURIComponent(r.asunto)}&de=${r.origen === 'Correo FACSA' ? 'facsa.com' : ''}`);
    box.innerHTML = L.map(m => `<div style="margin-top:6px;padding:8px 10px;border-radius:8px;background:${m.enviado ? '#f3f0f7' : '#eef5ff'};border:1px solid #e4e1da">
        <div style="font-size:.85em"><b>${m.enviado ? '📤 Enviado por nosotros' : '📥 ' + escH(m.de)}</b>${m.enviado && m.para ? ' a ' + escH(m.para) : ''} · ${escH(m.fecha)}</div>
        <div style="white-space:pre-wrap;font-size:.9em;margin-top:4px;max-height:320px;overflow:auto">${escH(m.texto || '(sin texto)')}</div>
        ${m.adjuntos.length ? `<div style="margin-top:4px;font-size:.85em">📎 ${m.adjuntos.map(a => a.url ? `<a href="${escH(a.url)}" target="_blank" rel="noopener">${escH(a.nombre)}</a>` : escH(a.nombre)).join(' · ')}</div>` : ''}
      </div>`).join('') || '<small class="muted">No encuentro ese correo en el histórico.</small>';
  } catch (e) { box.innerHTML = `<small class="err">${escH(e.message)}</small>`; }
}

function cuEstado(r) {
  const n = (r.mi_nota || '').match(/facturado en ([^·]+)/);
  if (r.marca === 'facturado') return `<span class="mk" style="background:#1e9e4a;color:#fff">✅ FACTURADO${n ? ' en ' + escH(n[1].trim()) : ''}</span>`;
  if (r.marca === 'no_se_hizo') return '<span class="mk" style="background:#888;color:#fff">🚫 No se hizo</span>';
  if (r.marca === 'creado') { const sp = (r.mi_nota || '').match(/S\d{5}/); return `<span class="mk" style="background:#e8590c;color:#fff">📦 Pedido ${sp ? sp[0] : ''} creado · falta facturarlo</span>`; }
  return r.situacion === 'en_odoo_sin_facturar' ? '<span class="mk mk-rec">En Odoo sin facturar</span>' : r.situacion === 'dudoso' ? '<span class="mk">Dudoso</span>' : '<span class="mk mk-rec">No está en Odoo</span>';
}
