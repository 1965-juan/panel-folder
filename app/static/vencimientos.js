/* ---------- Vencimientos: pagos y cobros por empresa ---------- */
let VE_T = 'pagos', VE = null;
document.querySelectorAll('.ve-tabs button[data-t]').forEach(b => b.onclick = () => { VE_T = b.dataset.t; document.querySelectorAll('.ve-tabs button[data-t]').forEach(x => x.classList.toggle('on', x === b)); veOpen(); });
$('#ve-hasta').onchange = () => veOpen(); $('#ve-pag').onchange = () => veOpen(); $('#ve-sue').onchange = () => vePinta();
const veFecha = d => { const x = new Date(); x.setDate(x.getDate() + d); return x.toISOString().slice(0, 10); };
async function veOpen() {
  const pv = VE_T === 'prevision' || VE_T === 'vencidas';
  const ver = (e, si) => { if (e) e.style.display = si ? '' : 'none'; };
  ['#ve-hasta', '#ve-csv', '#ve-imp', '#ve-add', '#ve-emp', '#ve-faltan', '#ve-k', '#ve-form'].forEach(x => ver($(x), !pv));
  [$('#ve-pag'), $('#ve-sue')].forEach(e => { if (e) ver(e.closest('label'), !pv); });
  document.querySelectorAll('#v-ve .ve-nota-sueltos').forEach(e => ver(e, !pv));
  if (VE_T === 'vencidas') return vdOpen();
  if (pv) return prevOpen();
  $('#ve-l').innerHTML = '<p class="muted">Cargando vencimientos…</p>';
  try { VE = await api(`/api/vencimientos?company=${company}&tipo=${VE_T}&hasta=${veFecha(+$('#ve-hasta').value)}&incluir_pagados=${$('#ve-pag').checked ? 1 : 0}`); }
  catch (e) { $('#ve-l').innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  vePinta();
  // (quitado: Juan solo quiere en Vencimientos las facturas ya validadas en contabilidad, no las que llegan por correo)
}
// facturas de proveedor llegadas por correo (facturas, recibos, listados) que no están en Odoo
async function veFaltan() {
  const box = $('#ve-faltan'); if (!box) return;
  let r; try { r = await api('/api/vencimientos/avisos'); } catch (e) { box.innerHTML = ''; return; }
  if (!r.faltan.length || VE_T !== 'pagos') { box.innerHTML = ''; return; }
  box.innerHTML = `<div style="border:2px solid #d93025;background:#fdecea;border-radius:10px;padding:10px 12px;margin:8px 0">
    <b style="color:#a50e0e">⚠️ Facturas de proveedor que han llegado por correo y no están en Odoo (${r.faltan.length})</b>
    <small class="muted"> · búscalas o pídelas al proveedor. Ya están apuntadas abajo con su vencimiento; en cuanto se metan en Odoo, este aviso se quita solo.</small>
    <table class="tbl" style="width:100%;margin-top:6px"><thead><tr><th>Proveedor</th><th>Factura</th><th>Fecha</th><th>Vence</th><th style="text-align:right">Importe</th><th>Llegó</th><th></th></tr></thead><tbody>
    ${r.faltan.map(f => `<tr><td>${escH(f.proveedor)}</td><td><b>${escH(f.numero)}</b></td><td>${fdate(f.fecha)}</td><td>${fdate(f.vencimiento)}</td><td style="text-align:right">${eur(f.importe)}</td>
      <td><a href="#correo" title="${escH(f.asunto)}">${fdate(f.recibido)}</a></td>
      <td><button class="lnk" data-av="${f.aviso}" data-n="${escH(f.numero)}">ya la tengo / quitar</button></td></tr>`).join('')}</tbody></table></div>`;
  box.querySelectorAll('[data-av]').forEach(b => b.onclick = async () => {
    const borrar = confirm(`¿Quitar el aviso de la factura ${b.dataset.n}?\n\nAceptar: quitar también su línea provisional de Vencimientos.\nCancelar: dejar la línea y quitar solo el aviso.`);
    try { await jpost(`/api/vencimientos/avisos/${b.dataset.av}/descartar`, { numero: b.dataset.n, borrar_linea: borrar }); veOpen(); } catch (e) { alertBox(e.message); }
  });
}
let VE_EMP = 'all';
function vePinta() {
  const sueltos = VE.vencimientos.filter(v => v.origen === 'odoo' && !/invoice|refund/.test(v.tipo_doc || ''));
  const L0 = $('#ve-sue').checked ? VE.vencimientos : VE.vencimientos.filter(v => !sueltos.includes(v));
  // pestañas por empresa, como en facturas
  const emps = VE.empresas;
  if (VE_EMP !== 'all' && !emps.some(e => e.id === VE_EMP)) VE_EMP = 'all';
  const tot0 = f => L0.filter(f).reduce((a, v) => a + (v.pagado ? 0 : v.importe), 0);
  $('#ve-emp').innerHTML = emps.length > 1 ? [{ id: 'all', nombre: 'Todas' }, ...emps].map(e => `<button data-e="${e.id}" class="${String(e.id) === String(VE_EMP) ? 'on' : ''}">${escH(e.nombre)} <small>${eur(tot0(v => e.id === 'all' || v.empresa === e.id))}</small></button>`).join('') : '';
  $('#ve-emp').querySelectorAll('button').forEach(b => b.onclick = () => { VE_EMP = b.dataset.e === 'all' ? 'all' : +b.dataset.e; vePinta(); });
  const L = VE_EMP === 'all' ? L0 : L0.filter(v => v.empresa === VE_EMP), hoy = VE.hoy, s7 = veFecha(7), s30 = veFecha(30);
  const sum = f => L.filter(f).reduce((a, v) => a + (v.pagado ? 0 : v.importe), 0);
  const ven = sum(v => v.fecha < hoy), d7 = sum(v => v.fecha >= hoy && v.fecha <= s7), d30 = sum(v => v.fecha >= hoy && v.fecha <= s30), tot = sum(() => true);
  const pal = VE_T === 'pagos' ? 'a pagar' : 'a cobrar';
  $('#ve-k').innerHTML = `<div class="kpi ${ven ? 'mal' : ''}"><span>Vencido sin ${VE_T === 'pagos' ? 'pagar' : 'cobrar'}</span><b>${eur(ven)}</b></div>
    <div class="kpi"><span>Próximos 7 días</span><b>${eur(d7)}</b></div><div class="kpi"><span>Próximos 30 días</span><b>${eur(d30)}</b></div>
    <div class="kpi"><span>Total ${pal} en la lista</span><b>${eur(tot)}</b></div>
    ${sueltos.length && !$('#ve-sue').checked ? `<p class="muted ve-nota">No se cuentan ${sueltos.length} apuntes sueltos de Odoo (asiento de apertura, pagos o cobros sin conciliar con su factura): ${eur(sueltos.reduce((a, v) => a + v.importe, 0))}. Márcalo arriba para verlos.</p>` : ''}`;
  // agrupar: vencido, y luego por semanas
  const lunes = f => { const d = new Date(f + 'T00:00:00'); d.setDate(d.getDate() - ((d.getDay() + 6) % 7)); return d.toISOString().slice(0, 10); };
  const bloque = L => { const grupos = new Map();
  L.forEach(v => { const k = !v.fecha ? 'sin' : v.fecha < hoy ? 'vencido' : lunes(v.fecha); if (!grupos.has(k)) grupos.set(k, []); grupos.get(k).push(v); });
  const tit = k => k === 'vencido' ? '⚠️ Vencido' : k === 'sin' ? 'Sin fecha' : `Semana del ${coDate(k)}`;
  const orden = [...grupos.keys()].sort((a, b) => (a === 'vencido' ? '0' : a) < (b === 'vencido' ? '0' : b) ? -1 : 1);
  return orden.map(k => { const g = grupos.get(k); const t = g.reduce((a, v) => a + (v.pagado ? 0 : v.importe), 0);
    return `<div class="ve-g ${k === 'vencido' ? 'mal' : ''}"><div class="ve-gh"><b>${tit(k)}</b><span>${eur(t)}</span></div>
      <table class="co-t ve-t"><tbody>${g.map(v => `<tr class="${v.pagado ? 've-pg' : ''}" data-id="${v.id}"><td>${coDate(v.fecha)}${v.vence && v.vence !== v.fecha ? `<br><small class="muted">vence ${coDate(v.vence)}</small>` : ''}</td>
        <td><span class="bdg">${escH(v.empresa_n)}</span></td><td><b>${escH(v.tercero)}</b>${veMarcas(v)}<br><small>${escH(v.concepto)}</small>${v.nota ? `<br><small class="muted">📝 ${escH(v.nota)}</small>` : ''}</td>
        <td class="num"><b>${eur(v.importe)}</b></td>
        <td>${v.origen === 'manual' ? `<span class="bdg b-warn">a mano</span>` : `<span class="bdg">${escH(v.forma || 'Odoo')}</span>`}</td>
        <td class="ve-ac">${v.origen === 'manual'
          ? `<button class="lnk" data-a="pagado">${v.pagado ? '↩ no pagado' : '✓ pagado'}</button><button class="lnk" data-a="editar">editar</button><button class="lnk" data-a="duplicar" title="Crear otro igual (cambias la fecha o el importe)">⧉ duplicar</button><button class="lnk del" data-a="borrar">borrar</button>`
          : `<a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/action-account.action_move_${VE_T === 'pagos' ? 'in' : 'out'}_invoice_type/${v.move_id}">abrir</a><button class="lnk" data-a="nota">nota / fecha prevista</button>${veBotones(v)}`}</td></tr><tr class="pv-x" data-x="${v.id}" hidden><td colspan="6"></td></tr>`).join('')}</tbody></table></div>`; }).join(''); };
  const porEmp = VE_EMP === 'all' && emps.length > 1;
  $('#ve-l').innerHTML = !L.length ? `<p class="empty">No hay vencimientos ${pal} en este periodo</p>`
    : porEmp ? emps.map(e => { const Le = L.filter(v => v.empresa === e.id); if (!Le.length) return `<div class="ve-emp-b"><h3 class="ve-emp-h">🏢 ${escH(e.nombre)} <span>0,00 €</span></h3><p class="muted">Sin vencimientos en este periodo</p></div>`;
        return `<div class="ve-emp-b"><h3 class="ve-emp-h">🏢 ${escH(e.nombre)} <span>${eur(Le.reduce((a, v) => a + (v.pagado ? 0 : v.importe), 0))}</span></h3>${bloque(Le)}</div>`; }).join('')
    : bloque(L);
  $('#ve-l').querySelectorAll('[data-a]').forEach(b => b.onclick = () => veAccion(b.dataset.a, L.find(v => v.id === b.closest('tr').dataset.id)));
  $('#ve-l').querySelectorAll('[data-g]').forEach(b => b.onclick = () => { const tr = b.closest('tr'), v = L.find(x => x.id === tr.dataset.id);
    veGestion(b.dataset.g, v, $('#ve-l').querySelector(`[data-x="${CSS.escape(v.id)}"]`), veOpen); });
}
// Cobros de Odoo: cambiar vencimiento, NO RECLAMAR y reclamar el pago, a la vista en cada línea
function veRecl(r) {   // señal en rojo con la fecha de la última reclamación
  if (!r) return '';
  return ` <span title="Reclamada ${r.veces} vez/veces" style="display:inline-block;background:#d93025;color:#fff;font-size:11px;font-weight:700;border-radius:10px;padding:1px 7px;white-space:nowrap">✉️ RECLAMADA ${new Date(r.ultima * 1000).toLocaleDateString('es-ES')}${r.veces > 1 ? ` · ${r.veces}×` : ''}</span>`;
}
function veMarcas(v) {
  return (v.no_reclamar ? ' <small style="color:#6a1b9a;font-weight:700">🚫 NO RECLAMAR</small>' : '') + veRecl(v.reclamada);
}
function veBotones(v) {
  if (!v || VE_T === 'pagos' || v.origen !== 'odoo' || !v.aml_id || !v.move_id || /refund/.test(v.tipo_doc || '')) return '';
  return `<br><button class="lnk" data-g="vto">📅 cambiar vencimiento</button><button class="lnk" data-g="nr" style="color:#6a1b9a">${v.no_reclamar ? '✅ quitar NO RECLAMAR' : '🚫 no reclamar'}</button>${v.no_reclamar ? '' : '<button class="lnk" data-g="rec" style="color:#1a73e8;font-weight:700">✉️ reclamar pago</button>'}<button class="lnk" data-g="oc" title="No se va a cobrar: que no salga en el panel (no toca Odoo)">🙈 esconder</button>`;
}
async function veGestion(a, v, x, recargar) {
  try {
    if (a === 'oc') {
      if (!v.oculta && !confirm(`¿Esconder ${String(v.concepto).split(' · ')[0]} de ${v.tercero} (${eur(v.importe)})?\n\nEs para las que no se van a cobrar: deja de salir en cobros y en la previsión. En Odoo sigue pendiente. La puedes volver a enseñar desde «⚠️ Vencidas sin cobrar» → ver escondidas.`)) return;
      await jpost('/api/vencimientos/ocultar', { aml_id: v.aml_id, valor: !v.oculta }); return recargar();
    }
    if (a === 'nr') { await jpost('/api/prevision/no_reclamar', { partner_id: v.partner_id, valor: !v.no_reclamar }); return recargar(); }
    if (a === 'rec') {
      if (!confirm(`¿Mandar a ${v.tercero} el correo de «no hemos recibido el pago» de la ${String(v.concepto).split(' · ')[0]} (vence ${v.vence ? v.vence.split('-').reverse().join('/') : ''}) con la factura adjunta y la cuenta para transferir?`)) return;
      const r = await jpost('/api/prevision/reclamar', { move_id: v.move_id });
      alertBox(`✅ Reclamación enviada a ${r.email}` + (r.adjunto ? ' con la factura adjunta' : ' (sin PDF: no se ha podido generar)')); return recargar();
    }
    if (a === 'vto' && x) {
      if (!x.hidden) { x.hidden = true; return; }
      x.hidden = false;
      x.firstElementChild.innerHTML = `<div style="padding:8px;background:#fafafa;border:1px solid #e4e1da;border-radius:8px;display:flex;gap:14px;flex-wrap:wrap;align-items:flex-end">
        <div><small>Vencimiento (se cambia en Odoo)</small><br><input type="date" class="pv-vt" value="${v.vence || ''}"> <button class="ac-go pv-vtg">Cambiar</button></div>
        <div><small>o solo fecha prevista de cobro (no toca Odoo)</small><br><input type="date" class="pv-fp" value="${v.prevista || v.fecha || ''}"> <button class="btn pv-fpg">Guardar</button></div>
        <button class="btn pv-x0">Cerrar</button></div>`;
      const B = x.firstElementChild;
      B.querySelector('.pv-x0').onclick = () => { x.hidden = true; };
      B.querySelector('.pv-vtg').onclick = async () => { const nf = B.querySelector('.pv-vt').value; if (!nf || !confirm(`¿Cambiar el vencimiento en Odoo al ${nf.split('-').reverse().join('/')}?`)) return;
        try { await jpost('/api/prevision/vencimiento', { aml_id: v.aml_id, fecha: nf }); recargar(); } catch (e) { alertBox(e.message); } };
      B.querySelector('.pv-fpg').onclick = async () => { try { await jpost(`/api/vencimientos/odoo/${v.aml_id}`, { nota: v.nota || '', fecha_prevista: B.querySelector('.pv-fp').value }); recargar(); } catch (e) { alertBox(e.message); } };
    }
  } catch (e) { alertBox(e.message); }
}
async function veAccion(a, v) {
  try {
    if (a === 'pagado') await jpost(`/api/vencimientos/manual/${v.id.slice(1)}`, { pagado: !v.pagado });
    else if (a === 'borrar') {
      const todos = v.grupo && confirm('Este vencimiento es de una serie. ¿Borrar también los siguientes que estén sin pagar? (Cancelar = solo este)');
      if (!todos && !confirm('¿Borrar este vencimiento?')) return;
      await jpost(`/api/vencimientos/manual/${v.id.slice(1)}`, { borrar: true, todos });
    } else if (a === 'editar') return veForm(v);
    else if (a === 'duplicar') return veForm(null, v);
    else if (a === 'nota') {
      const n = prompt('Nota para este vencimiento (p. ej. "se paga por confirming", "domiciliado"):', v.nota || ''); if (n === null) return;
      const f = prompt('Fecha prevista de pago (AAAA-MM-DD), vacío = la de vencimiento:', v.fecha !== v.vence ? v.fecha : ''); if (f === null) return;
      await jpost(`/api/vencimientos/odoo/${v.aml_id}`, { nota: n, fecha_prevista: f || null });
    }
    veOpen();
  } catch (e) { alertBox(e.message); }
}
function veForm(v, base) {
  const f = $('#ve-form'); f.hidden = false;
  const b = v || base;   // al duplicar: formulario de nuevo, relleno con los datos del original
  const emps = VE ? VE.empresas : [];
  f.innerHTML = `<div class="ve-f"><h3>${v ? 'Editar vencimiento' : (base ? 'Duplicar vencimiento ' : 'Nuevo vencimiento ') + (VE_T === 'pagos' ? 'a pagar' : 'a cobrar')}</h3>${base ? '<p class="muted" style="margin:0 0 6px">Cambia la fecha (o el importe) y guarda. Con «Guardar y otro igual» el formulario se queda abierto para seguir añadiendo.</p>' : ''}
    <div class="ve-fr">${v ? '' : `<label>Empresa<select id="vf-emp">${emps.map(e => `<option value="${e.id}" ${String(e.id) === String(base ? base.empresa : company) ? 'selected' : ''}>${escH(e.nombre)}</option>`).join('')}</select></label>`}
      <label>Concepto<input id="vf-con" value="${escH(b ? b.concepto : '')}" placeholder="Préstamo Caixa, leasing furgoneta, alquiler nave…"></label>
      <label>${VE_T === 'pagos' ? 'A quién' : 'De quién'}<input id="vf-ter" value="${escH(b ? b.tercero : '')}"></label>
      <label>Fecha<input type="date" id="vf-fec" value="${b ? b.fecha : new Date().toISOString().slice(0, 10)}"></label>
      <label>Importe €<input type="number" step="0.01" id="vf-imp" value="${b ? b.importe : ''}"></label>
      ${v ? '' : `<label>Repetir<select id="vf-cada"><option value="0">una sola vez</option><option value="1">cada mes</option><option value="3">cada trimestre</option><option value="6">cada semestre</option><option value="12">cada año</option></select></label>
      <label>Nº de veces<input type="number" min="1" max="120" id="vf-n" value="12"></label>`}
      <label class="ve-wide">Nota<input id="vf-nota" value="${escH(b ? b.nota : '')}" placeholder="domiciliado, confirming, transferencia…"></label></div>
    <div class="fa-bar"><button class="ac-go" id="vf-ok">Guardar</button>${v ? '' : '<button class="btn" id="vf-otro">Guardar y otro igual</button>'}<button class="btn" id="vf-x">Cancelar</button></div></div>`;
  $('#vf-x').onclick = () => { f.hidden = true; };
  const guardar = async seguir => {
    const d = { concepto: $('#vf-con').value, tercero: $('#vf-ter').value, fecha: $('#vf-fec').value, importe: $('#vf-imp').value, nota: $('#vf-nota').value };
    try {
      if (v) await jpost(`/api/vencimientos/manual/${v.id.slice(1)}`, d);
      else { const cada = +$('#vf-cada').value; await jpost('/api/vencimientos/manual', { ...d, empresa: +$('#vf-emp').value, tipo: VE_T, cada: cada || 1, repetir: cada ? +$('#vf-n').value : 1 }); }
      if (seguir) { alertBox(`Guardado ${d.concepto} · ${coDate(d.fecha)}. Cambia la fecha o el importe y vuelve a guardar.`); $('#vf-fec').focus(); veOpen(); }
      else { f.hidden = true; veOpen(); }
    } catch (e) { alertBox(e.message); }
  };
  $('#vf-ok').onclick = () => guardar(false);
  if ($('#vf-otro')) $('#vf-otro').onclick = () => guardar(true);
  f.scrollIntoView({ behavior: 'smooth' });
}
$('#ve-add').onclick = () => veForm(null);

$('#ve-csv').onclick = () => {
  if (!VE) return;
  const n = x => String(x).replace('.', ',');
  const filas = [['Fecha', 'Vence', 'Empresa', VE_T === 'pagos' ? 'Proveedor' : 'Cliente', 'Concepto', 'Importe', 'Origen', 'Pagado', 'Nota']]
    .concat(VE.vencimientos.map(v => [v.fecha, v.vence, v.empresa_n, v.tercero, v.concepto, n(v.importe), v.origen === 'manual' ? 'a mano' : 'Odoo', v.pagado ? 'sí' : '', v.nota]));
  const csv = '\ufeff' + filas.map(f => f.map(c => `"${String(c ?? '').replace(/"/g, '""')}"`).join(';')).join('\r\n');
  const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
  a.download = `vencimientos_${VE_T}_${VE.hoy}.csv`; a.click();
};
$('#ve-imp').onclick = () => window.print();


/* ---------- 📊 Previsión: cobros y pagos como un extracto del banco (debe / haber / saldo) ---------- */
let PV = null, PV_F = { desde: '', hasta: '', emp: 'all', saldo: 0, ver: { remesa: true, contado: true, transferencia: true, otros: true, pago: true } };
async function prevOpen() {
  const L = $('#ve-l');
  const hoy = new Date(); const iso = d => new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  if (!PV_F.desde) { PV_F.desde = iso(hoy); const h = new Date(hoy); h.setDate(h.getDate() + 60); PV_F.hasta = iso(h); }
  L.innerHTML = '<p class="muted">Calculando la previsión…</p>';
  try { PV = await api(`/api/prevision?company=${PV_F.emp}&desde=${PV_F.desde}&hasta=${PV_F.hasta}&saldo=${PV_F.saldo || 0}`); }
  catch (e) { L.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  prevPinta();
}
function prevPinta() {
  const L = $('#ve-l'), R = PV.resumen, f = d => d ? d.slice(8, 10) + '/' + d.slice(5, 7) + '/' + d.slice(2, 4) : '';
  const TN = { remesa: '🏦 Remesa (giro)', contado: '💵 Contado', transferencia: '💳 Transferencia', otros: '📄 Otros cobros', tarjeta: '💳 Tarjeta', pago: '💸 Pago' };
  const ver = m => PV_F.ver[m.clase === 'pago' ? 'pago' : (m.tipo === 'tarjeta' ? 'otros' : m.tipo)] !== false;
  // saldo recalculado con lo que se ve
  let s = +PV_F.saldo || 0; const ms = PV.movs.filter(ver).map(m => { s = Math.round((s + m.haber - m.debe) * 100) / 100; return Object.assign({}, m, { saldo: s }); });
  const minimo = Math.min(...ms.map(m => m.saldo), +PV_F.saldo || 0);
  const fila = (m, i) => {
    const v = m.v || {}, venc = v.vence && v.vence < PV.hoy;
    const tercero = m.remesa ? `Remesa ${m.remesa.empresa_n} · ${m.remesa.items.length} recibos` : escH(v.tercero || '');
    const conc = m.remesa ? '<small class="muted">giro fin de mes (remesa prevista)</small>' : `<small class="muted">${escH(v.concepto || '')}</small>`;
    return `<tr data-i="${i}" style="${m.saldo < 0 ? 'background:#fff1f0' : ''}">
      <td>${f(m.fecha)}${v.prevista && v.prevista !== v.vence ? ' <small title="fecha prevista de cobro">📅</small>' : ''}</td>
      <td><small>${v.vence ? `<span style="${venc ? 'color:#b00020;font-weight:700' : ''}">${f(v.vence)}</span>` : ''}</small></td>
      <td><small>${escH(m.remesa ? m.remesa.empresa_n : v.empresa_n || '')}</small></td>
      <td><small>${TN[m.tipo] || m.tipo}</small></td>
      <td style="text-align:left">${m.remesa ? `<a href="#" class="pv-rem">${tercero}</a>` : `<a href="#" class="pv-det">${tercero}</a>`}${v.no_reclamar ? ' <small style="color:#6a1b9a;font-weight:700">🚫 NO RECLAMAR</small>' : ''}${veRecl(v.reclamada)}<br>${conc}</td>
      <td style="text-align:right;color:#b00020">${m.debe ? eur(m.debe) : ''}</td><td style="text-align:right;color:#1e8e3e">${m.haber ? eur(m.haber) : ''}</td>
      <td style="text-align:right;font-weight:700;${m.saldo < 0 ? 'color:#b00020' : ''}">${eur(m.saldo)}</td>
      <td style="text-align:left;white-space:nowrap">${!m.remesa && m.clase === 'cobro' && v.origen === 'odoo' ? `<button class="lnk" data-g="vto">📅 vencimiento</button><br><button class="lnk" data-g="nr" style="color:#6a1b9a">${v.no_reclamar ? '✅ quitar NO RECLAMAR' : '🚫 no reclamar'}</button>${v.no_reclamar ? '' : '<br><button class="lnk" data-g="rec" style="color:#1a73e8;font-weight:700">✉️ reclamar</button>'}<br><a href="#" class="lnk pv-det">📝 tarea / más</a>` : ''}</td></tr><tr class="pv-x" data-x="${i}" hidden><td colspan="9"></td></tr>`;
  };
  L.innerHTML = `<div class="card" style="padding:10px 12px;margin-bottom:10px;display:flex;gap:10px;flex-wrap:wrap;align-items:center">
      <label>Desde <input type="date" id="pv-d" value="${PV_F.desde}"></label><label>Hasta <input type="date" id="pv-h" value="${PV_F.hasta}"></label>
      <label>Empresa <select id="pv-e"><option value="all">Todas</option>${PV.empresas.map(e => `<option value="${e.id}" ${String(e.id) === String(PV_F.emp) ? 'selected' : ''}>${escH(e.nombre)}</option>`).join('')}</select></label>
      <label title="Lo que hay en el banco al empezar (de momento a mano)">Saldo inicial <input type="number" step="0.01" id="pv-s" value="${PV_F.saldo || 0}" style="width:110px"></label>
      <button class="ac-go" id="pv-go">Calcular</button>
      <span style="display:flex;gap:8px;flex-wrap:wrap">${Object.entries({ remesa: '🏦 Remesas', contado: '💵 Contado', transferencia: '💳 Transferencias', otros: '📄 Otros', pago: '💸 Pagos' }).map(([k, n]) =>
        `<label><input type="checkbox" class="pv-v" value="${k}" ${PV_F.ver[k] !== false ? 'checked' : ''}> ${n}</label>`).join('')}</span></div>
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px;margin-bottom:10px">
      <div class="card" style="padding:10px 12px"><small class="muted">Cobros previstos</small><div style="font-size:22px;font-weight:700;color:#1e8e3e">${eur(R.cobros)}</div><small class="muted">🏦 ${eur(R.remesa)} · 💵 ${eur(R.contado)} · 💳 ${eur(R.transferencia)}</small></div>
      <div class="card" style="padding:10px 12px"><small class="muted">Pagos previstos</small><div style="font-size:22px;font-weight:700;color:#b00020">${eur(R.pagos)}</div></div>
      <div class="card" style="padding:10px 12px"><small class="muted">Saldo al final</small><div style="font-size:22px;font-weight:700">${eur(ms.length ? ms[ms.length - 1].saldo : +PV_F.saldo || 0)}</div></div>
      <div class="card" style="padding:10px 12px;${minimo < 0 ? 'border:2px solid #b00020' : ''}"><small class="muted">Saldo más bajo</small><div style="font-size:22px;font-weight:700;${minimo < 0 ? 'color:#b00020' : ''}">${eur(minimo)}</div>${minimo < 0 ? `<small style="color:#b00020">⚠️ el ${f((ms.find(m => m.saldo === minimo) || {}).fecha)} hay que hacer un ingreso</small>` : ''}</div></div>
    <div style="overflow:auto"><table class="tbl" style="width:100%"><thead><tr><th>Fecha</th><th>Vence</th><th>Empresa</th><th>Tipo</th><th style="text-align:left">Cliente / proveedor</th><th style="text-align:right">Debe</th><th style="text-align:right">Haber</th><th style="text-align:right">Saldo</th><th style="text-align:left">Acciones</th></tr></thead>
    <tbody>${ms.map(fila).join('') || '<tr><td colspan="9" class="muted">Nada en esas fechas</td></tr>'}</tbody></table></div>`;
  $('#pv-go').onclick = () => { PV_F.desde = $('#pv-d').value; PV_F.hasta = $('#pv-h').value; PV_F.emp = $('#pv-e').value; PV_F.saldo = +$('#pv-s').value || 0; prevOpen(); };
  $('#pv-s').onchange = () => { PV_F.saldo = +$('#pv-s').value || 0; prevPinta(); };
  L.querySelectorAll('.pv-v').forEach(c => c.onchange = () => { PV_F.ver[c.value] = c.checked; prevPinta(); });
  L.querySelectorAll('.pv-rem').forEach(a => a.onclick = e => { e.preventDefault(); const i = +a.closest('tr').dataset.i, x = L.querySelector(`[data-x="${i}"]`);
    if (!x.hidden) { x.hidden = true; return; } x.hidden = false;
    x.firstElementChild.innerHTML = `<table class="tbl" style="width:100%;margin:4px 0">${ms[i].remesa.items.map(v => `<tr><td>${f(v.vence)}</td><td>${escH(v.tercero)}</td><td><small>${escH(v.concepto)}</small></td><td style="text-align:right">${eur(v.importe)}</td></tr>`).join('')}</table>`; });
  L.querySelectorAll('.pv-det').forEach(a => a.onclick = e => { e.preventDefault(); const i = +a.closest('tr').dataset.i; prevDetalle(ms[i], L.querySelector(`[data-x="${i}"]`)); });
  L.querySelectorAll('[data-g]').forEach(b => b.onclick = () => { const i = +b.closest('tr').dataset.i; veGestion(b.dataset.g, ms[i].v, L.querySelector(`[data-x="${i}"]`), prevOpen); });
}
function prevDetalle(m, x) {
  if (!x.hidden) { x.hidden = true; return; }
  x.hidden = false;
  const v = m.v, cobro = m.clase === 'cobro' && v.origen === 'odoo';
  x.firstElementChild.innerHTML = `<div style="padding:8px;background:#fafafa;border:1px solid #e4e1da;border-radius:8px;display:flex;gap:14px;flex-wrap:wrap;align-items:flex-start">
    <div><b>${escH(v.concepto)}</b> · ${eur(v.importe)}<br><small class="muted">${escH(v.forma || '')}</small>${v.move_id ? `<br><a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/account.move/${v.move_id}">abrir en Odoo ↗</a>` : ''}</div>
    ${v.aml_id ? `<div><small>Fecha prevista de ${cobro ? 'cobro' : 'pago'}</small><br><input type="date" class="pv-fp" value="${v.prevista || v.fecha}"> <button class="btn pv-fpg">Guardar</button></div>` : ''}
    ${cobro ? `<div><small>Vencimiento (en Odoo)</small><br><input type="date" class="pv-vt" value="${v.vence}"> <button class="btn pv-vtg">Cambiar</button></div>
      <div><label style="color:#6a1b9a"><input type="checkbox" class="pv-nr" ${v.no_reclamar ? 'checked' : ''}> 🚫 NO RECLAMAR a este cliente</label><br>
        <button class="ac-go pv-rec" ${v.no_reclamar ? 'disabled' : ''} style="margin-top:4px">✉️ Reclamar el pago al cliente</button>${v.reclamada ? `<br><small class="muted">ya reclamada ${v.reclamada.veces} vez/veces, la última el ${new Date(v.reclamada.ultima * 1000).toLocaleDateString('es-ES')}</small>` : ''}</div>` : ''}
    <div class="pv-tar" style="min-width:280px;flex:1"></div></div>`;
  const B = x.firstElementChild;
  if (typeof tareaRapida === 'function') tareaRapida(B.querySelector('.pv-tar'), `${v.tercero} · ${v.concepto} · ${eur(v.importe)} (vence ${v.vence ? v.vence.split('-').reverse().join('/') : ''}):\n`, '', v.move_id ? 'fac:' + v.move_id : '');
  const fpg = B.querySelector('.pv-fpg'); if (fpg) fpg.onclick = async () => { try { await jpost(`/api/vencimientos/odoo/${v.aml_id}`, { nota: v.nota || '', fecha_prevista: B.querySelector('.pv-fp').value }); prevOpen(); } catch (e) { alertBox(e.message); } };
  const vtg = B.querySelector('.pv-vtg'); if (vtg) vtg.onclick = async () => { const nf = B.querySelector('.pv-vt').value; if (!confirm(`¿Cambiar el vencimiento en Odoo al ${nf.split('-').reverse().join('/')}?`)) return;
    try { await jpost('/api/prevision/vencimiento', { aml_id: v.aml_id, fecha: nf }); prevOpen(); } catch (e) { alertBox(e.message); } };
  const nr = B.querySelector('.pv-nr'); if (nr) nr.onchange = async () => { try { await jpost('/api/prevision/no_reclamar', { partner_id: v.partner_id, valor: nr.checked }); prevOpen(); } catch (e) { alertBox(e.message); } };
  const rc = B.querySelector('.pv-rec'); if (rc) rc.onclick = async () => {
    if (!confirm(`¿Mandar a ${v.tercero} el correo de «no hemos recibido el pago» de la ${v.concepto.split(' · ')[0]} con la factura adjunta y la cuenta para transferir?`)) return;
    rc.disabled = true;
    try { const r = await jpost('/api/prevision/reclamar', { move_id: v.move_id }); alertBox(`✅ Reclamación enviada a ${r.email}` + (r.adjunto ? ' con la factura adjunta' : ' (sin PDF: no se ha podido generar)')); prevOpen(); }
    catch (e) { alertBox(e.message); rc.disabled = false; } };
}


/* ---------- ⚠️ Vencidas sin cobrar: facturas de clientes que vencieron antes de empezar el panel (20/12/2026) ---------- */
let VD = null, VD_OC = false, VD_EMP = 'all', VD_CLI = true, VD_MARC = new Set();
async function vdOpen() {
  const L = $('#ve-l'); L.innerHTML = '<p class="muted">Buscando facturas vencidas sin cobrar…</p>';
  try { VD = await api(`/api/vencimientos?company=${company}&tipo=cobros&vencidas=1&ocultas=${VD_OC ? 1 : 0}`); }
  catch (e) { L.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  vdPinta();
}
// forma de pago de la factura (o de la ficha del cliente) y de dónde salió el pedido
function vdForma(v) {
  if (/refund/.test(v.tipo_doc || '')) return ' <span style="display:inline-block;border-radius:10px;padding:1px 7px;font-size:11px;font-weight:700;background:#e6f4ea;color:#188038;border:1px solid #81c995">🔄 ABONO a favor del cliente · no se reclama</span>';
  const fo = v.forma || v.forma_ficha || '', giro = !/contado|inmediat|transfer|confirming|tarjeta/i.test(fo) && /recibo|remesa|giro|fin del? mes|domicil|sepa|banco|pago d[ií]a|d[ií]as/i.test(fo);
  const b = (t, c, tt) => ` <span title="${escH(tt || '')}" style="display:inline-block;border-radius:10px;padding:1px 7px;font-size:11px;font-weight:700;white-space:nowrap;${c}">${t}</span>`;
  let h = !fo ? b('⚠️ SIN FORMA DE PAGO', 'background:#fff3cd;color:#8a5300;border:1px solid #e0b100', 'Ni la factura ni la ficha del cliente tienen forma de pago: no ha entrado en ninguna remesa')
    : giro ? b('🏦 ' + escH(fo) + (v.forma ? '' : ' (ficha)') + ' · ¿sin remesar?', 'background:#fdecea;color:#b00020;border:1px solid #d93025', 'Lleva giro/recibo y sigue pendiente: revisa si se metió en la remesa')
    : b('💳 ' + escH(fo) + (v.forma ? '' : ' (ficha)'), 'background:#eef3fb;color:#1a4c8a;border:1px solid #b9cbe8', v.forma ? 'Forma de pago de la factura' : 'La factura no lleva forma de pago; esta es la de la ficha del cliente');
  if (v.origen_ped) h += b('🏪 ' + escH(v.origen_ped) + (v.pedidos ? ' · ' + escH(v.pedidos) : ''), 'background:#f1ecfa;color:#4a2a85;border:1px solid #cdbbef', 'De dónde salió el pedido');
  else if (v.pedidos) h += ` <small class="muted">${escH(v.pedidos)}</small>`;
  return h;
}
function vdPinta() {
  const L = $('#ve-l'), hoy = VD.hoy, f = d => d ? d.split('-').reverse().join('/') : '';
  const todas = VD.vencimientos.filter(v => /invoice|refund/.test(v.tipo_doc || ''));
  const emps = VD.empresas.filter(e => todas.some(v => v.empresa === e.id));
  if (VD_EMP !== 'all' && !emps.some(e => e.id === VD_EMP)) VD_EMP = 'all';
  const ls = todas.filter(v => VD_EMP === 'all' || v.empresa === VD_EMP).sort((a, b) => (a.vence || '').localeCompare(b.vence || ''));
  const vivas = ls.filter(v => !v.oculta), tot = x => x.reduce((a, v) => a + v.importe, 0);
  const enPrev = vivas.filter(v => v.prevista);
  const dias = d => d ? Math.round((new Date(hoy) - new Date(d)) / 864e5) : '';
  const fila = v => `<tr data-id="${v.id}" style="${v.oculta ? 'opacity:.5' : ''}">
      <td>${v.oculta ? '' : `<input type="checkbox" class="vd-ck" ${VD_MARC.has(v.id) ? 'checked' : ''}>`}</td>
      <td>${f(v.vence)}</td><td style="color:#b00020;font-weight:700">${dias(v.vence)}</td><td><small>${escH(v.empresa_n)}</small></td>
      <td style="text-align:left">${VD_CLI ? '' : `<b>${escH(v.tercero)}</b>${veMarcas(v)}<br>`}${v.oculta ? '<small style="font-weight:700">🙈 ESCONDIDA</small> ' : ''}<small class="${VD_CLI ? '' : 'muted'}">${escH(v.concepto)}</small>${vdForma(v)}${VD_CLI ? veRecl(v.reclamada) : ''} <a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/account.move/${v.move_id}">abrir ↗</a></td>
      <td style="text-align:right;font-weight:700">${eur(v.importe)}</td>
      <td style="text-align:left;white-space:nowrap">${v.oculta ? '' : `<input type="date" class="vd-f" value="${v.prevista || ''}" style="width:135px"> <button class="btn vd-p">${v.prevista ? 'Cambiar' : '📊 Meter'}</button>${v.prevista ? '<br><button class="lnk vd-q">quitar de la previsión</button>' : ''}`}</td>
      <td style="text-align:left;white-space:nowrap">${v.oculta ? '<button class="lnk" data-g="oc">👁 volver a enseñar</button>'
        : `${VD_CLI || v.no_reclamar ? '' : '<button class="lnk" data-g="rec" style="color:#1a73e8;font-weight:700">✉️ reclamar</button><br>'}${VD_CLI ? '' : `<button class="lnk" data-g="nr" style="color:#6a1b9a">${v.no_reclamar ? '✅ quitar NO RECLAMAR' : '🚫 no reclamar'}</button><br>`}<button class="lnk" data-g="oc">🙈 esconder (no se cobrará)</button>`}</td></tr>`;
  const cab = `<thead><tr><th></th><th>Vence</th><th>Días</th><th>Empresa</th><th style="text-align:left">${VD_CLI ? 'Factura' : 'Cliente / factura'}</th><th style="text-align:right">Importe</th><th style="text-align:left">Previsión</th><th style="text-align:left">Acciones</th></tr></thead>`;
  let cuerpo;
  if (VD_CLI) {
    const g = new Map(); ls.forEach(v => { const k = v.partner_id || v.tercero; if (!g.has(k)) g.set(k, []); g.get(k).push(v); });
    const grupos = [...g.entries()].map(([k, x]) => ({ k, x, t: tot(x.filter(v => !v.oculta)) })).sort((a, b) => b.t - a.t);
    cuerpo = grupos.map(({ k, x, t }, gi) => { const v0 = x[0], vv = x.filter(v => !v.oculta), mas = x.reduce((a, v) => v.vence < a ? v.vence : a, '9999');
      return `<div class="card vd-cli" data-k="${escH(String(k))}" style="padding:10px 12px;margin-bottom:10px;${v0.no_reclamar ? 'border-left:4px solid #6a1b9a' : 'border-left:4px solid #b00020'}">
        <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center">
          <label style="font-weight:700;font-size:1.05em"><input type="checkbox" class="vd-all"> ${escH(v0.tercero)}</label>${v0.no_reclamar ? ' <small style="color:#6a1b9a;font-weight:700">🚫 NO RECLAMAR</small>' : ''}${(() => { const rs = x.map(v => v.reclamada).filter(Boolean); return rs.length ? veRecl({ ultima: Math.max(...rs.map(r => r.ultima)), veces: Math.max(...rs.map(r => r.veces)) }) : ''; })()}
          <span class="muted">${vv.length} factura${vv.length === 1 ? '' : 's'} · la más antigua de hace <b style="color:#b00020">${dias(mas)} días</b></span>
          <b style="margin-left:auto;font-size:1.1em;color:#b00020">${eur(t)}</b></div>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:flex-start;margin:6px 0">
          ${v0.no_reclamar ? '' : `<button class="ac-go vd-rec">✉️ Reclamar las marcadas (<span class="vd-n">0</span>)</button>`}
          <button class="lnk vd-nr" style="color:#6a1b9a">${v0.no_reclamar ? '✅ quitar NO RECLAMAR' : '🚫 no reclamar a este cliente'}</button>
          <div class="vd-tar" data-k="vd${gi}" style="min-width:300px;flex:1"></div></div>
        <div style="overflow:auto"><table class="tbl" style="width:100%">${cab}<tbody>${x.map(fila).join('')}</tbody></table></div></div>`; }).join('');
  } else cuerpo = `<div style="overflow:auto"><table class="tbl" style="width:100%">${cab}<tbody>${ls.map(fila).join('')}</tbody></table></div>`;
  L.innerHTML = `<div class="card" style="padding:10px 12px;margin-bottom:10px">
      <b>⚠️ Facturas de clientes vencidas antes del 20/12/2026 y todavía sin cobrar</b>
      <p class="muted" style="margin:4px 0 8px">Marca las facturas que debe cada cliente y <b>✉️ Reclamar las marcadas</b>: le llega <b>un solo correo</b> con todas las facturas adjuntas y la lista de lo pendiente. También puedes <b>meter en la previsión</b> la fecha en que crees que pagará, <b>esconder</b> lo que no se va a cobrar, o mandar una <b>📝 tarea</b> a alguien del equipo.</p>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center">
        ${emps.length > 1 ? [{ id: 'all', nombre: 'Todas' }, ...emps].map(e => `<button class="btn vd-e" data-e="${e.id}" style="${String(e.id) === String(VD_EMP) ? 'outline:3px solid #f39c12' : 'opacity:.75'}">${escH(e.nombre)} <small>${eur(tot(todas.filter(v => !v.oculta && (e.id === 'all' || v.empresa === e.id))))}</small></button>`).join('') : ''}
        <label style="margin-left:auto"><input type="checkbox" id="vd-cli" ${VD_CLI ? 'checked' : ''}> 👥 agrupar por cliente</label>
        <label><input type="checkbox" id="vd-oc" ${VD_OC ? 'checked' : ''}> 🙈 ver también las escondidas</label></div>
      <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:8px;padding-top:8px;border-top:1px solid #eee">
        <b>Marcadas: <span id="vd-tn">0</span></b> <span class="muted" id="vd-tt"></span>
        <button class="btn" id="vd-mt">☑ marcar todas las de la lista</button><button class="btn" id="vd-dm">☐ desmarcar todas</button>
        <button class="ac-go" id="vd-pdf">🖨️ Relación en PDF de las marcadas</button></div></div>
    <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:10px;margin-bottom:10px">
      <div class="card" style="padding:10px 12px"><small class="muted">Vencido sin cobrar</small><div style="font-size:22px;font-weight:700;color:#b00020">${eur(tot(vivas))}</div><small class="muted">${vivas.length} facturas</small></div>
      <div class="card" style="padding:10px 12px"><small class="muted">Metido en la previsión</small><div style="font-size:22px;font-weight:700;color:#1e8e3e">${eur(tot(enPrev))}</div><small class="muted">${enPrev.length} facturas</small></div>
      <div class="card" style="padding:10px 12px"><small class="muted">Sin fecha de cobro</small><div style="font-size:22px;font-weight:700">${eur(tot(vivas) - tot(enPrev))}</div></div></div>
    ${!ls.length ? '<p class="empty">No hay facturas vencidas anteriores sin cobrar 🎉</p>' : cuerpo}`;
  L.querySelectorAll('.vd-e').forEach(b => b.onclick = () => { VD_EMP = b.dataset.e === 'all' ? 'all' : +b.dataset.e; vdPinta(); });
  $('#vd-oc').onchange = e => { VD_OC = e.target.checked; vdOpen(); };
  $('#vd-cli').onchange = e => { VD_CLI = e.target.checked; vdPinta(); };
  const de = b => ls.find(v => v.id === b.closest('tr').dataset.id);
  L.querySelectorAll('tr [data-g]').forEach(b => b.onclick = () => veGestion(b.dataset.g, de(b), null, vdOpen));
  L.querySelectorAll('.vd-p').forEach(b => b.onclick = async () => { const v = de(b), fe = b.closest('tr').querySelector('.vd-f').value;
    if (!fe) return alertBox('Pon la fecha en que crees que la van a pagar');
    try { await jpost(`/api/vencimientos/odoo/${v.aml_id}`, { nota: v.nota || '', fecha_prevista: fe }); vdOpen(); } catch (e) { alertBox(e.message); } });
  L.querySelectorAll('.vd-q').forEach(b => b.onclick = async () => { const v = de(b);
    try { await jpost(`/api/vencimientos/odoo/${v.aml_id}`, { nota: v.nota || '', fecha_prevista: null }); vdOpen(); } catch (e) { alertBox(e.message); } });
  // marcar facturas
  const cuenta = blk => { const n = [...blk.querySelectorAll('.vd-ck')].filter(c => c.checked).length; const s = blk.querySelector('.vd-n'); if (s) s.textContent = n;
    const a = blk.querySelector('.vd-all'); if (a) { const cs = blk.querySelectorAll('.vd-ck'); a.checked = cs.length && n === cs.length; } };
  const totM = () => { const sel = ls.filter(v => VD_MARC.has(v.id)); $('#vd-tn').textContent = sel.length; $('#vd-tt').textContent = sel.length ? '· ' + eur(tot(sel)) + ' · ' + new Set(sel.map(v => v.partner_id || v.tercero)).size + ' clientes' : ''; };
  totM();
  L.addEventListener('change', e => { if (e.target.matches('.vd-ck, .vd-all')) totM(); });
  $('#vd-mt').onclick = () => { ls.filter(v => !v.oculta).forEach(v => VD_MARC.add(v.id)); vdPinta(); };
  $('#vd-dm').onclick = () => { VD_MARC.clear(); vdPinta(); };
  $('#vd-pdf').onclick = () => vdRelacion(ls.filter(v => VD_MARC.has(v.id)));
  L.querySelectorAll('.vd-ck').forEach(c => c.onchange = () => { const id = c.closest('tr').dataset.id; c.checked ? VD_MARC.add(id) : VD_MARC.delete(id); const b = c.closest('.vd-cli'); if (b) cuenta(b); });
  L.querySelectorAll('.vd-cli').forEach(blk => {
    const xs = ls.filter(v => String(v.partner_id || v.tercero) === blk.dataset.k), v0 = xs[0];
    cuenta(blk);
    blk.querySelector('.vd-all').onchange = e => { blk.querySelectorAll('.vd-ck').forEach(c => { c.checked = e.target.checked; const id = c.closest('tr').dataset.id; c.checked ? VD_MARC.add(id) : VD_MARC.delete(id); }); cuenta(blk); };
    blk.querySelector('.vd-nr').onclick = () => veGestion('nr', v0, null, vdOpen);
    const rb = blk.querySelector('.vd-rec');
    if (rb) rb.onclick = async () => {
      const sel = xs.filter(v => !v.oculta && VD_MARC.has(v.id));
      if (!sel.length) return alertBox('Marca primero las facturas que quieres reclamar');
      const nEmp = new Set(sel.map(v => v.empresa)).size;
      if (!confirm(`¿Mandar a ${v0.tercero} UN correo reclamando ${sel.length} factura${sel.length === 1 ? '' : 's'} por ${eur(tot(sel))}, con las facturas adjuntas y la cuenta para transferir?\n\n${sel.map(v => '· ' + String(v.concepto).split(' · ')[0] + '  ' + eur(v.importe)).join('\n')}` + (nEmp > 1 ? `\n\nOjo: son de ${nEmp} empresas distintas, así que saldrán ${nEmp} correos (uno por empresa, cada uno con su cuenta).` : ''))) return;
      rb.disabled = true; rb.textContent = 'Enviando…';
      try { const r = await jpost('/api/prevision/reclamar', { move_ids: sel.map(v => v.move_id) });
        sel.forEach(v => VD_MARC.delete(v.id));
        alertBox(`✅ Reclamación enviada a ${r.email}: ` + r.envios.map(e => `${e.empresa}, ${e.facturas} factura(s) por ${eur(e.total)}${e.adjuntos < e.facturas ? ` (ojo: solo ${e.adjuntos} PDF adjuntos)` : ''}`).join(' · ')); vdOpen(); }
      catch (e) { alertBox(e.message); rb.disabled = false; rb.innerHTML = '✉️ Reclamar las marcadas (<span class="vd-n">0</span>)'; cuenta(blk); } };
    if (typeof tareaRapida === 'function') { const vv = xs.filter(v => !v.oculta);
      tareaRapida(blk.querySelector('.vd-tar'), `${v0.tercero} debe ${eur(tot(vv))} en facturas vencidas (${vv.map(v => String(v.concepto).split(' · ')[0]).join(', ')}):\n`, '', v0.partner_id ? 'cli:' + v0.partner_id : ''); }
  });
}

// Relación en papel de las facturas vencidas marcadas, por cliente, para hacer el seguimiento a mano (se imprime o se guarda en PDF)
function vdRelacion(sel) {
  if (!sel.length) return alertBox('Marca primero las facturas que quieres en la relación (el check de delante, o el del nombre del cliente para todas las suyas)');
  const f = d => d ? d.split('-').reverse().join('/') : '', hoy = VD.hoy, dias = d => d ? Math.round((new Date(hoy) - new Date(d)) / 864e5) : '';
  const g = new Map(); sel.forEach(v => { const k = v.partner_id || v.tercero; if (!g.has(k)) g.set(k, []); g.get(k).push(v); });
  const grupos = [...g.values()].map(x => ({ x: x.sort((a, b) => (a.vence || '').localeCompare(b.vence || '')), t: x.reduce((a, v) => a + v.importe, 0) })).sort((a, b) => b.t - a.t);
  const total = sel.reduce((a, v) => a + v.importe, 0);
  const html = `<!DOCTYPE html><html><head><meta charset="utf-8"><title>Relación facturas vencidas ${f(hoy)}</title><style>
    body{font:11px Arial,sans-serif;margin:14mm;color:#111}h1{font-size:16px;margin:0}.sub{color:#555;margin:2px 0 10px}
    .cli{break-inside:avoid;margin:0 0 10px;border:1px solid #999;border-radius:4px;padding:6px 8px}
    .ch{display:flex;justify-content:space-between;font-weight:bold;font-size:12px;border-bottom:1px solid #ccc;padding-bottom:3px;margin-bottom:3px}
    table{width:100%;border-collapse:collapse}td,th{padding:2px 4px;text-align:left;vertical-align:top}th{font-size:10px;color:#555;border-bottom:1px solid #ddd}
    .r{text-align:right}.seg{border-bottom:1px dotted #888;height:16px}.box{display:inline-block;width:10px;height:10px;border:1px solid #333;margin-right:3px}
    .tot{font-size:13px;font-weight:bold;text-align:right;margin-top:8px}@page{size:A4;margin:0}</style></head><body>
    <h1>Relación de facturas vencidas sin cobrar</h1><div class="sub">Sacada el ${f(hoy)} · ${sel.length} facturas · ${grupos.length} clientes · total ${eur(total)}</div>
    ${grupos.map(({ x, t }) => { const v0 = x[0]; return `<div class="cli"><div class="ch"><span>${escH(v0.tercero)}${v0.no_reclamar ? ' · NO RECLAMAR' : ''}</span><span>${eur(t)}</span></div>
      <table><tr><th></th><th>Factura</th><th>Empresa</th><th>Vence</th><th class="r">Días</th><th class="r">Importe</th><th>Reclamada</th><th style="width:30%">Seguimiento</th></tr>
      ${x.map(v => `<tr><td><span class="box"></span></td><td>${escH(String(v.concepto).split(' · ')[0])}</td><td>${escH(v.empresa_n)}</td><td>${f(v.vence)}</td><td class="r">${dias(v.vence)}</td>
        <td class="r"><b>${eur(v.importe)}</b></td><td>${v.reclamada ? '<b style="color:#d93025">RECLAMADA ' + new Date(v.reclamada.ultima * 1000).toLocaleDateString('es-ES') + (v.reclamada.veces > 1 ? ' · ' + v.reclamada.veces + '×' : '') + '</b>' : ''}${v.prevista ? '<br>prev. ' + f(v.prevista) : ''}</td><td><div class="seg"></div></td></tr>`).join('')}</table>
      <div style="margin-top:4px">Notas: <span style="display:inline-block;width:85%;border-bottom:1px dotted #888">&nbsp;</span></div></div>`; }).join('')}
    <div class="tot">Total: ${eur(total)}</div><script>setTimeout(() => print(), 300)<\/script></body></html>`;
  const w = window.open('', '_blank'); if (!w) return alertBox('El navegador ha bloqueado la ventana: permite las ventanas emergentes del panel');
  w.document.write(html); w.document.close();
}
