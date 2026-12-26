// Cruce de facturas INGRAF ↔ e-Factura Grupo Gimeno: resumen de deuda, bandeja de rechazadas por subsanar, historial
const CR_BLOQUES = [['no_subida', 'No subidas', '#d93025'], ['rechazada', 'Rechazadas', '#b00020'], ['pendiente', 'Pendientes de conformidad', '#e37400'],
  ['tramite', 'En trámite', '#1a73e8'], ['conforme', 'Conformes para pagar', '#188038']];
const CR_GEST = { pendiente: ['Por subsanar', '#b00020'], escrito: ['Escrito al cliente · esperando respuesta', '#e37400'], contestada: ['💬 El cliente ha contestado', '#1a73e8'],
  corregida: ['Corregida', '#e37400'], reenviada: ['Reenviada', '#1a73e8'], resuelta: ['Resuelta', '#188038'] };
let CR = null, CR_T = null, CR_SEL = 'rechazada';

// Aviso en todo el panel cuando un cliente contesta a una subsanación (y el número del menú)
async function crAvisos() {
  let a; try { a = await api('/api/cruce/avisos'); } catch (e) { return; }
  const nb = $('#nb-cr'); if (nb) { nb.textContent = a.abiertas; nb.hidden = !a.abiertas; }
  let t = $('#cr-toast');
  if (!a.respuestas.length) { if (t) t.remove(); return; }
  if (!t) { t = document.createElement('div'); t.id = 'cr-toast'; document.body.appendChild(t); }
  t.style.cssText = 'position:fixed;right:18px;bottom:18px;z-index:9999;max-width:420px;background:#fff;border:2px solid #1a73e8;border-radius:12px;box-shadow:0 10px 30px rgba(0,0,0,.25);padding:12px 14px';
  t.innerHTML = `<div style="display:flex;justify-content:space-between;gap:8px"><b style="color:#1a73e8">💬 Respuestas a subsanaciones</b><a href="#" id="cr-tx" title="Ocultar hasta la próxima" style="text-decoration:none">✕</a></div>
    ${a.respuestas.slice(0, 4).map(r => `<div style="margin-top:6px"><b>${escH(r.quien)}</b> ha contestado a la <b>${escH(r.numero)}</b><br><small class="muted">${escH(r.cliente)} · ${escH(fdate(r.fecha))} ${escH(r.fecha.slice(11, 16))}</small>
      <div><a class="btn" style="margin-top:4px" href="#cruce?n=${encodeURIComponent(r.numero)}">🚩 Ir a subsanar</a></div></div>`).join('')}`;
  t.querySelector('#cr-tx').onclick = e => { e.preventDefault(); t.remove(); };
  t.querySelectorAll('a.btn').forEach(b => b.onclick = () => t.remove());
}

async function crOpen() {
  const el = $('#cr');
  if (!CR) el.innerHTML = '<p class="muted">Cargando…</p>';
  try { CR = await api('/api/cruce'); } catch (e) { el.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  crPinta();
  clearTimeout(CR_T);
  if (CR.estado.corriendo) CR_T = setTimeout(() => { if (location.hash.startsWith('#cruce')) crOpen(); }, 4000);
}

function crPinta() {
  const el = $('#cr'), r = CR.resultado, E = CR.estado;
  const todas = CR.rechazadas.filter(x => x.gestion !== 'resuelta');
  const HECHO = ['corregida', 'reenviada'];
  const pend = todas.filter(x => !HECHO.includes(x.gestion));
  const VER = window.CR_VER || 'pend';   // las corregidas/reenviadas no se ven salvo que se elijan arriba
  const abiertas = VER === 'pend' ? pend : VER === 'todas' ? todas : todas.filter(x => x.gestion === VER);
  const nb = $('#nb-cr'); if (nb) { nb.textContent = pend.length + CR.sin_ord.length; nb.hidden = !(pend.length + CR.sin_ord.length); }
  let h = `<div class="cr-top" style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-bottom:12px">
    <a class="btn" href="https://miacceso.e-factura.net/jsp/GGIMENO/acceso.jsp?psiLang=1&ServerPropertiesFile=gimeno.properties" target="_blank" rel="noopener">🔗 Conectar con Grupo Gimeno</a>
    <button class="btn" id="cr-act" ${E.corriendo || !CR.configurado ? 'disabled' : ''}>🔄 Actualizar desde el portal</button>
    ${r ? `<a class="btn ghost" href="/cruce/informe?tipo=resumen" target="_blank">🖨 Resumen de deuda (PDF)</a>
      <a class="btn ghost" href="/cruce/informe?tipo=no_subidas" target="_blank">🖨 No subidas</a>
      <a class="btn ghost" href="/cruce/informe?tipo=prevision" target="_blank">🖨 Previsión de cobro</a>` : ''}
    ${CR.admin ? '<button class="btn ghost" id="cr-cfg">⚙️ Ajustes del portal</button>' : ''}
    <small class="muted">${E.corriendo ? `⏳ ${escH(E.fase)}…` : r ? `Último cruce: ${escH(r.fecha)} · ${r.n_portal} facturas leídas del portal` : 'Aún no se ha hecho ningún cruce'}</small></div>`;
  if (E.error) h += `<div class="err" style="margin-bottom:10px">⚠️ ${escH(E.error)}</div>`;
  if (!CR.configurado) h += `<div style="background:#fff4e5;border:1px solid #f0b429;border-radius:8px;padding:10px 12px;margin-bottom:12px">
    Para que el panel lea el portal solo, ${CR.admin ? 'pon el usuario y la contraseña del portal en <b>⚙️ Ajustes del portal</b>.' : 'el administrador tiene que poner el usuario y la contraseña del portal.'}
    Mientras, con «Conectar con Grupo Gimeno» abres el portal.</div>`;
  h += '<div id="cr-cfgbox"></div>';
  // bandeja por subsanar
  h += `<h2 style="margin:6px 0">🚩 Por subsanar <small class="muted">(se quitan solas cuando el portal las da por buenas)</small></h2>`;
  const nCor = todas.filter(x => x.gestion === 'corregida').length, nRe = todas.filter(x => x.gestion === 'reenviada').length;
  h += `<div class="cr-ver" style="display:flex;gap:6px;flex-wrap:wrap;margin:4px 0 8px">${[['pend', `🚩 Por subsanar (${pend.length})`], ['corregida', `✏️ Corregidas (${nCor})`], ['reenviada', `📨 Reenviadas (${nRe})`], ['todas', `Todas (${todas.length})`]]
    .map(([k, t]) => `<button class="chip${VER === k ? ' on' : ''}" data-ver="${k}" style="padding:4px 10px;border-radius:14px;border:1px solid #cfc9bd;background:${VER === k ? '#4c1d70;color:#fff' : '#fff'};cursor:pointer">${t}</button>`).join('')}</div>`;
  if (!abiertas.length && !(VER === 'pend' && CR.sin_ord.length)) h += `<p class="muted">${VER === 'pend' ? 'No hay nada por subsanar. 👍' : 'No hay ninguna en este estado.'}</p>`;
  h += abiertas.map(x => `<div class="cr-r" data-n="${escH(x.numero)}" style="border:1px solid #e4e1da;border-left:5px solid ${CR_GEST[x.gestion][1]};border-radius:8px;padding:10px 12px;margin:6px 0;background:#fff">
      <div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap"><b>${escH(x.numero)} · ${escH(x.cliente)}</b><b>${eur(x.importe)}</b></div>
      ${x.entrega ? `<div style="color:#4c1d70;font-weight:600;font-size:.92em">📍 ${escH(x.entrega)}</div>` : ''}
      <div style="color:#b00020;margin:4px 0">❌ ${escH(x.motivo || 'Rechazada (sin motivo en el portal)')}</div>
      ${x.lineas ? `<div style="margin:6px 0;padding:8px 10px;background:#faf9fc;border-radius:8px">
        <div style="display:flex;gap:16px;flex-wrap:wrap;font-size:13px;margin-bottom:4px"><span>ORD: <b style="font-size:15px">${escH(x.ord || '— sin ORD —')}</b>${!x.ord || /^S\d{4,}$/i.test(x.ord.trim()) ? ' <b style="color:#b00020">⚠️ ' + (x.ord ? 'es nuestro nº de pedido, no la ORD del cliente' : 'falta la ORD') + '</b>' : ''}</span>
          <span>Fecha factura: <b>${fdate(x.fecha_fac)}</b></span>${x.pedido ? `<span>Pedido: <b>${escH(x.pedido)}</b></span>` : ''}<span>Base: <b>${eur(x.base)}</b> · Total: <b>${eur(x.total_fac)}</b></span></div>
        <table style="width:100%;font-size:13px;border-collapse:collapse">${x.lineas.map(l => `<tr style="border-top:1px solid #ece9f2"><td style="padding:3px 4px">${escH(l.nombre)}</td>
          <td style="text-align:right;white-space:nowrap;padding:3px 4px">${+l.cant} × ${eur(l.precio)}${l.dto ? ` −${+l.dto}%` : ''}</td><td style="text-align:right;white-space:nowrap;padding:3px 4px"><b>${eur(l.subtotal)}</b></td></tr>`).join('')}</table></div>` : ''}
      <div style="font-weight:600;color:${CR_GEST[x.gestion][1]}">${escH(CR_GEST[x.gestion][0])}</div>
      <small class="muted">Rechazada desde ${escH(fdate(x.primera))}</small>
      ${(x.log || []).map(l => `<div style="margin-top:6px;padding:8px 10px;border-radius:8px;background:${l.tipo === 'respuesta' ? '#e8f0fe' : '#f6f4f9'}">
        <small><b>${l.tipo === 'respuesta' ? '💬 Respuesta de ' + escH(l.quien) : '📨 Enviado por ' + escH(l.quien) + ' a ' + escH(l.para)}</b> · ${escH(fdate(l.fecha))} ${escH(l.fecha.slice(11, 16))}</small>
        <details ${l.tipo === 'respuesta' ? 'open' : ''}><summary class="muted" style="font-size:12px">${escH(l.asunto || '')}</summary><div style="white-space:pre-wrap;font-size:13px;margin-top:4px">${escH((l.texto || '').slice(0, 3000))}</div></details></div>`).join('')}
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px">
        <button class="btn" data-a="escribir">✉️ ${x.log && x.log.length ? 'Volver a escribir al cliente' : 'Escribir al cliente'}</button>
        ${x.move_id ? `<a class="btn ghost" target="_blank" rel="noopener" href="${ODOO}/odoo/account.move/${x.move_id}">Abrir en Odoo</a>` : ''}</div>
      <div class="cr-box"></div></div>`).join('');
  if (VER === 'pend' && CR.sin_ord.length) h += `<div style="border:1px solid #e4e1da;border-left:5px solid #e37400;border-radius:8px;padding:10px 12px;margin:6px 0;background:#fff">
      <b>📝 Borradores sin ORD (no se pueden enviar al grupo)</b>
      ${CR.sin_ord.map(b => `<div style="display:flex;justify-content:space-between;gap:8px;margin-top:4px"><span><a target="_blank" rel="noopener" href="${ODOO}/odoo/account.move/${b.move_id}">${escH(b.cliente)}</a>${b.entrega ? ` <small style="color:#4c1d70">📍 ${escH(b.entrega)}</small>` : ''}</span><span>${eur(b.total)}</span></div>`).join('')}</div>`;
  const hechas = CR.rechazadas.filter(x => x.gestion === 'resuelta');
  if (hechas.length) h += `<details style="margin:6px 0"><summary class="muted">✅ Resueltas en los últimos 30 días (${hechas.length})</summary>${hechas.map(x => `<div style="padding:3px 0">${escH(x.numero)} · ${escH(x.cliente)} · ${eur(x.importe)} · resuelta el ${escH(fdate(x.resuelta))}</div>`).join('')}</details>`;
  // resumen
  if (r) {
    h += `<h2 style="margin:18px 0 6px">💶 Lo que nos debe el grupo: ${eur(r.total)} <small class="muted">en ${r.n} facturas · parado por gestión ${eur(r.parado)}</small></h2>
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:8px">${CR_BLOQUES.map(([k, n, c]) => `
        <button class="cr-b" data-b="${k}" style="text-align:left;border:2px solid ${CR_SEL === k ? c : '#e4e1da'};border-radius:10px;padding:10px;background:#fff;cursor:pointer">
          <div style="color:${c};font-weight:700">${n}</div><div style="font-size:20px;font-weight:700">${eur(r.totales[k])}</div><small class="muted">${r.bloques[k].length} facturas</small></button>`).join('')}</div>`;
    const env = ['no_subida', 'rechazada'].includes(CR_SEL);
    const tras = x => env && x.ultimo_envio && r.fecha && x.ultimo_envio.fecha > r.fecha;   // reenviada después del último cruce: a la espera
    const xs = [...(r.bloques[CR_SEL] || [])].sort((a, b) => tras(a) - tras(b));
    const ue = x => x.ultimo_envio ? `${fdate(x.ultimo_envio.fecha)} ${x.ultimo_envio.fecha.slice(11, 16)}<br><small class="muted">${x.ultimo_envio.desde === 'panel' ? 'panel · ' + escH(x.ultimo_envio.quien || '') : 'desde Odoo'}</small>` : '<small class="muted">no consta</small>';
    h += `<table class="tbl" style="width:100%;margin-top:10px"><thead><tr><th>Factura</th><th>Cliente</th><th>Fecha</th><th>Vence</th><th>ORD</th><th>Estado en el portal</th>${env ? '<th>Último envío</th><th></th>' : ''}<th style="text-align:right">Pendiente</th></tr></thead><tbody>
      ${xs.map(x => `<tr${tras(x) ? ' style="opacity:.55;background:#eef4ff"' : ''}><td><a target="_blank" rel="noopener" href="${ODOO}/odoo/account.move/${x.move_id}">${escH(x.numero)}</a>${x.abono ? ' <small>(abono)</small>' : ''}</td><td>${escH(x.cliente)}${x.entrega ? `<br><small style="color:#4c1d70;font-weight:600">📍 ${escH(x.entrega)}</small>` : ''}</td>
        <td>${fdate(x.fecha)}</td><td>${fdate(x.vence)}</td><td>${escH(x.ord || '—')}</td><td>${tras(x) ? '<b style="color:#1a73e8">📨 Ya reenviada: saldrá de aquí cuando el próximo cruce la vea subida</b><br><small class="muted">antes: </small>' : ''}${escH(x.motivo || x.estado_portal || 'No está en el portal')}</td>
        ${env ? `<td>${ue(x)}</td><td><button class="btn ghost cr-re" data-id="${x.move_id}" data-n="${escH(x.numero)}">📤 Reenviar</button></td>` : ''}
        <td style="text-align:right">${eur(x.pendiente)}</td></tr>`).join('') || `<tr><td colspan="${env ? 9 : 7}" class="muted">Ninguna</td></tr>`}</tbody></table>
      ${env ? '<small class="muted">Al reenviar, cuando un cruce la encuentre subida en el portal desaparecerá de aquí.</small>' : ''}`;
    if (r.solo_portal.length) h += `<details style="margin-top:8px"><summary class="muted">En el portal pero no las encuentro en Odoo (${r.solo_portal.length})</summary>
      ${r.solo_portal.map(p => `<div>${escH(p.numero)} · ${escH(p.receptor)} · ${escH(p.estado)} · ${eur(p.importe)}</div>`).join('')}</details>`;
  }
  // historial
  h += `<h2 style="margin:18px 0 6px">📈 Cruces anteriores</h2><table class="tbl"><thead><tr><th>Fecha</th><th style="text-align:right">Deuda</th><th style="text-align:right">Facturas</th><th style="text-align:right">Parado por gestión</th></tr></thead><tbody>
    ${CR.historial.map(c => `<tr><td>${escH(c.fecha.slice(0, 10).split('-').reverse().join('/'))}</td><td style="text-align:right">${eur(c.total)}</td><td style="text-align:right">${c.n}</td><td style="text-align:right">${eur(c.parado)}</td></tr>`).join('')}</tbody></table>`;
  el.innerHTML = h;
  el.querySelectorAll('.cr-ver [data-ver]').forEach(b => b.onclick = () => { window.CR_VER = b.dataset.ver; crPinta(); });
  // las respuestas que se ven aquí quedan como vistas (deja de salir el aviso) y, si se viene de un aviso, se va directo a esa factura
  abiertas.filter(x => x.gestion === 'contestada').forEach(x => jpost(`/api/cruce/visto/${encodeURIComponent(x.numero)}`, {}).then(() => typeof crAvisos === 'function' && crAvisos()).catch(() => {}));
  const ir = new URLSearchParams(location.hash.split('?')[1] || '').get('n');
  if (ir) { const t = [...el.querySelectorAll('.cr-r')].find(c => c.dataset.n === ir); if (t) { t.scrollIntoView({ behavior: 'smooth', block: 'center' }); t.style.boxShadow = '0 0 0 4px #F27C24'; setTimeout(() => t.style.boxShadow = '', 4000); } }
  const act = $('#cr-act'); if (act) act.onclick = async () => {
    // se lee el portal (tarda unos segundos) y al acabar se dice qué ha cambiado, para que se vea que ha hecho algo
    const foto = () => { const r = CR.resultado || { bloques: {} }; const o = {}; CR_BLOQUES.forEach(([k]) => o[k] = new Set((r.bloques[k] || []).map(x => x.numero))); return o; };
    const antes = foto(); act.disabled = true; act.textContent = '⏳ Leyendo el portal…';
    try {
      await jpost('/api/cruce/actualizar', {});
      for (let i = 0; i < 60; i++) { await new Promise(r => setTimeout(r, 2500)); CR = await api('/api/cruce'); if (!CR.estado.corriendo) break;
        act.textContent = `⏳ ${CR.estado.fase}…`; }
      crPinta();
      if (CR.estado.error) return alertBox('⚠️ No se ha podido leer el portal: ' + CR.estado.error);
      const desp = foto(), nom = Object.fromEntries(CR_BLOQUES.map(([k, n]) => [k, n])), cambios = [];
      CR_BLOQUES.forEach(([k]) => { const nuevas = [...desp[k]].filter(n => !antes[k].has(n)), fuera = [...antes[k]].filter(n => !desp[k].has(n));
        if (nuevas.length) cambios.push(`➕ ${nom[k]}: ${nuevas.join(', ')}`); if (fuera.length) cambios.push(`➖ Salen de ${nom[k]}: ${fuera.join(', ')}`); });
      alertBox(`✅ Portal leído a las ${CR.resultado.fecha.slice(11, 16)} · ${CR.resultado.n_portal} facturas.\n\n` + (cambios.length ? cambios.join('\n') : 'No ha cambiado nada desde el último cruce: el portal sigue diciendo lo mismo (a veces Gimeno tarda en procesar lo que se reenvía).'));
    } catch (e) { alertBox(e.message); crOpen(); } };
  el.querySelectorAll('.cr-b').forEach(b => b.onclick = () => { CR_SEL = b.dataset.b; crPinta(); });
  el.querySelectorAll('.cr-re').forEach(b => b.onclick = async () => {
    if (!confirm(`¿Volver a enviar la factura ${b.dataset.n} al correo de facturas del cliente?`)) return;
    b.disabled = true; b.textContent = 'Enviando…';
    try { const r = await jpost(`/api/cruce/reenviar/${b.dataset.id}`, {}); alertBox(`${b.dataset.n} reenviada a ${r.para}`); crOpen(); }
    catch (e) { alertBox(e.message); b.disabled = false; b.textContent = '📤 Reenviar'; }
  });
  el.querySelectorAll('.cr-r [data-a]').forEach(b => b.onclick = async () => {
    const card = b.closest('.cr-r'), n = card.dataset.n, box = card.querySelector('.cr-box'), x = CR.rechazadas.find(r => r.numero === n);
    if (b.dataset.a === 'ver') {
      if (box.querySelector('iframe')) { box.innerHTML = ''; return; }
      const u = `/api/cruce/factura/${x.move_id}/pdf`;
      const r = await fetch(u, { method: 'GET', headers: { Range: 'bytes=0-0' } }).catch(() => null);
      if (r && r.ok) box.innerHTML = `<iframe src="${u}" style="width:100%;height:75vh;border:1px solid #e4e1da;border-radius:8px;margin-top:8px"></iframe>`;
      else window.open(`${ODOO}/report/pdf/account.report_invoice/${x.move_id}?context=${encodeURIComponent(JSON.stringify({ allowed_company_ids: [5] }))}`, '_blank');
      return;
    }
    if (box.querySelector('.cr-mail')) { box.innerHTML = ''; return; }
    box.innerHTML = '<p class="muted">Preparando el correo…</p>';
    let m; try { m = await api(`/api/cruce/rech/${encodeURIComponent(n)}/correo`); } catch (e) { box.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
    box.innerHTML = `<div class="cr-mail" style="margin-top:8px;border:1px solid #e4e1da;border-radius:8px;padding:10px;background:#fcfbfe;display:grid;gap:6px">
      <small class="muted">Contacto de la factura: <b>${escH(m.contacto)}</b>${m.para ? '' : ' · ⚠️ no tiene email en la ficha: escríbelo'}</small>
      <label>Para <input class="cm-para" value="${escH(m.para)}" style="width:100%" list="cm-dl-${escH(n).replace(/\W/g, '')}"></label>
      ${m.contactos.length ? `<datalist id="cm-dl-${escH(n).replace(/\W/g, '')}">${m.contactos.map(c => `<option value="${escH(c.email)}">${escH(c.nombre)}</option>`).join('')}</datalist>
        <small class="muted">Otros contactos del cliente: ${m.contactos.slice(0, 12).map(c => `<a href="#" class="cm-c" data-e="${escH(c.email)}">${escH(c.nombre.split(', ').pop())}</a>`).join(' · ')}</small>` : ''}
      <label>Asunto <input class="cm-asu" value="${escH(m.asunto)}" style="width:100%"></label>
      <textarea class="cm-txt" rows="12" style="width:100%;font:inherit">${escH(m.texto)}</textarea>
      <small class="muted">Va con la factura en PDF. No quites del asunto la marca ${escH('[Subsanación ' + n + ']')}: así su respuesta llega aquí.</small>
      <div><button class="btn" data-x="enviar">📨 Enviar</button> <button class="btn ghost" data-x="cancelar">Cancelar</button></div></div>`;
    box.querySelector('[data-x="cancelar"]').onclick = () => box.innerHTML = '';
    box.querySelectorAll('.cm-c').forEach(a => a.onclick = e => { e.preventDefault(); box.querySelector('.cm-para').value = a.dataset.e; });
    box.querySelector('[data-x="enviar"]').onclick = async ev => {
      const para = box.querySelector('.cm-para').value.trim();
      if (!confirm(`¿Enviar el correo a ${para}?`)) return;
      ev.target.disabled = true; ev.target.textContent = 'Enviando…';
      try { await jpost(`/api/cruce/rech/${encodeURIComponent(n)}/escribir`, { para, asunto: box.querySelector('.cm-asu').value, texto: box.querySelector('.cm-txt').value });
        alertBox(`Enviado a ${para}. Cuando conteste, su respuesta saldrá aquí.`); crOpen(); }
      catch (e) { alertBox(e.message); ev.target.disabled = false; ev.target.textContent = '📨 Enviar'; }
    };
  });
  const cfg = $('#cr-cfg'); if (cfg) cfg.onclick = () => {
    $('#cr-cfgbox').innerHTML = `<div style="border:1px solid #e4e1da;border-radius:8px;padding:12px;margin-bottom:12px;background:#fff;max-width:520px">
      <b>Acceso al portal e-Factura (Grupo Gimeno)</b><p class="muted" style="margin:4px 0 8px">Se guarda en el servidor del panel. La contraseña no se vuelve a mostrar.</p>
      <label>Usuario <input id="cr-u" value="${escH(CR.usuario_portal)}" autocomplete="off"></label><br>
      <label>Contraseña <input id="cr-k" type="password" autocomplete="new-password" placeholder="${CR.configurado ? '(guardada; escribe solo para cambiarla)' : ''}"></label><br>
      <button class="btn" id="cr-g" style="margin-top:8px">Guardar</button></div>`;
    $('#cr-g').onclick = async () => {
      try { await jpost('/api/cruce/config', { usuario: $('#cr-u').value, clave: $('#cr-k').value }); alertBox('Guardado. Ya puedes pulsar «Actualizar desde el portal».'); CR = null; crOpen(); }
      catch (e) { alertBox(e.message); }
    };
  };
}
