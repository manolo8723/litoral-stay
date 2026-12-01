const $ = s => document.querySelector(s);
let csrf = "";
let yo = {};
let listaCabanas = [];

function avisar(texto, error = false) {
  $("#mensaje").textContent = texto;
  $("#mensaje").className = error ? "error" : "";
}

function verVista(nombre) {
  for (const v of document.querySelectorAll(".vista")) v.hidden = v.id !== "vista-" + nombre;
  for (const b of document.querySelectorAll("#menu button")) {
    if (b.dataset.vista === nombre) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  }
}
document.querySelectorAll("#menu button").forEach(b =>
  b.onclick = () => { avisar(""); verVista(b.dataset.vista); });

function mostrar(conSesion) {
  document.body.classList.toggle("sin-sesion", !conSesion);
  $("#menu").hidden = !conSesion;
  if (!conSesion) verVista("reservas");
  $("#login").hidden = conSesion;
  $("#registro").hidden = $("#recuperar").hidden = true;
  $("#panel").hidden = $("#salir").hidden = !conSesion;
  if (!conSesion) {
    yo = {};
    $("#quien").textContent = "";
    $("#reservas").replaceChildren();
    $("#usuarios").replaceChildren();
    document.querySelectorAll("[data-admin]").forEach(e => e.hidden = true);
  }
}

async function api(ruta, metodo = "GET", datos) {
  const r = await fetch("/api/" + ruta, {
    method: metodo,
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
    body: datos && JSON.stringify(datos)
  });
  const json = r.status === 204 ? null : await r.json().catch(() => ({}));
  if (!r.ok) {
    if (r.status === 401) mostrar(false);
    throw new Error(json?.error || "Error del servidor");
  }
  return json;
}

function filaUsuario(u) {
  const tr = document.createElement("tr");
  [u.usuario, u.correo || "", u.telefono || ""].forEach(v => tr.insertCell().textContent = v);
  const rol = document.createElement("select");
  rol.append(new Option("Administrador", "admin"), new Option("Recepcionista", "recepcionista"));
  rol.value = u.rol;
  rol.onchange = async () => {
    if (!confirm(`¿Cambiar el rol de ${u.usuario}?`)) { rol.value = u.rol; return; }
    try { await api(`usuarios/${u.id}/rol`, "PUT", { rol: rol.value }); await cargar(); avisar("Rol actualizado"); }
    catch (e) { rol.value = u.rol; avisar(e.message, true); }
  };
  tr.insertCell().append(rol);
  const recuperar = document.createElement("button");
  recuperar.textContent = "Generar código";
  recuperar.onclick = async () => {
    try {
      const r = await api(`usuarios/${u.id}/recuperacion`, "POST");
      prompt(`Código para ${u.usuario} (dura 15 minutos, un solo uso). Cópialo:`, r.codigo);
    } catch (e) { avisar(e.message, true); }
  };
  tr.insertCell().append(recuperar);
  const celda = tr.insertCell();
  if (u.id !== yo.id) {
    const eliminar = document.createElement("button");
    eliminar.textContent = "Eliminar";
    eliminar.className = "anular";
    eliminar.onclick = async () => {
      if (!confirm(`¿Eliminar la cuenta ${u.usuario}? No se puede deshacer.`)) return;
      try { await api("usuarios/" + u.id, "DELETE"); await cargar(); avisar("Cuenta eliminada"); }
      catch (e) { avisar(e.message, true); }
    };
    celda.append(eliminar);
  } else {
    celda.textContent = "Tu cuenta";
  }
  return tr;
}

async function cargar() {
  // La pantalla se adapta al rol actual; el servidor es quien aplica los permisos
  yo = await api("sesion");
  const esAdmin = yo.rol === "admin";
  $("#quien").textContent = `${yo.usuario} (${esAdmin ? "Administrador" : "Recepcionista"})`;
  document.querySelectorAll("[data-admin]").forEach(e => e.hidden = !esAdmin);
  const actual = document.querySelector("#menu [aria-current]");
  verVista(actual && !actual.hidden ? actual.dataset.vista : "reservas");
  $("#usuarios").replaceChildren(...(esAdmin ? (await api("usuarios")).map(filaUsuario) : []));
  const [cabanas, reservas] = await Promise.all([api("cabanas"), api("reservas")]);
  const opciones = cabanas.map(c =>
    new Option(`${etiqueta(c)} (${c.capacidad > 1 ? "1 a " : ""}${textoPersonas(c.capacidad)}, $${c.precio.toLocaleString("es-CL")})`, c.id));
  const elegida = $("[name=cabana_id]").value;
  $("[name=cabana_id]").replaceChildren(...opciones);
  listaCabanas = cabanas;
  if (cabanas.some(c => String(c.id) === elegida)) $("[name=cabana_id]").value = elegida;
  mostrarDetalle();
  $("#fCabana [name=id]").replaceChildren(
    new Option("Nueva cabaña", ""), ...cabanas.map(c => new Option("Editar: " + etiqueta(c), c.id)));

  // Se usa textContent (nunca innerHTML) para evitar XSS
  $("#reservas").replaceChildren(...reservas.map(r => {
    const tr = document.createElement("tr");
    [etiqueta(r), r.huesped, r.telefono, r.correo, r.personas, r.entrada, r.salida,
     "$" + r.total.toLocaleString("es-CL")].forEach(v => tr.insertCell().textContent = v);
    const b = document.createElement("button");
    b.textContent = "Anular";
    b.className = "anular";
    b.onclick = async () => {
      if (!confirm("¿Anular esta reserva?")) return;
      try { await api("reservas/" + r.id, "DELETE"); await cargar(); avisar("Reserva anulada"); }
      catch (e) { avisar(e.message, true); }
    };
    const celda = tr.insertCell();
    if (esAdmin) celda.append(b);
    return tr;
  }));
}

const numeroDe = c => c.numero || "Sin número";
// Las cabañas antiguas sin número conservan su nombre hasta que se les asigne uno
const etiqueta = c => c.numero ? `Cabaña N${c.numero}` : (c.nombre || c.cabana);

const textoPersonas = n => n === 1 ? "1 persona" : `${n} personas`;

function mostrarDetalle() {
  const c = listaCabanas.find(x => String(x.id) === $("[name=cabana_id]").value);
  // Opciones de 1 hasta la capacidad de la cabaña elegida
  const personas = $("#fReserva [name=personas]");
  const antes = Number(personas.value);
  personas.replaceChildren(...Array.from({ length: c ? c.capacidad : 0 },
    (_, i) => new Option(textoPersonas(i + 1), i + 1)));
  if (c && antes >= 1 && antes <= c.capacidad) personas.value = antes;
  $("#detalle").hidden = !c;
  const datos = c ? [["Número de cabaña", numeroDe(c)], ["Ubicación", c.ubicacion], ["Habitaciones", c.habitaciones],
    ["Baños", c.banos], ["Servicios", c.servicios], ["Descripción", c.descripcion]] : [];
  $("#detalle").replaceChildren(...datos.map(([titulo, valor]) => {
    const dt = document.createElement("dt"), dd = document.createElement("dd");
    dt.textContent = titulo;
    dd.textContent = valor || "Sin datos";
    const grupo = document.createElement("div");
    grupo.append(dt, dd);
    return grupo;
  }));
}
$("[name=cabana_id]").onchange = mostrarDetalle;
$("#fReserva").addEventListener("reset", () => setTimeout(mostrarDetalle));

$("#fCabana [name=id]").onchange = e => {
  const id = e.target.value;
  const c = listaCabanas.find(x => String(x.id) === id);
  $("#fCabana").reset();
  e.target.value = id;
  if (c) for (const campo of ["numero", "capacidad", "precio", "ubicacion", "habitaciones",
                              "banos", "servicios", "descripcion"])
    $("#fCabana").elements[campo].value = c[campo] || "";
};

function alEnviar(id, accion) {
  $(id).addEventListener("submit", async e => {
    e.preventDefault();
    const form = e.target;
    const datos = Object.fromEntries(new FormData(form));
    for (const k of ["cabana_id", "personas", "capacidad", "precio", "habitaciones", "banos", "numero"])
      if (k in datos) datos[k] = Number(datos[k]);
    try { await accion(datos); form.reset(); }
    catch (err) { avisar(err.message, true); }
  });
}

async function entrar(sesion) {
  csrf = sesion.csrf;
  mostrar(true);
  await cargar();
}

alEnviar("#login", async d => { await entrar(await api("login", "POST", d)); avisar(""); });
function cambiarAcceso(vista) {
  for (const id of ["login", "registro", "recuperar"]) {
    $("#" + id).hidden = id !== vista;
    $("#" + id).reset();
  }
  avisar("");
}
$("#irRegistro").onclick = () => cambiarAcceso("registro");
$("#irRecuperar").onclick = () => cambiarAcceso("recuperar");
$("#irLogin").onclick = $("#volver").onclick = () => cambiarAcceso("login");

alEnviar("#recuperar", async d => {
  if (d.clave !== d.clave2) throw new Error("Las contraseñas no coinciden");
  delete d.clave2;
  await api("recuperar", "POST", d);
  cambiarAcceso("login");
  avisar("Contraseña actualizada. Ya puedes iniciar sesión");
});

alEnviar("#registro", async d => {
  if (d.clave !== d.clave2) throw new Error("Las contraseñas no coinciden");
  delete d.clave2;
  await api("registro", "POST", d);
  cambiarAcceso("login");
  avisar("Cuenta creada. Ya puedes iniciar sesión");
});
alEnviar("#fCabana", async d => {
  const id = d.id;
  delete d.id;
  await api(id ? "cabanas/" + id : "cabanas", id ? "PUT" : "POST", d);
  await cargar();
  avisar(id ? "Cabaña actualizada" : "Cabaña agregada");
});
alEnviar("#fReserva", async d => {
  const r = await api("reservas", "POST", d);
  await cargar();
  avisar("Reserva guardada. Total: $" + r.total.toLocaleString("es-CL"));
});
$("#salir").onclick = async () => {
  try { await api("logout", "POST"); mostrar(false); avisar("Sesión cerrada"); }
  catch (e) { avisar(e.message, true); }
};

api("sesion").then(entrar).catch(() => mostrar(false));
