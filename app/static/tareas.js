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
