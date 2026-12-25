/* ---------- Cajas de tiendas: retiradas de efectivo del administrador ---------- */
let CJ = null;
async function cjOpen() {
  const B = $('#cj'); if (!CJ) B.innerHTML = '<p class="muted">Mirando las cajas…</p>';
  try { CJ = await api('/api/caja'); } catch (e) { B.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  const hora = s => s ? new Date(s.replace(' ', 'T') + 'Z').toLocaleString('es-ES', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '';
  const tarjeta = c => `<div class="card" style="padding:14px;min-width:250px;flex:1;border-top:5px solid ${c.abierta ? '#1f7a4d' : '#9C8FB8'}">
      <div style="display:flex;justify-content:space-between;align-items:center"><b style="font-size:17px">${escH(c.nombre)}</b>
        <span class="bdg ${c.abierta ? 'b-ok' : ''}">${c.abierta ? '🟢 caja abierta' : '🔒 cerrada ' + hora(c.desde)}</span></div>
      <div style="font-size:26px;font-weight:bold;margin:8px 0 2px">${eur(c.queda)}</div>
      <small class="muted">${c.abierta ? `Efectivo que debería haber ahora${c.inicio != null ? ` <br>(abrió hoy con ${eur(c.inicio)} = cierre de anoche; ${c.efectivo - c.inicio >= 0 ? '+' : '−'} ${eur(Math.abs(c.efectivo - c.inicio))} de cobros en efectivo y retiradas de hoy)` : ''}` : 'Efectivo que dejó al cerrar'}${c.pendiente ? ` · ${eur(c.efectivo)} ${c.pendiente < 0 ? '−' : '+'} ${eur(Math.abs(c.pendiente))} pendiente de apuntar` : ''}</small>
      ${CJ.admin ? `<div style="display:flex;gap:6px;margin-top:10px"><input class="cj-imp" data-t="${c.tienda}" inputmode="decimal" placeholder="Importe €" style="width:110px">
        <button class="ac-go cj-out" data-t="${c.tienda}">💶 Me lo llevo</button><button class="lnk cj-in" data-t="${c.tienda}" title="Dejar cambio en la caja">+ ingreso</button></div>` : ''}
      ${c.salidas.length ? `<details style="margin-top:8px"><summary class="muted">Últimas retiradas</summary>${c.salidas.map(s => `<div><small>${fdate(s.fecha)} · <b>${eur(-s.importe)}</b> · ${escH(s.quien)}</small></div>`).join('')}</details>` : ''}</div>`;
  const est = m => m.estado === 'pendiente' ? `<span class="bdg b-warn" title="${escH(m.error || '')}">⏳ se apunta al abrir la caja${m.error ? ' ⚠️' : ''}</span>` : m.estado === 'apuntado' ? `<span class="bdg b-ok">✓ apuntado en ${escH(m.sesion)}</span>` : '<span class="bdg">quitado</span>';
  B.innerHTML = `<p class="muted">Apunta aquí el efectivo que te llevas de cada tienda. Si la caja está abierta se apunta al momento; si está cerrada, se apunta solo cuando la abran. <b>Las tiendas no tienen que hacer nada</b>: su cierre ya sale con lo que queda.</p>
    <div style="display:flex;gap:12px;flex-wrap:wrap">${CJ.cajas.filter(c => c.tienda !== 'AC' || c.efectivo).map(tarjeta).join('')}</div>
    ${CJ.movs.length ? `<h3 style="margin-top:18px">Movimientos desde el panel</h3><table class="co-t"><tbody>${CJ.movs.map(m => `<tr><td>${new Date(m.cuando * 1000).toLocaleString('es-ES', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })}</td>
      <td>${escH((CJ.cajas.find(c => c.tienda === m.tienda) || {}).nombre || m.tienda)}</td><td class="num"><b>${m.tipo === 'out' ? '−' : '+'}${eur(m.importe)}</b></td><td>${escH(m.motivo)}</td><td>${est(m)}</td>
      <td>${m.estado === 'pendiente' && CJ.admin ? `<button class="lnk del" data-an="${m.id}">quitar</button>` : ''}</td></tr>`).join('')}</tbody></table>` : ''}`;
  const mover = async (t, tipo) => {
    const inp = B.querySelector(`.cj-imp[data-t="${t}"]`), imp = parseFloat((inp.value || '').replace(',', '.'));
    if (!(imp > 0)) return alertBox('Pon el importe');
    const c = CJ.cajas.find(x => x.tienda === t);
    if (!confirm(`${tipo === 'out' ? 'Retirar' : 'Ingresar'} ${eur(imp)} ${tipo === 'out' ? 'de' : 'en'} la caja de ${c.nombre}?`)) return;
    try { const r = await jpost('/api/caja/mover', { tienda: t, importe: imp, tipo });
      alertBox(r.estado === 'apuntado' ? `✅ Apuntado en la caja abierta (${r.sesion})` : '✅ Guardado. La caja está cerrada: se apunta solo en cuanto la abran.'); cjOpen(); }
    catch (e) { alertBox(e.message); }
  };
  B.querySelectorAll('.cj-out').forEach(b => b.onclick = () => mover(b.dataset.t, 'out'));
  B.querySelectorAll('.cj-in').forEach(b => b.onclick = () => mover(b.dataset.t, 'in'));
  B.querySelectorAll('[data-an]').forEach(b => b.onclick = async () => { if (!confirm('¿Quitar este movimiento? Aún no se ha apuntado en la caja.')) return;
    try { await jpost('/api/caja/anular', { id: +b.dataset.an }); cjOpen(); } catch (e) { alertBox(e.message); } });
}
