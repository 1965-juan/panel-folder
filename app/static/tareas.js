/* ---------- Tareas de contabilidad: Mayte pide (tarea, consulta, recordatorio) y Juan contesta ---------- */
let TK = null, TK_VER = 'abiertas';
const tkFecha = f => f ? `${f.slice(8, 10)}/${f.slice(5, 7)}` : '';
const tkHora = t => { const d = new Date(t * 1000); return d.toLocaleDateString('es-ES', { day: '2-digit', month: '2-digit' }) + ' ' + d.toLocaleTimeString('es-ES', { hour: '2-digit', minute: '2-digit' }); };
const tkQuien = u => u === 'administrador' ? 'Juan' : u === 'contabilidad' ? 'Mayte' : u === 'comercial' ? 'Marta' : u === 'almacen' ? 'Almacén' : u;

// adjuntos: se leen en el navegador y se mandan en base64
const tkLeer = inp => Promise.all([...(inp && inp.files || [])].map(f => new Promise((ok, ko) => {
  const r = new FileReader(); r.onload = () => ok({ nombre: f.name, datos: r.result }); r.onerror = () => ko(new Error('No se pudo leer ' + f.name)); r.readAsDataURL(f);
})));
const tkAdj = L => (L || []).length ? `<div class="tk-adj">${L.map(a => `<a href="/api/tareas/adjunto/${a.id}" target="_blank" rel="noopener">📎 ${escH(a.nombre)}</a>`).join('')}</div>` : '';

async function tkContador() {
  try { const r = await api('/api/tareas/contador'); const b = $('#nb-tk'); if (b) { b.textContent = r.n; b.hidden = !r.n; } } catch (e) { }
}
setInterval(() => { if (window.YO && (YO.admin || (YO.modulos || []).includes('tareas'))) tkContador(); }, 60000);

async function tkOpen() {
  const B = $('#tk'); if (!TK) B.innerHTML = '<p class="muted">Cargando…</p>';
  try { TK = await api('/api/tareas'); } catch (e) { B.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  tkPinta();
  try { await jpost('/api/tareas/visto', {}); } catch (e) { }
  tkContador();
}

function tkPinta() {
  const B = $('#tk'), adm = TK.admin, hoy = TK.hoy;
  const ab = TK.tareas.filter(t => t.estado === 'abierta').sort((a, b) => (a.fecha || '9999').localeCompare(b.fecha || '9999') || a.id - b.id);
  const he = TK.tareas.filter(t => t.estado !== 'abierta').sort((a, b) => b.hecha - a.hecha);
  const lista = TK_VER === 'abiertas' ? ab : he;
  B.innerHTML = `${adm ? `<div class="tk-new">
      <b>Mandar una tarea a</b> <select id="tk-para">${(TK.destinos || []).map(d => `<option value="${d.u}">${escH(d.nombre)}</option>`).join('')}</select>
      <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center">
        ${Object.entries(TK.tipos).map(([k, v], i) => `<label><input type="radio" name="tk-tipo" value="${k}" ${i === 0 ? 'checked' : ''}> ${v}</label>`).join('')}
        <label style="margin-left:auto">Fecha (opcional) <input type="date" id="tk-f"></label></div>
      <textarea id="tk-tx" placeholder="Escribe la tarea (o pega aquí un correo que quieras pasarle)"></textarea>
      <label class="muted">📎 Adjuntar archivos (PDF, fotos, Excel…) <input type="file" id="tk-fi" multiple></label>
      <div><button class="ac-go" id="tk-go">Enviar</button> <span class="muted">Le sale en su panel → Tareas, con aviso en el menú.</span></div></div>` : `<div class="tk-new">
      <b>Nueva para Juan</b>
      <div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center">
        ${Object.entries(TK.tipos).map(([k, v], i) => `<label><input type="radio" name="tk-tipo" value="${k}" ${i === 0 ? 'checked' : ''}> ${v}</label>`).join('')}
        <label style="margin-left:auto">Fecha (opcional) <input type="date" id="tk-f"></label></div>
      <textarea id="tk-tx" placeholder="Escribe la tarea, la consulta o lo que hay que recordar (p. ej. «mañana vence el recibo de…»)"></textarea>
      <label class="muted">📎 Adjuntar archivos (PDF, fotos, Excel…) <input type="file" id="tk-fi" multiple></label>
      <div><button class="ac-go" id="tk-go">Enviar a Juan</button> <span class="muted">A Juan le llega un aviso al momento.</span></div></div>`}
    <div class="fa-bar" style="margin-top:12px;gap:12px">
      <button class="${TK_VER === 'abiertas' ? 'ac-go' : 'btn ghost'}" data-ver="abiertas">Abiertas (${ab.length})</button>
      <button class="${TK_VER === 'hechas' ? 'ac-go' : 'btn ghost'}" data-ver="hechas">Acabadas (${he.length})</button></div>
    ${lista.length ? lista.map(t => {
      const venc = t.estado === 'abierta' && t.fecha && t.fecha < hoy, hoyM = t.fecha === hoy;
      return `<div class="tk-t ${t.estado === 'hecha' ? 'hecha' : ''} ${venc ? 'vencida' : ''} ${t.nuevo ? 'nuevo' : ''}" data-id="${t.id}">
        <div class="tk-h"><b>${escH(TK.tipos[t.tipo] || t.tipo)}</b><span>de ${escH(tkQuien(t.autor))}${t.para ? ' → <b>' + escH(tkQuien(t.para)) + '</b>' : ''} · ${tkHora(t.creada)}</span>
          ${t.fecha ? `<span style="font-weight:700;color:${venc ? '#b00020' : hoyM ? '#f39200' : '#4A2991'}">📅 ${venc ? 'venció el ' : hoyM ? 'HOY ' : 'para el '}${tkFecha(t.fecha)}</span>` : ''}
          ${t.nuevo ? '<span style="color:#f39200;font-weight:700">● nuevo</span>' : ''}
          ${t.estado === 'hecha' ? `<span style="color:#2e7d32;font-weight:700;margin-left:auto">✔ acabada ${tkHora(t.hecha)}</span>` : ''}</div>
        <div class="tk-x">${escH(t.texto)}</div>${tkAdj(t.adj)}
        ${t.msgs.map(m => `<div class="tk-m ${m.de === t.autor ? '' : 'yo'}"><small class="muted">${escH(tkQuien(m.de))} · ${tkHora(m.t)}</small>\n${escH(m.texto)}${tkAdj(m.adj)}</div>`).join('')}
        <div class="tk-r"><div><textarea class="tk-rt" placeholder="${adm ? 'Contestar…' : 'Añadir algo…'}"></textarea>
          <label class="muted" style="font-size:12px">📎 <input type="file" class="tk-rf" multiple></label></div>
          <div style="display:grid;gap:6px">
          ${!adm && t.para === TK.yo && t.estado === 'abierta' ? `<button class="ac-go tk-rc">Contestar y dar por hecha</button><button class="btn ghost tk-rs">Contestar sin cerrar</button><button class="lnk tk-ok">✔ hecha</button>` : adm && t.estado === 'abierta' ? `<button class="ac-go tk-rc">Contestar y dar por acabada</button><button class="btn ghost tk-rs">Contestar sin cerrar</button><button class="lnk tk-ok">✔ acabada sin contestar</button>`
            : `<button class="btn ghost tk-rs">${t.estado === 'abierta' ? 'Enviar' : 'Enviar y reabrir'}</button>${t.estado !== 'abierta' ? '<button class="lnk tk-ro">reabrir</button>' : ''}`}
          </div></div></div>`;
    }).join('') : `<p class="muted" style="margin-top:14px">${TK_VER === 'abiertas' ? 'No hay nada pendiente 🎉' : 'Aún no hay tareas acabadas.'}</p>`}`;

  B.querySelectorAll('[data-ver]').forEach(b => b.onclick = () => { TK_VER = b.dataset.ver; tkPinta(); });
  const go = $('#tk-go');
  if (go) go.onclick = async () => {
    const texto = $('#tk-tx').value.trim(), fi = $('#tk-fi'); if (!texto && !(fi.files || []).length) return alertBox('Escribe qué necesitas');
    go.disabled = true;
    try { const adjuntos = await tkLeer(fi); await jpost('/api/tareas', { texto, adjuntos, tipo: (B.querySelector('[name=tk-tipo]:checked') || {}).value, fecha: $('#tk-f').value, para: $('#tk-para') ? $('#tk-para').value : '' }); TK_VER = 'abiertas'; await tkOpen(); }
    catch (e) { alertBox(e.message); go.disabled = false; }
  };
  B.querySelectorAll('.tk-t').forEach(el => {
    const id = +el.dataset.id, tx = () => el.querySelector('.tk-rt').value.trim(), rf = el.querySelector('.tk-rf'), hayF = () => !!(rf && rf.files.length);
    const manda = async (body, btn) => { btn.disabled = true; try { body.adjuntos = await tkLeer(rf); await jpost(`/api/tareas/${id}/responder`, body); await tkOpen(); } catch (e) { alertBox(e.message); btn.disabled = false; } };
    const q = s => el.querySelector(s);
    if (q('.tk-rc')) q('.tk-rc').onclick = e => manda({ texto: tx(), cerrar: true }, e.target);
    if (q('.tk-rs')) q('.tk-rs').onclick = e => { if (!tx() && !hayF()) return alertBox('Escribe la respuesta'); manda({ texto: tx() }, e.target); };
    if (q('.tk-ok')) q('.tk-ok').onclick = e => manda({ cerrar: true }, e.target);
    if (q('.tk-ro')) q('.tk-ro').onclick = e => manda({ reabrir: true }, e.target);
  });
}

// ── 📝 Tarea rápida desde cualquier pantalla (Juan): un check «Tarea» que despliega a quién y el texto ──
const TAREA_DEST = [['tienda1', 'Tienda 1'], ['tienda2', 'Tienda 2'], ['tiendalogipaper', 'Tienda 3 (Logipaper)'], ['almacen', 'Almacén'], ['comercial', 'Marta (comercial)'], ['contabilidad', 'Mayte']];
function tareaRapida(host, base, def, ref, despues) {
  if (!host) return;
  host.innerHTML = `<label style="cursor:pointer;font-size:.88em;color:#5a3e8a"><input type="checkbox" class="tr-chk"> 📝 Tarea</label><div class="tr-box" hidden
      style="margin-top:4px;padding:8px;border:1px solid #d9cdf0;border-radius:8px;background:#faf7ff;text-align:left">
    <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;margin-bottom:4px"><b>Para:</b> ${TAREA_DEST.map(([u, n]) => `<label><input type="radio" name="trd-${host.dataset.k || Math.random()}" value="${u}" ${u === def ? 'checked' : ''}> ${n}</label>`).join(' ')}</div>
    <textarea rows="3" style="width:100%;box-sizing:border-box" placeholder="Qué necesitas averiguar…">${escH(base || '')}</textarea>
    <div style="margin-top:4px"><button class="ac-go tr-env">Enviar tarea</button> <span class="tr-msg muted"></span></div></div>`;
  const box = host.querySelector('.tr-box');
  host.querySelector('.tr-chk').onchange = e => { box.hidden = !e.target.checked; if (!box.hidden) box.querySelector('textarea').focus(); };
  host.querySelector('.tr-env').onclick = async () => {
    const para = (host.querySelector('input[type=radio]:checked') || {}).value, texto = box.querySelector('textarea').value.trim();
    if (!para) return alertBox('Elige a quién se la mandas');
    if (!texto) return alertBox('Escribe qué necesitas');
    try { await jpost('/api/tareas', { tipo: 'consulta', texto, para, ref: ref || '' });
      box.innerHTML = `<span style="color:#1e8e3e">✅ Tarea enviada a ${escH(TAREA_DEST.find(d => d[0] === para)[1])}. La respuesta te llega a 📝 Tareas.</span>`;
      if (typeof tkContador === 'function') tkContador(); if (despues) setTimeout(despues, 1500); }
    catch (e) { host.querySelector('.tr-msg').textContent = '❌ ' + e.message; } };
}

// ── Las tareas que manda Juan, bien visibles arriba en la pantalla de la tienda ──
async function tiTareasBox() {
  const v = document.getElementById('v-ti'); if (!v) return;
  let B = document.getElementById('ti-tareas');
  let D; try { D = await api('/api/tareas'); } catch (e) { if (B) B.hidden = true; return; }
  const L = D.tareas.filter(t => t.para === D.yo && t.estado === 'abierta');
  if (!B) { B = document.createElement('div'); B.id = 'ti-tareas'; v.insertBefore(B, v.firstChild); }
  B.hidden = !L.length;
  if (!L.length) return;
  B.style.cssText = 'margin:0 0 12px;padding:10px 12px;border-radius:12px;background:#fff3cd;border-left:6px solid #e0a800';
  B.innerHTML = `<h3 style="margin:0 0 6px">📝 Tareas de Juan (${L.length})</h3>` + L.map(t => `<div class="card" style="padding:8px 10px;margin:6px 0" data-t="${t.id}">
      <div style="white-space:pre-wrap"><b>${escH(t.texto)}</b></div><small class="muted">${new Date(t.creada * 1000).toLocaleString('es-ES', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })}</small>
      ${(t.msgs || []).map(m => `<div style="margin:3px 0 0 10px;font-size:.92em">${m.de === D.yo ? '↪️ Vosotros' : '💬 Juan'}: ${escH(m.texto)}</div>`).join('')}
      <div style="display:flex;gap:6px;margin-top:6px;flex-wrap:wrap"><input class="tt-r" placeholder="Contestar…" style="flex:1;min-width:200px">
        <button class="ac-go tt-ok">Contestar y cerrar</button><button class="btn tt-env">Solo contestar</button></div></div>`).join('');
  B.querySelectorAll('[data-t]').forEach(c => { const id = c.dataset.t, inp = c.querySelector('.tt-r');
    const env = async cerrar => { const texto = inp.value.trim(); if (!texto && !cerrar) return alertBox('Escribe la respuesta');
      try { await jpost(`/api/tareas/${id}/responder`, { texto, cerrar }); tiTareasBox(); } catch (e) { alertBox(e.message); } };
    c.querySelector('.tt-ok').onclick = () => env(true); c.querySelector('.tt-env').onclick = () => env(false); });
}

// Marca «📝 TAREA» de lo ya pedido sobre algo; al pulsarla se ve qué se pidió, a quién y lo que han contestado
function tareaMarca(ts) {
  if (!ts || !ts.length) return '';
  const ab = ts.some(t => t.estado === 'abierta'), resp = ts.some(t => t.msgs.length);
  const col = ab ? (resp ? '#1a73e8' : '#b45309') : '#1e8e3e';
  const det = ts.map(t => `📝 ${new Date(t.creada * 1000).toLocaleString('es-ES', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })} → ${t.para} (${t.estado === 'abierta' ? 'abierta' : 'cerrada'})\n${t.texto}`
    + t.msgs.map(m => `\n   💬 ${m.de}: ${m.texto}`).join('')).join('\n\n');
  return `<span onclick="event.preventDefault();alertBox(this.title)" title="${escH(det)}" style="cursor:pointer;font-size:.85em;font-weight:700;color:#fff;background:${col};border-radius:6px;padding:1px 7px">📝 TAREA${ab ? (resp ? ' · contestada' : ' · pendiente') : ' · cerrada'}</span>`;
}
