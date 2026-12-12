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

function tpPinta() {
  const box = $('#co-cua'), R = TP.resumen;
  const lista = TP.proveedores.filter(p => TP_IC ? p.entre_empresas : !p.entre_empresas);
  if (!TP_SEL && lista.length) TP_SEL = lista[0].id;
  const sel = TP.proveedores.find(p => p.id === TP_SEL);
  box.innerHTML = `${tpPorOk()}
  <div style="display:flex;gap:10px;flex-wrap:wrap;margin:6px 0 12px">
    ${[['Albaranes sin factura', `${R.albaranes} · ${tpEur(R.base_albaranes)}`], ['Facturas por cuadrar', R.facturas], ['Gastos por validar', R.gastos]]
      .map(([t, v]) => `<div style="background:#f3f0f7;border-radius:10px;padding:8px 14px;min-width:150px"><div class="muted" style="font-size:.85em">${t}</div><div style="font-size:1.25em;font-weight:600">${v}</div></div>`).join('')}
    ${R.parejas ? `<div style="background:#e7f1fb;border-radius:10px;padding:8px 14px"><div class="muted" style="font-size:.85em">Ya facturados en Odoo sin enlazar</div>
      <div style="font-weight:600">${R.alb_con_pareja} albaranes en ${R.parejas} facturas <button class="btn" id="tp-todas" style="margin-left:6px">✅ Enlazarlos todos</button></div></div>` : ''}
    <div id="tp-correo" style="align-self:center"></div>
    <div style="align-self:center;margin-left:auto;font-size:.9em">Margen para validar aunque no cuadre:
      <input id="tp-tol" type="number" min="0" step="0.5" value="${TP.tolerancia}" style="width:64px"> €</div>
  </div>
  <div style="display:grid;grid-template-columns:260px minmax(0,1fr);gap:14px;align-items:start">
    <div>
      <div style="display:flex;gap:4px;margin-bottom:6px">
        <button class="btn tp-ic" data-v="0" style="${!TP_IC ? 'background:#4c1d70;color:#fff' : ''}">Proveedores</button>
        <button class="btn tp-ic" data-v="1" style="${TP_IC ? 'background:#4c1d70;color:#fff' : ''}" title="Compras entre Distriplus, Logipaper e Ingraf">Entre mis empresas</button></div>
      <div style="display:flex;flex-direction:column;gap:6px;max-height:70vh;overflow:auto;padding-right:4px">
      ${lista.map(p => { const [col, txt] = tpSem[p.semaforo] || ['#999', '']; const nf = p.facturas.filter(f => !f.cuadrada).length;
        return `<div class="tp-p" data-id="${p.id}" style="cursor:pointer;background:#fff;border:${p.id === TP_SEL ? '2px solid #4c1d70' : '1px solid #e4e1da'};border-left:5px solid ${col};border-radius:8px;padding:7px 10px">
          <div style="font-weight:600;font-size:.95em">${escH(p.nombre)}</div>
          <div class="muted" style="font-size:.82em">${p.albaranes.length} alb. ${tpEur(p.base_albaranes)} · ${nf ? nf + ' factura' + (nf > 1 ? 's' : '') + ' ' + tpEur(p.base_facturas) : 'sin factura'}</div>
          <div style="font-size:.78em;color:${col};font-weight:600">${txt}${p.dias_max > 30 ? ` · albarán de hace ${p.dias_max} días` : ''}</div></div>`; }).join('') || '<p class="muted">Nada pendiente 🎉</p>'}
      </div>
    </div>
    <div id="tp-det">${sel ? tpDetalle(sel) : '<p class="muted">Elige un proveedor</p>'}</div>
  </div>
  ${tpGastos()}
  <details id="tp-plz" style="margin-top:14px;background:#fff;border:1px solid #e4e1da;border-radius:12px;padding:8px 14px"><summary style="cursor:pointer;font-weight:600">📅 Plazos de pago de los proveedores</summary><div id="tp-plz-b"><p class="muted">Cargando…</p></div></details>`;
  $('#tp-plz').ontoggle = () => { if ($('#tp-plz').open) tpPlazos(); };
  tpPlazoEventos(box);
  box.querySelectorAll('.tp-p').forEach(d => d.onclick = () => { TP_SEL = +d.dataset.id; tpPinta(); });
  box.querySelectorAll('.tp-ic').forEach(b => b.onclick = () => { TP_IC = b.dataset.v === '1'; TP_SEL = null; tpPinta(); });
  const bt = $('#tp-todas');
  if (bt) bt.onclick = async () => {
    if (!confirm(`Se darán por facturados ${R.alb_con_pareja} albaranes que cuadran por importe con ${R.parejas} facturas ya contabilizadas en Odoo.\n\nRevisa antes algún proveedor si quieres. ¿Enlazar todos?`)) return;
    bt.disabled = true; bt.textContent = 'Enlazando…';
    try { const r = await jpost('/api/compras/tablero/ya_facturado', { todas: true }); alertBox(`✅ ${r.albaranes} albaranes dados por facturados con ${r.facturas} facturas`); tpOpen(); }
    catch (e) { alertBox(e.message); bt.disabled = false; }
  };
  tpCorreo();
  $('#tp-tol').onchange = async e => { try { await jpost('/api/compras/tablero/tolerancia', { euros: e.target.value }); TP.tolerancia = +e.target.value; tpCalc(); } catch (er) { alertBox(er.message); } };
  if (sel) { tpEventos(sel); tpEventosContab(); }
  tpEventosGastos();
  tpEventosOk(box);
}

// ---------- paso previo: lo que espera tu OK antes de pasar a Mayte ----------
function tpPorOk() {
  const L = TP.por_ok || [];
  if (!L.length) return `<div style="background:#ebfbee;border:1px solid #b2f2bb;border-radius:12px;padding:10px 14px;margin-bottom:10px">✅ <b>Nada esperando tu OK.</b> Todo lo que ha entrado ya está en los borradores de Mayte.</div>`;
  const gid = new Set((TP.gastos || []).map(f => f.id)), prov = {};
  TP.proveedores.forEach(p => p.facturas.forEach(f => prov[f.id] = p.id));
  const alb = L.filter(f => !gid.has(f.id)), gas = L.filter(f => gid.has(f.id));
  const fila = (f, botones) => `<div class="tp-ok" data-f="${f.id}" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;background:#fff;border:1px solid #e4e1da;border-left:5px solid ${f.cuadrada ? '#2b8a3e' : '#e8590c'};border-radius:8px;padding:7px 10px">
      <div style="flex:1;min-width:220px"><b>${escH(f.proveedor || 'Sin proveedor')}</b> <span class="muted">${escH(f.numero)} · ${coDate(f.fecha)} · ${escH(f.empresa)}</span>
        <div style="font-size:.85em">${tpEur(f.total)} ${f.cuadrada ? '<span style="color:#2b8a3e;font-weight:600">· cuadra con sus albaranes ✓</span>' : ''}${f.duplicada ? ` <span style="color:#c92a2a">· ¿duplicada? (${escH(f.duplicada)})</span>` : ''}</div></div>
      ${tpPdf(f.pdf)} ${botones(f)} <button class="lnk tp-nn" title="Va a nombre de otro (somos intermediarios): se cancela y Mayte no la ve">🚫 No es nuestra</button></div>`;
  return `<div style="background:#fff8e6;border:2px solid #f59f00;border-radius:12px;padding:10px 14px;margin-bottom:12px">
    <div style="font-size:1.05em;font-weight:700;margin-bottom:6px">📥 Esperan tu OK: ${L.length} factura(s) <span class="muted" style="font-weight:normal;font-size:.85em">— Mayte no las ve hasta que les des el OK</span></div>
    <div style="display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:14px">
      <div><div style="font-weight:600;margin-bottom:4px">📦 Con albaranes (${alb.length})</div>
        <div style="display:flex;flex-direction:column;gap:6px">${alb.map(f => fila(f, x => x.cuadrada
          ? `<button class="btn tp-okv" style="background:#2b8a3e;color:#fff">✓ OK → Mayte</button>`
          : `<button class="btn ghost tp-okc" data-p="${prov[x.id] || ''}">⇄ Cuadrar con albaranes</button>`)).join('') || '<p class="muted">Ninguna</p>'}</div></div>
      <div><div style="font-weight:600;margin-bottom:4px">🧾 Gastos y sin albarán (${gas.length})</div>
        <div style="display:flex;flex-direction:column;gap:6px">${gas.map(f => fila(f, () => `<button class="btn tp-okg" style="background:#2b8a3e;color:#fff">✓ Es gasto · OK → Mayte</button>`)).join('') || '<p class="muted">Ninguna</p>'}</div></div>
    </div></div>`;
}

function tpEventosOk(box) {
  box.querySelectorAll('.tp-okv').forEach(b => b.onclick = async () => {
    const id = +b.closest('.tp-ok').dataset.f; b.disabled = true;
    try { await jpost(`/api/compras/facturas/${id}/marcar`, { tipo: 'validada' }); tpQuitaOk(id); } catch (e) { alertBox(e.message); b.disabled = false; }
  });
  box.querySelectorAll('.tp-okg').forEach(b => b.onclick = async () => {
    const id = +b.closest('.tp-ok').dataset.f; b.disabled = true;
    try { await jpost('/api/compras/tablero/gasto', { factura_id: id, vence: '' }); tpQuitaOk(id); } catch (e) { alertBox(e.message); b.disabled = false; }
  });
  box.querySelectorAll('.tp-okc').forEach(b => b.onclick = () => {
    if (b.dataset.p) { TP_SEL = +b.dataset.p; TP_IC = !!(TP.proveedores.find(p => p.id === TP_SEL) || {}).entre_empresas; tpPinta(); $('#tp-det').scrollIntoView({ behavior: 'smooth' }); }
  });
}

function tpQuitaOk(id) {
  TP.por_ok = (TP.por_ok || []).filter(f => f.id !== id);
  const el = document.querySelector(`.tp-ok[data-f="${id}"]`);
  if (el) { el.style.opacity = .4; el.querySelector('div').insertAdjacentHTML('beforeend', ' <b style="color:#2b8a3e">→ enviada a Mayte</b>'); el.querySelectorAll('button').forEach(x => x.remove()); }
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
          <b>${tpEur(a.base)}</b> <a href="#" class="lnk tp-pas" data-po="${a.id}" title="Ya está facturado o no hace falta cruzarlo: que deje de salir" style="font-size:.8em">dar por pasado</a></label>`).join('') || '<p class="muted" style="font-size:.9em">No hay albaranes pendientes de este proveedor. Si la factura es de algo sin albarán, márcala como gasto.</p>'}
        ${p.albaranes.length ? `<div style="margin-top:6px;font-size:.9em"><a href="#" class="lnk tp-todos">marcar todos</a> · Marcados: <b id="tp-sum">0,00 €</b></div>` : ''}
      </div>
      <div><div class="muted" style="font-size:.85em;margin-bottom:4px">🧾 Facturas por cuadrar</div>
        ${pend.map((f, i) => `<label style="display:block;border:1px solid #e4e1da;border-radius:8px;padding:7px 9px;margin-bottom:6px;cursor:pointer">
          <div style="display:flex;gap:6px;align-items:center"><input type="radio" name="tp-f" class="tp-f" value="${f.id}" ${i === 0 ? 'checked' : ''}>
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
    ${V.length ? `<details style="margin-top:8px"><summary class="muted" style="cursor:pointer">✓ ${V.length} gasto${V.length > 1 ? 's' : ''} ya validado${V.length > 1 ? 's' : ''}, en borrador para que contabilidad los pase (${tpEur(V.reduce((a, f) => a + f.total, 0))})</summary>
      ${V.map(f => `<div style="font-size:.88em;padding:2px 0">${escH(f.proveedor)} · ${escH(f.numero || 'sin nº')} · ${tpEur(f.total)}${f.vence ? ' · vence ' + coDate(f.vence) : ''} ${tpPdf(f.pdf)}</div>`).join('')}</details>` : ''}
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
