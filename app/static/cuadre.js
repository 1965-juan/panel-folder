// Cuadre imprenta: lo que los repasos (correos de FACSA y GestProv) encuentran sin facturar, para ir marcándolo
let CU = { filas: [], filtro: 'pendientes', q: '' };
const CU_MARCAS = [
  ['', '— sin revisar —'],
  ['facturar', '🧾 Hay que facturarlo'],
  ['facturado', '✅ Ya estaba facturado'],
  ['no_se_hizo', '🚫 No se llegó a hacer'],
  ['duda', '❓ Lo miro'],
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
           ['facturado', `✅ Ya facturado (${cuenta('facturado')})`], ['no_se_hizo', `🚫 No se hizo (${cuenta('no_se_hizo')})`], ['todas', `Todas (${CU.filas.length})`]]
          .map(([k, t]) => `<button class="btn cu-f" data-f="${k}" style="${CU.filtro === k ? 'background:#4c1d70;color:#fff' : ''}">${t}</button>`).join('')}
        <input id="cu-q" placeholder="buscar población, artículo, ORD…" value="${escH(CU.q)}" style="flex:1;min-width:200px">
      </div></div>
    <div style="display:flex;flex-direction:column;gap:8px">
    ${vis.map(r => `<div class="cu-r" data-k="${escH(r.clave)}" style="background:#fff;border:1px solid #e4e1da;border-left:4px solid ${r.marca === 'facturar' ? '#e8590c' : r.marca === 'facturado' ? '#1e9e4a' : r.marca === 'no_se_hizo' ? '#999' : '#4c1d70'};border-radius:10px;padding:10px 12px;display:grid;grid-template-columns:minmax(0,1fr) 230px;gap:12px;align-items:start">
      <div style="min-width:0">
        <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:baseline">
          <b style="font-size:1.05em">${escH(r.cliente)}</b>
          <span class="muted">${escH(fdate(r.fecha))} · ${escH(r.origen)}</span>
          ${r.ord ? `<span class="mk mk-env">${escH(r.ord)}</span>` : ''}
          ${r.coste != null && r.coste !== '' ? `<span class="mk">coste proveedor ${eur(+r.coste)}</span>` : ''}
          ${r.situacion === 'en_odoo_sin_facturar' ? '<span class="mk mk-rec">En Odoo sin facturar</span>' : r.situacion === 'dudoso' ? '<span class="mk">Dudoso</span>' : '<span class="mk mk-rec">No está en Odoo</span>'}
        </div>
        <div style="margin-top:4px">${escH(r.que)}</div>
        ${r.odoo ? `<div style="margin-top:2px;font-size:.9em">🔗 Odoo: <b>${escH(r.odoo)}</b></div>` : ''}
        ${r.nota ? `<div class="muted" style="margin-top:2px;font-size:.88em">${escH(r.nota)}</div>` : ''}
        ${r.asunto ? `<div class="muted" style="margin-top:2px;font-size:.85em">✉️ ${escH(r.asunto)}</div>` : ''}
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
  });
}
