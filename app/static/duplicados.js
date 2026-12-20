// Artículos duplicados: revisar pares de fichas que son el mismo artículo y juntarlos (o decir que no lo son)
let DU = null, DU_F = 'todos', DU_ST = true, DU_T = null;
const DU_TIPOS = { barras: '🔴 Mismo código de barras', nombre: '🟠 Mismo nombre', parecido: '🟡 Nombre parecido' };
async function duOpen() {
  clearTimeout(DU_T);
  $('#du-l').innerHTML = '<p class="muted">Cargando…</p>';
  try { DU = await api('/api/duplicados'); } catch (e) { $('#du-l').innerHTML = `<p class="err">${escH(e.message)}</p>`; return; }
  if (DU.calculando && !(DU.pares || []).length) {
    $('#du-top').innerHTML = '';
    $('#du-l').innerHTML = '<p class="muted">⏳ Buscando duplicados entre todos los artículos (tarda un par de minutos la primera vez)…</p>';
    DU_T = setTimeout(() => { if (location.hash.startsWith('#duplicados')) duOpen(); }, 8000);
    return;
  }
  duPinta();
}
function duPinta() {
  const P = DU.grupos || [];
  const stk = p => p.fichas.some(f => f.stock);
  const cnt = k => P.filter(p => (k === 'todos' || p.tipo === k) && (!DU_ST || stk(p))).length;
  $('#du-top').innerHTML = [['todos', 'Todos'], ['barras', DU_TIPOS.barras], ['nombre', DU_TIPOS.nombre], ['parecido', DU_TIPOS.parecido]]
    .map(([k, t]) => `<button class="chip${DU_F === k ? ' on' : ''}" data-f="${k}" style="padding:4px 10px;border-radius:14px;border:1px solid #cfc9bd;cursor:pointer;background:${DU_F === k ? '#4c1d70;color:#fff' : '#fff'}">${t} (${cnt(k)})</button>`).join('')
    + `<label style="margin-left:6px"><input type="checkbox" id="du-st" ${DU_ST ? 'checked' : ''}> solo con stock</label>
       <input id="du-q" type="search" placeholder="Buscar…" style="width:180px">
       <span class="muted" style="margin-left:auto;font-size:.85em">${DU.juntados ? `✅ ${DU.juntados} juntados` : ''}${DU.no_son ? ` · ${DU.no_son} no lo eran` : ''}
       ${DU.calculado ? ` · revisado el ${new Date(DU.calculado * 1000).toLocaleString('es-ES', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })}` : ''}</span>
       <button class="lnk" id="du-rec">${DU.calculando ? '⏳ buscando…' : '🔄 Volver a buscar'}</button>`;
  $('#du-top').querySelectorAll('[data-f]').forEach(b => b.onclick = () => { DU_F = b.dataset.f; duPinta(); });
  $('#du-st').onchange = e => { DU_ST = e.target.checked; duPinta(); };
  $('#du-rec').onclick = async () => { try { await jpost('/api/duplicados/recalcular', {}); alertBox('Buscando de nuevo; tarda un par de minutos.'); DU_T = setTimeout(duOpen, 60000); } catch (e) { alertBox(e.message); } };
  let t; $('#du-q').oninput = e => { clearTimeout(t); t = setTimeout(() => duLista(e.target.value), 250); };
  duLista(''); duCola();
}
function duQuitarFicha(id) {   // la ficha ya no existe (juntada): fuera de todos los grupos
  (DU.grupos || []).forEach(g => { g.fichas = g.fichas.filter(f => f.id !== id); g.pares = g.pares.filter(p => !p.includes(id)); });
  DU.grupos = (DU.grupos || []).filter(g => g.fichas.length > 1);
}
function duLista(q) {
  q = (q || '').toLowerCase();
  const P = (DU.grupos || []).filter(p => (DU_F === 'todos' || p.tipo === DU_F) && (!DU_ST || p.fichas.some(f => f.stock))
    && (!q || p.fichas.some(f => (f.nombre + ' ' + f.ref + ' ' + f.barras.join(' ')).toLowerCase().includes(q))));
  const eur = n => (+n || 0).toLocaleString('es-ES', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + ' €';
  const folder = r => /^\d{7}$|^\d{9}$/.test(r || '');
  $('#du-l').innerHTML = (P.length ? '' : '<p class="muted">No queda nada con este filtro. 👍</p>') + P.slice(0, 150).map((p, gi) => {
    const pr = p.fichas.map(f => +f.precio).filter(x => x > 0), dif = pr.length > 1 && Math.max(...pr) / Math.min(...pr) > 1.5;
    const gk = p.fichas.map(f => f.id).join('-');
    const ficha = f => `<div class="du-f" data-id="${f.id}" style="flex:1;min-width:260px;max-width:100%;border:1px solid ${f.id === p.sugerida ? '#1e8e3e' : '#e4e1da'};border-radius:10px;padding:8px 10px;background:#fff">
      <label style="cursor:pointer"><input type="radio" name="du-${gk}" value="${f.id}" ${f.id === p.sugerida ? 'checked' : ''}> <b>Me quedo con esta</b></label>
      <label class="du-jl" style="margin-left:10px;cursor:pointer;${f.id === p.sugerida ? 'display:none' : ''}"><input type="checkbox" class="du-j" value="${f.id}" checked> juntar en la elegida</label>
      ${p.fichas.length > 2 ? `<button class="lnk du-no1" data-id="${f.id}" style="float:right;font-size:.8em">✋ esta no es</button>` : ''}
      <div style="margin-top:4px;font-weight:600">${f.ref ? `[${escH(f.ref)}] ` : '<span style="color:#b00020">sin ref.</span> '}${escH(f.nombre)}${folder(f.ref) ? ' <span style="background:#e6f4ea;color:#1e6b34;border-radius:6px;padding:0 6px;font-size:.8em">ref. Folder</span>' : ''}</div>
      <div class="muted" style="font-size:.88em">Stock <b style="color:#222">${+f.stock || 0}</b> · Venta <b style="color:#222">${eur(f.precio)}</b> · Coste ${eur(f.coste)}</div>
      <div class="muted" style="font-size:.8em">${f.barras.length ? '▮▮ ' + f.barras.map(escH).join(' · ') : 'sin código de barras'}
       · <a class="lnk" target="_blank" rel="noopener" href="${ODOO}/odoo/product.product/${f.id}">abrir</a></div></div>`;
    return `<div class="du-p" data-g="${gk}" style="border:1px solid #e4e1da;border-radius:12px;padding:10px 12px;margin:8px 0;background:#faf9fc">
      <div style="font-size:.85em;margin-bottom:6px"><b>${DU_TIPOS[p.tipo]}</b>${p.tipo === 'parecido' ? ` (${Math.round(p.sim * 100)}%)` : ''}${p.fichas.length > 2 ? ` · <b>${p.fichas.length} fichas</b>` : ''}
       ${dif ? ' · <b style="color:#b00020">⚠️ Precios muy distintos: ¿una es la caja y otra la unidad? Si es así, NO es duplicado.</b>' : ''}</div>
      <div style="display:flex;gap:10px;flex-wrap:wrap">${p.fichas.map(ficha).join('')}</div>
      <div style="display:flex;gap:8px;margin-top:8px"><button class="btn" data-x="juntar">🔗 Juntar</button><button class="btn ghost" data-x="no">✋ No ${p.fichas.length > 2 ? 'son duplicados' : 'es duplicado'}</button>
      <button class="btn ghost" data-x="del" style="margin-left:auto;background:#fff;color:#b00020;border:1px solid #e3a5ad">🗑 Eliminar las marcadas (esta noche, ${escH(DU.hora_noche || '20:30')})</button></div></div>`;
  }).join('') + (P.length > 150 ? `<p class="muted">… y ${P.length - 150} más. Ve juntando y salen los siguientes.</p>` : '');
  const nom = f => (f.ref ? '[' + f.ref + '] ' : '') + f.nombre;
  $('#du-l').querySelectorAll('.du-p').forEach(card => {
    const g = DU.grupos.find(x => x.fichas.map(f => f.id).join('-') === card.dataset.g);
    const sel = () => {
      const queda = +card.querySelector('input[type=radio]:checked').value;
      const quitas = [...card.querySelectorAll('.du-j:checked')].map(i => +i.value).filter(id => id !== queda);
      return { queda, quitas, fq: g.fichas.find(f => f.id === queda), fx: g.fichas.filter(f => quitas.includes(f.id)) };
    };
    card.querySelectorAll('input[type=radio]').forEach(r => r.onchange = () => card.querySelectorAll('.du-f').forEach(d => {
      const yo = +d.dataset.id === +r.value; d.style.borderColor = yo ? '#1e8e3e' : '#e4e1da'; d.querySelector('.du-jl').style.display = yo ? 'none' : '';
    }));
    card.querySelectorAll('.du-no1').forEach(b => b.onclick = async () => {
      const id = +b.dataset.id;
      try { await jpost('/api/duplicados/no_es', { pares: g.fichas.filter(f => f.id !== id).map(f => [id, f.id]) });
        g.fichas = g.fichas.filter(f => f.id !== id); g.pares = g.pares.filter(p => !p.includes(id)); DU.no_son = (DU.no_son || 0) + 1;
        if (g.fichas.length < 2) DU.grupos = DU.grupos.filter(x => x !== g);
        duLista($('#du-q').value); } catch (e) { alertBox(e.message); }
    });
    card.querySelector('[data-x="no"]').onclick = async () => {
      try { await jpost('/api/duplicados/no_es', { pares: g.pares }); DU.grupos = DU.grupos.filter(x => x !== g); DU.no_son = (DU.no_son || 0) + 1; card.remove(); } catch (e) { alertBox(e.message); }
    };
    card.querySelector('[data-x="del"]').onclick = async () => {
      const { queda, quitas, fq, fx } = sel();
      if (!quitas.length) return alertBox('Marca al menos una ficha para juntar');
      if (!await pregunta(`Se queda: ${nom(fq)}\nSe ELIMINAN esta noche a las ${DU.hora_noche || '20:30'} (${fx.length}):\n${fx.map(f => '· ' + nom(f) + ' (stock ' + (+f.stock || 0) + ')').join('\n')}\n\nAntes se pasa su stock, códigos de barras y proveedores a la que se queda. Si Odoo no deja borrarla del todo porque tiene ventas o movimientos, se queda archivada.\n\nEl borrado no se puede deshacer. ¿Seguro?`)) return;
      try { for (const f of fx) { await jpost('/api/duplicados/eliminar', { queda, quita: f.id, nombre: nom(f) }); (DU.cola = DU.cola || []).unshift({ quita: f.id, queda, nombre: nom(f), estado: 'programado' }); duQuitarFicha(f.id); }
        duLista($('#du-q').value); duCola(); alertBox(`🗑 Programado: se eliminan esta noche a las ${DU.hora_noche || '20:30'}`); }
      catch (e) { alertBox(e.message); }
    };
    card.querySelector('[data-x="juntar"]').onclick = async ev => {
      const { queda, quitas, fq, fx } = sel();
      if (!quitas.length) return alertBox('Marca al menos una ficha para juntar');
      if (!await pregunta(`Se queda: ${nom(fq)}\nSe archivan (${fx.length}):\n${fx.map(f => '· ' + nom(f) + ' (stock ' + (+f.stock || 0) + ')').join('\n')}\n\nSu stock, códigos de barras y proveedores pasan a la que se queda. ¿Seguro?`)) return;
      ev.target.disabled = true; ev.target.textContent = 'Juntando…';
      let hechos = 0, mov = 0;
      try { for (const f of fx) { const r = await jpost('/api/duplicados/juntar', { queda, quita: f.id }); hechos++; mov += +r.movido || 0; fq.stock = (+fq.stock || 0) + (+r.movido || 0); fq.barras = [...new Set([...fq.barras, ...f.barras])]; duQuitarFicha(f.id); DU.juntados = (DU.juntados || 0) + 1; }
        alertBox(`✅ ${hechos} juntada${hechos > 1 ? 's' : ''}${mov ? ` · ${mov} de stock pasado` : ''}`); }
      catch (e) { alertBox((hechos ? `${hechos} juntada(s); ` : '') + e.message); }
      duLista($('#du-q').value);
    };
  });
}

function duCola() {
  let B = $('#du-cola');
  if (!B) { B = document.createElement('div'); B.id = 'du-cola'; $('#du-l').before(B); }
  const C = DU.cola || [];
  if (!C.length) { B.innerHTML = ''; return; }
  const prog = C.filter(x => x.estado === 'programado'), hechos = C.filter(x => x.estado !== 'programado');
  B.innerHTML = `<div style="border:1px solid #f1c0c0;background:#fff6f6;border-radius:10px;padding:8px 12px;margin:8px 0">
    ${prog.length ? `<b>🗑 Se eliminan esta noche a las ${escH(DU.hora_noche || '20:30')} (${prog.length})</b><ul style="margin:4px 0">${prog.map(x => `<li>${escH(x.nombre || ('ficha ' + x.quita))} <button class="lnk" data-cq="${x.quita}">no eliminar</button></li>`).join('')}</ul>` : ''}
    ${hechos.length ? `<details><summary class="muted">Hecho las últimas noches (${hechos.length})</summary><ul style="margin:4px 0">${hechos.map(x => `<li>${x.estado === 'error' ? '⚠️' : '✓'} ${escH(x.nombre || ('ficha ' + x.quita))}: <span class="muted">${escH(x.resultado || '')}</span></li>`).join('')}</ul></details>` : ''}</div>`;
  B.querySelectorAll('[data-cq]').forEach(b => b.onclick = async () => {
    try { await jpost('/api/duplicados/eliminar/cancelar', { quita: +b.dataset.cq }); alertBox('Quitado de la lista: vuelve a salir al recargar'); DU.cola = DU.cola.filter(x => x.quita !== +b.dataset.cq); duCola(); }
    catch (e) { alertBox(e.message); }
  });
}
