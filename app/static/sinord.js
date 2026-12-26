/* ---------- 📄 Ventas · Sin ORD: pedidos y albaranes de Gimeno que aún no tienen la ORD, para pedirla nada más servir ---------- */
let SNO_D = null, SNO_MARC = new Set(), SNO_EM = {};
function snoLista() {
  if (!SNO_D) return [];
  const L = [...(SNO_D.albaranes || []).map(c => Object.assign({ tipo: 'Albarán' }, c)), ...(SNO_D.pedidos || []).map(c => Object.assign({ tipo: 'Pedido' }, c))];
  return L.filter(c => c.model !== 'account.move' && !c.borrador && faltaOrd(c));
}
// lo llama load() de Ventas con los datos recién leídos
function snoActualiza(d) {
  SNO_D = d;
  const n = snoLista().length, s = $('#sno-n');
  if (s) { s.textContent = n ? `(${n})` : ''; s.style.color = n ? '#ffd2d2' : ''; }
  if ($('#sno-ck') && $('#sno-ck').checked) snoPinta();
}
function snoPinta() {
  let B = $('#sno-box');
  if (!$('#sno-ck').checked) { if (B) B.remove(); return; }
  if (!B) { B = document.createElement('div'); B.id = 'sno-box'; B.className = 'card'; B.style.cssText = 'padding:12px 14px;margin:0 0 14px;border-left:5px solid #b00020;cursor:default'; $('#v-ventas').insertBefore(B, $('#v-ventas').firstChild); }
  const L = snoLista().sort((a, b) => (a.ord_reclamada ? 1 : 0) - (b.ord_reclamada ? 1 : 0) || (a.fecha || '').localeCompare(b.fecha || ''));
  [...SNO_MARC].forEach(id => { if (!L.some(c => String(c.id) === id)) SNO_MARC.delete(id); });
  const sin = L.filter(c => !c.ord_reclamada).length;
  B.innerHTML = `<div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center">
      <b style="font-size:1.05em">📄 Sin ORD · ${L.length} pedidos y albaranes de clientes que la exigen</b>
      <span class="muted">${sin} sin pedir · ${L.length - sin} ya pedidas</span>
      <span style="margin-left:auto;display:flex;gap:6px;flex-wrap:wrap">
        <button class="btn" id="sno-ms">☑ marcar las sin pedir</button><button class="btn" id="sno-dm">☐ desmarcar</button>
        <button class="ac-go" id="sno-env">✉️ Pedir la ORD a las marcadas (<span id="sno-c">0</span>)</button></span></div>
    <p class="muted" style="margin:4px 0 8px;font-size:.9em">Se manda desde info@ a quien hizo el pedido (lo puedes cambiar en cada línea) con el pedido en PDF. La primera vez, el correo de siempre («Para poder facturarlo a través de su plataforma necesitamos el número de pedido (ORD)»); si ya se había pedido, sale un recordatorio: «Aún tenemos pendiente de facturar este pedido porque todavía no hemos recibido la ORD». Las respuestas entran solas en «ORD recibidas por correo».</p>
    ${!L.length ? '<p class="empty">Todo lleva su ORD 👍</p>' : `<div style="overflow:auto"><table class="tbl" style="width:100%"><thead><tr><th></th><th>Doc.</th><th style="text-align:left">Cliente</th><th>Fecha</th><th style="text-align:right">Importe</th><th style="text-align:left">ORD</th><th style="text-align:left">Enviar a</th><th></th></tr></thead><tbody>
    ${L.map(c => `<tr data-id="${c.id}">
      <td><input type="checkbox" class="sno-ck1" ${SNO_MARC.has(String(c.id)) ? 'checked' : ''}></td>
      <td><b>${escH(c.ref)}</b><br><small class="muted">${c.tipo}${c.empresa ? ' · ' + escH(c.empresa) : ''}</small></td>
      <td style="text-align:left">${escH(c.cliente || '')}${c.entrega_a ? `<br><small style="color:#4c1d70">📍 ${escH(c.entrega_a)}</small>` : ''}</td>
      <td>${fdate(c.fecha)}</td><td style="text-align:right">${eur(c.total)}</td>
      <td style="text-align:left">${c.ord_reclamada ? `<span style="display:inline-block;background:#d93025;color:#fff;font-size:11px;font-weight:700;border-radius:10px;padding:1px 7px;white-space:nowrap">✉️ PEDIDA ${fdate(c.ord_reclamada)}</span>` : '<b style="color:#b00020">sin pedir</b>'}</td>
      <td style="text-align:left"><input class="sno-em" value="${escH(SNO_EM[c.id] || '')}" placeholder="buscando quién lo pidió…" style="width:230px"></td>
      <td><button class="lnk sno-ab">abrir</button></td></tr>`).join('')}</tbody></table></div>`}`;
  const cuenta = () => { const s = $('#sno-c'); if (s) s.textContent = SNO_MARC.size; };
  cuenta();
  const de = el => L.find(c => String(c.id) === el.closest('tr').dataset.id);
  B.querySelectorAll('.sno-ck1').forEach(k => k.onchange = () => { const id = k.closest('tr').dataset.id; k.checked ? SNO_MARC.add(id) : SNO_MARC.delete(id); cuenta(); });
  B.querySelectorAll('.sno-em').forEach(i => i.onchange = () => { SNO_EM[i.closest('tr').dataset.id] = i.value.trim(); });
  B.querySelectorAll('.sno-ab').forEach(b => b.onclick = () => openDetail(de(b)));
  $('#sno-ms').onclick = () => { L.filter(c => !c.ord_reclamada).forEach(c => SNO_MARC.add(String(c.id))); snoPinta(); };
  $('#sno-dm').onclick = () => { SNO_MARC.clear(); snoPinta(); };
  $('#sno-env').onclick = () => snoEnviar(L);
  // quién hizo el pedido: el email que Odoo marca como «quien pide» (o el primero de la ficha)
  L.forEach(async c => {
    if (SNO_EM[c.id] !== undefined) return;
    SNO_EM[c.id] = '';
    let r = []; try { r = await api(`/api/ventas/${c.id}/correos?company=${company}`); } catch (e) { }
    const buzon = x => /nealis|pdf-facturas|facturas?@|factura\./i.test(x.email || '');   // el buzón de facturas no contesta ORD
    const q = r.find(x => x.quien_pide && !buzon(x)) || r.find(x => !buzon(x));
    SNO_EM[c.id] = q ? q.email : '';
    const i = B.querySelector(`tr[data-id="${c.id}"] .sno-em`);
    if (i && !i.value) { i.value = SNO_EM[c.id]; if (!SNO_EM[c.id]) i.placeholder = 'sin email: escríbelo'; }
  });
}
async function snoEnviar(L) {
  const sel = L.filter(c => SNO_MARC.has(String(c.id)));
  if (!sel.length) return alertBox('Marca primero los pedidos o albaranes a los que pedir la ORD');
  const falta = sel.filter(c => !(SNO_EM[c.id] || '').includes('@'));
  if (falta.length) return alertBox('Falta el email en: ' + falta.map(c => c.ref).join(', '));
  if (!confirm(`¿Pedir la ORD de ${sel.length} documento(s) desde info@foldercastellon.es, con el pedido en PDF?\n(las que ya se pidieron van como recordatorio: «aún tenemos pendiente de facturar…»)\n\n${sel.map(c => `· ${c.ref} · ${c.cliente} → ${SNO_EM[c.id]}${c.ord_reclamada ? '  [recordatorio]' : ''}`).join('\n')}`)) return;
  const b = $('#sno-env'); b.disabled = true;
  const ok = [], mal = [];
  for (const c of sel) {
    b.textContent = `Enviando ${ok.length + mal.length + 1}/${sel.length}…`;
    try {
      // la primera vez, el correo de siempre; si ya se pidió, un recordatorio
      const otra = !!c.ord_reclamada;
      await jpost(`/api/ventas/${c.id}/mensaje?company=${company}`, { para: SNO_EM[c.id],
        asunto: otra ? `Recordatorio: Nº de pedido (ORD) pendiente para su pedido ${c.ref} · Folder Castellón` : `Nº de pedido (ORD) para su pedido ${c.ref} · Folder Castellón`,
        texto: otra
          ? `Buenos días:\n\nAún tenemos pendiente de facturar el pedido ${c.ref}${c.entrega_a ? ' (' + c.entrega_a + ')' : ''}, porque todavía no hemos recibido el número de pedido (ORD) que necesitamos para subir la factura a su plataforma.\nSe lo volvemos a adjuntar. ¿Nos lo puede facilitar respondiendo a este correo?\n\nMuchas gracias.`
          : `Buenos días:\n\nLe adjuntamos el pedido ${c.ref}. Para poder facturarlo a través de su plataforma necesitamos el número de pedido (ORD).\n¿Nos lo puede facilitar respondiendo a este correo?\n\nMuchas gracias.`,
        adjunto: 'pedido', albaran_id: 0 });
      ok.push(c.ref); SNO_MARC.delete(String(c.id));
    } catch (e) { mal.push(`${c.ref}: ${e.message}`); }
  }
  alertBox(`✅ ORD pedida: ${ok.join(', ') || '—'}` + (mal.length ? `\n⚠️ No enviados: ${mal.join(' · ')}` : ''));
  b.disabled = false;
  load();
}
document.addEventListener('change', e => { if (e.target && e.target.id === 'sno-ck') snoPinta(); });
