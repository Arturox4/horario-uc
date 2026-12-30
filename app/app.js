"use strict";
/* Horario UC: interfaz de app.py. Todo el calculo pesado esta en el servidor;
   aqui solo se guardan las preferencias (pesos, dias, secciones marcadas) y se dibuja. */

const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const DIAS = ["L", "M", "W", "J", "V", "S"];
const NOMBRE_DIA = {L: "Lunes", M: "Martes", W: "Miércoles", J: "Jueves", V: "Viernes"};
const LETRAS = "ABCDEFGH";
const GRUPOS = {semana: "Tu semana", cupos: "Cupos", ramos: "Los ramos, según BuscaRamos"};
// Niveles de cada criterio: lo que no quieres resta, lo que quieres suma.
const NIVELES_NEG = ["Me da lo mismo", "Puedo vivir con eso", "Ojalá no", "Jamás"];
const NIVELES_POS = ["Me da lo mismo", "Estaría bien", "Ojalá sí", "Sí o sí"];

let INFO = null;            // /api/info
let pesos = {}, dias = [], modo = "vivo", avanzado = false, segundos = 5;
let llenas = new Set(), fijas = new Set();
let res = null, sel = 0, versionVista = 0, pedido = null, vivo = null;

/* ---------- preferencias guardadas en este navegador */
const clave = k => `horario-uc:${INFO.config}:${INFO.semestre}:${k}`;
function leer(k, def) { try { const v = localStorage.getItem(clave(k)); return v == null ? def : JSON.parse(v); } catch (e) { return def; } }
function guardar(k, v) { try { localStorage.setItem(clave(k), JSON.stringify(v)); } catch (e) {} }
const guardarMarcas = () => { guardar("fijas", [...fijas]); guardar("llenas", [...llenas]); };

function aviso(txt) {
  const a = $("#aviso");
  a.textContent = txt;
  a.classList.add("ver");
  clearTimeout(aviso.t);
  aviso.t = setTimeout(() => a.classList.remove("ver"), 2600);
}

async function api(ruta, cuerpo, signal) {
  const r = await fetch(ruta, cuerpo === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(cuerpo), signal});
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.statusText);
  return r.json();
}

/* ---------- arranque */
async function iniciar() {
  INFO = await api("/api/info");
  pesos = {...INFO.pesos_inicio, ...leer("pesos", {})};
  dias = leer("dias", INFO.dias_inicio);
  modo = leer("modo", INFO.modos[0]);
  if (!INFO.modos.includes(modo)) modo = INFO.modos[0];
  avanzado = leer("avanzado", false);
  segundos = Math.max(INFO.min_auto, leer("segundos", INFO.auto.segundos || 5));
  llenas = new Set(leer("llenas", []));
  fijas = new Set(leer("fijas", []));
  versionVista = INFO.version;
  vivo = INFO;
  document.title = `Horario UC, ${INFO.semestre}`;
  $("#tab-plan").onclick = () => verVista("plan");
  $("#tab-ajustes").onclick = () => verVista("ajustes");
  verVista(location.hash === "#ajustes" ? "ajustes" : "plan");
  dibujarAjustes();
  dibujarRamos();
  dibujarVivo();
  dibujarVentana();
  setInterval(dibujarVentana, 30000);
  setInterval(sondear, 2000);
  setInterval(() => vivo && pintarEstadoVivo(), 1000);
  $("#planes").onchange = e => { sel = +e.target.value; dibujarTodo(); };
  $("#b-copiar").onclick = copiarPlan;
  $("#b-bc").onclick = e => res?.opciones[sel] && abrirBuscacursos(res.opciones[sel], e.currentTarget);
  document.addEventListener("keydown", teclas);
  resolver();
}

function verVista(v) {
  $("#vista-plan").hidden = v !== "plan";
  $("#vista-ajustes").hidden = v !== "ajustes";
  $("#tab-plan").setAttribute("aria-selected", v === "plan");
  $("#tab-ajustes").setAttribute("aria-selected", v === "ajustes");
  history.replaceState(null, "", v === "ajustes" ? "#ajustes" : location.pathname);
}

/* ---------- resolver en el servidor (cancela el pedido anterior si llega otro) */
function resolver() {
  if (pedido) pedido.abort();
  pedido = new AbortController();
  $("#grilla").classList.add("cargando");
  api("/api/resolver", {pesos, dias, modo, llenas: [...llenas], fijas: [...fijas]}, pedido.signal)
    .then(r => { res = r; sel = Math.min(sel, Math.max(0, r.opciones.length - 1)); dibujarTodo(); })
    .catch(e => { if (e.name !== "AbortError") aviso("No se pudo calcular: " + e.message); })
    .finally(() => $("#grilla").classList.remove("cargando"));
}
let tResolver = null;
const resolverPronto = () => { clearTimeout(tResolver); tResolver = setTimeout(resolver, 140); };

/* ---------- barra superior: estado en vivo */
function haceCuanto(iso) {
  if (!iso) return null;
  const s = Math.max(0, Math.round((Date.now() - new Date(iso)) / 1000));
  if (s < 60) return `hace ${s} s`;
  if (s < 3600) return `hace ${Math.round(s / 60)} min`;
  if (s < 86400) return `hace ${Math.round(s / 3600)} h`;
  return `del ${new Date(iso).toLocaleDateString("es-CL", {day: "numeric", month: "short"})}`;
}

function dibujarVivo() {
  const e = vivo, on = e.auto.activo;
  $("#vivo").innerHTML = `
    <button class="interruptor" id="b-vivo" aria-pressed="${on}" title="Pide los cupos a buscacursos cada ${segundos} s">
      <span class="punto" aria-hidden="true"></span>En vivo</button>
    <span class="txt" id="vivo-txt"></span>
    <button class="btn icono" id="b-act" aria-label="Actualizar cupos ahora" title="Actualizar cupos ahora">↻</button>`;
  $("#b-act").onclick = async () => {
    const r = await api("/api/actualizar", {});
    if (!r.ok) aviso(r.motivo); else sondear();
  };
  $("#b-vivo").onclick = () => cambiarAuto(!vivo.auto.activo);
  pintarEstadoVivo();
}

function pintarEstadoVivo() {
  const e = vivo, t = $("#vivo-txt");
  if (!t) return;
  const punto = $("#b-vivo .punto");
  punto.className = "punto" + (e.actualizando ? " trabajando" : e.auto.activo && !e.error ? " on" : "");
  $("#b-act").disabled = !!e.actualizando;
  if (e.error) { t.innerHTML = `<span class="err">${esc(e.error)}</span>`; return; }
  const fuente = modo === "banners" ? `Simulación, banner ${INFO.banner}` : null;
  const u = e.ultima_vuelta;
  t.title = u ? `Última vuelta: ${u.siglas} siglas${u.areas ? ` y ${u.areas} áreas de FG` : ""} en ${String(u.segundos).replace(".", ",")} s` +
    (u.sin_respuesta?.length ? `. Sin respuesta (van en la próxima): ${u.sin_respuesta.join(", ")}` : "") : "";
  t.textContent = fuente ? fuente
    : e.actualizando && !e.actualizado ? "Pidiendo cupos…"
    : e.actualizado ? `Cupos ${haceCuanto(e.actualizado)}`
    : `Cupos del archivo ${haceCuanto(e.datos_fecha) || ""}`;
}

async function cambiarAuto(activo) {
  const a = await api("/api/auto", {activo, segundos});
  vivo.auto = a;
  if (activo && modo !== "vivo") { modo = "vivo"; guardar("modo", modo); dibujarAjustes(); resolver(); }
  aviso(activo ? `En vivo: cupos de buscacursos cada ${a.segundos} s.` : "En vivo apagado.");
  dibujarVivo();
}

function dibujarVentana() {
  const div = $("#ventana");
  const vs = (INFO.ventanas || []).map(v => ({ini: new Date(`${v.fecha}T${v.desde}:00`), fin: new Date(`${v.fecha}T${v.hasta}:00`)}));
  const ahora = new Date();
  const abierta = vs.find(v => v.ini <= ahora && ahora < v.fin);
  const prox = vs.find(v => v.ini > ahora);
  div.classList.toggle("abierta", !!abierta);
  const fecha = d => d.toLocaleDateString("es-CL", {weekday: "short", day: "numeric", month: "short"});
  const hora = d => d.toLocaleTimeString("es-CL", {hour: "2-digit", minute: "2-digit", hour12: false});
  if (abierta) {
    div.innerHTML = `<b>Ventana abierta</b>cierra a las ${hora(abierta.fin)} (${Math.ceil((abierta.fin - ahora) / 60000)} min)`;
  } else if (prox) {
    const ms = prox.ini - ahora, d = Math.floor(ms / 86400000), h = Math.floor(ms / 3600000) % 24, m = Math.floor(ms / 60000) % 60;
    const falta = d > 0 ? `${d} d ${h} h` : h > 0 ? `${h} h ${m} min` : `${m} min`;
    div.innerHTML = `<b>Tu ventana en ${falta}</b>${esc(fecha(prox.ini))}, ${hora(prox.ini)}`;
  } else {
    div.innerHTML = "";
  }
}

/* ---------- sondeo del estado en vivo */
async function sondear() {
  let e;
  try { e = await api("/api/estado"); } catch (err) { const t = $("#vivo-txt"); if (t) t.textContent = "Sin conexión con app.py"; return; }
  const cambioAuto = !vivo || e.auto.activo !== vivo.auto.activo;
  vivo = e;
  cambioAuto ? dibujarVivo() : pintarEstadoVivo();
  if (e.version !== versionVista) {
    const nuevos = e.eventos.filter(x => x.hora === e.actualizado);
    versionVista = e.version;
    INFO = await api("/api/info");       // pueden haber cambiado secciones o cupos
    dibujarRamos();
    const llenadas = nuevos.filter(x => x.tipo === "se_lleno");
    if (llenadas.length) aviso(`Se llenaron: ${llenadas.map(x => `${x.sigla} s${x.seccion}`).join(", ")}`);
    resolver();
  }
}

/* ---------- ajustes */
function nivelDe(c, v) { return c.niveles.findIndex(n => Math.abs(n - v) < 1e-6); }
const etiquetas = c => c.base < 0 ? NIVELES_NEG : NIVELES_POS;

const filaVentana = v => `<div><input type="date" name="fecha" aria-label="Fecha" value="${esc(v.fecha)}">
  <input type="time" name="desde" aria-label="Desde" value="${esc(v.desde)}"><input type="time" name="hasta" aria-label="Hasta" value="${esc(v.hasta)}">
  <button class="btn icono" aria-label="Quitar ventana">✕</button></div>`;

function dibujarAjustes() {
  const porGrupo = {};
  INFO.componentes.forEach(c => (porGrupo[c.grupo] ??= []).push(c));
  let h = `<div class="aj-cab"><h2>Qué tanto te importa</h2>
    <label class="avanzado"><input type="checkbox" id="avanzado" ${avanzado ? "checked" : ""}> Modo avanzado</label></div>`;
  for (const [g, comps] of Object.entries(porGrupo)) {
    h += `<section class="grupo"><h3>${esc(GRUPOS[g] || g)}</h3>`;
    for (const c of comps) {
      const v = pesos[c.clave] ?? 0;
      const control = avanzado
        ? `<div class="exacto"><input type="range" id="p-${c.clave}" data-k="${c.clave}" min="${c.min}" max="${c.max}" step="${c.paso}" value="${v}"
             aria-label="${esc(c.nombre)}"><output id="o-${c.clave}"></output></div>`
        : `<div class="niveles" role="radiogroup" aria-label="${esc(c.nombre)}">${etiquetas(c).map((t, i) =>
            `<button role="radio" aria-checked="${nivelDe(c, v) === i}" data-k="${c.clave}" data-i="${i}">${esc(t)}</button>`).join("")}</div>`;
      const aMedida = !avanzado && nivelDe(c, v) < 0 ? `<span class="medida">a medida: ${fmtPeso(v)}</span>` : "";
      h += `<div class="criterio">
        <div class="nombre-c">${esc(c.nombre)}${aMedida}${avanzado ? `<small>${esc(c.ayuda)}</small>` : ""}</div>
        ${control}
        ${c.clave === "dia_libre" ? `<div class="dias" role="group" aria-label="Qué días quieres libres">${DIAS.slice(0, 5).map(d =>
          `<button aria-pressed="${dias.includes(d)}" data-d="${d}" title="${NOMBRE_DIA[d]}">${d === "W" ? "Mi" : d}</button>`).join("")}</div>` : ""}
      </div>`;
    }
    h += `</section>`;
  }
  if (INFO.banners_total) h += `<section class="grupo"><h3>Tu inscripción</h3>
    <div class="criterio"><div class="nombre-c">Tu banner<small>Del 1 al ${INFO.banners_total}, el 1 inscribe primero. Queda solo en este computador.</small></div>
      <label class="seg"><input type="number" id="banner" min="1" max="${INFO.banners_total}" value="${INFO.banner ?? ""}" placeholder="–"></label></div>
    <div class="criterio"><div class="nombre-c">Tus ventanas</div><div class="ventanas-e" id="ventanas-e">${INFO.ventanas.map(filaVentana).join("")}</div></div>
    <div class="fila-btn"><button class="btn" id="v-mas">Agregar ventana</button><button class="btn fuerte" id="v-guardar">Guardar</button></div></section>`;
  h += `<section class="grupo"><h3>Puntos de partida</h3><div class="fila-btn">${Object.keys(INFO.presets).map(p =>
      `<button class="btn" data-p="${esc(p)}">${esc(p)}</button>`).join("")}</div>
    <div class="fila-btn"><button class="btn" id="p-reset">Volver a mis pesos</button>
      <button class="btn fuerte" id="p-guardar">Guardar como mis pesos</button></div></section>
    <section class="grupo"><h3>Cupos</h3>
      <div class="criterio"><div class="nombre-c">Qué cupos usar</div>
        <div class="niveles dos" role="radiogroup" aria-label="Qué cupos usar">${INFO.modos.map(m =>
          `<button role="radio" aria-checked="${m === modo}" data-m="${m}">${m === "banners" ? `Simulación, banner ${INFO.banner}` : "Los de ahora"}</button>`).join("")}</div></div>
      <div class="criterio"><div class="nombre-c">En vivo, actualizar cada</div>
        <label class="seg"><input type="number" id="segundos" min="${INFO.min_auto}" max="600" value="${segundos}"> segundos</label></div>
    </section>`;
  const div = $("#ajustes");
  div.innerHTML = h;

  if (INFO.banners_total) {
    const caja = $("#ventanas-e");
    const enlazar = () => caja.querySelectorAll("button").forEach(b => b.onclick = () => b.parentElement.remove());
    enlazar();
    $("#v-mas").onclick = () => { caja.insertAdjacentHTML("beforeend", filaVentana({})); enlazar(); };
    $("#v-guardar").onclick = async () => {
      const ventanas = [...caja.children].map(f => Object.fromEntries([...f.querySelectorAll("input")].map(i => [i.name, i.value])));
      if (ventanas.some(v => !v.fecha || !v.desde || !v.hasta)) { aviso("Completa la fecha y las horas de cada ventana."); return; }
      try { INFO = await api("/api/personales", {banner: +$("#banner").value || null, ventanas}); }
      catch (e) { aviso("No se pudo guardar: " + e.message); return; }
      modo = INFO.modos[0]; guardar("modo", modo); vivo = INFO; versionVista = INFO.version;
      dibujarAjustes(); dibujarVentana(); pintarEstadoVivo(); resolver(); aviso("Guardado en este computador.");
    };
  }
  $("#avanzado").onchange = e => { avanzado = e.target.checked; guardar("avanzado", avanzado); dibujarAjustes(); };
  div.querySelectorAll(".niveles [data-k]").forEach(b => b.onclick = () => {
    const c = INFO.componentes.find(x => x.clave === b.dataset.k);
    pesos[c.clave] = c.niveles[+b.dataset.i];
    guardar("pesos", pesos); dibujarAjustes(); resolverPronto();
  });
  div.querySelectorAll('input[type="range"]').forEach(inp => {
    pintarValor(inp.dataset.k);
    inp.oninput = () => { pesos[inp.dataset.k] = +inp.value; pintarValor(inp.dataset.k); guardar("pesos", pesos); resolverPronto(); };
  });
  div.querySelectorAll(".dias button").forEach(b => b.onclick = () => {
    const d = b.dataset.d;
    dias = dias.includes(d) ? dias.filter(x => x !== d) : [...dias, d];
    b.setAttribute("aria-pressed", dias.includes(d));
    guardar("dias", dias); resolver();
  });
  div.querySelectorAll("[data-p]").forEach(b => b.onclick = () => {
    pesos = {...INFO.pesos_inicio, ...INFO.presets[b.dataset.p]}; guardar("pesos", pesos); dibujarAjustes(); resolver();
    aviso(`Punto de partida: ${b.dataset.p}.`);
  });
  div.querySelectorAll("[data-m]").forEach(b => b.onclick = () => {
    modo = b.dataset.m; guardar("modo", modo); dibujarAjustes(); pintarEstadoVivo(); resolver();
  });
  $("#segundos").onchange = e => {
    segundos = Math.max(INFO.min_auto, +e.target.value || INFO.min_auto); e.target.value = segundos;
    guardar("segundos", segundos);
    if (vivo.auto.activo) cambiarAuto(true); else dibujarVivo();
  };
  $("#p-reset").onclick = () => { pesos = {...INFO.pesos_inicio}; guardar("pesos", pesos); dibujarAjustes(); resolver(); };
  $("#p-guardar").onclick = async () => {
    const r = await api("/api/pesos", {pesos}); INFO.pesos_inicio = {...pesos};
    aviso(`Guardados en ${r.archivo}.`); dibujarAjustes();
  };
}
const fmtPeso = v => (v > 0 ? "+" : "") + (Math.round(v * 100) / 100).toLocaleString("es-CL");
function pintarValor(k) {
  const o = $("#o-" + k), v = pesos[k] ?? 0;
  o.textContent = fmtPeso(v);
  o.classList.toggle("cero", v === 0);
}

/* ---------- tus ramos: agregar, quitar y elegir que cursos o secciones te sirven */
const plural = (n, uno, varios) => `${n.toLocaleString("es-CL")} ${n === 1 ? uno : varios}`;
const sinTildes = t => t.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
const resena = c => c.resenas ? `${c.positivas} % positivas de ${plural(c.resenas, "reseña", "reseñas")}` : "sin reseñas";

/* Lo que se guarda de cada ramo (los cursos y secciones los pone el servidor). */
const soloRamos = () => INFO.ramos.map(({id, nombre, lista, opciones, solo}) => ({id, nombre, lista, opciones, solo}));

async function guardarRamos(ramos) {
  try {
    INFO = await api("/api/ramos", {ramos});
  } catch (e) { aviso("No se pudo guardar: " + e.message); return false; }
  vivo = INFO; versionVista = INFO.version; sel = 0;
  dibujarRamos();
  resolver();
  return true;
}

function resumenRamo(r) {
  const nSecs = r.cursos.reduce((n, c) => n + c.secciones.length, 0);
  if (!r.cursos.length) return "Sin secciones este semestre";
  const secs = r.cursos.flatMap(c => c.secciones.map(s => ({...s, sigla: c.sigla})));
  const elegidas = secs.filter(s => r.solo.includes(s.nrc));
  const cursos = r.cursos.filter(c => r.solo.includes(c.sigla));
  const unico = r.cursos.length === 1;
  if (!elegidas.length && !cursos.length) return unico ? `${r.cursos[0].sigla}, ${plural(nSecs, "sección", "secciones")}` : `Cualquiera de ${r.cursos.length}`;
  if (elegidas.length + cursos.length === 1) return cursos.length ? `${cursos[0].sigla} ${cursos[0].nombre}` : `${elegidas[0].sigla} s${elegidas[0].seccion}`;
  if (!elegidas.length) return `${cursos.length} de ${r.cursos.length} cursos`;
  return unico ? `${elegidas.length} de ${nSecs} secciones` : `${elegidas.length + cursos.length} opciones marcadas`;
}

function dibujarRamos() {
  const div = $("#ramos");
  div.innerHTML = INFO.ramos.map(r => `<div class="ramo${r.solo.length ? " elegido" : ""}" style="--rc:${colorRamo(r.ramo)}">
      <button class="ramo-abrir" data-abrir="${esc(r.id)}" title="Elegir cursos o secciones"><b>${esc(r.nombre)}</b><span>${esc(resumenRamo(r))}</span></button>
      <button class="ramo-quitar" data-sacar="${esc(r.id)}" aria-label="Quitar ${esc(r.nombre)}" title="Quitar">✕</button></div>`).join("") +
    (INFO.ramos.length < INFO.max_ramos ? `<button class="ramo-nuevo" id="b-agregar">+ Agregar ramo</button>` : "");
  div.querySelectorAll("[data-abrir]").forEach(b => b.onclick = () => abrirRamo(b.dataset.abrir));
  div.querySelectorAll("[data-sacar]").forEach(b => b.onclick = async () => {
    const r = INFO.ramos.find(x => x.id === b.dataset.sacar);
    if (await guardarRamos(soloRamos().filter(x => x.id !== r.id))) aviso(`${r.nombre} quedó fuera del horario.`);
  });
  const nuevo = $("#b-agregar");
  if (nuevo) nuevo.onclick = abrirBuscador;
}

function abrirDialogo(titulo, ayuda, buscar, alCerrar) {
  const d = $("#dialogo");
  $("#dlg-titulo").textContent = titulo;
  $("#dlg-ayuda").textContent = ayuda;
  const b = $("#dlg-buscar");
  b.value = ""; b.hidden = !buscar; b.placeholder = buscar || ""; b.setAttribute("aria-label", buscar || "");
  $("#dlg-cerrar").textContent = alCerrar ? "Listo" : "Cerrar";
  $("#dlg-cerrar").onclick = () => d.close();
  d.onclick = e => { if (e.target === d) d.close(); };
  d.onclose = alCerrar || null;
  d.showModal();
  if (buscar) b.focus();
  return {lista: $("#dlg-lista"), buscador: b};
}

/* Elegir dentro de un ramo. Marcar un curso = cualquiera de sus secciones. Se recalcula al cerrar. */
function abrirRamo(id) {
  const r = INFO.ramos.find(x => x.id === id);
  const solo = new Set(r.solo), antes = [...solo].sort().join();
  const unico = r.cursos.length === 1;
  const {lista, buscador} = abrirDialogo(r.nombre,
    unico ? "Marca las secciones que te sirven. Si no marcas ninguna, se comparan todas."
          : "Marca los cursos que te interesan. Si no marcas ninguno, se comparan todos.",
    r.cursos.length > 8 ? "Filtrar por sigla, nombre o profesor" : "",
    () => {
      if ([...solo].sort().join() === antes) return;
      guardarRamos(soloRamos().map(x => x.id === id ? {...x, solo: [...solo]} : x));
    });
  const horario = s => s.bloques.filter(b => b[2] !== "AYU").map(b => (b[0] === "W" ? "Mi" : b[0]) + b[1]).join(" ") || "sin horario";
  const seccionHtml = (c, s) => `<label class="op sec-op"><input type="checkbox" data-nrc="${esc(s.nrc)}" data-de="${esc(c.sigla)}" ${solo.has(s.nrc) ? "checked" : ""}>
      <span><b>Sección ${esc(s.seccion)}</b> ${esc(s.profesor || "sin profesor")}<small>${esc(horario(s))}, ${s.disp ?? 0} de ${s.total ?? "?"} cupos, NRC ${esc(s.nrc)}</small></span></label>`;
  const abiertos = new Set();
  const pintar = () => {
    const q = sinTildes(buscador.value).split(/\s+/).filter(Boolean);
    const xs = r.cursos.filter(c => { const t = sinTildes(`${c.sigla} ${c.nombre} ${c.secciones.map(s => s.profesor).join(" ")}`); return q.every(p => t.includes(p)); })
      .sort((a, b) => estaba.has(b.sigla) - estaba.has(a.sigla));
    lista.innerHTML = !r.cursos.length ? `<p class="nada">Este semestre no hay secciones que puedas tomar.</p>`
      : !xs.length ? `<p class="nada">Ningún curso calza con esa búsqueda.</p>`
      : unico ? r.cursos[0].secciones.map(s => seccionHtml(r.cursos[0], s)).join("")
      : xs.map(c => `<div class="curso"><label class="op"><input type="checkbox" data-sigla="${esc(c.sigla)}" ${solo.has(c.sigla) ? "checked" : ""}>
          <span><b>${esc(c.sigla)}</b> ${esc(c.nombre)}<small>${c.creditos ?? "?"} créditos, ${esc(resena(c))}${c.fuera_de_lista ? `. <em>No aparece en la lista oficial: confírmalo</em>` : ""}</small></span></label>
          <details data-c="${esc(c.sigla)}" ${abiertos.has(c.sigla) ? "open" : ""}><summary>${plural(c.secciones.length, "sección", "secciones")}</summary>${c.secciones.map(s => seccionHtml(c, s)).join("")}</details></div>`).join("");
    lista.querySelectorAll("details").forEach(d => d.ontoggle = () => d.open ? abiertos.add(d.dataset.c) : abiertos.delete(d.dataset.c));
  };
  const estaba = new Set(r.cursos.filter(c => solo.has(c.sigla) || c.secciones.some(s => solo.has(s.nrc))).map(c => c.sigla));   // los ya elegidos, primero
  lista.onclick = null;
  lista.onchange = e => {
    const {sigla, nrc, de} = e.target.dataset;
    const curso = r.cursos.find(c => c.sigla === (sigla || de));
    e.target.checked ? solo.add(sigla || nrc) : solo.delete(sigla || nrc);
    // curso completo y secciones sueltas del mismo curso no conviven: manda lo ultimo que marcaste
    if (e.target.checked) sigla ? curso.secciones.forEach(s => solo.delete(s.nrc)) : solo.delete(de);
    lista.querySelectorAll("input").forEach(i => { i.checked = solo.has(i.dataset.sigla || i.dataset.nrc); });
  };
  buscador.oninput = pintar;
  pintar();
}

/* Agregar un ramo buscando en todo el catalogo del semestre. */
function abrirBuscador() {
  const {lista, buscador} = abrirDialogo("Agregar ramo", "", "Sigla, nombre, área o profesor", null);
  let turno = 0;
  const listas = () => `<h3>Uno de una lista</h3>` + INFO.listas.filter(l => l.opciones).map(l =>
    `<button class="op agregar" data-lista="${esc(l.lista)}"><span><b>${esc(l.nombre)}</b><small>Compara los ${l.opciones} que se dictan este semestre</small></span><i>Agregar</i></button>`).join("") +
    `<button class="enlace" id="b-restablecer">Volver a los ramos de partida</button>`;
  const pintar = async () => {
    const q = buscador.value.trim(), mio = ++turno;
    if (q.length < 2) {
      lista.innerHTML = listas();
      $("#b-restablecer").onclick = async () => { $("#dialogo").close(); if (await guardarRamos(null)) aviso("Volvieron los ramos de partida."); };
      return;
    }
    let r;
    try { r = await api("/api/buscar?q=" + encodeURIComponent(q)); } catch (e) { aviso("No se pudo buscar: " + e.message); return; }
    if (mio !== turno) return;           // ya escribiste otra cosa
    const puestos = new Set(INFO.ramos.filter(x => !x.lista).flatMap(x => x.opciones));
    lista.innerHTML = r.cursos.map(c => {
      const ya = puestos.has(c.sigla), no = !c.disponibles;
      const donde = no ? `Solo en ${c.campus.join(", ") || "otro campus"}` : plural(c.disponibles, "sección", "secciones");
      return `<button class="op agregar" data-sigla="${esc(c.sigla)}" data-nombre="${esc(c.nombre)}" ${ya || no ? "disabled" : ""}>
        <span><b>${esc(c.sigla)}</b> ${esc(c.nombre)}<small>${c.creditos ?? "?"} créditos, ${esc(donde)}, ${esc(resena(c))}${c.areas.length ? `, OFG ${esc(c.areas.join(", "))}` : ""}</small></span>
        <i>${ya ? "Ya está" : no ? "" : "Agregar"}</i></button>`;
    }).join("") + (r.total > r.cursos.length ? `<p class="nada">Se muestran ${r.cursos.length} de ${r.total}. Escribe algo más específico.</p>` : "")
      || `<p class="nada">Ningún curso de ${esc(INFO.semestre)} calza con “${esc(q)}”.</p>`;
  };
  lista.onchange = null;
  lista.onclick = async e => {
    const b = e.target.closest(".agregar");
    if (!b || b.disabled) return;
    const {sigla, lista: l} = b.dataset;
    const base = sigla || l;
    let id = base, n = 2;
    while (INFO.ramos.some(x => x.id === id)) id = `${base}_${n++}`;
    const nombre = sigla ? b.dataset.nombre : INFO.listas.find(x => x.lista === l).nombre + (INFO.ramos.some(x => x.lista === l) ? ` ${INFO.ramos.filter(x => x.lista === l).length + 1}` : "");
    lista.querySelectorAll("button").forEach(x => { x.disabled = true; });
    $("#dialogo").close();
    if (await guardarRamos([...soloRamos(), {id, nombre, lista: l || null, opciones: sigla ? [sigla] : [], solo: []}])) aviso(`Agregado: ${nombre}.`);
  };
  let espera = null;
  buscador.oninput = () => { clearTimeout(espera); espera = setTimeout(pintar, 150); };
  pintar();
}

function dibujarRecorte() {
  const p = $("#recorte"), xs = Object.entries(res.recorte || {});
  p.hidden = !xs.length;
  if (xs.length) p.textContent = `Son demasiadas combinaciones para compararlas todas. Se usaron las secciones con mejor puntaje: ${
    xs.map(([r, [n, de]]) => `${INFO.ramos.find(x => x.id === r)?.nombre || r}, ${n} de ${de}`).join("; ")}. Marca las que te interesan y entran todas.`;
}

/* ---------- vista del plan */
function colorRamo(r) { return `var(--r${INFO.ramos.findIndex(x => x.ramo === r) % 7})`; }
const fmt = v => (Math.round(v * 10) / 10).toLocaleString("es-CL", {minimumFractionDigits: 1, maximumFractionDigits: 1});
const pct = p => `${Math.round(p * 100)} %`;
const nombreSec = s => `${s.sigla} s${s.seccion}`;

/* El servidor pide cada pocos segundos solo las siglas del plan que estas mirando. */
let focoEnviado = "";
function enviarFoco() {
  const op = res?.opciones[sel];
  const siglas = op ? [...new Set(op.secciones.filter(s => !fijas.has(s.nrc)).map(s => s.sigla))] : [];
  const k = siglas.join(" ");
  if (k === focoEnviado) return;
  focoEnviado = k;
  api("/api/foco", {siglas}).catch(() => { focoEnviado = ""; });
}

function dibujarTodo() {
  dibujarRecorte();
  enviarFoco();
  dibujarPlanes();
  dibujarGrilla();
  dibujarBarras();
  dibujarRiel();
  dibujarAlerta();
}

function dibujarPlanes() {
  const s = $("#planes");
  const hay = res.opciones.length > 0;
  $("#b-copiar").disabled = $("#b-bc").disabled = s.disabled = !hay;
  if (!hay) { s.innerHTML = `<option>Sin planes</option>`; $("#seguro").textContent = ""; return; }
  const a = res.opciones[0];
  // cada plan dice en que se diferencia del A
  const dif = o => o.secciones.filter((x, j) => x.nrc !== a.secciones[j].nrc).map(nombreSec).join(", ");
  s.innerHTML = res.opciones.map((o, i) =>
    `<option value="${i}" ${i === sel ? "selected" : ""}>Plan ${LETRAS[i]}, ${fmt(o.total)} pts${i ? `: ${esc(dif(o))}` : ""}</option>`).join("");
  const op = res.opciones[sel];
  const cred = Object.fromEntries(INFO.ramos.flatMap(r => r.cursos.map(c => [c.sigla, c.creditos || 0])));
  const suma = op.secciones.reduce((n, x) => n + (cred[x.sigla] || 0), 0);
  $("#seguro").textContent = `${suma} créditos` + (op.prob != null ? `, ${pct(op.prob)} de que todo tenga cupo` : "");
  const n = op.secciones.filter(x => !fijas.has(x.nrc)).length;
  $("#b-copiar").textContent = n ? `Copiar ${n} NRC` : "Todo inscrito";
  $("#b-copiar").disabled = !n;
}

function riesgoSeccion(s) {
  if (s.prob != null) return s.prob < 0.9;
  return (s.disp ?? 0) <= INFO.riesgo_umbral;
}

function dibujarGrilla() {
  const g = $("#grilla");
  if (!res.opciones.length) {
    g.style.gridTemplateColumns = "1fr";
    g.innerHTML = `<div class="vacio">${!INFO.ramos.length ? "Agrega tus ramos arriba para armar el horario."
      : res.sin_candidatos.length
      ? `No queda ninguna sección disponible para ${esc(res.sin_candidatos.map(id => INFO.ramos.find(x => x.id === id)?.nombre || id).join(", "))}. Marca más opciones en ese ramo, desmarca alguna sección llena o cambia los cupos que se usan en Ajustes.`
      : "Ninguna combinación calza con las secciones marcadas. Marca más opciones o quita algún ramo de arriba."}</div>`;
    $("#leyenda").innerHTML = "";
    return;
  }
  const op = res.opciones[sel];
  const usados = new Set(op.secciones.flatMap(s => s.bloques.map(b => b.dia)));
  const dias_ = DIAS.filter(d => d !== "S" || usados.has("S"));
  const celdas = {};
  op.secciones.forEach(s => s.bloques.forEach(b => (celdas[b.dia + b.modulo] ??= []).push({s, b})));
  g.style.gridTemplateColumns = `52px repeat(${dias_.length}, minmax(64px, 1fr))`;
  let h = `<div></div>` + dias_.map(d => `<div class="cab">${INFO.dia_nombre[d]}</div>`).join("");
  for (let m = 1; m <= 9; m++) {
    if (m === 5) h += `<div></div><div class="almuerzo">almuerzo</div>`;
    h += `<div class="hora"><b>${m}</b>${INFO.modulo_hora[m].split(/[–-]/)[0]}</div>`;
    for (const d of dias_) {
      const xs = celdas[d + m] || [];
      h += `<div class="celda${xs.length > 1 ? " tope" : ""}"${xs.length > 1 ? ' title="Tope permitido"' : ""}>` + xs.map(({s, b}) =>
        `<div class="blq${b.inv ? " inv" : ""}${riesgoSeccion(s) ? " riesgo" : ""}${fijas.has(s.nrc) ? " fija" : ""}" style="--rc:${colorRamo(s.ramo)}"
          title="${esc(s.nombre)}, sección ${esc(s.seccion)}${b.sala ? ", sala " + esc(b.sala) : ""}${b.inv ? ". No cuenta para el puntaje" : ""}">
          <div class="s">${esc(s.sigla)}</div><div class="t">${esc(INFO.tipo_nombre[b.tipo] || b.tipo)}</div></div>`).join("") + `</div>`;
    }
  }
  g.innerHTML = h;
  $("#leyenda").innerHTML = `<span><i class="k inv"></i>No cuenta para el puntaje</span>
    <span><i class="k riesgo"></i>Puede llenarse</span><span><i class="k tope"></i>Tope permitido</span>`;
  $("#leyenda").title = `No cuenta: ${INFO.invisibles_txt}. ${res.combinaciones.toLocaleString("es-CL")} combinaciones, ${res.ms} ms.`;
}

function dibujarBarras() {
  const div = $("#barras");
  if (!res.opciones.length) { div.innerHTML = ""; return; }
  const op = res.opciones[sel];
  const nombres = Object.fromEntries(INFO.componentes.map(c => [c.clave, c.nombre]));
  nombres.profesores = "Profesores"; nombres.facilidad = "Facilidad";
  const filas = Object.entries(op.desglose).filter(([, v]) => Math.abs(v) >= 0.05).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1]));
  const max = Math.max(1, ...filas.map(([, v]) => Math.abs(v)));
  div.innerHTML = filas.map(([k, v]) => `<span>${esc(nombres[k] || k)}</span>
    <span class="eje" aria-hidden="true"><span class="b ${v >= 0 ? "pos" : "neg"}" style="width:${Math.abs(v) / max * 50}%"></span></span>
    <span class="v">${v > 0 ? "+" : ""}${fmt(v)}</span>`).join("") +
    `<span class="tot">Total</span><span class="tot"></span><span class="v tot">${fmt(op.total)}</span>`;
}

function cupoCorto(s) {
  if (s.prob != null) return `~${s.disp} libres en tu banner`;
  return `${s.disp ?? 0} de ${s.total ?? "?"} libres`;
}

function consecuencia(f) {
  if (f.perdida == null) return `<span class="mal">Si se llena no queda otro plan</span>`;
  const otros = f.cambios.filter(c => c.ramo !== f.ramo);
  const propio = f.cambios.find(c => c.ramo === f.ramo);
  const destino = [propio ? `s${propio.seccion}` : null, otros.length ? `${otros.length} ramo${otros.length > 1 ? "s" : ""} más cambia${otros.length > 1 ? "n" : ""}` : null]
    .filter(Boolean).join(" y ");
  const titulo = f.cambios.map(nombreSec).join(", ");
  return `<span title="Plan si se llena: ${esc(titulo)}">Si se llena: ${f.perdida >= 0.05 ? `<b>−${fmt(f.perdida)} pts</b>, ` : "casi igual, "}${esc(destino)}</span>`;
}

function dibujarRiel() {
  const div = $("#riel");
  const marcadas = dibujarMarcadas();
  if (!res.opciones.length) { div.innerHTML = marcadas + dibujarCambios(); enlazarRiel(); return; }
  const op = res.opciones[sel];
  const porRamo = Object.fromEntries(op.secciones.map(s => [s.ramo, s]));
  const inscritas = op.secciones.filter(s => fijas.has(s.nrc));
  const fila = (s, f, n) => `<li class="sec${f ? "" : " hecha"}" style="--rc:${colorRamo(s.ramo)}">
      <span class="n" aria-hidden="true">${f ? n : "✓"}</span>
      <div class="cuerpo-sec">
        <div class="linea1"><b title="${esc(s.nombre)}, ${esc(s.profesores.join(", ") || "sin profesor")}">${esc(nombreSec(s))}</b>
          <button class="nrc" data-copiar="${esc(s.nrc)}" title="Copiar NRC">${esc(s.nrc)}</button>
          ${f ? `<span class="riesgo-p ${f.p_llena >= 0.3 ? "alto" : f.p_llena >= 0.1 ? "medio" : ""}" title="${esc(cupoCorto(s))}">${pct(f.p_llena)}</span>` : ""}</div>
        <div class="linea2">${f ? consecuencia(f) : "Inscrita"}</div>
      </div>
      <span class="toggles">
        <button class="tg ins" aria-pressed="${fijas.has(s.nrc)}" data-fija="${esc(s.nrc)}" title="Ya la inscribiste: queda fija">Inscrita</button>
        ${f ? `<button class="tg lle" data-llena="${esc(s.nrc)}" title="Se acabaron los cupos: pasa al siguiente plan">Se llenó</button>` : ""}
      </span></li>`;
  div.innerHTML = `<h2>Orden para inscribir</h2>
    <p class="sub">Primero lo que más pierdes si te lo ganan. El % es la probabilidad de que se llene antes.</p>
    <ol class="orden">${op.orden.map((f, i) => fila(porRamo[f.ramo], f, i + 1)).join("")}${inscritas.map(s => fila(s, null)).join("")}</ol>
    ${marcadas}${dibujarCambios(op)}`;
  enlazarRiel();
}

function dibujarMarcadas() {
  if (!llenas.size) return "";
  const nombre = nrc => {
    for (const o of res.opciones) for (const s of o.secciones) if (s.nrc === nrc) return nombreSec(s);
    const e = (INFO.eventos || []).find(x => x.nrc === nrc);
    return e ? `${e.sigla} s${e.seccion}` : `NRC ${nrc}`;
  };
  return `<div class="marcadas"><h3>Marcadas como llenas</h3>${[...llenas].map(n =>
      `<span class="chip">${esc(nombre(n))}<button data-quitar="${esc(n)}" aria-label="Desmarcar ${esc(nombre(n))}">✕</button></span>`).join("")}
    <button class="btn chico" id="b-limpiar">Desmarcar todo</button></div>`;
}

function dibujarCambios(op) {
  const ev = INFO.eventos || [];
  if (!ev.length) return "";
  const mias = new Set(op ? op.secciones.map(s => s.nrc) : []);
  const txt = {se_lleno: "se llenó", bajo: "bajó", subio: "subió"};
  return `<div class="cambios"><h3>Cambios en los cupos</h3><ol>${ev.slice(0, 40).map(e => `<li class="${e.tipo}${mias.has(e.nrc) ? " mio" : ""}">
      <span class="h">${esc(e.hora.slice(11, 19))}</span><span>${esc(e.sigla)} s${esc(e.seccion)} <span class="q">${txt[e.tipo]}</span></span>
      <span>${e.antes} → ${e.ahora}</span></li>`).join("")}</ol></div>`;
}

function enlazarRiel() {
  const div = $("#riel");
  div.querySelectorAll("[data-fija]").forEach(b => b.onclick = () => {
    const n = b.dataset.fija;
    fijas.has(n) ? fijas.delete(n) : (fijas.add(n), llenas.delete(n));
    guardarMarcas(); resolver();
  });
  div.querySelectorAll("[data-llena]").forEach(b => b.onclick = () => {
    llenas.add(b.dataset.llena); fijas.delete(b.dataset.llena);
    guardarMarcas(); aviso("Marcada como llena. Buscando el siguiente plan…"); resolver();
  });
  div.querySelectorAll("[data-quitar]").forEach(b => b.onclick = () => { llenas.delete(b.dataset.quitar); guardarMarcas(); resolver(); });
  div.querySelectorAll("[data-copiar]").forEach(b => b.onclick = () => copiar(b.dataset.copiar, `NRC ${b.dataset.copiar} copiado.`));
  const limpiar = $("#b-limpiar");
  if (limpiar) limpiar.onclick = () => { llenas.clear(); guardarMarcas(); resolver(); };
}

function dibujarAlerta() {
  const a = $("#alerta");
  const op = res.opciones[sel];
  const afectadas = (INFO.eventos || []).filter(e => e.tipo === "se_lleno" && !fijas.has(e.nrc) && !llenas.has(e.nrc)
    && op && op.secciones.some(s => s.nrc === e.nrc));
  if (!afectadas.length) { a.hidden = true; return; }
  a.hidden = false;
  a.innerHTML = `<b>Se llenó ${esc(afectadas.map(e => `${e.sigla} s${e.seccion}`).join(", "))}</b>, que está en este plan. Márcala con "Se llenó".`;
}

/* ---------- acciones */
async function copiar(txt, msj) {
  try { await navigator.clipboard.writeText(txt); }
  catch (e) { const t = document.createElement("textarea"); t.value = txt; document.body.append(t); t.select(); document.execCommand("copy"); t.remove(); }
  aviso(msj);
}

function copiarPlan() {
  const op = res?.opciones[sel];
  if (!op) return;
  // en el orden recomendado
  const porRamo = Object.fromEntries(op.secciones.map(s => [s.ramo, s]));
  const nrcs = op.orden.map(f => porRamo[f.ramo].nrc);
  if (nrcs.length) copiar(nrcs.join(" "), `Copiados ${nrcs.length} NRC en orden: ${nrcs.join(" ")}`);
}

/* Agrega las secciones a "Mi horario" de buscacursos navegando una ventana propia
   (miHorario.inc.php?accion=add, lo mismo que su boton "Agregar"). */
function abrirBuscacursos(op, btn) {
  const base = "https://buscacursos.uc.cl/";
  const inicio = `${base}?cxml_semestre=${encodeURIComponent(INFO.semestre)}`;
  const urls = [inicio, ...op.secciones.map(s =>
    `${base}miHorario.inc.php?accion=add&sigla=${encodeURIComponent(s.sigla)}&seccion=${encodeURIComponent(s.seccion)}`), inicio];
  const w = window.open(urls[0], "buscacursos_horario");
  if (!w) { aviso("El navegador bloqueó la ventana. Permite ventanas emergentes para esta página."); return; }
  let i = 1;
  btn.disabled = true;
  const paso = () => {
    if (i >= urls.length || w.closed) { btn.disabled = false; btn.textContent = "Abrir en buscacursos"; return; }
    btn.textContent = i < urls.length - 1 ? `Agregando ${i} de ${urls.length - 2}…` : "Abriendo Mi horario…";
    w.location.href = urls[i++];
    setTimeout(paso, 1500);
  };
  setTimeout(paso, 1500);
}

function teclas(e) {
  if (e.target.matches("input, textarea, select") || e.ctrlKey || e.metaKey || e.altKey || !res) return;
  const n = parseInt(e.key, 10);
  if (n >= 1 && n <= res.opciones.length) { sel = n - 1; dibujarTodo(); }
  else if (e.key === "c") copiarPlan();
}

iniciar().catch(e => {
  document.body.insertAdjacentHTML("afterbegin",
    `<div class="vacio" style="margin:20px">No se pudo conectar con app.py (${esc(e.message)}). Ábrelo con <b>python app.py</b>.</div>`);
});
