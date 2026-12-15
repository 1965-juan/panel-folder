/* ---------- Revisión de stock en las tiendas ----------
   Panel AC: 🔍 en cada línea (no cambia el tamaño de la fila) + botón arriba «Revisar stock (N)» -> lo cuentan las 3 tiendas.
   Almacén cuadra y valida en el recuadro «Revisión de stock» del Panel AC. Registro de lo revisado.
   Mi tienda: lo que hay que contar. */
const ACCOMP = new Map();   // clave de línea -> datos
let COMP = { abiertas: [], revisados: {}, nombres: {} };
const compNom = n => String(n || '').replace(/^\[[^\]]*\]\s*/, '');
const compFecha = s => new Date(s * 1000).toLocaleDateString('es-ES', { day: '2-digit', month: '2-digit' });

function acCompMarca(r, g, l, k) {
  const art = r.querySelector('.art'); if (!art) return;
  const abierta = (COMP.abiertas || []).find(x => x.product_id === l.product_id), rev = (COMP.revisados || {})[l.product_id];
  const b = document.createElement('span');
  b.className = 'ac-comp'; b.style.cssText = 'cursor:pointer;margin-right:4px;font-size:.85em;opacity:' + (ACCOMP.has(k) || abierta ? '1' : '.4');
  b.textContent = abierta ? '⏳' : '🔍';
  b.title = abierta ? (abierta.estado === 'por_validar' ? 'Contado en las tiendas: falta que almacén lo valide' : 'Las tiendas lo están contando')
    : (ACCOMP.has(k) ? 'Marcado para revisar stock en las tiendas' : 'Marcar para que las 3 tiendas cuenten el stock real');
  if (ACCOMP.has(k)) { b.style.outline = '2px solid #f39200'; b.style.borderRadius = '4px'; }
  b.onclick = e => { e.stopPropagation(); if (abierta) return;
    if (ACCOMP.has(k)) ACCOMP.delete(k); else ACCOMP.set(k, { product_id: l.product_id, nombre: l.product_name, codigo: l.product_code || l.product_barcode || '', origen: g.ref, stock: l.stock_by_loc });
    b.style.opacity = ACCOMP.has(k) ? '1' : '.4'; b.style.outline = ACCOMP.has(k) ? '2px solid #f39200' : ''; acCompBoton(); };
  art.prepend(b);
  if (rev && !abierta) { b.textContent = '✔ ' + compFecha(rev) + ' '; b.style.opacity = '1'; b.style.color = '#2b8a3e';
    b.title = 'Stock revisado el ' + compFecha(rev) + ' (contado en las tiendas y validado por almacén). Pulsa para volver a revisarlo'; }
}
function acCompBoton() { const bt = document.getElementById('ac-comp'); if (!bt) return; bt.disabled = !ACCOMP.size; bt.textContent = ACCOMP.size ? `🔍 Revisar stock (${ACCOMP.size})` : '🔍 (0)'; }

async function acCompCarga() {
  try { COMP = await api('/api/comprobar/lista'); } catch (e) { return; }
  acCompCaja();
}
// recuadro en el Panel AC: revisiones abiertas (almacén cuadra y valida) + enlace al registro
function acCompCaja() {
  // ya no va en el Panel AC (molestaba para preparar pedidos): va arriba en «Traspasos tiendas»
  const cont = document.getElementById('v-tr'); if (!cont) return;
  let B = document.getElementById('ac-rev'); if (!B) { B = document.createElement('div'); B.id = 'ac-rev'; cont.insertBefore(B, cont.firstChild); }
  const A = COMP.abiertas || [], T = ['T1', 'T2', 'T3'], N = COMP.nombres || {};
  if (!A.length) { B.innerHTML = `<div style="margin:0 0 8px;font-size:.85em"><button class="lnk" id="ac-reg">📋 Registro de stock revisado</button></div>`; }
  else B.innerHTML = `<details open style="margin:0 0 10px;padding:8px 12px;border-radius:10px;background:#fff8ec;border-left:4px solid #f39200">
    <summary style="cursor:pointer;font-weight:700">🔍 Revisión de stock: ${A.filter(x => x.estado === 'por_validar').length} para validar · ${A.filter(x => x.estado === 'contando').length} contando
      <button class="lnk" id="ac-reg" style="margin-left:10px;font-weight:400">📋 Registro</button></summary>
    <table class="co-t" style="margin-top:6px;font-size:.9em"><thead><tr><th>Artículo</th>${T.map(t => `<th class="num">${escH(N[t] || t)}<br><small class="muted">sistema → contado</small></th>`).join('')}<th></th></tr></thead><tbody>
    ${A.map(x => `<tr data-rv="${x.id}"><td><b>${escH(compNom(x.nombre))}</b><br><small class="muted">${escH(x.codigo || '')}${x.origen ? ' · ' + escH(x.origen) : ''} · ${compFecha(x.cuando)}</small></td>
      ${T.map(t => { const c = x.tiendas[t] || {}; const dif = c.real != null && Math.abs(c.real - c.stock_sis) > 1e-6;
        return `<td class="num" style="white-space:nowrap">${+c.stock_sis || 0} → ${COMP.puede_validar ? `<input data-t="${t}" value="${c.real ?? ''}" placeholder="—" style="width:52px;${dif ? 'border-color:#e8590c;background:#fff4e6' : ''}">` : (c.real ?? '<span class="muted">sin contar</span>')}</td>`; }).join('')}
      <td style="white-space:nowrap">${COMP.puede_validar ? `<button class="ac-go" data-val="${x.id}" ${x.estado === 'contando' ? 'title="Aún falta alguna tienda por contar: solo se corrigen las que tengan número"' : ''}>✓ Validar</button>` : ''}
        <button class="lnk del" data-anr="${x.id}" title="Quitar esta revisión">✕</button></td></tr>`).join('')}</tbody></table>
    ${COMP.puede_validar ? '<small class="muted">Puedes corregir el número antes de validar. Al validar se pone ese stock en cada tienda en Odoo. Lo que esté vacío no se toca.</small>' : '<small class="muted">Lo valida almacén.</small>'}</details>`;
  B.querySelector('#ac-reg').onclick = e => { e.preventDefault(); e.stopPropagation(); compRegistro(); };
  B.querySelectorAll('[data-val]').forEach(b => b.onclick = async () => {
    const tr = b.closest('tr'), aj = {}; tr.querySelectorAll('input[data-t]').forEach(i => { if (i.value !== '') aj[i.dataset.t] = i.value; });
    if (!Object.keys(aj).length) return alertBox('Ninguna tienda ha contado todavía');
    if (!confirm('¿Validar y poner ese stock en las tiendas?')) return;
    b.disabled = true;
    try { const r = await jpost('/api/comprobar/validar', { id: +b.dataset.val, ajustes: aj }); alertBox('✅ ' + r.nota); await acCompCarga(); if (typeof acRender === 'function') acRender(); if (typeof acLoad === 'function') setTimeout(acLoad, 800); }
    catch (e) { alertBox(e.message); b.disabled = false; }
  });
  B.querySelectorAll('[data-anr]').forEach(b => b.onclick = async () => { if (!confirm('¿Quitar esta revisión? Las tiendas dejarán de verla.')) return;
    try { await jpost('/api/comprobar/anular', { id: +b.dataset.anr }); acCompCarga(); } catch (e) { alertBox(e.message); } });
}
async function compRegistro(q) {
  let d; try { d = await api('/api/comprobar/registro?dias=365&q=' + encodeURIComponent(q || '')); } catch (e) { return alertBox(e.message); }
  const T = ['T1', 'T2', 'T3'], N = d.nombres || {};
  let M = document.getElementById('comp-reg'); if (!M) { M = document.createElement('div'); M.id = 'comp-reg'; M.className = 'drawer'; document.body.appendChild(M); }
  M.hidden = false;
  M.innerHTML = `<div class="drawer-in" style="max-width:900px"><button class="x" id="cr-x">×</button><h3>📋 Registro de stock revisado</h3>
    <div style="display:flex;gap:8px;margin-bottom:8px"><input id="cr-q" placeholder="Buscar artículo o código…" value="${escH(q || '')}" style="flex:1"><label class="muted"><input type="checkbox" id="cr-c"> solo los que se corrigieron</label></div>
    <table class="co-t" style="font-size:.88em"><thead><tr><th>Fecha</th><th>Artículo</th>${T.map(t => `<th class="num">${escH(N[t] || t)}<br><small class="muted">sistema → real</small></th>`).join('')}<th>Validó</th></tr></thead><tbody>
    ${d.items.map(x => `<tr class="cr-f" data-c="${(x.nota || '').startsWith('Corregido') ? 1 : 0}"><td>${compFecha(x.validado)}</td><td><b>${escH(compNom(x.nombre))}</b><br><small class="muted">${escH(x.codigo || '')}</small></td>
      ${T.map(t => { const c = x.tiendas[t] || {}; const a = c.antes ?? c.stock_sis; const dif = c.real != null && Math.abs(c.real - a) > 1e-6;
        return `<td class="num" style="${dif ? 'color:#c92a2a;font-weight:600' : ''}">${c.real == null ? '<span class="muted">—</span>' : `${+a || 0} → ${+c.real}`}</td>`; }).join('')}
      <td><small>${escH(x.validado_por || '')}</small></td></tr>`).join('') || '<tr><td colspan="6" class="muted">Nada revisado todavía</td></tr>'}</tbody></table></div>`;
  M.querySelector('#cr-x').onclick = () => M.hidden = true;
  let t; M.querySelector('#cr-q').oninput = e => { clearTimeout(t); t = setTimeout(() => compRegistro(e.target.value), 400); };
  M.querySelector('#cr-c').onchange = e => M.querySelectorAll('.cr-f').forEach(r => r.hidden = e.target.checked && r.dataset.c !== '1');
}
document.addEventListener('DOMContentLoaded', () => {
  const bt = document.getElementById('ac-comp'); if (!bt) return;
  bt.onclick = async () => {
    if (!ACCOMP.size) return;
    if (!confirm(`¿Pedir a las 3 tiendas que cuenten el stock real de ${ACCOMP.size} artículo(s)? Les llega a su panel y por Telegram.`)) return;
    bt.disabled = true;
    try { const r = await jpost('/api/comprobar/pedir', { lineas: [...ACCOMP.values()] });
      alertBox(`✅ Pedido a las 3 tiendas: ${r.pedidas} artículo(s).` + (r.ya_estaban ? ` ${r.ya_estaban} ya estaban en revisión.` : ''));
      ACCOMP.clear(); await acCompCarga(); if (typeof acRender === 'function') acRender(); }
    catch (e) { alertBox(e.message); }
    acCompBoton();
  };
  acCompCarga();
});

// Mi tienda: lo que hay que contar
async function compOpen() {
  const B = document.getElementById('ti-comp'); if (!B) return;
  let d; try { d = await api('/api/comprobar/lista'); } catch (e) { B.hidden = true; return; }
  const L = d.contar || [], P = L.filter(x => x.real == null), H = L.filter(x => x.real != null);
  if (!L.length) { B.hidden = true; return; }
  B.hidden = false;
  B.innerHTML = `<h3 style="margin:0 0 6px">🔍 Revisión de stock ${P.length ? `<span class="bdg b-warn">${P.length} por contar</span>` : ''}</h3>
    ${P.length ? `<p class="muted" style="margin:0 0 8px">Contad cuántas tenéis <b>de verdad</b> en la tienda y ponedlo. Si no hay ninguna, poned 0. Almacén lo revisa y corrige el stock.</p>
    <table class="co-t ti-t"><tbody>${P.map(x => `<tr><td><b>${escH(compNom(x.nombre))}</b>${x.codigo ? `<br><small class="muted">${escH(x.codigo)}</small>` : ''}</td>
      <td style="white-space:nowrap"><input type="number" min="0" step="1" inputmode="numeric" data-r="${x.id}" placeholder="hay…" style="width:80px"> <button class="ac-go" data-ok="${x.id}">OK</button></td></tr>`).join('')}</tbody></table>` : ''}
    ${H.length ? `<details style="margin-top:6px"><summary class="muted">Ya contadas</summary>${H.map(x => `<div><small>${escH(x.nombre)}: <b>${+x.real}</b></small></div>`).join('')}</details>` : ''}`;
  B.querySelectorAll('[data-ok]').forEach(b => b.onclick = async () => {
    const inp = B.querySelector(`[data-r="${b.dataset.ok}"]`); if (inp.value === '') return alertBox('Pon cuántas hay (0 si no hay ninguna)');
    b.disabled = true;
    try { await jpost('/api/comprobar/contar', { id: +b.dataset.ok, real: inp.value }); compOpen(); }
    catch (e) { alertBox(e.message); b.disabled = false; }
  });
}
