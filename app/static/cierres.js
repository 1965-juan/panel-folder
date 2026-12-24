// 🧾 Cierres de caja del día (Almacén, T1, T2, T3): lo que llegaba por correo cada noche, ahora aquí
let CIE_F = '';
function cieHoy() { const d = new Date(); return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); }
async function cieOpen() {
  const el = $('#ci'); if (!CIE_F) { CIE_F = cieHoy(); if (new Date().getHours() < 14) { const x = new Date(CIE_F + 'T12:00:00'); x.setDate(x.getDate() - 1); CIE_F = x.toISOString().slice(0, 10); } }   // por la mañana, el cierre de ayer
  el.innerHTML = '<p class="muted">Leyendo los cierres en Odoo…</p>';
  let d; try { d = await api('/api/cierres?fecha=' + CIE_F); } catch (e) { el.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  const e = v => eur(+v || 0);
  const mov = (dd) => { const x = new Date(CIE_F + 'T12:00:00'); x.setDate(x.getDate() + dd); CIE_F = x.toISOString().slice(0, 10); cieOpen(); };
  const card = t => `<div class="card" style="padding:0;overflow:hidden;border:1px solid #D5D8DC">
      <div style="background:#2874A6;color:#fff;padding:8px 12px;display:flex;justify-content:space-between;gap:6px"><b>${escH(t.nombre)}</b>
        <span><span style="background:${t.estado === 'CERRADA' ? '#AED6F1' : t.estado === 'ABIERTA' ? '#fdebd0' : '#ddd'};color:#1A252F;border-radius:4px;padding:1px 6px;font-size:12px">${t.estado}</span> <small>${escH(t.empresa)}</small></span></div>
      <table class="co-t" style="margin:0"><tbody>
        <tr><td>Efectivo cobrado</td><td style="text-align:right;color:#1E8449">${e(t.efectivo)}</td></tr>
        <tr><td>Tarjeta cobrada</td><td style="text-align:right;color:#1A5276">${e(t.tarjeta)}</td></tr>
        <tr><td>Albaranes (${t.n_albaranes} pedidos)</td><td style="text-align:right;color:#A04000">${e(t.albaranes)}</td></tr>
        <tr><td><b>TOTAL ${escH(t.nombre.toUpperCase())}</b></td><td style="text-align:right"><b>${e(t.total)}</b></td></tr></tbody></table>
      <div style="color:#555;font-size:11px;padding:4px 12px 8px">Pedidos: ${t.pedidos} · ${t.sesiones.map(s => 'Sesión ' + escH(s.sesion)).join(' · ') || 'sin sesión'}</div></div>`;
  const filas = d.tpvs.flatMap(t => t.sesiones.map(s => `<tr><td>${escH(t.nombre)}</td><td>${escH(s.sesion)}</td><td>${s.abre}</td><td>${s.cierra || '<i>abierta</i>'}</td>
      <td style="text-align:right">${e(s.inicio)}</td><td style="text-align:right">${e(s.teorico)}</td><td style="text-align:right">${s.contado === null ? '—' : e(s.contado)}</td>
      <td style="text-align:right;${Math.abs(s.diferencia) > 0.009 ? 'color:#c0392b;font-weight:bold' : ''}">${s.estado === 'CERRADA' ? e(s.diferencia) : '—'}</td><td style="text-align:right">${s.pedidos}</td></tr>`)).join('');
  const movs = d.tpvs.flatMap(t => t.sesiones.flatMap(s => s.movimientos.map(m => `<li>${escH(t.nombre)}: <b>${e(m.importe)}</b> · ${escH(m.motivo)}</li>`))).join('');
  const lst = (xs, v) => xs.length ? xs.map(x => `<li style="color:#c0392b"><b>${escH(x)}</b></li>`).join('') : `<li class="muted">${v}</li>`;
  const g = d.global;
  el.innerHTML = `<div class="fa-bar" style="align-items:center"><button class="btn" id="ci-a">◀</button><input type="date" id="ci-f" value="${CIE_F}"><button class="btn" id="ci-s">▶</button>
      <button class="lnk" id="ci-h">hoy</button><a class="btn" target="_blank" rel="noopener" href="/api/cierres/imprimir?fecha=${CIE_F}">🖨 Imprimir / PDF</a> <small class="muted">actualizado ${escH(d.generado)} · horas de Madrid</small></div>
    <div style="background:#2C3E50;color:#fff;padding:12px 16px;border-radius:10px;margin:8px 0"><b style="font-size:18px">INFORME CIERRE DE CAJA</b><br>${escH(d.titulo)}</div>
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px">${d.tpvs.map(card).join('')}</div>
    <div class="card" style="padding:0;overflow:hidden;border:3px solid #1A252F;margin-top:10px"><div style="background:#1A252F;color:#fff;padding:8px 12px"><b>RESUMEN GLOBAL</b></div>
      <table class="co-t" style="margin:0"><tbody><tr><td>Total Efectivo</td><td style="text-align:right;color:#1E8449">${e(g.efectivo)}</td></tr><tr><td>Total Tarjeta</td><td style="text-align:right;color:#1A5276">${e(g.tarjeta)}</td></tr>
      <tr><td>Total Albaranes</td><td style="text-align:right;color:#A04000">${e(g.albaranes)}</td></tr><tr style="background:#1A252F;color:#fff"><td><b>TOTAL DÍA</b></td><td style="text-align:right"><b>${e(g.total)}</b></td></tr></tbody></table></div>
    <h3 style="margin:16px 0 6px">Control de caja y arqueo</h3>
    <div style="overflow:auto"><table class="co-t"><thead><tr><th>TPV</th><th>Sesión</th><th>Abre</th><th>Cierra</th><th>Inicial</th><th>Teórico</th><th>Contado</th><th>Diferencia</th><th>Ped.</th></tr></thead>
      <tbody>${filas || '<tr><td colspan="9" class="muted">Ese día no se abrió ninguna caja</td></tr>'}</tbody></table></div>
    <h3 style="margin:16px 0 6px">Retiradas y movimientos de efectivo</h3><ul>${movs || '<li class="muted">No hay retiradas ni entradas de efectivo ese día.</li>'}</ul>
    <h3 style="margin:16px 0 6px">Incidencias</h3><ul>${lst(d.incidencias, 'Ninguna: todas las cajas cuadran.')}</ul>
    <h3 style="margin:16px 0 6px">Observaciones</h3><ul>${lst(d.observaciones, 'Nada que revisar.')}</ul>`;
  $('#ci-a').onclick = () => mov(-1); $('#ci-s').onclick = () => mov(1); $('#ci-h').onclick = () => { CIE_F = cieHoy(); cieOpen(); };
  $('#ci-f').onchange = ev => { CIE_F = ev.target.value || cieHoy(); cieOpen(); };
}
