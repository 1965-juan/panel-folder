/* ---------- FACe: facturas a la Administración (XML Facturae firmado para subir al portal) ---------- */
let FCE = { clientes: [], facturas: [] }, FCE_T = 'P';
async function faceOpen() {
  const B = $('#fc'); B.innerHTML = '<p class="muted">Cargando…</p>';
  try { FCE = await api('/api/face?todas=1'); } catch (e) { B.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  fcPinta();
}
function fcPinta() {
  const B = $('#fc');
  const pend = FCE.facturas.filter(f => !f.subida), sub = FCE.facturas.filter(f => f.subida);
  const l = FCE_T === 'P' ? pend : sub;
  const COB = { paid: '✅ cobrada', in_payment: '⏳ en pago', not_paid: 'sin cobrar', partial: 'parcial', reversed: 'abonada' };
  B.innerHTML = `<p class="muted" style="margin:4px 0 10px">Facturas de clientes de la Administración (colegios, ayuntamientos, Generalitat, Guardia Civil…). Se suben a <a class="lnk" href="https://face.gob.es/es/facturas" target="_blank" rel="noopener">face.gob.es</a> con el <b>XML Facturae firmado</b>: descárgalo aquí, súbelo en el portal y apunta el nº de registro que te da.</p>
    <div class="wa-tabs sg-tabs"><button data-t="P" class="${FCE_T === 'P' ? 'on' : ''}">📤 Por subir <b>${pend.length}</b></button><button data-t="S" class="${FCE_T === 'S' ? 'on' : ''}">✅ Subidas <b>${sub.length}</b></button></div>
    ${l.length ? `<table class="co-t"><thead><tr><th>Factura</th><th>Cliente</th><th>Empresa</th><th>Fecha</th><th class="num">Total</th><th>Cobro</th><th></th></tr></thead><tbody>
      ${l.map(f => `<tr><td><b>${escH(f.factura)}</b>${f.abono ? ' <small>ABONO</small>' : ''}</td><td>${escH(f.cliente)}</td><td><small>${escH(f.empresa)}</small></td><td>${coDateFc(f.fecha)}</td>
        <td class="num">${eur(f.total)}</td><td><small>${COB[f.cobro] || f.cobro}</small></td>
        <td style="white-space:nowrap"><a class="lnk" href="/api/face/xml/${f.id}" title="${f.xml ? 'XML Facturae firmado' : 'Se genera ahora con el certificado de la empresa'}">⬇️ XML${f.xml ? '' : ' (generar)'}</a>
          ${f.subida ? ` · <small>subida${f.subida.registro ? ' · reg. ' + escH(f.subida.registro) : ''} · ${escH(f.subida.usuario)}</small> <button class="lnk" data-d="${f.id}">↩</button>`
                     : ` · <button class="lnk" data-s="${f.id}">✓ Subida a FACe</button>`}</td></tr>`).join('')}</tbody></table>`
      : `<p class="empty">${FCE_T === 'P' ? 'Nada por subir 👍' : 'Nada aquí'}</p>`}
    <details class="card" style="padding:10px 14px;margin-top:16px"><summary><b>🏛 Clientes FACe (${FCE.clientes.length})</b> · los que llevan códigos DIR3</summary>
      <table class="co-t" style="margin-top:6px"><thead><tr><th>Cliente</th><th>Oficina contable</th><th>Órgano gestor</th><th>Unidad tramitadora</th></tr></thead><tbody>
      ${FCE.clientes.map(c => `<tr><td>${escH(c.nombre)}</td><td>${escH(c.codigos['Oficina contable'] || '—')}</td><td>${escH(c.codigos['Órgano gestor'] || '—')}</td><td>${escH(c.codigos['Unidad tramitadora'] || '—')}</td></tr>`).join('')}</tbody></table>
      <h4 style="margin:12px 0 4px">Marcar otro cliente como FACe</h4>
      <p class="muted" style="margin:0 0 6px">Los tres códigos DIR3 los da el cliente (suelen venir en su pedido o se buscan en el directorio DIR3 por su nombre).</p>
      <div class="tb-barra"><input id="fc-q" type="search" placeholder="Buscar cliente (nombre o NIF)" style="flex:1"><select id="fc-cli"></select></div>
      <div class="tb-barra"><input id="fc-o" placeholder="Oficina contable" style="width:150px"><input id="fc-g" placeholder="Órgano gestor" style="width:150px"><input id="fc-u" placeholder="Unidad tramitadora" style="width:150px">
        <button class="ac-go" id="fc-alta">Guardar</button></div>
    </details>`;
  B.querySelectorAll('[data-t]').forEach(b => b.onclick = () => { FCE_T = b.dataset.t; fcPinta(); });
  B.querySelectorAll('[data-s]').forEach(b => b.onclick = async () => {
    const reg = prompt('Nº de registro que te ha dado FACe (puedes dejarlo vacío):', ''); if (reg === null) return;
    try { await jpost('/api/face/subida', { move_id: +b.dataset.s, registro: reg }); faceOpen(); } catch (e) { alertBox(e.message); } });
  B.querySelectorAll('[data-d]').forEach(b => b.onclick = async () => {
    if (!confirm('¿Volver a ponerla como «por subir»?')) return;
    try { await jpost('/api/face/subida', { move_id: +b.dataset.d, deshacer: true }); faceOpen(); } catch (e) { alertBox(e.message); } });
  let t; $('#fc-q').oninput = e => { clearTimeout(t); t = setTimeout(async () => {
    let r = []; try { r = await api('/api/face/buscar_cliente?q=' + encodeURIComponent(e.target.value)); } catch (_) {}
    $('#fc-cli').innerHTML = r.map(p => `<option value="${p.id}">${escH(p.nombre)}${p.nif ? ' · ' + escH(p.nif) : ''}</option>`).join(''); }, 300); };
  $('#fc-alta').onclick = async () => {
    const pid = +$('#fc-cli').value; if (!pid) return alertBox('Busca y elige el cliente');
    try { await jpost('/api/face/cliente', { partner_id: pid, oficina: $('#fc-o').value, organo: $('#fc-g').value, unidad: $('#fc-u').value }); alertBox('Cliente marcado como FACe'); faceOpen(); }
    catch (e) { alertBox(e.message); } };
}
function coDateFc(d) { return d ? d.split('-').reverse().join('/') : ''; }
