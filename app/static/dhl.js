// 📦 Envíos DHL: cobrado en tiendas frente a lo que factura Folder y la comisión, casado por el mes del servicio
let DHL_ANIO = String(new Date().getFullYear());
async function dhOpen() {
  const B = document.getElementById('dh-l');
  B.innerHTML = '<p class="muted">Cargando…</p>';
  let D; try { D = await api('/api/dhl/resumen?anio=' + DHL_ANIO); } catch (e) { B.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  const eu = n => (n == null ? '—' : (+n).toLocaleString('es-ES', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + ' €');
  const nm = m => { const [y, mm] = m.split('-'); return ['ene', 'feb', 'mar', 'abr', 'may', 'jun', 'jul', 'ago', 'sep', 'oct', 'nov', 'dic'][+mm - 1] + ' ' + y; };
  const F = D.filas;
  const con = F.filter(f => f.envios);
  const t = k => con.reduce((s, f) => s + (f[k] || 0), 0);
  const tc = t('cobrado'), te = t('envios'), tk = t('comision'), tb = tc - te - tk;
  B.innerHTML = `
    <div style="display:flex;gap:10px;align-items:center;margin-bottom:10px;flex-wrap:wrap">
      <select id="dh-a">${[2026, 2027].map(a => `<option ${String(a) === DHL_ANIO ? 'selected' : ''}>${a}</option>`).join('')}</select>
      <span class="muted">Folder factura los envíos de un mes en la factura del mes siguiente y la comisión unos 3 meses después: aquí se casa todo por el <b>mes del servicio</b>.</span>
    </div>
    <div style="display:flex;gap:12px;flex-wrap:wrap;margin-bottom:12px">
      ${[['Cobrado en tiendas', tc], ['Nos factura Folder', te], ['Comisión que devuelve', -tk], ['Beneficio', tb]].map(([l, v], i) => `<div style="background:${i === 3 ? (v >= 0 ? '#ecf8f0' : '#fdecec') : '#f6f3fb'};border-radius:10px;padding:10px 14px;min-width:170px"><div class="muted" style="font-size:12px">${l}</div><div style="font-size:20px;font-weight:700">${eu(v)}</div></div>`).join('')}
      <div class="muted" style="font-size:12px;align-self:center">Totales de los meses que Folder ya ha facturado.</div>
    </div>
    <table class="tbl"><thead><tr><th>Mes del servicio</th><th style="text-align:right">Cobrado tiendas</th><th style="text-align:right">Factura Folder</th><th style="text-align:right">Comisión</th><th style="text-align:right">Beneficio</th><th>Facturas de Folder</th><th></th></tr></thead><tbody>
    ${F.map((f, i) => `<tr>
      <td><b>${nm(f.mes)}</b><br><small class="muted">${f.tickets} cobros</small></td>
      <td style="text-align:right">${eu(f.cobrado)}</td>
      <td style="text-align:right">${f.envios ? eu(f.envios) : (f.falta_envios ? '<span style="color:#c0392b">⚠️ falta factura</span>' : '<span class="muted">aún no facturado</span>')}</td>
      <td style="text-align:right">${f.comision ? eu(-f.comision) : (f.falta_comision ? '<span style="color:#c0392b">⚠️ falta</span>' : (f.envios ? '<span class="muted">aún no</span>' : '—'))}</td>
      <td style="text-align:right;font-weight:700;color:${f.beneficio == null ? '#888' : f.beneficio >= 0 ? '#1f7a4d' : '#c0392b'}">${eu(f.beneficio)}${f.envios && !f.comision ? '<br><small class="muted" style="font-weight:400">sin la comisión</small>' : ''}</td>
      <td><small>${f.facturas.join(', ') || '—'}</small></td>
      <td><a href="#" class="lnk" data-dd="${i}">detalle</a></td></tr>
      <tr id="dh-d${i}" hidden><td colspan="7" style="background:#faf9fd"><div style="display:flex;gap:30px;flex-wrap:wrap;font-size:13px">
        <div><b>Cobrado por tienda</b><br>${Object.entries(f.sitios).map(([k, v]) => `${escH(k)}: ${eu(v)}`).join('<br>') || '—'}</div>
        <div><b>Folder por punto</b><br>${Object.entries(f.puntos).map(([k, v]) => `${escH(k)}: envíos ${eu(v.envio)}${v.comision ? ' · comisión ' + eu(-v.comision) : ''}`).join('<br>') || '—'}</div>
      </div></td></tr>`).join('')}
    </tbody></table>
    <p class="muted" style="font-size:12px;margin-top:10px">⚠️ <b>Falta factura</b>: ya debería venir en una factura de Folder y no está (pídesela). Las facturas nuevas de Folder que llegan por correo se leen solas.
    ${D.leidas.length ? `Facturas de Folder revisadas: ${D.leidas.length}.` : ''}</p>`;
  document.getElementById('dh-a').onchange = e => { DHL_ANIO = e.target.value; dhOpen(); };
  B.querySelectorAll('[data-dd]').forEach(a => a.onclick = e => { e.preventDefault(); const r = document.getElementById('dh-d' + a.dataset.dd); r.hidden = !r.hidden; });
}
