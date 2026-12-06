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
    <table class="tbl" style="width:100%;font-size:.9em"><thead><tr><th>Fecha</th><th>Origen</th><th>Cliente / población</th><th>Qué</th><th>ORD</th><th>Coste prov.</th><th>Situación</th><th>Marca</th></tr></thead><tbody>
    ${vis.map(r => `<tr data-k="${escH(r.clave)}">
      <td style="white-space:nowrap">${escH(fdate(r.fecha))}</td>
      <td>${escH(r.origen)}</td>
      <td><b>${escH(r.cliente)}</b></td>
      <td>${escH(r.que)}${r.nota ? `<br><small class="muted">${escH(r.nota)}</small>` : ''}${r.asunto ? `<br><small class="muted">✉️ ${escH(r.asunto)}</small>` : ''}</td>
      <td>${escH(r.ord)}</td>
      <td style="text-align:right;white-space:nowrap">${r.coste != null && r.coste !== '' ? eur(+r.coste) : ''}</td>
      <td>${r.situacion === 'en_odoo_sin_facturar' ? `<span class="mk mk-rec">En Odoo sin facturar</span>` : r.situacion === 'dudoso' ? '<span class="mk">Dudoso</span>' : '<span class="mk mk-rec">No está en Odoo</span>'}
        ${r.odoo ? `<br><small>${escH(r.odoo)}</small>` : ''}</td>
      <td><select class="cu-m">${CU_MARCAS.map(([k, t]) => `<option value="${k}" ${(r.marca || '') === k ? 'selected' : ''}>${t}</option>`).join('')}</select>
        <input class="cu-n" placeholder="nota" value="${escH(r.mi_nota)}" style="width:100%;box-sizing:border-box;margin-top:3px"></td></tr>`).join('')
      || '<tr><td colspan="8" class="muted">Nada en este filtro</td></tr>'}
    </tbody></table>`;
  box.querySelectorAll('.cu-f').forEach(b => b.onclick = () => { CU.filtro = b.dataset.f; cuPinta(); });
  const qi = $('#cu-q'); qi.oninput = () => { CU.q = qi.value; clearTimeout(qi._t); qi._t = setTimeout(() => { const p = qi.selectionStart; cuPinta(); const n = $('#cu-q'); n.focus(); n.setSelectionRange(p, p); }, 350); };
  box.querySelectorAll('tr[data-k]').forEach(tr => {
    const r = CU.filas.find(x => x.clave === tr.dataset.k);
    const guarda = async () => {
      r.marca = tr.querySelector('.cu-m').value; r.mi_nota = tr.querySelector('.cu-n').value;
      try { await jpost('/api/cuadre/marca', { clave: r.clave, estado: r.marca, nota: r.mi_nota }); } catch (e) { alertBox(e.message); }
    };
    tr.querySelector('.cu-m').onchange = async () => { await guarda(); cuPinta(); };
    tr.querySelector('.cu-n').onchange = guarda;
  });
}
