/* ---------- Correo sin atender: lo que piden los clientes y no tiene presupuesto ni pedido en Odoo ---------- */
let SG_DIAS = 7, SG = null, SG_T = 'P', SG_TM = null, SG_TIPO = '', SG_CTA = '';
const SG_TABS = [['P', '📥 Sin atender'], ['R', '🔔 Recordatorios'], ['K', '💬 Contestados, sin presupuesto'], ['X', '🗄️ Archivados']];
const sgF = s => s ? s.slice(8, 10) + '/' + s.slice(5, 7) : '';
const sgHoy = (d = 0) => { const x = new Date(Date.now() + d * 864e5); return x.toISOString().slice(0, 10); };
const SG_COL = ['#4B2A91', '#F57925', '#1f7a4d', '#2563a8', '#a8326e', '#7a5b1f', '#3f6b6b'];
const sgCol = c => SG_COL[Math.abs([...(c || '')].reduce((a, ch) => a * 31 + ch.charCodeAt(0) | 0, 7)) % SG_COL.length];
const sgCta = c => (c || '').replace(/\.(es|com)$/, '');

async function sgBadge() {
  try { const r = await api('/api/seg/aviso'); const nb = $('#nb-sg'); if (nb) { nb.textContent = r.n; nb.hidden = !r.n; } } catch (e) { }
}
async function sgOpen(recalcular) {
  clearTimeout(SG_TM);
  try { SG = await api('/api/seg?dias=' + (SG_DIAS || 7) + (recalcular ? '&recalcular=1' : '')); } catch (e) { $('#sg-l').innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  sgEstado(); sgFiltros(); sgTabs(); sgLista(); sgBadge(); if (typeof ADMIN !== 'undefined' && ADMIN) ordBox();
  if (!SG.cuentas.length && $('#sg-ctas').hidden) { $('#sg-ctas').hidden = false; sgCuentas(); }
  if ((SG.calculando || SG.lectura.leyendo) && !$('#v-sg').hidden) SG_TM = setTimeout(() => sgOpen(), 6000);
}
function sgEstado() {
  setTimeout(() => { const s = $('#sg-dias'); if (s) s.onchange = () => { SG_DIAS = +s.value; $('#sg-l').innerHTML = '<p class="muted">Buscando…</p>'; sgOpen(); }; }, 0);
  const L = SG.lectura, e = $('#sg-est');
  let h = '';
  if (!SG.cuentas.length) h = `<p class="pc-aviso">Añade las cuentas de correo aquí abajo, en «Cuentas de correo».</p>`;
  else if (!SG.correos && !L.leyendo) h = `<p class="pc-aviso">Las cuentas están puestas. Pulsa <b>📥 Leer el correo desde…</b> para cargar el correo desde enero.</p>`;
  else h = `Mirando desde el <b>${fdate(SG.desde)}</b>: <select id="sg-dias">${[[7, 'última semana'], [30, 'último mes'], [400, 'todo el año']].map(([d, t]) => `<option value="${d}" ${SG.dias === d ? 'selected' : ''}>${t}</option>`).join('')}</select>. Aquí solo sale lo que un cliente pide y no tiene todavía presupuesto ni pedido en Odoo; lo que ya está presupuestado se sigue desde Ventas.`;
  if (L.leyendo) {
    const c = Object.entries(L.cuentas).map(([k, v]) => v.error ? `🔴 ${escH(k)}: ${escH(v.error)}` : `${escH(k)} ${v.leidos}/${v.total}`).join(' · ');
    h += ` <span class="bdg b-warn">⏳ ${escH(L.fase)}${L.por_clasificar && /Clasif|PDF/.test(L.fase) ? ` ${L.clasificados}/${L.por_clasificar}` : ''}</span><br><small>${c}</small>`;
  } else if (L.error) h += ` <span class="bdg b-bad">${escH(L.error)}</span>`;
  if (SG.calculando) h += ' <span class="bdg b-warn">⏳ cruzando con Odoo…</span>';
  if (SG.error) h += ` <span class="bdg b-bad">${escH(SG.error)}</span>`;
  e.innerHTML = h;
  $('#sg-leer').hidden = !SG.cuentas.length;
}
function sgFiltros() {
  const cs = [...new Set(SG.items.concat(SG.archivados || []).map(i => i.cuenta).filter(Boolean))].sort();
  $('#sg-fcta').innerHTML = '<option value="">Todas las cuentas</option>' + cs.map(c => `<option ${c === SG_CTA ? 'selected' : ''} value="${escH(c)}">${escH(c)}</option>`).join('');
}
function sgDe(t) {
  const dorm = $('#sg-dorm').checked;
  let l = t === 'R' ? SG.avisos : t === 'X' ? (SG.archivados || []) : SG.items.filter(i => (t === 'K' ? i.contestado : !i.contestado) && (dorm || !(i.marca && i.marca.estado === 'recordar')));
  return l.filter(i => (!SG_TIPO || i.tipo === SG_TIPO) && (!SG_CTA || i.cuenta === SG_CTA));
}
function sgTabs() {
  $('#sg-tabs').innerHTML = SG_TABS.map(([k, n]) => `<button data-t="${k}" class="${k === SG_T ? 'on' : ''}">${n} <b>${sgDe(k).length}</b></button>`).join('');
  $('#sg-tabs').querySelectorAll('button').forEach(b => b.onclick = () => { SG_T = b.dataset.t; sgTabs(); sgLista(); });
}
function sgLista() {
  const q = ($('#sg-q').value || '').toLowerCase();
  let l = sgDe(SG_T).filter(i => !q || [i.cliente, i.asunto, i.que, i.de, i.nombre, i.cuenta].join(' ').toLowerCase().includes(q));
  l = l.slice().sort((a, b) => (b.reabierto ? 1 : 0) - (a.reabierto ? 1 : 0) || (b.fecha > a.fecha ? 1 : b.fecha < a.fecha ? -1 : 0));
  const box = $('#sg-l');
  if (!l.length) { box.innerHTML = `<p class="empty">${SG.calculando ? 'Calculando…' : SG_T === 'P' ? 'Nada sin atender 👍' : 'Nada aquí'}</p>`; sgSel(); return; }
  box.innerHTML = l.map(i => { const m = i.marca;
    return `<div class="sg-i" data-k="${escH(i.clave)}"><label class="sg-ck"><input type="checkbox" data-k="${escH(i.clave)}"></label>
      <button class="sg-xok" data-a="rapido" title="Hecho: quitar de la lista">✕</button><div class="sg-c"><div class="sg-1"><span class="sg-cta-b" style="background:${sgCol(i.cuenta)}" title="Entró en esta cuenta">📥 ${escH(sgCta(i.cuenta))}</span>
        <b>${escH(i.cliente)}</b>${i.ficha ? '' : ' <span class="bdg">sin ficha en Odoo</span>'}
        <span class="bdg ${i.tipo === 'C' ? 'b-prov' : 'b-warn'}">${i.tipo === 'C' ? '🛒 pide material' : '💬 pide precio'}</span>
        ${i.reabierto ? '<span class="bdg b-bad">el cliente ha vuelto a escribir</span>' : ''}
        <span class="muted">${sgF(i.fecha)} · hace ${i.dias} d${i.n > 1 ? ` · ${i.n} correos` : ''}</span>${m && m.estado === 'recordar' ? `<span class="bdg b-warn">⏰ ${fdate(m.recordar)}</span>` : ''}</div>
        ${i.llamada ? sgLlamadaHtml(i) : `<div class="sg-2"><b>${escH(i.asunto || '(sin asunto)')}</b>${i.que ? ` — ${escH(i.que)}` : ''} <small class="muted">${escH(i.nombre && i.nombre !== i.de ? i.nombre + ' · ' : '')}${escH(i.de)}</small></div>`}
        ${m && m.nota ? `<div class="sg-nota">📝 ${escH(m.nota)}</div>` : ''}
        <div class="sg-3">${i.llamada ? sgLlamadaBotones(i) : '<button class="lnk" data-a="ver">✉️ Ver correo</button><button class="lnk" data-a="resp">↩️ Responder</button>'}
          <button class="lnk" data-a="pres">📝 Crear presupuesto o pedido</button>${(i.pdfs || []).length ? `<button class="lnk" data-a="compras" title="${escH(i.pdfs.map(p => p.nombre).join(', '))}">🧾 Factura a Compras (${i.pdfs.length} PDF)</button>` : ''}<button class="lnk" data-a="alm">📦 Pasar a almacén</button><button class="lnk" data-a="rec">⏰ Recordar</button>
          ${SG_T === 'X' ? '<button class="lnk" data-a="abierto">↩ Sacar de archivados</button>' : '<button class="lnk del" data-a="archivado">🗄️ Archivar</button>'}</div>
        <div class="sg-x"></div></div></div>`; }).join('');
  box.querySelectorAll('.sg-i').forEach(d => {
    const it = l.find(x => x.clave === d.dataset.k);
    d.querySelectorAll('[data-a]').forEach(b => b.onclick = () => sgAccion(it, b.dataset.a, d));
    d.querySelector('input[type=checkbox]').onchange = sgSel;
  });
  sgSel();
}
function sgSel() { const n = $('#sg-l').querySelectorAll('.sg-ck input:checked').length; $('#sg-seln').textContent = n; $('#sg-sel').hidden = !n; }
async function sgMarca(claves, estado, extra = {}) {
  await jpost('/api/seg/marca', { claves, estado, ...extra });
  SG = await api('/api/seg'); sgTabs(); sgLista(); sgBadge();
}
async function sgVer(it, x) {
  x.innerHTML = '<p class="muted">Cargando…</p>';
  try { const L = await api('/api/seg/hilo?mid=' + encodeURIComponent(it.mid));
    x.innerHTML = L.map(m => `<div class="sg-m ${m.enviado ? 'env' : ''}"><div class="muted"><b>${m.enviado ? '➡️ Nosotros' : escH(m.nombre || m.de)}</b> ${m.enviado ? '' : `&lt;${escH(m.de)}&gt;`} · ${escH(m.fecha)} · en ${escH(m.cuenta)}</div>
      <div><b>${escH(m.asunto || '(sin asunto)')}</b></div><div class="sg-t">${escH(m.texto || '').replace(/\n/g, '<br>') || '<i class="muted">(sin texto)</i>'}</div>
      ${m.adjuntos.length ? `<div class="sg-adj">${m.adjuntos.map((a, k) => `<a target="_blank" rel="noopener" href="/api/seg/adjunto?mid=${encodeURIComponent(m.id)}&i=${k}">📎 ${escH(a)}</a>`).join('')}</div>` : ''}
      ${m.citado ? `<details><summary class="muted">ver el mensaje citado</summary><div class="sg-t muted">${escH(m.citado).replace(/\n/g, '<br>')}</div></details>` : ''}</div>`).join('') || '<p class="muted">No se encuentra el correo</p>';
  } catch (e) { x.innerHTML = `<p class="err">${escH(e.message)}</p>`; }
}
const SG_RAP = [['Recibido', 'Hola,\n\nRecibido, gracias. Te preparamos el presupuesto y te lo enviamos en breve.'],
  ['Faltan datos', 'Hola,\n\nPara poder pasarte el presupuesto necesitamos que nos indiques:\n- Cantidades\n- Medidas / formato\n- Plazo de entrega\n\nGracias.'],
  ['Te paso precio', 'Hola,\n\nTe adjuntamos el presupuesto que nos pediste. Cualquier duda nos dices.'],
  ['¿Seguimos?', 'Hola,\n\n¿Pudiste ver lo que nos comentabas? Quedamos pendientes para ponerlo en marcha.']];
function sgFirma() { try { return localStorage.getItem('pf_firma') || ''; } catch (_) { return ''; } }
function sgResp(it, x) {
  const firma = sgFirma() || 'Un saludo,\nJuan\nFolder Castellón\nWhatsApp 673 10 96 93 · www.foldercastellon.com';
  const asunto = /^\s*re\s*:/i.test(it.asunto || '') ? it.asunto : 'Re: ' + (it.asunto || '');
  x.innerHTML = `<form class="sg-resp"><div class="sg-rf"><label>Desde <select name="cuenta">${SG.cuentas.map(c => `<option ${c === it.cuenta ? 'selected' : ''}>${escH(c)}</option>`).join('')}</select></label>
      <label>Para <input name="para" value="${escH(it.de)}"></label><label>CC <input name="cc" placeholder="opcional"></label></div>
    <label>Asunto <input name="asunto" value="${escH(asunto)}"></label>
    <div class="ma-chips">${SG_RAP.map((r, k) => `<button type="button" class="lnk" data-r="${k}">${escH(r[0])}</button>`).join('')}</div>
    <textarea name="texto" rows="7" placeholder="Escribe la respuesta…"></textarea>
    <label>Firma <textarea name="firma" rows="3">${escH(firma)}</textarea></label>
    <label>Adjuntar <input type="file" name="adjuntos" multiple></label>
    <div><button class="ac-go">Enviar</button> <small class="muted">Sale desde la cuenta elegida, en el mismo hilo, y queda en Enviados (lo verás en Spark). Debajo va citado el correo del cliente.</small></div>
    <div class="sg-rr"></div></form>`;
  const f = x.querySelector('form');
  f.querySelectorAll('[data-r]').forEach(b => b.onclick = () => { f.texto.value = SG_RAP[+b.dataset.r][1]; f.texto.focus(); });
  f.onsubmit = async e => {
    e.preventDefault();
    if (!f.texto.value.trim()) return alertBox('Escribe la respuesta');
    if (!confirm(`¿Enviar la respuesta a ${f.para.value} desde ${f.cuenta.value}?`)) return;
    try { localStorage.setItem('pf_firma', f.firma.value); } catch (_) { }
    const fd = new FormData(f); fd.set('texto', f.texto.value.trim() + '\n\n' + f.firma.value.trim()); fd.delete('firma'); fd.set('mid', it.ultimo_id || it.mid);
    const bt = f.querySelector('.ac-go'); bt.disabled = true; f.querySelector('.sg-rr').textContent = '⏳ Enviando…';
    try {
      const r = await fetch('/api/seg/responder', { method: 'POST', body: fd, credentials: 'same-origin' });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.detail || ('Error ' + r.status));
      f.querySelector('.sg-rr').innerHTML = `<span class="ok-t">✅ Enviado${j.enviados ? ' (copia en Enviados)' : ''}${j.adjuntos.length ? ' con ' + j.adjuntos.length + ' adjunto(s)' : ''}</span>`;
      setTimeout(() => sgOpen(), 2500);
    } catch (er) { f.querySelector('.sg-rr').innerHTML = `<span class="err-t">❌ ${escH(er.message)}</span>`; bt.disabled = false; }
  };
}
// ---- llamadas de la secretaria IA ----
function sgLlamadaHtml(i) {
  const d = i.llamada;
  return `<div class="sg-2" style="background:#f3efff;border-radius:8px;padding:6px 9px;margin:4px 0">
    <b>📞 Llamada</b> · ${d.telefono ? `<a href="tel:${escH(d.telefono)}">${escH(d.telefono)}</a>` : '<span class="bdg b-bad">número oculto</span>'}
    ${d.cliente ? ` · <b>${escH(d.cliente)}</b>${d.contacto && d.contacto !== d.cliente ? ' (' + escH(d.contacto) + ')' : ''}${d.por_nombre ? ' <span class="muted">(por el nombre)</span>' : ''}` : (d.telefono ? ' · <span class="bdg">no lo tenemos por el teléfono</span>' : '')}
    <button class="lnk" data-a="ll_cli">👤 ${d.cliente ? 'No es este cliente' : '¿De qué cliente es?'}</button>
    ${d.telefono && !d.es_movil ? ` · <span class="muted">es un fijo${d.whatsapp ? ' — WhatsApp al móvil de ' + escH(d.whatsapp_de || 'la empresa') : ''}</span>` : ''}
    <div style="margin-top:3px">${escH(d.resumen || '')}</div></div>`;
}
function sgLlamadaCli(it, x) {
  if (x.dataset.v === 'cli' && x.innerHTML) { x.innerHTML = ''; x.dataset.v = ''; return; }
  x.dataset.v = 'cli';
  x.innerHTML = `<div style="margin:6px 0"><input id="llc-q" placeholder="Busca el cliente (nombre, CIF, email)…" style="width:100%;max-width:420px"> <div id="llc-r" style="margin-top:4px"></div>
    <small class="muted">Al elegirlo, el teléfono ${escH(it.llamada.telefono || '')} se guarda en su ficha y la próxima vez lo reconocerá solo.</small></div>`;
  const q = x.querySelector('#llc-q'), r = x.querySelector('#llc-r'); let tm;
  q.value = (it.llamada.resumen.match(/(?:desde|de)\s+([A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ'’.-]+(?:\s+[A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ'’.-]+){0,2})/) || [])[1] || '';
  const busca = async () => { if (q.value.trim().length < 2) { r.innerHTML = ''; return; }
    const L = await api('/api/pedidos/clientes?q=' + encodeURIComponent(q.value.trim()));
    r.innerHTML = L.length ? L.slice(0, 12).map(c => `<button class="lnk" data-p="${c.id}" style="display:block;text-align:left">${escH(c.display_name || c.nombre)}${c.city ? ' <span class="muted">· ' + escH(c.city) + '</span>' : ''}</button>`).join('') : '<span class="muted">Nada con ese nombre: prueba con otra palabra</span>';
    r.querySelectorAll('[data-p]').forEach(b => b.onclick = async () => {
      try { const res = await jpost('/api/seg/llamada/cliente', { clave: it.clave, partner_id: +b.dataset.p });
        it.llamada = res.llamada; x.innerHTML = ''; x.dataset.v = '';
        sgLista();
        alertBox(`Llamada asignada a ${res.llamada.cliente}` + (res.guardado ? ` · teléfono ${res.guardado} guardado en su ficha` : ''));
      } catch (e) { alertBox(e.message); } }); };
  q.oninput = () => { clearTimeout(tm); tm = setTimeout(busca, 300); }; q.focus(); busca();
}
function sgLlamadaBotones(i) {
  const d = i.llamada, w = !!d.whatsapp;
  return (w ? `<button class="ac-go" data-a="wa_llamada" title="Desde el WhatsApp del panel">💬 WhatsApp: «hemos recibido su llamada»</button>
      <button class="lnk" data-a="wa_pedido">✅ WhatsApp: pedido recibido</button><button class="lnk" data-a="wa_presupuesto">✅ WhatsApp: presupuesto recibido</button>` : '')
    + (d.telefono ? `<a class="lnk" href="tel:${escH(d.telefono)}">📞 Llamar</a>` : '')
    + (!w && d.email ? `<button class="ac-go" data-a="em_llamada" title="Desde info@ a ${escH(d.email)}">✉️ Email: «hemos recibido su llamada»</button>
      <button class="lnk" data-a="em_pedido">✅ Email: pedido recibido</button><button class="lnk" data-a="em_presupuesto">✅ Email: presupuesto recibido</button>` : '')
    + (w && d.email ? `<a class="lnk" href="mailto:${escH(d.email)}">✉️ Email</a>` : '')
    + '<button class="lnk" data-a="ver">🔎 Ver aviso</button>';
}
async function sgLlamadaWa(it, tipo, d) {
  const q = { llamada: 'el mensaje de «hemos recibido su llamada»', pedido: '«hemos recibido correctamente su pedido»', presupuesto: '«hemos recibido correctamente su solicitud de presupuesto»' }[tipo];
  if (!confirm(`¿Enviar por WhatsApp ${q} a ${it.llamada.cliente || it.llamada.telefono}?`)) return;
  d.style.opacity = .4;
  try {
    const r = await jpost('/api/seg/llamada/whatsapp', { clave: it.clave, tipo });
    d.remove(); SG.items = SG.items.filter(k => k.clave !== it.clave); sgTabs(); sgBadge();
    alertBox('✅ Enviado por WhatsApp' + (r.como === 'plantilla' ? ' (plantilla). Cuando conteste, lo verás en WhatsApp del panel.' : '.'));
  } catch (e) { d.style.opacity = 1; alertBox(e.message); }
}
function sgPres(it) {
  if ((PE.lin.length || PE.cli) && !confirm('En «Nuevo pedido» hay otro pedido a medias. ¿Lo cambio por este cliente?')) return;
  PE = { cli: null, lin: [], emp: PE.emp, ref: it.ref || '', nota: '', sg: { clave: it.clave, cliente: it.cliente, que: it.que, asunto: it.asunto, de: it.de } };
  if (it.ficha) PE.cli = { id: it.ficha.contacto || it.ficha.id, nombre: it.ficha.nombre, email: it.llamada ? (it.llamada.email || '') : it.de };
  peGuarda();
  location.hash = '#pedidos';
  if (!it.ficha) setTimeout(() => { const q = $('#pe-cq'); if (q) { q.value = (it.llamada ? (it.llamada.telefono || '').replace(/^\+34/, '') : (it.cli || it.nombre || it.de.split('@')[1] || '')).slice(0, 40); q.dispatchEvent(new Event('input')); q.focus(); } }, 400);
}
async function sgAccion(it, a, d) {
  const x = d.querySelector('.sg-x');
  if (a === 'ver') { if (x.dataset.v === 'ver' && x.innerHTML) { x.innerHTML = ''; x.dataset.v = ''; return; } x.dataset.v = 'ver'; return sgVer(it, x); }
  if (a === 'resp') { if (x.dataset.v === 'resp' && x.innerHTML) { x.innerHTML = ''; x.dataset.v = ''; return; } x.dataset.v = 'resp'; return sgResp(it, x); }
  if (a === 'pres') return sgPres(it);
  if (a.startsWith('wa_')) return sgLlamadaWa(it, a.slice(3), d);
  if (a.startsWith('em_')) {
    const tipo = a.slice(3), q = { llamada: '«hemos recibido su llamada, ¿en qué le podemos atender?»', pedido: '«hemos recibido su pedido»', presupuesto: '«hemos recibido su solicitud de presupuesto»' }[tipo];
    if (!confirm(`¿Enviar por email ${q} a ${it.llamada.email}?`)) return;
    try { await jpost('/api/seg/llamada/email', { clave: it.clave, tipo }); d.remove(); SG.items = SG.items.filter(x => x.clave !== it.clave); alertBox('Email enviado a ' + it.llamada.email); }
    catch (e) { alertBox(e.message); }
    return;
  }
  if (a === 'll_cli') return sgLlamadaCli(it, x);
  if (a === 'rapido') {   // hecho sin abrir: se quita al momento y se guarda por detrás
    d.style.opacity = .3; d.style.pointerEvents = 'none';
    try { await jpost('/api/seg/marca', { claves: [it.clave], estado: 'hecho' }); d.remove(); SG.items = SG.items.filter(x => x.clave !== it.clave); SG.avisos = SG.avisos.filter(x => x.clave !== it.clave); sgTabs(); sgBadge(); }
    catch (e) { d.style.opacity = 1; d.style.pointerEvents = ''; alertBox(e.message); }
    return;
  }
  if (a === 'alm') {
    x.dataset.v = 'alm';
    x.innerHTML = `<div class="sg-rec"><input class="sg-nt" style="flex:1" placeholder="Nota para almacén (opcional): qué preparar, para cuándo…"><button class="ac-go">📦 Pasar a almacén</button>
      <small class="muted">Le sale directamente en su panel, con los adjuntos. Aquí queda como hecho.</small></div>`;
    x.querySelector('.ac-go').onclick = async () => {
      d.style.opacity = .3;
      try { await jpost('/api/seg/a_almacen', { clave: it.clave, nota: x.querySelector('.sg-nt').value.trim() });
        d.remove(); SG.items = SG.items.filter(k => k.clave !== it.clave); sgTabs(); sgBadge(); }
      catch (e) { d.style.opacity = 1; alertBox(e.message); }
    };
    return;
  }
  if (a === 'compras') {
    if (!confirm(`¿Pasar ${it.pdfs.length > 1 ? 'los ' + it.pdfs.length + ' PDF' : 'el PDF ' + it.pdfs[0].nombre} a Compras como factura de proveedor? El correo queda como hecho.`)) return;
    d.style.opacity = .3;
    try { const r = await jpost('/api/seg/a_compras', { clave: it.clave, mids: [...new Set(it.pdfs.map(p => p.mid))] });
      d.remove(); SG.items = SG.items.filter(x => x.clave !== it.clave); sgTabs(); sgBadge();
      alertBox(`✓ ${r.pdfs.length} PDF en Compras: se están leyendo y saldrán en su bandeja.`);
    } catch (e) { d.style.opacity = 1; alertBox(e.message); }
    return;
  }
  if (a === 'rec') {
    x.dataset.v = 'rec';
    x.innerHTML = `<div class="sg-rec"><label>Recordar el <input type="date" value="${sgHoy(3)}"></label>${[1, 3, 7, 15].map(n => `<button class="lnk" data-n="${n}">+${n} d</button>`).join('')}
      <input class="sg-nt" placeholder="Nota (qué falta, a quién llamar…)" value="${escH((it.marca && it.marca.nota) || '')}"><button class="ac-go">Guardar</button></div>`;
    const di = x.querySelector('input[type=date]');
    x.querySelectorAll('[data-n]').forEach(b => b.onclick = () => di.value = sgHoy(+b.dataset.n));
    x.querySelector('.ac-go').onclick = () => sgMarca([it.clave], 'recordar', { recordar: di.value, nota: x.querySelector('.sg-nt').value });
    return;
  }
  try { await sgMarca([it.clave], a); } catch (e) { alertBox(e.message); }
}
$('#sg-q').oninput = () => sgLista();
$('#sg-ftipo').onchange = e => { SG_TIPO = e.target.value; sgTabs(); sgLista(); };
$('#sg-fcta').onchange = e => { SG_CTA = e.target.value; sgTabs(); sgLista(); };
$('#sg-dorm').onchange = () => { sgTabs(); sgLista(); };
$('#sg-rec').onclick = () => sgOpen(true);
document.querySelectorAll('#sg-sel [data-bulk]').forEach(b => b.onclick = async () => {
  const ks = [...$('#sg-l').querySelectorAll('.sg-ck input:checked')].map(c => c.dataset.k);
  if (!ks.length) return;
  if (!confirm(`¿Archivar ${ks.length} correos?`)) return;
  try { await sgMarca(ks, b.dataset.bulk); } catch (e) { alertBox(e.message); }
});
async function sgArchAntes() {
  const f = prompt('Archivar de golpe todo lo de esta lista ANTERIOR a la fecha (AAAA-MM-DD). Si un cliente vuelve a escribir sobre algo archivado, vuelve a salir.', sgHoy(-30));
  if (!f || !/^\d{4}-\d{2}-\d{2}$/.test(f.trim())) return;
  const ks = sgDe(SG_T).filter(i => i.fecha < f.trim()).map(i => i.clave);
  if (!ks.length) return alertBox('No hay nada anterior a esa fecha en esta lista');
  if (!confirm(`¿Archivar ${ks.length} correos anteriores al ${fdate(f.trim())}?`)) return;
  try { await sgMarca(ks, 'archivado'); } catch (e) { alertBox(e.message); }
}
$('#sg-leer').onclick = async () => {
  const d = prompt('¿Desde qué fecha leo el correo? (AAAA-MM-DD). Lee entrada y enviados de todas las cuentas; la primera vez tarda un rato.', SG.desde || '2026-01-01');
  if (!d) return;
  try { await jpost('/api/seg/leer', { desde: d }); sgOpen(); } catch (e) { alertBox(e.message); }
};
/* cuentas de correo */
const SG_SPARK = ['foldercastellon.es', 'regalosfolder.es', 'distripluslevante.es', 'foldercs.es'].map(d => 'info' + String.fromCharCode(64) + d);
async function sgCuentas() {
  const L = await api('/api/seg/cuentas').catch(() => []);
  $('#sg-cl').innerHTML = L.length ? L.map(c => `<div class="sg-cta">🟢 <b>${escH(c.correo)}</b> <span class="muted">${escH(c.servidor)}</span> <button class="lnk del" data-q="${escH(c.correo)}">quitar</button></div>`).join('')
    : '<p class="muted">Todavía no hay ninguna. Añádelas una a una:</p>';
  const faltan = SG_SPARK.filter(x => !L.some(c => c.correo === x));
  $('#sg-dl').innerHTML = faltan.map(x => `<option value="${x}">`).join('');
  if (faltan.length && !$('#sg-cm').value) $('#sg-cm').value = faltan[0];
  $('#sg-cl').querySelectorAll('[data-q]').forEach(b => b.onclick = async () => { if (!confirm('¿Dejar de leer ' + b.dataset.q + '?')) return; await jpost('/api/seg/cuentas/quitar', { correo: b.dataset.q }); sgCuentas(); });
  return L;
}
$('#sg-cbtn').onclick = () => { const p = $('#sg-ctas'); p.hidden = !p.hidden; if (!p.hidden) sgCuentas(); };
$('#sg-cf').onsubmit = async e => {
  e.preventDefault(); const r = $('#sg-cr'); r.textContent = '⏳ Probando…'; r.className = 'muted';
  try { const x = await jpost('/api/seg/cuentas', { correo: $('#sg-cm').value, clave: $('#sg-cp').value, servidor: $('#sg-cs').value });
    r.textContent = `✅ ${x.correo} conectada (${x.proveedor || x.servidor}, ${x.bandeja} correos en la bandeja)`; r.className = 'ok-t';
    $('#sg-cp').value = ''; $('#sg-cm').value = ''; $('#sg-cs').value = ''; await sgCuentas(); sgOpen(); }
  catch (er) { r.textContent = '❌ ' + er.message; r.className = 'err-t'; $('#sg-cp').value = ''; }
};

// ── 📎 ORD que mandan los clientes: se busca su pedido y se pone sola; si hay dudas se abre el correo y sus pedidos ──
async function ordBox(revisar) {
  const v = $('#v-sg'); if (!v) return;
  let B = $('#ord-box');
  if (!B) { B = document.createElement('details'); B.id = 'ord-box'; B.style.cssText = 'margin:0 0 10px;padding:10px 12px;border-radius:12px;background:#fff8e6;border-left:5px solid #f39200'; v.insertBefore(B, v.firstChild); }
  let D; try { D = await api('/api/ords' + (revisar ? '?revisar_ya=1' : '')); } catch (e) { B.hidden = true; return; }
  const L = D.ords.filter(o => o.estado !== 'descartada'), dud = L.filter(o => o.estado === 'dudas'), puestas = L.filter(o => o.estado === 'puesta');
  // las que ya tienen la factura enviada (o el pedido cancelado) ya no hay que hacer nada: van a «hechas»
  const ok = puestas.filter(o => !['enviada', 'cancelado'].includes(o.sigue)), hechas = puestas.filter(o => ['enviada', 'cancelado'].includes(o.sigue));
  const SC = { pedido: '#1a4c8a', borrador: '#b45309', sin_enviar: '#b00020', no_subida: '#b45309', enviada: '#188038', cancelado: '#777' };
  const abierto = B.open || !!dud.length;
  B.hidden = false;
  const fila = o => `<tr data-h="${escH(o.hist_id)}" style="cursor:pointer"><td><b>${escH(o.ord)}</b></td><td>${o.pedido ? '→ <b>' + escH(o.pedido) + '</b>' : '<span style="color:#b45309">sin pedido</span>'}</td>
      <td><small>${escH(o.de || '')}</small><br><small class="muted">${escH(o.asunto || '')}</small></td><td><small class="muted">${escH(o.nota || '')}</small>${o.sigue_txt ? `<br><b style="color:${SC[o.sigue] || '#333'};font-size:.9em">${escH(o.sigue_txt)}</b>` : ''}</td><td><button class="btn">📖 Abrir</button></td></tr>`;
  B.innerHTML = `<summary style="cursor:pointer"><b>📎 ORD recibidas por correo</b> · ${ok.length} puestas pendientes de facturar o enviar${dud.length ? ` · <b style="color:#b45309">${dud.length} por decidir</b>` : ''} <span class="muted">(últimos 30 días)</span>
      <button class="lnk" id="ord-rev" style="margin-left:8px">🔄 revisar ahora</button></summary>
    <div id="ord-det"></div>
    ${dud.length ? `<h4 style="margin:8px 0 4px">Por decidir <small class="muted">(pulsa para ver el correo y los pedidos del cliente)</small></h4><table class="co-t"><tbody>${dud.map(fila).join('')}</tbody></table>` : ''}
    <p class="muted" style="margin:6px 0;font-size:.9em">ℹ️ Poner la ORD solo la <b>escribe en el pedido y en su factura</b> (si ya existe). <b>No factura ni envía nada.</b> Cada una se queda en «Puestas» diciendo lo que falta, y pasa sola a «Hechas» cuando la factura con esa ORD está enviada y el portal de Gimeno ya la tiene.</p>
    ${ok.length ? `<h4 style="margin:10px 0 4px">Puestas · falta facturar o enviar</h4><table class="co-t"><tbody>${ok.map(fila).join('')}</tbody></table>` : ''}
    ${hechas.length ? `<details style="margin-top:8px"><summary class="muted" style="cursor:pointer">✅ Hechas: ORD puesta, factura enviada y en el portal (${hechas.length})</summary><table class="co-t"><tbody>${hechas.map(fila).join('')}</tbody></table></details>` : ''}
    ${!L.length ? '<p class="muted">Todavía no ha llegado ninguna ORD.</p>' : ''}`;
  B.open = abierto;
  $('#ord-rev').onclick = e => { e.preventDefault(); B.open = true; ordBox(true); };
  B.querySelectorAll('tr[data-h]').forEach(t => t.onclick = () => ordAbrir(t.dataset.h));
}
async function ordAbrir(h) {
  const W = $('#ord-det'); W.innerHTML = '<p class="muted">Abriendo el correo y buscando los pedidos del cliente…</p>'; W.scrollIntoView({ behavior: 'smooth', block: 'start' });
  let d; try { d = await api('/api/ords/detalle?hist_id=' + encodeURIComponent(h)); } catch (e) { W.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  const [cuerpo, citado] = (d.texto || '').split('[mensaje citado]');
  const est = { draft: 'presupuesto', sent: 'presupuesto enviado', sale: 'pedido' };
  const ped = p => `<div class="card" style="padding:8px 10px;margin:0 0 8px;${p.pedido === d.pedido ? 'border:2px solid #1e8e3e' : ''}">
      <div style="display:flex;justify-content:space-between;gap:6px;flex-wrap:wrap"><div>${p.tipo === 'factura' ? '<span class="bdg b-warn">🚩 Factura rechazada</span> ' : ''}<b>${escH(p.pedido)}</b>${p.origen ? ` <small class="muted">(${escH(p.origen)})</small>` : ''} · ${escH(p.empresa)} · ${p.fecha.split('-').reverse().join('/')} · <b>${eur(p.importe)}</b> <small class="muted">${est[p.estado] || p.estado}</small>
        <br>${p.entrega ? `<b style="font-size:15px;color:#0b57d0">📍 ${escH(p.entrega)}</b> <small class="muted">${escH(p.cliente.split(',')[0])}</small>` : `<small>${escH(p.cliente)}</small>`}${p.otra ? ` <small style="color:#b00020">· ya tiene ref. ${escH(p.otra)}</small>` : ''}${(p.por || []).length ? ` <small class="ok-t">· ${escH(p.por.join(', '))}</small>` : ''}</div>
        <div><button class="ac-go" ${p.tipo === 'factura' ? 'data-f' : 'data-o'}="${p.id}">Poner ORD aquí</button> <a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/${p.tipo === 'factura' ? 'account.move' : 'sale.order'}/${p.id}">Odoo</a></div></div>
      <table class="co-t" style="margin-top:4px;font-size:13px"><tbody>${(p.lineas || []).map(l => l.seccion ? `<tr><td colspan="4"><b>${escH(l.art)}</b></td></tr>`
        : `<tr><td>${escH(l.art)}</td><td style="text-align:right">${+l.cant}</td><td style="text-align:right">${eur(l.precio)}</td><td style="text-align:right">${eur(l.imp)}</td></tr>`).join('') || '<tr><td class="muted">Sin líneas</td></tr>'}</tbody></table></div>`;
  const pinta = lista => {
    W.innerHTML = `<div style="background:#fff;border:1px solid #e4e1da;border-radius:12px;padding:10px;margin:8px 0">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap">
        <div style="font-size:16px">ORD <input id="ord-in" value="${escH(d.ord)}" style="font-size:16px;font-weight:bold;width:180px"> ${d.ya_usada ? `<span class="bdg b-warn">ya puesta en ${escH(d.ya_usada)}</span>` : ''}</div>
        <div><button class="lnk del" id="ord-x">no es de ningún pedido</button> <button class="lnk" id="ord-c">✕ cerrar</button></div></div>
      <div style="display:flex;gap:12px;flex-wrap:wrap;margin-top:8px">
        <div style="flex:1 1 380px;min-width:0"><h4 style="margin:0 0 4px">✉️ ${escH(d.asunto || '(sin asunto)')}</h4><div class="muted">De <b>${escH(d.de || '')}</b> · ${escH(d.fecha)}</div>
          <div class="ma-txt" style="max-height:520px;overflow:auto;margin-top:6px">${escH(cuerpo || '').replace(/\n/g, '<br>')}${citado ? `<details><summary class="muted">mensaje citado</summary>${escH(citado).replace(/\n/g, '<br>')}</details>` : ''}</div></div>
        <div style="flex:1 1 380px;min-width:0"><h4 style="margin:0 0 4px">🛒 Pedidos abiertos y facturas rechazadas del cliente <small class="muted">${escH(d.cliente || '')}</small></h4>
          <div style="margin-bottom:6px"><input id="ord-bq" placeholder="Buscar otro pedido (S03xxx, cliente o dirección de entrega: almunia…)" style="width:100%"></div>
          <div style="max-height:520px;overflow:auto">${lista.length ? lista.map(ped).join('') : '<p class="muted">No tiene pedidos abiertos sin ORD. Búscalo arriba.</p>'}</div></div></div></div>`;
    $('#ord-c').onclick = () => W.innerHTML = '';
    $('#ord-x').onclick = async () => { try { await jpost('/api/ords/descartar', { hist_id: h }); W.innerHTML = ''; ordBox(); } catch (e) { alertBox(e.message); } };
    W.querySelectorAll('[data-f]').forEach(b => b.onclick = async () => {
      const o = $('#ord-in').value.trim(); if (!o) return alertBox('Escribe la ORD');
      b.disabled = true;
      try { const r = await jpost('/api/ords/poner', { hist_id: h, move_id: +b.dataset.f, ord: o, forzar: 1 });
        alertBox(`${o} puesta en la factura ${r.pedido}` + (r.pedidos.length ? ` y en el pedido ${r.pedidos.join(', ')}` : '') + '. Ahora vuelve a mandarla desde Cruce Gimeno.'); W.innerHTML = ''; ordBox(); }
      catch (e) { alertBox(e.message); b.disabled = false; } });
    W.querySelectorAll('[data-o]').forEach(b => b.onclick = async () => {
      const o = $('#ord-in').value.trim(); if (!o) return alertBox('Escribe la ORD');
      b.disabled = true;
      try { const r = await jpost('/api/ords/poner', { hist_id: h, order_id: +b.dataset.o, ord: o });
        alertBox(`${o} puesta en ${r.pedido}` + (r.facturas.length ? ` y en la factura ${r.facturas.join(', ')}` : '')); W.innerHTML = ''; ordBox(); }
      catch (e) { if (/ya está puesta/.test(e.message) && confirm(e.message + '. ¿Ponerla igualmente?')) {
          try { const r = await jpost('/api/ords/poner', { hist_id: h, order_id: +b.dataset.o, ord: o, forzar: 1 }); alertBox(`${o} puesta en ${r.pedido}`); W.innerHTML = ''; ordBox(); } catch (e2) { alertBox(e2.message); } }
        else alertBox(e.message); b.disabled = false; } });
    const q = $('#ord-bq'); let t;
    q.onkeydown = e => { if (e.key !== 'Enter') return; clearTimeout(t); t = setTimeout(async () => { try { const r = await api('/api/ords/buscar_pedido?q=' + encodeURIComponent(q.value)); pinta(r); } catch (er) { alertBox(er.message); } }, 10); };
  };
  pinta(d.pedidos || []);
}
