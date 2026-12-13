/* ---------- Comprobar stock en tiendas ----------
   Panel AC: 🔍 en cada línea (no cambia el tamaño de la fila) + botón arriba «Comprobar stock (N)».
   Mi tienda: lista de lo que hay que contar, con el número real. */
const ACCOMP = new Map();   // clave de línea -> datos
const COMP_LOC_T = { 34: 'T1', 40: 'T2', 46: 'T3' };
function acCompMarca(r, g, l, k) {
  const art = r.querySelector('.art'); if (!art) return;
  const conStock = Object.entries(l.stock_by_loc || {}).some(([loc, q]) => COMP_LOC_T[loc] && q > 0);
  const pend = (window.COMP_PEND || {})[l.product_id];
  const b = document.createElement('span');
  b.className = 'ac-comp'; b.style.cssText = 'cursor:pointer;margin-right:4px;font-size:.85em;opacity:' + (ACCOMP.has(k) ? '1' : (conStock ? '.35' : '.12'));
  b.textContent = pend ? '⏳' : '🔍';
  b.title = pend ? `Pendiente de que cuenten en ${pend.join(', ')}` : (conStock ? (ACCOMP.has(k) ? 'Marcado para comprobar stock en tiendas' : 'Marcar para que las tiendas comprueben el stock real') : 'Ninguna tienda tiene stock de esto');
  if (ACCOMP.has(k)) b.style.outline = '2px solid #f39200', b.style.borderRadius = '4px';
  b.onclick = e => { e.stopPropagation(); if (!conStock || pend) return;
    if (ACCOMP.has(k)) ACCOMP.delete(k); else ACCOMP.set(k, { product_id: l.product_id, nombre: l.product_name, codigo: l.product_code || l.product_barcode || '', origen: g.ref, clave: k, stock: l.stock_by_loc });
    b.style.opacity = ACCOMP.has(k) ? '1' : '.35'; b.style.outline = ACCOMP.has(k) ? '2px solid #f39200' : ''; acCompBoton(); };
  art.prepend(b);
}
function acCompBoton() { const bt = document.getElementById('ac-comp'); if (!bt) return; bt.disabled = !ACCOMP.size; bt.textContent = ACCOMP.size ? `🔍 Comprobar stock (${ACCOMP.size})` : '🔍 (0)'; }
async function acCompPend() {
  try { const d = await api('/api/comprobar/lista'); const m = {};
    d.items.filter(x => x.estado === 'pendiente').forEach(x => (m[x.product_id] = m[x.product_id] || []).push(d.nombres[x.tienda] || x.tienda)); window.COMP_PEND = m; } catch (e) {}
}
document.addEventListener('DOMContentLoaded', () => {
  const bt = document.getElementById('ac-comp'); if (!bt) return;
  bt.onclick = async () => {
    if (!ACCOMP.size) return;
    if (!confirm(`¿Pedir a las tiendas que cuenten el stock real de ${ACCOMP.size} artículo(s)? Les llega a su panel y por Telegram.`)) return;
    bt.disabled = true;
    try { const r = await jpost('/api/comprobar/pedir', { lineas: [...ACCOMP.values()] });
      alertBox(r.pedidas ? `✅ Pedido a ${r.tiendas.map(t => t === 'T3' ? 'Tienda Logipaper' : t.replace('T', 'Tienda ')).join(', ')}: ${r.pedidas} comprobación(es).` : 'Ya estaba pedido y sin contestar.');
      ACCOMP.clear(); await acCompPend(); if (typeof acRender === 'function') acRender(); }
    catch (e) { alertBox(e.message); }
    acCompBoton();
  };
  acCompPend();
});

// Mi tienda: lo que hay que contar
async function compOpen() {
  const B = document.getElementById('ti-comp'); if (!B) return;
  let d; try { d = await api('/api/comprobar/lista'); } catch (e) { B.hidden = true; return; }
  const P = d.items.filter(x => x.estado === 'pendiente'), H = d.items.filter(x => x.estado === 'hecho').slice(0, 6);
  if (!P.length && !H.length) { B.hidden = true; return; }
  B.hidden = false;
  B.innerHTML = `<h3 style="margin:0 0 6px">🔍 Comprobar stock ${P.length ? `<span class="bdg b-warn">${P.length} por contar</span>` : ''}</h3>
    ${P.length ? `<p class="muted" style="margin:0 0 8px">Contad cuántas tenéis <b>de verdad</b> en la tienda y ponedlo. Si no hay ninguna, poned 0.</p>
    <table class="co-t ti-t"><tbody>${P.map(x => `<tr><td><b>${escH(x.nombre)}</b>${x.codigo ? `<br><small class="muted">${escH(x.codigo)}</small>` : ''}</td>
      <td><small class="muted">el sistema dice</small> <b>${+x.stock_sis}</b></td>
      <td style="white-space:nowrap"><input type="number" min="0" step="1" inputmode="numeric" data-r="${x.id}" placeholder="hay…" style="width:80px"> <button class="ac-go" data-ok="${x.id}">OK</button></td></tr>`).join('')}</tbody></table>` : ''}
    ${H.length ? `<details style="margin-top:6px"><summary class="muted">Contadas hace poco</summary>${H.map(x => `<div><small>${escH(x.nombre)}: <b>${+x.real}</b> · ${escH(x.nota || '')}</small></div>`).join('')}</details>` : ''}`;
  B.querySelectorAll('[data-ok]').forEach(b => b.onclick = async () => {
    const inp = B.querySelector(`[data-r="${b.dataset.ok}"]`); if (inp.value === '') return alertBox('Pon cuántas hay (0 si no hay ninguna)');
    b.disabled = true;
    try { const r = await jpost('/api/comprobar/responder', { id: +b.dataset.ok, real: inp.value }); alertBox('✅ Gracias: ' + r.nota); compOpen(); }
    catch (e) { alertBox(e.message); b.disabled = false; }
  });
}
