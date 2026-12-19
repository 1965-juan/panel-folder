/* ---------- Cuadre por proveedor: albaranes recibidos sin factura frente a sus facturas. La factura manda. ---------- */
let TP = null, TP_SEL = null, TP_IC = false;
const tpEur = n => eur(+n || 0);
const tpPdf = id => id ? `<a href="${ODOO}/web/content/${id}" target="_blank" rel="noopener">📄 PDF</a>` : '';
const tpSem = { naranja: ['#e8590c', 'por cuadrar'], azul: ['#1971c2', 'ya facturado en Odoo: enlazar'], rojo: ['#c92a2a', 'revisar'], gris: ['#868e96', 'sin factura aún'], verde: ['#2b8a3e', 'al día'] };

async function tpOpen() {
  const box = $('#co-cua');
  box.innerHTML = '<p class="muted">Cargando proveedores…</p>';
  try { TP = await api('/api/compras/tablero'); } catch (e) { box.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  if (TP_SEL && !TP.proveedores.some(p => p.id === TP_SEL)) TP_SEL = null;
  tpPinta();
}

let TP_FAC = null;   // factura abierta para cuadrar con sus albaranes

// todas las facturas sin decidir, en UNA sola lista
function tpFacturas() {
  const vis = new Map(), provDe = {};
  TP.proveedores.forEach(p => p.facturas.forEach(f => provDe[f.id] = p.id));
  const add = f => { if (!vis.has(f.id)) vis.set(f.id, f); };
  (TP.por_ok || []).forEach(add);
  TP.proveedores.forEach(p => p.facturas.filter(f => !f.cuadrada).forEach(add));
  (TP.gastos || []).filter(f => f.marca !== 'gasto').forEach(add);
  (TP.sin_proveedor || []).forEach(f => add({ ...f, sinprov: true }));
  return { L: [...vis.values()].sort((a, b) => (a.fecha || '').localeCompare(b.fecha || '')), provDe };
}

function tpPinta() {
  const box = $('#co-cua'), R = TP.resumen;
  const { L, provDe } = tpFacturas();
  const LC = L.filter(f => f.cuadrada && !f.sinprov), LN = L.filter(f => !(f.cuadrada && !f.sinprov));
  const albs = TP.proveedores.flatMap(p => p.albaranes.map(a => ({ ...a, proveedor: p.nombre, pid: p.id }))).sort((a, b) => (a.fecha || '').localeCompare(b.fecha || ''));
  const fila = f => {
    const p = TP.proveedores.find(x => x.id === provDe[f.id]);
    const nalb = p ? p.albaranes.length : 0;
    const bot = f.sinprov
      ? `<span style="position:relative"><input class="tp-spq" placeholder="¿De quién es? Buscar proveedor…" style="width:240px"><span class="tp-sps" style="position:absolute;left:0;top:100%;background:#fff;border:1px solid #ddd;border-radius:6px;z-index:5;min-width:260px"></span></span>`
      : `${f.cuadrada ? `<button class="btn tp-okv" style="background:#2b8a3e;color:#fff">✓ Cuadrada · OK → Mayte</button>`
          : `<button class="btn tp-okc" data-p="${provDe[f.id] || ''}" ${nalb ? '' : 'disabled title="Este proveedor no tiene albaranes pendientes"'}>📦 Cuadrar con albaranes${nalb ? ` (${nalb})` : ''}</button>`}
         <button class="btn tp-ocp" title="Lee la factura y la cruza con los pedidos de compra abiertos del proveedor (como un albarán): dice qué estaba pedido y qué no">🔍 Comprobar con pedidos</button>
         <button class="btn tp-osc">🛒 Compra sin albarán</button><button class="btn tp-ogs">🧾 Gasto</button>`;
    return `<div class="tp-ok ${f.sinprov ? 'tp-sp' : ''}" data-f="${f.id}" style="background:#fff;border:1px solid #e4e1da;border-left:5px solid ${f.cuadrada ? '#2b8a3e' : f.sinprov ? '#c92a2a' : '#e8590c'};border-radius:8px;padding:8px 10px">
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
        <div style="flex:1;min-width:240px"><b>${escH(f.proveedor || '⚠️ Sin proveedor')}</b> <span class="muted">${escH(f.numero || 'sin nº')} · ${coDate(f.fecha)} · ${escH(f.empresa)}</span>
          <div style="font-size:.88em"><b>${tpEur(f.total)}</b>${f.abono ? ' · <b>ABONO</b>' : ''}${f.cuadrada ? ' <span style="color:#2b8a3e;font-weight:600">· cuadra con sus albaranes ✓</span>' : ''}${f.duplicada ? ` <span style="color:#c92a2a;font-weight:600">· ⚠️ ¿duplicada? (${escH(f.duplicada)})</span>` : ''}</div></div>
        ${tpPdf(f.pdf)} <span style="font-size:.85em">vence <input type="date" class="tp-ov" value="${escH(f.vence || '')}"></span>
        ${bot} <button class="lnk tp-oq" title="Quitar de la lista">✖ Quitar</button></div>
      <div class="tp-oqb" hidden style="margin-top:6px;background:#fff5f5;border-radius:6px;padding:6px 8px;font-size:.9em">Motivo <input class="tp-oqm" style="width:280px" placeholder="duplicada, no es nuestra, ya hecha…">
        <button class="btn tp-oq1">Solo quitar de la lista</button> <button class="btn tp-oq2" style="color:#c92a2a">Anular en Odoo (no es nuestra / duplicada)</button></div>
      ${TP_FAC === f.id && p ? `<div id="tp-det" style="margin-top:8px">${tpDetalle(p)}</div>` : ''}</div>`;
  };
  box.innerHTML = `
  <div style="display:flex;gap:10px;flex-wrap:wrap;margin:0 0 12px;align-items:center">
    <div style="font-size:1.15em;font-weight:700">📥 Facturas por decidir: ${LN.length}</div>
    <span class="muted">Mayte no las ve hasta que elijas qué es cada una</span>
    ${R.parejas ? `<span style="background:#e7f1fb;border-radius:10px;padding:6px 12px">${R.alb_con_pareja} albaranes ya facturados en Odoo sin enlazar <button class="btn" id="tp-todas">✅ Enlazarlos</button></span>` : ''}
    <div id="tp-correo"></div>
    <div style="margin-left:auto;font-size:.9em">Margen para cuadrar aunque no cuadre: <input id="tp-tol" type="number" min="0" step="0.5" value="${TP.tolerancia}" style="width:64px"> €</div>
  </div>
  ${LC.length ? `<details style="margin-bottom:10px;background:#ebfbee;border:1px solid #b2f2bb;border-radius:12px;padding:8px 12px"><summary style="cursor:pointer;font-weight:600">✅ Ya cuadradas con sus albaranes (${LC.length} · ${tpEur(LC.reduce((a, f) => a + f.total, 0))}) <small class="muted" style="font-weight:normal">pulsa para verlas y darles el OK</small></summary>
    <div style="margin:8px 0"><button class="btn tp-okall" style="background:#2b8a3e;color:#fff">✓ OK a todas → Mayte</button></div>
    <div style="display:flex;flex-direction:column;gap:6px">${LC.map(fila).join('')}</div></details>` : ''}
  <div style="display:flex;flex-direction:column;gap:6px">${LN.map(fila).join('') || '<p style="background:#ebfbee;border-radius:10px;padding:10px">✅ No hay facturas por decidir.</p>'}</div>
  <details style="margin-top:16px;background:#fff;border:1px solid #e4e1da;border-radius:12px;padding:8px 14px" ${albs.length && albs.length < 40 ? 'open' : ''}>
    <summary style="cursor:pointer;font-weight:600">📦 Albaranes esperando su factura (${albs.length} · ${tpEur(albs.reduce((a, x) => a + x.base, 0))})</summary>
    ${albs.map(a => `<label style="display:flex;gap:8px;align-items:center;border-bottom:1px solid #f0eef3;padding:5px 0;font-size:.9em;cursor:pointer"><input type="checkbox" class="tp-ga" value="${a.id}">
      <b style="min-width:200px">${escH(a.proveedor)}</b><span style="flex:1">${escH(a.albaran || a.pedido)} <span class="muted">${escH(a.pedido)} · ${coDate(a.fecha)} · ${escH(a.empresa)}${a.dias > 30 ? ` · hace ${a.dias} días` : ''}</span>${a.recibido !== 'full' ? ' <small style="color:#a35a00">(recibido en parte)</small>' : ''}</span>
      <b>${tpEur(a.base)}</b></label>`).join('') || '<p class="muted">Ninguno</p>'}
    ${albs.length ? `<div style="margin-top:6px;font-size:.9em"><a href="#" class="lnk tp-gtodos">marcar todos</a> · <a href="#" class="lnk tp-gpas">✖ Quitar los marcados</a></div>` : ''}
  </details>
  <details id="tp-plz" style="margin-top:14px;background:#fff;border:1px solid #e4e1da;border-radius:12px;padding:8px 14px"><summary style="cursor:pointer;font-weight:600">📅 Plazos de pago de los proveedores</summary><div id="tp-plz-b"><p class="muted">Cargando…</p></div></details>`;
  $('#tp-plz').ontoggle = () => { if ($('#tp-plz').open) tpPlazos(); };
  tpPlazoEventos(box);
  const bt = $('#tp-todas');
  if (bt) bt.onclick = async () => {
    if (!confirm(`Se darán por facturados ${R.alb_con_pareja} albaranes que cuadran por importe con ${R.parejas} facturas ya contabilizadas en Odoo. ¿Enlazar todos?`)) return;
    bt.disabled = true; bt.textContent = 'Enlazando…';
    try { const r = await jpost('/api/compras/tablero/ya_facturado', { todas: true }); alertBox(`✅ ${r.albaranes} albaranes dados por facturados con ${r.facturas} facturas`); tpOpen(); }
    catch (e) { alertBox(e.message); bt.disabled = false; }
  };
  tpCorreo();
  $('#tp-tol').onchange = async e => { try { await jpost('/api/compras/tablero/tolerancia', { euros: e.target.value }); TP.tolerancia = +e.target.value; tpCalc(); } catch (er) { alertBox(er.message); } };
  const sel = TP_FAC && TP.proveedores.find(p => p.facturas.some(f => f.id === TP_FAC));
  if (sel && $('#tp-det')) { TP_SEL = sel.id; tpEventos(sel); tpEventosContab(); ['#tp-gasto', '#tp-sc'].forEach(k => { const x = $(k); if (x) x.hidden = true; }); }   // esas opciones ya están en la fila
  tpEventosGastos();
  tpEventosOk(box);
  const gt = box.querySelector('.tp-gtodos'); if (gt) gt.onclick = e => { e.preventDefault(); const cs = [...box.querySelectorAll('.tp-ga')]; const t = cs.every(c => c.checked); cs.forEach(c => c.checked = !t); };
  const gp = box.querySelector('.tp-gpas'); if (gp) gp.onclick = async e => { e.preventDefault();
    const ids = [...box.querySelectorAll('.tp-ga:checked')].map(x => +x.value);
    if (!ids.length) return alertBox('Marca primero los albaranes');
    if (!confirm(`¿Quitar ${ids.length} albarán(es) de la lista? (ya facturados o no hace falta cruzarlos)`)) return;
    try { await jpost('/api/compras/pedidos/ocultar', { pedido_ids: ids }); tpOpen(); } catch (er) { alertBox(er.message); } };
}

function tpEventosOk(box) {
  const fid = b => +b.closest('.tp-ok').dataset.f, vence = b => (b.closest('.tp-ok').querySelector('.tp-ov') || {}).value || '';
  box.querySelectorAll('.tp-ov').forEach(v => v.onchange = async () => { try { await jpost('/api/compras/tablero/vence', { factura_id: fid(v), vence: v.value }); } catch (e) { alertBox(e.message); } });
  const all = box.querySelector('.tp-okall');
  if (all) all.onclick = async () => {
    const bs = [...box.querySelectorAll('.tp-okv')];
    if (!confirm(`¿Dar el OK a las ${bs.length} facturas cuadradas? Pasan a Mayte para contabilizar.`)) return;
    all.disabled = true; all.textContent = '✓ Pasadas a Mayte';
    bs.forEach(b => tpYa(b, `/api/compras/facturas/${+b.closest('.tp-ok').dataset.f}/marcar`, { tipo: 'validada' }));
  };
  box.querySelectorAll('.tp-ocp').forEach(b => b.onclick = async () => {
    b.disabled = true; const t = b.textContent; b.textContent = 'Abriendo…';
    try { const r = await jpost(`/api/compras/facturas/${fid(b)}/doc`, {}); await coPasar(r.id); }
    catch (e) { alertBox(e.message); }
    b.disabled = false; b.textContent = t;
  });
  box.querySelectorAll('.tp-osc').forEach(b => b.onclick = () => tpYa(b, '/api/compras/tablero/sin_cruzar', { factura_id: fid(b), vence: vence(b), motivo: 'Compra sin albarán', pedido_ids: [] }, 'compra sin albarán'));
  box.querySelectorAll('.tp-ogs').forEach(b => b.onclick = () => tpYa(b, '/api/compras/tablero/gasto', { factura_id: fid(b), vence: vence(b) }, 'gasto'));
  box.querySelectorAll('.tp-oq').forEach(b => b.onclick = () => { const q = b.closest('.tp-ok').querySelector('.tp-oqb'); q.hidden = !q.hidden; if (!q.hidden) q.querySelector('input').focus(); });
  box.querySelectorAll('.tp-oq1, .tp-oq2').forEach(b => b.onclick = async () => {
    const f = b.closest('.tp-ok'), id = +f.dataset.f, motivo = f.querySelector('.tp-oqm').value.trim(), anular = b.classList.contains('tp-oq2');
    if (anular && !confirm('¿Anular esta factura en Odoo? Se cancela el borrador y contabilidad no la verá.')) return;
    try { await jpost(anular ? '/api/compras/tablero/no_nuestra' : '/api/compras/tablero/quitar', { factura_id: id, motivo });
      f.style.opacity = .35; f.querySelectorAll('button,input').forEach(x => x.disabled = true); f.querySelector('.tp-oqb').insertAdjacentHTML('beforeend', ` <b style="color:#c92a2a">${anular ? 'anulada' : 'quitada'}</b>`); }
    catch (e) { alertBox(e.message); }
  });
  box.querySelectorAll('.tp-okv').forEach(b => b.onclick = () => tpYa(b, `/api/compras/facturas/${fid(b)}/marcar`, { tipo: 'validada' }));
  box.querySelectorAll('.tp-okg').forEach(b => b.onclick = async () => {
    const id = +b.closest('.tp-ok').dataset.f; b.disabled = true;
    try { await jpost('/api/compras/tablero/gasto', { factura_id: id, vence: '' }); tpQuitaOk(id); } catch (e) { alertBox(e.message); b.disabled = false; }
  });
  box.querySelectorAll('.tp-okc').forEach(b => b.onclick = () => {
    const id = +b.closest('.tp-ok').dataset.f;
    TP_FAC = TP_FAC === id ? null : id; tpPinta();
    const d = $('#tp-det'); if (d) d.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  });
}

// la fila se da por hecha al momento y el aviso a Odoo va por detrás; si falla, la fila vuelve como estaba
function tpYa(b, url, body, que) {
  const f = b.closest('.tp-ok'), id = +f.dataset.f, antes = f.innerHTML;
  tpQuitaOk(id, que);
  jpost(url, body).catch(e => { f.innerHTML = antes; f.style.opacity = 1; tpEventosOk(f.parentElement); alertBox('No se pudo pasar la factura: ' + e.message); });
}

function tpQuitaOk(id, que) {
  TP.por_ok = (TP.por_ok || []).filter(f => f.id !== id);
  const el = document.querySelector(`.tp-ok[data-f="${id}"]`);
  if (el) { el.style.opacity = .4; el.querySelector('div div').insertAdjacentHTML('beforeend', ` <b style="color:#2b8a3e">→ ${que ? que + ', ' : ''}enviada a Mayte</b>`); el.querySelectorAll('button,input').forEach(x => x.remove());
    // a los 2 s desaparece de la lista (ya está en el diario de Mayte)
    setTimeout(() => { if (el.style.opacity !== '0.4') return; el.style.transition = 'opacity .4s'; el.style.opacity = 0;
      setTimeout(() => { const det = el.closest('details'); el.remove(); if (det && !det.querySelector('.tp-ok')) det.remove(); }, 450); }, 2000); }
}

function tpDetalle(p) {
  const pend = p.facturas.filter(f => !f.cuadrada), hechas = p.facturas.filter(f => f.cuadrada);
  return `<div style="background:#fff;border:1px solid #e4e1da;border-radius:12px;padding:12px 14px">
    <div style="font-size:1.1em;font-weight:600;margin-bottom:8px;display:flex;gap:10px;align-items:center">${escH(p.nombre)}
      <span style="font-size:.78em;font-weight:normal" title="El vencimiento de sus facturas se pone solo: fecha de factura + estos días">📅 Vence a <input type="number" min="0" step="1" class="tp-plazo" data-p="${p.id}" value="${p.plazo ?? ''}" placeholder="?" style="width:52px"> días fecha factura (30/60/90 = mismo día del mes)</span>
      ${p.albaranes.length ? `<a class="lnk" style="font-size:.8em;font-weight:normal;margin-left:auto" href="${tpPedirFac(p)}">✉️ Pedirle las facturas que faltan</a>` : ''}</div>
    ${tpContab(p)}
    <div style="display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:16px">
      <div><div class="muted" style="font-size:.85em;margin-bottom:4px">📦 Albaranes recibidos sin factura</div>
        ${p.albaranes.map(a => `<label style="display:flex;gap:6px;align-items:center;border-bottom:1px solid #f0eef3;padding:5px 0;font-size:.9em;cursor:pointer">
          <input type="checkbox" class="tp-a" value="${a.id}" data-b="${a.base}" data-e="${a.empresa_id}">
          <span style="flex:1"><b>${escH(a.albaran || a.pedido)}</b> <span class="muted">${escH(a.pedido)} · ${coDate(a.fecha)} · ${escH(a.empresa)}</span>${a.recibido !== 'full' ? ' <small style="color:#a35a00">(recibido en parte)</small>' : ''}</span>
          <b>${tpEur(a.base)}</b></label>`).join('') || '<p class="muted" style="font-size:.9em">No hay albaranes pendientes de este proveedor. Si la factura es de algo sin albarán, márcala como gasto.</p>'}
        ${p.albaranes.length ? `<div style="margin-top:6px;font-size:.9em"><a href="#" class="lnk tp-todos">marcar todos</a> · Marcados: <b id="tp-sum">0,00 €</b> · <a href="#" class="lnk tp-pasm" title="Ya están facturados o no hace falta cruzarlos: que dejen de salir">✖ Dar por pasados los marcados</a></div>` : ''}
      </div>
      <div><div class="muted" style="font-size:.85em;margin-bottom:4px">🧾 Facturas por cuadrar</div>
        ${pend.map((f, i) => `<label style="display:block;border:1px solid #e4e1da;border-radius:8px;padding:7px 9px;margin-bottom:6px;cursor:pointer">
          <div style="display:flex;gap:6px;align-items:center"><input type="radio" name="tp-f" class="tp-f" value="${f.id}" ${(TP_FAC ? f.id === TP_FAC : i === 0) ? 'checked' : ''}>
            <b>${f.abono ? 'Abono' : 'Factura'} ${escH(f.numero || 'sin nº')}</b>${f.duplicada ? ` <span style="color:#c92a2a;font-weight:600" title="Mismo proveedor y número">⚠️ duplicada: ya está ${escH(f.duplicada)}</span>` : ''} <span class="muted">${coDate(f.fecha)} · ${escH(f.empresa)}</span> <span style="margin-left:auto">${tpPdf(f.pdf)}</span></div>
          <div style="font-size:.88em;margin-top:4px">Base de la factura <input type="number" step="0.01" class="tp-base" data-f="${f.id}" value="${f.base}" style="width:96px">
            <small class="muted">${f.base_fuente === 'pdf' ? 'leída del PDF' : 'del borrador de Odoo'}</small> · total ${tpEur(f.total)}</div>
          <div style="font-size:.88em;margin-top:4px">Vence <input type="date" class="tp-vence" data-f="${f.id}" value="${escH(f.vence)}"></div></label>`).join('') || '<p class="muted" style="font-size:.9em">No hay facturas suyas por cuadrar.</p>'}
        ${pend.length && p.albaranes.length ? `<div id="tp-dif" style="margin:6px 0;font-weight:600"></div>
          <div style="display:flex;gap:6px;flex-wrap:wrap"><button class="ac-go" id="tp-cua">⚖️ Cuadrar y pasar a contabilidad</button><button class="btn" id="tp-gasto">Es un gasto (sin albarán)</button><button class="btn" id="tp-sc" title="Revisada: no se cruza con albaranes (los marcados se dan por pasados)">✓ Validar sin cruzar</button></div>
          <div id="tp-msg" style="margin-top:6px;font-weight:600"></div>` : pend.length ? `<button class="btn" id="tp-gasto">Validar como gasto</button> <button class="btn" id="tp-sc">✓ Validar sin cruzar</button><div id="tp-msg" style="margin-top:6px;font-weight:600"></div>` : ''}
        ${hechas.length ? `<div class="muted" style="font-size:.85em;margin-top:10px">✓ Ya cuadradas, pendientes de contabilizar: ${hechas.map(f => `${escH(f.numero || 'sin nº')} (${tpEur(f.base_odoo)}${f.vence ? ', vence ' + coDate(f.vence) : ''})`).join(' · ')}</div>` : ''}
      </div>
    </div></div>`;
}

function tpCalc() {
  const det = $('#tp-det'); if (!det) return;
  const marc = [...det.querySelectorAll('.tp-a:checked')].reduce((s, x) => s + +x.dataset.b, 0);
  const sum = $('#tp-sum'); if (sum) sum.textContent = tpEur(marc);
  const fr = det.querySelector('.tp-f:checked'), dif = $('#tp-dif');
  if (!fr || !dif) return;
  const base = +det.querySelector(`.tp-base[data-f="${fr.value}"]`).value || 0, d = Math.round((base - marc) * 100) / 100;
  if (!marc) { dif.textContent = 'Marca los albaranes que lleva la factura'; dif.style.color = '#666'; return; }
  dif.textContent = Math.abs(d) < 0.01 ? '✅ Cuadra al céntimo' : Math.abs(d) <= TP.tolerancia ? `🟢 Diferencia ${tpEur(d)}: dentro del margen, se ajusta a la factura` : `🟠 Diferencia ${tpEur(d)}: más que el margen (${tpEur(TP.tolerancia)}), revísala`;
  dif.style.color = Math.abs(d) <= TP.tolerancia ? '#2b8a3e' : '#e8590c';
}

function tpEventos(p) {
  const det = $('#tp-det');
  det.querySelectorAll('.tp-a, .tp-f, .tp-base').forEach(x => x.oninput = x.onchange = tpCalc);
  const td = det.querySelector('.tp-todos'); if (td) td.onclick = e => { e.preventDefault(); det.querySelectorAll('.tp-a').forEach(x => x.checked = true); tpCalc(); };
  tpCalc();
  const msg = (t, ok) => { const m = $('#tp-msg'); if (m) { m.textContent = t; m.style.color = ok ? '#2b8a3e' : '#c92a2a'; } };
  const cua = $('#tp-cua');
  if (cua) cua.onclick = async () => {
    const fr = det.querySelector('.tp-f:checked'); const pos = [...det.querySelectorAll('.tp-a:checked')].map(x => +x.value);
    if (!fr) return msg('Elige la factura');
    if (!pos.length) return msg('Marca los albaranes que lleva la factura');
    const fid = +fr.value, body = { factura_id: fid, pedido_ids: pos, base_factura: det.querySelector(`.tp-base[data-f="${fid}"]`).value, vence: det.querySelector(`.tp-vence[data-f="${fid}"]`).value };
    if (!body.vence && (TP.proveedores.find(p => p.id === TP_SEL) || {}).plazo == null && !confirm('La factura no tiene vencimiento: no saldrá en Vencimientos hasta que se lo pongas. ¿Seguir?')) return;
    cua.disabled = true; cua.textContent = 'Cuadrando…';
    try {
      let r = await jpost('/api/compras/tablero/cuadrar', body);
      if (!r.ok && r.diferencia !== undefined) {
        if (!confirm(`La factura (${tpEur(r.base_factura)}) y los albaranes marcados (${tpEur(r.base_albaranes)}) se diferencian en ${tpEur(r.diferencia)}, más que el margen de ${tpEur(r.tolerancia)}.\n\n¿Lo has revisado y la validas igualmente? La diferencia irá en una línea de ajuste.`)) { cua.disabled = false; cua.textContent = '⚖️ Cuadrar y pasar a contabilidad'; return; }
        r = await jpost('/api/compras/tablero/cuadrar', { ...body, forzar: true });
      }
      msg(`✅ Cuadrada con ${r.pedido}${r.ajuste ? ` · ajuste ${tpEur(r.ajuste)}` : ''} · queda en borrador (${tpEur(r.total)} con IVA)`, true);
      setTimeout(tpOpen, 1800);
    } catch (e) { msg('⚠️ ' + e.message); cua.disabled = false; cua.textContent = '⚖️ Cuadrar y pasar a contabilidad'; }
  };
  const pm = det.querySelector('.tp-pasm');
  if (pm) pm.onclick = async e => { e.preventDefault();
    const ids = [...det.querySelectorAll('.tp-a:checked')].map(x => +x.value);
    if (!ids.length) return alertBox('Marca primero los albaranes');
    if (!confirm(`¿Dar por pasados ${ids.length} albarán(es)? Dejarán de salir para cuadrar.`)) return;
    try { await jpost('/api/compras/pedidos/ocultar', { pedido_ids: ids }); tpOpen(); } catch (er) { alertBox(er.message); } };
  det.querySelectorAll('.tp-pas').forEach(x => x.onclick = async e => { e.preventDefault(); e.stopPropagation();
    try { await jpost('/api/compras/pedidos/ocultar', { pedido_ids: [+x.dataset.po] }); x.closest('label').style.opacity = .35; x.textContent = '✓ pasado'; setTimeout(tpOpen, 900); } catch (er) { alertBox(er.message); } });
  const sc = $('#tp-sc');
  if (sc) sc.onclick = async () => {
    const fr = det.querySelector('.tp-f:checked'); if (!fr) return msg('Elige la factura');
    const fid = +fr.value, vence = det.querySelector(`.tp-vence[data-f="${fid}"]`).value, pos = [...det.querySelectorAll('.tp-a:checked')].map(x => +x.value);
    const motivo = prompt(`¿Por qué no se cruza? (queda anotado en la factura)${pos.length ? `\nLos ${pos.length} albaranes marcados se darán por pasados.` : ''}`, 'Revisada, no cuadra con los albaranes del panel');
    if (motivo === null) return;
    try { await jpost('/api/compras/tablero/sin_cruzar', { factura_id: fid, vence, motivo, pedido_ids: pos }); msg('✅ Validada sin cruzar: queda en borrador para contabilidad', true); setTimeout(tpOpen, 1400); }
    catch (e) { msg('⚠️ ' + e.message); }
  };
  const ga = $('#tp-gasto');
  if (ga) ga.onclick = async () => {
    const fr = det.querySelector('.tp-f:checked'); if (!fr) return msg('Elige la factura');
    const fid = +fr.value, vence = det.querySelector(`.tp-vence[data-f="${fid}"]`).value;
    if (!vence && !confirm('Sin vencimiento no saldrá en Vencimientos. ¿Seguir?')) return;
    try { await jpost('/api/compras/tablero/gasto', { factura_id: fid, vence }); msg('✅ Validada como gasto: queda en borrador', true); setTimeout(tpOpen, 1500); }
    catch (e) { msg('⚠️ ' + e.message); }
  };
}

function tpGastos() {
  const G = TP.gastos.filter(f => f.marca !== 'gasto'), V = TP.gastos.filter(f => f.marca === 'gasto'), S = TP.sin_proveedor;
  return `<div style="margin-top:16px;background:#fff;border:1px solid #e4e1da;border-radius:12px;padding:10px 14px">
    <div style="font-weight:600;margin-bottom:6px">💡 Facturas de gasto, sin albarán (${G.length}) <small class="muted" style="font-weight:normal">luz, renting, teléfono, servicios… · revísalas, ponles vencimiento y valídalas: quedan en borrador para contabilidad</small></div>
    ${G.map(f => `<div class="tp-g" data-f="${f.id}" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;border-bottom:1px solid #f0eef3;padding:6px 0;font-size:.92em">
      <b style="min-width:200px">${escH(f.proveedor)}</b>${f.duplicada ? ` <span style="color:#c92a2a;font-weight:600">⚠️ duplicada (${escH(f.duplicada)})</span>` : ''}<span class="muted">${escH(f.numero || 'sin nº')} · ${coDate(f.fecha)} · ${escH(f.empresa)}</span>
      <span style="margin-left:auto"><b>${tpEur(f.total)}</b> <small class="muted">(base ${tpEur(f.base_odoo)})</small></span> ${tpPdf(f.pdf)}
      vence <input type="date" class="tp-gv" value="${escH(f.vence)}">
      ${f.marca === 'gasto' ? '<span style="color:#2b8a3e;font-weight:600">✓ validada</span>' : '<button class="btn tp-gok">Validar</button>'} <button class="lnk tp-nn" title="Va a nombre de otro (somos intermediarios): se cancela y Mayte no la ve">🚫 No es nuestra</button></div>`).join('') || '<p class="muted">Ninguna</p>'}
    ${V.length ? `<p class="muted" style="margin:8px 0 0;font-size:.85em">✓ ${V.length} ya validada${V.length > 1 ? 's' : ''} por ti: están con Mayte (${tpEur(V.reduce((a, f) => a + f.total, 0))}).</p>` : ''}
    ${S.length ? `<div style="margin-top:12px;padding:8px 10px;background:#fff0f0;border-radius:8px"><b style="color:#c92a2a">⚠️ ${S.length} factura${S.length > 1 ? 's' : ''} sin proveedor</b> <small class="muted">el panel no supo de quién era: abre el PDF y elige el proveedor</small>
      ${S.map(f => `<div class="tp-sp" data-f="${f.id}" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:6px;font-size:.92em">
        <span>${escH(f.numero || 'sin nº')} · ${coDate(f.fecha)} · ${escH(f.empresa)} · <b>${tpEur(f.total)}</b></span> ${tpPdf(f.pdf)} <button class="lnk tp-nn">🚫 No es nuestra</button>
        <span style="position:relative"><input class="tp-spq" placeholder="Buscar proveedor por nombre o NIF…" style="width:240px"><span class="tp-sps" style="position:absolute;left:0;top:100%;background:#fff;border:1px solid #ddd;border-radius:6px;z-index:5;min-width:260px"></span></span></div>`).join('')}</div>` : ''}
  </div>`;
}

function tpEventosGastos() {
  document.querySelectorAll('.tp-sp').forEach(r => {
    const q = r.querySelector('.tp-spq'), box = r.querySelector('.tp-sps'); let t;
    q.oninput = () => { clearTimeout(t); t = setTimeout(async () => {
      if (q.value.trim().length < 2) { box.innerHTML = ''; return; }
      const l = await api('/api/compras/proveedores?q=' + encodeURIComponent(q.value.trim()));
      box.innerHTML = l.map(p => `<a href="#" data-p="${p.id}" style="display:block;padding:4px 8px">${escH(p.display_name)} <small class="muted">${escH(p.vat || '')}</small></a>`).join('') || '<small class="muted" style="padding:4px 8px;display:block">Ninguno</small>';
      box.querySelectorAll('[data-p]').forEach(a => a.onclick = async e => { e.preventDefault();
        try { await jpost('/api/compras/tablero/proveedor', { factura_id: +r.dataset.f, partner_id: +a.dataset.p }); box.innerHTML = ''; q.value = '✓ ' + a.textContent.trim(); q.disabled = true; setTimeout(tpOpen, 1200); }
        catch (er) { alertBox(er.message); } });
    }, 300); };
  });
  document.querySelectorAll('.tp-g').forEach(r => {
    const fid = +r.dataset.f, v = r.querySelector('.tp-gv'), ok = r.querySelector('.tp-gok');
    v.onchange = async () => { try { await jpost('/api/compras/tablero/vence', { factura_id: fid, vence: v.value }); } catch (e) { alertBox(e.message); } };
    if (ok) ok.onclick = async () => {
      if (!v.value && !confirm('Sin vencimiento no saldrá en Vencimientos. ¿Validar igualmente?')) return;
      ok.disabled = true;
      try { await jpost('/api/compras/tablero/gasto', { factura_id: fid, vence: v.value }); ok.outerHTML = '<span style="color:#2b8a3e;font-weight:600">✓ validada</span>'; }
      catch (e) { alertBox(e.message); ok.disabled = false; }
    };
  });
}

function tpPedirFac(p) {
  const pend = p.albaranes.filter(a => !(p.contabilizadas || []).some(f => f.sugeridos.includes(a.id)));
  const cuerpo = `Buenos días,\n\nNo nos constan las facturas de estos albaranes:\n\n${pend.map(a => `- Albarán ${a.albaran || '(sin nº)'} del ${coDate(a.fecha)}: ${tpEur(a.base)} + IVA`).join('\n')}\n\n¿Nos las podéis enviar, por favor? Si ya están facturadas, indicadnos el número de factura.\n\nGracias,\nFolder Castellón`;
  return `mailto:${encodeURIComponent(p.email || '')}?subject=${encodeURIComponent('Facturas pendientes de recibir')}&body=${encodeURIComponent(cuerpo)}`;
}

function tpContab(p) {
  const C = p.contabilizadas || [];
  if (!C.length) return '';
  const con = C.filter(f => f.sugeridos.length), sin = C.filter(f => !f.sugeridos.length);
  const alb = id => p.albaranes.find(a => a.id === id) || {};
  const fila = f => `<div class="tp-c" data-m="${f.id}" style="border:1px solid #cfe0f3;background:#f6faff;border-radius:8px;padding:7px 9px;margin-bottom:6px;font-size:.9em">
      <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap"><b>Factura ${escH(f.numero)}</b> <span class="muted">${coDate(f.fecha)} · ${escH(f.empresa)} · ${escH(f.asiento)}</span>
        ${f.pagada ? '<small style="color:#2b8a3e">pagada</small>' : ''} <b style="margin-left:auto">${tpEur(f.base)}</b> ${tpPdf(f.pdf)}</div>
      <details ${f.sugeridos.length ? 'open' : ''} style="margin-top:4px"><summary class="muted" style="cursor:pointer">${f.sugeridos.length ? `Cuadra con ${f.sugeridos.length} albarán${f.sugeridos.length > 1 ? 'es' : ''}` : 'Elegir sus albaranes a mano'}</summary>
        ${(f.sugeridos.length ? f.sugeridos.map(alb).concat(p.albaranes.filter(a => !f.sugeridos.includes(a.id))) : p.albaranes).map(a => `<label style="display:flex;gap:6px;padding:2px 0">
          <input type="checkbox" class="tp-ca" value="${a.id}" data-b="${a.base}" ${f.sugeridos.includes(a.id) ? 'checked' : ''}>
          <span style="flex:1">${escH(a.albaran || a.pedido)} <span class="muted">${escH(a.pedido)} · ${coDate(a.fecha)}</span></span><span>${tpEur(a.base)}</span></label>`).join('')}
        <div style="display:flex;gap:6px;margin-top:4px;flex-wrap:wrap"><button class="btn tp-cok">✅ Son de esta factura: darlos por facturados</button>
          <button class="btn tp-cno" title="Es de albaranes ya enlazados antes, o de un gasto">No es de ningún albarán pendiente</button><span class="tp-cmsg" style="font-weight:600"></span></div>
      </details></div>`;
  return `<div style="margin-bottom:12px"><div class="muted" style="font-size:.85em;margin-bottom:4px">📘 Facturas que contabilidad ya metió en Odoo sin enlazar a los albaranes</div>
    ${con.map(fila).join('')}
    ${sin.length ? `<details><summary class="muted" style="cursor:pointer;font-size:.88em">${sin.length} factura${sin.length > 1 ? 's' : ''} más sin pareja por importe</summary>${sin.map(fila).join('')}</details>` : ''}</div>`;
}

function tpEventosContab() {
  document.querySelectorAll('.tp-c').forEach(d => {
    const mid = +d.dataset.m, msg = d.querySelector('.tp-cmsg');
    const go = async pos => {
      try { await jpost('/api/compras/tablero/ya_facturado', { move_id: mid, pedido_ids: pos }); d.style.opacity = .45; msg.style.color = '#2b8a3e';
        msg.textContent = pos.length ? `✓ ${pos.length} albarán${pos.length > 1 ? 'es' : ''} dado${pos.length > 1 ? 's' : ''} por facturado${pos.length > 1 ? 's' : ''}` : '✓ quitada';
        setTimeout(tpOpen, 1200); }
      catch (e) { msg.style.color = '#c92a2a'; msg.textContent = e.message; }
    };
    d.querySelector('.tp-cok').onclick = () => { const pos = [...d.querySelectorAll('.tp-ca:checked')].map(x => +x.value); if (!pos.length) { msg.textContent = 'Marca sus albaranes'; return; } go(pos); };
    d.querySelector('.tp-cno').onclick = () => go([]);
  });
}

async function tpCorreo() {
  const b = $('#tp-correo'); if (!b) return;
  try { const r = await api('/api/correo_facturas/pendientes'); if (!r.n) return;
    b.innerHTML = `<button class="ac-go" id="tp-traer">📧 Traer ${r.n} factura${r.n > 1 ? 's' : ''} del correo</button>`;
    $('#tp-traer').onclick = async e => {
      e.target.disabled = true; e.target.textContent = 'Pasándolas…';
      try { const x = await jpost('/api/correo_facturas/pasar', {});
        b.innerHTML = `<span style="color:#2b8a3e;font-weight:600">✓ ${x.pdfs} PDF pasados: se están leyendo (de 3 en 3) y aparecerán aquí en unos minutos</span>${x.errores.length ? '<br><small class="err">' + escH(x.errores.join(' · ')) + '</small>' : ''}`;
        setTimeout(tpOpen, 90000); }
      catch (er) { alertBox(er.message); e.target.disabled = false; }
    };
  } catch (e) { }
}

function tpPlazoEventos(box) {
  box.querySelectorAll('.tp-plazo').forEach(i => i.onchange = async () => {
    try { const r = await jpost('/api/compras/plazos', { partner_id: +i.dataset.p, dias: i.value });
      const p = TP.proveedores.find(x => x.id === +i.dataset.p); if (p) p.plazo = i.value === '' ? null : +i.value;
      alertBox(i.value === '' ? 'Plazo quitado' : `✅ Plazo guardado: ${i.value} días desde la fecha de factura` + (r.aplicadas ? ` · aplicado a ${r.aplicadas} factura(s) en borrador` : ''));
      tpOpen();
    } catch (e) { alertBox(e.message); }
  });
}
async function tpPlazos() {
  const b = $('#tp-plz-b');
  try { const l = await api('/api/compras/plazos');
    b.innerHTML = `<p class="muted" style="font-size:.88em">Cada factura que entre de estos proveedores (por correo, subida o a mano) lleva el vencimiento puesto solo: fecha de factura + sus días, y aparece en Vencimientos. Al cambiar un plazo se recalculan sus facturas en borrador.</p>
      <table style="font-size:.9em;border-collapse:collapse">${l.map(r => `<tr><td style="padding:3px 10px 3px 0">${escH(r.nombre)}</td><td><input type="number" min="0" class="tp-plazo" data-p="${r.partner_id}" value="${r.dias}" style="width:56px"> días</td>
        <td><a href="#" class="lnk tp-plz-x" data-p="${r.partner_id}" style="font-size:.85em">quitar</a></td></tr>`).join('') || '<tr><td class="muted">Aún no hay ninguno</td></tr>'}</table>
      <div style="margin-top:8px;display:flex;gap:6px;align-items:center;flex-wrap:wrap">Añadir: <input id="tp-plz-q" type="search" placeholder="Buscar proveedor…" style="width:220px"><select id="tp-plz-s"></select>
        <input id="tp-plz-d" type="number" min="0" placeholder="días" style="width:64px"><button class="btn" id="tp-plz-g">Guardar</button></div>`;
    tpPlazoEventos(b);
    b.querySelectorAll('.tp-plz-x').forEach(a => a.onclick = async e => { e.preventDefault(); await jpost('/api/compras/plazos', { partner_id: +a.dataset.p, dias: '' }); tpPlazos(); });
    let t; $('#tp-plz-q').oninput = e => { clearTimeout(t); t = setTimeout(async () => {
      const r = await api('/api/compras/proveedores?q=' + encodeURIComponent(e.target.value.trim()));
      $('#tp-plz-s').innerHTML = r.map(p => `<option value="${p.id}">${escH(p.display_name)}</option>`).join(''); }, 300); };
    $('#tp-plz-g').onclick = async () => { const pid = +$('#tp-plz-s').value, d = $('#tp-plz-d').value;
      if (!pid || d === '') return alertBox('Elige proveedor y días');
      try { const r = await jpost('/api/compras/plazos', { partner_id: pid, dias: d }); alertBox(`✅ Guardado` + (r.aplicadas ? ` · aplicado a ${r.aplicadas} borrador(es)` : '')); tpPlazos(); } catch (e) { alertBox(e.message); } };
  } catch (e) { b.innerHTML = `<p class="err">${escH(e.message)}</p>`; }
}

// «No es nuestra»: facturas a nombre de otro (somos intermediarios) -> se cancelan y Mayte no las ve
document.addEventListener('click', async e => {
  const b = e.target.closest('.tp-nn'); if (!b) return;
  const fila = b.closest('[data-f]'); const id = +fila.dataset.f;
  const motivo = prompt('¿Quitar esta factura? Se cancela en Odoo y contabilidad no la verá.\nMotivo (puedes dejarlo así):', 'No es factura nuestra: va a nombre de otro, somos intermediarios');
  if (motivo === null) return;
  b.disabled = true;
  try { await jpost('/api/compras/tablero/no_nuestra', { factura_id: id, motivo });
    fila.style.opacity = .35; fila.querySelectorAll('button,input').forEach(x => x.disabled = true); b.insertAdjacentHTML('afterend', ' <b style="color:#c92a2a">quitada</b>');
    if (TP && TP.por_ok) TP.por_ok = TP.por_ok.filter(f => f.id !== id); }
  catch (er) { alertBox(er.message); b.disabled = false; }
});
