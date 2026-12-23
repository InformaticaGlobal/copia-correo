'use strict';
const app = document.getElementById('app');
const $ = id => document.getElementById(id);
const esc = t => String(t ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const miles = n => (n || 0).toLocaleString('es-ES', {useGrouping: 'always'});
const plural = (n, uno, varios) => `${miles(n)} ${n === 1 ? uno : varios}`;
const tamano = b => b >= 1e9 ? (b / 1e9).toLocaleString('es-ES', {maximumFractionDigits: 1}) + ' GB' : Math.max(1, Math.round(b / 1e6)) + ' MB';
let api, datos = {buzones: [], destino: ''}, sondeo;

// quieto: un refresco solo, que no debe mover a quien está mirando
function pinta(html, quieto) {
  clearTimeout(sondeo);
  const arriba = quieto ? app.scrollTop : 0;
  app.innerHTML = '<div class="pantalla">' + html + '</div>';
  app.scrollTop = arriba;
  ojos(app);
  const h = app.querySelector('h1');
  if (h && !quieto) { h.tabIndex = -1; h.focus({preventScroll: true}); }
}

const OJO = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7-10-7-10-7Z"/><circle cx="12" cy="12" r="3"/><path class="raya" d="M4 4l16 16"/></svg>';

// el único control para ver una contraseña, en todos los campos
function ojos(donde) {
  for (const campo of donde.querySelectorAll('input[type=password]')) {
    const caja = document.createElement('span'), boton = document.createElement('button');
    caja.className = 'clave';
    boton.type = 'button';
    boton.className = 'ojo';
    boton.innerHTML = OJO;
    const pon = ver => {
      campo.type = ver ? 'text' : 'password';
      boton.setAttribute('aria-pressed', ver);
      boton.setAttribute('aria-label', ver ? 'Ocultar la contraseña' : 'Mostrar la contraseña');
      boton.title = boton.getAttribute('aria-label');
    };
    boton.onclick = () => pon(campo.type === 'password');
    pon(false);
    campo.replaceWith(caja);
    caja.append(campo, boton);
  }
}

// correos de grandes proveedores: nunca están en Dinahosting
const PUBLICOS = /^(gmail|googlemail|outlook|hotmail|live|msn|yahoo|ymail|icloud|me|mac|aol|gmx|proton|protonmail|telefonica|movistar|orange|ono|vodafone|terra)\./;

// en Dinahosting el servidor lleva el dominio con guiones en vez de puntos
function sugerir(boton, correo) {
  const dominio = (correo.trim().toLowerCase().split('@')[1] || '');
  const vale = /^[a-z0-9-]+(\.[a-z0-9-]+)+$/.test(dominio) && !PUBLICOS.test(dominio);
  boton.hidden = !vale;
  boton.dataset.servidor = vale ? dominio.replace(/\./g, '-') + '.correoseguro.dinaserver.com' : '';
  boton.textContent = vale ? 'Usar ' + boton.dataset.servidor : '';
  boton.parentElement.hidden = !vale;
}

function fecha(iso) {
  if (!iso) return 'Nunca';
  const d = new Date(iso), hoy = new Date(), ayer = new Date(Date.now() - 864e5);
  const hora = d.toLocaleTimeString('es-ES', {hour: '2-digit', minute: '2-digit'});
  if (d.toDateString() === hoy.toDateString()) return 'Hoy ' + hora;
  if (d.toDateString() === ayer.toDateString()) return 'Ayer ' + hora;
  return d.toLocaleDateString('es-ES', {day: 'numeric', month: 'short', year: d.getFullYear() === hoy.getFullYear() ? undefined : 'numeric'});
}

const cuando = b => ({dia: `Cada día, ${b.hora}`, semana: `Lunes, ${b.hora}`, mes: `Día 1, ${b.hora}`}[b.repetir] || 'No');

// boton: el que confirma; no: el otro, o '' si solo se informa
function preguntar(titulo, texto, boton, conClave, no = 'Volver') {
  const d = $('dlg-pregunta');
  $('t-pregunta').textContent = titulo;
  $('p-pregunta').textContent = texto;
  $('si-pregunta').textContent = boton;
  $('c-pregunta').hidden = !conClave;
  $('no-pregunta').textContent = no;
  $('no-pregunta').hidden = !no;
  $('i-pregunta').value = '';
  $('i-pregunta').required = !!conClave;
  if ($('i-pregunta').type === 'text') $('i-pregunta').nextElementSibling.click();
  d.returnValue = 'no';
  d.showModal();
  if (!conClave && no) $('no-pregunta').focus(); // Intro no debe borrar ni parar nada
  return new Promise(res => d.addEventListener('close', () =>
    res(d.returnValue === 'si' ? (conClave ? $('i-pregunta').value : true) : null), {once: true}));
}

function error(donde, texto, campo) {
  donde.textContent = texto;
  donde.hidden = false;
  app.querySelectorAll('[aria-invalid]').forEach(e => e.removeAttribute('aria-invalid'));
  const c = campo && $(campo);
  if (c) { c.setAttribute('aria-invalid', 'true'); c.focus(); }
  donde.scrollIntoView({block: 'nearest'});
}

/* ---- Inicio ---- */
const VOLVER = '<p><button class="volver" data-accion="inicio">‹ Volver</button></p>';
const estaBien = b => !!(b.ultima && b.ultima.estado === 'bien' && !b.atrasado && !b.falta);

function tarjeta(b) {
  const u = b.ultima, bien = estaBien(b);
  const texto = b.copiando ? 'Se está copiando ahora…'
    : !u ? 'Todavía sin copia'
    : b.falta ? 'No encontramos la carpeta de la copia'
    : b.atrasado ? 'Hace demasiado que no se copia'
    : bien ? 'Copia completa y verificada' : 'La última copia no se completó';
  const motivo = b.copiando || bien || !u ? ''
    : b.falta ? 'Conecta el disco donde la guardaste. Si la has movido, quita el buzón en Ajustes y añádelo eligiendo la carpeta nueva.'
    : b.atrasado ? 'Pulsa «Copiar ahora».'
    : (u.problemas || [])[0] || 'Se quedó a medias. Pulsa «Terminar copia».';
  return `<article class="tarjeta buzon">
    <div class="marco ${bien || b.copiando ? '' : 'mal'}" aria-hidden="true"></div>
    <div>
      <h2>${esc(b.correo)}</h2>
      <p class="estado ${bien || b.copiando ? '' : 'mal'}">${texto}</p>
      ${motivo ? `<p class="motivo">${esc(motivo)}</p>` : ''}
      ${motivo && u.estado !== 'bien' ? `<button class="enlace" data-accion="detalles" data-id="${b.id}">Copiar detalles para soporte</button>` : ''}
      <div class="datos">
        <span><b>${b.guardados == null ? '—' : miles(b.guardados)}</b>correos guardados</span>
        <span><b>${esc(fecha(b.ultima_correcta))}</b>última copia correcta</span>
        <span><b>${esc(cuando(b))}</b>se repite</span>
      </div>
      <div class="fila">
        ${b.copiando ? '' : `<button class="btn ${bien ? '' : 'naranja'}" data-accion="copiar" data-id="${b.id}">${bien || b.atrasado || b.falta ? 'Copiar ahora' : u ? 'Terminar copia' : 'Crear copia'}</button>`}
        ${u && u.clave_mal ? `<button class="btn claro" data-accion="ajustes" data-id="${b.id}">Cambiar contraseña</button>` : ''}
        <button class="btn claro" data-accion="restaurar" data-id="${b.id}">Restaurar</button>
        ${b.guardados != null || u ? `<button class="btn claro" data-accion="buscar" data-id="${b.id}">Buscar correos</button>` : ''}
        ${b.guardados != null ? `<button class="enlace" data-accion="limpiar" data-id="${b.id}">Limpiar servidor</button>` : ''}
        <button class="enlace" data-accion="ajustes" data-id="${b.id}">Ajustes</button>
        ${u ? `<button class="enlace" data-accion="abrir" data-id="${b.id}">Abrir carpeta</button>
        <button class="enlace" data-accion="comprobar" data-id="${b.id}">Comprobar copia</button>` : ''}
      </div>
      <p class="error" hidden id="e-${b.id}" role="alert" style="margin:12px 0 0"></p>
    </div>
  </article>`;
}

async function inicio(quieto) {
  datos = await api.inicio();
  const lista = datos.buzones;
  if (!lista.length) {
    pinta(`<div class="firma hecha" aria-hidden="true"></div>
      <h1>Guarda una copia de tu <em>correo</em></h1>
      <p class="sub">Se queda en tu ordenador. Puedes recuperarla cuando quieras.</p>
      <div class="fila centro"><button class="btn naranja" data-accion="nuevo">Añadir buzón</button></div>
      <p class="pie"><button class="enlace" data-accion="restaurar">Ya tengo una copia y quiero restaurarla</button></p>`);
    return;
  }
  const titulo = lista.some(b => b.copiando) ? 'Copiando tu <em>correo</em>'
    : lista.every(estaBien) ? 'Tu correo, <em>a salvo</em>' : 'Hay algo que <em>revisar</em>';
  pinta(`<h1>${titulo}</h1>${lista.map(tarjeta).join('')}
    <div class="fila centro"><button class="btn claro" data-accion="nuevo">Añadir buzón</button>
      ${lista.length > 1 ? '<button class="btn claro" data-accion="todos">Copiar todos</button>' : ''}
    <button class="enlace" data-accion="restaurar">Restaurar otra copia</button></div>`, quieto);
  if (lista.some(b => b.copiando)) sondeo = setTimeout(() => inicio(true), 4000);
}

/* ---- Alta ---- */
const opcionesRepetir = v => [['no', 'No repetir'], ['dia', 'Cada día'], ['semana', 'Cada semana (lunes)'], ['mes', 'Cada mes (día 1)']]
  .map(([k, t]) => `<option value="${k}" ${k === v ? 'selected' : ''}>${t}</option>`).join('');

// lo escrito no se pierde por salir de la pantalla; la contraseña no se guarda
let borrador = {};
const DEL_BORRADOR = ['correo', 'destino', 'repetir', 'hora', 'servidor', 'puerto', 'usuario'];

function nuevo() {
  pinta(`${VOLVER}<h1>¿Qué buzón <em>copiamos</em>?</h1>
    <form class="tarjeta" id="alta" novalidate>
      <label class="campo">Correo<input type="email" id="correo" placeholder="nombre@tuempresa.com" autocomplete="off" spellcheck="false"></label>
      <div class="nota" id="google" hidden><b>Es una cuenta de Google.</b> No uses tu contraseña de siempre:
        <ol><li>Activa la verificación en dos pasos.</li><li>Crea una «contraseña de aplicación».</li><li>Pégala aquí debajo.</li></ol>
        <button type="button" class="enlace" data-enlace="https://support.google.com/accounts/answer/185833?hl=es">Ver cómo se hace</button></div>
      <p class="nota" id="microsoft" hidden><b>Es una cuenta de Microsoft</b> (Outlook, Hotmail, Microsoft 365). Todavía no podemos copiarla. Prueba con otro buzón.</p>
      <label class="campo">Contraseña<input type="password" id="clave" autocomplete="off"></label>
      <label class="campo">Guardar la copia en<span class="pegado"><input type="text" id="destino" value="${esc(datos.destino)}" readonly><button type="button" class="btn claro" id="cambiar">Cambiar</button></span></label>
      <p class="nota" id="nube" hidden><b>Esa carpeta se sube a OneDrive.</b> Tu correo, sin cifrar, acabaría en la nube. Elige otra si no es lo que quieres.</p>
      <label class="check"><input type="checkbox" id="recordar" checked> Recordar la contraseña en este ordenador</label>
      <p class="error" id="fallo" role="alert" hidden></p>
      <button class="btn naranja ancho" id="crear">Crear copia</button>
      <p class="quieta" id="espera" role="status" hidden>Puede tardar unos minutos. No cierres la ventana.</p>
      <p class="pie"><button type="button" class="enlace" id="abrir" aria-expanded="false" aria-controls="avanzado">Configuración avanzada: repetir la copia u otro servidor</button></p>
      <div id="avanzado" hidden>
        <label class="campo">Repetir la copia<select id="repetir">${opcionesRepetir('no')}</select></label>
        <label class="campo" id="c-hora" hidden>A las<input type="time" id="hora" value="09:00"></label>
        <label class="campo">Servidor de correo<input type="text" id="servidor" placeholder="Automático. Ejemplo: tudominio-com.correoseguro.dinaserver.com" spellcheck="false"></label>
        <p class="pie sugerencia" hidden><button type="button" class="enlace" id="sugerido" hidden></button></p>
        <label class="campo">Puerto IMAP (conexión cifrada; lo normal es 993)<input type="text" inputmode="numeric" id="puerto" value="993"></label>
        <label class="campo">Usuario, si no es el correo<input type="text" id="usuario" placeholder="Igual que el correo" spellcheck="false"></label>
      </div>
    </form>`);
  for (const k of DEL_BORRADOR) if (borrador[k] !== undefined) $(k).value = borrador[k];
  if (borrador.recordar === false) $('recordar').checked = false;
  $('alta').addEventListener('input', () => {
    for (const k of DEL_BORRADOR) borrador[k] = $(k).value;
    borrador.recordar = $('recordar').checked;
  });
  const avanzado = ver => { $('avanzado').hidden = !ver; $('abrir').setAttribute('aria-expanded', ver); };
  $('abrir').onclick = () => { avanzado($('avanzado').hidden); if (!$('avanzado').hidden) $('avanzado').scrollIntoView({block: 'nearest'}); };
  $('correo').oninput = () => sugerir($('sugerido'), $('correo').value);
  sugerir($('sugerido'), $('correo').value);
  $('sugerido').onclick = () => { $('servidor').value = borrador.servidor = $('sugerido').dataset.servidor; microsoft(); };
  const hora = () => $('c-hora').hidden = $('repetir').value === 'no';
  $('repetir').onchange = hora; hora();
  const nube = async () => { const si = await api.en_la_nube($('destino').value); if ($('nube')) $('nube').hidden = !si; };
  $('cambiar').onclick = async () => { const c = await api.elegir_carpeta($('destino').value); if (c) { $('destino').value = borrador.destino = c; nube(); } };
  let enviando = false;
  const microsoft = () => $('crear').disabled = enviando || (!$('microsoft').hidden && !$('servidor').value.trim());
  $('servidor').oninput = microsoft;
  let pedido = 0;
  $('correo').onchange = async () => {
    const n = ++pedido, tipo = await api.detectar($('correo').value.trim());
    if (n !== pedido || !$('google')) return;
    $('google').hidden = tipo !== 'google';
    $('microsoft').hidden = tipo !== 'microsoft';
    microsoft();
  };
  $('alta').onsubmit = async e => {
    e.preventDefault();
    const boton = $('crear');
    if (boton.disabled) return;
    enviando = boton.disabled = true; boton.textContent = 'Entrando en tu correo…'; $('fallo').hidden = true;
    const volver = app.querySelector('[data-accion=inicio]');
    volver.disabled = true; $('espera').hidden = false;
    const envio = {correo: $('correo').value, clave: $('clave').value, destino: $('destino').value,
      recordar: $('recordar').checked, repetir: $('repetir').value, hora: $('hora').value,
      servidor: $('servidor').value, puerto: $('puerto').value, usuario: $('usuario').value};
    const r = await api.alta(envio);
    if (!boton.isConnected) return;
    if (r.id) {
      borrador = {destino: borrador.destino}; // el siguiente buzón, a la misma carpeta
      if (r.aviso) await preguntar('No se ha podido programar', r.aviso + ' La copia se hace ahora igualmente.', 'Entendido', false, '');
      await copiar(r.id); return;
    }
    enviando = boton.disabled = false; boton.textContent = 'Crear copia';
    volver.disabled = false; $('espera').hidden = true;
    if (r.avanzado) avanzado(true);
    error($('fallo'), r.error, r.campo);
  };
  $('correo').focus();
  if ($('correo').value) $('correo').onchange();
  nube();
}

/* ---- Trabajo en marcha ---- */
async function copiar(id) {
  let r = await api.copiar(id);
  if (r.falta_clave) {
    const b = (await api.inicio()).buzones.find(x => x.id === id);
    const clave = await preguntar('Contraseña', `Escribe la de ${b.correo}.`, 'Copiar', true);
    if (!clave) return inicio();
    r = await api.copiar(id, clave);
  }
  if (r.error) { await inicio(); const e = $('e-' + id); if (e) error(e, r.error); return; }
  trabajo();
}

async function trabajo() {
  const t0 = await api.estado_trabajo(), todos = t0.tipo === 'todos', copia = todos || t0.tipo === 'copia', repaso = t0.tipo === 'comprobacion';
  if (['revision', 'borrado'].includes(t0.tipo)) return progresoLimpieza({}, '');
  pinta(`<h1>${repaso ? 'Comprobando tu <em>copia</em>' : copia ? 'Copiando tu <em>correo</em>' : 'Devolviendo tu <em>correo</em>'}</h1>
    <p class="sub" id="quien">${esc(t0.correo)}</p>
    <div class="firma" aria-hidden="true"><div class="relleno" id="relleno"></div></div>
    <p class="cifra"><span id="hechos">0</span> <small id="total"></small></p>
    <p class="haciendo" id="haciendo" aria-live="polite">Preparando…</p>
    <div class="fila centro"><button class="btn claro" id="parar">${repaso ? 'Parar' : 'Cancelar'}</button></div>
    <p class="quieta">${repaso ? 'Se lee cada archivo guardado. No hace falta internet.' : copia ? 'Si cancelas, la próxima vez sigue donde se quedó.' : 'Si cancelas, lo ya subido se queda y no se repetirá.'}</p>`);
  $('parar').onclick = async () => {
    if (await preguntar('¿Paramos?', repaso ? 'No se sabrá si la copia está bien.' : copia ? 'La copia quedará incompleta.' : 'La restauración quedará a medias.', 'Parar', false, 'Seguir')) {
      await api.cancelar();
      if ($('parar')) { $('parar').disabled = true; $('parar').textContent = 'Parando…'; }
    }
  };
  const mira = async () => {
    const t = await api.estado_trabajo();
    if (!$('relleno')) return;
    if (!t.activo) { if ($('dlg-pregunta').open) $('dlg-pregunta').close('no'); return todos ? resultadoTodos(t) : repaso ? resultadoRepaso(t) : copia ? resultadoCopia(t) : resultadoRestauracion(t); }
    $('relleno').style.transform = `scaleY(${t.total ? Math.min(1, t.hechos / t.total) : 0})`;
    if (todos) $('quien').textContent = t.correo;
    $('hechos').textContent = miles(t.hechos);
    $('total').textContent = t.total ? 'de ' + miles(t.total) : '';
    const nombre = (t.carpeta || '').replace(/^INBOX$/i, 'Entrada').replace(/^INBOX[./]/i, '');
    const texto = t.comprobando ? 'Comprobando que está todo…' : nombre ? `${copia ? 'Guardando' : 'Subiendo'} ${nombre}` : 'Preparando…';
    if ($('haciendo').textContent !== texto) $('haciendo').textContent = texto;
    sondeo = setTimeout(mira, 300);
  };
  mira();
}

const lista = v => v.slice(0, 6).map(p => `<p>${p}</p>`).join('') + (v.length > 6 ? `<p>Y ${v.length - 6} más.</p>` : '');

async function resultadoCopia(t) {
  const r = t.resultado;
  datos = await api.inicio();
  const b = datos.buzones.find(x => x.id === t.id);
  if (r.estado === 'bien') {
    pinta(`<h1>Copia completa y <em>verificada</em></h1>
      <div class="firma hecha" aria-hidden="true"></div>
      <p class="sub">${esc(t.correo)}</p>
      <div class="tres"><div><b>${miles(r.correos)}</b>correos comprobados</div><div><b>${tamano(r.bytes)}</b>en tu ordenador</div><div><b>${esc(b ? cuando(b) : 'No')}</b>se repite</div></div>
      <div class="fila centro"><button class="btn" data-accion="inicio">Hecho</button><button class="btn claro" data-accion="abrir" data-id="${t.id}">Abrir carpeta</button></div>
      <p class="error" hidden id="e-${t.id}" role="alert"></p>
      ${r.perdidos ? `<p class="nota" style="margin-top:12px">${plural(r.perdidos, 'correo antiguo estaba dañado', 'correos antiguos estaban dañados')} y ya no está en el servidor: no se puede recuperar.</p>` : ''}
      <p class="quieta" style="overflow-wrap:anywhere">${b ? `Guardada en ${esc(b.carpeta)}. ` : ''}Los archivos no van cifrados: cuida quién usa este ordenador.</p>`);
    return;
  }
  const titulo = r.estado === 'cancelada' ? 'Copia <em>a medias</em>'
    : r.faltan === 1 ? 'Falta <em>1</em> correo' : r.faltan > 0 ? `Faltan <em>${miles(r.faltan)}</em> correos` : 'No se ha podido <em>copiar</em>';
  pinta(`<h1>${titulo}</h1><p class="sub">${esc(t.correo)}</p>
    <div class="tarjeta buzon"><div class="marco mal" aria-hidden="true"></div><div>
      ${lista(r.problemas.map(p => `<b>${esc(p)}</b>`))}
      <p style="margin:6px 0 14px">${r.correos ? `${plural(r.correos, 'correo guardado', 'correos guardados')}. ` : ''}Al volver a intentarlo solo se descarga lo que falta.</p>
      <div class="fila"><button class="btn naranja" data-accion="copiar" data-id="${t.id}">Volver a intentar</button>
      ${r.clave_mal ? `<button class="btn claro" data-accion="ajustes" data-id="${t.id}">Cambiar contraseña</button>` : ''}
      <button class="enlace" data-accion="inicio">Más tarde</button></div>
    </div></div>`);
}

function resultadoTodos(t) {
  const r = t.resultado;
  pinta(`<h1>${r.estado === 'bien' ? 'Todos <em>copiados</em>' : r.estado === 'cancelada' ? 'Copia <em>parada</em>' : 'Hay algo que <em>revisar</em>'}</h1>
    <div class="tarjeta">${(r.buzones || []).map(b => `<p><b>${esc(b.correo)}</b><br>${b.estado === 'bien' ? plural(b.correos, 'correo verificado', 'correos verificados') : esc(b.problema || 'Se quedó a medias.')}</p>`).join('')}
    ${(r.sin_clave || []).map(c => `<p><b>${esc(c)}</b><br>Sin copiar: falta su contraseña.</p>`).join('')}
    ${(r.problemas || []).map(p => `<p>${esc(p)}</p>`).join('')}</div>
    <div class="fila centro"><button class="btn" data-accion="inicio">Hecho</button></div>`);
}

function resultadoRepaso(t) {
  const r = t.resultado, bien = r.estado === 'bien';
  pinta(`<h1>${bien ? 'Tu copia está <em>bien</em>' : r.estado === 'cancelada' ? 'Comprobación <em>parada</em>' : 'La copia tiene <em>problemas</em>'}</h1>
    ${bien ? '<div class="firma hecha" aria-hidden="true"></div>' : ''}
    <p class="sub">${esc(t.correo)}${r.correos ? ` · ${plural(r.correos, 'correo leído', 'correos leídos')}` : ''}</p>
    ${r.problemas.length ? `<div class="tarjeta">${lista(r.problemas.map(esc))}<p>Pulsa «Volver a copiar»: recupera lo que siga en el servidor.</p></div>` : ''}
    <div class="fila centro">${r.problemas.length ? `<button class="btn naranja" data-accion="copiar" data-id="${t.id}">Volver a copiar</button>` : ''}
    <button class="btn" data-accion="inicio">Hecho</button></div>`);
}

function resultadoRestauracion(t) {
  const r = t.resultado, bien = r.estado === 'bien', nada = bien && !r.subidos;
  pinta(`<h1>${nada ? 'No faltaba <em>nada</em>' : bien ? 'Tu correo ha <em>vuelto</em>' : r.estado === 'cancelada' ? 'Restauración <em>parada</em>' : 'No se ha podido <em>restaurar todo</em>'}</h1>
    ${bien ? '<div class="firma hecha" aria-hidden="true"></div>' : ''}
    <p class="sub">${esc(t.correo)}</p>
    ${nada ? `<p class="sub">Todo lo de la copia ya está en el buzón. Para algo que borraste hace tiempo, pulsa «Restaurar» y elige «Todo lo guardado».</p>` : ''}
    ${r.subidos === undefined ? '' : `<div class="tres"><div><b>${miles(r.subidos)}</b>subidos</div><div><b>${miles(r.omitidos)}</b>ya estaban</div><div><b>${miles(r.fallos)}</b>fallos</div></div>`}
    ${(r.problemas || []).length ? `<div class="tarjeta">${lista(r.problemas.map(esc))}<p>Puedes repetirlo: no se duplica nada.</p></div>` : ''}
    <div class="fila centro">${bien ? '' : '<button class="btn naranja" data-accion="reintentar">Volver a intentar</button>'}
    <button class="btn ${bien ? '' : 'claro'}" data-accion="inicio">Hecho</button></div>`);
}

/* ---- Recuperar ---- */
let intento = null; // lo último que se pidió, para repetirlo sin rellenar nada
async function restaurar(id, previo) {
  datos = await api.inicio();
  const e = previo || {origen: id || (datos.buzones[0] || {}).id || '', correo: '', clave: '', que: 'ultima', servidor: '', otra: null};
  if (!previo) e.correo = (datos.buzones.find(b => b.id === e.origen) || {}).correo || '';
  let otraClave = !!e.otraClave;
  // la contraseña guardada solo sirve para su propio servidor
  const conocido = () => datos.buzones.find(b => b.correo === $('correo').value.trim().toLowerCase() && b.tiene_clave
    && ['', b.servidor].includes($('servidor').value.trim()));
  const guardado = () => !otraClave && conocido();
  pinta(`${VOLVER}<h1>Recupera tu <em>correo</em></h1>
    <form class="tarjeta" id="devolver" novalidate>
      <label class="campo" id="c-origen">Qué copia<select id="origen">
        ${datos.buzones.map(b => `<option value="${b.id}">${esc(b.correo)}</option>`).join('')}
        ${e.otra ? `<option value="otra">${esc(e.otra.carpeta)}</option>` : ''}
      </select></label>
      <label class="campo">Buzón de destino<input type="email" id="correo" value="${esc(e.correo)}" spellcheck="false" autocomplete="off"></label>
      <p class="nota" id="distinto" hidden><b>Es un buzón distinto</b> al de la copia. Comprueba que es el que quieres.</p>
      <p class="pie" id="p-otra" style="margin:-6px 0 12px" hidden><button type="button" class="enlace" id="otra-clave">La contraseña del destino ha cambiado</button></p>
      <label class="campo" id="c-clave">Contraseña del destino<input type="password" id="clave" value="${esc(e.clave)}" autocomplete="off"></label>
      ${e.solo ? `<p class="nota"><b>${plural(e.cuantos, 'correo elegido', 'correos elegidos')}</b> en la búsqueda. Vuelven a su carpeta.</p>` : ''}
      <fieldset class="opciones" ${e.solo ? 'hidden' : ''}><legend>Qué restaurar</legend>
        <label><input type="radio" name="que" value="ultima"><b>Como estaba</b>en la última copia</label>
        <label><input type="radio" name="que" value="todo"><b>Todo lo guardado</b>también lo que borraste</label>
      </fieldset>
      <p class="nota" id="ojo" hidden>Volverán correos borrados, spam incluido, y alguno puede salir en dos carpetas.</p>
      <details style="margin-bottom:14px"><summary class="enlace">${e.solo ? 'Otro servidor' : 'Otro servidor u otra carpeta'}</summary>
      <p class="pie" style="margin:4px 0 12px" ${e.solo ? 'hidden' : ''}><button type="button" class="enlace" id="buscar">Abrir la carpeta de otra copia</button></p>
        <label class="campo">Servidor de correo del destino<input type="text" id="servidor" value="${esc(e.servidor)}" placeholder="Automático. Ejemplo: tudominio-com.correoseguro.dinaserver.com" spellcheck="false"></label>
        <p class="pie sugerencia" hidden><button type="button" class="enlace" id="sugerido" hidden></button></p></details>
      <p class="error" id="fallo" role="alert" hidden></p>
      <button class="btn naranja ancho">Continuar</button>
    </form>`);
  const f = $('devolver');
  if (!datos.buzones.length && !e.otra) $('origen').innerHTML = '<option value="">Elige la carpeta de tu copia</option>';
  else $('origen').value = e.origen;
  f.que.value = e.que;
  $('c-origen').hidden = !!e.solo || (datos.buzones.length === 1 && !e.otra); // una sola copia: nada que elegir
  const correoDeLaCopia = () => e.origen === 'otra' ? e.otra.correo : (datos.buzones.find(b => b.id === e.origen) || {}).correo;
  const revisa = () => {
    $('ojo').hidden = !!e.solo || f.que.value !== 'todo';
    const c = $('correo').value.trim().toLowerCase(), o = correoDeLaCopia();
    $('distinto').hidden = !c || !o || c === o;
    $('c-clave').hidden = !!guardado();
    $('p-otra').hidden = !guardado();
  };
  f.oninput = () => { sugerir($('sugerido'), $('correo').value); revisa(); };
  $('sugerido').onclick = () => { $('servidor').value = $('sugerido').dataset.servidor; revisa(); };
  sugerir($('sugerido'), $('correo').value);
  $('otra-clave').onclick = () => { otraClave = true; revisa(); $('clave').focus(); };
  $('origen').onchange = () => { e.origen = $('origen').value; $('correo').value = correoDeLaCopia() || ''; $('clave').value = ''; revisa(); };
  // la contraseña escrita es de un buzón: si cambia el destino, se borra
  $('correo').onchange = () => { $('clave').value = ''; otraClave = false; revisa(); };
  $('buscar').onclick = async () => {
    const carpeta = await api.elegir_carpeta(datos.destino);
    if (!carpeta) return;
    const r = await api.mirar_copia(carpeta);
    if (r.error) return error($('fallo'), r.error);
    restaurar(null, {origen: 'otra', otra: r, correo: r.correo.includes('@') ? r.correo : '', clave: '', que: f.que.value, servidor: $('servidor').value});
  };
  revisa();
  f.onsubmit = async ev => {
    ev.preventDefault();
    Object.assign(e, {origen: $('origen').value, correo: $('correo').value.trim(), clave: guardado() ? '' : $('clave').value,
      que: f.que.value, servidor: $('servidor').value.trim(), otraClave});
    const b = datos.buzones.find(x => x.id === e.origen);
    const carpeta = e.origen === 'otra' ? e.otra.carpeta : b && b.carpeta;
    if (!carpeta) return error($('fallo'), 'Elige qué copia quieres restaurar.');
    if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(e.correo)) return error($('fallo'), 'Escribe el correo de destino completo.', 'correo');
    if (!guardado() && !e.clave) return error($('fallo'), 'Escribe la contraseña del buzón de destino.', 'clave');
    const m = await api.mirar_copia(carpeta);
    if (m.error) return error($('fallo'), m.error);
    const todo = e.que === 'todo' || !m.hay_ultima;
    const otroBuzon = correoDeLaCopia() && e.correo.toLowerCase() !== correoDeLaCopia();
    pinta(`<h1>¿Lo <em>subimos</em>?</h1>
      <div class="tarjeta" style="text-align:center"><p class="cifra">${miles(e.solo ? e.cuantos : todo ? m.todo : m.ultima)}</p><p>${e.solo && e.cuantos === 1 ? 'correo' : 'correos'} a</p>
      <p style="font-size:1.25rem;font-weight:600;overflow-wrap:anywhere">${esc(e.correo)}</p>
      ${otroBuzon ? `<p class="nota" style="margin-top:12px"><b>Ojo:</b> no es el buzón de la copia (${esc(correoDeLaCopia())}).</p>` : ''}
      ${!e.solo && e.que === 'ultima' && !m.hay_ultima ? '<p class="nota" style="margin-top:12px">Esta copia es antigua: solo se puede restaurar todo lo guardado.</p>' : ''}
      <p style="color:var(--tb-gray-600);margin-top:10px">No se borra nada de ese buzón ni se repite lo que ya tiene.</p></div>
      <p class="error" id="fallo" role="alert" hidden></p>
      <div class="fila centro"><button class="btn naranja" id="si">Restaurar</button><button class="btn claro" id="atras">Atrás</button></div>`);
    $('atras').onclick = () => restaurar(null, e);
    $('si').onclick = async () => {
      $('si').disabled = true;
      intento = {...e};
      const r = await api.restaurar({carpeta, correo: e.correo, clave: e.clave, que: todo ? 'todo' : 'ultima', servidor: e.servidor, solo: e.solo});
      if (r.error) { $('si').disabled = false; return error($('fallo'), r.error); }
      trabajo();
    };
  };
}

/* ---- Buscar en la copia ---- */
let hallazgo = null; // lo buscado y marcado, para no perderlo al volver

async function explorar(id) {
  datos = await api.inicio();
  const b = datos.buzones.find(x => x.id === id);
  if (!b) return inicio();
  if (!hallazgo || hallazgo.id !== id) hallazgo = {id, texto: '', dir: '', borrados: false, marcados: new Set()};
  const h = hallazgo;
  pinta(`${VOLVER}<h1>Busca en tu <em>copia</em></h1><p class="sub">${esc(b.correo)}</p>
    <div class="tarjeta">
      <label class="campo">Buscar<input type="search" id="texto" value="${esc(h.texto)}" placeholder="Persona, dirección o asunto" autocomplete="off" spellcheck="false"></label>
      <label class="campo">Carpeta<select id="dir"><option value="">Todas las carpetas</option></select></label>
      <label class="check"><input type="checkbox" id="borrados" ${h.borrados ? 'checked' : ''}> Solo los que ya no están en el buzón</label>
      <p class="quieta" id="cuantos" role="status">Leyendo la copia… La primera vez puede tardar.</p>
      <button class="enlace" id="entera" hidden></button>
      <ul class="correos" id="correos"></ul>
      <p class="error" id="fallo" role="alert" hidden></p>
      <div class="barra" id="barra" hidden><span id="marcados"></span><button class="btn naranja" id="recuperar">Restaurar</button></div>
    </div>`);
  let turno = 0, espera;
  const barra = () => {
    $('barra').hidden = !h.marcados.size;
    $('marcados').textContent = plural(h.marcados.size, 'correo marcado', 'correos marcados');
  };
  const restaurarEstos = (solo, cuantos) => restaurar(null, {origen: b.id, correo: b.correo, clave: '', que: 'todo', servidor: '', otra: null, solo, cuantos});
  const busca = async () => {
    const mio = ++turno;
    const r = await api.buscar({carpeta: b.carpeta, texto: h.texto, dir: h.dir, borrados: h.borrados});
    if (mio !== turno || !$('correos')) return;
    if (r.error) { $('cuantos').textContent = ''; return error($('fallo'), r.error); }
    if ($('dir').options.length === 1) for (const c of r.carpetas) $('dir').add(new Option(`${c.nombre} (${miles(c.n)})`, c.id));
    $('dir').value = h.dir;
    $('cuantos').textContent = !r.total ? 'No hay nada con esas palabras.' : r.total > r.correos.length
      ? `${miles(r.total)} correos; se ven los ${r.correos.length} más recientes.` : plural(r.total, 'correo', 'correos');
    const c = r.carpetas.find(x => x.id === h.dir);
    $('entera').hidden = !c || !c.n || !!h.texto || h.borrados;
    if (c) { $('entera').textContent = `Restaurar la carpeta entera (${miles(c.n)})`; $('entera').onclick = () => restaurarEstos([{dir: c.id}], c.n); }
    $('correos').innerHTML = r.correos.map((m, i) => `<li>
      <input type="checkbox" data-i="${i}" ${h.marcados.has(m.dir + '/' + m.clave) ? 'checked' : ''} aria-label="Marcar ${esc(m.asunto)}">
      <button type="button" data-i="${i}"><b>${esc(m.de || '(sin remitente)')}</b><span>${esc(m.asunto || '(sin asunto)')}</span>
      <small>${m.fecha ? esc(new Date(m.fecha).toLocaleDateString('es-ES', {day: 'numeric', month: 'short', year: 'numeric'})) + ' · ' : ''}${esc(m.carpeta)}${m.borrado ? ' · ya no está en el buzón' : ''}</small></button></li>`).join('');
    for (const casilla of $('correos').querySelectorAll('input')) casilla.onchange = () => {
      const m = r.correos[casilla.dataset.i], clave = m.dir + '/' + m.clave;
      casilla.checked ? h.marcados.add(clave) : h.marcados.delete(clave);
      barra();
    };
    for (const fila of $('correos').querySelectorAll('button')) fila.onclick = () => abrirCorreo(b, r.correos[fila.dataset.i]);
  };
  $('texto').oninput = () => { h.texto = $('texto').value; clearTimeout(espera); espera = setTimeout(busca, 250); };
  $('dir').onchange = () => { h.dir = $('dir').value; busca(); };
  $('borrados').onchange = () => { h.borrados = $('borrados').checked; busca(); };
  $('recuperar').onclick = () => restaurarEstos([...h.marcados].map(x => { const [dir, clave] = x.split('/'); return {dir, clave}; }), h.marcados.size);
  barra();
  busca();
}

async function abrirCorreo(b, m) {
  const quien = {carpeta: b.carpeta, dir: m.dir, clave: m.clave};
  const c = await api.ver(quien);
  if (c.error) return error($('fallo'), c.error);
  $('v-asunto').textContent = c.asunto || '(sin asunto)';
  $('v-datos').textContent = `De: ${c.de}\nPara: ${c.para}\n${c.fecha}` + (c.adjuntos.length ? `\nAdjuntos: ${c.adjuntos.join(', ')}` : '');
  $('v-texto').textContent = c.texto || '(sin texto)';
  $('v-fallo').hidden = true;
  $('v-abrir').onclick = async () => { const r = await api.abrir_correo(quien); if (r.error) error($('v-fallo'), r.error); };
  $('v-restaurar').onclick = () => { $('dlg-correo').close(); restaurar(null, {origen: b.id, correo: b.correo, clave: '', que: 'todo', servidor: '', otra: null, solo: [{dir: m.dir, clave: m.clave}], cuantos: 1}); };
  $('dlg-correo').showModal();
}

async function detalles(id, boton) {
  const b = datos.buzones.find(x => x.id === id), u = b.ultima || {};
  const texto = [`Copia de correo ${datos.version || ''}`, `Buzón: ${b.correo}`, `Servidor: ${b.servidor}:${b.puerto || 993}`,
    `Último intento: ${u.fecha || '—'} (${u.estado || '—'})`, ...(u.problemas || [])].join('\n');
  try { await navigator.clipboard.writeText(texto); boton.textContent = 'Detalles copiados'; }
  catch { boton.textContent = 'No se han podido copiar'; }
}

/* ---- Ajustes ---- */
async function ajustes(id) {
  datos = await api.inicio();
  const b = datos.buzones.find(x => x.id === id);
  if (!b) return inicio();
  pinta(`${VOLVER}<h1>Ajustes del <em>buzón</em></h1><p class="sub">${esc(b.correo)}</p>
    <form class="tarjeta" id="ajustes" novalidate>
      <label class="campo">Repetir la copia<select id="repetir">${opcionesRepetir(b.repetir)}</select></label>
      <label class="campo" id="c-hora">A las<input type="time" id="hora" value="${esc(b.hora)}"></label>
      <label class="campo">Contraseña nueva, solo si ha cambiado<input type="password" id="clave" autocomplete="off"></label>
      <label class="check"><input type="checkbox" id="recordar" ${b.recordar ? 'checked' : ''}> Recordar la contraseña en este ordenador</label>
      <p class="quieta" style="margin-bottom:14px">Guarda en ${esc(b.carpeta)}<br>Servidor: ${esc(b.servidor)}</p>
      <p class="error" id="fallo" role="alert" hidden></p>
      <button class="btn naranja ancho" id="guardar">Guardar</button>
    </form>
    <p class="aparte"><button class="btn peligro" id="quitar">Quitar este buzón</button></p>`);
  const hora = () => $('c-hora').hidden = $('repetir').value === 'no';
  $('repetir').onchange = hora; hora();
  $('ajustes').onsubmit = async e => {
    e.preventDefault();
    $('guardar').disabled = true;
    $('guardar').textContent = $('clave').value ? 'Comprobando la contraseña…' : 'Guardando…';
    const r = await api.ajustes(id, {repetir: $('repetir').value, hora: $('hora').value, clave: $('clave').value, recordar: $('recordar').checked});
    if (r.error) { $('guardar').disabled = false; $('guardar').textContent = 'Guardar'; return error($('fallo'), r.error); }
    await inicio();
    const aviso = $('e-' + id);
    if (aviso) { aviso.className = 'quieta'; aviso.textContent = 'Ajustes guardados.'; aviso.hidden = false; }
  };
  $('quitar').onclick = async () => {
    if (!await preguntar('¿Quitar este buzón?', 'Se olvida su contraseña y deja de repetirse. Las copias guardadas no se borran.', 'Quitar')) return;
    const r = await api.quitar(id);
    if (r.error) return error($('fallo'), r.error);
    inicio();
  };
}

document.addEventListener('click', async e => {
  const b = e.target.closest('button');
  if (!b || !api) return;
  const {accion, id, enlace} = b.dataset;
  if ('cerrar' in b.dataset) b.closest('dialog').close();
  if (enlace) api.abrir_enlace(enlace);
  if (accion === 'inicio') inicio();
  else if (accion === 'nuevo') nuevo();
  else if (accion === 'copiar') { b.disabled = true; copiar(id); }
  else if (accion === 'restaurar') restaurar(id);
  else if (accion === 'reintentar') restaurar(null, intento || undefined);
  else if (accion === 'ajustes') ajustes(id);
  else if (accion === 'limpiar') limpieza(id);
  else if (accion === 'buscar') explorar(id);
  else if (accion === 'detalles') detalles(id, b);
  else if (accion === 'todos') { b.disabled = true; const r = await api.copiar_todos(); if (r.error) { b.disabled = false; b.textContent = r.error; } else trabajo(); }
  else if (accion === 'comprobar') {
    const r = await api.comprobar(id);
    if (!r.error) trabajo(); else if ($('e-' + id)) error($('e-' + id), r.error);
  }
  else if (accion === 'abrir') { const r = await api.abrir_carpeta(id); if (r.error && $('e-' + id)) error($('e-' + id), r.error); }
});

ojos($('dlg-pregunta'));
$('ayuda').onclick = () => { $('version').textContent = datos.version || ''; $('e-registro').textContent = ''; $('dlg-ayuda').showModal(); };
$('registro').onclick = async () => { if (api) $('e-registro').textContent = (await api.abrir_registro()).error || ''; };
// soltar un enlace o un archivo sobre la ventana no debe cambiar de página
for (const tipo of ['dragover', 'drop']) document.addEventListener(tipo, e => e.preventDefault());
$('escribir').onclick = () => api && api.abrir_enlace('mailto:hola@thebits.net');
$('copiar-correo').onclick = async () => {
  try { await navigator.clipboard.writeText('hola@thebits.net'); $('copiar-correo').textContent = 'Copiada'; }
  catch { getSelection().selectAllChildren(document.querySelector('.correo-ayuda')); $('copiar-correo').textContent = 'Pulsa Ctrl+C'; }
};

$('opinar').onclick = () => $('dlg-opinion').showModal();
$('enviar-opinion').onclick = async () => {
  if (!api) return;
  const r = await api.enviar_opinion($('i-opinion').value);
  $('e-opinion').textContent = r.error || 'Revisa tu correo y pulsa enviar. Si no se ha abierto, usa «Copiar texto».';
};
$('copiar-opinion').onclick = async () => {
  try { await navigator.clipboard.writeText($('i-opinion').value); $('e-opinion').textContent = 'Copiado. Pégalo en un correo a hola@thebits.net.'; }
  catch { $('i-opinion').select(); $('e-opinion').textContent = 'Pulsa Ctrl+C y pégalo en un correo a hola@thebits.net.'; }
};

// un fallo inesperado no puede dejar la pantalla esperando para siempre
window.addEventListener('unhandledrejection', () => {
  if (!api) return;
  pinta(`<h1>Algo ha <em>fallado</em></h1><p class="sub">Tus copias siguen en su sitio.</p>
    <div class="fila centro"><button class="btn" data-accion="inicio">Volver al inicio</button></div>`);
});

let arrancado = false;
async function arrancar() {
  if (arrancado || !window.pywebview || !window.pywebview.api || !window.pywebview.api.inicio) return;
  arrancado = true;
  api = window.pywebview.api;
  const t = await api.estado_trabajo();
  if (t.activo) trabajo(); else inicio();
}
window.addEventListener('pywebviewready', arrancar);
arrancar();

async function limpieza(id, prev = {}) {
  const b = datos.buzones.find(x => x.id === id);
  const r = await api.carpetas_limpieza(id);
  if (r.error) return preguntar('Limpieza no disponible', r.error, 'Cerrar', false, '');
  pinta(`${VOLVER}<h1>Limpiar el <em>servidor</em></h1>
    <p class="sub">${esc(b.correo)} · Se conservan las copias locales.</p>
    <form class="tarjeta" id="filtros">
      <label class="campo">Carpeta<select name="carpeta" required>
        <option value="">Elige el alcance</option><option value="*">Todo el buzón, incluidas Papelera y Enviados</option>
        ${r.lista.map(f => `<option value="${esc(f.id)}">${esc(f.nombre)}</option>`).join('')}
      </select></label>
      <p>Fecha de entrega en el servidor (ambos días incluidos)</p>
      <div class="fila">
        <label class="campo">Desde<input type="date" name="desde"></label>
        <label class="campo">Hasta<input type="date" name="hasta"></label>
        <button class="enlace" type="button" id="anterior">Anteriores a un año</button>
      </div>
      <label class="campo">Remitente contiene<input name="de" type="text" placeholder="Nombre, dirección o dominio"></label>
      <label class="campo">Asunto contiene<input name="asunto" type="text"></label>
      <label class="campo">Tamaño mínimo en KiB<input name="kb" type="number" min="0" step="1"></label>
      <p class="quieta">Los filtros se combinan. Si los dejas vacíos, se revisarán todos los mensajes del ámbito elegido.</p>
      <button class="btn naranja" type="submit">Ver coincidencias sin borrar</button>
    </form>`);
  const form = $('filtros');
  $('anterior').onclick = () => {
    const hoy = new Date();
    const corte = new Date(Date.UTC(hoy.getFullYear() - 1, hoy.getMonth(), hoy.getDate() - 1));
    form.elements.desde.value = '';
    form.elements.hasta.value = corte.toISOString().slice(0, 10);
  };
  for (const [k, v] of Object.entries(prev)) form.elements.namedItem(k).value = v;
  form.onsubmit = async e => {
    e.preventDefault();
    const filtros = Object.fromEntries(new FormData(form));
    if (filtros.desde && filtros.hasta && filtros.desde > filtros.hasta)
      return preguntar('Revisa las fechas', 'La fecha inicial supera a la final.', 'Cerrar', false, '');
    const alcance = form.elements.carpeta.selectedOptions[0].textContent;
    const resumen = [alcance, filtros.desde && 'Desde ' + filtros.desde, filtros.hasta && 'Hasta ' + filtros.hasta,
      filtros.de && 'De contiene ' + filtros.de, filtros.asunto && 'Asunto contiene ' + filtros.asunto,
      filtros.kb && filtros.kb + ' KiB o más'].filter(Boolean).join(' · ');
    await iniciarLimpieza(id, filtros, resumen);
  };
}

async function iniciarLimpieza(id, filtros, resumen, token = '') {
  let r = await api.limpiar(id, filtros, token);
  if (r.falta_clave) {
    const clave = await preguntar('Contraseña', 'Escribe la del buzón para continuar.', 'Continuar', true);
    if (!clave) return;
    r = await api.limpiar(id, filtros, token, clave);
  }
  if (r.error) return preguntar('No se pudo iniciar', r.error, 'Cerrar', false, '');
  progresoLimpieza(filtros, resumen);
}

async function progresoLimpieza(filtros, resumen) {
  const t = await api.estado_trabajo(), borrar = t.tipo === 'borrado';
  pinta(`<h1>${borrar ? 'Limpiando el servidor' : 'Revisando la copia'}</h1>
    <p class="sub">${esc(t.correo)}</p><p id="avance" role="status"></p>
    <button class="btn claro" id="detener">Detener</button>
    <p class="quieta">${borrar ? 'Se comprueba el contenido antes de borrar. Detener no deshace los lotes anteriores.' : 'No se borrará ningún mensaje durante la revisión.'}</p>`);
  $('detener').onclick = () => { $('detener').disabled = true; api.cancelar(); };
  async function actualizar() {
    const estado = await api.estado_trabajo();
    if (estado.activo) {
      $('avance').textContent = estado.carpeta + (borrar ? ' · ' + miles(estado.hechos) + ' de ' + miles(estado.total) : '');
      sondeo = setTimeout(actualizar, 400);
      return;
    }
    const r = estado.resultado;
    if (borrar || !r.filas) {
      pinta(`${VOLVER}<h1>${r.error || r.problemas ? 'Operación interrumpida' : 'Limpieza terminada'}</h1>
        <p class="sub">${esc(t.correo)}</p>
        <div class="tarjeta"><p>${esc(r.error || r.problemas || '')}</p>
        ${borrar ? `<p>Eliminaciones confirmadas en las carpetas: ${miles(r.borrados)}.</p>
          ${r.pendientes ? `<p class="error">Hay ${miles(r.pendientes)} mensajes sin confirmar. Revisa el servidor antes de repetir.</p>` : ''}
          <p>La copia local sigue intacta. Haz otra copia para actualizar el estado de los mensajes.</p>` : ''}
        </div>`);
      return;
    }
    const n = r.filas.reduce((s, f) => s + f.n, 0);
    const bytes = r.filas.reduce((s, f) => s + f.bytes, 0);
    pinta(`${VOLVER}<h1>Revisar antes de <em>borrar</em></h1>
      <p class="sub">${esc(t.correo)}</p><div class="tarjeta">
      <p>${esc(resumen)}</p><h2>${plural(n, 'mensaje', 'mensajes')} · ${(bytes / 1e6).toLocaleString('es-ES', {maximumFractionDigits: 2})} MB</h2>
      ${r.filas.map(f => `<p><b>${esc(f.nombre)}</b> · ${miles(f.n)} de ${miles(f.total)}${f.omitidos ? ' · sin verificar o ya marcados: ' + miles(f.omitidos) : ''}</p>`).join('')}
      <p class="quieta">Solo se incluyen mensajes con copia comprobada. El tamaño es orientativo. En Gmail y otros servicios con etiquetas, quitar mensajes de una carpeta puede archivarlos sin liberar cuota.</p>
      <div class="fila"><button class="btn claro" id="editar">Cambiar filtros</button>
      ${n ? '<button class="btn naranja" id="eliminar">Borrar del servidor…</button>' : ''}</div></div>`);
    $('editar').onclick = () => limpieza(t.id, filtros);
    if (n) $('eliminar').onclick = async () => {
      if (await preguntar('¿Borrar definitivamente?', `Se eliminarán ${miles(n)} mensajes de ${t.correo}. ${resumen}. Esta operación puede ser irreversible. Se conservarán los EML locales.`, 'Sí, borrar del servidor'))
        iniciarLimpieza(t.id, filtros, resumen, r.token);
    };
  }
  actualizar();
}
