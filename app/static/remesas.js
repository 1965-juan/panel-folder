/* ---------- Remesas SEPA: recibos que se cobran por banco ---------- */
let RM = null, RM_E = 1, RM_TODOS = false, RM_Q = false, RM_SEL = new Set();
function rmFinMes() { const d = new Date(); return new Date(d.getFullYear(), d.getMonth() + 1, 0, 12).toISOString().slice(0, 10); }
async function rmOpen() {
  const B = $('#rm'); B.innerHTML = '<p class="muted">Buscando recibos…</p>';
  try { RM = await api(`/api/remesas?empresa=${RM_E}&todos=${RM_TODOS ? 1 : 0}&quitados=${RM_Q ? 1 : 0}`); } catch (e) { B.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  const vivos = new Set(RM.recibos.map(r => r.move_id)); RM_SEL = new Set([...RM_SEL].filter(i => vivos.has(i)));
  rmPinta();
}
function rmPinta() {
  const B = $('#rm'), R = RM.recibos, q = ($('#rm-q') || {}).value || '';
  const fil = R.filter(r => !q || (r.cliente + ' ' + r.factura + ' ' + r.origen).toLowerCase().includes(q.toLowerCase()));
  const sel = R.filter(r => RM_SEL.has(r.move_id)), tot = sel.reduce((s, r) => s + r.importe, 0);
  const sinSepa = R.filter(r => r.sepa !== 'ok').length;
  const fc = ($('#rm-fc') || {}).value || rmFinMes(), cu = +(($('#rm-cu') || {}).value || RM.cuenta_def || 0);
  B.innerHTML = `<div class="fa-bar" style="flex-wrap:wrap;gap:10px;align-items:center">
      <label>Empresa <select id="rm-e">${RM.empresas.map(e => `<option value="${e.id}" ${e.id === RM_E ? 'selected' : ''}>${escH(e.nombre)}</option>`).join('')}</select></label>
      <label><input type="checkbox" id="rm-todos" ${RM_TODOS ? 'checked' : ''}> ver también los que no son de banco</label>
      <label><input type="checkbox" id="rm-vq" ${RM_Q ? 'checked' : ''}> ver los quitados${RM.n_quitados ? ` (${RM.n_quitados})` : ''}</label>
      <input id="rm-q" type="search" placeholder="Buscar cliente o factura…" value="${escH(q)}" style="width:200px">
      <span class="muted" style="margin-left:auto">${R.length} recibos · ${eur(R.reduce((s, r) => s + r.importe, 0))}${sinSepa ? ` · <b style="color:#b00020">${sinSepa} sin SEPA válido</b>` : ''}</span></div>
    <div class="card" style="padding:10px 14px;margin:10px 0;display:flex;flex-wrap:wrap;gap:12px;align-items:center;border-left:5px solid #4A2991;border-radius:0">
      <label><input type="checkbox" id="rm-all"> marcar todas (con SEPA)</label>
      <label>Fecha de cobro <input type="date" id="rm-fc" value="${fc}"></label>
      <label>Cuenta <select id="rm-cu">${RM.cuentas.map(c => `<option value="${c.id}" ${c.id === (cu || RM.cuenta_def) ? 'selected' : ''}>${escH(c.nombre)}${c.iban ? ' · …' + escH(c.iban.replace(/\s/g, '').slice(-4)) : ''}</option>`).join('')}</select></label>
      <button class="ac-go" id="rm-go" ${sel.length && !RM_Q ? '' : 'disabled'}>🏦 Remesar ${sel.length} recibo${sel.length === 1 ? '' : 's'} · ${eur(tot)} y generar fichero</button>
      <button class="lnk" id="rm-qm">${RM_Q ? '↩ volver a poner las marcadas' : '✕ quitar las marcadas de la lista'}</button>
      <span style="display:flex;gap:6px;align-items:center;background:#fff8e6;border-radius:8px;padding:4px 8px">📅 <b>Cambiar vencimiento de las marcadas</b> a <input type="date" id="rm-nv"><button class="btn" id="rm-nvb" ${sel.length ? '' : 'disabled'}>Cambiar ${sel.length || ''}</button></span>
      <span id="rm-fds" class="muted"></span></div>
    <table class="co-t rm-t" style="text-align:left"><thead><tr><th></th><th>Factura</th><th>Cliente</th><th>Fecha factura</th><th>Vencimiento</th><th class="num">Importe</th><th>SEPA</th></tr></thead><tbody>
    ${fil.map(r => `<tr${r.vence && r.vence < RM.hoy ? ' style="background:#fff6f6"' : ''}><td><input type="checkbox" class="rm-c" data-id="${r.move_id}" ${RM_SEL.has(r.move_id) ? 'checked' : ''} ${r.sepa === 'ok' || RM_Q ? '' : 'disabled title="Sin SEPA válido"'}></td>
      <td><a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/action-account.action_move_out_invoice_type/${r.move_id}">${escH(r.factura)}</a><button class="lnk rm-x" data-id="${r.move_id}" title="${RM_Q ? 'Volver a ponerlo en la lista' : 'Quitar de la lista (no toca Odoo)'}" style="margin-left:4px">${RM_Q ? '↩' : '✕'}</button>${r.fin_mes ? '' : ' <span class="bdg" title="No tiene plazo «Fin del mes siguiente», pero el cliente tiene SEPA activo">otro plazo</span>'}</td>
      <td style="text-align:left">${escH(r.cliente)}</td>
      <td><input type="date" class="rm-f" style="width:135px" data-id="${r.move_id}" value="${r.fecha || ''}" data-old="${r.fecha || ''}"></td>
      <td><input type="date" class="rm-v" style="width:135px" data-id="${r.move_id}" value="${r.vence || ''}" data-old="${r.vence || ''}"></td>
      <td class="num"><b>${eur(r.importe)}</b>${r.total && Math.abs(r.total - r.importe) > 0.01 ? `<br><small class="muted">de ${eur(r.total)}</small>` : ''}</td>
      <td>${r.sepa === 'ok' ? '<span class="bdg b-ok">✓ SEPA</span>' : `<span class="bdg b-warn">${escH(r.motivo)}</span><br><button class="lnk rm-pide" data-c="${r.cliente_id}" data-m="${escH(r.email)}" data-n="${escH(r.cliente)}">✉️ pedir SEPA</button> · <button class="lnk rm-firm" data-c="${r.cliente_id}" data-n="${escH(r.cliente)}">✔ ya lo tengo firmado</button>`}</td></tr>`).join('') || '<tr><td colspan="7" class="muted">No hay recibos pendientes de cobrar por banco 👍</td></tr>'}
    </tbody></table>
    <div id="rm-res"></div>
    ${RM.remesas.length ? `<h3 style="margin-top:18px">Remesas hechas desde el panel</h3><table class="co-t"><tbody>${RM.remesas.map(x => `<tr><td><b>${escH(x.nombre)}</b></td><td>cobro ${fdate(x.fecha)}</td><td>${escH(x.cuenta)}</td><td>${x.n} recibos</td><td class="num"><b>${eur(x.importe)}</b></td>
      <td>${x.cobrada ? '<span class="bdg b-ok">cobrada</span>' : '<span class="bdg">pendiente de cobro</span>'}</td><td><a class="lnk" href="/api/remesas/fichero/${x.batch_id}">⬇️ fichero</a> · <a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/account.batch.payment/${x.batch_id}">abrir en Odoo</a></td></tr>`).join('')}</tbody></table>` : ''}`;
  $('#rm-e').onchange = e => { RM_E = +e.target.value; RM_SEL.clear(); rmOpen(); };
  $('#rm-todos').onchange = e => { RM_TODOS = e.target.checked; rmOpen(); };
  $('#rm-vq').onchange = e => { RM_Q = e.target.checked; RM_SEL.clear(); rmOpen(); };
  const quitar = async ids => { try { await jpost('/api/remesas/quitar', { ids, volver: RM_Q }); ids.forEach(i => RM_SEL.delete(i)); rmOpen(); } catch (e) { alertBox(e.message); } };
  B.querySelectorAll('.rm-x').forEach(b => b.onclick = () => quitar([+b.dataset.id]));
  $('#rm-qm').onclick = () => { if (!RM_SEL.size) return alertBox('Marca algún recibo'); quitar([...RM_SEL]); };
  let t; $('#rm-q').oninput = () => { clearTimeout(t); t = setTimeout(() => { const p = $('#rm-q').selectionStart; rmPinta(); $('#rm-q').focus(); $('#rm-q').setSelectionRange(p, p); }, 300); };
  $('#rm-all').onchange = e => { fil.filter(r => r.sepa === 'ok' || RM_Q).forEach(r => e.target.checked ? RM_SEL.add(r.move_id) : RM_SEL.delete(r.move_id)); rmPinta(); };
  B.querySelectorAll('.rm-c').forEach(c => c.onchange = () => { c.checked ? RM_SEL.add(+c.dataset.id) : RM_SEL.delete(+c.dataset.id); rmPinta(); });
  const cambiar = async (ids, campo, val, aviso) => {
    if (aviso && !confirm(aviso)) return false;
    try { const r = await jpost('/api/remesas/fechas', { empresa: RM_E, ids, [campo]: val }); if (r.errores.length) alertBox(r.errores.join('\n')); else alertBox(`✅ ${r.ok.length} cambiada${r.ok.length === 1 ? '' : 's'}`); await rmOpen(); return true; }
    catch (e) { alertBox(e.message); return false; }
  };
  B.querySelectorAll('.rm-v').forEach(i => i.onchange = async () => { if (!i.value) return; if (!(await cambiar([+i.dataset.id], 'vence', i.value))) i.value = i.dataset.old; });
  B.querySelectorAll('.rm-f').forEach(i => i.onchange = async () => {
    if (!i.value) return;
    if (!(await cambiar([+i.dataset.id], 'fecha', i.value, 'Cambiar la fecha de una factura ya contabilizada: se pasa a borrador, se cambia la fecha y se vuelve a contabilizar (mantiene el número). El vencimiento se recalcula con su plazo. ¿Seguro?'))) i.value = i.dataset.old;
  });
  $('#rm-nvb').onclick = () => { const v = $('#rm-nv').value; if (!RM_SEL.size) return alertBox('Marca algún recibo'); if (!v) return alertBox('Elige la fecha de vencimiento'); cambiar([...RM_SEL], 'vence', v, `¿Poner vencimiento ${fdate(v)} a ${RM_SEL.size} recibo(s)?`); };
  B.querySelectorAll('.rm-pide').forEach(b => b.onclick = async () => {
    const para = prompt(`Pedir la orden SEPA a ${b.dataset.n}. Se le envía un email desde info@ con la orden para firmar y el IBAN.\n\nEmail del cliente:`, b.dataset.m || ''); if (!para) return;
    try { await jpost(`/api/clientes/${b.dataset.c}/pedir_datos?company=${RM_E}`, { para }); alertBox('✉️ Pedido. Cuando la devuelva firmada, pulsa «ya lo tengo firmado».'); rmOpen(); } catch (e) { alertBox(e.message); }
  });
  B.querySelectorAll('.rm-firm').forEach(b => b.onclick = async () => {
    const iban = prompt(`SEPA firmado de ${b.dataset.n}.\nIBAN de la orden firmada (vacío = el que ya tiene en su ficha):`, ''); if (iban === null) return;
    const fecha = prompt('Fecha de la firma (AAAA-MM-DD), vacío = hoy:', ''); if (fecha === null) return;
    try { await jpost(`/api/clientes/${b.dataset.c}/sepa_firmado?company=${RM_E}`, { iban, fecha }); alertBox('✅ Mandato SEPA activado'); rmOpen(); } catch (e) { alertBox(e.message); }
  });
  // aviso de fin de semana: el banco no carga en sábado ni domingo
  const finde = v => { if (!v) return ''; const d = new Date(v + 'T12:00'), w = d.getDay(); if (w && w !== 6) return '';
    const l = new Date(d); l.setDate(d.getDate() + (w === 6 ? 2 : 1)); return `⚠️ el ${v.slice(8, 10)}/${v.slice(5, 7)} es ${w ? 'sábado' : 'domingo'}: mejor el lunes ${l.toLocaleDateString('es-ES', { day: '2-digit', month: '2-digit' })}`; };
  const avisoF = () => { const a = [finde(($('#rm-fc') || {}).value), finde(($('#rm-nv') || {}).value)].filter(Boolean); $('#rm-fds').innerHTML = a.length ? `<b style="color:#b00020">${a.join(' · ')}</b>` : ''; };
  ['#rm-fc', '#rm-nv'].forEach(k => { const x = $(k); if (x) x.addEventListener('change', avisoF); }); avisoF();
  $('#rm-go').onclick = async () => {
    const fcv = $('#rm-fc').value, cuv = +$('#rm-cu').value, cn = (RM.cuentas.find(c => c.id === cuv) || {}).nombre || '';
    if (!fcv) return alertBox('Elige la fecha de cobro');
    if (!confirm(`Remesar ${sel.length} recibo(s) por ${eur(tot)}\nCobro el ${fdate(fcv)} en ${cn}.\n\nSe crean los cobros SEPA y la remesa en Odoo, se genera el fichero para el banco y se apunta el cobro en Vencimientos. ¿Seguro?`)) return;
    const bt = $('#rm-go'); bt.disabled = true; bt.textContent = 'Generando remesa…';
    try {
      const r = await jpost('/api/remesas/generar', { empresa: RM_E, ids: [...RM_SEL], fecha: fcv, cuenta: cuv });
      RM_SEL.clear(); await rmOpen();
      $('#rm-res').innerHTML = `<p class="pc-aviso">✅ Remesa <b>${escH(r.nombre)}</b>: ${r.n} recibos por <b>${eur(r.importe)}</b>, cobro ${fdate(fcv)}. ${r.fichero ? `<a class="lnk" href="/api/remesas/fichero/${r.batch_id}">⬇️ Descargar fichero ${escH(r.fichero)}</a> y súbelo a CaixaBank.` : ''} ${r.aviso ? '<br>⚠️ ' + escH(r.aviso) : ''}<br>Apuntado en Vencimientos como cobro de ese día.</p>`;
    } catch (e) { alertBox(e.message); bt.disabled = false; bt.textContent = '🏦 Remesar'; }
  };
}
