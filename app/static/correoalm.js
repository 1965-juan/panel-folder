// Correos sin atender de ALMACÉN: lo que entra en su cuenta + lo que Juan le pasa desde su panel
let CA = { items: [], avisos: [], archivados: [] }, CA_T = 'P';
async function caBadge() {
  try { const r = await api('/api/seg/almacen/aviso'); const nb = $('#nb-ca'); if (nb) { nb.textContent = r.n; nb.hidden = !r.n; } } catch (e) { }
}
async function caOpen() {
  const box = $('#ca-l');
  if (!CA.items.length) box.innerHTML = '<p class="muted">Cargando…</p>';
  try { CA = await api('/api/seg/almacen'); } catch (e) { box.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  caPinta(); caBadge();
}
function caDe(t) {
  if (t === 'X') return CA.archivados.slice().reverse();
  if (t === 'J') return CA.items.filter(i => i.origen === 'juan');
  if (t === 'A') return CA.items.filter(i => i.origen !== 'juan');
  return CA.items.concat(CA.avisos.filter(a => !CA.items.some(i => i.clave === a.clave)));
}
function caPinta() {
  const T = [['P', '📥 Por preparar'], ['J', '👤 Pasados por Juan'], ['A', '✉️ Entrados en almacén@'], ['X', '✓ Hechos']];
  $('#ca-tabs').innerHTML = T.map(([k, n]) => `<button data-t="${k}" class="${k === CA_T ? 'on' : ''}">${n} <b>${caDe(k).length}</b></button>`).join('');
  $('#ca-tabs').querySelectorAll('button').forEach(b => b.onclick = () => { CA_T = b.dataset.t; caPinta(); });
  $('#ca-av').innerHTML = CA.cuenta_puesta ? '' : '<p class="muted">ℹ️ La cuenta de correo de almacén todavía no está conectada al panel: de momento aquí salen solo los correos que te pasa Juan.</p>';
  const q = ($('#ca-q').value || '').toLowerCase();
  const l = caDe(CA_T).filter(i => !q || [i.cliente, i.asunto, i.que, i.de, i.nota_juan].join(' ').toLowerCase().includes(q));
  const box = $('#ca-l');
  if (!l.length) { box.innerHTML = `<p class="empty">${CA_T === 'X' ? 'Nada aquí' : 'Nada por preparar 👍'}</p>`; return; }
  box.innerHTML = l.map(i => `<div class="sg-i" data-k="${escH(i.clave)}"><div class="sg-c">
      <div class="sg-1">${i.origen === 'juan' ? '<span class="sg-cta-b" style="background:#7c3aed">👤 De Juan</span>' : '<span class="sg-cta-b" style="background:#0ea5e9">📥 almacén</span>'}
        <b>${escH(i.cliente || i.de || '')}</b>
        <span class="bdg ${i.tipo === 'C' ? 'b-prov' : 'b-warn'}">${i.tipo === 'C' ? '🛒 pide material' : '💬 pide precio / consulta'}</span>
        <span class="muted">${i.pasado ? 'pasado el ' + new Date(i.pasado * 1000).toLocaleString('es-ES', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : sgF(i.fecha) + ' · hace ' + i.dias + ' d'}</span></div>
      <div class="sg-2"><b>${escH(i.asunto || '(sin asunto)')}</b>${i.que ? ` — ${escH(i.que)}` : ''} <small class="muted">${escH(i.de || '')}</small></div>
      ${i.nota_juan ? `<div class="sg-nota">📝 Juan: ${escH(i.nota_juan)}</div>` : ''}
      ${i.marca && i.marca.usuario && CA_T === 'X' ? `<div class="muted">✓ hecho${i.marca.cuando ? ' el ' + new Date(i.marca.cuando * 1000).toLocaleDateString('es-ES') : ''}</div>` : ''}
      <div class="sg-3"><button class="lnk" data-a="ver">✉️ Ver correo y adjuntos</button><button class="lnk" data-a="resp">↩️ Responder al cliente</button>
        ${CA_T === 'X' ? '<button class="lnk" data-a="abierto">↩ Volver a pendientes</button>' : '<button class="ac-go" data-a="hecho">✓ Preparado / hecho</button>'}</div>
      <div class="sg-x"></div></div></div>`).join('');
  box.querySelectorAll('.sg-i').forEach(d => {
    const it = l.find(x => x.clave === d.dataset.k);
    d.querySelectorAll('[data-a]').forEach(b => b.onclick = () => caAccion(it, b.dataset.a, d));
  });
}
async function caAccion(it, a, d) {
  const x = d.querySelector('.sg-x');
  if (a === 'ver') { if (x.dataset.v === 'ver' && x.innerHTML) { x.innerHTML = ''; x.dataset.v = ''; return; } x.dataset.v = 'ver'; return sgVer(it, x); }
  if (a === 'resp') { if (x.dataset.v === 'resp' && x.innerHTML) { x.innerHTML = ''; x.dataset.v = ''; return; } x.dataset.v = 'resp'; return caResp(it, x); }
  if (a === 'hecho' || a === 'abierto') {
    d.style.opacity = .3;
    try { await jpost('/api/seg/almacen/marca', { claves: [it.clave], estado: a }); caOpen(); }
    catch (e) { d.style.opacity = 1; alertBox(e.message); }
  }
}
function caResp(it, x) {
  const asunto = /^\s*re\s*:/i.test(it.asunto || '') ? it.asunto : 'Re: ' + (it.asunto || '');
  let firma = ''; try { firma = localStorage.getItem('ca_firma') || ''; } catch (_) { }
  firma = firma || 'Un saludo,\nAlmacén · Folder Castellón';
  x.innerHTML = `<form class="sg-resp"><div class="sg-rf"><label>Para <input name="para" value="${escH(it.de || '')}"></label><label>CC <input name="cc" placeholder="opcional"></label></div>
    <label>Asunto <input name="asunto" value="${escH(asunto)}"></label>
    <textarea name="texto" rows="6" placeholder="Escribe la respuesta…"></textarea>
    <label>Firma <textarea name="firma" rows="2">${escH(firma)}</textarea></label>
    <label>Adjuntar <input type="file" name="adjuntos" multiple></label>
    <div><button class="ac-go">Enviar</button> <small class="muted">Sale desde la cuenta de almacén, en el mismo hilo.</small></div><div class="sg-rr"></div></form>`;
  const f = x.querySelector('form');
  f.onsubmit = async e => {
    e.preventDefault();
    if (!f.texto.value.trim()) return alertBox('Escribe la respuesta');
    if (!confirm(`¿Enviar la respuesta a ${f.para.value}?`)) return;
    try { localStorage.setItem('ca_firma', f.firma.value); } catch (_) { }
    const fd = new FormData(f); fd.set('texto', f.texto.value.trim() + '\n\n' + f.firma.value.trim()); fd.delete('firma'); fd.set('mid', it.ultimo_id || it.mid);
    const bt = f.querySelector('.ac-go'); bt.disabled = true; f.querySelector('.sg-rr').textContent = '⏳ Enviando…';
    try {
      const r = await fetch('/api/seg/responder', { method: 'POST', body: fd, credentials: 'same-origin' });
      const j = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(j.detail || ('Error ' + r.status));
      f.querySelector('.sg-rr').innerHTML = '<span class="ok-t">✅ Enviado</span>';
    } catch (er) { f.querySelector('.sg-rr').innerHTML = `<span class="err-t">❌ ${escH(er.message)}</span>`; bt.disabled = false; }
  };
}
