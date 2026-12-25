/* ---------- Mi tienda: reposiciones pedidas a almacén y encargos de clientes ---------- */
let TI = null;
async function tiOpen() {
  $('#ti-rep').innerHTML = $('#ti-enc').innerHTML = '<p class="muted">Cargando…</p>';
  try { TI = await api(`/api/tienda/datos?t=${encodeURIComponent($('#ti-sel').value || '')}`); }
  catch (e) { $('#ti-rep').innerHTML = `<p class="err">${escH(e.message)}</p>`; $('#ti-enc').innerHTML = ''; return; }
  const sel = $('#ti-sel');
  sel.hidden = TI.fija;
  if (!TI.fija && !sel.options.length) { sel.innerHTML = TI.tiendas.map(t => `<option value="${t.codigo}">${escH(t.nombre)}</option>`).join(''); sel.value = TI.tienda; }
  $('#ti-tpv').href = TI.tpv; $('#ti-tpv').textContent = `🧾 Abrir el TPV de ${TI.nombre}`;
  $('#h1').textContent = TI.solo_cobro ? 'Punto de venta · ' + TI.nombre : TI.nombre;
  if (typeof tiTareasBox === 'function') tiTareasBox();
  document.querySelectorAll('#v-ti .ti-repo, #v-ti .ti-cols').forEach(x => x.hidden = !!TI.solo_cobro);
  const tabla = ls => `<table class="co-t ti-t"><thead><tr><th>Artículo</th><th class="num">Pedido</th><th class="num">Servido</th><th class="num">Falta</th></tr></thead><tbody>
    ${ls.map(l => `<tr><td>${escH(l.articulo)}${l.estado ? ` <span class="bdg">${escH(l.estado)}</span>` : ''}</td><td class="num">${+l.pedido}</td><td class="num">${+l.servido}</td><td class="num"><b>${+l.pendiente}</b></td></tr>`).join('')}</tbody></table>`;
  const rep = TI.reposiciones.filter(r => !r.error);
  $('#ti-rep').innerHTML = (TI.reposiciones.find(r => r.error) ? `<p class="err">${escH(TI.reposiciones.find(r => r.error).error)}</p>` : '') +
    (rep.length ? rep.map(r => `<div class="ti-card"><div class="ti-h"><b>${escH(r.ref)}</b><span class="muted">${escH(r.fecha)}</span></div>${tabla(r.lineas)}</div>`).join('')
      : '<p class="empty">No tenéis reposiciones pendientes</p>');
  $('#ti-enc').innerHTML = TI.encargos.length ? TI.encargos.map(o => `<div class="ti-card"><div class="ti-h"><b>${escH(o.ref)}</b> ${escH(o.cliente)}${o.ref_cliente ? ` · <i>${escH(o.ref_cliente)}</i>` : ''}
      ${o.contado ? '<span class="bdg b-warn">💶 Contado: cobrar al entregar</span>' : `<span class="bdg">${escH(o.plazo)}: solo servir</span>`}
      <span class="muted">${coDate(o.fecha)} · ${eur(o.total)}</span></div>${tabla(o.lineas)}</div>`).join('') : '<p class="empty">No hay encargos pendientes de servir</p>';
  const cob = TI.por_cobrar.filter(o => o.contado);
  $('#ti-cob').innerHTML = cob.length ? `<table class="co-t ti-t"><tbody>${cob.map(o => `<tr><td><b>${escH(o.ref)}</b> ${escH(o.cliente)}${o.ref_cliente ? ` · <i>${escH(o.ref_cliente)}</i>` : ''}
      ${o.pasa_a_pagar && !TI.solo_cobro ? ' <span class="bdg b-warn">🏪 Pasa a pagar aquí</span>' : ''}
      <br><small class="muted">${coDate(o.fecha)}${o.factura ? ' · ' + escH(o.factura) : ''}</small></td><td class="num"><b>${eur(o.importe)}</b></td>
      <td class="ti-cb">${o.servido === false ? '<span class="bdg">⏳ Falta servir</span>' : `<button class="ac-go" data-c="${o.id}">💶 Cobrar</button>`}
      ${TI.solo_cobro ? `<br><button class="lnk" data-pt="${o.id}" style="margin-top:4px">🏪 Paga en tienda</button>` : ''}</td></tr>`).join('')}</tbody></table>`
    : '<p class="empty">No hay nada servido pendiente de cobrar</p>';
  $('#ti-cob').querySelectorAll('[data-c]').forEach(b => b.onclick = () => { const o = cob.find(x => x.id === +b.dataset.c); tiPaso(o, { so_id: o.id }); });
  $('#ti-cob').querySelectorAll('[data-pt]').forEach(b => b.onclick = () => { const o = cob.find(x => x.id === +b.dataset.pt); pagarEnTienda(o.id, o.ref, o.cliente, 1, tiOpen); });
  setTimeout(() => { const q = $('#ti-q'); if (q && /^tienda/i.test(q.value)) q.value = ''; }, 800);   // Chrome a veces mete el usuario guardado en el buscador
  { const o = $('#ti-otro'); if (o) o.hidden = !(MODS.includes('ventas') || MODS.includes('facturacion')); }
  albOpen(); if (typeof compOpen === 'function') compOpen();
  if (!TI.solo_cobro) { tiRepo(); tiLlega(); tiTraspasos(); } else { $('#ti-llega').hidden = true; $('#ti-tras').hidden = true; }
  $('#ti-info').textContent = TI.solo_cobro ? `${cob.length} pendientes de cobrar` : `${rep.length} reposiciones · ${TI.encargos.length} encargos pendientes`;
}
// lo que almacén ha enviado (ya está en el stock de la tienda): la tienda comprueba lo que ha llegado; las diferencias se avisan al almacén
async function tiLlega() {
  const B = $('#ti-llega');
  let R; try { R = await api(`/api/tienda/recepciones?t=${TI ? TI.tienda : ''}`); } catch (e) { B.hidden = false; B.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  const P = R.pendientes || [];
  B.hidden = !P.length;
  if (!P.length) { B.innerHTML = ''; return; }
  B.innerHTML = `<h3>📦 Os ha llegado de almacén: confirmad cuando lo tengáis</h3>
    <p class="muted ti-ay">Ya está en vuestro stock (lo ha enviado el almacén). Comprobad que es para vuestra tienda y contad lo que ha llegado. Si está todo, pulsad <b>✅ Ha llegado todo</b>. Si falta o sobra algo, cambiad el número de esa línea y pulsad <b>Confirmar</b>: se avisa al almacén para que lo revise.</p>` + (P.length > 2 ? `<details><summary style="cursor:pointer;font-weight:bold;color:#b45309;margin:6px 0">📦 Ver los ${P.length} envíos pendientes de confirmar</summary>` : '') +
    P.map(p => `<div class="ti-card" data-p="${p.id}" style="border:2px solid #f39200">
      <div class="ti-h"><b>${escH(p.ref)}</b><span class="muted">enviado ${coDate(p.fecha.slice(0, 10))}</span></div>
      <table class="co-t ti-t"><thead><tr><th>Artículo</th><th class="num">Enviado</th><th class="num">Ha llegado</th></tr></thead><tbody>
      ${p.lineas.map(l => `<tr><td>${escH(l.articulo)}</td><td class="num">${+l.enviado}</td>
        <td class="num"><input type="number" min="0" step="any" value="${+l.enviado}" data-m="${l.move_id}" data-e="${+l.enviado}" style="width:70px;font-size:1.05em;text-align:right"></td></tr>`).join('')}
      </tbody></table>
      <div style="display:flex;gap:10px;align-items:center;margin-top:8px;flex-wrap:wrap">
        <button class="ac-go ll-ok" style="font-size:1.05em;padding:8px 16px">✅ Ha llegado todo</button>
        <button class="btn ll-dif" style="display:none">Confirmar con estas cantidades</button>
        <span class="muted ll-msg"></span></div></div>`).join('') + (P.length > 2 ? '</details>' : '');
  B.querySelectorAll('[data-p]').forEach(card => {
    const pid = +card.dataset.p, ok = card.querySelector('.ll-ok'), dif = card.querySelector('.ll-dif'), msg = card.querySelector('.ll-msg');
    const ins = [...card.querySelectorAll('input[data-m]')];
    const cambia = () => {
      const d = ins.filter(i => +i.value !== +i.dataset.e);
      ins.forEach(i => i.style.background = +i.value !== +i.dataset.e ? '#fff3df' : '');
      dif.style.display = d.length ? '' : 'none'; ok.style.display = d.length ? 'none' : '';
      msg.textContent = d.length ? `${d.length} línea(s) distinta(s) de lo enviado` : '';
    };
    ins.forEach(i => i.oninput = cambia);
    const enviar = async conCant => {
      const recibido = {};
      if (conCant) ins.forEach(i => recibido[i.dataset.m] = i.value === '' ? 0 : +i.value);
      if (conCant && !confirm('¿Confirmar con estas cantidades? Se avisa al almacén de la diferencia para que la revise.')) return;
      ok.disabled = dif.disabled = true; msg.textContent = 'Guardando…';
      try {
        const r = await jpost('/api/tienda/recepcion', { t: TI.tienda, picking_id: pid, recibido: conCant ? recibido : null });
        card.innerHTML = `<p>✅ <b>Recepción confirmada.</b> ${r.diferencias.length ? 'Diferencias apuntadas: ' + escH(r.diferencias.join(' · ')) : 'Todo correcto.'}</p>`;
        setTimeout(tiLlega, 2500);
      } catch (e) { msg.textContent = e.message; ok.disabled = dif.disabled = false; }
    };
    ok.onclick = () => enviar(false);
    dif.onclick = () => enviar(true);
  });
  const info = $('#ti-info'); if (info && !/por confirmar/.test(info.textContent)) info.textContent = `📦 ${P.length} por confirmar · ` + info.textContent;
}
async function tiRepo() {
  let R; try { R = await api(`/api/tienda/repo?t=${TI ? TI.tienda : ''}`); } catch (e) { $('#ti-borr').innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  if (!R.puede) { $('#ti-borr').innerHTML = '<p class="muted">La reposición de esta tienda de momento se sigue pidiendo desde su TPV.</p>'; $('#ti-q').disabled = true; return; }
  $('#ti-q').disabled = false;
  $('#ti-borr').innerHTML = (R.lineas.length ? `<table class="co-t ti-t"><thead><tr><th>Artículo</th><th class="num">Hay en almacén</th><th class="num">Hay en tienda</th><th class="num">Pedir</th><th></th></tr></thead><tbody>
    ${R.lineas.map(l => `<tr><td>${escH(l.nombre)}</td><td class="num ${l.stock_ac < l.cant ? 'ti-poco' : ''}">${+(l.stock_ac ?? 0)}</td><td class="num">${+(l.stock_tienda ?? 0)}</td>
      <td class="num"><input type="number" min="0" step="1" value="${+l.cant}" data-q="${l.id}"></td><td><button class="tb-x" data-x="${l.id}" title="Quitar">✕</button></td></tr>`).join('')}</tbody></table>
    <div class="ti-lz"><button class="ac-go" id="ti-lanzar">🚚 Lanzar reposición a almacén (${R.lineas.length} artículos)</button><button class="lnk del" id="ti-vac">vaciar</button></div>`
    : '<p class="empty">No hay nada en preparación. Busca arriba y añade lo que necesitéis.</p>')
    + (R.lanzadas.length ? `<p class="muted ti-ult">Últimas lanzadas desde el panel: ${R.lanzadas.map(x => `${escH(x.picking)} (${x.lineas} art., ${new Date(x.cuando * 1000).toLocaleDateString('es-ES')})`).join(' · ')}</p>` : '');
  const post = b => jpost('/api/tienda/repo', { t: TI.tienda, ...b }).then(tiRepo).catch(e => alertBox(e.message));
  $('#ti-borr').querySelectorAll('[data-q]').forEach(i => i.onchange = () => post({ accion: 'cantidad', id: +i.dataset.q, cant: i.value }));
  $('#ti-borr').querySelectorAll('[data-x]').forEach(b => b.onclick = () => post({ accion: 'quitar', id: +b.dataset.x }));
  const vac = $('#ti-vac'); if (vac) vac.onclick = () => confirm('¿Vaciar la reposición en preparación?') && post({ accion: 'vaciar' });
  const lz = $('#ti-lanzar'); if (lz) lz.onclick = async () => {
    if (!confirm(`¿Lanzar ya la reposición al almacén central con ${R.lineas.length} artículos?`)) return;
    lz.disabled = true; lz.textContent = 'Lanzando…';
    try { const r = await jpost('/api/tienda/repo/lanzar', { t: TI.tienda }); alertBox(`Reposición ${r.picking} enviada al almacén (${r.lineas} artículos)`); tiOpen(); }
    catch (e) { alertBox(e.message); lz.disabled = false; }
  };
}
(() => {
  // lector: código + Intro → se añade 1 al momento (sin ventanita) y SIEMPRE el artículo de ese código, nunca el de una búsqueda anterior
  const inp = $('#ti-q'), box = $('#ti-sug'); let tm, seq = 0;
  const busca = async q => { const n = ++seq; const r = await api(`/api/tienda/buscar?t=${TI.tienda}&q=${encodeURIComponent(q)}`); return n === seq ? r : null; };
  const anade = async p => {
    box.hidden = true; inp.value = '';
    try { await jpost('/api/tienda/repo', { t: TI.tienda, accion: 'anadir', product_id: p.id, nombre: p.nombre, ref: p.ref, cant: 1 }); }
    catch (er) { alertBox(er.message); }
    await tiRepo(); inp.focus();
    const fila = [...$('#ti-borr').querySelectorAll('tr')].find(tr => tr.textContent.includes(p.nombre));
    if (fila) { fila.style.background = '#fff1c7'; setTimeout(() => fila.style.background = '', 1500); }
  };
  const pinta = r => { box.hidden = false; box.innerHTML = r.length ? r.map(p => `<a href="#" data-id="${p.id}"><b>${escH(p.nombre)}</b> <small class="muted">${escH(p.ean)} · almacén ${+p.stock_ac} · tienda ${+p.stock_tienda}</small></a>`).join('') : '<small class="muted">Nada</small>';
    box.querySelectorAll('a').forEach(a => a.onclick = e => { e.preventDefault(); anade(r.find(x => x.id === +a.dataset.id)); }); };
  inp.oninput = () => { clearTimeout(tm); tm = setTimeout(async () => { const q = inp.value.trim(); if (q.length < 2) { box.hidden = true; return; }
    try { const r = await busca(q); if (r) pinta(r); } catch (e) { } }, 300); };
  inp.onkeydown = async e => {
    if (e.key === 'Escape') { box.hidden = true; return; }
    if (e.key !== 'Enter') return;
    e.preventDefault(); clearTimeout(tm);
    const q = inp.value.trim(); if (q.length < 2) return;
    let r; try { r = await busca(q); } catch (er) { alertBox(er.message); return; }
    if (!r) return;
    const ql = q.toLowerCase(), exacto = r.filter(p => p.ean === q || (p.ref || '').toLowerCase() === ql);
    if (exacto.length === 1) return anade(exacto[0]);
    if (r.length === 1) return anade(r[0]);
    if (!r.length) { inp.select(); alertBox('No encuentro «' + q + '»'); return; }
    pinta(exacto.length ? exacto : r);   // varios posibles: que elijan
  };
})();
$('#ti-sel').onchange = () => tiOpen();
$('#ti-rec').onclick = () => tiOpen();

// panel de cobro (efectivo a la caja abierta del TPV de esta tienda, o tarjeta)
function tiPaso(o, cuerpo) {
  const P = $('#ti-paso');
  P.hidden = false;
  P.innerHTML = `<b>Cobrar ${eur(o.importe)} a ${escH(o.cliente)}</b> <span class="muted">(${escH(o.ref)})</span>
    <p>${cuerpo.factura_ids ? 'Se cobra la factura' : 'Se hace la factura, se cobra'} y se le envía por email. El efectivo entra en la caja del TPV de ${escH(TI.nombre)} (tiene que estar abierta), así cuadra al cerrar.</p>
    <label>Email para la factura <input id="ti-em" type="email" value="${escH(o.email || '')}" placeholder="correo del cliente" style="width:100%"></label>
    <div class="ti-lz"><button class="ac-go" data-f="efectivo">💶 Efectivo</button><button class="ac-go" data-f="tarjeta">💳 Tarjeta</button>
    <button class="btn" data-f="">Cancelar</button></div><div id="ti-res"></div>`;
  P.scrollIntoView({ behavior: 'smooth' });
  P.style.outline = '3px solid #f39200'; setTimeout(() => P.style.outline = '', 2500);
  P.querySelectorAll('[data-f]').forEach(x => x.onclick = () => {
    const f = x.dataset.f; if (!f) { P.hidden = true; return; }
    const em = $('#ti-em').value.trim();
    // confirmación dentro del panel (las ventanas de confirmar del navegador pueden estar bloqueadas y entonces no hacía nada)
    $('#ti-res').innerHTML = `<div style="background:#fff7e6;border:1px solid #f39200;border-radius:8px;padding:10px;margin-top:8px">
      <b>¿Cobrar ${eur(o.importe)} en ${f.toUpperCase()} a ${escH(o.cliente)}?</b>${em ? '' : '<br><small>⚠️ Sin email: se cobra pero la factura no se envía.</small>'}
      <div style="margin-top:8px;display:flex;gap:8px"><button class="ac-go" id="ti-si">✅ Sí, cobrar</button><button class="btn" id="ti-no">No</button></div></div>`;
    $('#ti-no').onclick = () => { $('#ti-res').innerHTML = ''; };
    $('#ti-si').onclick = () => tiCobrarYa(o, cuerpo, f, em, P);
  });
}
async function tiCobrarYa(o, cuerpo, f, em, P) {
  {
    P.querySelectorAll('button').forEach(z => z.disabled = true); $('#ti-res').innerHTML = '<p class="muted">Cobrando…</p>';
    try {
      const r = await jpost('/api/tienda/cobrar', { ...cuerpo, t: TI.tienda, forma: f, email: em !== (o.email || '') ? em : '' });
      P.innerHTML = `✅ <b>Cobrado ${eur(r.importe)} en ${r.forma}</b> · ${escH(r.cliente)} · factura ${escH(r.facturas)}
        <br>${r.enviada ? '📧 Factura enviada por email' : '⚠️ ' + escH(r.aviso)} <button class="btn" onclick="this.parentElement.hidden=true">Cerrar</button>`;
      $('#ti-bres').innerHTML = ''; $('#ti-bq').value = '';
      tiOpen();
    } catch (e) { $('#ti-res').innerHTML = `<p class="err">❌ ${escH(e.message)}</p>`; P.querySelectorAll('button').forEach(z => z.disabled = false); }
  }
}
let TI_BT = null;
$('#ti-bq').oninput = () => {
  clearTimeout(TI_BT);
  TI_BT = setTimeout(async () => {
    const q = $('#ti-bq').value.trim(), box = $('#ti-bres');
    if (q.length < 2) { box.innerHTML = ''; return; }
    box.innerHTML = '<p class="muted">Buscando…</p>';
    try {
      const r = await api(`/api/tienda/buscar_cobro?t=${encodeURIComponent(TI.tienda)}&q=${encodeURIComponent(q)}`);
      box.innerHTML = r.length ? `<table class="co-t ti-t"><tbody>${r.map((o, i) => `<tr><td><b>${escH(o.ref)}</b> ${escH(o.cliente)}
          <br><small class="muted">${o.tipo === 'factura' ? '🧾 Factura' : '📦 Albarán'} · ${coDate(o.fecha)}${o.detalle ? ' · ' + escH(o.detalle) : ''} · ${escH(o.plazo)}</small></td>
          <td class="num"><b>${eur(o.importe)}</b></td><td class="ti-cb"><button class="ac-go" data-i="${i}">💶 Cobrar</button></td></tr>`).join('')}</tbody></table>`
        : '<p class="empty">No hay nada pendiente de cobro con eso</p>';
      box.querySelectorAll('[data-i]').forEach(b => b.onclick = () => { const o = r[+b.dataset.i]; tiPaso(o, o.tipo === 'factura' ? { factura_ids: [o.id] } : { so_id: o.id, libre: true }); });
    } catch (e) { box.innerHTML = `<p class="err">${escH(e.message)}</p>`; }
  }, 350);
};

// comprobar stock: lo que hay de un artículo en el almacén y en todas las tiendas
(() => {
  const inp = $('#ti-stq'), box = $('#ti-str'); if (!inp) return; let tm, ult = '';
  const n = v => { v = +v || 0; return v > 0 ? `<b>${+v.toFixed(2)}</b>` : '<span class="muted">0</span>'; };
  const busca = async q => {
    if (q.length < 2) { box.innerHTML = ''; return; }
    ult = q; box.innerHTML = '<p class="muted">Buscando…</p>';
    try {
      const r = await api('/api/tienda/stock?q=' + encodeURIComponent(q)); if (q !== ult) return;
      box.innerHTML = r.length ? `<table class="co-t ti-t" style="margin-top:6px"><thead><tr><th>Artículo</th><th class="num">Almacén</th><th class="num">Tienda 1</th><th class="num">Tienda 2</th><th class="num">Logipaper</th><th class="num">Total</th></tr></thead><tbody>
        ${r.map(p => `<tr><td><b>${escH(p.nombre)}</b><br><small class="muted">${escH(p.ref)}${p.ean ? ' · ' + escH(p.ean) : ''}</small></td>
          ${['AC', 'T1', 'T2', 'T3'].map(k => `<td class="num">${n(p[k])}${p[k + '_res'] > 0 ? `<br><small style="color:#b54708" title="Apartadas para pedidos de clientes ya preparados">+${n(p[k + '_res'])} apartadas</small>` : ''}</td>`).join('')}<td class="num">${n(p.total)}</td></tr>`).join('')}</tbody></table>
        <small class="muted">Número grande = unidades <b>libres</b> para vender o pedir. «Apartadas» = están en la tienda pero reservadas para un pedido de cliente ya preparado (Odoo las cuenta en su «stock real»).</small>`
        : '<p class="muted">No encuentro ese artículo.</p>';
    } catch (e) { box.innerHTML = `<p class="err">${escH(e.message)}</p>`; }
  };
  inp.oninput = () => { clearTimeout(tm); tm = setTimeout(() => busca(inp.value.trim()), 350); };
  inp.onkeydown = e => { if (e.key === 'Enter') { e.preventDefault(); clearTimeout(tm); busca(inp.value.trim()); inp.select(); } };
})();

// 📦 encargos de clientes que ya han llegado a la tienda: avisar al cliente (email o WhatsApp) y marcar entregado
let TI_LL = [];
const tiFh = ts => new Date(ts * 1000).toLocaleString('es-ES', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
function tiLlPinta() {
  const box = $('#ti-lleg'); if (!box) return;
  box.hidden = false;
  const txt = x => `Hola, le escribimos de Folder ${TI.nombre}: su pedido ${x.ref}${x.ref_cliente ? ' (' + x.ref_cliente + ')' : ''} ${x.parcial ? 'ya está en parte' : 'ya está'} en la tienda. Puede pasar a recogerlo cuando le venga bien. Un saludo.`;
  const wa = x => { let t = x.telefono.replace(/^\+/, ''); if (/^[6789]\d{8}$/.test(t)) t = '34' + t; return `https://wa.me/${t}?text=${encodeURIComponent(txt(x))}`; };
  const rec = TI_LL.filter(x => !x.directo), rep = TI_LL.filter(x => x.directo);
  const fila = x => x.directo ? `<tr>
      <td><b>${escH(x.ref)}</b> ${escH(x.cliente)}${x.ref_cliente ? ` <small class="muted">${escH(x.ref_cliente)}</small>` : ''}<br>
        <small>📞 ${x.telefono_ver ? `<b>${escH(x.telefono_ver)}</b>` : '<span class="muted">sin teléfono</span>'}${x.direccion ? ' · 📍 ' + escH(x.direccion) : ''}</small><br>
        <small>🚚 Salió del almacén el ${coDate(x.llego.slice(0, 10))}${x.parcial ? ' · <b style="color:#b45309">falta parte</b>' : ''} · <b style="color:#b00020">sin albarán firmado</b></small></td>
      <td style="white-space:nowrap;text-align:right">
        <label class="btn" style="cursor:pointer">📷 Albarán firmado<input type="file" accept="image/*,application/pdf" data-fir="${x.id}" hidden></label>
        <button class="ac-go" data-ent="${x.id}">✓ Entregado</button></td></tr>` : null;
  box.innerHTML = (rec.length ? `<h3 style="margin:0 0 4px">📦 Ha llegado: avisar al cliente</h3>
    <small class="muted">Encargos de clientes que el almacén ya ha servido a la tienda. Avisad al cliente y, cuando se lo lleve, pulsad «Entregado».</small>
    <table class="co-t ti-t" style="margin-top:6px"><tbody>${rec.map(x => `<tr>
      <td><b>${escH(x.ref)}</b> ${escH(x.cliente)}${x.ref_cliente ? ` <small class="muted">${escH(x.ref_cliente)}</small>` : ''}<br>
        <small>📞 ${x.telefono_ver ? `<b>${escH(x.telefono_ver)}</b>` : '<span class="muted">sin teléfono</span>'} · ✉️ ${x.email ? escH(x.email) : '<span class="muted">sin email</span>'}${x.direccion ? ' · 📍 ' + escH(x.direccion) : ''}</small>
        ${(x.contactos || []).length ? `<br><small class="muted">Contactos: ${x.contactos.map(c => escH(c.nombre) + (c.telefono ? ' ' + escH(c.telefono) : '') + (c.email ? ' ' + escH(c.email) : '')).join(' · ')}</small>` : ''}<br>
        <small>Llegó el ${coDate(x.llego.slice(0, 10))}${x.parcial ? ' · <b style="color:#b45309">falta parte</b>' : ''} · ${x.contado ? 'contado: cobrar al entregar' : escH(x.plazo) + ': solo entregar'}</small><br>
        <small style="color:${x.avisos.length ? '#0b6e4f' : '#b00020'}">${x.avisos.length ? '✔ Avisado ' + x.avisos.length + ' vez/veces: ' + x.avisos.map(a => tiFh(a.cuando) + ' (' + (a.canal === 'email' ? '📧' : '💬') + ')').join(', ') : '⚠ Sin avisar todavía'}</small></td>
      <td style="white-space:nowrap;text-align:right">
        <button class="btn" data-av="email" data-id="${x.id}" ${x.email ? '' : 'disabled title="No tiene email en su ficha"'}>📧 Email</button>
        ${x.telefono ? `<a class="btn" href="${wa(x)}" target="_blank" rel="noopener" data-av="whatsapp" data-id="${x.id}">💬 WhatsApp</a>` : '<button class="btn" disabled title="No tiene teléfono en su ficha">💬 WhatsApp</button>'}
        <button class="ac-go" data-ent="${x.id}">✓ Entregado</button></td></tr>`).join('')}</tbody></table>` : '')
    + (rep.length ? `<h3 style="margin:${rec.length ? '14px' : '0'} 0 4px">🚚 En reparto: pendiente del albarán firmado</h3>
    <small class="muted">Encargos que el repartidor lleva al cliente. Siguen aquí hasta que subáis el albarán firmado (foto o PDF) o pulséis «Entregado».</small>
    <table class="co-t ti-t" style="margin-top:6px"><tbody>${rep.map(fila).join('')}</tbody></table>` : '')
    + (!TI_LL.length ? '<h3 style="margin:0 0 4px">📦 Encargos de clientes por entregar</h3><small class="muted">Ahora no hay ninguno pendiente de entregar.</small>' : '')
    + `<div style="margin-top:10px;display:flex;gap:6px;align-items:center;flex-wrap:wrap"><small>¿Un encargo anterior que aún no se ha entregado?</small>
        <input id="ti-lla" placeholder="Nº de pedido (S03150)" style="width:170px;padding:4px"><button class="btn" id="ti-llab">+ Añadir</button></div>`;
  const add = async () => { const v = $('#ti-lla').value.trim(); if (!v) return;
    try { TI_LL = await jpost('/api/tienda/llegados/anadir', { t: TI.tienda, ref: v }); tiLlPinta(); } catch (e) { alertBox(e.message); } };
  $('#ti-llab').onclick = add; $('#ti-lla').onkeydown = e => { if (e.key === 'Enter') add(); };
  box.querySelectorAll('[data-fir]').forEach(inp => inp.onchange = async () => {
    const f = inp.files[0]; if (!f) return; const x = TI_LL.find(y => y.id === +inp.dataset.fir);
    const fd = new FormData(); fd.append('t', TI.tienda); fd.append('id', x.id); fd.append('fichero', f);
    try { const r = await fetch('/api/tienda/llegados/firmado', { method: 'POST', body: fd, credentials: 'same-origin' });
      const j = await r.json(); if (!r.ok) throw new Error(j.detail || 'Error al subir');
      TI_LL = j; tiLlPinta(); alertBox(`✅ Albarán firmado de ${x.ref} guardado en Odoo. Pedido entregado.`); }
    catch (e) { alertBox(e.message); }
  });
  box.querySelectorAll('[data-av]').forEach(b => b.onclick = async ev => {
    const canal = b.dataset.av, x = TI_LL.find(y => y.id === +b.dataset.id);
    if (canal === 'email' && !confirm(`¿Mandar el aviso por email a ${x.cliente} (${x.email})?`)) { ev.preventDefault(); return; }
    try { TI_LL = await jpost('/api/tienda/llegados/avisar', { t: TI.tienda, id: x.id, canal }); tiLlPinta(); if (canal === 'email') alertBox('Aviso enviado por email a ' + x.cliente); }
    catch (e) { alertBox(e.message); }
  });
  box.querySelectorAll('[data-ent]').forEach(b => b.onclick = async () => {
    const x = TI_LL.find(y => y.id === +b.dataset.ent);
    if (!confirm(`¿${x.cliente} ya se ha llevado el pedido ${x.ref}?${x.contado ? '\n(Si es de contado, recordad cobrarlo.)' : ''}`)) return;
    try { TI_LL = await jpost('/api/tienda/llegados/entregado', { t: TI.tienda, id: x.id }); tiLlPinta(); } catch (e) { alertBox(e.message); }
  });
}
async function tiLlCarga() { try { TI_LL = await api('/api/tienda/llegados?t=' + encodeURIComponent(TI.tienda)); tiLlPinta(); } catch (e) { } }
const _tiOpen0 = tiOpen;
tiOpen = async function () { const r = await _tiOpen0.apply(this, arguments); if (TI && TI.tienda) tiLlCarga(); return r; };

// 🧾 tickets de la tienda con su forma de pago (efectivo / tarjeta / a cuenta)
(() => {
  const det = $('#ti-tk'); if (!det) return; let tm;
  const carga = async () => {
    const box = $('#ti-tkr'); box.innerHTML = '<p class="muted">Cargando…</p>';
    try {
      const r = await api(`/api/albt/tickets?t=${encodeURIComponent(TI.tienda)}&todos=1&dias=${$('#ti-tkd').value}&q=${encodeURIComponent($('#ti-tkq').value.trim())}`);
      const fp = x => { const f = (x.formas || '').toLowerCase(); return x.cuenta ? '<b style="color:#7c3aed">📒 A su cuenta</b>' : /tarj|card|dat/.test(f) && /efect|cash/.test(f) ? '💶+💳 Mixto' : /tarj|card|dat/.test(f) ? '<b style="color:#1d4ed8">💳 Tarjeta</b>' : /efect|cash/.test(f) ? '<b style="color:#0b6e4f">💶 Efectivo</b>' : escH(x.formas || '—'); };
      box.innerHTML = r.length ? `<table class="co-t ti-t" style="margin-top:6px"><thead><tr><th>Ticket</th><th>Fecha</th><th>Cliente</th><th class="num">Importe</th><th>Pago</th></tr></thead><tbody>${r.map(x => `<tr>
        <td><b>${escH(x.ticket)}</b></td><td>${escH(new Date(x.fecha.replace(' ', 'T') + 'Z').toLocaleString('es-ES', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }))}</td>
        <td>${escH(x.cliente || '')}</td><td class="num">${x.importe.toFixed(2).replace('.', ',')} €</td><td>${fp(x)}${x.formas && !x.cuenta ? `<br><small class="muted">${escH(x.formas)}</small>` : ''}</td></tr>`).join('')}</tbody></table>`
        : '<p class="muted">No hay tickets con esa búsqueda.</p>';
    } catch (e) { box.innerHTML = `<p class="err">${escH(e.message)}</p>`; }
  };
  det.addEventListener('toggle', () => { if (det.open) carga(); });
  $('#ti-tkd').onchange = carga;
  $('#ti-tkq').oninput = () => { clearTimeout(tm); tm = setTimeout(carga, 400); };
})();
