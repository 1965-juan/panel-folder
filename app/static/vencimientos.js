/* ---------- Vencimientos: pagos y cobros por empresa ---------- */
let VE_T = 'pagos', VE = null;
document.querySelectorAll('.ve-tabs button[data-t]').forEach(b => b.onclick = () => { VE_T = b.dataset.t; document.querySelectorAll('.ve-tabs button[data-t]').forEach(x => x.classList.toggle('on', x === b)); veOpen(); });
$('#ve-hasta').onchange = () => veOpen(); $('#ve-pag').onchange = () => veOpen(); $('#ve-sue').onchange = () => vePinta();
const veFecha = d => { const x = new Date(); x.setDate(x.getDate() + d); return x.toISOString().slice(0, 10); };
async function veOpen() {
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
        <td><span class="bdg">${escH(v.empresa_n)}</span></td><td><b>${escH(v.tercero)}</b><br><small>${escH(v.concepto)}</small>${v.nota ? `<br><small class="muted">📝 ${escH(v.nota)}</small>` : ''}</td>
        <td class="num"><b>${eur(v.importe)}</b></td>
        <td>${v.origen === 'manual' ? `<span class="bdg b-warn">a mano</span>` : `<span class="bdg">${escH(v.forma || 'Odoo')}</span>`}</td>
        <td class="ve-ac">${v.origen === 'manual'
          ? `<button class="lnk" data-a="pagado">${v.pagado ? '↩ no pagado' : '✓ pagado'}</button><button class="lnk" data-a="editar">editar</button><button class="lnk" data-a="duplicar" title="Crear otro igual (cambias la fecha o el importe)">⧉ duplicar</button><button class="lnk del" data-a="borrar">borrar</button>`
          : `<a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/action-account.action_move_${VE_T === 'pagos' ? 'in' : 'out'}_invoice_type/${v.move_id}">abrir</a><button class="lnk" data-a="nota">nota / fecha prevista</button>`}</td></tr>`).join('')}</tbody></table></div>`; }).join(''); };
  const porEmp = VE_EMP === 'all' && emps.length > 1;
  $('#ve-l').innerHTML = !L.length ? `<p class="empty">No hay vencimientos ${pal} en este periodo</p>`
    : porEmp ? emps.map(e => { const Le = L.filter(v => v.empresa === e.id); if (!Le.length) return `<div class="ve-emp-b"><h3 class="ve-emp-h">🏢 ${escH(e.nombre)} <span>0,00 €</span></h3><p class="muted">Sin vencimientos en este periodo</p></div>`;
        return `<div class="ve-emp-b"><h3 class="ve-emp-h">🏢 ${escH(e.nombre)} <span>${eur(Le.reduce((a, v) => a + (v.pagado ? 0 : v.importe), 0))}</span></h3>${bloque(Le)}</div>`; }).join('')
    : bloque(L);
  $('#ve-l').querySelectorAll('[data-a]').forEach(b => b.onclick = () => veAccion(b.dataset.a, L.find(v => v.id === b.closest('tr').dataset.id)));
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
