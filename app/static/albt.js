// Albaranes de tienda: ticket del TPV a nombre de un cliente, para facturarle después
let ALB = { ticket: null };

async function albOpen() {
  const B = $('#ti-alb'); if (!B) return;
  const t = TI ? TI.tienda : '';
  let R; try { R = await api(`/api/albt/lista?t=${t}`); } catch (e) { B.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  const pend = R.albaranes.filter(a => a.estado === 'pendiente');
  const hechos = R.albaranes.filter(a => a.estado !== 'pendiente' && a.estado !== 'anulado').slice(0, 10);
  const fila = a => `<tr><td><b>${escH(a.numero)}</b><br><small class="muted">${escH(a.ticket)}</small></td><td>${escH(a.cliente)}</td><td>${escH((a.fecha || '').slice(0, 16).replace('T', ' '))}</td>
    <td class="num">${eur(a.importe)}</td><td>${a.pagado ? '✅ pagado' : '🕒 a su cuenta'}</td><td>${a.estado === 'facturado' ? '🧾 ' + escH(a.factura || '') : ''}</td>
    <td><a class="lnk" href="/api/albt/imprimir/${a.id}" target="_blank" rel="noopener">🖨 imprimir</a> <button class="lnk" data-mail="${a.pos_order_id}" data-n="${escH(a.numero)}">✉️ enviar</button>${a.estado === 'pendiente' && a.pagado ? ` <button class="lnk" data-fa="${a.id}" data-n="${escH(a.numero)}">🧾 Factura ahora</button>` : ''}${a.factura_id ? ` <a class="lnk" href="/api/albt/factura_pdf/${a.factura_id}" target="_blank" rel="noopener">📄 factura PDF</a>` : ''}${a.estado === 'pendiente' ? ` <button class="lnk del" data-an="${a.id}">quitar</button>` : ''}</td></tr>`;
  B.innerHTML = `<h3>🧾 Albaranes de clientes con cuenta</h3>
    <p class="muted ti-ay"><b>Antes de cobrar:</b> pregunta «¿ticket o albarán?». Si es albarán, en el TPV elige el <b>cliente</b> y cobra normal (efectivo o tarjeta), o con <b>«Albarán»</b> si se lo lleva a su cuenta (solo clientes con crédito). Aparece aquí solo.<br>
    <b>¿Quiere la factura ya?</b> Si ha pagado, pulsa <b>«🧾 Factura ahora»</b> en su albarán de esta lista: sale la factura para imprimir o mandar por email. Si va a su cuenta, se le factura a final de mes.<br>
    <b>Si el ticket ya está hecho</b> y luego te piden albarán: pulsa el botón y búscalo.</p>
    <button class="ac-go" id="alb-nuevo">➕ Pasar un ticket ya hecho a albarán</button>
    <button class="btn ghost" id="alb-pagar">💶💳 Cobro rápido en efectivo o tarjeta (albarán, factura, señal o anticipo)</button>
    <div id="alb-pg" class="ti-paso" hidden><b>¿Quién paga y cuánto?</b> <small class="muted">No hace falta buscar nada: queda apuntado y contabilidad lo aplica.</small>
      <div style="display:grid;grid-template-columns:2fr 1fr;gap:8px;margin:8px 0"><input id="cb-cli" placeholder="Cliente (p. ej. Talleres Pérez)"><input id="cb-imp" inputmode="decimal" placeholder="Importe €"></div>
      <input id="cb-con" placeholder="Concepto (albarán de diciembre, factura de noviembre, señal o anticipo de un encargo…)" style="width:100%;margin-bottom:8px">
      <b>¿Cómo paga?</b>
      <div style="display:flex;gap:8px;margin:6px 0 8px"><button class="btn cb-f" data-f="efectivo" style="flex:1;padding:12px;font-size:1.05em">💶 EFECTIVO</button><button class="btn cb-f" data-f="tarjeta" style="flex:1;padding:12px;font-size:1.05em">💳 TARJETA</button></div>
      <button class="ac-go" id="cb-ok" style="width:100%" disabled>Elige efectivo o tarjeta</button>
      <p class="muted" style="margin:6px 0 0">En efectivo se apunta solo como <b>entrada de dinero en la caja</b> con este concepto. Con tarjeta, pásala por el datáfono como siempre.</p>
      <div id="alb-pl"></div></div>
    <div id="alb-paso" class="ti-paso" hidden></div>
    ${pend.length ? `<table class="co-t ti-t" style="margin-top:8px"><thead><tr><th>Albarán</th><th>Cliente</th><th>Fecha</th><th class="num">Importe</th><th>Pago</th><th></th><th></th></tr></thead><tbody>${pend.map(fila).join('')}</tbody></table>`
      : '<p class="muted">No hay albaranes pendientes de facturar.</p>'}
    ${hechos.length ? `<details><summary class="muted">Ya facturados (últimos)</summary><table class="co-t ti-t"><tbody>${hechos.map(fila).join('')}</tbody></table></details>` : ''}
    ${R.admin ? '<p><a class="lnk" href="#fmes">📋 Administración: facturar fin de mes (todas las tiendas)</a></p>' : ''}`;
  $('#alb-nuevo').onclick = albPaso;
  $('#alb-pagar').onclick = () => { const P = $('#alb-pg'); P.hidden = !P.hidden; if (!P.hidden) $('#alb-pq').focus(); };
  const cbLista = async () => {
    try { const r = await api(`/api/albt/cobros?t=${t}`); const hoy = new Date().toDateString();
      const l = r.cobros.filter(c => new Date(c.cuando * 1000).toDateString() === hoy);
      $('#alb-pl').innerHTML = l.length ? `<h4 style="margin:10px 0 4px">Cobrados hoy</h4><table class="co-t ti-t"><tbody>${l.map(c => `<tr><td>${new Date(c.cuando * 1000).toLocaleTimeString('es-ES', { hour: '2-digit', minute: '2-digit' })}</td>
        <td><b>${escH(c.cliente)}</b><br><small class="muted">${escH(c.concepto || '')}</small></td><td class="num">${eur(c.importe)}</td><td>${c.forma === 'tarjeta' ? '💳 Tarjeta' : '💶 Efectivo'}</td></tr>`).join('')}</tbody></table>` : '';
    } catch (e) { }
  };
  $('#alb-pagar').onclick = () => { const P = $('#alb-pg'); P.hidden = !P.hidden; if (!P.hidden) { $('#cb-cli').focus(); cbLista(); } };
  let CB_F = '';
  const cbF = f => { CB_F = f; $('#alb-pg').querySelectorAll('.cb-f').forEach(x => { const on = x.dataset.f === f; x.style.background = on ? (f === 'tarjeta' ? '#1a73e8' : '#188038') : ''; x.style.color = on ? '#fff' : ''; x.style.borderColor = on ? 'transparent' : ''; });
    const ok = $('#cb-ok'); ok.disabled = !f; ok.dataset.cb = f; ok.textContent = f === 'tarjeta' ? '💳 Apuntar cobro con TARJETA' : f === 'efectivo' ? '💶 Apuntar cobro en EFECTIVO' : 'Elige efectivo o tarjeta'; };
  $('#alb-pg').querySelectorAll('.cb-f').forEach(x => x.onclick = () => cbF(x.dataset.f));
  [$('#cb-ok')].forEach(b => b.onclick = async () => {
    if (!CB_F) return alertBox('Elige si paga en efectivo o con tarjeta');
    const cliente = $('#cb-cli').value.trim(), importe = $('#cb-imp').value.trim().replace(',', '.');
    if (!cliente || !(parseFloat(importe) > 0)) return alertBox('Pon el cliente y el importe');
    b.disabled = true;
    try { await jpost('/api/albt/cobro_libre', { t, cliente, importe, forma: CB_F, concepto: $('#cb-con').value.trim() });
      alertBox(`✅ Apuntado: ${cliente} · ${eur(parseFloat(importe))} ${CB_F === 'tarjeta' ? 'con tarjeta' : 'en efectivo (entrada en caja)'}`);
      $('#cb-cli').value = ''; $('#cb-imp').value = ''; $('#cb-con').value = ''; cbF(''); cbLista(); }
    catch (e) { alertBox(e.message); }
    b.disabled = !CB_F;
  });
  B.querySelectorAll('[data-mail]').forEach(b => b.onclick = async () => {
    const para = prompt(`Enviar el albarán ${b.dataset.n} al cliente por email (sale desde info@foldercastellon.es con el PDF).\n\nEmail del cliente:`, '');
    if (!para) return;
    try { const r = await jpost('/api/albaran/enviar', { pos_order_id: +b.dataset.mail, email: para }); alertBox(`✅ Enviado a ${r.para}`); } catch (e) { alertBox(e.message); }
  });
  B.querySelectorAll('[data-fa]').forEach(b => b.onclick = async () => {
    if (!confirm(`¿Hacer ahora la factura del albarán ${b.dataset.n}? Sale a nombre del cliente y ya cobrada.`)) return;
    b.disabled = true; b.textContent = 'Facturando…';
    try { const r = await jpost('/api/albt/factura_ahora', { id: +b.dataset.fa, t });
      alertBox(`✅ Factura ${r.factura} hecha. Pulsa «📄 factura PDF» para imprimirla, o «✉️ enviar» para mandársela.`); albOpen(); }
    catch (e) { alertBox(e.message); b.disabled = false; b.textContent = '🧾 Factura ahora'; }
  });
  B.querySelectorAll('[data-an]').forEach(b => b.onclick = async () => {
    if (!confirm('¿Quitar este albarán? El ticket se queda como ticket normal.')) return;
    try { await jpost('/api/albt/anular', { id: +b.dataset.an, t }); albOpen(); } catch (e) { alertBox(e.message); }
  });
  const bt = $('#alb-todas'); if (bt) bt.onclick = albAdmin;
}

function albPaso() {
  const P = $('#alb-paso'); P.hidden = false; ALB.ticket = null;
  P.innerHTML = `<b>1) Busca el ticket</b> <small class="muted">(nº de ticket o importe; salen los de los últimos 3 días)</small>
    <div class="ti-bus"><input id="alb-tq" type="search" placeholder="Ej. 000183 o 12,50" autocomplete="off"></div><div id="alb-tl"></div>
    <div id="alb-c" hidden><b>2) Busca el cliente</b><div class="ti-bus"><input id="alb-cq" type="search" placeholder="Nombre, NIF o código del cliente" autocomplete="off"></div><div id="alb-cl"></div></div>
    <button class="lnk" id="alb-x">Cancelar</button><div id="alb-res"></div>`;
  $('#alb-x').onclick = () => { P.hidden = true; };
  const carga = async q => {
    const box = $('#alb-tl'); box.innerHTML = '<p class="muted">Buscando…</p>';
    try {
      const r = await api(`/api/albt/tickets?t=${TI.tienda}&q=${encodeURIComponent(q || '')}`);
      box.innerHTML = r.length ? `<table class="co-t ti-t"><tbody>${r.map(o => `<tr><td><b>${escH(o.ticket)}</b></td><td>${escH(o.fecha)}</td><td class="num">${eur(o.importe)}</td>
        <td>${o.cuenta ? '🕒 a su cuenta' : escH(o.formas || '')}</td><td>${escH(o.cliente || '')}</td>
        <td>${o.albaran ? `<small class="muted">ya es ${escH(o.albaran)}</small>` : `<button class="btn" data-tk="${o.id}">Elegir</button>`}</td></tr>`).join('')}</tbody></table>`
        : '<p class="muted">No encuentro tickets sin facturar con eso.</p>';
      box.querySelectorAll('[data-tk]').forEach(b => b.onclick = () => {
        ALB.ticket = r.find(o => o.id === +b.dataset.tk);
        box.innerHTML = `<p>✔ Ticket <b>${escH(ALB.ticket.ticket)}</b> · ${eur(ALB.ticket.importe)} · ${ALB.ticket.cuenta ? 'a su cuenta' : 'pagado (' + escH(ALB.ticket.formas) + ')'}</p>`;
        $('#alb-tq').parentNode.hidden = true; $('#alb-c').hidden = false; $('#alb-cq').focus();
      });
    } catch (e) { box.innerHTML = `<p class="err">${escH(e.message)}</p>`; }
  };
  let tt; $('#alb-tq').oninput = e => { clearTimeout(tt); tt = setTimeout(() => carga(e.target.value.trim()), 350); };
  carga('');
  let tc; $('#alb-cq').oninput = e => { clearTimeout(tc); const q = e.target.value.trim(); tc = setTimeout(async () => {
    const box = $('#alb-cl'); if (q.length < 2) { box.innerHTML = ''; return; }
    try {
      const r = await api(`/api/albt/clientes?q=${encodeURIComponent(q)}`);
      box.innerHTML = r.length ? `<table class="co-t ti-t"><tbody>${r.map(c => `<tr><td><b>${escH(c.nombre)}</b> <small class="muted">${escH(c.nif)}</small></td>
        <td>${c.credito ? '💳 ' + escH(c.plazo) : '<span class="muted">contado</span>'}</td><td><button class="btn" data-cl="${c.id}">Hacer albarán</button></td></tr>`).join('')}</tbody></table>`
        : '<p class="muted">No encuentro ese cliente. Si es nuevo, hay que darlo de alta primero.</p>';
      box.querySelectorAll('[data-cl]').forEach(b => b.onclick = async () => {
        const c = r.find(x => x.id === +b.dataset.cl);
        if (ALB.ticket.cuenta && !c.credito) return alertBox(`${c.nombre} no tiene crédito: no se le puede dejar a su cuenta.`);
        b.disabled = true;
        try {
          const x = await jpost('/api/albt/crear', { t: TI.tienda, pos_order_id: ALB.ticket.id, partner_id: c.id });
          $('#alb-paso').innerHTML = `✅ <b>Albarán ${escH(x.numero)}</b> a nombre de ${escH(x.cliente)} (${x.pagado ? 'pagado' : 'a su cuenta'}).
            <a class="lnk" href="/api/albt/imprimir/${x.id}" target="_blank" rel="noopener">🖨 Imprimir albarán</a>`;
          window.open(`/api/albt/imprimir/${x.id}`, '_blank');
          setTimeout(albOpen, 1500);
        } catch (e) { b.disabled = false; alertBox(e.message); }
      });
    } catch (e) { box.innerHTML = `<p class="err">${escH(e.message)}</p>`; }
  }, 350); };
}

async function albAdmin() {
  const B = $('#alb-adm'); B.innerHTML = '<p class="muted">Cargando…</p>';
  let R; try { R = await api('/api/albt/lista?todas=1'); } catch (e) { B.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  const por = {};
  R.albaranes.forEach(a => (por[a.cliente] = por[a.cliente] || []).push(a));
  const TN = { T1: 'Tienda 1', T2: 'Tienda 2', T3: 'Logipaper', AC: 'Almacén' };
  B.innerHTML = Object.keys(por).length ? Object.entries(por).map(([cli, as]) => `<div class="ti-card"><div class="ti-h"><b>${escH(cli)}</b> · ${as.length} albarán/es · ${eur(as.reduce((s, a) => s + a.importe, 0))}
      <span class="muted">(pendiente de pago ${eur(as.filter(a => !a.pagado).reduce((s, a) => s + a.importe, 0))})</span></div>
    <table class="co-t ti-t"><tbody>${as.map(a => `<tr><td><input type="checkbox" class="alb-ck" value="${a.id}"></td><td><b>${escH(a.numero)}</b> <small class="muted">${escH(a.ticket)}</small></td>
      <td>${TN[a.tienda] || a.tienda}</td><td>${escH(a.fecha.slice(0, 10))}</td><td class="num">${eur(a.importe)}</td><td>${a.pagado ? '✅ pagado' : '🕒 a su cuenta'}</td>
      <td><a class="lnk" href="/api/albt/imprimir/${a.id}" target="_blank" rel="noopener">ver</a></td></tr>`).join('')}</tbody></table></div>`).join('') +
    `<p><input id="alb-fn" placeholder="Nº de factura" style="width:180px"> <button class="btn" id="alb-mf">Marcar los elegidos como facturados</button></p>`
    : '<p class="muted">No hay albaranes de tienda pendientes de facturar.</p>';
  const mf = $('#alb-mf'); if (mf) mf.onclick = async () => {
    const ids = [...B.querySelectorAll('.alb-ck:checked')].map(i => +i.value), f = $('#alb-fn').value.trim();
    if (!ids.length || !f) return alertBox('Elige los albaranes y pon el número de factura');
    try { await jpost('/api/albt/facturado', { ids, factura: f }); albOpen(); } catch (e) { alertBox(e.message); }
  };
}

/* ---------- Facturar fin de mes: por cliente, tickets de tienda pasados a albarán + albaranes de pedidos ---------- */
let FM = { emp: 1 };
async function fmCobros() {   // cobros libres en tiendas pendientes de aplicar (Mayte)
  const box = $('#fm-cb'); if (!box) return;
  let r; try { r = await api('/api/albt/cobros'); } catch (e) { return; }
  if (!r.admin) return;
  const TN = { T1: 'Tienda 1', T2: 'Tienda 2', T3: 'Logipaper', AC: 'Almacén' };
  const p = r.cobros.filter(c => c.estado === 'pendiente');
  box.innerHTML = `<div class="card" style="padding:12px;margin-bottom:12px;border-left:5px solid #f39200"><b>💶 Cobros en tiendas por aplicar (${p.length})</b>
    <span class="muted">· lo que han cobrado las tiendas de albaranes o facturas atrasadas, con su concepto. Aplícalo a su factura y márcalo.</span>
    ${p.length ? `<table class="co-t" style="margin-top:6px"><tbody>${p.map(c => `<tr><td>${fdate(new Date(c.cuando * 1000).toISOString().slice(0, 10))}</td><td>${TN[c.tienda] || c.tienda}</td>
      <td><b>${escH(c.cliente)}</b><br><small class="muted">${escH(c.concepto || '')}</small></td><td class="num"><b>${eur(c.importe)}</b></td><td>${c.forma === 'tarjeta' ? '💳 tarjeta' : '💶 efectivo'}</td>
      <td><button class="btn" data-cbap="${c.id}">✔ Aplicado</button></td></tr>`).join('')}</tbody></table>` : '<p class="muted" style="margin:6px 0 0">Nada pendiente.</p>'}</div>`;
  box.querySelectorAll('[data-cbap]').forEach(b => b.onclick = async () => {
    const nota = prompt('¿A qué factura o albarán lo has aplicado? (opcional)', ''); if (nota === null) return;
    try { await jpost(`/api/albt/cobros/${b.dataset.cbap}/aplicado`, { nota }); fmCobros(); } catch (e) { alertBox(e.message); }
  });
}
async function fmOpen() {
  const B = $('#fm'); B.innerHTML = '<p class="muted">Cargando…</p>';
  let L; try { L = await api('/api/albt/fmes?empresa=' + FM.emp); } catch (e) { B.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  B.innerHTML = `<div id="fm-cb"></div><details id="fm-ci" class="card" style="padding:10px 14px;margin:8px 0;border-left:5px solid #b45309"><summary><b>🗂 Tickets antiguos sin facturar (cierre de año)</b> <span class="muted">· los que se retiraron de tienda a cuenta antes del 9/12</span></summary><div id="fm-ci-b"><p class="muted">Cargando…</p></div></details><div class="tb-barra"><select id="fm-emp"><option value="1" ${FM.emp === 1 ? 'selected' : ''}>Distriplus</option><option value="4" ${FM.emp === 4 ? 'selected' : ''}>Logipaper</option></select>
      <input id="fm-q" type="search" placeholder="Otro cliente (nombre o NIF): ver lo que tiene pendiente" autocomplete="off" style="flex:1"></div><div id="fm-sug"></div>
    <p class="muted">Clientes con <b>tickets de tienda pasados a albarán</b> sin facturar. Al abrir uno salen también sus <b>pedidos con albarán</b> sin facturar: marca lo que quieras y sale <b>una sola factura</b>. Lo cobrado en tienda sale ya cobrado; lo que iba a su cuenta queda pendiente. La venta y el IVA no se duplican.</p>
    ${L.length ? `<table class="co-t"><thead><tr><th>Cliente</th><th class="num">Albaranes</th><th class="num">A su cuenta</th><th class="num">Pagado en tienda</th><th class="num">Total</th><th>Desde</th></tr></thead><tbody>
      ${L.map(x => `<tr class="fm-c" data-p="${x.partner_id}" style="cursor:pointer"><td><b>${escH(x.cliente)}</b></td><td class="num">${x.n}</td><td class="num">${eur(x.a_cuenta)}</td><td class="num">${eur(x.pagado)}</td><td class="num"><b>${eur(x.total)}</b></td><td>${fdate(x.desde.slice(0, 10))}</td></tr>`).join('')}</tbody></table>`
      : '<p class="empty">No hay albaranes de tienda pendientes en esta empresa.</p>'}<div id="fm-d"></div>`;
  $('#fm-emp').onchange = e => { FM.emp = +e.target.value; fmOpen(); };
  $('#fm-ci').addEventListener('toggle', e => { if (e.target.open) ciOpen(); });
  fmCobros();
  B.querySelectorAll('.fm-c').forEach(r => r.onclick = () => { FM.fe = FM.emp; fmCliente(+r.dataset.p); });
  let tm; $('#fm-q').oninput = e => { clearTimeout(tm); tm = setTimeout(async () => { const q = e.target.value.trim(); if (q.length < 2) return $('#fm-sug').innerHTML = '';
    const r = await api('/api/albt/clientes?q=' + encodeURIComponent(q)).catch(() => []);
    $('#fm-sug').innerHTML = r.map(c => `<button class="lnk" data-p="${c.id}">${escH(c.nombre)}</button>`).join(' · ') || '<small class="muted">Nada</small>';
    $('#fm-sug').querySelectorAll('[data-p]').forEach(b => b.onclick = () => fmCliente(+b.dataset.p)); }, 300); };
}
async function fmCliente(pid, fe) {
  FM.fe = fe || FM.fe || FM.emp; FM.pid = pid;
  const D = $('#fm-d'); D.innerHTML = '<p class="muted">Mirando lo pendiente del cliente…</p>'; D.scrollIntoView({ behavior: 'smooth' });
  let d; try { d = await api(`/api/albt/fmes/${pid}?empresa=${FM.emp}&factura_empresa=${FM.fe}`); } catch (e) { D.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  const TN = { T1: 'Tienda 1', T2: 'Tienda 2', T3: 'Logipaper', AC: 'Almacén' };
  D.innerHTML = `<div class="card" style="padding:14px;margin-top:14px;border-left:5px solid #5B2D82">
    <div style="font-size:17px"><b>${escH(d.cliente)}</b> <small class="muted">${escH(d.nif)} · factura de ${escH(d.empresa_n)}</small></div>
    <h4 style="margin:10px 0 4px">🧾 Tickets de tienda (albaranes)</h4>
    ${d.albaranes_tienda.length ? `<table class="co-t"><tbody>${d.albaranes_tienda.map(a => `<tr><td><input type="checkbox" class="fm-a" value="${a.id}" data-i="${a.importe}" checked></td><td><b>${escH(a.numero)}</b> <small class="muted">${escH(a.ticket)}</small></td>
      <td>${TN[a.tienda] || a.tienda}</td><td>${fdate(a.fecha.slice(0, 10))}</td><td class="num">${eur(a.importe)}</td><td>${a.pagado ? '✅ pagado' : '🕒 a su cuenta'}</td>
      <td><a class="lnk" href="/api/albt/imprimir/${a.id}" target="_blank" rel="noopener">ver</a></td></tr>`).join('')}</tbody></table>` : '<p class="muted">Ninguno.</p>'}
    <h4 style="margin:10px 0 4px">📦 Pedidos con albarán sin facturar</h4>
    ${d.pedidos.length ? `<table class="co-t"><tbody>${d.pedidos.map(p => `<tr><td><input type="checkbox" class="fm-p" value="${p.id}" data-i="${p.total}"></td><td><b>${escH(p.ref)}</b> ${p.su_ref ? `<small class="muted">su ref. ${escH(p.su_ref)}</small>` : ''}</td>
      <td>${fdate(p.fecha)}</td><td>${escH(p.albaranes.join(', '))}</td><td class="num">${eur(p.total)}</td></tr>`).join('')}</tbody></table>` : '<p class="muted">Ninguno.</p>'}
    <div style="margin-top:10px;display:flex;gap:8px;align-items:center;flex-wrap:wrap">Factura de <select id="fm-fe">${[[1, 'Distriplus'], [4, 'Logipaper'], [5, 'Ingraf']].map(([k, n]) => `<option value="${k}" ${FM.fe === k ? 'selected' : ''}>${n}</option>`).join('')}</select>
      ${FM.fe !== FM.emp ? '<small class="muted">(los tickets van al cruce de fin de mes entre empresas)</small>' : ''}<input id="fm-ref" placeholder="Su referencia / ORD (opcional)" style="width:240px">
      <b id="fm-tot"></b><button class="ac-go" id="fm-go">🧾 Hacer la factura</button></div><div id="fm-res"></div></div>`;
  const tot = () => { const s = [...D.querySelectorAll('.fm-a:checked,.fm-p:checked')].reduce((a, x) => a + +x.dataset.i, 0); $('#fm-tot').textContent = 'Total ' + eur(s); };
  D.querySelectorAll('input[type=checkbox]').forEach(x => x.onchange = tot); tot();
  $('#fm-fe').onchange = e => fmCliente(pid, +e.target.value);
  $('#fm-go').onclick = async () => {
    const albaranes = [...D.querySelectorAll('.fm-a:checked')].map(x => +x.value), pedidos = [...D.querySelectorAll('.fm-p:checked')].map(x => +x.value);
    if (!albaranes.length && !pedidos.length) return alertBox('Marca algo para facturar');
    const fen = { 1: 'Distriplus', 4: 'Logipaper', 5: 'Ingraf' }[FM.fe];
    if (!confirm(`¿Hacer una factura de ${fen} a ${d.cliente} por ${$('#fm-tot').textContent.replace('Total ', '')}?`)) return;
    const bt = $('#fm-go'); bt.disabled = true; bt.textContent = 'Facturando…';
    try { const r = await jpost('/api/albt/fmes/facturar', { partner_id: pid, empresa: FM.emp, factura_empresa: FM.fe, albaranes, pedidos, ref: $('#fm-ref').value });
      $('#fm-res').innerHTML = `<p class="pc-aviso">✅ Factura <b>${escH(r.factura)}</b> hecha por ${eur(r.total)}. <a class="lnk" href="/api/albt/factura_pdf/${r.factura_id}" target="_blank" rel="noopener">📄 Ver PDF</a> · <a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/action-account.action_move_out_invoice_type/${r.factura_id}">abrir en Odoo</a> · para enviarla, desde Ventas › Facturas como siempre.</p>`;
      bt.textContent = '✓ Hecha'; setTimeout(fmOpen, 4000); }
    catch (e) { alertBox(e.message); bt.disabled = false; bt.textContent = '🧾 Hacer la factura'; }
  };
}


// ── Cierre de año: tickets antiguos «a su cuenta» recuperados ──
const CI_EMP = { 1: 'Distriplus', 4: 'Logipaper', 5: 'Ingraf' };
async function ciOpen() {
  const B = $('#fm-ci-b'); B.innerHTML = '<p class="muted">Cargando…</p>';
  let L; try { L = await api('/api/albt/cierre'); } catch (e) { B.innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  const pend = L.filter(x => x.pendientes), hechas = L.filter(x => x.facturas.length);
  const fe = (localStorage.ci_fecha || '2026-11-30');
  B.innerHTML = `<p class="muted" style="margin:6px 0">Marca los clientes, elige <b>con qué empresa</b> se factura cada uno (sale la de su última factura) y la <b>fecha</b>. Cada cliente lleva <b>una factura</b> con todos sus tickets (número de ticket y lo que llevaba). Después, «✉️ Enviar con carta» le manda la factura con la explicación.</p>
    <div class="tb-barra"><label>Fecha de factura <input type="date" id="ci-f" value="${fe}"></label><label><input type="checkbox" id="ci-all"> marcar todos</label>
      <button class="ac-go" id="ci-go">🧾 Facturar marcados</button><span id="ci-st" class="muted"></span></div>
    ${pend.length ? `<table class="co-t"><thead><tr><th></th><th>Cliente</th><th class="num">Tickets</th><th class="num">Importe</th><th>Fechas</th><th>Factura con</th><th>Email</th></tr></thead><tbody>
      ${pend.map((x, i) => `<tr><td><input type="checkbox" class="ci-c" data-i="${i}"></td><td><b>${escH(x.cliente)}</b></td><td class="num">${x.pendientes}${x.ya ? ` <small class="muted" title="Tickets que ya estaban en una factura de Odoo">(+${x.ya} ya facturados)</small>` : ''}</td><td class="num">${eur(x.imp_pend)}</td>
        <td><small>${(x.min_pend || '').slice(0, 10)} → ${(x.hasta || '').slice(0, 10)}</small>${(x.min_pend || '') < '2026-11-01' ? ' <small style="color:#b45309">antiguo</small>' : ''}</td>
        <td><select class="ci-e" data-i="${i}">${[1, 4, 5].map(e => `<option value="${e}" ${e === x.sugerida ? 'selected' : ''}>${CI_EMP[e]}${e === x.sugerida ? ' (última)' : ''}</option>`).join('')}</select></td>
        <td><small>${x.email ? escH(x.email) : '<span style="color:#b00020">sin email</span>'}</small></td></tr>`).join('')}</tbody></table>` : '<p class="empty">No quedan tickets antiguos por facturar.</p>'}
    ${hechas.length ? `<h4 style="margin:14px 0 4px">Ya facturados</h4><div class="tb-barra"><button class="btn" id="ci-envall">✉️ Enviar todas las no enviadas (normal o con carta según tengan tickets antiguos)</button></div>
      <table class="co-t"><thead><tr><th>Cliente</th><th>Factura</th><th class="num">Total</th><th>Email</th><th></th></tr></thead><tbody>
      ${hechas.flatMap(x => x.facturas.map(f => `<tr><td>${escH(x.cliente)}</td><td><b>${escH(f.nombre)}</b> <small class="muted">${CI_EMP[f.empresa] || ''}</small></td><td class="num">${f.total != null ? eur(f.total) : ''}</td>
        <td><small>${escH(x.email || '—')}</small></td><td>${f.enviada ? '✅ enviada' : (x.email ? `<button class="lnk ci-env" data-c="0" data-f="${f.id}" data-e="${f.empresa}">✉️ Normal</button> · <button class="lnk ci-env" data-c="1" data-f="${f.id}" data-e="${f.empresa}">📜 Con carta</button> ${(f.desde || '') < '2026-11-01' ? '<small style="color:#b45309">tiene tickets antiguos → mejor con carta</small>' : '<small class="muted">solo nov/dic → normal</small>'}` : '<small style="color:#b00020">sin email</small>')}</td></tr>`)).join('')}</tbody></table>` : ''}`;
  $('#ci-f').onchange = e => { try { localStorage.ci_fecha = e.target.value; } catch (_) {} };
  if ($('#ci-all')) $('#ci-all').onchange = e => B.querySelectorAll('.ci-c').forEach(c => c.checked = e.target.checked);
  $('#ci-go').onclick = async () => {
    const sel = [...B.querySelectorAll('.ci-c:checked')].map(c => +c.dataset.i); if (!sel.length) return alertBox('Marca algún cliente');
    const fecha = $('#ci-f').value; if (!confirm(`¿Facturar ${sel.length} cliente(s) con fecha ${fecha.split('-').reverse().join('/')}?`)) return;
    $('#ci-go').disabled = true; const st = $('#ci-st'), mal = []; let n = 0;
    for (const i of sel) { const x = pend[i], emp = +B.querySelector(`.ci-e[data-i="${i}"]`).value; st.textContent = `Facturando ${++n}/${sel.length}: ${x.cliente}…`;
      try { await jpost('/api/albt/cierre/facturar', { partner_id: x.partner_id, empresa: emp, fecha, ids: x.ids }); } catch (e) { mal.push(`${x.cliente}: ${e.message}`); } }
    if (mal.length) alertBox('No se han podido facturar:\n' + mal.join('\n'));
    ciOpen();
  };
  const envia = async b => { b.disabled = true; try { const r = await jpost('/api/albt/cierre/enviar', { factura_id: +b.dataset.f, empresa: +b.dataset.e, carta: b.dataset.c === '1' }); b.parentElement.innerHTML = '✅ enviada a ' + escH(r.para); } catch (e) { b.disabled = false; alertBox(e.message); } };
  B.querySelectorAll('.ci-env').forEach(b => b.onclick = () => envia(b));
  if ($('#ci-envall')) $('#ci-envall').onclick = async () => { const bs = [...B.querySelectorAll('tr')].map(tr => { const bb = tr.querySelectorAll('.ci-env'); if (!bb.length) return null; return /antiguos/.test(tr.textContent) ? bb[1] : bb[0]; }).filter(Boolean); if (!bs.length) return alertBox('No hay ninguna pendiente de enviar');
    if (!confirm(`¿Enviar ${bs.length} factura(s)? Las que tienen tickets antiguos van con la carta y el resto normal.`)) return; for (const b of bs) await envia(b); };
}
