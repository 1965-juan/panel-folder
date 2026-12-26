
// líneas con margen por debajo del 30 % (salvo catálogo Folder); solo llega el margen a administración y almacén
const mgBajos = d => (d.lineas || []).filter(l => l.margen != null && l.margen < 30 && !l.cat_folder);
const mgTexto = b => b.map(l => `· ${(l.product_id || [0, l.name])[1]}: ${l.margen} % (coste ${(+l.coste).toFixed(2)} €, vendes a ${(+l.price_unit).toFixed(2)} €${l.discount ? ' -' + l.discount + '%' : ''})`).join('\n');
const $ = s => document.querySelector(s);
const eur = n => (n || 0).toLocaleString('es-ES', { style: 'currency', currency: 'EUR' });
const fdate = s => s ? s.slice(8, 10) + '/' + s.slice(5, 7) + '/' + s.slice(2, 4) : '';
let ODOO = '', company = 'all', MODS = [];
try { company = localStorage.getItem('pf_company') || 'all'; } catch (e) {}

// email escrito a mano: opción de dejarlo guardado en Odoo (como email de la ficha o como contacto nuevo)
const htmlGuardaEmail = (pref, fichaSinEmail) => `<div class="${pref}-gu" style="margin:2px 0 6px;font-size:.92em">Guardar ese email en Odoo:
  <label><input type="radio" name="${pref}-gm" value="" checked> no</label>
  <label><input type="radio" name="${pref}-gm" value="contacto"> como contacto nuevo</label>
  ${fichaSinEmail ? `<label><input type="radio" name="${pref}-gm" value="principal"> como email principal de la ficha</label>` : ''}
  <span class="${pref}-gc" hidden> · nombre <input class="${pref}-gn" placeholder="Ana López" style="width:9em"> cargo <input class="${pref}-gcg" placeholder="Compras" style="width:7em"></span></div>`;
const wireGuardaEmail = (box, pref) => box.querySelectorAll(`[name=${pref}-gm]`).forEach(r => r.onchange = () => { box.querySelector(`.${pref}-gc`).hidden = r.value !== 'contacto' || !r.checked; });
async function guardaEmail(box, pref, oid, emails, base) {
  const modo = (box.querySelector(`[name=${pref}-gm]:checked`) || {}).value;
  if (!modo || !emails.length) return '';
  const out = [];
  for (const email of emails) {
    try { const r = await jpost(`${base || `/api/ventas/${oid}`}/guardar_email?company=${company}`, { email, modo, nombre: (box.querySelector(`.${pref}-gn`) || {}).value || '', cargo: (box.querySelector(`.${pref}-gcg`) || {}).value || '' }); out.push(r.mensaje); }
    catch (e) { out.push('⚠️ ' + e.message); }
  }
  return out.join(' · ');
}
async function api(path) {
  const r = await fetch(path, { credentials: 'same-origin' });
  if (r.status === 401) { location.href = '/entrar'; return; }
  const j = await r.json();
  if (!r.ok) throw new Error(j.detail || r.statusText);
  return j;
}

function showErr(msg) { const e = $('#err'); e.textContent = msg; e.hidden = !msg; }

// sin ORD/nº de pedido del cliente: vacío o con nuestro propio nº de pedido (S01234) puesto por Odoo
const faltaOrd = c => !!c.pide_ord && (!c.su_ref || /^S\d{4,}$/i.test(c.su_ref.trim()));

function card(c) {
  const d = document.createElement('div');
  d.className = 'card ' + (c.estado || '') + (c.vencida ? ' vencida' : '') + (c.web ? ' web' : '');
  const right = c.model === 'account.move'
    ? `<b>${eur(c.pendiente)}</b>${c.pendiente !== c.total ? `<small> de ${eur(c.total)}</small>` : ''}`
    : `<b>${eur(c.total)}</b>`;
  let foot = fdate(c.fecha);
  if (c.estado === 'presupuesto' && c.caduca) foot += ` · válido hasta ${fdate(c.caduca)}`;
  if (c.estado === 'caducado') foot += ` · caducó ${fdate(c.caduca)}`;
  if (c.estado === 'pedido' && c.entrega === 'partial') foot += ' · servido en parte';
  if (c.model === 'account.move' && !c.borrador) foot += ` · vence ${fdate(c.vence)}` + (c.vencida ? ' (vencida)' : '');
  if (c.borrador && c.origen) { const o = c.origen.split(/,\s*/); foot += ` · ${o.slice(0, 2).join(', ')}${o.length > 2 ? ` y ${o.length - 2} más` : ''}`; }
  d.innerHTML = `<div class="c1"><span class="ref"></span>${right}</div>
    <div class="cli"></div><div class="c3"><span class="emp"></span><span>${foot}</span></div>`;
  d.querySelector('.ref').textContent = c.ref;
  if (c.model === 'account.move') { d.querySelector('.ref').style.cssText = 'font-size:.64em;letter-spacing:-.3px;white-space:nowrap;min-width:0;overflow:hidden;text-overflow:ellipsis'; d.querySelector('.c1').style.gap = '4px'; d.querySelector('.c1 b').style.whiteSpace = 'nowrap'; }
  if (c.entrega_a) d.querySelector('.cli').insertAdjacentHTML('afterend', `<div class="entrega-a" style="font-weight:600;color:#4c1d70;font-size:.92em;margin-top:1px">📍 ${escH(c.entrega_a)}</div>`);
  if (c.enviado || c.reclamado) d.querySelector('.cli').insertAdjacentHTML('afterend', `<div class="marcas">${c.enviado ? `<span class="mk mk-env">📧 Enviado${/\d/.test(c.enviado) ? ' ' + fdate(c.enviado) : ''}</span>` : ''}${c.reclamado ? `<span class="mk mk-rec">🔔 Reclamado ${fdate(c.reclamado)}</span>` : ''}</div>`);
  if (c.escrito) d.querySelector('.cli').insertAdjacentHTML('afterend', `<div class="marcas">${c.ord_reclamada && !c.pide_ord ? `<span class="mk mk-rec">📄 ORD reclamada ${fdate(c.ord_reclamada)}</span>` : ''}${c.escrito !== c.ord_reclamada || !c.ord_reclamada ? `<span class="mk mk-env">✉️ Escrito al cliente ${fdate(c.escrito)}${c.escritos > 1 ? ` (${c.escritos} veces)` : ''}</span>` : (c.escritos > 1 ? `<span class="mk mk-env">${c.escritos} correos</span>` : '')}</div>`);
  if (c.borrador) d.querySelector('.cli').insertAdjacentHTML('afterend', `<div class="marcas">${faltaOrd(c) ? '<span class="mk mk-rec">⚠ Falta la ORD / nº pedido del cliente (Gimeno)</span>' : `${c.su_ref ? `<span class="mk mk-env">Ref. ${escH(c.su_ref)}</span>` : ''}<span class="mk">Sin validar ni enviar</span>`}</div>`);
  if (c.model === 'account.move' && !c.borrador) d.querySelector('.c3').insertAdjacentHTML('afterend', c.fac_enviada
    ? '<div title="Factura enviada al cliente" style="margin-top:5px;font-size:12px;color:#1e7a3c;font-weight:600"><span style="display:inline-block;background:#1e9e4a;color:#fff;border-radius:3px;width:15px;height:15px;line-height:15px;text-align:center;font-size:11px;font-weight:700;vertical-align:-2px;margin-right:4px">✓</span>Enviada</div>'
    : '<div title="Esta factura no se ha enviado al cliente" style="margin-top:5px;font-size:12px;color:#b00020;font-weight:700"><span style="display:inline-block;border:2px solid #b00020;border-radius:3px;width:11px;height:11px;vertical-align:-2px;margin-right:4px"></span>Sin enviar</div>');
  if (c.reclamada) d.insertAdjacentHTML('beforeend', `<div title="Pago reclamado al cliente por email" style="margin-top:3px;font-size:12px;color:#a35a00;font-weight:600"><span style="display:inline-block;background:#f39200;color:#fff;border-radius:3px;width:15px;height:15px;line-height:15px;text-align:center;font-size:10px;vertical-align:-2px;margin-right:4px">🔔</span>Reclamada ${fdate(c.reclamada)}${c.reclamaciones > 1 ? ` (${c.reclamaciones}ª vez)` : ''}</div>`);
  if (c.web) d.querySelector('.ref').insertAdjacentHTML('afterend', '<span class="tag-web">WEB</span>');
  if (/^\s*transferencia\s*$/i.test(c.pago || '') && (c.estado === 'servido' || (c.estado === 'pedido' && c.entrega === 'partial')))
    d.querySelector('.cli').insertAdjacentHTML('afterend', `<div class="marcas"><span class="mk mk-rec" style="background:#ffe08a;color:#5a3d00;font-weight:700">💶 TRANSFERENCIA · facturar ya${c.entrega === 'partial' ? ' (falta servir algo)' : ''}</span></div>`);
  if (c.estado === 'carrito') d.querySelector('.cli').insertAdjacentHTML('afterend', `<div class="marcas"><span class="mk mk-rec">🛒 Carrito web sin terminar · no es un pedido</span>${c.avisado ? `<span class="mk mk-env">📧 Ayuda ofrecida ${fdate(c.avisado)}</span>` : (c.anonimo ? '<span class="mk">Visitante sin identificar</span>' : (c.email ? '' : '<span class="mk">Sin email</span>'))}</div>`);
  d.querySelector('.cli').textContent = nombreCorto(c);
  if (nombreCorto(c) !== c.cliente) d.querySelector('.cli').title = c.cliente;
  d.querySelector('.emp').textContent = c.empresa;
  if (c.model === 'sale.order' && c.cid === 5) { d.dataset.so = c.id; d.dataset.st = c.estado; }
  // Grupo Gimeno (plataforma de facturas): se ve sin entrar si ya lleva la ORD o si falta y si ya se ha pedido
  if (c.pide_ord && !c.borrador && c.estado !== 'carrito') {
    const sq = (bg, t) => `<span style="display:inline-block;${bg};border-radius:3px;width:15px;height:15px;line-height:15px;text-align:center;font-size:11px;font-weight:700;vertical-align:-2px;margin-right:4px">${t}</span>`;
    d.querySelector('.c3').insertAdjacentHTML('afterend', faltaOrd(c)
      ? `<div title="Grupo Gimeno: la factura necesita la ORD del cliente" style="margin-top:5px;font-size:12px;font-weight:700;color:#b00020">${sq('border:2px solid #b00020;width:11px;height:11px', '')}Falta la ORD${c.ord_reclamada ? ` <span style="color:#a35a00">· pedida ${fdate(c.ord_reclamada)}</span>` : ' · sin pedir'}</div>`
      : `<div title="Grupo Gimeno: ya lleva la ORD" style="margin-top:5px;font-size:12px;font-weight:600;color:#1e7a3c">${sq('background:#1e9e4a;color:#fff', '✓')}ORD ${escH(c.su_ref)}</div>`);
  }
  d.onclick = () => openDetail(c);
  return d;
}

// Grupo Gimeno: «FACSA Sociedad de Fomento Castellonense S.A» → «FACSA» (el punto de entrega va debajo con 📍)
function nombreCorto(c) {
  const n = c.cliente || '';
  if (!c.pide_ord) return n;
  const w = n.trim().split(/\s+/)[0] || '';
  return /^[A-ZÑ]{3,}$/.test(w) ? w : n;
}

// INGRAF: en cada presupuesto/pedido, si el trabajo ya está pedido a proveedor (GestProv o compra en Odoo)
async function gpMarcas() {
  const cs = [...document.querySelectorAll('.card[data-so]')].filter(x => ['presupuesto', 'pedido'].includes(x.dataset.st));
  if (!cs.length) return;
  let m; try { m = await jpost('/api/gestprov/marcas', { ids: cs.map(x => +x.dataset.so) }); } catch (e) { return; }
  const ok = '<span style="display:inline-block;background:#1e9e4a;color:#fff;border-radius:3px;width:15px;height:15px;line-height:15px;text-align:center;font-size:11px;font-weight:700;vertical-align:-2px;margin-right:4px">✓</span>';
  cs.forEach(x => {
    x.querySelector('.gp-mk')?.remove();
    const g = m[x.dataset.so] || {}, peds = (g.peds || []).join(', ');
    let h;
    if (x.dataset.st === 'pedido') {
      if (g.compra || g.odoo) h = `<div class="gp-mk" title="${escH(peds)}" style="color:#1e7a3c">${ok}Pedido a proveedor${peds ? ' · ' + escH(peds) : ''}</div>`;
      else if (g.manual) h = `<div class="gp-mk" style="color:#1e7a3c" title="Marcado a mano el ${escH(g.manual)}">${ok}Ya pedido a proveedor <a href="#" class="lnk gp-ya" data-si="0" style="font-weight:normal;font-size:11px">quitar</a></div>`;
      else if (g.n) h = `<div class="gp-mk" style="color:#a35a00">🏭 En GestProv (${escH(peds)}) · falta la compra <a href="#" class="lnk gp-ya" data-si="1" style="font-weight:normal;font-size:11px">ya está pedido</a></div>`;
      else h = '<div class="gp-mk" style="color:#b00020"><span style="display:inline-block;border:2px solid #b00020;border-radius:3px;width:11px;height:11px;vertical-align:-2px;margin-right:4px"></span>Sin pedir a proveedor <a href="#" class="lnk gp-ya" data-si="1" style="font-weight:normal;font-size:11px" title="Ya se pidió antes de GestProv o por otra vía">✓ ya está pedido</a></div>';
    } else if (g.n) h = `<div class="gp-mk" style="color:${g.precio ? '#1e7a3c' : '#1e5fa8'}">🏭 ${escH(peds)} · ${g.precio ? (g.precio === g.n ? 'precio recibido' : `${g.precio} de ${g.n} con precio`) : 'esperando precio'}</div>`;
    if (h) x.querySelector('.c3').insertAdjacentHTML('afterend', h.replace('class="gp-mk"', 'class="gp-mk" style2').replace(' style2 style="', ' style="margin-top:5px;font-size:12px;font-weight:600;'));
    const ya = x.querySelector('.gp-ya');
    if (ya) ya.onclick = async e => { e.preventDefault(); e.stopPropagation();
      try { await jpost('/api/gestprov/ya_pedido', { so_id: +x.dataset.so, si: ya.dataset.si === '1' }); gpMarcas(); } catch (er) { alertBox(er.message); } };
  });
}

function fill(col, list, sel = '.cards') {
  const box = document.querySelector(`.col[data-k="${col}"] ${sel}`);
  box.innerHTML = '';
  if (!list.length) box.innerHTML = '<p class="empty">Nada pendiente</p>';
  if (sel === '.cards' && (col === 'albaranes' || col === 'facturas')) fillAgrupado(box, col, list);
  else list.forEach(c => box.appendChild(card(c)));
  if (sel === '.cards') document.querySelector(`.col[data-k="${col}"] .n`).textContent = list.length;
}

// Albaranes y facturas: varios del mismo cliente se apilan detrás del más nuevo; al pulsar se abren
function fillAgrupado(box, col, list) {
  const gs = new Map();
  list.forEach(c => { const k = c.cliente || c.ref; if (!gs.has(k)) gs.set(k, []); gs.get(k).push(c); });
  for (const [cli, ls] of gs) {
    if (ls.length === 1) { box.appendChild(card(ls[0])); continue; }
    ls.sort((a, b) => (b.fecha || '').localeCompare(a.fecha || ''));
    const tot = ls.reduce((a, c) => a + (col === 'facturas' ? (c.pendiente || 0) : (c.total || 0)), 0);
    const w = document.createElement('div');
    w.className = 'pila';
    w.style.cssText = 'position:relative;margin-bottom:14px';
    const top = card(ls[0]);
    top.style.cssText += ';position:relative;z-index:2;box-shadow:6px 6px 0 -1px #fff, 6px 6px 0 0 #cfc8dc, 0 1px 3px rgba(0,0,0,.08)';
    top.insertAdjacentHTML('beforeend', `<div style="margin-top:6px;font-size:12px;font-weight:700;color:#4c1d70">📚 ${ls.length} ${col === 'facturas' ? 'facturas' : 'albaranes'} de este cliente · ${eur(tot)}
      <span style="font-weight:600;color:#1a73e8">→ ${col === 'facturas' ? 'ver todas' : 'facturar en Facturación'}</span></div>`);
    top.onclick = e => {
      e.stopPropagation();
      if (col === 'albaranes') { window.FA_ABRIR = { cliente: cli, refs: ls.flatMap(c => [c.ref, c.origen, c.pedido].filter(Boolean)) }; location.hash = '#facturacion'; return; }
      const abierto = w.querySelector('.pila-todas');
      if (abierto) { abierto.remove(); return; }
      const t = document.createElement('div'); t.className = 'pila-todas'; t.style.cssText = 'margin:6px 0 0 10px;border-left:3px solid #cfc8dc;padding-left:6px';
      ls.forEach(c => t.appendChild(card(c))); w.appendChild(t);
    };
    w.appendChild(top);
    box.appendChild(w);
  }
}

async function load() {
  showErr('');
  document.body.classList.add('loading');
  try {
    const q = $('#q').value.trim();
    let d = await api(`/api/ventas?company=${company}&q=${encodeURIComponent(q)}`);
    // si buscando no sale nada en esta empresa, se busca en todas y se avisa de dónde está
    document.querySelector('#q-otra')?.remove();
    if (q && company !== 'all' && !Object.values(d).some(x => Array.isArray(x) && x.length)) {
      const d2 = await api(`/api/ventas?company=all&q=${encodeURIComponent(q)}`);
      if (Object.values(d2).some(x => Array.isArray(x) && x.length)) {
        d = d2;
        const emp = [...new Set(Object.values(d2).filter(Array.isArray).flat().map(x => x.empresa).filter(Boolean))].join(', ');
        $('#q').insertAdjacentHTML('afterend', `<span id="q-otra" style="margin-left:8px;font-size:.85em;color:#a35a00;font-weight:600">🔎 No está en la empresa elegida: lo encontrado es de ${escH(emp || 'otra empresa')}</span>`);
      }
    }
    d.carritos = d.carritos || [];
    fill('presupuestos', [...d.carritos, ...d.presupuestos]);
    d.archivados = d.archivados || [];
    fill('presupuestos', [...d.caducados, ...d.archivados], '.cards.cad');
    { const b = document.querySelector('.cards.cad');
      if (d.caducados.length) b.insertAdjacentHTML('afterbegin', `<h4 class="cad-h">⏰ Caducados (${d.caducados.length}) <small class="muted">pasada su fecha de validez · ábrelos para archivarlos o pasarlos a pedido</small></h4>`);
      if (d.archivados.length) { const i = d.caducados.length; const h = `<h4 class="cad-h">🗄️ Archivados (${d.archivados.length}) <small class="muted">ábrelos para recuperarlos</small></h4>`;
        const ref = b.querySelectorAll('.card')[i]; if (ref) ref.insertAdjacentHTML('beforebegin', h); else b.insertAdjacentHTML('beforeend', h); } }
    if ($('#ncad')) $('#ncad').textContent = d.caducados.length + d.archivados.length;
    fill('pedidos', d.pedidos);
    fill('albaranes', d.albaranes);
    if (typeof snoActualiza === 'function') snoActualiza(d);
    gpMarcas();
    const verFac = Array.isArray(d.facturas);
    document.querySelectorAll('.col[data-k="facturas"], .kpi.k-fac').forEach(x => x.hidden = !verFac);
    d.facturas = d.facturas || [];
    if (verFac) fill('facturas', d.facturas);
    const sum = (l, k = 'total') => eur(l.reduce((a, c) => a + (c[k] || 0), 0));
    document.querySelectorAll('.col[data-k="borradores"], .kpi.k-bor').forEach(x => x.hidden = !verFac);
    d.borradores = d.borradores || [];
    if (verFac) fill('borradores', d.borradores);
    const sinOrd = d.borradores.filter(b => faltaOrd(b)).length;
    $('#k-bor').textContent = d.borradores.length;
    $('#k-bor-e').textContent = `${sum(d.borradores)}${sinOrd ? ` · ${sinOrd} sin ORD` : ''}`;
    $('#bor-h').textContent = sinOrd ? `Sin validar ni enviar · ⚠ ${sinOrd} sin ORD` : 'Sin validar ni enviar';
    $('#k-pre').textContent = d.presupuestos.length; $('#k-pre-e').textContent = sum(d.presupuestos) + (d.carritos.length ? ` · 🛒 ${d.carritos.length} carritos web sin terminar` : '');
    $('#k-ped').textContent = d.pedidos.length; $('#k-ped-e').textContent = sum(d.pedidos);
    $('#k-alb').textContent = d.albaranes.length; $('#k-alb-e').textContent = sum(d.albaranes);
    $('#k-fac').textContent = sum(d.facturas, 'pendiente');
    const venc = d.facturas.filter(f => f.vencida);
    $('#k-fac-e').textContent = `${d.facturas.length} facturas · ${venc.length} vencidas`;
  } catch (e) { showErr(e.message); }
  document.body.classList.remove('loading');
}

// Aviso de forma de pago incompleta del cliente: completar la ficha, pedir los datos por email (con la orden SEPA) o dejarlo para buscar.
// q: 'company=..&pedido=..' · cb(mal) avisa si la ficha está incompleta
async function pagoAviso(box, pid, q, cb) {
  if (!box) return;
  let f;
  try { f = await api(`/api/clientes/${pid}/pago?${q}`); } catch (e) { box.innerHTML = ''; cb && cb(false); return; }
  cb && cb(!f.ok);
  if (f.ok) { box.innerHTML = ''; return; }
  const finmes = new Set(f.plazos_fin_mes);
  const pinta = () => {
    box.innerHTML = `<div class="pago-av" style="border:2px solid #d93025;background:#fdecea;border-radius:10px;padding:10px 12px;margin:8px 0">
      <b style="color:#a50e0e">⚠️ Datos de pago incompletos · ${escH(f.cliente)}</b>
      <ul style="margin:6px 0 8px 18px;padding:0">${f.problemas.map(p => `<li>${escH(p)}</li>`).join('')}</ul>
      <small class="muted">Ahora: ${f.plazo ? escH(f.plazo[1]) : 'sin plazo'} · ${escH(f.forma || 'sin forma de pago')}${f.cuentas.length ? ' · cuenta ' + escH(f.cuentas.join(', ')) : ''}${f.mandato ? ' · mandato SEPA ' + f.mandato : ''}</small>
      <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px">
        <button class="btn" data-pa="completar">✏️ Completar ahora</button>
        <button class="btn" data-pa="pedir">📧 Pedir los datos al cliente</button>
        ${f.fin_mes && f.mandato !== 'activo' ? '<button class="btn" data-pa="sepa" style="background:#1e8e3e;color:#fff">✅ El SEPA ya está firmado</button>' : ''}
        <button class="btn ghost" data-pa="luego">Dejar para buscar</button></div>
      <div class="pa-form" hidden><div style="margin-top:10px;display:grid;gap:8px;grid-template-columns:auto 1fr;align-items:center">
        <label>Forma de pago</label><select class="pa-forma"><option value="">—</option>${['Contado', 'Crédito'].map(x => `<option ${f.forma === x ? 'selected' : ''}>${x}</option>`).join('')}</select>
        <label>Plazo de pago</label><select class="pa-plazo"><option value="">—</option>${f.plazos.map(p => `<option value="${p[0]}" ${f.plazo && f.plazo[0] === p[0] ? 'selected' : ''}>${escH(p[1])}</option>`).join('')}</select>
        <label class="pa-ib-l">IBAN</label><input class="pa-iban" placeholder="ES00 0000 0000 0000 0000 0000" autocomplete="off">
        <span></span><div><button class="btn" data-pa="guardar">💾 Guardar en la ficha</button>
          <small class="muted pa-sepa"> · Si paga por recibo, el mandato SEPA tiene que estar firmado: pídeselo con «Pedir los datos al cliente» o, si ya lo tenéis, pulsa «El SEPA ya está firmado».</small></div></div></div>
      <div class="pa-sepaok" hidden style="margin-top:10px;background:#e6f4ea;border-radius:8px;padding:8px 10px">
        <b>Activar el mandato SEPA</b> <small class="muted">(lo dejamos como firmado en Odoo para pasarle los recibos)</small>
        <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:6px">
          ${f.cuentas.length ? `<span>Cuenta: <b>${escH(f.cuentas[0])}</b></span> <input class="pa-s-iban" placeholder="otro IBAN (solo si es distinto)" autocomplete="off" style="min-width:230px">`
            : '<input class="pa-s-iban" placeholder="IBAN de la orden firmada" autocomplete="off" style="min-width:260px">'}
          <label>Firmado el <input type="date" class="pa-s-fecha" value="${new Date().toISOString().slice(0, 10)}"></label>
          <button class="btn" data-pa="sepa-ok">Confirmar</button></div></div>
      <div class="pa-mail" hidden style="margin-top:10px">
        <label>Enviar a <input class="pa-para" value="${escH(f.email)}" placeholder="email del cliente" style="min-width:260px"></label>
        <button class="btn" data-pa="enviar">Enviar</button>
        <small class="muted">${f.fin_mes && f.mandato !== 'activo' ? 'Le pedimos el IBAN y va adjunta la orden SEPA para que la devuelva firmada.' : 'Le pedimos los datos que faltan.'}</small></div>
    </div>`;
    const ib = () => { const fm = finmes.has(+box.querySelector('.pa-plazo').value); box.querySelector('.pa-iban').hidden = !fm; box.querySelector('.pa-ib-l').hidden = !fm; box.querySelector('.pa-sepa').hidden = !fm; };
    box.querySelector('.pa-plazo').onchange = ib; ib();
    box.onclick = async ev => {
      const b = ev.target.closest('[data-pa]'); if (!b) return;
      const a = b.dataset.pa;
      if (a === 'completar') { box.querySelector('.pa-form').hidden = false; box.querySelector('.pa-mail').hidden = true; box.querySelector('.pa-sepaok').hidden = true; }
      if (a === 'pedir') { box.querySelector('.pa-mail').hidden = false; box.querySelector('.pa-form').hidden = true; box.querySelector('.pa-sepaok').hidden = true; }
      if (a === 'sepa') { box.querySelector('.pa-sepaok').hidden = false; box.querySelector('.pa-form').hidden = true; box.querySelector('.pa-mail').hidden = true; }
      if (a === 'sepa-ok') {
        b.disabled = true; b.textContent = '⏳';
        try {
          f = await jpost(`/api/clientes/${pid}/sepa_firmado?${q}`, { iban: box.querySelector('.pa-s-iban').value, fecha: box.querySelector('.pa-s-fecha').value });
          cb && cb(!f.ok);
          if (f.ok) box.innerHTML = '<div style="background:#e6f4ea;border-radius:8px;padding:6px 10px;margin:8px 0">✅ Mandato SEPA activado. Datos de pago completos</div>'; else pinta();
        } catch (e) { alertBox(e.message); b.disabled = false; b.textContent = 'Confirmar'; }
      }
      if (a === 'luego') { box.innerHTML = `<div style="background:#fff4e5;border:1px solid #f0b429;border-radius:8px;padding:6px 10px;margin:8px 0;font-size:13px">⚠️ Datos de pago pendientes de buscar: ${escH(f.problemas.join(' · '))}</div>`; }
      if (a === 'guardar') {
        b.disabled = true;
        try {
          f = await jpost(`/api/clientes/${pid}/pago?${q}`, { forma: box.querySelector('.pa-forma').value, plazo_id: +box.querySelector('.pa-plazo').value || 0, iban: box.querySelector('.pa-iban').value });
          cb && cb(!f.ok);
          if (f.ok) box.innerHTML = '<div style="background:#e6f4ea;border-radius:8px;padding:6px 10px;margin:8px 0">✅ Datos de pago completos</div>'; else pinta();
        } catch (e) { alertBox(e.message); b.disabled = false; }
      }
      if (a === 'enviar') {
        const para = box.querySelector('.pa-para').value.trim();
        if (!confirm(`¿Enviar a ${para} el email pidiendo los datos de pago?`)) return;
        b.disabled = true; b.textContent = 'Enviando…';
        try { const r = await jpost(`/api/clientes/${pid}/pedir_datos?${q}`, { para });
          box.querySelector('.pa-mail').innerHTML = `✅ Enviado a ${escH(r.para)}${r.sepa ? ' con la orden SEPA para firmar' : ''}. Queda anotado en la ficha del cliente.`;
        } catch (e) { alertBox(e.message); b.disabled = false; b.textContent = 'Enviar'; }
      }
    };
  };
  pinta();
}

// GestProv: ficheros y aviso al proveedor (lo usan Ventas y Nuevo pedido)
function gpExtraHtml() {
  return `<label style="display:block;margin:4px 0">📎 Ficheros para el proveedor <input type="file" class="gp-fi" multiple> <small class="muted">PDF, AI, fotos… (van adjuntos en el email)</small></label>
    <label style="display:block;margin:4px 0">Avisar al proveedor <select class="gp-via"><option value="email">📧 por email (con los ficheros)</option><option value="whatsapp">📲 por WhatsApp (los ficheros por email)</option><option value="no">no avisar ahora</option></select></label>`;
}
async function gpDespues(r, files, via) {
  let msg = '';
  if (files.length) {
    const fd = new FormData(); files.forEach(f => fd.append('ficheros', f));
    const x = await fetch(`/api/gestprov/${r.gp_id}/ficheros`, { method: 'POST', body: fd, credentials: 'same-origin' });
    const j = await x.json().catch(() => ({}));
    msg += x.ok ? ` 📎 ${files.length} fichero(s) guardados.` : ` ⚠️ Ficheros: ${j.detail || x.status}.`;
  }
  try {
    if (via === 'email' || (via === 'whatsapp' && files.length)) {
      const a = await jpost('/api/gestprov/avisar', { gp_id: r.gp_id, via: 'email' }); msg += ` 📧 Email enviado a ${a.enviado}.`;
    }
    if (via === 'whatsapp') {
      const a = await jpost('/api/gestprov/avisar', { gp_id: r.gp_id, via: 'whatsapp' });
      window.open(`https://wa.me/${a.telefono}?text=${encodeURIComponent(a.texto)}`, '_blank'); msg += ' 📲 WhatsApp abierto.';
    }
    if (via === 'no') msg += ' Avisa al proveedor con 📲 WhatsApp o 📧 email cuando quieras.';
  } catch (e) { msg += ` ⚠️ No se pudo avisar: ${e.message}`; }
  return msg;
}

// GestProv: cada línea de un presupuesto/pedido de INGRAF puede ir a un proveedor (PED-xxx en el portal de proveedores)
async function dGestProv(c, d) {
  let g; try { g = await api(`/api/gestprov/pedido/${c.id}`); } catch (e) { return; }
  const col = { pending: '#8a6d00', quoted: '#1e5fa8', accepted: '#1e8e3e', production: '#1e8e3e', delivered: '#4c1d70', invoiced: '#666', discarded: '#999', overdue: '#b00020' };
  d.lineas.forEach(l => {
    const tr = document.querySelector(`#d-lines tr[data-lid="${l.id}"]`); if (!tr) return;
    const row = document.createElement('tr'); row.className = 'd-gp';
    const ps = g.lineas[String(l.id)] || [];
    const margen = x => x.importe ? ` · venta ${eur(l.price_subtotal)} · margen ${eur(l.price_subtotal - x.importe)} (${l.price_subtotal ? Math.round((l.price_subtotal - x.importe) / l.price_subtotal * 100) : 0} %)` : '';
    row.innerHTML = `<td colspan="5" style="font-size:.9em;padding-top:0">
      ${ps.map(x => `<div>🏭 <b>${escH(x.ref)}</b> · ${escH(x.proveedor)} · <span style="color:${col[x.estado] || '#333'};font-weight:600">${escH(x.estado_txt)}</span>${x.importe ? ` · coste <b>${eur(x.importe)}</b>` : ''}${margen(x)}${x.compra ? ' · 🛒 compra creada' : ''}${x.recibido ? ' · 📦 recibida' : ''}
        <a href="#" class="lnk gp-av" data-g="${x.gp_id}" data-v="whatsapp">📲 WhatsApp</a> <a href="#" class="lnk gp-av" data-g="${x.gp_id}" data-v="email">📧 email</a></div>`).join('')}
      <a href="#" class="lnk gp-t">🏭 ${ps.length ? 'Pedir a otro proveedor' : 'Pedir precio a proveedor (GestProv)'}</a> <a href="${g.web}" target="_blank" rel="noopener" class="lnk">abrir GestProv</a>
      <div class="gp-f" hidden style="border:1px solid #d9cde8;border-radius:10px;padding:8px 10px;margin:6px 0;background:#faf7fd">
        <label>Proveedor <select class="gp-p">${g.proveedores.map(p => `<option value="${p.id}" ${String(g.sugerido[String(l.id)]) === String(p.id) ? 'selected' : ''}>${escH(p.nombre)}${p.categoria ? ' · ' + escH(p.categoria) : ''}</option>`).join('')}</select></label>
        <label style="display:block;margin:4px 0">Trabajo <input class="gp-d" style="width:100%;box-sizing:border-box" value="${escH(`${g.etiqueta || (c.cliente || '').split(/[ ,]/)[0].toUpperCase()} :${l.product_uom_qty} ${l.product_id ? l.product_id[1].replace(/^\[[^\]]+\]\s*/, '') : l.name}`)}"></label>
        <label>Fecha límite <input type="date" class="gp-fl" value="${new Date(Date.now() + 7 * 864e5).toISOString().slice(0, 10)}"></label>
        <label>Prioridad <select class="gp-pr"><option value="normal">normal</option><option value="alta">alta</option><option value="urgente">urgente</option></select></label>
        <label style="display:block;margin:4px 0">Notas para el proveedor <input class="gp-n" style="width:100%;box-sizing:border-box" placeholder="medidas, papel, acabados…"></label>
        ${gpExtraHtml()}
        <button class="ac-go gp-ok">Crear en GestProv</button></div></td>`;
    tr.after(row);
    row.querySelector('.gp-t').onclick = e => { e.preventDefault(); row.querySelector('.gp-f').hidden = !row.querySelector('.gp-f').hidden; };
    row.querySelector('.gp-ok').onclick = async ev => {
      const b = ev.target; b.disabled = true; b.textContent = 'Creando…';
      try {
        const r = await jpost('/api/gestprov/pedir', { line_id: l.id, proveedor_id: +row.querySelector('.gp-p').value, descripcion: row.querySelector('.gp-d').value,
          fecha_limite: row.querySelector('.gp-fl').value, prioridad: row.querySelector('.gp-pr').value, notas: row.querySelector('.gp-n').value });
        const msg = await gpDespues(r, [...(row.querySelector('.gp-fi').files || [])], row.querySelector('.gp-via').value);
        alertBox(`${r.ref} creado en GestProv.${msg}`); openDetail(c);
      } catch (e) { alertBox(e.message); b.disabled = false; b.textContent = 'Crear en GestProv'; }
    };
    row.querySelectorAll('.gp-av').forEach(a => a.onclick = async e => {
      e.preventDefault();
      try {
        const r = await jpost('/api/gestprov/avisar', { gp_id: +a.dataset.g, via: a.dataset.v });
        if (r.telefono) window.open(`https://wa.me/${r.telefono}?text=${encodeURIComponent(r.texto)}`, '_blank');
        else alertBox(`Petición de precio enviada a ${r.enviado}`);
      } catch (er) { alertBox(er.message); }
    });
  });
  const pie = document.createElement('tr');
  pie.innerHTML = `<td colspan="5" style="font-size:.85em" class="muted">GestProv se sincroniza cada mañana${g.ultima_sync ? ` (última: ${escH(g.ultima_sync)})` : ''} · <a href="#" class="lnk gp-sync">🔄 sincronizar ahora</a>
    ${d.estado === 'sale' ? ` · <a href="#" class="lnk gp-ya-d" style="font-weight:600">${g.ya_pedido ? '↩️ quitar «ya pedido a proveedor»' : '✅ Ya está pedido a proveedor (por otro medio o de antes)'}</a>` : ''}</td>`;
  $('#d-lines tbody').appendChild(pie);
  const yd = pie.querySelector('.gp-ya-d');
  if (yd) yd.onclick = async e => { e.preventDefault();
    try { await jpost('/api/gestprov/ya_pedido', { so_id: c.id, si: !g.ya_pedido }); alertBox(g.ya_pedido ? 'Quitada la marca' : 'Marcado como ya pedido a proveedor'); openDetail(c); gpMarcas(); } catch (er) { alertBox(er.message); } };
  pie.querySelector('.gp-sync').onclick = async e => {
    e.preventDefault(); e.target.textContent = 'Sincronizando…';
    try { const r = await jpost('/api/gestprov/sincronizar', {}); alertBox(r.cambios.length ? r.cambios.join('\n') : 'GestProv: sin cambios'); openDetail(c); }
    catch (er) { alertBox(er.message); e.target.textContent = '🔄 sincronizar ahora'; }
  };
}

// factura ya confirmada: enviarla por email eligiendo a quién y con el texto «Adjuntamos la factura solicitada.» (editable)
async function dFacturaEmail(box, c) {
  const base = `/api/facturas/${c.id}`;
  box.innerHTML = `<a class="btn" target="_blank" rel="noopener" href="${ODOO}/report/pdf/account.report_invoice/${c.id}?context=${encodeURIComponent(JSON.stringify({ allowed_company_ids: [c.cid] }))}">📄 Ver la factura en PDF</a>
    <div class="m-para" style="border:1px solid #d9cde8;border-radius:10px;padding:8px 10px;margin:10px 0;background:#faf7fd"><small class="muted">Cargando los emails del cliente…</small></div>`;
  box.insertAdjacentHTML('afterbegin', `<div class="f-ven" style="margin:0 0 10px;padding:8px 10px;border:1px solid #e4e1da;border-radius:10px;background:#fff">
    📅 <b>Vencimiento</b> <input type="date" class="f-vd" value="${escH((c.vence || '').slice(0, 10))}" min="${escH((c.fecha || '').slice(0, 10))}">
    <button class="btn f-vg">Cambiar</button> <small class="muted">por si nos hemos equivocado</small></div>`);
  box.querySelector('.f-vg').onclick = async ev => {
    const f = box.querySelector('.f-vd').value;
    if (!f || f === (c.vence || '').slice(0, 10)) { alertBox('Elige la nueva fecha de vencimiento'); return; }
    if (!confirm(`¿Cambiar el vencimiento de ${c.ref} al ${fdate(f)}?`)) return;
    const b = ev.target; b.disabled = true;
    try { const r = await jpost(`${base}/vencimiento?company=${company}`, { fecha: f }); c.vence = r.vence;
      alertBox(`${c.ref}: ahora vence el ${fdate(r.vence)}`); load(); }
    catch (e) { alertBox(e.message); }
    b.disabled = false;
  };
  const P = box.querySelector('.m-para');
  let L = [];
  let R = {};
  try { R = await api(`${base}/correos?company=${company}`); L = R.emails || []; } catch (e) { P.innerHTML = `<small class="muted">${escH(e.message)}</small>`; return; }
  const ibanTxt = R.iban ? R.iban.replace(/\s+/g, '').replace(/(.{4})/g, '$1 ').trim() : '';
  const TXT_FAC = 'Adjuntamos la factura solicitada.';
  const TXT_REC = `Revisando nuestras cuentas, no nos consta el pago de la factura ${c.ref}${R.fecha ? ` de fecha ${fdate(R.fecha)}` : ''}, por importe de ${eur(R.pendiente || c.pendiente)}${R.vence ? ` y vencimiento ${fdate(R.vence)}` : ''}.

Se la volvemos a adjuntar por si no les hubiera llegado por correo electrónico.

${ibanTxt ? `Pueden realizar el ingreso en la cuenta ${ibanTxt} (${R.empresa}), indicando el número de factura.` : 'Pueden realizar el ingreso por transferencia indicando el número de factura.'}

Si ya la han abonado, les rogamos que ignoren este mensaje y disculpen las molestias.`;
  const vencida = !!c.vencida;
  const marcado = L.findIndex(x => x.cargo === 'facturación'), def = marcado >= 0 ? marcado : Math.max(0, L.findIndex(x => !x.quien_pide));
  P.innerHTML = `<b>📧 Enviar ${escH(c.ref)} por email</b> <small class="muted">(va la factura en PDF adjunta)</small>
    <div style="margin:6px 0"><label style="margin-right:12px"><input type="radio" name="f-tipo" value="factura" ${vencida ? '' : 'checked'}> Enviar la factura</label>
      <label><input type="radio" name="f-tipo" value="reclamar" ${vencida ? 'checked' : ''}> 🔔 Reclamar el pago</label>${c.reclamada ? ` <small class="muted">· ya reclamada el ${fdate(c.reclamada)}${c.reclamaciones > 1 ? ` (${c.reclamaciones} veces)` : ''}</small>` : ''}
      ${!ibanTxt ? '<div><small style="color:#b00020">No encuentro la cuenta bancaria de esta empresa: revisa el texto antes de enviar.</small></div>' : ''}</div>
    ${L.map((x, i) => `<label style="display:block;margin:3px 0"><input type="checkbox" value="${escH(x.email)}" ${i === def || x.quien_pide ? 'checked' : ''}>
      <b>${escH(x.email)}</b> <small class="muted">· ${escH(x.nombre)}${x.cargo ? ' · ' + escH(x.cargo) : ''}</small></label>`).join('') || '<small class="muted">El cliente no tiene ningún email guardado.</small>'}
    <label style="display:block;margin:6px 0 4px">Otro email <input class="m-otro" placeholder="puedes poner varios separados por coma" style="width:100%;box-sizing:border-box"></label>
    ${htmlGuardaEmail('fg', !L.some(x => x.nombre === 'Ficha de la empresa'))}
    <label style="display:block;margin:6px 0 4px">Texto del email <small class="muted">(puedes añadir lo que te hayan pedido)</small>
      <textarea class="m-nota" rows="4" style="width:100%;box-sizing:border-box;font:inherit;padding:6px;border-radius:8px;border:1px solid #ccc"></textarea></label>
    <button class="ac-go m-ok">📨 Enviar factura</button> <small class="muted">sale desde la cuenta info de Folder</small>`;
  wireGuardaEmail(P, 'fg');
  const tipo = () => (P.querySelector('[name=f-tipo]:checked') || {}).value || 'factura';
  const ponTipo = () => { const t = tipo(), ta = P.querySelector('.m-nota');
    ta.value = t === 'reclamar' ? TXT_REC : TXT_FAC; ta.rows = t === 'reclamar' ? 9 : 4;
    P.querySelector('.m-ok').textContent = t === 'reclamar' ? '🔔 Enviar reclamación' : '📨 Enviar factura'; };
  P.querySelectorAll('[name=f-tipo]').forEach(r => r.onchange = ponTipo);
  ponTipo();
  P.querySelector('.m-ok').onclick = async ev => {
    const otros = P.querySelector('.m-otro').value.split(/[,;\s]+/).map(x => x.trim()).filter(x => x.includes('@'));
    const para = [...P.querySelectorAll('input[type=checkbox]:checked')].map(x => x.value).concat(otros);
    if (!para.length) { alertBox('Marca o escribe al menos un email'); return; }
    const t = tipo();
    if (!confirm(`¿${t === 'reclamar' ? 'Reclamar el pago de' : 'Enviar'} la factura ${c.ref} a ${para.join(', ')}?`)) return;
    const b = ev.target; b.disabled = true; b.textContent = 'Enviando…';
    try { const r = await jpost(`${base}/email?company=${company}`, { para, tipo: t, texto: P.querySelector('.m-nota').value });
      const g = await guardaEmail(P, 'fg', c.id, otros, base);
      alertBox(`${t === 'reclamar' ? 'Reclamación' : 'Factura'} enviada a ${r.para}${g ? '\n' + g : ''}`); b.textContent = '✅ Enviada · enviar otra vez'; b.disabled = false; load(); }
    catch (e) { alertBox(e.message); b.disabled = false; b.textContent = t === 'reclamar' ? '🔔 Enviar reclamación' : '📨 Enviar factura'; }
  };
}

async function openDetail(c) {
  $('#d-title').textContent = `${c.ref} · ${c.cliente}`;
  $('#d-sub').textContent = `${c.empresa} · ${fdate(c.fecha)} · ${eur(c.total)}`;
  $('#d-odoo').href = `${ODOO}/odoo/${c.model}/${c.id}`;
  const tb = $('#d-lines tbody'); tb.innerHTML = '<tr><td colspan="5">Cargando…</td></tr>';
  $('#d-hist').innerHTML = ''; $('#d-acc').innerHTML = '';
  $('#drawer').hidden = false;
  if (c.model !== 'sale.order') {
    tb.innerHTML = c.borrador
      ? (faltaOrd(c)
        ? '<tr><td colspan="5">Factura en borrador <b>sin la ORD</b> (Grupo Gimeno · pdf-facturas). Ábrela en Odoo, pon la ORD en «Referencia del cliente», pulsa <b>Confirmar</b> y luego <b>Enviar</b>.</td></tr>'
        : '<tr><td colspan="5">Factura en borrador. Ábrela en Odoo, pulsa <b>Confirmar</b> y luego <b>Enviar</b>.</td></tr>')
      : '<tr><td colspan="5"><div id="f-mail"></div></td></tr>';
    if (!c.borrador) dFacturaEmail($('#f-mail'), c);
    // las líneas de la factura, encima, para no tener que abrir Odoo
    api(`/api/facturas/${c.id}/lineas?company=${company}`).then(d => {
      const filas = d.lineas.map(l => l.tipo === 'product'
        ? `<tr><td>${escH(l.articulo)}${l.texto && !l.texto.includes(l.articulo.replace(/^\[[^\]]*\]\s*/, '')) ? `<br><small class="muted">${escH(l.texto)}</small>` : ''}</td><td>${+l.cantidad}</td><td></td>
            <td>${eur(l.precio)}${l.dto ? `<small class="muted"> -${+l.dto}%</small>` : ''}</td><td>${eur(l.subtotal)}</td></tr>`
        : `<tr><td colspan="5" style="background:#f3f1f4"><${l.tipo === 'line_section' ? 'b' : 'i'}>${escH(l.texto)}</${l.tipo === 'line_section' ? 'b' : 'i'}></td></tr>`).join('');
      if (filas && $('#d-title').textContent.startsWith(c.ref)) tb.insertAdjacentHTML('afterbegin', filas);
    }).catch(() => {});
    return;
  }
  try {
    const d = await api(`/api/ventas/${c.id}?company=${company}`);
    dAcciones(c, d);
    { const mb = mgBajos(d); if (mb.length && ['presupuesto', 'pedido', 'caducado'].includes(c.estado))
      $('#d-acc').insertAdjacentHTML('afterbegin', `<div class="err" style="margin:6px 0">⚠️ <b>${mb.length} línea${mb.length > 1 ? 's' : ''} con margen por debajo del 30 %</b>: ${mb.map(l => escH((l.product_id || [0, l.name])[1].replace(/^\[[^\]]+\]\s*/, '')) + ' (' + l.margen + ' %)').join(' · ')}.<br><small>Revisa el precio en las líneas («↑ poner precio mínimo») antes de pasarlo a pedido o a albarán: después ya no se le puede cambiar al cliente.</small></div>`); }
    window.__pagoMal = false;
    if (['presupuesto', 'pedido', 'caducado'].includes(c.estado) && c.pid) {
      $('#d-acc').insertAdjacentHTML('afterbegin', '<div id="d-pago"></div>');
      pagoAviso($('#d-pago'), c.pid, `company=${company}&pedido=${c.id}`, mal => window.__pagoMal = mal);
    }
    tb.innerHTML = '';
    const edita = ['draft', 'sent', 'sale'].includes(d.estado);
    d.lineas.forEach(l => {
      const tr = document.createElement('tr');
      const fija = l.is_downpayment || l.product_type === 'service' && (l.price_unit || 0) < 0;
      if (edita && !fija) {
        const bloq = (l.qty_delivered || 0) > 0 || (l.qty_invoiced || 0) > 0;
        tr.innerHTML = `<td></td><td><input class="d-ed" type="number" step="any" min="${l.qty_delivered || 0}" value="${l.product_uom_qty}" data-k="cantidad" style="width:62px"></td><td>${l.qty_delivered}</td>
          <td><input class="d-ed" type="number" step="0.0001" min="0" value="${l.price_unit}" data-k="precio" style="width:74px" ${(l.qty_invoiced || 0) > 0 ? 'disabled' : ''}><span style="white-space:nowrap"> −<input class="d-ed" type="number" step="0.01" min="0" max="100" value="${l.discount || 0}" data-k="dto" title="Descuento %" style="width:46px" ${(l.qty_invoiced || 0) > 0 ? 'disabled' : ''}>%</span></td>
          <td>${eur(l.price_subtotal)} ${(l.qty_invoiced || 0) > 0 ? '' : `<a href="#" class="d-del-l" title="Quitar del pedido" style="font-size:15px;color:#b00020;text-decoration:none;margin-left:4px">🗑</a>`}
            ${d.estado === 'draft' || d.estado === 'sent' ? `<label class="d-desc-l" title="El cliente no aprueba esta línea: al aceptar se quita del pedido y queda archivada con su precio" style="display:block;font-size:12px;color:#8a1c1c;white-space:nowrap;cursor:pointer"><input type="checkbox" class="d-desc" value="${l.id}"> descartar</label>` : ''}</td>`;
        tr.querySelectorAll('.d-ed').forEach(i => i.onchange = () => i.dataset.k === 'dto' ? dLinea(c, { accion: 'precio', line_id: l.id, discount: i.value })
          : dLinea(c, { accion: i.dataset.k, line_id: l.id, qty: i.value, price: i.value }));
        const x = tr.querySelector('.d-del-l'); if (x) x.onclick = e => { e.preventDefault(); if (confirm(`¿Quitar «${l.product_id ? l.product_id[1] : l.name}» del pedido?${(l.qty_delivered || 0) > 0 ? `\n\nYa está servida (${l.qty_delivered}): se deshace su entrega en el albarán y no se facturará.` : ''}`)) dLinea(c, { accion: 'quitar', line_id: l.id }); };
      } else tr.innerHTML = `<td></td><td>${l.product_uom_qty}</td><td>${l.qty_delivered}</td><td>${eur(l.price_unit)}</td><td>${eur(l.price_subtotal)}</td>`;
      tr.firstChild.textContent = l.product_id ? l.product_id[1] : l.name;
      // texto propio de la línea (lo que se escribe en la descripción además del artículo, p. ej. de quién es el sello)
      if (l.product_id && l.name) {
        const art = l.product_id[1], sinRef = art.replace(/^\[[^\]]+\]\s*/, '');
        let extra = l.name.trim();
        for (const q of [art, sinRef]) if (extra.startsWith(q)) { extra = extra.slice(q.length).trim(); break; }
        if (extra) tr.firstChild.insertAdjacentHTML('beforeend', `<div style="color:#5a4a7a;font-style:italic;white-space:pre-wrap;font-size:.92em">${escH(extra)}</div>`);
      }
      tr.dataset.lid = l.id;
      tb.appendChild(tr);
      // notas debajo del artículo (salen en el PDF del presupuesto, como en Odoo)
      (l.notas || []).forEach(n => {
        const tn = document.createElement('tr'); tn.className = 'd-nota';
        tn.innerHTML = `<td colspan="5" style="padding:2px 8px 6px 18px;color:#5a4a7a;font-style:italic;white-space:pre-wrap">📝 <span></span>
          ${edita ? ' <a href="#" class="lnk d-nt-e" style="font-style:normal">cambiar</a> · <a href="#" class="lnk d-nt-q" style="font-style:normal;color:#b00020">quitar</a>' : ''}</td>`;
        tn.querySelector('span').textContent = n.texto;
        if (edita) {
          tn.querySelector('.d-nt-e').onclick = e => { e.preventDefault(); const t = prompt('Nota debajo del artículo:', n.texto); if (t !== null) dLinea(c, { accion: 'nota_editar', nota_id: n.id, texto: t }); };
          tn.querySelector('.d-nt-q').onclick = e => { e.preventDefault(); if (confirm('¿Quitar esta nota?')) dLinea(c, { accion: 'nota_quitar', nota_id: n.id }); };
        }
        tb.appendChild(tn);
      });
      if (edita && !fija) {
        const ta = document.createElement('tr'); ta.className = 'd-nota-add';
        ta.innerHTML = `<td colspan="5" style="padding:0 8px 4px 18px"><a href="#" class="lnk" style="font-size:12px">📝 Añadir nota debajo</a></td>`;
        ta.querySelector('a').onclick = e => { e.preventDefault();
          ta.firstChild.innerHTML = `<textarea rows="2" style="width:100%;box-sizing:border-box;font:inherit" placeholder="Texto que saldrá debajo de este artículo en el presupuesto (medidas, colores, acabado…)"></textarea>
            <button class="ac-go" style="margin-top:4px">Guardar nota</button> <a href="#" class="lnk">cancelar</a>`;
          const tx = ta.querySelector('textarea'); tx.focus();
          ta.querySelector('button').onclick = () => { if (tx.value.trim()) dLinea(c, { accion: 'nota', line_id: l.id, texto: tx.value }); };
          ta.querySelector('a').onclick = ev => { ev.preventDefault(); openDetail(c); };
        };
        tb.appendChild(ta);
      }
      if (l.stock || (l.pendiente && l.pendiente.length)) {
        const t2 = document.createElement('tr'); t2.className = 'd-stk';
        t2.innerHTML = `<td colspan="5">${l.margen != null ? `<span class="${l.margen < 30 && !l.cat_folder ? 'no' : 'si'}" title="Precio neto frente al coste del artículo (${eur(l.coste)}). Mínimo 30 % salvo catálogo Folder">${l.margen < 30 && !l.cat_folder ? '⚠️ ' : ''}margen <b>${l.margen} %</b>${l.cat_folder ? ' · catálogo Folder' : ''}${l.margen < 30 && !l.cat_folder && edita && !(l.qty_invoiced > 0) ? ` · mínimo ${eur(l.coste * 1.3 / (1 - (l.discount || 0) / 100))} <a href="#" class="lnk d-mg-up">↑ poner precio mínimo</a>` : ''}</span>` : ''}${(l.stock || []).map(s => `<span class="${s.hay > 0 ? 'si' : 'no'}">${escH(s.donde)} <b>${+s.hay}</b></span>`).join('')}
          ${(l.pendiente || []).map(p => p.no_vino
            ? `<span class="pd" style="background:#fde8e8;color:#9b1c1c" title="No vino con la compra ${escH(p.no_vino)}: el proveedor lo debe. Si tarda, cámbialo de proveedor o avisa al cliente">⏳ ${+p.cantidad} ud no vinieron con ${escH(p.no_vino)} (${escH(p.proveedor.split(' ').slice(0, 2).join(' '))}) · <b>retraso</b>${p.pol && d.estado === 'sale' ? ` <a href="#" class="lnk d-cp" data-pol="${p.pol}" data-q="${+p.cantidad}" data-pv="${escH(p.proveedor)}" data-po="${escH(p.po)}">🔁 cambiar de proveedor</a>` : ''}</span>`
            : p.borrador
            ? `<span class="pd pd-b" title="Está en el pedido en borrador del proveedor: falta lanzarlo desde Compras">🛒 ${+p.cantidad} pedido a ${escH(p.proveedor.split(' ').slice(0, 2).join(' '))} (${escH(p.po)}, sin lanzar)${p.pol && d.estado === 'sale' ? ` <a href="#" class="lnk d-cp" data-pol="${p.pol}" data-q="${+p.cantidad}" data-pv="${escH(p.proveedor)}" data-po="${escH(p.po)}">🔁 cambiar de proveedor</a>` : ''}</span>`
            : `<span class="pd" title="Ya está pedido a proveedor y aún no ha llegado">🚚 Pedido a proveedor: ${+p.cantidad} ud a ${escH(p.proveedor.split(' ').slice(0, 2).join(' '))} · compra ${escH(p.po)}${p.fecha ? ` · llega prev. ${fdate(p.fecha)}${p.fecha.slice(0, 10) < new Date().toISOString().slice(0, 10) ? ' <b style="color:#b00020">⚠️ retrasado</b>' : ''}` : ''}${p.pol && d.estado === 'sale' ? ` <a href="#" class="lnk d-cp" data-pol="${p.pol}" data-q="${+p.cantidad}" data-pv="${escH(p.proveedor)}" data-po="${escH(p.po)}">🔁 cambiar de proveedor</a>` : ''}</span>`).join('')}
          ${d.estado === 'sale' && l.product_id ? '<a href="#" class="lnk d-pv-t">🛒 Pedir a proveedor</a><div class="d-pv" hidden></div>' : ''}</td>`;
        tb.appendChild(t2);
        const mu = t2.querySelector('.d-mg-up');
        if (mu) mu.onclick = e => { e.preventDefault(); const pm = Math.ceil(l.coste * 1.3 / (1 - (l.discount || 0) / 100) * 100) / 100;
          if (confirm(`¿Poner ${eur(pm)} a «${l.product_id ? l.product_id[1] : l.name}»? (ahora ${eur(l.price_unit)}, coste ${eur(l.coste)})`)) dLinea(c, { accion: 'precio', line_id: l.id, price: pm, qty: pm }); };
        const tg = t2.querySelector('.d-pv-t');
        if (tg) tg.onclick = e => { e.preventDefault(); const bx = t2.querySelector('.d-pv'); bx.hidden = !bx.hidden; if (!bx.hidden && !bx.dataset.ok) dPedirProv(bx, c, l); };
        t2.querySelectorAll('.d-cp').forEach(a => a.onclick = e => { e.preventDefault(); dCambiarProv(t2, a, c, l); });
      }
    });
    if (c.cid === 5 && ['draft', 'sent', 'sale'].includes(d.estado)) dGestProv(c, d);   // INGRAF: trabajos a proveedores por GestProv
    if (c.cid === 5 && c.pid) dImprenta(c, d, edita);   // INGRAF: artículos personalizados del cliente (IMPTMI01…)
    // ORD / nº de pedido del cliente y comentario del presupuesto: se ven y se pueden cambiar
    {
      const tr = document.createElement('tr'); tr.className = 'd-datos';
      tr.innerHTML = `<td colspan="5" style="padding-top:10px">
        <label style="display:block;font-weight:600">📄 ORD / nº de pedido del cliente
          <input class="d-ord" value="${escH(d.ord || '')}" placeholder="Ej. ORD12345" style="width:100%;box-sizing:border-box;font-weight:normal" ${edita ? '' : 'readonly'}></label>
        <label style="display:block;font-weight:600;margin-top:6px">💬 Comentario del presupuesto <small class="muted" style="font-weight:normal">(sale al final del PDF)</small>
          <textarea class="d-com" rows="3" style="width:100%;box-sizing:border-box;font:inherit;font-weight:normal" ${edita ? '' : 'readonly'} placeholder="Plazo de entrega, forma de pago, condiciones, observaciones…">${escH(d.comentario || '')}</textarea></label>
        ${edita ? '<button class="ac-go d-dat-ok" style="margin-top:4px">Guardar ORD y comentario</button> <span class="muted d-dat-msg"></span>' : ''}</td>`;
      tb.appendChild(tr);
      const okb = tr.querySelector('.d-dat-ok');
      if (okb) okb.onclick = async () => {
        okb.disabled = true;
        try { await jpost(`/api/ventas/${c.id}/datos?company=${company}`, { ord: tr.querySelector('.d-ord').value, comentario: tr.querySelector('.d-com').value });
          tr.querySelector('.d-dat-msg').textContent = '✅ Guardado'; load(); }
        catch (e) { alertBox(e.message); }
        okb.disabled = false;
      };
    }
    if (edita) {
      const tr = document.createElement('tr'); tr.className = 'd-add';
      tr.innerHTML = `<td colspan="5"><input class="d-aq" placeholder="＋ Añadir artículo: nombre, referencia o código de barras" autocomplete="off" style="width:100%"><div class="d-as"></div></td>`;
      tb.appendChild(tr);
      let ta; const inp = tr.querySelector('.d-aq'), box = tr.querySelector('.d-as');
      inp.oninput = () => { clearTimeout(ta); ta = setTimeout(async () => {
        const q = inp.value.trim(); if (q.length < 2) return box.innerHTML = '';
        try { const r = (await api(`/api/articulos?q=${encodeURIComponent(q)}`)).articulos || [];
          box.innerHTML = r.slice(0, 12).map(p => `<div class="d-ao"><span><b>${escH(p.nombre)}</b> <small class="muted">${escH(p.ref)} · ${p.stock.map(s => `${escH(s.donde)} ${+s.hay}`).join(' · ')}</small></span>
            <span><input type="number" min="1" step="any" value="1" style="width:56px"> <b>${eur(p.pvp)}</b> <button class="ac-go" data-p="${p.id}">Añadir</button></span></div>`).join('') || '<small class="muted">Nada</small>';
          box.querySelectorAll('[data-p]').forEach(bt => bt.onclick = () => dLinea(c, { accion: 'anadir', product_id: +bt.dataset.p, qty: bt.parentElement.querySelector('input').value }));
        } catch (e) { box.innerHTML = `<small class="err">${escH(e.message)}</small>`; } }, 300); };
    }
    d.historial.forEach(h => {
      const li = document.createElement('li');
      li.innerHTML = '<span class="muted"></span> <b></b> <span></span>';
      li.children[0].textContent = h.fecha.replace('T', ' ');
      li.children[1].textContent = h.quien;
      li.children[2].textContent = h.texto;
      $('#d-hist').appendChild(li);
    });
  } catch (e) { tb.innerHTML = `<tr><td colspan="5">${e.message}</td></tr>`; }
}

// imprenta: cada cliente tiene sus artículos con ref IMPT + su código + nº (IMPTMI01, IMPTMI02…)
async function dImprenta(c, d, edita) {
  let R;
  try { R = await api(`/api/imprenta/cliente/${c.pid}`); } catch (e) { return; }
  const tb = $('#d-lines tbody');
  const esDe = ref => R.codigo && new RegExp(`^IMPT${R.codigo}\\d{2,3}$`).test(ref || '');
  // en cada línea: su ref de cliente o el botón para codificarla
  d.lineas.forEach(l => {
    if (!l.product_id) return;
    const tr = tb.querySelector(`tr[data-lid="${l.id}"]`); if (!tr) return;
    const m = (l.product_id[1] || '').match(/^\[([^\]]+)\]/), ref = m ? m[1] : '';
    if (esDe(ref)) { tr.firstChild.insertAdjacentHTML('beforeend', ` <span class="pill" style="background:#ede7f6;color:#4a2991">🏷️ ${escH(R.cliente.split(' ')[0])}</span>`); return; }
    const a = document.createElement('a'); a.href = '#'; a.className = 'lnk'; a.style.cssText = 'display:block;font-size:12px';
    a.textContent = `🏷️ Crear ficha para este cliente${R.codigo ? ` (IMPT${R.codigo}…)` : ''}`;
    a.title = 'Es un trabajo hecho para este cliente: tendrá su propia ficha con ref IMPT + su código + nº, guardará el coste del proveedor y saldrá en «Artículos de este cliente». Si el artículo es genérico no se toca: se crea una ficha nueva.';
    a.onclick = async e => { e.preventDefault();
      let cod = R.codigo;
      if (!cod) { cod = prompt(`Código para ${R.cliente} (2 a 4 letras, por ejemplo sus iniciales o su marca).\nSus artículos serán IMPT${R.sugerido}01, IMPT${R.sugerido}02…\n(Si es de un grupo que ya tiene código, pon ese mismo: p. ej. GF para el Grupo FACSA)`, R.sugerido); if (!cod) return; }
      const pn = l.product_id[1].replace(/^\[[^\]]+\]\s*/, '');
      let desc = (l.name || '').replace(/^\[[^\]]+\]\s*/, ''); if (desc.startsWith(pn)) desc = desc.slice(pn.length);
      desc = desc.split('\n').map(s => s.trim()).filter(Boolean).join(' · ') || pn;
      const nombre = prompt('Nombre de la ficha del artículo (así saldrá en sus próximos presupuestos):', desc); if (nombre === null) return;
      const env = async unir => {
        const r = await jpost('/api/imprenta/codificar', { product_id: l.product_id[0], line_id: l.id, partner_id: c.pid, codigo: cod, nombre, unir });
        if (r.pregunta) { if (confirm(r.pregunta)) return env(true); return; }
        alertBox(r.ya ? `Ya era ${r.ref}` : r.nueva ? `Ficha nueva ${r.ref} · «${nombre}»${r.aviso || ' · puesta en esta línea'}` : `«${pn}» ahora es ${r.ref}`); openDetail(c);
      };
      try { await env(false); } catch (er) { alertBox(er.message); } };
    tr.firstChild.appendChild(a);
  });
  // lista de los artículos de este cliente para añadirlos con un clic
  if (!R.articulos.length && !R.codigo) return;
  const tr = document.createElement('tr'); tr.className = 'd-impt';
  tr.innerHTML = `<td colspan="5" style="padding-top:8px"><b>🏷️ Artículos de ${escH(R.cliente)}</b> <small class="muted">(código ${escH(R.codigo)})</small>
    ${R.articulos.map(a => `<div class="d-ao" style="display:flex;justify-content:space-between;gap:8px;align-items:center;padding:3px 0;border-bottom:1px dashed #eee">
      <span><b>${escH(a.ref)}</b> ${escH(a.nombre)} <small class="muted">${a.coste ? 'coste ' + eur(a.coste) : ''}</small></span>
      ${edita ? `<span><input type="number" min="1" step="any" value="1" style="width:60px"> <button class="ac-go" data-p="${a.id}">Añadir</button></span>` : ''}</div>`).join('') || '<div class="muted">Aún no tiene artículos codificados.</div>'}</td>`;
  const add = tb.querySelector('.d-add');
  add ? tb.insertBefore(tr, add) : tb.appendChild(tr);
  tr.querySelectorAll('[data-p]').forEach(bt => bt.onclick = () => dLinea(c, { accion: 'anadir', product_id: +bt.dataset.p, qty: bt.parentElement.querySelector('input').value }));
}

// cambios en las líneas del pedido (como en Odoo) y se vuelve a pintar con lo que queda en Odoo
async function dLinea(c, b) {
  try { const r = await jpost(`/api/ventas/${c.id}/lineas?company=${company}`, b); if (r.mensaje) alertBox(r.mensaje); }
  catch (e) { alertBox(e.message); }
  openDetail(c); load();
}

// el PDF del albarán se abre en la empresa del pedido (si no, Odoo da «403 registros ultrasecretos» con otra empresa activa)
const albPdf = (id, cid) => `${ODOO}/report/pdf/stock.report_delivery_document_copy_2/${id}` + (cid ? `?context=${encodeURIComponent(JSON.stringify({ allowed_company_ids: [cid] }))}` : '');

// proveedor que no está en Odoo: se da de alta desde el mismo buscador
function provAltaHtml(q, r) {
  const ya = (r || []).some(p => (p.nombre || '').trim().toLowerCase() === q.trim().toLowerCase());
  return ya ? '' : `<div style="margin-top:4px"><small class="muted">${(r || []).length ? '' : 'No está dado de alta. '}</small><button type="button" class="btn p-alta">➕ Dar de alta «${escH(q.toUpperCase())}» como proveedor</button></div>`;
}
function provAltaEnganche(box, q, elegir) {
  const b = box.querySelector('.p-alta'); if (!b) return;
  b.onclick = async e => {
    e.preventDefault();
    if (!confirm(`¿Dar de alta «${q.toUpperCase()}» como proveedor nuevo en Odoo?`)) return;
    b.disabled = true;
    try { const p = await jpost('/api/ac/proveedor_alta', { nombre: q }); elegir(p); }
    catch (x) { alertBox(x.message); b.disabled = false; }
  };
}

// lo pedido a un proveedor que no llega: se quita de esa compra y se pide a otro (Compras deja de esperarlo del primero)
function dCambiarProv(t2, a, c, l) {
  let bx = t2.querySelector('.d-cpb');
  if (bx) { bx.remove(); return; }
  bx = document.createElement('div'); bx.className = 'd-cpb';
  bx.style.cssText = 'border:1px solid #d9cde8;border-radius:10px;padding:8px 10px;margin:6px 0;background:#faf7fd';
  bx.innerHTML = `<b>🔁 Pedir a otro proveedor</b> <small class="muted">Se quita de ${escH(a.dataset.po)} (${escH(a.dataset.pv)}) y se pide al nuevo. Lo que ya haya llegado se queda.</small>
    <div style="margin:6px 0"><input class="d-cpq" placeholder="Buscar proveedor (p. ej. AMAZON)…" autocomplete="off" style="width:100%;box-sizing:border-box"><div class="d-cps"></div></div>
    <div class="d-cpf" hidden>Nuevo proveedor: <b class="d-cpn"></b><br>
      <label>Cantidad <input type="number" class="d-cpc" min="1" step="any" value="${escH(a.dataset.q)}" style="width:70px"></label>
      <label>Precio de compra <input type="number" class="d-cpp" min="0" step="0.01" placeholder="€" style="width:80px"></label>
      <button class="ac-go d-cpok">Pasar a este proveedor</button></div>`;
  a.closest('td').appendChild(bx);
  let pid = 0, T;
  const elegir = p => { pid = p.id; bx.querySelector('.d-cpn').textContent = p.nombre; bx.querySelector('.d-cpf').hidden = false; bx.querySelector('.d-cps').innerHTML = ''; bx.querySelector('.d-cpp').focus(); };
  bx.querySelector('.d-cpq').oninput = ev => { clearTimeout(T); T = setTimeout(async () => {
    const q = ev.target.value.trim(), sg = bx.querySelector('.d-cps'); if (q.length < 2) return sg.innerHTML = '';
    try { const r = await api(`/api/tablero/proveedores?q=${encodeURIComponent(q)}`);
      sg.innerHTML = r.map(p => `<a href="#" data-id="${p.id}" style="display:block">${escH(p.nombre)}</a>`).join('') + provAltaHtml(q, r);
      sg.querySelectorAll('a[data-id]').forEach(x => x.onclick = e => { e.preventDefault(); elegir({ id: +x.dataset.id, nombre: x.textContent }); });
      provAltaEnganche(sg, q, elegir);
    } catch (x) { sg.innerHTML = `<small class="err">${escH(x.message)}</small>`; } }, 300); };
  bx.querySelector('.d-cpok').onclick = async ev => {
    const qty = parseFloat(bx.querySelector('.d-cpc').value), nom = bx.querySelector('.d-cpn').textContent;
    if (!pid || !(qty > 0)) return alertBox('Elige el proveedor y la cantidad');
    if (!confirm(`¿Quitar ${qty} ud de ${a.dataset.po} (${a.dataset.pv}) y pedírselas a ${nom}?`)) return;
    const b = ev.target; b.disabled = true; b.textContent = 'Cambiando…';
    try {
      const r = await jpost(`/api/ac/cambiar_proveedor?company=${c.cid || company}`, { pol_id: +a.dataset.pol, partner_id: pid, qty, price: bx.querySelector('.d-cpp').value, line_id: l.id });
      alertBox(`✅ ${r.movido} ud quitadas de ${r.po_viejo} y ${r.is_new ? 'pedidas en la compra nueva ' : 'añadidas a la compra '}${r.po_nuevo} de ${nom}. Si ya lo has comprado (p. ej. en la web), lánzala/confírmala en Compras.`);
      openDetail(c);
    } catch (x) { alertBox(x.message); b.disabled = false; b.textContent = 'Pasar a este proveedor'; }
  };
  bx.querySelector('.d-cpq').focus();
}

// desplegable dentro de cada línea del pedido: proveedores de la ficha con su precio y pedirlo (se añade al borrador de ese proveedor)
async function dPedirProv(bx, c, l) {
  bx.innerHTML = '<small class="muted">Cargando proveedores…</small>';
  try {
    const d = await api(`/api/ac/proveedor/${l.product_id[0]}?company=${c.cid || company}`), pv = d.proveedores || [], e = d.estado || {};
    const falta = Math.max(1, (l.product_uom_qty || 0) - (l.qty_delivered || 0));
    bx.dataset.ok = 1;
    const otro = `<details class="d-np" ${pv.length ? '' : 'open'}><summary>＋ Añadir otro proveedor</summary>
        <input class="d-npq" placeholder="Buscar proveedor…" autocomplete="off"><div class="d-nps"></div>
        <div class="d-npf" hidden><b class="d-npn"></b> · precio de compra <input class="d-npp" type="number" min="0" step="0.01" placeholder="€" style="width:80px">
          <button class="ac-go d-npok">Añadir a la ficha</button></div></details>`;
    bx.innerHTML = pv.length ? `${e.total_on_order ? `<small class="muted">Ya pedido a proveedor: ${+e.total_on_order}</small>` : ''}
      <div class="d-pvl">${pv.map((p, i) => `<label><input type="radio" name="pv${l.id}" value="${p.partner_id}" ${i ? '' : 'checked'}> ${escH(p.partner_name)} <b>${eur(p.price)}</b></label>`).join('')}</div>
      <label>Cantidad <input type="number" min="1" step="any" value="${falta}" class="d-pvq"></label> <button class="ac-go d-pvgo">Pedir</button>${otro}`
      : `<small class="muted">Este artículo no tiene proveedores en su ficha.</small>${otro}`;
    // nuevo proveedor: se pone en la ficha del artículo con su precio y vuelve a salir la lista para pedírselo
    let npId = 0, npT;
    bx.querySelector('.d-npq').oninput = ev => { clearTimeout(npT); npT = setTimeout(async () => {
      const q = ev.target.value.trim(), sg = bx.querySelector('.d-nps'); if (q.length < 2) return sg.innerHTML = '';
      try { const r = await api(`/api/tablero/proveedores?q=${encodeURIComponent(q)}`);
        sg.innerHTML = r.map(p => `<a href="#" data-id="${p.id}">${escH(p.nombre)}</a>`).join('') + provAltaHtml(q, r);
        sg.querySelectorAll('a[data-id]').forEach(a => a.onclick = x => { x.preventDefault(); npId = +a.dataset.id; bx.querySelector('.d-npn').textContent = a.textContent;
          bx.querySelector('.d-npf').hidden = false; sg.innerHTML = ''; bx.querySelector('.d-npp').focus(); });
        provAltaEnganche(sg, q, p => { npId = p.id; bx.querySelector('.d-npn').textContent = p.nombre; bx.querySelector('.d-npf').hidden = false; sg.innerHTML = ''; bx.querySelector('.d-npp').focus(); });
      } catch (x) { sg.innerHTML = `<small class="err">${escH(x.message)}</small>`; } }, 300); };
    bx.querySelector('.d-npok').onclick = async () => {
      if (!npId) return;
      try { await jpost(`/api/ac/proveedor_ficha?company=${c.cid || company}`, { product_id: l.product_id[0], partner_id: npId, price: bx.querySelector('.d-npp').value });
        delete bx.dataset.ok; dPedirProv(bx, c, l); } catch (x) { alertBox(x.message); } };
    if (!pv.length) return;
    bx.querySelector('.d-pvgo').onclick = async ev => {
      const b = ev.target, pid = bx.querySelector('input[type=radio]:checked').value, qty = parseFloat(bx.querySelector('.d-pvq').value);
      if (!(qty > 0)) return alertBox('Cantidad no válida');
      b.disabled = true; b.textContent = 'Pidiendo…';
      try { const r = await jpost(`/api/ac/pedir?company=${c.cid || company}`, { product_id: l.product_id[0], partner_id: +pid, qty, line_id: l.id });
        bx.innerHTML = `<small>✅ ${r.is_new ? 'Pedido de compra ' + escH(r.po_name) + ' creado' : 'Añadido al borrador ' + escH(r.po_name)} (${qty} ud.). Sale en Compras.</small>`;
      } catch (x) { alertBox(x.message); b.disabled = false; b.textContent = 'Pedir'; }
    };
  } catch (x) { bx.innerHTML = `<small class="err">${escH(x.message)}</small>`; }
}

function dAcciones(c, d) {
  const A = $('#d-acc'); let h = '';
  if (c.estado === 'carrito') {
    h += `<div class="d-ok"><div class="marcas"><span class="mk mk-rec">🛒 Carrito de la web sin terminar: el cliente no ha confirmado el pedido</span>${c.avisado ? `<span class="mk mk-env">📧 Ayuda ofrecida el ${fdate(c.avisado)}</span>` : ''}</div>
      ${c.anonimo ? '<p class="muted">Es un visitante sin identificar: no sabemos quién es y no se le puede escribir.</p>'
        : `<button class="ac-go" id="d-car" ${c.email ? '' : 'disabled'}>✉️ Preguntar si necesita ayuda para terminarlo</button>
          <small class="muted">${c.email ? `Se envía a ${escH(c.email)} desde info@foldercastellon.es con lo que tiene en el carrito y el WhatsApp para ayudarle.` : 'El cliente no tiene email en su ficha.'}</small>`}</div>`;
    h += `<div class="d-del"><button class="btn" data-ac="ocultar" data-q="${escH(`¿Quitar el carrito ${c.ref} del panel? En Odoo no se toca nada.`)}">🙈 Archivar del panel</button></div>`;
    A.innerHTML = h;
    const b = $('#d-car'); if (b) b.onclick = async () => {
      if (!confirm(`¿Enviar a ${c.email} un email preguntando si necesita ayuda para terminar su pedido de la web?`)) return;
      b.disabled = true; b.textContent = 'Enviando…';
      try { await jpost(`/api/ventas/${c.id}/email?company=${company}`, { tipo: 'carrito' }); b.textContent = '✅ Enviado'; alertBox(`Email enviado a ${c.email}`); load(); }
      catch (e) { alertBox(e.message); b.disabled = false; b.textContent = '✉️ Preguntar si necesita ayuda para terminarlo'; }
    };
    A.querySelectorAll('[data-ac]').forEach(x => x.onclick = async () => {
      if (!confirm(x.dataset.q)) return;
      try { const r = await jpost(`/api/ventas/${c.id}/accion?company=${company}`, { accion: x.dataset.ac }); alertBox(r.mensaje); $('#drawer').hidden = true; load(); } catch (e) { alertBox(e.message); }
    });
    return;
  }
  if (d.estado === 'draft' || d.estado === 'sent') {
    h += `<div class="d-ok">${c.enviado || c.reclamado ? `<div class="marcas">${c.enviado ? `<span class="mk mk-env">📧 Presupuesto enviado${/\d/.test(c.enviado) ? ' el ' + fdate(c.enviado) : ''}</span>` : '<span class="mk">Sin enviar</span>'}${c.reclamado ? `<span class="mk mk-rec">🔔 Reclamado el ${fdate(c.reclamado)}</span>` : ''}</div>` : '<div class="marcas"><span class="mk">Sin enviar ni reclamar</span></div>'}<button class="ac-go" id="d-conf">✔ Aceptar: pasar a pedido</button>
      <label><input type="checkbox" id="d-avi"> Avisar al cliente por email de que estamos preparando su material</label>
      <div id="d-avi-para" hidden></div>
      <small class="d-ver">👁 Ver cómo quedan: <a target="_blank" href="/ventas/${c.id}/vista?tipo=preparacion&company=${company}">pedido en preparación</a> ·
        <a target="_blank" href="/ventas/${c.id}/vista?tipo=presupuesto&company=${company}">envío del presupuesto</a> ·
        <a target="_blank" href="/ventas/${c.id}/vista?tipo=sin_confirmar&company=${company}">sin confirmar</a></small>
      <div class="d-mails"><button class="btn" data-m="presupuesto" ${d.email ? '' : 'disabled'}>📧 Enviar el presupuesto por email</button>
      <button class="btn" data-m="sin_confirmar" ${d.email ? '' : 'disabled'}>🔔 Avisar: no hemos recibido confirmación (¿archivamos o cambios?)</button></div></div>`;
  }
  const esPedido = c.estado === 'pedido';   // en pedidos no se imprime nada (aún no hay nada entregado)
  if (c.estado !== 'carrito' && !esPedido) {   // imprimir el presupuesto sin entrar en Odoo
    h += `<div class="d-alb"><a class="btn" target="_blank" rel="noopener" href="${ODOO}/report/pdf/sale.report_saleorder/${c.id}${c.cid ? `?context=${encodeURIComponent(JSON.stringify({ allowed_company_ids: [c.cid] }))}` : ''}">🖨 Imprimir ${c.estado === 'presupuesto' || c.estado === 'caducado' ? 'presupuesto' : 'pedido'} ${escH(c.ref)}</a></div>`;
  }
  if (d.albaranes && d.albaranes.length) {
    const est = { draft: 'borrador', waiting: 'esperando', confirmed: 'esperando material', assigned: 'listo para servir', done: 'servido' };
    h += esPedido
      ? `<div class="d-alb"><small class="muted">${d.albaranes.map(a => `Albarán ${escH(a.nombre)} · ${est[a.estado] || a.estado}`).join(' · ')}</small></div>`
      : `<div class="d-alb">${d.albaranes.map(a => `<a class="btn" target="_blank" rel="noopener" href="${albPdf(a.id, c.cid)}">🖨 Albarán ${escH(a.nombre)}</a>
      <small class="muted">${est[a.estado] || a.estado}</small>
      ${a.estado === 'done' && a.fecha ? `<span class="alb-fec"><button class="btn" data-albfec="${a.id}" title="Cambiar la fecha del albarán (si aún no está facturado)">📅 ${fdate(a.fecha)}</button></span>` : ''}`).join(' ')}</div>`;
  }
  if (c.estado === 'pedido' && (d.albaranes || []).some(a => !['done', 'cancel'].includes(a.estado))) {
    h += `<div class="d-alb"><label>📅 Fecha del albarán al servir <input type="date" id="s-fec" value="${new Date().toISOString().slice(0, 10)}" max="${new Date().toISOString().slice(0, 10)}"></label>
      <small class="muted">· si se sirve hoy algo del día anterior (o de fin de mes), pon esa fecha</small></div>`;
  }
  if (c.model === 'sale.order') {   // escribir al cliente sobre su pedido, con el albarán con membrete o el pedido
    const albs = (d.albaranes || []).filter(a => a.estado !== 'cancel');
    h += `<div class="d-msg" style="border:1px solid var(--line,#e4e1da);border-radius:10px;padding:10px 12px;margin:10px 0">
      ${(d.pide_ord || c.pide_ord) && !(d.ord || d.su_ref || c.su_ref || '').match(/^(?!S\d{4,}$)\S+/i) ? `<button class="ac-go" id="m-ord" style="margin-right:6px">📄 Pedir la ORD al cliente</button>` : ''}<button class="btn" id="m-abre">✉️ Escribir al cliente</button>
      <div id="m-form" hidden style="margin-top:8px">
        <div style="margin:4px 0"><b>Para</b><div id="m-lista"><small class="muted">Cargando los emails del cliente…</small></div>
        <label style="display:block;margin:4px 0">Otro email <input style="width:100%;box-sizing:border-box" id="m-para" placeholder="persona que compra (puedes poner varios separados por coma)"></label>
        <div id="m-gu"></div></div>
        <label style="display:block;margin:4px 0">Asunto <input style="width:100%;box-sizing:border-box" id="m-asu" value="${escH(`Su pedido ${c.ref} · Folder Castellón`)}"></label>
        <div class="marcas" style="margin:6px 0">${[
          ['📄 Falta la ORD', 'Para poder facturar su pedido nos falta el número de pedido (ORD). ¿Nos lo puede facilitar respondiendo a este correo?'],
          ['📍 ¿Dónde se envía?', '¿A qué dirección y a la atención de quién le enviamos el material?'],
          ['✅ Preparado', 'Su pedido ya está preparado. Le adjuntamos el albarán.'],
          ['⏳ Falta material', 'Le preparamos el pedido, pero nos falta algún artículo que esperamos recibir en breve. ¿Prefiere que le enviemos ya lo que tenemos y el resto cuando llegue?']
        ].map(([t, x]) => `<button type="button" class="mk" style="cursor:pointer;border:0" data-txt="${escH(x)}">${t}</button>`).join('')}</div>
        <label style="display:block;margin:4px 0">Mensaje <textarea id="m-txt" rows="6" style="width:100%;box-sizing:border-box;font:inherit;padding:8px;border-radius:8px;border:1px solid #ccc">Buenos días:\n\n</textarea></label>
        <label style="display:block;margin:4px 0">Adjuntar <select style="width:100%" id="m-adj">${albs.map((a, i) => `<option value="albaran:${a.id}" ${i === albs.length - 1 ? 'selected' : ''}>📎 Albarán ${escH(a.nombre)} con membrete</option>`).join('')}
          <option value="pedido" ${albs.length ? '' : 'selected'}>📎 ${c.estado === 'presupuesto' || c.estado === 'caducado' ? 'Presupuesto' : 'Pedido'} ${escH(c.ref)} en PDF</option><option value="">Sin adjunto</option></select></label>
        <div class="d-mails"><button class="ac-go" id="m-env">📨 Enviar desde info@foldercastellon.es</button></div>
        <small class="muted">La respuesta del cliente llega a info@. El mensaje queda anotado en el pedido.</small>
      </div></div>`;
  }
  if (d.facturar) {
    const hoy = new Date().toISOString().slice(0, 10);
    const E = d.empresas || [], ed = d.empresa_def || d.empresa;
    const dias = id => ((E.find(e => e.id === id) || {}).diarios || d.diarios || []).map(j => `<option value="${j.id}">${escH(j.nombre)}</option>`).join('');
    h += `<div class="d-fac"><b>🧾 Facturar lo servido</b>
      ${/^\s*transferencia\s*$/i.test(d.pago || '') ? `<div class="mk mk-rec" style="display:block;background:#ffe08a;color:#5a3d00;font-weight:700;margin:6px 0">💶 Cliente de TRANSFERENCIA (${escH(d.pago)}): facturar y enviar ya para que pague</div>` : d.pago ? `<small class="muted">Forma de pago: ${escH(d.pago)}</small>` : ''}
      ${(d.por_servir || []).length ? `<div class="err" style="margin:6px 0">⚠️ <b>Queda por servir</b>: ${d.por_servir.map(x => `${escH(x.articulo)} (${x.cant})`).join(' · ')}.<br>Si facturas ahora, lo que falta irá en otra factura. Si ya se ha entregado, dalo por servido y se factura todo junto; si ya no se va a servir, «Dar por terminado».
        <div style="margin-top:6px"><button class="ac-go" data-ac="servir" data-reabrir="1" data-q="${escH(`¿Dar por servido lo que falta de ${c.ref} (${d.por_servir.map(x => `${x.articulo} ${x.cant}`).join(', ')})? Se valida el albarán y queda todo para facturar junto.`)}">📦 Ya está entregado: darlo por servido</button></div></div>` : ''}
      ${E.length > 1 ? `<label>Factura la empresa <select id="f-emp">${E.map(e => `<option value="${e.id}" ${e.id === ed ? 'selected' : ''}>${escH(e.nombre)}${e.id === d.empresa ? ' (la del pedido)' : ''}</option>`).join('')}</select></label>` : ''}
      <label>Serie <select id="f-dia">${dias(ed)}</select></label>
      <label>Fecha factura <input type="date" id="f-fec" value="${hoy}"></label>
      ${d.pide_ord ? `<label>ORD / nº pedido del cliente (Gimeno) <input id="f-ref" value="${escH(/^S\d{4,}$/i.test(d.su_ref || '') ? '' : (d.su_ref || ''))}" placeholder="obligatorio para subirla a su plataforma"></label>`
        : `<label>Ref. cliente (opcional) <input id="f-ref" value="${escH(d.su_ref || '')}"></label>`}
      <label><input type="checkbox" id="f-env" ${d.email_factura ? 'checked' : 'disabled'}> Enviar la factura por email ${d.email_factura ? `<small class="muted">(${escH(d.email_factura)})</small>` : '<small class="muted">(el cliente no tiene email)</small>'}</label>
      <div class="d-mails"><button class="ac-go" id="f-go">🧾 Facturar${d.email_factura ? ' y enviar' : ''}</button><button class="btn" id="f-bor">Dejar en borrador</button></div></div>`;
  }
  if (c.model === 'sale.order') {
    const bs = [];
    if (c.estado === 'archivado' || c.archivo) bs.push(['recuperar', '↩ Recuperar: volver a presupuestos', `¿Recuperar ${c.ref} y volver a ponerlo en presupuestos?`]);
    else if (d.estado === 'draft' || d.estado === 'sent') bs.push(['cancelar', '🗄️ Archivar presupuesto', `¿Archivar el presupuesto ${c.ref}? Se cancela en Odoo y queda en «Caducados y archivados» por si hay que recuperarlo.`]);
    else if (c.estado === 'pedido' && c.entrega !== 'partial') bs.push(['cancelar', '🗑 Cancelar pedido', `¿Cancelar el pedido ${c.ref}? No se ha servido nada.`]);
    if (c.estado === 'pedido' && (d.albaranes || []).some(a => !['done', 'cancel'].includes(a.estado)))
      bs.unshift(['servir', '🚚 Validar pedido y pasar a albarán', `¿Dar por servido TODO lo pendiente de ${c.ref}? Se valida el albarán en Odoo con las cantidades del pedido (descuenta stock) y pasa a Albaranes para facturar.`]);
    if (c.estado === 'pedido' && c.entrega === 'partial') bs.push(['cerrar_resto', '✂️ Dar por terminado (cancelar lo que falta)', `¿Cancelar lo que falta por servir de ${c.ref}? Lo ya servido pasará a pendiente de facturar.`]);
    if (c.estado !== 'archivado' && !c.archivo) bs.push(['ocultar', '🙈 Quitar solo del panel', `¿Quitar ${c.ref} del panel? En Odoo no se toca nada.`]);
    h += `<div class="d-del">${bs.map(x => `<button class="btn" data-ac="${x[0]}" data-q="${escH(x[2])}">${x[1]}</button>`).join('')}</div>`;
  }
  A.innerHTML = h;
  const mab = $('#m-abre'); if (mab) {
    mab.onclick = async () => {
      $('#m-form').hidden = !$('#m-form').hidden; if ($('#m-form').hidden) return; $('#m-txt').focus();
      if ($('#m-lista').dataset.ok) return;
      let L = []; try { L = await api(`/api/ventas/${c.id}/correos?company=${company}`); } catch (e) { }
      $('#m-lista').dataset.ok = 1;
      $('#m-lista').innerHTML = L.map((x, i) => `<label style="display:block;margin:3px 0"><input type="checkbox" class="m-em" value="${escH(x.email)}" ${x.quien_pide || (i === 0 && !L.some(y => y.quien_pide)) ? 'checked' : ''}>
        <b>${escH(x.email)}</b> <small class="muted">· ${escH(x.nombre)}${x.cargo ? ' · ' + escH(x.cargo) : ''}</small></label>`).join('') || '<small class="muted">El cliente no tiene ningún email guardado: escríbelo abajo.</small>';
      $('#m-gu').innerHTML = htmlGuardaEmail('wg', !L.some(x => x.nombre === 'Ficha de la empresa'));
      wireGuardaEmail($('#m-gu'), 'wg');
    };
    const mord = $('#m-ord');
    if (mord) mord.onclick = async () => {
      if ($('#m-form').hidden) await mab.onclick();
      const pre = c.estado === 'presupuesto' || c.estado === 'caducado';
      $('#m-asu').value = `Nº de pedido (ORD) para ${pre ? 'el presupuesto' : 'su pedido'} ${c.ref} · Folder Castellón`;
      $('#m-txt').value = `Buenos días:\n\nLe adjuntamos ${pre ? 'el presupuesto' : 'el pedido'} ${c.ref}. Para poder facturarlo a través de su plataforma necesitamos el número de pedido (ORD).\n¿Nos lo puede facilitar respondiendo a este correo?\n\nMuchas gracias.\n`;
      const adj = $('#m-adj'); if (adj) adj.value = [...adj.options].some(o => o.value === 'pedido') ? 'pedido' : adj.value;
      $('#m-txt').scrollIntoView({ block: 'center' });
    };
    A.querySelectorAll('[data-txt]').forEach(b => b.onclick = () => { const t = $('#m-txt'); t.value = t.value.replace(/\s*$/, '') + (t.value.trim().endsWith(':') ? '\n\n' : '\n\n') + b.dataset.txt + '\n'; t.focus(); });
    $('#m-env').onclick = async () => {
      const otros = $('#m-para').value.split(/[,;\s]+/).map(x => x.trim()).filter(x => x.includes('@'));
      const para = [...document.querySelectorAll('#m-lista .m-em:checked')].map(x => x.value).concat(otros).join(', '), adj = $('#m-adj').value, txt = $('#m-txt').value.trim();
      if (!para) { alertBox('Marca o escribe el email del cliente'); return; }
      if (txt.replace(/^Buenos días:?/i, '').trim().length < 3) { alertBox('Escribe el mensaje'); return; }
      if (!confirm(`¿Enviar el mensaje a ${para}${adj ? ' con ' + $('#m-adj').selectedOptions[0].textContent.replace('📎 ', '') : ''}?`)) return;
      const b = $('#m-env'); b.disabled = true; b.textContent = 'Enviando…';
      try {
        await jpost(`/api/ventas/${c.id}/mensaje?company=${company}`, { para, asunto: $('#m-asu').value, texto: txt,
          adjunto: adj.startsWith('albaran') ? 'albaran' : adj, albaran_id: adj.startsWith('albaran') ? +adj.split(':')[1] : 0 });
        const g = await guardaEmail($('#m-gu'), 'wg', c.id, otros);
        alertBox(`Mensaje enviado a ${para}${g ? '\n' + g : ''}`);
        // se puede volver a escribir (otro recordatorio u otra persona): el botón vuelve a quedar listo
        $('#m-form').hidden = true; $('#m-para').value = ''; $('#m-txt').value = 'Buenos días:\n\n';
        mab.textContent = `✉️ Escribir al cliente (último enviado a ${para.split(',')[0]}${para.includes(',') ? '…' : ''})`;
        b.disabled = false; b.textContent = '📨 Enviar desde info@foldercastellon.es';
      } catch (e) { alertBox(e.message); b.disabled = false; b.textContent = '📨 Enviar desde info@foldercastellon.es'; }
    };
  }
  A.querySelectorAll('[data-albfec]').forEach(bt => bt.onclick = () => {
    const sp = bt.parentElement, id = bt.dataset.albfec, hoy = new Date().toISOString().slice(0, 10);
    sp.innerHTML = `<input type="date" max="${hoy}" value="${hoy}"> <button class="btn">Cambiar fecha</button>`;
    sp.querySelector('button').onclick = async () => {
      const f = sp.querySelector('input').value; if (!f) return;
      if (!confirm(`¿Poner el albarán con fecha ${fdate(f)}?`)) return;
      try { const r = await jpost(`/api/albaranes/${id}/fecha?company=${company}`, { fecha: f }); alertBox(r.mensaje); $('#drawer').hidden = true; load(); }
      catch (e) { alertBox(e.message); }
    };
  });
  A.querySelectorAll('[data-ac]').forEach(x => x.onclick = async () => {
    const sf = $('#s-fec'), fs = x.dataset.ac === 'servir' && sf ? sf.value : '';
    const bajos = x.dataset.ac === 'servir' ? mgBajos(d) : [];
    if (bajos.length && !confirm(`⚠️ Margen por debajo del 30 %:\n\n${mgTexto(bajos)}\n\nAl pasarlo a albarán ya no se le puede cambiar el precio al cliente.\n¿Seguir igualmente? (Cancelar para corregir el precio antes)`)) return;
    if (!confirm(x.dataset.q + (fs && fs !== new Date().toISOString().slice(0, 10) ? `\n\nEl albarán saldrá con fecha ${fdate(fs)}.` : ''))) return;
    x.disabled = true;
    try { const r = await jpost(`/api/ventas/${c.id}/accion?company=${company}`, { accion: x.dataset.ac, fecha: fs });
      if (x.dataset.reabrir) { alertBox(r.mensaje.replace('Pasa a Albaranes (pendiente de facturar).', 'Ya puedes facturarlo todo junto.')); load(); openDetail(c); return; }
      alertBox(r.mensaje); $('#drawer').hidden = true; load();
      if (r.albaranes) r.albaranes.forEach(a => window.open(albPdf(a.id, r.cid), '_blank')); }
    catch (e) { alertBox(e.message); x.disabled = false; }
  });
  // antes de enviar: elegir a quién (todos los emails de la empresa y sus contactos, o uno escrito a mano)
  A.querySelectorAll('[data-m]').forEach(m => { m.disabled = false; m.onclick = async () => {
    const tipo = m.dataset.m, que = tipo === 'presupuesto' ? `el presupuesto ${c.ref} en PDF` : tipo === 'preparacion' ? `el aviso de que ${c.ref} se está preparando` : `el aviso de que no hemos recibido confirmación de ${c.ref}`;
    let box = m.parentElement.querySelector('.m-para');
    if (box) { box.remove(); return; }
    box = document.createElement('div'); box.className = 'm-para';
    box.style.cssText = 'border:1px solid #d9cde8;border-radius:10px;padding:8px 10px;margin:8px 0;background:#faf7fd';
    box.innerHTML = '<small class="muted">Cargando los emails del cliente…</small>';
    m.after(box);
    let L = []; try { L = await api(`/api/ventas/${c.id}/correos?company=${company}`); } catch (e) { }
    box.innerHTML = `<b>¿A quién se lo enviamos?</b> <small class="muted">(${escH(que)})</small>
      ${L.map((x, i) => `<label style="display:block;margin:3px 0"><input type="checkbox" value="${escH(x.email)}" ${x.quien_pide || (!L.some(y => y.quien_pide) && i === 0 && !L.some(y => y.del_pedido && y !== x)) ? 'checked' : ''}>
        <b>${escH(x.email)}</b> <small class="muted">· ${escH(x.nombre)}${x.cargo ? ' · ' + escH(x.cargo) : ''}${x.del_pedido ? ' · contacto del presupuesto' : ''}</small></label>`).join('') || '<small class="muted">El cliente no tiene ningún email guardado.</small>'}
      <label style="display:block;margin:6px 0 4px">Otro email <input class="m-otro" placeholder="persona que compra (puedes poner varios separados por coma)" style="width:100%;box-sizing:border-box"></label>
      ${htmlGuardaEmail('mg', !L.some(x => x.nombre === 'Ficha de la empresa'))}
      <label style="display:block;margin:6px 0 4px">Comentario o pregunta <small class="muted">(opcional: sale destacado encima del texto de siempre)</small>
        <textarea class="m-nota" rows="3" style="width:100%;box-sizing:border-box;font:inherit;padding:6px;border-radius:8px;border:1px solid #ccc" placeholder="Ej.: El plazo de entrega es de 5 días. ¿Lo necesitan con su logo?"></textarea></label>
      <button class="ac-go m-ok">📨 Enviar</button> <small class="muted">sale desde info@foldercastellon.es</small>`;
    wireGuardaEmail(box, 'mg');
    box.querySelector('.m-ok').onclick = async ev => {
      const otros = box.querySelector('.m-otro').value.split(/[,;\s]+/).map(x => x.trim()).filter(x => x.includes('@'));
      const para = [...box.querySelectorAll('input[type=checkbox]:checked')].map(x => x.value).concat(otros);
      if (!para.length) { alertBox('Marca o escribe al menos un email'); return; }
      if (!confirm(`¿Enviar ${que} a ${para.join(', ')}?`)) return;
      const b = ev.target; b.disabled = true; b.textContent = 'Enviando…';
      try { const r = await jpost(`/api/ventas/${c.id}/email?company=${company}`, { tipo, para, nota: box.querySelector('.m-nota').value });
        const g = await guardaEmail(box, 'mg', c.id, otros); alertBox(`Email enviado a ${r.email}${g ? '\n' + g : ''}`); box.remove(); m.textContent = '✅ Enviado'; load(); }
      catch (e) { alertBox(e.message); b.disabled = false; b.textContent = '📨 Enviar'; }
    };
  }; });
  const fe = $('#f-emp'); if (fe) fe.onchange = () => { const e = (d.empresas || []).find(x => x.id === +fe.value); $('#f-dia').innerHTML = (e ? e.diarios : []).map(j => `<option value="${j.id}">${escH(j.nombre)}</option>`).join(''); };
  const fac = async borrador => {
    const ref = ($('#f-ref').value || '').trim(), env = $('#f-env').checked && !borrador;
    const dia = $('#f-dia'), emp = fe ? +fe.value : d.empresa, serie = (fe ? fe.selectedOptions[0].text.replace(' (la del pedido)', '') + ' · ' : '') + (dia.options[dia.selectedIndex]?.text || '');
    if ((d.por_servir || []).length && !confirm(`⚠️ A ${c.ref} todavía le queda por servir:\n${d.por_servir.map(x => `· ${x.articulo} (${x.cant})`).join('\n')}\n\nSi facturas ahora, lo que falta irá en otra factura. ¿Facturar igualmente?`)) return;
    if (!borrador && d.pide_ord && !ref) { if (!confirm('Es del Grupo Gimeno y no tiene ORD: sin ella no la aceptan en su plataforma. ¿Dejarla en borrador hasta tener la ORD?')) return; return fac(true); }
    if (!confirm(borrador ? `¿Crear la factura de ${c.ref} en borrador (${serie})?` : `¿Facturar ${c.ref} en ${serie} con fecha ${fdate($('#f-fec').value)}${env ? ` y enviarla a ${d.email_factura}` : ''}?`)) return;
    const bt = $('#f-go'); bt.disabled = true; bt.textContent = 'Facturando…';
    try {
      const r = await jpost(`/api/ventas/${c.id}/accion?company=${company}`, { accion: 'facturar', diario: dia.value, empresa: emp, fecha: $('#f-fec').value, ref, enviar: env, borrador });
      alertBox(r.mensaje); $('#drawer').hidden = true; load();
      if (r.facturas) r.facturas.forEach(f => window.open(`${ODOO}/report/pdf/account.report_invoice/${f.id}?context=${encodeURIComponent(JSON.stringify({ allowed_company_ids: [r.cid] }))}`, '_blank'));
    } catch (e) { alertBox(e.message); bt.disabled = false; bt.textContent = '🧾 Facturar'; }
  };
  if ($('#f-go')) { $('#f-go').onclick = () => fac(false); $('#f-bor').onclick = () => fac(true); }
  const avb = $('#d-avi'); if (avb) {   // aviso de «pedido en preparación»: elegir a qué emails (los del cliente u otro) y comentario
    const pintaAvi = async () => {
      const bx = $('#d-avi-para'); bx.hidden = !avb.checked; if (!avb.checked || bx.dataset.ok) return;
      bx.style.cssText = 'border:1px solid #d9cde8;border-radius:10px;padding:8px 10px;margin:6px 0;background:#faf7fd';
      bx.innerHTML = '<small class="muted">Cargando los emails del cliente…</small>';
      let L = []; try { L = await api(`/api/ventas/${c.id}/correos?company=${company}`); } catch (e) { }
      bx.dataset.ok = 1;
      bx.innerHTML = `${L.map((x, i) => `<label style="display:block;margin:3px 0"><input type="checkbox" class="av-em" value="${escH(x.email)}" ${x.quien_pide || (i === 0 && !L.some(y => y.quien_pide)) ? 'checked' : ''}>
          <b>${escH(x.email)}</b> <small class="muted">· ${escH(x.nombre)}${x.cargo ? ' · ' + escH(x.cargo) : ''}</small></label>`).join('') || '<small class="muted">El cliente no tiene ningún email guardado: escríbelo abajo.</small>'}
        <label style="display:block;margin:6px 0 4px">Otro email <input id="av-otro" placeholder="persona que compra (varios separados por coma)" style="width:100%;box-sizing:border-box"></label>
        ${htmlGuardaEmail('ag', !L.some(x => x.nombre === 'Ficha de la empresa'))}
        <label style="display:block;margin:6px 0 4px">Comentario <small class="muted">(opcional, sale encima del texto)</small>
          <textarea id="av-nota" rows="2" style="width:100%;box-sizing:border-box;font:inherit;padding:6px;border-radius:8px;border:1px solid #ccc"></textarea></label>`;
      wireGuardaEmail(bx, 'ag');
    };
    avb.onchange = pintaAvi;
    if (d.email) { avb.checked = true; pintaAvi(); }
  }
  const b = $('#d-conf'); if (b) b.onclick = async () => {
    const mb = mgBajos(d);
    if (mb.length && !confirm(`⚠️ Margen por debajo del 30 %:\n\n${mgTexto(mb)}\n\nUna vez servido ya no se puede cambiar el precio al cliente.\n¿Pasar a pedido igualmente? (Cancelar para corregir el precio antes)`)) return;
    const avi = $('#d-avi').checked;
    const aviPara = avi ? [...document.querySelectorAll('#d-avi-para .av-em:checked')].map(x => x.value)
      .concat((($('#av-otro') || {}).value || '').split(/[,;\s]+/).map(x => x.trim()).filter(x => x.includes('@'))) : [];
    if (avi && !aviPara.length) { alertBox('Marca o escribe a qué email mandamos el aviso (o desmarca «Avisar al cliente»)'); return; }
    const desc = [...document.querySelectorAll('#d-lines .d-desc:checked')].map(x => +x.value);
    const todas = document.querySelectorAll('#d-lines .d-desc').length;
    if (desc.length && desc.length === todas) { alertBox('Has marcado todas las líneas para descartar. Si el cliente no aprueba nada, archiva el presupuesto.'); return; }
    if (window.__pagoMal && !confirm('⚠️ Este cliente no tiene la forma de pago completa (mira el aviso de arriba).\n\n¿Pasarlo a pedido igualmente y dejar los datos para buscar?')) return;
    if (!confirm(`¿Pasar ${c.ref} a pedido${desc.length ? `, quitando ${desc.length} línea${desc.length > 1 ? 's' : ''} descartada${desc.length > 1 ? 's' : ''} (quedan archivadas con su precio)` : ''}${avi ? ` y avisar por email a ${aviPara.join(', ')}` : ''}?`)) return;
    b.disabled = true; b.textContent = 'Confirmando…';
    try { const r = await jpost(`/api/ventas/${c.id}/confirmar?company=${company}`, { avisar: avi, descartar: desc, para: aviPara, nota: (($('#av-nota') || {}).value || '') });
      const g = avi ? await guardaEmail($('#d-avi-para'), 'ag', c.id, ((($('#av-otro') || {}).value || '').split(/[,;\s]+/).map(x => x.trim()).filter(x => x.includes('@')))) : '';
      alertBox(`${r.pedido} ya es pedido${r.archivo ? ` · líneas descartadas archivadas en ${r.archivo}` : ''}${r.avisado ? ' · cliente avisado por email' : ''}${r.aviso ? ' · ⚠️ ' + r.aviso : ''}${g ? '\n' + g : ''}`);
      $('#drawer').hidden = true; load();
    } catch (e) { alertBox(e.message); b.disabled = false; b.textContent = '✔ Aceptar: pasar a pedido'; }
  };
}

$('#upd').onclick = async () => {
  const b = $('#upd'); b.disabled = true; b.textContent = 'Actualizando…';
  await fetch('/api/actualizar', { method: 'POST', credentials: 'same-origin' }).catch(() => {});
  const wait = async () => { try { const r = await fetch('/api/salud'); if (r.ok) return location.reload(); } catch (e) {} setTimeout(wait, 2000); };
  setTimeout(wait, 5000);
};
/* ---------- vista Web ---------- */
function simple(html, href) {
  const d = document.createElement('a'); d.className = 'card wcard'; d.href = href; d.target = '_blank'; d.rel = 'noopener';
  d.innerHTML = html; return d;
}
const escH = t => String(t ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
function fillW(k, list, mk) {
  const box = document.querySelector(`.col[data-k="${k}"] .cards`); box.innerHTML = '';
  if (!list.length) box.innerHTML = '<p class="empty">Nada por aquí</p>';
  list.forEach(x => box.appendChild(mk(x)));
  document.querySelector(`.col[data-k="${k}"] .n`).textContent = list.length;
}
async function loadWeb(badgeOnly) {
  try {
    const d = await api('/api/web');
    const nuevos = d.solicitudes.filter(s => !s.asignado).length;
    const nb = $('#nb-web'); nb.textContent = nuevos; nb.hidden = !nuevos;
    if (badgeOnly) return;
    $('#kw-ped').textContent = d.pedidos.length; $('#kw-ped-e').textContent = eur(d.pedidos.reduce((a, c) => a + c.total, 0));
    $('#kw-car').textContent = d.carritos.length; $('#kw-car-e').textContent = eur(d.carritos.reduce((a, c) => a + c.total, 0)) + ' · ' + d.carritos.filter(c => c.conocido).length + ' de clientes conocidos';
    $('#kw-sol').textContent = d.solicitudes.length; $('#kw-sol-e').textContent = nuevos + ' sin atender · ' + d.spam + ' de spam descartadas';
    fillW('w-sol', d.solicitudes, s => simple(`<div class="c1"><span class="ref">${escH(s.nombre || 'Sin nombre')}</span>${!s.asignado ? '<span class="tag-new">SIN ATENDER</span>' : ''}</div>
      <div class="cli">${escH(s.servicio)}</div><div class="msg">${escH(s.mensaje)}</div>
      <div class="c3"><span>${escH([s.email, s.telefono].filter(Boolean).join(' · '))}</span><span>${fdate(s.fecha)}</span></div>
      ${!s.asignado ? `<div style="margin-top:6px"><button class="btn" data-gest="${s.id}">✓ Ya está gestionada</button></div>` : `<div class="muted" style="margin-top:4px;font-size:12px">✓ Atendida · ${escH(s.asignado)}</div>`}`, `${ODOO}/odoo/crm.lead/${s.id}`));
    document.querySelectorAll('[data-gest]').forEach(b => b.onclick = async e => {
      e.preventDefault(); e.stopPropagation(); b.disabled = true; b.textContent = '⏳';
      try { await jpost(`/api/web/solicitud/${b.dataset.gest}/gestionada`, {}); loadWeb(); }
      catch (er) { alertBox(er.message); b.disabled = false; b.textContent = '✓ Ya está gestionada'; }
    });
    fillW('w-ped', d.pedidos, o => simple(`<div class="c1"><span class="ref">${escH(o.ref)}</span><span class="tag-web">WEB</span><b>${eur(o.total)}</b></div>
      <div class="cli">${escH(o.cliente)}</div><div class="c3"><span>${o.estado === 'sale' ? 'Confirmado' : 'Pendiente de confirmar'}</span><span>${fdate(o.fecha)}</span></div>`, `${ODOO}/odoo/sale.order/${o.id}`));
    fillW('w-car', d.carritos, o => simple(`<div class="c1"><span class="ref">${escH(o.cliente)}</span><b>${eur(o.total)}</b></div>
      <div class="msg">${o.lineas.map(escH).join('<br>')}</div><div class="c3"><span>${escH(o.ref)}</span><span>${fdate(o.fecha)}</span></div>`, `${ODOO}/odoo/sale.order/${o.id}`));
    if (ADMIN && !(window.YO && YO.viendo_como)) webClientes();
  } catch (e) { showErr(e.message); }
}
/* altas pedidas desde alta.foldercastellon.com */
async function webAltas() {
  let box = $('#wa-altas');
  if (!box) { box = document.createElement('section'); box.id = 'wa-altas'; box.className = 'card'; box.style.margin = '12px 0'; $('#wc-sec').before(box); }
  let L; try { L = await api('/api/web/altas'); } catch (e) { box.innerHTML = ''; return; }
  const pend = L.filter(a => a.estado === 'pendiente');
  const nb = { creada: '✅ cuenta creada', aprobada: '✅ acceso dado', rechazada: '✖️ rechazada', pendiente: '⏳ pendiente' };
  box.innerHTML = `<h3 style="margin:0 0 6px">🙋 Altas en la web ${pend.length ? `<span class="tag-new">${pend.length} POR APROBAR</span>` : ''}</h3>
    <p class="muted" style="margin:0 0 8px">Formulario público: alta.foldercastellon.com · últimos 7 días y pendientes</p>
    ${L.length ? L.map(a => `<div style="border-top:1px solid #0001;padding:8px 0">
      <b>${escH(a.empresa || a.cliente || '')}</b> · CIF ${escH(a.cif)} · ${escH(a.persona)} · ${escH(a.email)}${a.telefono ? ' · ' + escH(a.telefono) : ''}
      <br><small>${new Date(a.cuando * 1000).toLocaleString('es-ES')} · ${a.tipo === 'existente' ? 'Ya es cliente: <b>' + escH(a.cliente || '') + '</b>' : 'Cliente nuevo'} · ${nb[a.estado] || a.estado}${a.nota ? ' · ' + escH(a.nota) : ''}</small>
      ${a.estado === 'pendiente' ? `<div style="margin-top:6px">${a.partner_id ? '' : `<input class="al-q" data-id="${a.id}" placeholder="¿De qué cliente es? Busca…" style="width:220px"> <span class="al-r" data-id="${a.id}"></span>`}
        <button class="ac-go al-ok" data-id="${a.id}" data-p="${a.partner_id || ''}">✔ Dar acceso</button> <button class="al-no" data-id="${a.id}">Rechazar</button></div>` : ''}</div>`).join('')
      : '<p class="muted">Ninguna todavía</p>'}`;
  box.querySelectorAll('.al-q').forEach(inp => { let t; inp.oninput = () => { clearTimeout(t); t = setTimeout(async () => {
    const r = await api('/api/web/clientes?q=' + encodeURIComponent(inp.value.trim())); const sp = box.querySelector(`.al-r[data-id="${inp.dataset.id}"]`);
    sp.innerHTML = r.slice(0, 6).map(x => `<button class="al-pick" data-p="${x.id}">${escH(x.nombre)}</button>`).join(' ');
    sp.querySelectorAll('.al-pick').forEach(b => b.onclick = () => { box.querySelector(`.al-ok[data-id="${inp.dataset.id}"]`).dataset.p = b.dataset.p; sp.innerHTML = '→ ' + escH(b.textContent); });
  }, 300); }; });
  box.querySelectorAll('.al-ok').forEach(b => b.onclick = async () => {
    if (!b.dataset.p) return alertBox('Elige primero de qué cliente es');
    b.disabled = true; b.textContent = '⏳';
    try { const r = await jpost('/api/web/altas/' + b.dataset.id, { accion: 'aprobar', partner_id: +b.dataset.p }); alertBox('Acceso dado. Le llega el email para poner su contraseña. ' + (r.nota || '')); webAltas(); }
    catch (e) { alertBox(e.message); b.disabled = false; b.textContent = '✔ Dar acceso'; } });
  box.querySelectorAll('.al-no').forEach(b => b.onclick = async () => {
    if (!confirm('¿Rechazar esta solicitud de acceso?')) return;
    await jpost('/api/web/altas/' + b.dataset.id, { accion: 'rechazar' }); webAltas(); });
}
/* lo que pasa en la Zona VIP: entradas, pedidos y quién ve el vídeo del correo */
async function webVipActividad() {
  let box = $('#wa-vip');
  if (!box) { box = document.createElement('section'); box.id = 'wa-vip'; box.className = 'card'; box.style.margin = '12px 0'; $('#wc-sec').before(box); }
  let L; try { L = await api('/api/vip/actividad?dias=14'); } catch (e) { box.innerHTML = ''; return; }
  const n = t => L.filter(a => a.tipo === t).length;
  const hoy = new Date().toDateString();
  const nHoy = t => L.filter(a => a.tipo === t && new Date(a.cuando * 1000).toDateString() === hoy).length;
  const ic = { entrada: '🔑', pedido: '🛒', video: '▶️' };
  const tx = a => a.tipo === 'video' ? `Alguien ha visto el vídeo de la Zona VIP (${escH(a.detalle)})`
    : a.tipo === 'pedido' ? `<b>${escH(a.empresa)}</b> · ${escH(a.persona)} ha hecho un pedido: <b>${escH(a.detalle)}</b>`
    : `<b>${escH(a.empresa)}</b> · ${escH(a.persona)} ha entrado${a.detalle ? ' (' + escH(a.detalle) + ')' : ''}`;
  const lst = L.filter(a => a.tipo !== 'video').slice(0, 40);
  box.innerHTML = `<h3 style="margin:0 0 6px">⭐ Actividad en la Zona VIP ${nHoy('pedido') ? `<span class="tag-new">${nHoy('pedido')} PEDIDO${nHoy('pedido') > 1 ? 'S' : ''} HOY</span>` : ''}</h3>
    <p class="muted" style="margin:0 0 8px">Últimos 14 días · ▶️ ${n('video')} visitas al vídeo (${nHoy('video')} hoy) · 🔑 ${n('entrada')} entradas · 🛒 ${n('pedido')} pedidos</p>
    ${lst.length ? lst.map(a => `<div style="border-top:1px solid #0001;padding:6px 0">${ic[a.tipo] || ''} ${tx(a)}
      <br><small class="muted">${new Date(a.cuando * 1000).toLocaleString('es-ES')}</small></div>`).join('')
      : '<p class="muted">Todavía nadie ha entrado.</p>'}`;
}
/* cliente que pide «los códigos de acceso»: se le reenvía el correo para poner su contraseña (o se le crea el acceso) */
function webReenviar() {
  if ($('#wa-reenv')) return;
  const box = document.createElement('section'); box.id = 'wa-reenv'; box.className = 'card'; box.style.margin = '12px 0';
  box.innerHTML = `<h3 style="margin:0 0 6px">📧 Enviar el acceso a la web a un cliente</h3>
    <p class="muted" style="margin:0 0 8px">Cuando un cliente pide sus claves: pon su CIF y le llega el correo «Bienvenido a Folder Castellón» para poner su contraseña (vale también para la Zona VIP). Si aún no tenía acceso, se le crea.</p>
    <div style="display:flex;gap:8px;flex-wrap:wrap"><input id="wr-cif" placeholder="CIF / NIF del cliente" style="min-width:200px">
    <button class="btn" id="wr-go">📧 Enviar acceso</button></div><div id="wr-res" style="margin-top:8px"></div>`;
  $('#wc-sec').before(box);
  const go = async () => {
    const b = $('#wr-go'), cif = $('#wr-cif').value.trim(); if (!cif) return;
    b.disabled = true; b.textContent = '⏳ Enviando…';
    try {
      const r = await jpost('/api/web/reenviar_acceso', { cif });
      $('#wr-res').innerHTML = `<div style="background:#e6f4ea;border-radius:8px;padding:6px 10px">✅ <b>${escH(r.cliente)}</b>: ${r.nuevo ? 'acceso creado y' : ''} correo enviado a ${r.enviado_a.map(escH).join(', ')}${r.nuevo ? '' : (r.ya_entro ? ' · ya había entrado alguna vez' : ' · todavía no había entrado nunca')}</div>`;
      $('#wr-cif').value = '';
    } catch (e) { $('#wr-res').innerHTML = `<div class="err">${escH(e.message)}</div>`; }
    b.disabled = false; b.textContent = '📧 Enviar acceso';
  };
  $('#wr-go').onclick = go; $('#wr-cif').onkeydown = e => { if (e.key === 'Enter') go(); };
}
/* correos que no existen (rebotan en Brevo): a quién hay que llamar para corregir el email de la ficha */
async function webRebotes() {
  let box = $('#wa-reb');
  if (!box) { box = document.createElement('section'); box.id = 'wa-reb'; box.className = 'card'; box.style.margin = '12px 0'; $('#wc-sec').before(box); }
  let d; try { d = await api('/api/web/rebotes'); } catch (e) { box.remove(); return; }
  if (!d.lista.length) { box.remove(); return; }
  const mal = d.lista.filter(r => !r.corregido);
  const fila = r => `<tr><td>${escH(r.cliente || '—')}${r.contacto ? `<br><small class="muted">${escH(r.contacto)}</small>` : ''}${r.activo ? '' : ' <small class="muted">(archivado)</small>'}</td>
      <td style="color:#b3261e">${escH(r.email)}</td><td>${escH(r.telefono)}</td><td>${escH(r.cif)}</td></tr>`;
  box.innerHTML = `<h3 style="margin:0 0 6px">📭 Correos que no existen <span class="muted" style="font-weight:normal">(${mal.length} por corregir)</span></h3>
    <p class="muted" style="margin:0 0 8px">Direcciones que han rebotado en las campañas (Brevo, ${escH(d.cuando)}). Llamad al cliente y poned el email bueno en su ficha de Odoo: al corregirlo desaparece de esta lista.</p>
    <button class="btn" id="reb-pdf">🖨️ Imprimir / PDF</button> <button class="btn" id="reb-ver">Ver lista</button>
    <div id="reb-tab" hidden style="margin-top:8px;overflow:auto"><table class="tbl" style="width:100%"><tr><th>Cliente</th><th>Email que rebota</th><th>Teléfono</th><th>CIF</th></tr>${mal.map(fila).join('')}</table></div>`;
  $('#reb-ver').onclick = () => { $('#reb-tab').hidden = !$('#reb-tab').hidden; };
  $('#reb-pdf').onclick = () => {
    const w = window.open('', '_blank');
    w.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>Correos que no existen</title><style>
      body{font-family:Arial,sans-serif;margin:24px;color:#222}h1{color:#4c1d70;font-size:20px;margin:0}p{color:#555;font-size:13px}
      table{border-collapse:collapse;width:100%;font-size:12.5px}th{background:#4c1d70;color:#fff;text-align:left;padding:6px}
      td{border-bottom:1px solid #ddd;padding:6px;vertical-align:top}td.e{color:#b3261e}td.n{width:170px}small{color:#777}
      </style></head><body><h1>Folder Castellón · Correos de clientes que no existen</h1>
      <p>${mal.length} direcciones rebotadas en las campañas de Brevo (${escH(d.cuando)}). Llamar al cliente, pedir el email bueno y corregirlo en su ficha de Odoo.</p>
      <table><tr><th>Cliente</th><th>Email que rebota</th><th>Teléfono</th><th>CIF</th><th class="n">Email nuevo / notas</th></tr>
      ${mal.map(r => `<tr><td><b>${escH(r.cliente || '—')}</b>${r.contacto ? `<br><small>${escH(r.contacto)}</small>` : ''}</td><td class="e">${escH(r.email)}</td><td>${escH(r.telefono)}</td><td>${escH(r.cif)}</td><td class="n"></td></tr>`).join('')}
      </table><script>setTimeout(()=>print(),300)<\/script></body></html>`);
    w.document.close();
  };
}
async function webClientes() {
  webReenviar(); webAltas(); webVipActividad(); webRebotes();
  $('#wc-sec').hidden = false; $('#wc-t').innerHTML = '<p class="muted">Cargando…</p>';
  let L; try { L = await api('/api/web/clientes_activos'); } catch (e) { $('#wc-t').innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  const activos = L.filter(x => x.ultimo).length;
  $('#wc-info').textContent = `${L.length} con acceso · ${activos} han entrado alguna vez · últimos 90 días`;
  $('#wc-t').innerHTML = L.length ? `<table class="co-t wc-t"><thead><tr><th>Cliente</th><th>Último acceso</th><th class="num">Entradas</th><th>Ha mirado</th><th class="num">Favoritos</th><th>Carrito</th><th></th></tr></thead><tbody>
    ${L.map(x => `<tr><td><b>${escH(x.empresa)}</b>${x.contacto !== x.empresa ? `<br><small class="muted">${escH(x.contacto)}</small>` : ''}<br><small class="muted">alta ${fdate(x.alta)}</small></td>
      <td>${x.ultimo ? fdate(x.ultimo.slice(0, 10)) + ' ' + x.ultimo.slice(11, 16) : '<span class="muted">nunca</span>'}</td>
      <td class="num">${x.entradas}</td>
      <td><small>${x.vistos.map(escH).join('<br>') || '<span class="muted">—</span>'}</small></td>
      <td class="num">${x.favoritos || (x.ultimo ? '<span class="tag-new">0</span>' : '0')}</td>
      <td>${x.carrito ? `<a class="lnk" target="_blank" href="${ODOO}/odoo/sale.order/${x.carrito.id}">${escH(x.carrito.ref)} · ${eur(x.carrito.total)}</a>` : ''}</td>
      <td><button class="btn" data-fv="${x.empresa_id}">⭐ Cargar favoritos</button></td></tr>`).join('')}</tbody></table>` : '<p class="empty">Ningún cliente con acceso todavía</p>';
  $('#wc-t').querySelectorAll('[data-fv]').forEach(b => b.onclick = async () => {
    b.disabled = true; b.textContent = 'Cargando…';
    try { const r = await jpost('/api/web/favoritos', { partner_id: +b.dataset.fv }); alertBox(`${r.cliente}: ${r.anadidos} favoritos nuevos (${r.en_web} artículos comprados en la web)`); webClientes(); }
    catch (e) { alertBox(e.message); b.disabled = false; b.textContent = '⭐ Cargar favoritos'; }
  });
}
(() => {
  const inp = $('#wc-q'); if (!inp) return; let t;
  inp.oninput = () => { clearTimeout(t); t = setTimeout(async () => {
    const q = inp.value.trim(); if (q.length < 2) return $('#wc-sug').innerHTML = '';
    const r = await api(`/api/web/clientes?q=${encodeURIComponent(q)}`).catch(() => []);
    $('#wc-sug').innerHTML = r.map(p => `<a href="#" data-id="${p.id}">${escH(p.nombre)}</a>`).join('') || '<small class="muted">Nada</small>';
    $('#wc-sug').querySelectorAll('a').forEach(a => a.onclick = async e => { e.preventDefault();
      if (!confirm(`¿Cargar en la web los favoritos de ${a.textContent} (lo comprado en los últimos 12 meses)?`)) return;
      try { const x = await jpost('/api/web/favoritos', { partner_id: +a.dataset.id }); alertBox(`${x.cliente}: ${x.anadidos} favoritos añadidos (${x.en_web} artículos)`); $('#wc-sug').innerHTML = ''; inp.value = ''; webClientes(); }
      catch (er) { alertBox(er.message); } });
  }, 300); };
})();
function route() {
  let v = ({ '#web': 'web', '#whatsapp': 'whatsapp', '#ac': 'ac', '#compras': 'compras', '#facturacion': 'facturacion', '#correo': 'correo', '#seguimiento': 'seguimiento', '#dashboard': 'dashboard', '#cajas': 'cajas', '#fmes': 'fmes', '#face': 'face', '#comercial': 'comercial', '#cierres': 'cierres', '#vencimientos': 'vencimientos', '#remesas': 'remesas', '#cruce': 'cruce', '#cuadre': 'cuadre', '#etiquetas': 'etiquetas', '#tablero': 'tablero', '#tienda': 'tienda', '#pedidos': 'pedidos', '#articulos': 'articulos', '#duplicados': 'duplicados', '#traspasos': 'traspasos', '#clientes': 'clientes', '#factoria': 'factoria', '#imprenta': 'imprenta', '#dhl': 'dhl', '#correoalm': 'correoalm', '#tareas': 'tareas' })[location.hash.split('?')[0]] || 'ventas';
  if (!location.hash && MODS.includes('compras') && !MODS.includes('ac')) v = 'compras';
  if (MODS.length && !MODS.includes(v === 'cruce' || v === 'fmes' || v === 'remesas' || v === 'face' ? 'facturacion' : v === 'duplicados' ? 'articulos' : v === 'traspasos' ? 'ac' : v === 'cajas' ? 'dashboard' : v === 'clientes' ? (MODS.includes('ventas') ? 'ventas' : 'ac') : v === 'factoria' || v === 'imprenta' || v === 'dhl' ? 'facturacion' : v)) v = MODS.includes('compras') ? 'compras' : MODS[0];
  document.querySelectorAll('.side nav a[data-v]').forEach(a => a.classList.toggle('on', a.dataset.v === v));
  $('#v-web').hidden = v !== 'web'; $('#v-ventas').hidden = v !== 'ventas'; $('#v-wa').hidden = v !== 'whatsapp'; $('#v-ac').hidden = v !== 'ac'; $('#v-co').hidden = v !== 'compras'; $('#v-fa').hidden = v !== 'facturacion'; $('#v-ma').hidden = v !== 'correo'; $('#v-sg').hidden = v !== 'seguimiento'; $('#v-db').hidden = v !== 'dashboard'; $('#v-cj').hidden = v !== 'cajas'; $('#v-rm').hidden = v !== 'remesas'; $('#v-face').hidden = v !== 'face'; $('#v-com').hidden = v !== 'comercial'; $('#v-ci').hidden = v !== 'cierres'; $('#v-fm').hidden = v !== 'fmes'; $('#v-ve').hidden = v !== 'vencimientos'; $('#v-cr').hidden = v !== 'cruce'; $('#v-cu').hidden = v !== 'cuadre'; $('#v-et').hidden = v !== 'etiquetas'; $('#v-tb').hidden = v !== 'tablero'; $('#v-ti').hidden = v !== 'tienda'; $('#v-pe').hidden = v !== 'pedidos'; $('#v-ar').hidden = v !== 'articulos'; $('#v-du').hidden = v !== 'duplicados'; $('#v-tr').hidden = v !== 'traspasos'; $('#v-cl').hidden = v !== 'clientes'; $('#v-fc').hidden = v !== 'factoria'; $('#v-ia').hidden = v !== 'imprenta'; $('#v-dh').hidden = v !== 'dhl'; $('#v-ca').hidden = v !== 'correoalm'; $('#v-tk').hidden = v !== 'tareas'; document.body.classList.toggle('et-on', v === 'etiquetas');
  $('#h1').textContent = ({ web: 'Web', whatsapp: 'WhatsApp', ac: 'Panel AC', compras: 'Albaranes/Facturas', tablero: 'Compras', tienda: 'Mi tienda', pedidos: 'Nuevo pedido', articulos: 'Artículos', duplicados: 'Artículos duplicados', traspasos: 'Traspasos de tiendas', clientes: 'Clientes · todo lo comprado', facturacion: 'Facturación', correo: 'Correo', seguimiento: 'Correo sin atender', dashboard: 'Dashboard', cajas: 'Cajas de tiendas', remesas: 'Remesas SEPA', face: 'FACe · facturas a la Administración', comercial: 'Comercial', cierres: 'Cierres de caja', fmes: 'Facturar fin de mes', vencimientos: 'Vencimientos', cruce: 'Cruce de facturas · Grupo Gimeno', cuadre: 'Cuadre imprenta · pendiente de facturar', etiquetas: 'Etiquetas', factoria: 'Factoría Creativa · área de clientes', imprenta: 'Artículos imprenta · limpiar y unificar', dhl: 'Envíos DHL · cobrado frente a Folder', correoalm: 'Correos sin atender · almacén', tareas: 'Tareas de contabilidad' })[v] || 'Ventas';
  $('#q').hidden = v !== 'ventas'; if ($('#sno-l')) $('#sno-l').style.display = v === 'ventas' ? 'inline-flex' : 'none'; $('#company').hidden = !['ventas', 'ac', 'compras'].includes(v);
  if (v === 'web') loadWeb(); else if (v === 'whatsapp') waOpen(); else if (v === 'ac') { const qa = new URLSearchParams(location.hash.split('?')[1] || '').get('q'); if (qa) { $('#ac-q').value = qa; ACF = 'todos'; ACV = 'todos'; } acLoad(); } else if (v === 'compras') coOpen(); else if (v === 'facturacion') faOpen(); else if (v === 'correo') maOpen(); else if (v === 'seguimiento') sgOpen(); else if (v === 'dashboard') dbOpen(); else if (v === 'cajas') cjOpen(); else if (v === 'remesas') rmOpen(); else if (v === 'face') faceOpen(); else if (v === 'comercial') cmOpen(); else if (v === 'cierres') cieOpen(); else if (v === 'fmes') fmOpen(); else if (v === 'vencimientos') veOpen(); else if (v === 'cruce') crOpen(); else if (v === 'cuadre') cuOpen(); else if (v === 'etiquetas') etOpen(); else if (v === 'tablero') tbOpen(); else if (v === 'tienda') tiOpen(); else if (v === 'pedidos') peOpen(); else if (v === 'articulos') arOpen(); else if (v === 'duplicados') duOpen(); else if (v === 'traspasos') trOpen(); else if (v === 'clientes') clOpen(); else if (v === 'factoria') fcOpen(); else if (v === 'imprenta') iaOpen(); else if (v === 'dhl') dhOpen(); else if (v === 'correoalm') caOpen(); else if (v === 'tareas') tkOpen(); else load();
}
window.addEventListener('hashchange', route);
setInterval(() => loadWeb(true), 5 * 60 * 1000);
setInterval(() => waBadge(), 20 * 1000);

$('#close').onclick = () => $('#drawer').hidden = true;
$('#drawer').onclick = e => { if (e.target.id === 'drawer') $('#drawer').hidden = true; };
$('#reload').onclick = () => route();
$('#tgcad').onclick = () => {   // cambia la columna de presupuestos entre los vigentes y los caducados + archivados
  const col = document.querySelector('.col[data-k="presupuestos"]'), b = col.querySelector('.cards.cad'), v = col.querySelector('.cards:not(.cad)');
  b.hidden = !b.hidden; v.hidden = !b.hidden;
  $('#tgcad').innerHTML = b.hidden ? `Ver caducados y archivados (<span id="ncad">${b.querySelectorAll('.card').length}</span>)` : '← Volver a los vigentes';
  col.scrollIntoView({ behavior: 'smooth', block: 'start' });
};
let t; $('#q').oninput = () => { clearTimeout(t); t = setTimeout(load, 400); };
$('#company').onchange = e => { company = e.target.value; try { localStorage.setItem('pf_company', company); } catch (x) {} route(); };

(async () => {
  try {
    const yo = await api('/api/yo');
    $('#who').textContent = yo.usuario.charAt(0).toUpperCase() + yo.usuario.slice(1);
    ODOO = yo.odoo_url; $('#demo').hidden = !yo.demo;
    $('#ver').textContent = 'versión ' + yo.version;
    $('#upd').hidden = !yo.puede_actualizar; $('#clave-cl').hidden = !yo.puede_actualizar;
    ADMIN = !!yo.admin; MODS = yo.modulos || [];
    document.querySelectorAll('.side nav a[data-m]').forEach(a => a.hidden = a.dataset.m === 'clientes' ? !['ventas', 'ac'].some(m => MODS.includes(m)) : a.dataset.m === 'admin' ? !yo.admin : !MODS.includes(a.dataset.m));
    if (MODS.includes('comercial')) ['cajas', 'cierres'].forEach(v => { const a = document.querySelector(`.side nav a[data-v="${v}"]`); if (a) a.hidden = true; });   // van dentro de Comercial
    if (!ADMIN) MODS = MODS.filter(m => m !== 'seguimiento'); ['seguimiento'].forEach(k => { const a = document.querySelector(`.side nav a[data-v="${k}"]`); if (a && !ADMIN) a.hidden = true; });
    if (MODS.includes('tienda') && MODS.includes('ac')) { const a = document.querySelector('.side nav a[data-v="tienda"]'); if (a) a.textContent = 'Punto de venta'; }
    if (MODS.includes('compras') && !MODS.includes('facturacion')) { const a = document.querySelector('.side nav a[data-v="compras"]'); if (a) a.firstChild.textContent = 'Recepción albaranes '; }
    $('#usr-btn').hidden = !(ADMIN || yo.viendo_como);
    window.YO = yo; document.body.classList.toggle('ro', !!yo.solo_lectura); if (MODS.includes('tareas')) tkContador();
    document.body.classList.toggle('u-compras', yo.usuario === 'compras');   // compras no reparte stock en el Panel AC
    // aviso de versión nueva del panel (se actualiza en el NAS para todos; aquí basta con recargar)
    (() => { const v0 = yo.version; let avisado = false;
      const mira = async () => { if (avisado || document.hidden) return;
        try { const r = await fetch('/api/yo', { cache: 'no-store' }); if (!r.ok) return; const j = await r.json();
          if (j.version && v0 && j.version !== v0) { avisado = true;
            const b = document.createElement('div'); b.className = 'upd-ban';
            b.innerHTML = `🔄 Hay una actualización del panel (versión ${escH(j.version)}) <button>Actualizar ahora</button>`;
            b.querySelector('button').onclick = () => location.reload(); document.body.appendChild(b); } } catch (_) { } };
      setInterval(mira, 120000); document.addEventListener('visibilitychange', mira); window.addEventListener('focus', mira); })();
    if (yo.admin && !yo.viendo_como) avisosTpv();
    // los enlaces a Odoo se abren solo con las empresas de este usuario marcadas
    document.addEventListener('click', e => {
      const a = e.target.closest && e.target.closest('a[href]');
      if (!a || !ODOO || !a.href.startsWith(ODOO) || !(YO.empresas_ids || []).length) return;
      try { const u = new URL(a.href); u.searchParams.set('cids', YO.empresas_ids.join('-')); a.href = u.toString(); } catch (_) { }
    }, true);
    if (yo.viendo_como) { const vb = $('#vc-ban'); vb.hidden = false; vb.innerHTML = `👁 Viendo como <b>${escH(yo.nombre)}</b><br><a href="#" id="vc-salir">volver a ADMINISTRADOR</a>`;
      $('#vc-salir').onclick = async e => { e.preventDefault(); await jpost('/api/ver_como', { usuario: '' }); location.href = '/'; }; }
    const emps = await api('/api/empresas');
    emps.forEach(e => { const o = document.createElement('option'); o.value = e.id; o.textContent = e.name; $('#company').appendChild(o); });
    if (emps.length === 1) {
      $('#company').querySelector('option[value=all]').remove();
      company = String(emps[0].id); $('#company').disabled = true;
    }
    $('#company').value = company;
    if ($('#company').value !== company) { company = 'all'; $('#company').value = 'all'; }
    document.body.classList.add('yo-ok');
    try { sessionStorage.removeItem('pf_reintento'); } catch (er) { }
  } catch (e) {
    // sin saber quién eres no se enseña ningún menú (antes, si fallaba, salían todos)
    document.querySelectorAll('.side nav a').forEach(a => a.hidden = true);
    console.warn('[inicio]', e);
    // justo después de un reinicio el panel tarda unos segundos en responder: se reintenta solo (hasta 3 veces)
    let n = 0; try { n = +sessionStorage.getItem('pf_reintento') || 0; } catch (er) { }
    if (n < 3) { try { sessionStorage.setItem('pf_reintento', n + 1); } catch (er) { } showErr('Conectando con el panel…'); setTimeout(() => location.reload(), 4000); return; }
    showErr('No se ha podido cargar tu usuario (el panel u Odoo no responden). Recarga la página dentro de un momento.');
    return;
  }
  route(); if (MODS.includes('web')) loadWeb(true); if (MODS.includes('whatsapp')) waBadge(); if (MODS.includes('compras')) coBadge(); if (ADMIN) { const l = document.querySelector('a[data-v="correoalm"]'); if (l && l.firstChild) l.firstChild.textContent = '📦 Correos almacén '; } if (MODS.includes('correoalm') && typeof caBadge === 'function') { caBadge(); setInterval(caBadge, 60 * 1000); } if (ADMIN && typeof sgBadge === 'function') { sgBadge(); setInterval(sgBadge, 5 * 60 * 1000); }
  if ((ADMIN || MODS.includes('facturacion')) && typeof crAvisos === 'function') { crAvisos(); setInterval(crAvisos, 2 * 60 * 1000); window.addEventListener('focus', crAvisos); }
})();

/* ---------- WhatsApp ---------- */
let ADMIN = false, WA = null, WAST = {}, waTimer = null, PLANT = [];
async function jpost(path, body, method = 'POST') {
  const r = await fetch(path, { method, credentials: 'same-origin', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body || {}) });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.detail || r.statusText);
  return j;
}
const hora = ts => { const d = new Date(ts * 1000), hoy = new Date(); return d.toDateString() === hoy.toDateString() ? d.toTimeString().slice(0, 5) : d.toLocaleDateString('es-ES', { day: '2-digit', month: '2-digit' }) + ' ' + d.toTimeString().slice(0, 5); };
// aviso de WhatsApp: el número parpadea, suena un aviso cuando entra algo nuevo y la pestaña del navegador lo indica
let WA_ULT = null, WA_TIT = null;
function waPitido() {
  try { const ac = new (window.AudioContext || window.webkitAudioContext)();
    [0, 0.22].forEach(t => { const o = ac.createOscillator(), g = ac.createGain(); o.type = 'sine'; o.frequency.value = 880;
      g.gain.setValueAtTime(0.0001, ac.currentTime + t); g.gain.exponentialRampToValueAtTime(0.25, ac.currentTime + t + 0.02);
      g.gain.exponentialRampToValueAtTime(0.0001, ac.currentTime + t + 0.18); o.connect(g).connect(ac.destination); o.start(ac.currentTime + t); o.stop(ac.currentTime + t + 0.2); });
  } catch (e) { }
}
async function waBadge() {
  try {
    WAST = await api('/api/wa/estado'); const b = $('#nb-wa'); b.textContent = WAST.pendientes; b.hidden = !WAST.pendientes;
    if (!document.getElementById('wa-blink-css')) document.head.insertAdjacentHTML('beforeend', `<style id="wa-blink-css">
      @keyframes waBlink { 0%,100% { transform: scale(1); box-shadow: 0 0 0 0 rgba(37,211,102,.9) } 50% { transform: scale(1.25); box-shadow: 0 0 0 8px rgba(37,211,102,0) } }
      #nb-wa.blink { animation: waBlink 1s infinite; background: #25d366 !important; color: #fff !important }
      #nb-wa.blink.pers { background: #e53935 !important }</style>`);
    b.classList.toggle('blink', WAST.pendientes > 0); b.classList.toggle('pers', WAST.persona > 0);
    b.title = WAST.persona ? `${WAST.persona} cliente(s) esperan que les conteste una persona` : WAST.pendientes ? `${WAST.pendientes} conversación(es) sin leer` : '';
    if (WA_ULT !== null && WAST.ultimo > WA_ULT) waPitido();
    WA_ULT = WAST.ultimo || 0;
    clearInterval(WA_TIT);
    const base = document.title.replace(/^\(💬 \d+\) /, '');
    if (WAST.pendientes) { let on = false; WA_TIT = setInterval(() => { on = !on; document.title = on ? `(💬 ${WAST.pendientes}) ${base}` : base; }, 1200); }
    else document.title = base;
  } catch (e) {}
}
function waTab(t) {
  document.querySelectorAll('.wa-tabs button').forEach(b => b.classList.toggle('on', b.dataset.t === t));
  $('#wa-chats').hidden = t !== 'chats'; $('#wa-camp').hidden = t !== 'camp'; $('#wa-bot').hidden = t !== 'bot';
  if (t === 'camp') waCampLoad(); if (t === 'bot') waBotLoad();
}
document.querySelectorAll('.wa-tabs button').forEach(b => b.onclick = () => waTab(b.dataset.t));
async function waOpen() {
  document.querySelectorAll('.wa-tabs .adm').forEach(b => b.hidden = !ADMIN);
  await waBadge();
  $('#wa-st').textContent = WAST.conectado ? `Conectado a WhatsApp (${WAST.proveedor}) · bot ${WAST.bot_activo ? 'activo' : 'parado'}${WAST.claude ? '' : ' · falta la clave de Claude'}`
    : 'Sin conectar todavía: puedes probar el bot con "Probar el bot"';
  $('#wa-sim').hidden = WAST.conectado || !ADMIN;
  waList(); clearInterval(waTimer); waTimer = setInterval(() => { if (location.hash === '#whatsapp') { waList(); if (WA) waChat(WA, true); } }, 8000);
}
async function waList() {
  const l = await api('/api/wa/conversaciones?q=' + encodeURIComponent($('#wa-q').value.trim()));
  const box = $('#wa-convs'); box.innerHTML = l.length ? '' : '<p class="empty">Aún no hay conversaciones</p>';
  l.forEach(c => {
    const d = document.createElement('div'); d.className = 'wa-c' + (c.necesita_persona ? ' pers' : '') + (c.wa_id === WA ? ' on' : '');
    const est = c.necesita_persona ? '<span class="pill per">PERSONA</span>' : c.humano ? '<span class="pill hum">EQUIPO</span>' : c.bot ? '<span class="pill bot">BOT</span>' : '';
    d.innerHTML = `<div class="t"><b>${escH(c.cliente || c.agenda || c.nombre || '+' + c.wa_id)}</b>${c.no_leidos ? `<span class="u">${c.no_leidos}</span>` : ''}</div>
      <div class="t" style="font-size:11px;color:${c.cliente ? '#2e7d32' : '#999'}">${c.cliente ? '👤 ' + escH((c.contacto_odoo && c.contacto_odoo !== c.cliente ? c.contacto_odoo + ' · ' : '') + '+' + c.wa_id) : (c.agenda ? '📱 ' : '❓ ') + escH(((c.agenda || c.nombre) ? (c.agenda || c.nombre) + ' · ' : '') + '+' + c.wa_id)}</div>
      <div class="t"><span class="l">${escH(c.ultimo_texto || '')}</span>${est}</div>`;
    d.onclick = () => { WA = c.wa_id; waChat(c.wa_id); waList(); };
    box.appendChild(d);
  });
}
const WA_CATALOGO = 'Te adjuntamos nuestro catálogo interactivo 📘 https://www.foldercastellon.com/catalogo67/Catalogo_67_FolderCastellon.pdf\n\nPuedes hacer el pedido directamente desde el catálogo, entrar en www.foldercastellon.com donde tienes tu zona con los últimos artículos que has comprado, o enviarnos el pedido por este WhatsApp o al correo pedidos@foldercastellon.es, lo que te sea más cómodo. ¡Gracias!';
async function waChat(id, quiet) {
  const d = await api('/api/wa/conversaciones/' + id), c = d.contacto;
  const head = $('#wa-head');
  head.innerHTML = `<b>${escH(c.cliente || c.agenda || c.nombre || '')}</b><span class="muted">+${escH(c.wa_id)}${c.agenda && c.cliente ? ' · 📱 ' + escH(c.agenda) : ''}${c.nombre && !c.cliente && !c.agenda ? '' : (c.nombre ? ' · ' + escH(c.nombre) : '')}</span>
    ${c.cliente ? `<span class="pill" style="background:#e8f5e9;color:#2e7d32">👤 Cliente${c.contacto_odoo && c.contacto_odoo !== c.cliente ? ': ' + escH(c.contacto_odoo) : ''}</span> <a href="#" id="wa-cli" style="font-size:12px">cambiar</a>`
      : `<button id="wa-cli" title="No encuentro este número en Odoo">❓ Asignar cliente</button>`}
    <span class="sp"><label><input type="checkbox" id="wa-bot1" ${c.bot ? 'checked' : ''}> Bot</label>
    <label><input type="checkbox" id="wa-opt" ${c.optin ? 'checked' : ''}> Acepta ofertas</label>
    ${!WAST.conectado ? `<a class="wa-open" target="_blank" rel="noopener" href="https://wa.me/${c.wa_id}?text=${encodeURIComponent(WAST.aviso_texto || '')}">Abrir en WhatsApp</a>` : ''}
    ${c.necesita_persona ? '<button id="wa-ok">Marcar atendido</button>' : ''}<button id="wa-ped" class="ac-go" title="Pasa lo que ha pedido a Correo › Preparar pedido">🛒 Preparar pedido</button><button id="wa-cat" title="Enviar el catálogo 67 con el texto de pedidos">📘 Catálogo</button><button id="wa-del" title="Quitar esta conversación del panel (no se borra del móvil)">🗑️ Quitar</button></span>
    ${c.necesita_persona && c.resumen ? `<div class="res">⚠️ ${escH(c.resumen)}</div>` : ''}
    ${d.pedido_panel ? `<div class="res" style="background:${d.pedido_panel.estado === 'nuevo' ? '#fff3df' : '#e8f5e9'};border-color:${d.pedido_panel.estado === 'nuevo' ? '#f39200' : '#2e7d32'}">${d.pedido_panel.estado === 'nuevo'
      ? `🛒 <b>Lo que ha pedido ya está en el panel</b> (Correo, ${escH(d.pedido_panel.cuando)}) <b>pendiente de preparar</b>. Con «Preparar pedido» se abre ese mismo, no se duplica.`
      : `✅ <b>Ya preparado</b>${d.pedido_panel.pedido ? ': <b>' + escH(d.pedido_panel.pedido) + '</b>' : ''} (${escH(d.pedido_panel.cuando)}). Si pide algo más, «Preparar pedido» crea uno nuevo.`}</div>` : ''}
    ${c.humano ? '<div class="muted" style="flex-basis:100%;font-size:12px">La lleva una persona: el bot no contesta durante 12 h (o vuelve a activarlo con la casilla).</div>' : ''}`;
  $('#wa-bot1').onchange = e => jpost(`/api/wa/conversaciones/${id}/ajustes`, { bot: e.target.checked }).then(() => waChat(id));
  $('#wa-opt').onchange = e => jpost(`/api/wa/conversaciones/${id}/ajustes`, { optin: e.target.checked });
  $('#wa-cat').onclick = async ev => {
    if (!c.ventana) return alertBox('Este cliente lleva más de 24 h sin escribir: WhatsApp no deja mandarle mensajes libres hasta que vuelva a escribir');
    if (!confirm('¿Enviar el catálogo 67 a +' + c.wa_id + '?')) return;
    try { await jpost(`/api/wa/conversaciones/${id}/enviar`, { texto: WA_CATALOGO }); waChat(id); } catch (e) { alertBox(e.message); } };
  $('#wa-del').onclick = async () => {
    if (!confirm('¿Quitar del panel la conversación con +' + c.wa_id + '?\n\nNo se borra del móvil. Si vuelve a escribir, aparecerá otra vez.')) return;
    try { const rr = await fetch('/api/wa/conversaciones/' + id, { method: 'DELETE' }); if (!rr.ok) throw new Error('No se pudo quitar'); WA = null; $('#wa-head').innerHTML = ''; $('#wa-msgs').innerHTML = ''; $('#wa-form').hidden = true; waList(); waBadge(); alertBox('Conversación quitada del panel'); }
    catch (e) { alertBox(e.message); } };
  $('#wa-cli').onclick = ev => { ev.preventDefault(); waAsignar(id, c); };
  $('#wa-ped').onclick = async ev => { const bt = ev.target; bt.disabled = true; bt.textContent = '⏳ Pasando…';
    try { const r = await jpost(`/api/wa/conversaciones/${id}/a_pedido`, {});
      if (!r.encontrado) alertBox('No encuentro el cliente por este teléfono: elígelo en Preparar pedido');
      location.hash = '#correo'; setTimeout(async () => { try { await maOpen(); await maVer(r.id); const p = $('#ma-prep'); if (p) p.click(); } catch (e) {} }, 900); }
    catch (e) { alertBox(e.message); bt.disabled = false; bt.textContent = '🛒 Preparar pedido'; } };
  if ($('#wa-ok')) $('#wa-ok').onclick = () => jpost(`/api/wa/conversaciones/${id}/ajustes`, { atendido: 1 }).then(() => { waChat(id); waList(); waBadge(); });
  const box = $('#wa-msgs'), abajo = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  box.innerHTML = '';
  d.mensajes.forEach(m => {
    const b = document.createElement('div');
    if (m.dir === 'sys') { b.className = 'bub sys'; b.textContent = '📞 Llamada recibida · secretaria IA\n' + (m.texto || ''); b.insertAdjacentHTML('beforeend', `<small>${hora(m.ts)}</small>`); box.appendChild(b); return; }
    b.className = 'bub ' + m.dir + (m.autor === 'bot' ? ' bot' : m.autor === 'campaña' ? ' camp' : '');
    const quien = m.dir === 'in' ? '' : m.autor === 'bot' ? '🤖 bot · ' : m.autor === 'móvil' ? '📱 móvil · ' : m.autor === 'campaña' ? '📣 campaña · ' : escH(m.autor) + ' · ';
    b.textContent = m.texto || '';
    b.insertAdjacentHTML('beforeend', `<small>${quien}${hora(m.ts)}${m.estado === 'read' ? ' ✓✓' : m.estado === 'delivered' ? ' ✓' : m.estado === 'failed' ? ' ⚠️ no entregado' : ''}</small>`);
    box.appendChild(b);
  });
  if (!quiet || abajo) box.scrollTop = box.scrollHeight;
  $('#wa-form').hidden = false;
  if (!quiet) waBadge();
}
function waAsignar(id, c) {
  const box = document.createElement('div'); box.className = 'res'; box.style.flexBasis = '100%';
  box.innerHTML = `<b>¿De qué cliente es el +${escH(c.wa_id)}?</b><br>
    <input id="wa-cq" placeholder="Busca por nombre o CIF…" value="${escH(c.agenda || '')}" style="width:60%"> <span id="wa-cr"></span><br>
    <label style="font-size:12px"><input type="checkbox" id="wa-cg" checked> Guardar este móvil en su ficha de Odoo (así la próxima vez sale solo)</label>
    <label style="font-size:12px">Nombre de la persona <input id="wa-cn" value="${escH(c.agenda || c.nombre || '')}" style="width:180px"></label>
    ${c.cliente ? '<button id="wa-cx">Quitar cliente</button>' : ''}`;
  $('#wa-head').appendChild(box);
  let t; $('#wa-cq').oninput = () => { clearTimeout(t); t = setTimeout(async () => {
    const q = $('#wa-cq').value.trim(); if (q.length < 2) return;
    const r = await api('/api/correo/clientes/buscar?q=' + encodeURIComponent(q));
    $('#wa-cr').innerHTML = r.slice(0, 8).map(x => `<button class="wa-cp" data-id="${x.id}" data-n="${escH(x.nombre)}" style="margin:2px">${escH(x.nombre)}</button>`).join('') || '<i>Nada</i>';
    $('#wa-cr').querySelectorAll('.wa-cp').forEach(b => b.onclick = async () => {
      try { const r2 = await jpost(`/api/wa/conversaciones/${id}/cliente`, { cliente_id: +b.dataset.id, nombre: b.dataset.n, guardar: $('#wa-cg').checked, contacto: $('#wa-cn').value.trim() });
        alertBox('Asignado a ' + b.dataset.n + (r2.nota ? ' · ' + r2.nota : '')); waChat(id); waList(); } catch (e) { alertBox(e.message); } });
  }, 300); };
  if ($('#wa-cx')) $('#wa-cx').onclick = async () => { await jpost(`/api/wa/conversaciones/${id}/cliente`, { cliente_id: 0 }); waChat(id); waList(); };
  $('#wa-cq').focus();
}
$('#wa-form').onsubmit = async e => {
  e.preventDefault(); const t = $('#wa-txt').value.trim(); if (!t || !WA) return;
  try { await jpost(`/api/wa/conversaciones/${WA}/enviar`, { texto: t }); $('#wa-txt').value = ''; waChat(WA); } catch (x) { alertBox(x.message); }
};
$('#wa-txt').onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('#wa-form').requestSubmit(); } };
let wq; $('#wa-q').oninput = () => { clearTimeout(wq); wq = setTimeout(waList, 300); };
$('#sim-go').onclick = async () => {
  const t = $('#sim-txt').value.trim(); if (!t) return;
  const tel = $('#sim-tel').value.replace(/\D/g, '') || '34600000000';
  await jpost('/api/wa/simular', { wa_id: tel, texto: t }); $('#sim-txt').value = ''; WA = tel;
  waList(); waChat(tel); setTimeout(() => waChat(tel, true), 4000); setTimeout(() => { waChat(tel, true); waList(); }, 10000);
};
function pregunta(m, si) { return new Promise(res => { const d = $('#preg'); if (!d) return res(confirm(m)); $('#preg-t').textContent = m; $('#preg-si').textContent = si || 'Sí'; d.hidden = false; d.style.display = 'flex'; const fin = v => { d.hidden = true; d.style.display = 'none'; res(v); }; $('#preg-si').onclick = () => fin(true); $('#preg-no').onclick = () => fin(false); }); }
function alertBox(m) { const e = $('#info'); e.textContent = m; e.hidden = !m; clearTimeout(alertBox.t); alertBox.t = setTimeout(() => e.hidden = true, 9000); }
async function waCampLoad() {
  try {
    PLANT = await api('/api/wa/plantillas');
    const sel = $('#c-pl'); sel.innerHTML = '';
    PLANT.filter(p => p.status === 'APPROVED').forEach((p, i) => { const o = document.createElement('option'); o.value = i; o.textContent = `${p.name} (${p.language}, ${p.category})`; sel.appendChild(o); });
    if (!sel.options.length) sel.innerHTML = '<option value="">No hay plantillas aprobadas todavía</option>';
    sel.onchange = waVars; waVars();
    $('#c-n').textContent = (await api('/api/wa/destinatarios')).length;
    const tb = $('#c-hist tbody'); tb.innerHTML = '';
    (await api('/api/wa/campanas')).forEach(c => { const tr = document.createElement('tr'); tr.innerHTML = `<td></td><td>${hora(c.creada)}</td><td>${c.total}</td><td>${c.enviados}</td><td>${c.fallidos}</td>`; tr.firstChild.textContent = c.nombre + (c.estado === 'enviando' ? ' (enviando…)' : ''); tb.appendChild(tr); });
  } catch (e) { alertBox(e.message); }
}
function waVars() {
  const p = PLANT.filter(p => p.status === 'APPROVED')[$('#c-pl').value]; $('#c-txt').textContent = p ? p.texto : '';
  const n = p ? new Set((p.texto.match(/\{\{\d+\}\}/g) || [])).size : 0, box = $('#c-vars'); box.innerHTML = '';
  for (let i = 1; i <= n; i++) box.insertAdjacentHTML('beforeend', `<label>Variable {{${i}}}<input class="c-var" ${i === 1 ? 'value="{nombre}"' : ''}></label>`);
}
$('#c-go').onclick = async () => {
  const p = PLANT.filter(p => p.status === 'APPROVED')[$('#c-pl').value]; if (!p) return;
  const n = $('#c-n').textContent;
  if (!confirmar(`Se va a enviar "${p.name}" a ${n} contactos (≈ ${(n * 0.06).toFixed(2)} €).`)) return;
  try { const r = await jpost('/api/wa/campanas', { nombre: $('#c-nom').value, plantilla: p.name, idioma: p.language, variables: [...document.querySelectorAll('.c-var')].map(i => i.value) }); alertBox(`Campaña en marcha: ${r.total} mensajes`); waCampLoad(); } catch (e) { alertBox(e.message); }
};
function confirmar(msg) { const b = $('#c-go'); if (b.dataset.ok === '1') { b.dataset.ok = ''; b.textContent = 'Enviar campaña'; return true; } b.dataset.ok = '1'; b.textContent = 'Confirmar envío'; alertBox(msg + ' Pulsa "Confirmar envío" para mandarla.'); return false; }
$('#c-imp').onclick = async () => {
  try { const r = await jpost('/api/wa/contactos/importar', { lista: $('#c-lista').value, consentimiento: $('#c-ok').checked }); alertBox(`${r.importados} contactos añadidos`); $('#c-lista').value = ''; waCampLoad(); } catch (e) { alertBox(e.message); }
};
async function waBotLoad() {
  try {
    const a = await api('/api/wa/ajustes');
    $('#b-act').checked = a.bot_activo === 'si'; $('#b-pre').checked = a.bot_precios === 'si'; $('#b-info').value = a.bot_info;
    $('#l-auto').checked = a.llamadas_auto === 'si'; $('#l-pl').value = a.llamadas_plantilla; $('#l-txt').value = a.aviso_texto; $('#l-tok').value = a.llamadas_token;
    $('#b-con').textContent = `WhatsApp: ${WAST.conectado ? 'conectado' : 'sin conectar'} · Claude: ${WAST.claude ? 'clave puesta' : 'falta la clave'} · modelo ${a.modelo}`;
  } catch (e) { alertBox(e.message); }
  tgLoad();
}
// avisos por Telegram: lista de chats con casilla
let TG = [];
function tgPinta(lista, marcados) {
  const ids = new Set(marcados.map(c => String(c.id)));
  const todos = [...marcados, ...lista.filter(c => !ids.has(String(c.id)))];
  TG = todos;
  $('#tg-list').innerHTML = todos.length ? todos.map(c => `<label class="chk"><input type="checkbox" data-tg="${escH(String(c.id))}" ${ids.has(String(c.id)) ? 'checked' : ''}> ${escH(c.nombre)} <small class="muted">(${escH(String(c.id))})</small></label>`).join('')
    : '<small class="muted">Aún no hay nadie elegido. Pulsa «Buscar quién ha escrito al bot».</small>';
}
async function tgLoad() {
  try { const t = await api('/api/wa/telegram');
    $('#tg-st').textContent = t.token ? `Token puesto · avisando a ${t.chats.length} persona(s)` : 'Falta el token del bot';
    tgPinta([], t.chats); } catch (e) { }
}
$('#tg-tok-go').onclick = async () => { const k = $('#tg-tok').value.trim(); if (!k) return alertBox('Pega primero el token');
  try { const r = await jpost('/api/wa/telegram/token', { token: k }); $('#tg-tok').value = ''; alertBox('Token guardado: bot @' + r.bot); tgLoad(); } catch (e) { alertBox(e.message); } };
$('#tg-buscar').onclick = async () => { try { const l = await api('/api/wa/telegram/buscar'); const marc = TG.filter(c => $(`[data-tg="${c.id}"]`)?.checked);
  tgPinta(l, marc); if (!l.length) alertBox('Nadie ha escrito todavía al bot. Que cada uno le mande un «hola» desde su Telegram y vuelve a buscar.'); } catch (e) { alertBox(e.message); } };
$('#tg-save').onclick = async () => { const chats = TG.filter(c => document.querySelector(`[data-tg="${c.id}"]`)?.checked);
  try { await jpost('/api/wa/telegram/chats', { chats }, 'PUT'); alertBox(`Guardado: avisos a ${chats.map(c => c.nombre).join(', ') || 'nadie'}`); tgLoad(); } catch (e) { alertBox(e.message); } };
$('#tg-test').onclick = async () => { try { await jpost('/api/wa/telegram/prueba', {}); alertBox('Aviso de prueba enviado'); } catch (e) { alertBox(e.message); } };
$('#b-save').onclick = async () => { await jpost('/api/wa/ajustes', { bot_activo: $('#b-act').checked ? 'si' : 'no', bot_precios: $('#b-pre').checked ? 'si' : 'no', bot_info: $('#b-info').value, llamadas_auto: $('#l-auto').checked ? 'si' : 'no', llamadas_plantilla: $('#l-pl').value.trim(), aviso_texto: $('#l-txt').value }, 'PUT'); alertBox('Guardado'); waBadge(); };
$('#b-key-go').onclick = async () => { const k = $('#b-key').value.trim(); if (!k) return alertBox('Pega primero la clave');
  try { const r = await jpost('/api/wa/clave', { clave: k }); $('#b-key').value = ''; $('#b-key-st').textContent = '✅ guardada'; alertBox(r.ok_api ? 'Clave guardada y comprobada con 360dialog ✅' : 'Clave guardada, pero 360dialog no la acepta: revisa que la copiaste entera'); WAST.conectado = true; waBotLoad(); }
  catch (e) { alertBox(e.message); } };
$('#b-hook').onclick = async () => { try { await jpost('/api/wa/registrar-webhook', { url_publica: $('#b-url').value.trim() }); alertBox('Conectado: WhatsApp ya enviará los mensajes al panel'); } catch (e) { alertBox(e.message); } };

/* ---------- asistente general (en todas las pantallas) ---------- */
(function () {
  const log = $('#as-log'), KEY = 'as_conv_v1';
  let H = []; try { H = JSON.parse(localStorage.getItem(KEY) || '[]'); } catch (e) { H = []; }
  const guarda = () => { try { localStorage.setItem(KEY, JSON.stringify(H.slice(-30))); } catch (e) {} };
  const pantalla = () => {
    const v = (document.querySelector('.side nav a.on') || {}).textContent || 'Ventas';
    const t = document.querySelector('section:not([hidden]) .wa-tabs button.on, section:not([hidden]) .ac-tabs button.on');
    return v.replace(/\d+/g, '').trim() + (t ? ' › ' + t.textContent.trim() : '');
  };
  const inl = t => escH(t).replace(/\*\*(.+?)\*\*/g, '<b>$1</b>');
  const md = t => {
    const out = []; let tabla = [];
    const cierra = () => { if (!tabla.length) return; const filas = tabla.filter(f => !/^\|?\s*:?-{2,}/.test(f.replace(/\|/g, '|').trim().replace(/^\|/, '')));
      out.push('<table class="as-t">' + filas.map((f, i) => '<tr>' + f.trim().replace(/^\||\|$/g, '').split('|').map(c => `<${i ? 'td' : 'th'}>${inl(c.trim())}</${i ? 'td' : 'th'}>`).join('') + '</tr>').join('') + '</table>'); tabla = []; };
    t.split('\n').forEach(l => { if (/^\s*\|/.test(l)) { tabla.push(l); return; } cierra();
      if (/^\s*[·\-•] /.test(l)) out.push(`<span class="as-li">• ${inl(l.replace(/^\s*[·\-•] /, ''))}</span>`);
      else if (/^#{1,4} /.test(l)) out.push(`<b class="as-h4">${inl(l.replace(/^#+ /, ''))}</b>`);
      else out.push(inl(l) + '<br>'); });
    cierra(); return out.join('').replace(/(<br>){3,}/g, '<br><br>');
  };
  const grafico = g => {
    const v = (g.valores || []).map(Number), max = Math.max(...v, 1), et = g.etiquetas || [];
    return `<div class="as-g"><b>${escH(g.titulo || '')}</b>${v.map((x, i) => `<div class="as-gb"><span title="${escH(String(et[i]))}">${escH(String(et[i] ?? '')).slice(0, 26)}</span>
      <i style="width:${Math.max(2, x / max * 100)}%"></i><em>${x.toLocaleString('es-ES', { maximumFractionDigits: 2 })}</em></div>`).join('')}</div>`;
  };
  const pinta = (t, c) => {
    const d = document.createElement('div'); d.className = 'as-m ' + c;
    if (c !== 'a') { d.textContent = t; log.appendChild(d); log.scrollTop = 1e9; return d; }
    let txt = t, sug = [], gs = [];
    txt = txt.replace(/```sugerencias\s*([\s\S]*?)```/g, (_, j) => { try { sug = JSON.parse(j); } catch (e) {} return ''; });
    txt = txt.replace(/```grafico\s*([\s\S]*?)```/g, (_, j) => { try { gs.push(JSON.parse(j)); } catch (e) {} return ''; });
    d.innerHTML = md(txt.trim()) + gs.map(grafico).join('');
    log.appendChild(d);
    if (sug.length) { const s = document.createElement('div'); s.className = 'as-sug'; s.innerHTML = sug.map(x => `<button>${escH(x)}</button>`).join('');
      s.querySelectorAll('button').forEach(b => b.onclick = () => { $('#as-t').value = b.textContent; $('#as-f').requestSubmit(); }); log.appendChild(s); }
    log.scrollTop = 1e9; return d;
  };
  H.forEach(m => pinta(m.content, m.role === 'user' ? 'u' : 'a'));
  const abre = () => { $('#as').hidden = false; $('#as-bar').hidden = true; setTimeout(() => $('#as-t').focus(), 50); };
  $('#as-fab').onclick = abre;
  $('#as-x').onclick = () => { $('#as').hidden = true; $('#as-bar').hidden = false; };
  $('#as-bar').onsubmit = e => { e.preventDefault(); const t = $('#as-bar-t').value.trim(); abre(); if (t) { $('#as-t').value = t; $('#as-bar-t').value = ''; $('#as-f').requestSubmit(); } };
  // plegada por defecto: se despliega al pulsarla y se vuelve a plegar al salir si está vacía
  const bar = $('#as-bar'); bar.classList.add('mini');
  bar.addEventListener('click', () => { if (bar.classList.contains('mini')) { bar.classList.remove('mini'); setTimeout(() => $('#as-bar-t').focus(), 30); } });
  $('#as-bar-t').onblur = () => setTimeout(() => { if (!$('#as-bar-t').value.trim() && !bar.contains(document.activeElement)) bar.classList.add('mini'); }, 200);
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !bar.classList.contains('mini')) { $('#as-bar-t').value = ''; bar.classList.add('mini'); } });
  $('#as-new').onclick = () => { H = []; guarda(); log.querySelectorAll('.as-m:not(.ini),.as-sug').forEach(x => x.remove()); };
  $('#as-big').onclick = () => $('#as').classList.toggle('grande');
  $('#as-t').onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('#as-f').requestSubmit(); } };
  $('#as-f').onsubmit = async e => {
    e.preventDefault(); const t = $('#as-t').value.trim(); if (!t) return;
    $('#as-t').value = ''; pinta(t, 'u'); const w = pinta('Mirando en Odoo…', 'w'); const b = $('#as-f button'); b.disabled = true;
    try {
      const r = await fetch('/api/asistente', { method: 'POST', credentials: 'same-origin', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ mensaje: t, historial: H, pantalla: pantalla() }) });
      const j = await r.json(); if (!r.ok) throw new Error(j.detail || r.statusText);
      w.remove(); pinta(j.texto || 'Hecho.', 'a'); H.push({ role: 'user', content: t }, { role: 'assistant', content: j.texto || 'Hecho.' }); guarda();
      if (j.cambios) { if (location.hash === '#ac') acLoad(); else route(); }
    } catch (er) { w.remove(); pinta(er.message, 'e'); }
    b.disabled = false; $('#as-t').focus();
  };
})();

/* ---------- Aviso al administrador: encargos recuperados en el TPV con el albarán ya validado ---------- */
async function avisosTpv() {
  let L; try { L = await api('/api/avisos/tpv_dobles'); } catch (_) { return; }
  document.querySelectorAll('.av-ban').forEach(x => x.remove());
  if (!L || !L.length) return;
  const b = document.createElement('button'); b.className = 'av-ban';
  b.innerHTML = `⚠️ ${L.length} encargo${L.length > 1 ? 's' : ''} recuperado${L.length > 1 ? 's' : ''} en el TPV con el albarán ya validado`;
  b.onclick = () => avisosVer(L); document.body.appendChild(b);
}
function avisosVer(L) {
  let m = document.getElementById('av-mod'); if (m) m.remove();
  m = document.createElement('div'); m.id = 'av-mod'; m.className = 'av-mod';
  m.innerHTML = `<div class="av-in"><button class="x" id="av-x">×</button><h3>⚠️ Encargos recuperados en el TPV con el albarán ya validado</h3>
    <p class="muted">El material salió dos veces del stock (albarán + ticket del TPV). Estos encargos se tenían que cobrar desde el panel (Mi tienda → Cobrar). Revisa también que el dinero haya entrado en la caja de la tienda que toca.</p>
    ${L.map(a => `<div class="av-c" data-p="${a.pos_id}"><div><b>${escH(a.ticket)}</b> · ${escH(a.tpv)} · ${escH(a.fecha.replace('T', ' '))} · <b>${eur(a.importe)}</b></div>
      <div class="muted">Cobrado en: ${a.pagos.map(p => `${escH(p.forma)} ${eur(p.importe)}`).join(' + ') || '—'}</div>
      ${a.pedidos.map(p => `<div>Pedido <b>${escH(p.nombre)}</b> · ${escH(p.cliente)} · almacén ${escH(p.almacen)} · albarán ${p.albaranes.map(x => `${escH(x.nombre)} (${fdate(x.fecha)})`).join(', ')}</div>`).join('')}
      <div class="av-b"><button class="ac-go" data-c="1">↩︎ Devolver al stock lo descontado de más</button><button class="btn" data-c="0">Ya está bien, quitar aviso</button></div></div>`).join('')}</div>`;
  document.body.appendChild(m);
  m.querySelector('#av-x').onclick = () => m.remove();
  m.onclick = e => { if (e.target === m) m.remove(); };
  m.querySelectorAll('[data-c]').forEach(x => x.onclick = async () => {
    const card = x.closest('.av-c'), corr = x.dataset.c === '1';
    if (corr && !confirm('¿Devolver al stock las unidades de los albaranes validados de este encargo?')) return;
    card.querySelectorAll('button').forEach(y => y.disabled = true);
    try { const r = await jpost('/api/avisos/tpv_dobles/resolver', { pos_id: +card.dataset.p, corregir: corr });
      card.innerHTML = `<div>✅ ${escH(r.mensaje)}</div>`; avisosTpv(); }
    catch (e) { alertBox(e.message); card.querySelectorAll('button').forEach(y => y.disabled = false); }
  });
}
