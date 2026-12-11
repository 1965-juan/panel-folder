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
    <td><a class="lnk" href="/api/albt/imprimir/${a.id}" target="_blank" rel="noopener">🖨 imprimir</a> <button class="lnk" data-mail="${a.pos_order_id}" data-n="${escH(a.numero)}">✉️ enviar</button>${a.estado === 'pendiente' ? ` <button class="lnk del" data-an="${a.id}">quitar</button>` : ''}</td></tr>`;
  B.innerHTML = `<h3>🧾 Albaranes de clientes con cuenta</h3>
    <p class="muted ti-ay"><b>Antes de cobrar:</b> pregunta «¿ticket o albarán?». Si es albarán, en el TPV elige el <b>cliente</b> y cobra normal (efectivo o tarjeta), o con <b>«Albarán»</b> si se lo lleva a su cuenta (solo clientes con crédito). No marques «Factura». Aparece aquí solo.<br>
    <b>Si el ticket ya está hecho</b> y luego te piden albarán: pulsa el botón y búscalo.</p>
    <button class="ac-go" id="alb-nuevo">➕ Pasar un ticket ya hecho a albarán</button>
    <div id="alb-paso" class="ti-paso" hidden></div>
    ${pend.length ? `<table class="co-t ti-t" style="margin-top:8px"><thead><tr><th>Albarán</th><th>Cliente</th><th>Fecha</th><th class="num">Importe</th><th>Pago</th><th></th><th></th></tr></thead><tbody>${pend.map(fila).join('')}</tbody></table>`
      : '<p class="muted">No hay albaranes pendientes de facturar.</p>'}
    ${hechos.length ? `<details><summary class="muted">Ya facturados (últimos)</summary><table class="co-t ti-t"><tbody>${hechos.map(fila).join('')}</tbody></table></details>` : ''}
    ${R.admin ? '<p><button class="lnk" id="alb-todas">📋 Administración: todos los pendientes de facturar (todas las tiendas)</button></p><div id="alb-adm"></div>' : ''}`;
  $('#alb-nuevo').onclick = albPaso;
  B.querySelectorAll('[data-mail]').forEach(b => b.onclick = async () => {
    const para = prompt(`Enviar el albarán ${b.dataset.n} al cliente por email (sale desde info@foldercastellon.es con el PDF).\n\nEmail del cliente:`, '');
    if (!para) return;
    try { const r = await jpost('/api/albaran/enviar', { pos_order_id: +b.dataset.mail, email: para }); alertBox(`✅ Enviado a ${r.para}`); } catch (e) { alertBox(e.message); }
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
