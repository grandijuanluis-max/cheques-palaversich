/**
 * Control de Cheques BCRA — Pre-Recibo Presea ERP
 * Frontend Application Logic
 */

let BANCOS_LISTA = [];
let ULTIMO_CHEQUE_AUDITADO = null;
let USUARIO_ACTUAL = null;
let APP_DATOS_INICIALIZADOS = false;

// Inicialización al cargar la página: primero verificar sesión
document.addEventListener("DOMContentLoaded", async () => {
    lucide.createIcons();
    inicializarDragAndDrop();
    await verificarSesionEIniciar();
});

async function verificarSesionEIniciar() {
    try {
        const resp = await fetch("/api/auth/me");
        const data = await resp.json();
        if (data.autenticado && data.usuario) {
            await entrarALaApp(data.usuario);
        } else {
            mostrarPantallaLogin();
        }
    } catch (err) {
        mostrarPantallaLogin();
    }
}

function mostrarPantallaLogin() {
    USUARIO_ACTUAL = null;
    document.getElementById("app-shell").classList.add("hidden");
    document.getElementById("login-screen").classList.remove("hidden");
    const u = document.getElementById("login-username");
    if (u) u.focus();
    lucide.createIcons();
}

const TABS_ORDEN = ["banco", "investigacion", "cuit", "bandeja", "api-bancos"];
const TABS_LABELS = {
    "banco": "🛡️ Control de Cheques",
    "investigacion": "🔎 En Investigación",
    "cuit": "🔍 Consultar CUIT",
    "bandeja": "📥 Bandeja Presea",
    "api-bancos": "🔌 API Bancos"
};

function tienePermisoTab(tabId) {
    if (!USUARIO_ACTUAL) return false;
    const perms = USUARIO_ACTUAL.permisos || TABS_ORDEN;
    if (["banco", "express", "escaner"].includes(tabId)) {
        return perms.includes("banco");
    }
    return perms.includes(tabId);
}

function aplicarPermisosUsuarioUI(usuario) {
    const perms = (usuario && usuario.permisos && usuario.permisos.length > 0) ? usuario.permisos : TABS_ORDEN;

    TABS_ORDEN.forEach(tabId => {
        const btn = document.getElementById(`tab-btn-${tabId}`);
        if (btn) {
            btn.classList.toggle("hidden", !perms.includes(tabId));
        }
    });

    const btnExp = document.getElementById("btn-exportar-excel-header");
    if (btnExp) {
        btnExp.classList.toggle("hidden", !(perms.includes("banco") || perms.includes("bandeja")));
    }

    // Abrir la primera pestaña permitida del usuario
    const primera = TABS_ORDEN.find(t => perms.includes(t)) || "banco";
    cambiarTab(primera);
}

async function entrarALaApp(usuario) {
    USUARIO_ACTUAL = usuario;
    document.getElementById("login-screen").classList.add("hidden");
    document.getElementById("app-shell").classList.remove("hidden");

    document.getElementById("header-user-name").textContent = usuario.nombre_completo || usuario.username;
    document.getElementById("header-user-rol").textContent = usuario.rol || "OPERADOR";

    const btnUsers = document.getElementById("btn-abrir-usuarios");
    if (btnUsers) {
        btnUsers.classList.toggle("hidden", usuario.rol !== "ADMIN");
    }

    const modalUsr = document.getElementById("modal-input-usuario");
    if (modalUsr) modalUsr.value = usuario.nombre_completo || usuario.username;

    if (!APP_DATOS_INICIALIZADOS) {
        APP_DATOS_INICIALIZADOS = true;
        inicializarFechaDiaUI();
        await cargarBancos();
        await cargarClientesPresea();
    }
    await actualizarMetricas();
    aplicarPermisosUsuarioUI(usuario);
    lucide.createIcons();
}

function toggleVerPasswordLogin() {
    const inp = document.getElementById("login-password");
    if (!inp) return;
    inp.type = inp.type === "password" ? "text" : "password";
}

async function ejecutarLogin(event) {
    event.preventDefault();
    const username = document.getElementById("login-username").value.trim();
    const password = document.getElementById("login-password").value;
    const errBox = document.getElementById("login-error");
    const btn = document.getElementById("btn-login-submit");

    errBox.classList.add("hidden");
    btn.disabled = true;
    btn.innerHTML = `<span class="animate-spin">⏳</span> Verificando credenciales...`;

    try {
        const resp = await fetch("/api/auth/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ username, password })
        });
        const data = await resp.json();
        if (!resp.ok) {
            throw new Error(data.detail || "Usuario o contraseña incorrectos");
        }
        document.getElementById("login-password").value = "";
        await entrarALaApp(data.usuario);
    } catch (err) {
        errBox.textContent = `⛔ ${err.message}`;
        errBox.classList.remove("hidden");
    } finally {
        btn.disabled = false;
        btn.innerHTML = `<i data-lucide="log-in" class="w-4 h-4"></i><span>Ingresar al Sistema</span>`;
        lucide.createIcons();
    }
}

async function cerrarSesionApp() {
    try {
        await fetch("/api/auth/logout", { method: "POST" });
    } catch (_) {}
    APP_DATOS_INICIALIZADOS = false;
    mostrarPantallaLogin();
}

function abrirModalPassword() {
    document.getElementById("pwd-actual").value = "";
    document.getElementById("pwd-nueva").value = "";
    document.getElementById("pwd-confirmar").value = "";
    document.getElementById("pwd-msg").classList.add("hidden");
    document.getElementById("modal-password").classList.remove("hidden");
    lucide.createIcons();
}

function cerrarModalPassword() {
    document.getElementById("modal-password").classList.add("hidden");
}

async function guardarPasswordPropia(event) {
    event.preventDefault();
    const actual = document.getElementById("pwd-actual").value;
    const nueva = document.getElementById("pwd-nueva").value;
    const conf = document.getElementById("pwd-confirmar").value;
    const msg = document.getElementById("pwd-msg");

    if (nueva !== conf) {
        msg.className = "text-xs p-2.5 rounded-xl border border-rose-500/40 bg-rose-950/50 text-rose-300";
        msg.textContent = "Las contraseñas nuevas no coinciden.";
        msg.classList.remove("hidden");
        return;
    }

    try {
        const resp = await fetch("/api/auth/cambiar-password", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ password_actual: actual, nueva_password: nueva })
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "No se pudo actualizar la contraseña");
        msg.className = "text-xs p-2.5 rounded-xl border border-emerald-500/40 bg-emerald-950/50 text-emerald-300";
        msg.textContent = "✅ Contraseña actualizada correctamente.";
        msg.classList.remove("hidden");
        setTimeout(() => cerrarModalPassword(), 1200);
    } catch (err) {
        msg.className = "text-xs p-2.5 rounded-xl border border-rose-500/40 bg-rose-950/50 text-rose-300";
        msg.textContent = `⛔ ${err.message}`;
        msg.classList.remove("hidden");
    }
}

async function abrirModalUsuarios() {
    document.getElementById("modal-usuarios").classList.remove("hidden");
    document.getElementById("new-user-msg").classList.add("hidden");
    await cargarListaUsuarios();
    lucide.createIcons();
}

function cerrarModalUsuarios() {
    document.getElementById("modal-usuarios").classList.add("hidden");
}

async function cargarListaUsuarios() {
    const container = document.getElementById("lista-usuarios-cards");
    if (!container) return;
    container.innerHTML = `<div class="p-4 text-center text-slate-400 text-xs">Cargando usuarios...</div>`;
    try {
        const resp = await fetch("/api/usuarios");
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "Sin permisos");
        container.innerHTML = "";
        (data.usuarios || []).forEach(u => {
            const esYo = USUARIO_ACTUAL && USUARIO_ACTUAL.id === u.id;
            const perms = u.permisos || TABS_ORDEN;

            const checkboxesHtml = TABS_ORDEN.map(tId => {
                const checked = perms.includes(tId) ? "checked" : "";
                return `
                    <label class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-900 border border-white/10 text-[11px] text-slate-200 cursor-pointer hover:border-sky-500/40">
                        <input type="checkbox" name="perm-user-${u.id}" value="${tId}" ${checked} class="accent-sky-500">
                        <span>${TABS_LABELS[tId]}</span>
                    </label>
                `;
            }).join("");

            const card = document.createElement("div");
            card.className = `p-4 rounded-xl border ${u.activo ? 'bg-slate-950/70 border-white/10' : 'bg-rose-950/20 border-rose-500/30 opacity-80'} space-y-3`;
            card.innerHTML = `
                <div class="flex flex-wrap items-center justify-between gap-2">
                    <div>
                        <div class="flex items-center gap-2">
                            <span class="font-bold text-white text-sm">${u.nombre_completo}</span>
                            ${esYo ? '<span class="text-[10px] text-sky-400 font-semibold">(Vos)</span>' : ''}
                            <span class="px-2 py-0.5 rounded text-[10px] font-bold ${u.rol === 'ADMIN' ? 'bg-indigo-500/20 text-indigo-300 border border-indigo-500/30' : 'bg-slate-800 text-slate-300'}">${u.rol}</span>
                            ${u.activo ? '' : '<span class="text-[10px] text-rose-400 font-bold">DESACTIVADO</span>'}
                        </div>
                        <div class="text-[11px] font-mono-numbers text-slate-400 mt-0.5">
                            @${u.username} • Último acceso: ${u.ultimo_acceso || 'Nunca'}
                        </div>
                    </div>
                    <div class="flex items-center gap-1.5">
                        <button onclick="resetearPasswordUsuario(${u.id}, '${u.username}')" class="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-sky-300 text-[11px] font-semibold">🔑 Clave</button>
                        ${!esYo ? `<button onclick="cambiarEstadoUsuario(${u.id}, ${!u.activo})" class="px-2.5 py-1 rounded-lg ${u.activo ? 'bg-rose-500/20 hover:bg-rose-500/30 text-rose-300' : 'bg-emerald-500/20 hover:bg-emerald-500/30 text-emerald-300'} text-[11px] font-semibold">${u.activo ? 'Desactivar' : 'Activar'}</button>` : ''}
                    </div>
                </div>
                <div class="pt-2 border-t border-white/5 flex flex-wrap items-center justify-between gap-2">
                    <div class="flex flex-wrap gap-1.5">
                        ${checkboxesHtml}
                    </div>
                    <button type="button" onclick="guardarPermisosUsuario(${u.id}, this)" class="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-[11px] font-bold shadow whitespace-nowrap transition">
                        💾 Guardar pestañas
                    </button>
                </div>
            `;
            container.appendChild(card);
        });
    } catch (err) {
        container.innerHTML = `<div class="p-4 text-center text-rose-400 text-xs">${err.message}</div>`;
    }
}

async function guardarPermisosUsuario(userId, btnEl) {
    const checks = Array.from(document.querySelectorAll(`input[name="perm-user-${userId}"]:checked`)).map(el => el.value);
    if (checks.length === 0) {
        alert("El usuario tiene que tener al menos 1 pestaña habilitada.");
        return;
    }

    const origText = btnEl ? btnEl.textContent : "";
    if (btnEl) {
        btnEl.disabled = true;
        btnEl.textContent = "Guardando...";
    }

    try {
        const resp = await fetch(`/api/usuarios/${userId}/permisos`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ permisos: checks })
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "No se pudieron guardar los permisos");

        if (USUARIO_ACTUAL && USUARIO_ACTUAL.id === userId) {
            USUARIO_ACTUAL.permisos = data.permisos;
            aplicarPermisosUsuarioUI(USUARIO_ACTUAL);
        }
        if (btnEl) {
            btnEl.textContent = "✅ Guardado";
            setTimeout(() => {
                btnEl.disabled = false;
                btnEl.textContent = origText;
            }, 1300);
        }
    } catch (err) {
        alert(`⛔ ${err.message}`);
        if (btnEl) {
            btnEl.disabled = false;
            btnEl.textContent = origText;
        }
    }
}

async function crearNuevoUsuario(event) {
    event.preventDefault();
    const username = document.getElementById("new-user-username").value.trim();
    const nombre_completo = document.getElementById("new-user-nombre").value.trim();
    const password = document.getElementById("new-user-password").value;
    const rol = document.getElementById("new-user-rol").value;
    const permisos = Array.from(document.querySelectorAll('input[name="new-user-perm"]:checked')).map(el => el.value);
    const msg = document.getElementById("new-user-msg");

    if (permisos.length === 0) {
        msg.className = "text-xs p-2 rounded-lg border border-rose-500/40 bg-rose-950/50 text-rose-300";
        msg.textContent = "⛔ Seleccioná al menos una pestaña para este usuario.";
        msg.classList.remove("hidden");
        return;
    }

    try {
        const resp = await fetch("/api/usuarios", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ username, nombre_completo, password, rol, permisos })
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "No se pudo crear el usuario");

        document.getElementById("new-user-username").value = "";
        document.getElementById("new-user-nombre").value = "";
        document.getElementById("new-user-password").value = "";
        msg.className = "text-xs p-2 rounded-lg border border-emerald-500/40 bg-emerald-950/50 text-emerald-300";
        msg.textContent = `✅ Usuario '${data.usuario.username}' creado con ${data.usuario.permisos.length} pestaña(s).`;
        msg.classList.remove("hidden");
        await cargarListaUsuarios();
    } catch (err) {
        msg.className = "text-xs p-2 rounded-lg border border-rose-500/40 bg-rose-950/50 text-rose-300";
        msg.textContent = `⛔ ${err.message}`;
        msg.classList.remove("hidden");
    }
}

async function resetearPasswordUsuario(userId, username) {
    const nueva = prompt(`Ingresá la nueva contraseña para el usuario @${username} (mín. 4 caracteres):`);
    if (!nueva) return;
    try {
        const resp = await fetch(`/api/usuarios/${userId}/reset-password`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ nueva_password: nueva })
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "Error al cambiar contraseña");
        alert(`✅ Contraseña de @${username} actualizada.`);
    } catch (err) {
        alert(`⛔ ${err.message}`);
    }
}

async function cambiarEstadoUsuario(userId, activo) {
    try {
        const resp = await fetch(`/api/usuarios/${userId}/estado`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ activo })
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "Error cambiando estado");
        await cargarListaUsuarios();
    } catch (err) {
        alert(`⛔ ${err.message}`);
    }
}

function inicializarDragAndDrop() {
    // Evitar que el navegador abra o descargue archivos al soltarlos en cualquier parte de la ventana
    window.addEventListener("dragover", (e) => {
        e.preventDefault();
        if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
    }, false);

    window.addEventListener("drop", (e) => {
        e.preventDefault();
        if (!USUARIO_ACTUAL) return;
        const files = e.dataTransfer && e.dataTransfer.files;
        if (!files || files.length === 0) return;

        // Si el drop ocurrió dentro de alguno de los dropzones, lo maneja su listener propio
        const dzBanco = document.getElementById("dropzone-banco");
        const dzDoc = document.getElementById("dropzone-doc");
        if ((dzBanco && dzBanco.contains(e.target)) || (dzDoc && dzDoc.contains(e.target))) {
            return;
        }

        // Si soltó el archivo en cualquier otra parte de la ventana, redirigir según extensión
        const file = files[0];
        const ext = (file.name.split(".").pop() || "").toLowerCase();
        if (!tienePermisoTab("banco")) return;
        if (["csv", "xlsx", "xls", "txt"].includes(ext)) {
            cambiarTab("banco");
            subirArchivoBanco(file);
        } else if (["pdf", "jpg", "jpeg", "png", "webp", "heic"].includes(ext)) {
            cambiarTab("escaner");
            subirDocumentoCheque(file);
        }
    }, false);

    // Dropzone Banco (CSV / Excel)
    const dzBanco = document.getElementById("dropzone-banco");
    if (dzBanco) {
        const highlight = (on) => {
            dzBanco.classList.toggle("border-emerald-400", on);
            dzBanco.classList.toggle("bg-emerald-950/30", on);
        };
        dzBanco.addEventListener("click", () => {
            document.getElementById("input-archivo-banco").click();
        });
        dzBanco.addEventListener("dragenter", (e) => {
            e.preventDefault();
            e.stopPropagation();
            highlight(true);
        });
        dzBanco.addEventListener("dragover", (e) => {
            e.preventDefault();
            e.stopPropagation();
            if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
            highlight(true);
        });
        dzBanco.addEventListener("dragleave", (e) => {
            e.preventDefault();
            e.stopPropagation();
            highlight(false);
        });
        dzBanco.addEventListener("drop", (e) => {
            e.preventDefault();
            e.stopPropagation();
            highlight(false);
            if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length > 0) {
                subirArchivoBanco(e.dataTransfer.files[0]);
            }
        });
    }

    // Dropzone Documento (PDF / Foto)
    const dzDoc = document.getElementById("dropzone-doc");
    if (dzDoc) {
        const highlightDoc = (on) => {
            dzDoc.classList.toggle("border-purple-400", on);
            dzDoc.classList.toggle("bg-purple-950/30", on);
        };
        dzDoc.addEventListener("click", () => {
            document.getElementById("input-doc-cheque").click();
        });
        dzDoc.addEventListener("dragenter", (e) => {
            e.preventDefault();
            e.stopPropagation();
            highlightDoc(true);
        });
        dzDoc.addEventListener("dragover", (e) => {
            e.preventDefault();
            e.stopPropagation();
            if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
            highlightDoc(true);
        });
        dzDoc.addEventListener("dragleave", (e) => {
            e.preventDefault();
            e.stopPropagation();
            highlightDoc(false);
        });
        dzDoc.addEventListener("drop", (e) => {
            e.preventDefault();
            e.stopPropagation();
            highlightDoc(false);
            if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length > 0) {
                subirDocumentoCheque(e.dataTransfer.files[0]);
            }
        });
    }
}

// ==============================================================================
//  NAVEGACIÓN DE PESTAÑAS (TABS)
// ==============================================================================

function cambiarTab(tabId) {
    if (USUARIO_ACTUAL && !tienePermisoTab(tabId)) {
        return;
    }
    document.querySelectorAll(".tab-content").forEach(el => el.classList.add("hidden"));
    document.querySelectorAll(".tab-btn").forEach(btn => {
        btn.classList.remove("active", "border-sky-500", "text-sky-400", "bg-sky-500/10");
        btn.classList.add("border-transparent", "text-slate-400");
    });

    const esControlCheques = ["banco", "express", "escaner"].includes(tabId);
    const subnav = document.getElementById("control-subnav");
    if (subnav) {
        subnav.classList.toggle("hidden", !esControlCheques);
    }

    const activeTab = document.getElementById(`tab-${tabId}`);
    const mainBtnId = esControlCheques ? "tab-btn-banco" : `tab-btn-${tabId}`;
    const activeBtn = document.getElementById(mainBtnId);

    if (activeTab) {
        activeTab.classList.remove("hidden");
    }
    if (activeBtn) {
        activeBtn.classList.add("active", "border-sky-500", "text-sky-400", "bg-sky-500/10");
        activeBtn.classList.remove("border-transparent", "text-slate-400");
    }

    // Actualizar sub-botones activos dentro de Control de Cheques
    if (esControlCheques) {
        document.querySelectorAll(".sub-control-btn").forEach(b => {
            b.className = "sub-control-btn px-3.5 py-2 rounded-lg text-xs font-semibold text-slate-400 hover:text-white flex items-center gap-1.5 transition";
        });
        const activeSub = document.getElementById(`subbtn-${tabId}`);
        if (activeSub) {
            const colorCls = tabId === "banco" ? "bg-emerald-600" : (tabId === "escaner" ? "bg-purple-600" : "bg-sky-600");
            activeSub.className = `sub-control-btn px-3.5 py-2 rounded-lg text-xs font-bold ${colorCls} text-white shadow flex items-center gap-1.5 transition`;
        }
    }

    if (tabId === "bandeja") {
        cargarBandeja();
    } else if (tabId === "banco") {
        cargarLotesBancarios();
    } else if (tabId === "investigacion") {
        cargarInvestigacion();
    } else if (tabId === "api-bancos") {
        cargarEstadoApiBancos();
    }
    lucide.createIcons();
}

// ==============================================================================
//  CARGA DE DATOS INICIALES (BANCOS Y CLIENTES)
// ==============================================================================

async function cargarBancos() {
    try {
        const resp = await fetch("/api/bancos");
        const data = await resp.json();
        BANCOS_LISTA = data.bancos || [];

        const select = document.getElementById("select-banco");
        select.innerHTML = '<option value="" disabled selected>Seleccioná la entidad bancaria emisora...</option>';

        BANCOS_LISTA.forEach(b => {
            const opt = document.createElement("option");
            opt.value = b.codigoEntidad;
            opt.textContent = `${b.denominacion} (Cód. ${b.codigoEntidad})`;
            select.appendChild(opt);
        });
    } catch (err) {
        console.error("Error cargando bancos:", err);
    }
}

let CLIENTES_CATALOGO = [];

async function cargarClientesPresea() {
    try {
        const resp = await fetch("/api/clientes?q=a");
        const data = await resp.json();
        CLIENTES_CATALOGO = data.clientes || [];
        const datalist = document.getElementById("datalist-clientes");
        datalist.innerHTML = "";
        CLIENTES_CATALOGO.forEach(c => {
            const opt = document.createElement("option");
            opt.value = c.nombre;
            opt.textContent = `CUIT: ${c.cuit || 'S/D'} — Cód: ${c.codigo}`;
            datalist.appendChild(opt);
        });
    } catch (err) {
        console.warn("Aviso cargando clientes:", err);
    }
}

function onClientePreseaInput(valor) {
    const inp = document.getElementById("input-cuit-cliente");
    if (!inp) return;
    const norm = (valor || "").trim().toUpperCase();
    if (!norm) return;
    const match = CLIENTES_CATALOGO.find(c => (c.nombre || "").trim().toUpperCase() === norm && c.cuit);
    if (match) {
        inp.value = String(match.cuit).replace(/\D/g, "");
    }
}

// ==============================================================================
//  VALIDACIÓN DE CUIT EN VIVO
// ==============================================================================

function validarCuitModulo11(cuitStr) {
    const clean = cuitStr.replace(/\D/g, "");
    if (clean.length !== 11) return false;
    const prefijo = clean.substring(0, 2);
    if (!["20", "23", "24", "27", "30", "33", "34"].includes(prefijo)) return false;

    const mult = [5, 4, 3, 2, 7, 6, 5, 4, 3, 2];
    let suma = 0;
    for (let i = 0; i < 10; i++) {
        suma += parseInt(clean[i]) * mult[i];
    }
    const resto = suma % 11;
    let esperado = 0;
    if (resto === 0) esperado = 0;
    else if (resto === 1) esperado = (prefijo === "23") ? 4 : 9;
    else esperado = 11 - resto;

    return parseInt(clean[10]) === esperado;
}

function onCuitInput(val) {
    const clean = val.replace(/\D/g, "");
    const statusSpan = document.getElementById("cuit-validation-status");

    if (clean.length < 11) {
        statusSpan.textContent = clean.length > 0 ? `${clean.length}/11` : "";
        statusSpan.className = "absolute right-3 top-2.5 text-xs font-mono text-slate-500";
        return;
    }

    const esValido = validarCuitModulo11(clean);
    if (esValido) {
        statusSpan.textContent = "✓ CUIT Válido";
        statusSpan.className = "absolute right-3 top-2.5 text-xs font-bold text-emerald-400";
    } else {
        statusSpan.textContent = "✗ CUIT Inválido";
        statusSpan.className = "absolute right-3 top-2.5 text-xs font-bold text-rose-400";
    }
}

// ==============================================================================
//  AUDITORÍA EXPRESS (1 CHEQUE)
// ==============================================================================

async function ejecutarAuditoriaExpress(event) {
    event.preventDefault();

    const cuit = document.getElementById("input-cuit").value.replace(/\D/g, "");
    const codigoBanco = parseInt(document.getElementById("select-banco").value);
    const nroCheque = document.getElementById("input-numero-cheque").value.trim();
    const sucursal = (document.getElementById("input-sucursal")?.value || "").trim();
    const cuentaRaw = (document.getElementById("input-cuenta")?.value || "").trim();
    const cuentaDigits = cuentaRaw.replace(/\D/g, "");
    const cmc7Val = cuentaDigits.length >= 28 ? cuentaDigits : "";
    const numeroCuenta = cuentaDigits.length >= 28 ? "" : cuentaRaw;
    const monto = parseFloat(document.getElementById("input-monto").value) || 0;
    const fechaVto = document.getElementById("input-fecha-vto").value;
    const clientePresea = document.getElementById("input-cliente-presea").value.trim();
    const cuitCliente = (document.getElementById("input-cuit-cliente")?.value || "").replace(/\D/g, "");
    const observaciones = document.getElementById("input-observaciones").value.trim();

    if (!validarCuitModulo11(cuit)) {
        alert("El CUIT ingresado no es válido según las reglas de AFIP (Módulo 11). Por favor verificalo.");
        return;
    }

    if (!codigoBanco) {
        alert("Por favor seleccioná el banco emisor.");
        return;
    }

    // UI Loading state
    document.getElementById("resultado-placeholder").classList.add("hidden");
    document.getElementById("resultado-card").classList.add("hidden");
    document.getElementById("resultado-loader").classList.remove("hidden");

    try {
        const resp = await fetch("/api/auditar-cheque", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                cuit: cuit,
                codigo_entidad: codigoBanco,
                numero_cheque: nroCheque,
                sucursal: sucursal,
                numero_cuenta: numeroCuenta,
                cmc7: cmc7Val,
                monto: monto,
                fecha_vto: fechaVto,
                cliente_presea: clientePresea,
                cuit_endosante: cuitCliente,
                observaciones: observaciones,
                usuario_auditor: "Operador Tesorería"
            })
        });

        if (!resp.ok) {
            const err = await resp.json();
            throw new Error(err.detail || "Error al procesar la auditoría en el BCRA");
        }

        const data = await resp.json();
        ULTIMO_CHEQUE_AUDITADO = data;
        mostrarResultadoAuditoria(data);
        await actualizarMetricas();
    } catch (err) {
        console.error("Error en auditoría:", err);
        alert(`Error al auditar con el BCRA: ${err.message}`);
        document.getElementById("resultado-placeholder").classList.remove("hidden");
    } finally {
        document.getElementById("resultado-loader").classList.add("hidden");
    }
}

function mostrarResultadoAuditoria(data) {
    const card = document.getElementById("resultado-card");
    card.classList.remove("hidden");

    const dictamen = data.dictamen;
    const res = dictamen.resultado; // APROBADO, OBSERVADO, RECHAZADO

    // 1. CAJA DE DIAGNÓSTICO DIRECTO (Responde al requerimiento del usuario)
    const diagBox = document.getElementById("diagnostico-directo-box");
    const diagBadge = document.getElementById("diagnostico-directo-badge");
    const diagTexto = document.getElementById("diagnostico-directo-texto");

    diagBox.className = "rounded-2xl p-5 border-2 shadow-2xl transition-all";
    if (res === "RECHAZADO") {
        diagBox.classList.add("bg-rose-950/60", "border-rose-500/60", "shadow-rose-950/50");
        diagBadge.className = "text-xs font-extrabold uppercase tracking-wider px-3 py-1 rounded-full border bg-rose-500/30 text-rose-300 border-rose-500/50";
        diagBadge.textContent = "🚨 DICTAMEN: NO EMITIR RECIBO POR PRESEA (ALTO RIESGO)";
    } else if (res === "OBSERVADO") {
        diagBox.classList.add("bg-amber-950/60", "border-amber-500/60", "shadow-amber-950/50");
        diagBadge.className = "text-xs font-extrabold uppercase tracking-wider px-3 py-1 rounded-full border bg-amber-500/30 text-amber-300 border-amber-500/50";
        diagBadge.textContent = "⚠️ DICTAMEN: REQUIERE AUTORIZACIÓN DE TESORERÍA";
    } else {
        diagBox.classList.add("bg-emerald-950/60", "border-emerald-500/60", "shadow-emerald-950/50");
        diagBadge.className = "text-xs font-extrabold uppercase tracking-wider px-3 py-1 rounded-full border bg-emerald-500/30 text-emerald-300 border-emerald-500/50";
        diagBadge.textContent = "✅ DICTAMEN: CHEQUE APTO PARA RECIBO PRESEA";
    }

    diagTexto.textContent = dictamen.frase_diagnostico_directa || dictamen.recomendacion;

    // 2. KPIS CLAVE DE CONTROL DIRECTO
    // KPI Embargos / Juicios
    const kpiEmbargosBox = document.getElementById("kpi-box-embargos");
    const kpiEmbargosVal = document.getElementById("kpi-embargos-val");
    const kpiEmbargosSub = document.getElementById("kpi-embargos-sub");
    const totalEmbargos = dictamen.total_embargos_juicios || 0;
    kpiEmbargosVal.textContent = totalEmbargos;
    if (totalEmbargos > 0) {
        kpiEmbargosBox.className = "glass-panel rounded-xl p-3.5 border border-rose-500/30 bg-rose-950/30 text-center";
        kpiEmbargosVal.className = "text-2xl font-black mt-1 font-mono-numbers text-rose-400";
        kpiEmbargosSub.textContent = `${totalEmbargos} juicios / embargos activos`;
        kpiEmbargosSub.className = "text-[10px] text-rose-300 mt-0.5 font-bold";
    } else {
        kpiEmbargosBox.className = "glass-panel rounded-xl p-3.5 border border-emerald-500/20 bg-emerald-950/10 text-center";
        kpiEmbargosVal.className = "text-2xl font-black mt-1 font-mono-numbers text-emerald-400";
        kpiEmbargosSub.textContent = "0 embargos judiciales";
        kpiEmbargosSub.className = "text-[10px] text-emerald-400 mt-0.5";
    }

    // KPI Rechazos Totales
    const kpiRechazosBox = document.getElementById("kpi-box-rechazos");
    const kpiRechazosVal = document.getElementById("kpi-rechazos-val");
    const kpiRechazosSub = document.getElementById("kpi-rechazos-sub");
    const totalRechazos = dictamen.total_rechazados || 0;
    kpiRechazosVal.textContent = totalRechazos;
    if (totalRechazos > 0) {
        kpiRechazosBox.className = "glass-panel rounded-xl p-3.5 border border-rose-500/30 bg-rose-950/30 text-center";
        kpiRechazosVal.className = "text-2xl font-black mt-1 font-mono-numbers text-rose-400";
        kpiRechazosSub.textContent = `$${(dictamen.monto_rechazos_total || 0).toLocaleString()} histórico`;
        kpiRechazosSub.className = "text-[10px] text-rose-300 mt-0.5 font-bold";
    } else {
        kpiRechazosBox.className = "glass-panel rounded-xl p-3.5 border border-emerald-500/20 bg-emerald-950/10 text-center";
        kpiRechazosVal.className = "text-2xl font-black mt-1 font-mono-numbers text-emerald-400";
        kpiRechazosSub.textContent = "0 rechazos en historial";
        kpiRechazosSub.className = "text-[10px] text-emerald-400 mt-0.5";
    }

    // KPI Impagos Sin Fondos
    const kpiImpagosBox = document.getElementById("kpi-box-impagos");
    const kpiImpagosVal = document.getElementById("kpi-impagos-val");
    const kpiImpagosSub = document.getElementById("kpi-impagos-sub");
    const totalImpagos = dictamen.total_impagos || 0;
    kpiImpagosVal.textContent = totalImpagos;
    if (totalImpagos > 0) {
        kpiImpagosBox.className = "glass-panel rounded-xl p-3.5 border border-rose-500/30 bg-rose-950/30 text-center";
        kpiImpagosVal.className = "text-2xl font-black mt-1 font-mono-numbers text-rose-400";
        kpiImpagosSub.textContent = `$${(dictamen.monto_impagos || 0).toLocaleString()} sin pagar`;
        kpiImpagosSub.className = "text-[10px] text-rose-300 mt-0.5 font-bold";
    } else {
        kpiImpagosBox.className = "glass-panel rounded-xl p-3.5 border border-emerald-500/20 bg-emerald-950/10 text-center";
        kpiImpagosVal.className = "text-2xl font-black mt-1 font-mono-numbers text-emerald-400";
        kpiImpagosSub.textContent = "Al día (0 impagos)";
        kpiImpagosSub.className = "text-[10px] text-emerald-400 mt-0.5";
    }

    // KPI Situación BCRA
    const kpiSituacionBox = document.getElementById("kpi-box-situacion");
    const kpiSituacionVal = document.getElementById("kpi-situacion-val");
    const kpiSituacionSub = document.getElementById("kpi-situacion-sub");
    const maxSit = dictamen.max_situacion || 1;
    kpiSituacionVal.textContent = `Sit. ${maxSit}`;
    const descSit = {
        1: "Normal al día",
        2: "Mora leve (<90d)",
        3: "Con problemas",
        4: "Alto riesgo",
        5: "Irrecuperable",
        6: "Técnica irrec."
    };
    kpiSituacionSub.textContent = descSit[maxSit] || "S/D";
    if (maxSit >= 3) {
        kpiSituacionBox.className = "glass-panel rounded-xl p-3.5 border border-rose-500/30 bg-rose-950/30 text-center";
        kpiSituacionVal.className = "text-2xl font-black mt-1 font-mono-numbers text-rose-400";
        kpiSituacionSub.className = "text-[10px] text-rose-300 mt-0.5 font-bold";
    } else if (maxSit === 2) {
        kpiSituacionBox.className = "glass-panel rounded-xl p-3.5 border border-amber-500/30 bg-amber-950/30 text-center";
        kpiSituacionVal.className = "text-2xl font-black mt-1 font-mono-numbers text-amber-400";
        kpiSituacionSub.className = "text-[10px] text-amber-300 mt-0.5 font-bold";
    } else {
        kpiSituacionBox.className = "glass-panel rounded-xl p-3.5 border border-emerald-500/20 bg-emerald-950/10 text-center";
        kpiSituacionVal.className = "text-2xl font-black mt-1 font-mono-numbers text-emerald-400";
        kpiSituacionSub.className = "text-[10px] text-emerald-400 mt-0.5";
    }

    // 3. Banner de veredicto
    const banner = document.getElementById("veredicto-banner");
    const iconBox = document.getElementById("veredicto-icon-box");
    const iconEl = document.getElementById("veredicto-icon");
    const badgeEl = document.getElementById("veredicto-badge");
    const tituloEl = document.getElementById("veredicto-titulo");
    const riesgoEl = document.getElementById("veredicto-riesgo");
    const recEl = document.getElementById("veredicto-recomendacion");

    banner.className = "rounded-2xl p-5 border shadow-xl transition-all";
    if (res === "APROBADO") {
        banner.classList.add("bg-emerald-950/40", "border-emerald-500/40");
        iconBox.className = "w-12 h-12 rounded-xl flex items-center justify-center shadow-lg bg-emerald-500/20 text-emerald-400";
        iconEl.setAttribute("data-lucide", "check-circle");
        badgeEl.className = "px-2.5 py-0.5 rounded-full text-xs font-bold uppercase tracking-wider border bg-emerald-500/20 text-emerald-400 border-emerald-500/40";
        badgeEl.textContent = "🟢 APTO RECIBO PRESEA";
        tituloEl.textContent = "CHEQUE APROBADO";
    } else if (res === "OBSERVADO") {
        banner.classList.add("bg-amber-950/40", "border-amber-500/40");
        iconBox.className = "w-12 h-12 rounded-xl flex items-center justify-center shadow-lg bg-amber-500/20 text-amber-400";
        iconEl.setAttribute("data-lucide", "alert-triangle");
        badgeEl.className = "px-2.5 py-0.5 rounded-full text-xs font-bold uppercase tracking-wider border bg-amber-500/20 text-amber-400 border-amber-500/40";
        badgeEl.textContent = "🟡 REQUIERE AUTORIZACIÓN";
        tituloEl.textContent = "CHEQUE OBSERVADO";
    } else {
        banner.classList.add("bg-rose-950/40", "border-rose-500/40");
        iconBox.className = "w-12 h-12 rounded-xl flex items-center justify-center shadow-lg bg-rose-500/20 text-rose-400";
        iconEl.setAttribute("data-lucide", "ban");
        badgeEl.className = "px-2.5 py-0.5 rounded-full text-xs font-bold uppercase tracking-wider border bg-rose-500/20 text-rose-400 border-rose-500/40";
        badgeEl.textContent = "🔴 BLOQUEO PRESEA (NO RECIBIR)";
        tituloEl.textContent = "CHEQUE RECHAZADO";
    }

    riesgoEl.textContent = `Nivel de Riesgo: ${dictamen.nivel_riesgo}`;
    recEl.textContent = dictamen.recomendacion;

    document.getElementById("auditoria-uuid").textContent = `ID: ${data.uuid}`;
    document.getElementById("auditoria-timestamp").textContent = data.fecha_auditoria;

    // 4. Indicador Denuncias
    const denStatus = document.getElementById("denuncia-status");
    const denDet = document.getElementById("denuncia-detalle");
    const estDen = data.denuncia?.estado_denuncia || (data.denuncia?.denunciado ? "CONFIRMADA" : "SIN_DENUNCIAS");
    const detTxt = data.denuncia?.detalles_texto || "";
    if (estDen === "CONFIRMADA" || data.denuncia?.denunciado) {
        denStatus.textContent = "⛔ DENUNCIADO";
        denStatus.className = "text-base font-bold mt-2 text-rose-400";
        denDet.textContent = detTxt
            ? `Denuncia confirmada en BCRA: ${detTxt}.`
            : "Registra denuncia por robo/extravío/orden de no pagar.";
    } else if (estDen === "VERIFICAR_SUCURSAL") {
        denStatus.textContent = "✓ Sin Denuncia Confirmada";
        denStatus.className = "text-base font-bold mt-2 text-emerald-400";
        denDet.textContent = `Sin CMC7/Sucursal para cruce; en BCRA el N° tiene homónimos en otras cuentas (${detTxt}). Si es cheque físico de papel, verificar que no sea de esas sucursales.`;
    } else if (estDen === "OTRA_CUENTA") {
        denStatus.textContent = "✓ Sin Denuncias";
        denStatus.className = "text-base font-bold mt-2 text-emerald-400";
        denDet.textContent = `No corresponde a esta sucursal/cuenta (en BCRA el N° solo figura denunciado en: ${detTxt}).`;
    } else {
        denStatus.textContent = "✓ Sin Denuncias";
        denStatus.className = "text-base font-bold mt-2 text-emerald-400";
        denDet.textContent = "Documento verificado contra padrón de cheques denunciados BCRA.";
    }

    // 5. Indicador Deudores
    const deudores = data.perfil_cuit.deudores || {};
    const sitStatus = document.getElementById("deudores-status");
    const sitDet = document.getElementById("deudores-detalle");
    const sit = dictamen.max_situacion;
    sitStatus.textContent = `Situación ${sit}`;
    if (sit === 1) {
        sitStatus.className = "text-base font-bold mt-2 text-emerald-400";
        sitDet.textContent = `Normal en ${deudores.cantidad_entidades || 0} bancos (${formatearPesosDesdeMiles(deudores.total_deuda_miles)}).`;
    } else if (sit === 2) {
        sitStatus.className = "text-base font-bold mt-2 text-amber-400";
        sitDet.textContent = `Seguimiento especial (Atraso máx: ${deudores.dias_atraso_max || 0} días).`;
    } else {
        sitStatus.className = "text-base font-bold mt-2 text-rose-400";
        sitDet.textContent = `Deudor irregular con alto riesgo o proceso judicial bancario.`;
    }

    // 6. Indicador Cheques Rechazados
    const rech = data.perfil_cuit.rechazados || {};

    // 7. Doble control BCRA del Cliente / Endosante (si aplica)
    const endBox = document.getElementById("endosante-bcra-box");
    if (endBox) {
        const end = data.endosante_bcra;
        if (end && end.cuit) {
            endBox.classList.remove("hidden");
            const alerta = !!end.alerta;
            endBox.className = alerta
                ? "rounded-xl p-4 border border-amber-500/40 bg-amber-950/30"
                : "rounded-xl p-4 border border-emerald-500/30 bg-emerald-950/20";
            endBox.innerHTML = `
                <div class="flex flex-wrap items-center justify-between gap-2">
                    <div class="text-xs font-bold uppercase tracking-wider ${alerta ? 'text-amber-300' : 'text-emerald-300'}">
                        ${alerta ? '⚠️' : '✅'} Control BCRA Cliente / Endosante: ${end.denominacion || end.cuit}
                    </div>
                    <span class="text-[11px] font-mono-numbers text-slate-300">CUIT: ${end.cuit}</span>
                </div>
                <div class="mt-2 flex flex-wrap gap-4 text-xs text-slate-200 font-mono-numbers">
                    <span>🏛️ Situación ${end.max_situacion || 1}</span>
                    <span>⚖️ ${end.total_embargos_juicios || 0} juicios/embargos</span>
                    <span>🚫 ${end.total_rechazados || 0} cheques rechazados (${end.total_impagos || 0} impagos)</span>
                </div>
            `;
        } else {
            endBox.classList.add("hidden");
            endBox.innerHTML = "";
        }
    }
    const rechStatus = document.getElementById("rechazados-status");
    const rechDet = document.getElementById("rechazados-detalle");
    const impagos = dictamen.total_impagos;
    if (impagos > 0) {
        rechStatus.textContent = `${impagos} Impagos`;
        rechStatus.className = "text-base font-bold mt-2 text-rose-400";
        rechDet.textContent = `Monto impago en BCRA: $${(dictamen.monto_impagos || 0).toLocaleString('es-AR', {minimumFractionDigits: 2})}.`;
    } else if (rech.total_pagados > 0) {
        rechStatus.textContent = `${rech.total_pagados} Resueltos`;
        rechStatus.className = "text-base font-bold mt-2 text-amber-400";
        rechDet.textContent = "Tuvo rechazos anteriores pero figuran abonados.";
    } else {
        rechStatus.textContent = "0 Rechazos";
        rechStatus.className = "text-base font-bold mt-2 text-emerald-400";
        rechDet.textContent = "Historial impecable sin rechazos en el BCRA.";
    }

    // 7. Lista de Hallazgos
    const lista = document.getElementById("lista-hallazgos");
    lista.innerHTML = "";

    (dictamen.motivos_rechazo || []).forEach(m => {
        const li = document.createElement("li");
        li.className = "text-rose-300 font-medium flex items-start gap-1.5";
        li.innerHTML = `<span class="text-rose-400 font-bold">•</span> <span>${m}</span>`;
        lista.appendChild(li);
    });

    (dictamen.motivos_observacion || []).forEach(m => {
        const li = document.createElement("li");
        li.className = "text-amber-300 font-medium flex items-start gap-1.5";
        li.innerHTML = `<span class="text-amber-400 font-bold">•</span> <span>${m}</span>`;
        lista.appendChild(li);
    });

    (dictamen.puntos_favorables || []).forEach(m => {
        const li = document.createElement("li");
        li.className = "text-emerald-300 font-medium flex items-start gap-1.5";
        li.innerHTML = `<span class="text-emerald-400 font-bold">•</span> <span>${m}</span>`;
        lista.appendChild(li);
    });

    lucide.createIcons();
}

function abrirCertificado() {
    if (!ULTIMO_CHEQUE_AUDITADO) return;
    window.open(`/api/certificado/${ULTIMO_CHEQUE_AUDITADO.uuid}`, "_blank");
}

function abrirModalReciboDesdeExpress() {
    if (!ULTIMO_CHEQUE_AUDITADO) return;
    abrirModalRecibo(ULTIMO_CHEQUE_AUDITADO.id, ULTIMO_CHEQUE_AUDITADO.numero_cheque);
}

// ==============================================================================
//  AUDITORÍA MASIVA (CARTERA / LOTE)
// ==============================================================================

function limpiarLote() {
    document.getElementById("textarea-lote").value = "";
    document.getElementById("tbody-lote").innerHTML = `
        <tr>
            <td colspan="7" class="p-8 text-center text-slate-500">
                Ingresá los cheques a la izquierda y hacé clic en "Auditar Lote con BCRA".
            </td>
        </tr>
    `;
    document.getElementById("lote-stats-card").classList.add("hidden");
}

async function procesarLoteMasivo() {
    const rawText = document.getElementById("textarea-lote").value.trim();
    if (!rawText) {
        alert("Por favor ingresá las líneas de cheques para auditar.");
        return;
    }

    const lineas = rawText.split("\n").filter(l => l.trim().length > 0);
    const cheques = [];

    lineas.forEach(l => {
        // Separador común: ; , tab |
        const sep = l.includes(";") ? ";" : (l.includes("\t") ? "\t" : (l.includes("|") ? "|" : ","));
        const partes = l.split(sep).map(p => p.trim());
        if (partes.length >= 3) {
            cheques.push({
                cuit: partes[0].replace(/\D/g, ""),
                codigo_entidad: parseInt(partes[1]) || 11,
                numero_cheque: partes[2] || "0",
                monto: parseFloat(partes[3]) || 0,
                fecha_vto: partes[4] || "",
                cliente_presea: partes[5] || ""
            });
        }
    });

    if (cheques.length === 0) {
        alert("No se pudieron interpretar las líneas de cheques. Verificá el formato (CUIT; Banco; Nro; Monto).");
        return;
    }

    const btn = document.getElementById("btn-procesar-lote");
    btn.disabled = true;
    btn.innerHTML = `<span class="animate-spin mr-2">⏳</span> Auditando ${cheques.length} cheques con el BCRA...`;

    try {
        const resp = await fetch("/api/auditar-masivo", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ cheques: cheques, usuario_auditor: "Operador Tesorería" })
        });

        if (!resp.ok) {
            const err = await resp.json();
            throw new Error(err.detail || "Error al procesar el lote masivo");
        }

        const data = await resp.json();
        mostrarResultadosLote(data);
        await actualizarMetricas();
    } catch (err) {
        console.error("Error en auditoría masiva:", err);
        alert(`Error: ${err.message}`);
    } finally {
        btn.disabled = false;
        btn.innerHTML = `<i data-lucide="play" class="w-4 h-4 mr-2"></i><span>AUDITAR LOTE CON BCRA</span>`;
        lucide.createIcons();
    }
}

function mostrarResultadosLote(data) {
    document.getElementById("lote-stats-card").classList.remove("hidden");
    document.getElementById("lote-monto-total").textContent = `$${data.monto_total.toLocaleString('es-AR', {minimumFractionDigits: 2})}`;
    document.getElementById("lote-cant-total").textContent = `${data.total_procesados} cheques`;

    document.getElementById("lote-monto-aprobado").textContent = `$${data.monto_aprobado.toLocaleString('es-AR', {minimumFractionDigits: 2})}`;
    document.getElementById("lote-cant-aprobados").textContent = `${data.aprobados} cheques`;

    document.getElementById("lote-monto-riesgo").textContent = `$${data.monto_riesgo.toLocaleString('es-AR', {minimumFractionDigits: 2})}`;
    document.getElementById("lote-cant-riesgo").textContent = `${data.observados + data.rechazados} cheques`;

    const tbody = document.getElementById("tbody-lote");
    tbody.innerHTML = "";

    data.items.forEach(item => {
        const tr = document.createElement("tr");
        tr.className = "hover:bg-white/5 transition";

        if (!item.valido) {
            tr.innerHTML = `
                <td colspan="7" class="p-3 text-rose-400 font-medium">
                    ⚠️ Error: ${item.error}
                </td>
            `;
            tbody.appendChild(tr);
            return;
        }

        let badgeDictamen = "";
        if (item.resultado === "APROBADO") {
            badgeDictamen = `<span class="px-2 py-0.5 rounded-full text-[11px] font-bold bg-emerald-500/20 text-emerald-400 border border-emerald-500/30">🟢 APROBADO</span>`;
        } else if (item.resultado === "OBSERVADO") {
            badgeDictamen = `<span class="px-2 py-0.5 rounded-full text-[11px] font-bold bg-amber-500/20 text-amber-400 border border-amber-500/30">🟡 OBSERVADO</span>`;
        } else {
            badgeDictamen = `<span class="px-2 py-0.5 rounded-full text-[11px] font-bold bg-rose-500/20 text-rose-400 border border-rose-500/30">🔴 RECHAZADO</span>`;
        }

        const totalJuicios = item.total_embargos_juicios || 0;
        const totalRech = item.total_rechazados || 0;

        tr.innerHTML = `
            <td class="p-3">
                <div class="font-mono-numbers font-bold text-white">#${item.numero_cheque}</div>
                <div class="text-[10px] text-slate-400">${item.nombre_banco}</div>
            </td>
            <td class="p-3">
                <div class="font-bold text-slate-200">${item.denominacion || item.cliente_presea}</div>
                <div class="text-[10px] font-mono-numbers text-slate-400">CUIT: ${item.cuit}</div>
            </td>
            <td class="p-3 font-mono-numbers font-bold text-white">$${item.monto.toLocaleString('es-AR', {minimumFractionDigits: 2})}</td>
            <td class="p-3">
                ${totalJuicios > 0 ? `<span class="px-2 py-0.5 rounded text-[11px] font-black bg-rose-500/20 text-rose-300 border border-rose-500/30">⚖️ ${totalJuicios} embargos/juicios</span>` : '<span class="text-emerald-400 text-xs font-semibold">0 juicios</span>'}
            </td>
            <td class="p-3 font-mono-numbers">
                ${totalRech > 0 ? `<span class="px-2 py-0.5 rounded text-[11px] font-black bg-rose-500/20 text-rose-300 border border-rose-500/30">🚫 ${totalRech} rechazados (${item.total_impagos || 0} impagos)</span>` : '<span class="text-emerald-400 text-xs font-semibold">0 rechazos</span>'}
            </td>
            <td class="p-3">
                <span class="px-1.5 py-0.5 rounded font-mono-numbers text-[11px] font-bold ${item.max_situacion > 2 ? 'bg-rose-500/20 text-rose-300' : (item.max_situacion === 2 ? 'bg-amber-500/20 text-amber-300' : 'bg-emerald-500/20 text-emerald-300')}">
                    Sit. ${item.max_situacion}
                </span>
            </td>
            <td class="p-3">
                <div class="mb-1">${badgeDictamen}</div>
                <div class="text-[11px] text-slate-300 leading-tight max-w-xs">${item.frase_diagnostico || item.recomendacion || ''}</div>
            </td>
        `;
        tbody.appendChild(tr);
    });

    lucide.createIcons();
}

// ==============================================================================
//  BANDEJA DE CONTROL PRE-RECIBO (HISTORIAL Y WORKFLOW)
// ==============================================================================

async function cargarBandeja() {
    const estado = document.getElementById("filtro-estado") ? document.getElementById("filtro-estado").value : "TODOS";
    const busqueda = document.getElementById("filtro-busqueda") ? document.getElementById("filtro-busqueda").value.trim() : "";

    const params = new URLSearchParams();
    if (estado) params.append("estado", estado);
    if (busqueda) params.append("busqueda", busqueda);
    agregarParamsFecha(params);

    try {
        const resp = await fetch(`/api/cheques?${params.toString()}`);
        const data = await resp.json();
        renderizarBandeja(data.cheques || []);
    } catch (err) {
        console.error("Error al cargar bandeja:", err);
    }
}

function filtrarBandeja() {
    cargarBandeja();
}

function recargarBandeja() {
    cargarBandeja();
    actualizarMetricas();
}

function renderizarBandeja(cheques) {
    const tbody = document.getElementById("tbody-bandeja");
    if (!tbody) return;

    if (cheques.length === 0) {
        tbody.innerHTML = `
            <tr>
                <td colspan="8" class="p-8 text-center text-slate-500">
                    No se encontraron cheques auditados con los filtros seleccionados.
                </td>
            </tr>
        `;
        return;
    }

    tbody.innerHTML = "";
    cheques.forEach(ch => {
        const tr = document.createElement("tr");
        tr.className = "hover:bg-white/5 transition";

        let badgeDictamen = "";
        if (ch.resultado === "APROBADO") {
            badgeDictamen = `<span class="px-2 py-0.5 rounded-full text-[11px] font-bold bg-emerald-500/20 text-emerald-400 border border-emerald-500/30">🟢 APROBADO</span>`;
        } else if (ch.resultado === "OBSERVADO") {
            badgeDictamen = `<span class="px-2 py-0.5 rounded-full text-[11px] font-bold bg-amber-500/20 text-amber-400 border border-amber-500/30">🟡 OBSERVADO</span>`;
        } else {
            badgeDictamen = `<span class="px-2 py-0.5 rounded-full text-[11px] font-bold bg-rose-500/20 text-rose-400 border border-rose-500/30">🔴 RECHAZADO</span>`;
        }

        let badgeEstadoPresea = "";
        if (ch.estado_presea === "RECIBO_GENERADO") {
            badgeEstadoPresea = `
                <div class="flex flex-col">
                    <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-sky-500/20 text-sky-400 border border-sky-500/30">
                        🧾 Recibo: ${ch.nro_recibo_presea || 'S/N'}
                    </span>
                    <span class="text-[10px] text-slate-400 mt-0.5">${ch.fecha_recibo_presea || ''}</span>
                </div>
            `;
        } else {
            badgeEstadoPresea = `<span class="px-2 py-0.5 rounded text-[10px] font-medium bg-slate-800 text-slate-400">⏳ Pendiente</span>`;
        }

        let resumenAlertas = "";
        const juicios = ch.total_embargos_juicios || 0;
        const rechTot = ch.total_rechazados || 0;
        if (juicios > 0 || rechTot > 0) {
            resumenAlertas = `
                <div class="mt-1 flex flex-col gap-0.5 text-[10px]">
                    ${juicios > 0 ? `<span class="text-rose-400 font-bold">⚖️ ${juicios} embargos/juicios</span>` : ''}
                    ${rechTot > 0 ? `<span class="text-rose-400 font-bold">🚫 ${rechTot} cheques rechazados</span>` : ''}
                </div>
            `;
        } else {
            resumenAlertas = `<div class="mt-0.5 text-[10px] text-emerald-400">✓ 0 juicios • 0 rechazos</div>`;
        }

        tr.innerHTML = `
            <td class="p-3">
                <div class="font-mono-numbers font-bold text-sky-400 text-xs">#${ch.uuid}</div>
                <div class="text-[10px] text-slate-400">${ch.fecha_auditoria}</div>
            </td>
            <td class="p-3">
                <div class="font-medium text-slate-200">${ch.denominacion || 'S/D'}</div>
                <div class="text-[10px] font-mono-numbers text-slate-400">CUIT: ${ch.cuit}</div>
            </td>
            <td class="p-3">
                <div class="font-mono-numbers font-bold text-white">N° ${ch.numero_cheque}</div>
                <div class="text-[10px] text-slate-400">${ch.nombre_banco}</div>
            </td>
            <td class="p-3 font-mono-numbers font-bold text-white">$${ch.monto.toLocaleString('es-AR', {minimumFractionDigits: 2})}</td>
            <td class="p-3 text-slate-300">${ch.cliente_presea || '-'}</td>
            <td class="p-3">
                <div>${badgeDictamen}</div>
                ${resumenAlertas}
            </td>
            <td class="p-3">${badgeEstadoPresea}</td>
            <td class="p-3 text-right">
                <div class="flex items-center justify-end gap-1.5">
                    <button onclick="window.open('/api/certificado/${ch.uuid}', '_blank')" class="p-1.5 rounded-lg bg-white/5 hover:bg-white/10 text-slate-300 hover:text-white" title="Ver Certificado">
                        <i data-lucide="printer" class="w-3.5 h-3.5"></i>
                    </button>
                    ${ch.estado_presea !== 'RECIBO_GENERADO' ? `
                        <button onclick="abrirModalRecibo(${ch.id}, '${ch.numero_cheque}')" class="px-2 py-1 rounded-lg bg-sky-600 hover:bg-sky-500 text-white text-[10px] font-bold" title="Vincular a Recibo Presea">
                            + Recibo
                        </button>
                    ` : ''}
                    <button onclick="borrarChequeIndividual(${ch.id}, '${ch.numero_cheque}')" class="p-1.5 rounded-lg bg-rose-500/10 hover:bg-rose-500/25 text-rose-400 hover:text-rose-200" title="Borrar este cheque">
                        <i data-lucide="trash-2" class="w-3.5 h-3.5"></i>
                    </button>
                </div>
            </td>
        `;
        tbody.appendChild(tr);
    });

    lucide.createIcons();
}

// ==============================================================================
//  MODAL: VINCULAR RECIBO PRESEA
// ==============================================================================

function abrirModalRecibo(chequeId, nroCheque) {
    document.getElementById("modal-cheque-id").value = chequeId;
    document.getElementById("modal-input-recibo").value = "";
    document.getElementById("modal-recibo").classList.remove("hidden");
    document.getElementById("modal-input-recibo").focus();
}

function cerrarModalRecibo() {
    document.getElementById("modal-recibo").classList.add("hidden");
}

async function confirmarReciboPresea() {
    const chequeId = document.getElementById("modal-cheque-id").value;
    const nroRecibo = document.getElementById("modal-input-recibo").value.trim();
    const usuario = document.getElementById("modal-input-usuario").value.trim() || "Tesorería";

    if (!nroRecibo) {
        alert("Por favor ingresá el número de recibo de Presea ERP.");
        return;
    }

    try {
        const resp = await fetch(`/api/cheques/${chequeId}/marcar-recibo`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ nro_recibo: nroRecibo, usuario: usuario })
        });

        if (!resp.ok) {
            throw new Error("No se pudo actualizar el cheque");
        }

        cerrarModalRecibo();
        await cargarBandeja();
        await actualizarMetricas();
    } catch (err) {
        alert(`Error al registrar el recibo: ${err.message}`);
    }
}

// ==============================================================================
//  RADIOGRAFÍA DIRECTA CUIT (DEUDORES BCRA)
// ==============================================================================

function investigarCuitDirectamente(cuit) {
    const clean = String(cuit || "").replace(/\D/g, "");
    if (!clean) return;
    document.getElementById("input-cuit-directo").value = clean;
    cambiarTab("cuit");
    consultarCuitDirecto();
}

function formatearPesosDesdeMiles(montoMiles) {
    const pesos = Math.round((Number(montoMiles) || 0) * 1000);
    return "$" + pesos.toLocaleString("es-AR");
}

function actualizarBotonLimpiarCuit() {
    const input = document.getElementById("input-cuit-directo");
    const container = document.getElementById("cuit-directo-resultado");
    const btnX = document.getElementById("btn-limpiar-cuit-x");
    const btnLimpiar = document.getElementById("btn-limpiar-cuit");
    const hayContenido = Boolean((input && input.value.trim()) || (container && !container.classList.contains("hidden")));
    if (btnX) btnX.classList.toggle("hidden", !hayContenido);
    if (btnLimpiar) btnLimpiar.classList.toggle("hidden", !hayContenido);
}

function limpiarConsultaCuit() {
    const input = document.getElementById("input-cuit-directo");
    const container = document.getElementById("cuit-directo-resultado");
    if (input) {
        input.value = "";
        input.focus();
    }
    if (container) {
        container.innerHTML = "";
        container.classList.add("hidden");
    }
    actualizarBotonLimpiarCuit();
}

async function consultarCuitDirecto() {
    const cuitInput = document.getElementById("input-cuit-directo").value.replace(/\D/g, "");
    if (!validarCuitModulo11(cuitInput)) {
        alert("El CUIT ingresado no es válido según las reglas de AFIP.");
        return;
    }

    const container = document.getElementById("cuit-directo-resultado");
    container.classList.remove("hidden");
    actualizarBotonLimpiarCuit();
    container.innerHTML = `
        <div class="p-8 text-center text-slate-400 flex items-center justify-center gap-3">
            <span class="animate-spin">⏳</span> Consultando en vivo Central de Deudores, Evolución 24 meses y Cheques Rechazados del Banco Central (BCRA)...
        </div>
    `;

    try {
        const resp = await fetch(`/api/consultar-cuit/${cuitInput}`);
        if (!resp.ok) throw new Error("Error consultando el CUIT en el BCRA");
        const data = await resp.json();

        const deudores = data.deudores || {};
        const rech = data.rechazados || {};
        const hist = data.historicas || {};
        const resEj = data.resumen_ejecutivo || {};

        let bannerVeredicto = "";
        if (resEj.veredicto === "ALTO_RIESGO") {
            bannerVeredicto = `<span class="px-3 py-1.5 rounded-full text-xs font-extrabold uppercase bg-rose-500/20 text-rose-300 border border-rose-500/40">🔴 ALTO RIESGO — NO RECIBIR CHEQUES</span>`;
        } else if (resEj.veredicto === "PRECAUCION") {
            bannerVeredicto = `<span class="px-3 py-1.5 rounded-full text-xs font-extrabold uppercase bg-amber-500/20 text-amber-300 border border-amber-500/40">🟡 PRECAUCIÓN — REVISAR ANTECEDENTES</span>`;
        } else {
            bannerVeredicto = `<span class="px-3 py-1.5 rounded-full text-xs font-extrabold uppercase bg-emerald-500/20 text-emerald-300 border border-emerald-500/40">🟢 APTO / SIN ALERTAS EN BCRA</span>`;
        }

        // Evolución 24 meses
        let histHtml = "";
        const periodos = (hist.periodos || []).slice(0, 24);
        if (periodos.length > 0) {
            histHtml = `<div class="grid grid-cols-4 sm:grid-cols-6 md:grid-cols-12 gap-1.5 mt-2">`;
            periodos.forEach(p => {
                const bg = p.max_situacion >= 3 ? "bg-rose-500/25 border-rose-500/50 text-rose-300" : (p.max_situacion === 2 ? "bg-amber-500/25 border-amber-500/50 text-amber-300" : "bg-emerald-500/15 border-emerald-500/30 text-emerald-300");
                histHtml += `
                    <div class="p-1.5 rounded-lg border text-center ${bg}" title="Deuda: ${formatearPesosDesdeMiles(p.deuda_miles)} • Entidades: ${p.entidades_activas}">
                        <div class="text-[9px] font-mono-numbers opacity-80">${p.periodo_fmt}</div>
                        <div class="text-xs font-black">Sit.${p.max_situacion}</div>
                    </div>
                `;
            });
            histHtml += `</div>`;
        } else {
            histHtml = `<div class="text-xs text-slate-500 mt-1">Sin deudas informadas en los últimos 24 meses en el Banco Central.</div>`;
        }

        let entidadesHtml = "";
        (deudores.entidades || []).forEach(ent => {
            const sitColor = ent.situacion > 2 ? 'text-rose-400 bg-rose-500/10' : (ent.situacion === 2 ? 'text-amber-400 bg-amber-500/10' : 'text-emerald-400 bg-emerald-500/10');
            entidadesHtml += `
                <tr class="border-b border-white/5 hover:bg-white/5">
                    <td class="p-3 font-medium text-white">${ent.entidad}</td>
                    <td class="p-3 whitespace-nowrap"><span class="inline-block whitespace-nowrap px-2 py-0.5 rounded text-xs font-bold ${sitColor}">Sit. ${ent.situacion}</span></td>
                    <td class="p-3 font-mono-numbers whitespace-nowrap">${formatearPesosDesdeMiles(ent.monto)}</td>
                    <td class="p-3 font-mono-numbers whitespace-nowrap">${ent.diasAtrasoPago || 0} días</td>
                    <td class="p-3 whitespace-nowrap">${ent.procesoJud ? '<span class="text-rose-400 font-bold whitespace-nowrap">⚖️ SI</span>' : '<span class="text-slate-500">NO</span>'}</td>
                </tr>
            `;
        });

        let rechHtml = "";
        (rech.cheques || []).forEach(ch => {
            rechHtml += `
                <tr class="border-b border-white/5 hover:bg-white/5">
                    <td class="p-2.5 font-mono-numbers whitespace-nowrap">#${ch.nroCheque}</td>
                    <td class="p-2.5 font-mono-numbers whitespace-nowrap">$${(ch.monto || 0).toLocaleString('es-AR', {minimumFractionDigits: 2})}</td>
                    <td class="p-2.5 whitespace-nowrap">${ch.fechaRechazo || '-'}</td>
                    <td class="p-2.5 text-rose-300">${ch.causal}</td>
                    <td class="p-2.5 whitespace-nowrap">${ch.pagado ? `<span class="text-emerald-400 whitespace-nowrap">Pagado (${ch.fechaPago})</span>` : '<span class="text-rose-400 font-bold whitespace-nowrap">IMPAGO</span>'}</td>
                </tr>
            `;
        });

        container.innerHTML = `
            <div class="glass-card rounded-xl p-5 border border-white/10 space-y-5">
                <div class="flex flex-wrap justify-between items-center gap-3 pb-4 border-b border-white/10">
                    <div>
                        <h3 class="text-xl font-bold text-white">${data.denominacion || 'Sin denominación informada en BCRA'}</h3>
                        <p class="text-xs text-slate-400 font-mono-numbers">CUIT: ${data.cuit} • Último Período BCRA: ${deudores.periodo || 'S/D'} • Consultado: ${data.consultado_el || ''}</p>
                    </div>
                    <div class="flex flex-wrap items-center gap-2">
                        ${bannerVeredicto}
                        <button onclick="window.print()" class="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-xs font-semibold text-slate-200 border border-white/10">🖨️ Imprimir</button>
                    </div>
                </div>

                <!-- 5 KPIS COMPLETOS DEL BCRA -->
                <div class="grid grid-cols-2 md:grid-cols-5 gap-3 text-center">
                    <div class="p-3 rounded-xl bg-slate-900/80 border border-white/10">
                        <div class="text-[10px] text-slate-400 uppercase font-bold">Situación Actual</div>
                        <div class="text-xl font-black mt-1 ${resEj.max_situacion >= 3 ? 'text-rose-400' : (resEj.max_situacion === 2 ? 'text-amber-400' : 'text-emerald-400')}">Sit. ${resEj.max_situacion || 1}</div>
                    </div>
                    <div class="p-3 rounded-xl bg-slate-900/80 border border-white/10">
                        <div class="text-[10px] text-slate-400 uppercase font-bold">Peor Sit. (24m)</div>
                        <div class="text-xl font-black mt-1 ${resEj.peor_situacion_24m >= 3 ? 'text-rose-400' : (resEj.peor_situacion_24m === 2 ? 'text-amber-400' : 'text-emerald-400')}">Sit. ${resEj.peor_situacion_24m || 1}</div>
                    </div>
                    <div class="p-3 rounded-xl bg-slate-900/80 border border-white/10">
                        <div class="text-[10px] text-slate-400 uppercase font-bold">Embargos / Juicios</div>
                        <div class="text-xl font-black mt-1 font-mono-numbers ${resEj.total_embargos_juicios > 0 ? 'text-rose-400' : 'text-emerald-400'}">${resEj.total_embargos_juicios || 0}</div>
                    </div>
                    <div class="p-3 rounded-xl bg-slate-900/80 border border-white/10">
                        <div class="text-[10px] text-slate-400 uppercase font-bold">Cheques Rechazados</div>
                        <div class="text-xl font-black mt-1 font-mono-numbers ${resEj.total_rechazados > 0 ? 'text-rose-400' : 'text-emerald-400'}">${resEj.total_rechazados || 0}</div>
                        <div class="text-[10px] text-rose-300">${resEj.total_impagos || 0} impagos</div>
                    </div>
                    <div class="p-3 rounded-xl bg-slate-900/80 border border-white/10 col-span-2 md:col-span-1">
                        <div class="text-[10px] text-slate-400 uppercase font-bold">Deuda Bancaria</div>
                        <div class="text-sm md:text-base font-black mt-1 font-mono-numbers text-sky-300">${formatearPesosDesdeMiles(resEj.deuda_total_miles)}</div>
                        <div class="text-[10px] text-slate-400">${deudores.cantidad_entidades || 0} bancos</div>
                    </div>
                </div>

                <!-- EVOLUCIÓN HISTÓRICA 24 MESES -->
                <div class="p-4 rounded-xl bg-slate-900/60 border border-white/10">
                    <h4 class="text-xs font-bold text-slate-300 uppercase tracking-wider">Evolución Crediticia — Últimos 24 Meses (BCRA)</h4>
                    ${histHtml}
                </div>

                <div class="grid grid-cols-1 md:grid-cols-2 gap-6">
                    <!-- ENTIDADES FINANCIERAS -->
                    <div>
                        <h4 class="text-xs font-bold text-slate-300 uppercase tracking-wider mb-2">Entidades Financieras Informadas</h4>
                        <div class="overflow-x-auto rounded-xl border border-white/10">
                            <table class="w-full text-left text-xs">
                                <thead class="bg-slate-900 text-slate-400 border-b border-white/10">
                                    <tr>
                                        <th class="p-3">Banco</th>
                                        <th class="p-3 whitespace-nowrap">Sit.</th>
                                        <th class="p-3 whitespace-nowrap">Deuda</th>
                                        <th class="p-3 whitespace-nowrap">Atraso</th>
                                        <th class="p-3 whitespace-nowrap">Juicio</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    ${entidadesHtml || '<tr><td colspan="5" class="p-4 text-center text-slate-500">Sin deudas informadas actualmente</td></tr>'}
                                </tbody>
                            </table>
                        </div>
                    </div>

                    <!-- REGISTRO CHEQUES RECHAZADOS -->
                    <div>
                        <h4 class="text-xs font-bold text-slate-300 uppercase tracking-wider mb-2">Historial Detallado de Cheques Rechazados (${rech.total_rechazados || 0})</h4>
                        <div class="overflow-x-auto rounded-xl border border-white/10 max-h-80">
                            <table class="w-full text-left text-xs">
                                <thead class="bg-slate-900 text-slate-400 border-b border-white/10 sticky top-0">
                                    <tr>
                                        <th class="p-2">N°</th>
                                        <th class="p-2">Monto</th>
                                        <th class="p-2">Fecha</th>
                                        <th class="p-2">Causal</th>
                                        <th class="p-2">Estado</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    ${rechHtml || '<tr><td colspan="5" class="p-4 text-center text-emerald-400">✓ 0 Cheques rechazados en BCRA</td></tr>'}
                                </tbody>
                            </table>
                        </div>
                    </div>
                </div>
            </div>
        `;
    } catch (err) {
        container.innerHTML = `<div class="p-4 rounded-xl bg-rose-950/40 border border-rose-500/40 text-rose-300 text-sm">Error: ${err.message}</div>`;
    }
}

// ==============================================================================
//  MÉTRICAS DEL DASHBOARD
// ==============================================================================

// ==============================================================================
//  SELECTOR DE FECHA DIARIA Y PRESETS (CLIC DERECHO + BANDEJA SINCRONIZADA)
// ==============================================================================

let FECHA_MODO = "HOY"; // HOY | AYER | SEMANA | ULT7 | MES | MES_ANTERIOR | DIA | TODAS
let FECHA_DIA_ACTIVO = "";
let FECHA_DESDE = "";
let FECHA_HASTA = "";

function obtenerHoyArgentinaISO() {
    const now = new Date();
    const ar = new Date(now.getTime() - 3 * 3600 * 1000);
    const y = ar.getUTCFullYear();
    const m = String(ar.getUTCMonth() + 1).padStart(2, "0");
    const d = String(ar.getUTCDate()).padStart(2, "0");
    return `${y}-${m}-${d}`;
}

function _sumarDiasISO(isoStr, delta) {
    const [y, m, d] = isoStr.split("-").map(Number);
    const dt = new Date(Date.UTC(y, m - 1, d + delta));
    return `${dt.getUTCFullYear()}-${String(dt.getUTCMonth() + 1).padStart(2, "0")}-${String(dt.getUTCDate()).padStart(2, "0")}`;
}

function _fmtDMY(isoStr) {
    if (!isoStr || isoStr.length < 10) return "";
    const [y, m, d] = isoStr.slice(0, 10).split("-");
    return `${d}/${m}/${y}`;
}

function _fmtDM(isoStr) {
    if (!isoStr || isoStr.length < 10) return "";
    const [, m, d] = isoStr.slice(0, 10).split("-");
    return `${d}/${m}`;
}

function obtenerFechaDiaActiva() {
    if (!FECHA_DIA_ACTIVO) {
        FECHA_DIA_ACTIVO = obtenerHoyArgentinaISO();
    }
    return FECHA_DIA_ACTIVO;
}

function agregarParamsFecha(params) {
    if (FECHA_MODO === "TODAS") {
        params.append("fecha", "TODAS");
    } else if (FECHA_DESDE || FECHA_HASTA) {
        if (FECHA_DESDE) params.append("fecha_desde", FECHA_DESDE);
        if (FECHA_HASTA) params.append("fecha_hasta", FECHA_HASTA);
    } else {
        params.append("fecha", obtenerFechaDiaActiva());
    }
}

function actualizarEtiquetaFechaUI() {
    const hoy = obtenerHoyArgentinaISO();
    const f = obtenerFechaDiaActiva();

    const inpTop = document.getElementById("filtro-fecha-dia");
    if (inpTop && FECHA_MODO !== "TODAS") inpTop.value = f;
    const inpBand = document.getElementById("filtro-fecha-bandeja");
    if (inpBand && FECHA_MODO !== "TODAS") inpBand.value = f;

    const selBand = document.getElementById("filtro-periodo-bandeja");
    if (selBand && selBand.value !== FECHA_MODO) {
        selBand.value = FECHA_MODO;
    }

    const lbl = document.getElementById("label-fecha-activa");
    if (lbl) {
        if (FECHA_MODO === "TODAS") {
            lbl.textContent = "Todos los movimientos";
        } else if (FECHA_MODO === "HOY") {
            lbl.textContent = `Hoy · ${_fmtDMY(hoy)}`;
        } else if (FECHA_MODO === "AYER") {
            lbl.textContent = `Ayer · ${_fmtDMY(f)}`;
        } else if (FECHA_MODO === "SEMANA") {
            lbl.textContent = `Esta semana (${_fmtDM(FECHA_DESDE)} a ${_fmtDM(FECHA_HASTA)})`;
        } else if (FECHA_MODO === "ULT7") {
            lbl.textContent = `Últimos 7 días (${_fmtDM(FECHA_DESDE)} a ${_fmtDM(FECHA_HASTA)})`;
        } else if (FECHA_MODO === "MES") {
            lbl.textContent = `Este mes (${_fmtDM(FECHA_DESDE)} a ${_fmtDM(FECHA_HASTA)})`;
        } else if (FECHA_MODO === "MES_ANTERIOR") {
            lbl.textContent = `Mes pasado (${_fmtDM(FECHA_DESDE)} a ${_fmtDM(FECHA_HASTA)})`;
        } else {
            lbl.textContent = f === hoy ? `Hoy · ${_fmtDMY(f)}` : _fmtDMY(f);
        }
    }

    const expBtn = document.getElementById("btn-exportar-excel-header");
    if (expBtn) {
        const p = new URLSearchParams();
        agregarParamsFecha(p);
        expBtn.setAttribute("href", `/api/exportar-csv?${p.toString()}`);
    }
}

function cerrarMenuFecha() {
    const menu = document.getElementById("menu-presets-fecha");
    if (menu) menu.classList.add("hidden");
}

function abrirMenuFecha(ev) {
    if (ev) {
        ev.preventDefault();
        ev.stopPropagation();
    }
    const menu = document.getElementById("menu-presets-fecha");
    if (!menu) return;

    const wasHidden = menu.classList.contains("hidden");
    if (!wasHidden && ev && ev.type === "click") {
        menu.classList.add("hidden");
        return;
    }

    menu.classList.remove("hidden");
    let x = 24, y = 120;
    if (ev && ev.type === "contextmenu") {
        x = ev.clientX;
        y = ev.clientY;
    } else if (ev && ev.currentTarget) {
        const rect = ev.currentTarget.getBoundingClientRect();
        x = rect.left;
        y = rect.bottom + 6;
    }
    const maxX = Math.max(12, window.innerWidth - 240);
    const maxY = Math.max(12, window.innerHeight - 290);
    menu.style.left = `${Math.min(x, maxX)}px`;
    menu.style.top = `${Math.min(y, maxY)}px`;
}

document.addEventListener("click", (ev) => {
    const menu = document.getElementById("menu-presets-fecha");
    if (menu && !menu.classList.contains("hidden") && !menu.contains(ev.target)) {
        cerrarMenuFecha();
    }
});
document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") cerrarMenuFecha();
});

function inicializarFechaDiaUI() {
    FECHA_MODO = "HOY";
    FECHA_DIA_ACTIVO = obtenerHoyArgentinaISO();
    FECHA_DESDE = "";
    FECHA_HASTA = "";
    actualizarEtiquetaFechaUI();
}

async function refrescarVistasPorDia() {
    actualizarEtiquetaFechaUI();
    await actualizarMetricas();
    const tabBandeja = document.getElementById("tab-bandeja");
    if (tabBandeja && !tabBandeja.classList.contains("hidden")) {
        cargarBandeja();
    }
    const tabInv = document.getElementById("tab-investigacion");
    if (tabInv && !tabInv.classList.contains("hidden")) {
        cargarInvestigacion();
    }
}

function aplicarPresetFecha(modo) {
    cerrarMenuFecha();
    const hoy = obtenerHoyArgentinaISO();
    const [y, m, d] = hoy.split("-").map(Number);

    FECHA_MODO = modo;
    FECHA_DESDE = "";
    FECHA_HASTA = "";

    if (modo === "HOY") {
        FECHA_DIA_ACTIVO = hoy;
    } else if (modo === "AYER") {
        FECHA_DIA_ACTIVO = _sumarDiasISO(hoy, -1);
    } else if (modo === "SEMANA") {
        const dtHoy = new Date(Date.UTC(y, m - 1, d));
        const dow = (dtHoy.getUTCDay() + 6) % 7; // lunes = 0
        FECHA_DESDE = _sumarDiasISO(hoy, -dow);
        FECHA_HASTA = hoy;
        FECHA_DIA_ACTIVO = hoy;
    } else if (modo === "ULT7") {
        FECHA_DESDE = _sumarDiasISO(hoy, -6);
        FECHA_HASTA = hoy;
        FECHA_DIA_ACTIVO = hoy;
    } else if (modo === "MES") {
        FECHA_DESDE = `${y}-${String(m).padStart(2, "0")}-01`;
        FECHA_HASTA = hoy;
        FECHA_DIA_ACTIVO = hoy;
    } else if (modo === "MES_ANTERIOR") {
        const prevStart = new Date(Date.UTC(y, m - 2, 1));
        const prevEnd = new Date(Date.UTC(y, m - 1, 0));
        FECHA_DESDE = `${prevStart.getUTCFullYear()}-${String(prevStart.getUTCMonth() + 1).padStart(2, "0")}-01`;
        FECHA_HASTA = `${prevEnd.getUTCFullYear()}-${String(prevEnd.getUTCMonth() + 1).padStart(2, "0")}-${String(prevEnd.getUTCDate()).padStart(2, "0")}`;
        FECHA_DIA_ACTIVO = FECHA_HASTA;
    } else if (modo === "TODAS") {
        FECHA_DIA_ACTIVO = hoy;
    }

    refrescarVistasPorDia();
}

function onCambioPeriodoBandeja(val) {
    if (val === "DIA") {
        const inp = document.getElementById("filtro-fecha-bandeja");
        cambiarFechaDia((inp && inp.value) || obtenerFechaDiaActiva());
        return;
    }
    aplicarPresetFecha(val);
}

function cambiarFechaDia(nuevaFecha) {
    if (!nuevaFecha) return;
    const hoy = obtenerHoyArgentinaISO();
    const ayer = _sumarDiasISO(hoy, -1);
    FECHA_DIA_ACTIVO = nuevaFecha.slice(0, 10);
    FECHA_DESDE = "";
    FECHA_HASTA = "";
    if (FECHA_DIA_ACTIVO === hoy) FECHA_MODO = "HOY";
    else if (FECHA_DIA_ACTIVO === ayer) FECHA_MODO = "AYER";
    else FECHA_MODO = "DIA";
    refrescarVistasPorDia();
}

function moverFechaDia(deltaDias) {
    const nueva = _sumarDiasISO(obtenerFechaDiaActiva(), deltaDias);
    cambiarFechaDia(nueva);
}

function irAHoyDia() {
    aplicarPresetFecha("HOY");
}

function abrirModalBorrarCheques() {
    const lbl = document.getElementById("modal-borrar-periodo-lbl");
    const activeLbl = document.getElementById("label-fecha-activa");
    if (lbl && activeLbl) lbl.textContent = activeLbl.textContent || "Hoy";
    const modal = document.getElementById("modal-borrar-cheques");
    if (modal) modal.classList.remove("hidden");
    lucide.createIcons();
}

function cerrarModalBorrarCheques() {
    const modal = document.getElementById("modal-borrar-cheques");
    if (modal) modal.classList.add("hidden");
}

async function ejecutarBorradoCheques(borrarTodos) {
    try {
        const params = new URLSearchParams();
        if (borrarTodos) {
            params.append("todos", "true");
        } else {
            agregarParamsFecha(params);
        }
        const resp = await fetch(`/api/cheques?${params.toString()}`, { method: "DELETE" });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "No se pudieron borrar los cheques");

        cerrarModalBorrarCheques();
        await actualizarMetricas();
        cargarBandeja();
        cargarInvestigacion();
        if (typeof cargarLotesBancarios === "function") cargarLotesBancarios();
        alert(`✅ Listo: se borraron ${data.eliminados || 0} cheque(s).`);
    } catch (err) {
        alert(`Error borrando cheques: ${err.message}`);
    }
}

async function borrarChequeIndividual(chequeId, nroCheque) {
    if (!confirm(`¿Borrar el cheque #${nroCheque} del registro?`)) return;
    try {
        const resp = await fetch(`/api/cheques/${chequeId}`, { method: "DELETE" });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "Error borrando cheque");
        await actualizarMetricas();
        cargarBandeja();
        cargarInvestigacion();
    } catch (err) {
        alert(err.message);
    }
}

async function actualizarMetricas() {
    try {
        actualizarEtiquetaFechaUI();
        const params = new URLSearchParams();
        agregarParamsFecha(params);
        const resp = await fetch(`/api/metricas?${params.toString()}`);
        const data = await resp.json();

        document.getElementById("stat-total").textContent = data.total_cheques || 0;
        document.getElementById("stat-monto-total").textContent = `$${(data.monto_total || 0).toLocaleString('es-AR', {minimumFractionDigits: 0})}`;

        document.getElementById("stat-aprobados").textContent = data.aprobados || 0;
        document.getElementById("stat-monto-aprobados").textContent = `$${(data.monto_aprobados || 0).toLocaleString('es-AR', {minimumFractionDigits: 0})}`;

        document.getElementById("stat-observados").textContent = data.observados || 0;
        document.getElementById("stat-monto-observados").textContent = `$${(data.monto_observados || 0).toLocaleString('es-AR', {minimumFractionDigits: 0})}`;

        document.getElementById("stat-rechazados").textContent = data.rechazados || 0;
        document.getElementById("stat-monto-rechazados").textContent = `$${(data.monto_rechazados || 0).toLocaleString('es-AR', {minimumFractionDigits: 0})}`;

        document.getElementById("stat-recibos").textContent = data.con_recibo_presea || 0;
        document.getElementById("stat-pendientes").textContent = data.pendientes_recibo || 0;

        const badgePend = document.getElementById("badge-pendientes-bandeja");
        if (badgePend) {
            badgePend.textContent = data.pendientes_recibo || 0;
        }
        const badgeInv = document.getElementById("badge-en-investigacion");
        if (badgeInv) {
            badgeInv.textContent = data.en_investigacion || 0;
        }
    } catch (err) {
        console.warn("Error actualizando métricas:", err);
    }
}

// ==============================================================================
//  OPCIÓN 1: IMPORTAR DESDE CUENTA BANCARIA (EXCEL / CSV)
// ==============================================================================

let BANCO_ORIGEN_SELECCIONADO = "AUTO";
let CHEQUES_IMPORTADOS_BANCO = [];
let LOTE_META_ACTUAL = null;

function seleccionarBancoOrigen(nombreBanco, btnEl) {
    BANCO_ORIGEN_SELECCIONADO = nombreBanco;
    document.querySelectorAll(".banco-pill").forEach(p => {
        p.classList.remove("border-emerald-500/60", "bg-emerald-500/15", "text-emerald-300", "font-bold");
        p.classList.add("border-white/10", "bg-slate-900/80", "text-slate-300", "font-semibold");
    });
    if (btnEl) {
        btnEl.classList.add("border-emerald-500/60", "bg-emerald-500/15", "text-emerald-300", "font-bold");
        btnEl.classList.remove("border-white/10", "bg-slate-900/80", "text-slate-300", "font-semibold");
    }
}

function onDropArchivoBanco(event) {
    event.preventDefault();
    const dz = document.getElementById("dropzone-banco");
    dz.classList.remove("border-emerald-400", "bg-emerald-950/20");
    if (event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files.length > 0) {
        subirArchivoBanco(event.dataTransfer.files[0]);
    }
}

function onSelectArchivoBanco(event) {
    if (event.target.files && event.target.files.length > 0) {
        subirArchivoBanco(event.target.files[0]);
        event.target.value = "";
    }
}

let RESULTADOS_BANCO_ACTUALES = [];
let FILTRO_BANCO_ACTUAL = "TODOS";
let VISTA_BANCO_ACTUAL = "tarjetas";

async function subirArchivoBanco(file) {
    const formData = new FormData();
    formData.append("file", file);
    formData.append("banco_origen", BANCO_ORIGEN_SELECCIONADO);

    document.getElementById("banco-preview-section").classList.remove("hidden");
    document.getElementById("banco-resumen-auditoria").classList.add("hidden");
    document.getElementById("banco-export-bar").classList.add("hidden");
    document.getElementById("banco-controles-vista").classList.add("hidden");
    document.getElementById("banco-tabla-wrapper").classList.add("hidden");
    document.getElementById("banco-tarjetas-container").innerHTML = `
        <div class="glass-panel rounded-2xl p-10 border border-sky-500/30 text-center flex flex-col items-center justify-center">
            <div class="w-12 h-12 rounded-full border-4 border-sky-500/20 border-t-sky-500 animate-spin mb-3"></div>
            <div class="text-sm font-bold text-white">Leyendo archivo bancario (${file.name}) y consultando al Banco Central (BCRA)...</div>
            <div class="text-xs text-slate-400 mt-1">Verificando denuncias, embargos/juicios, situación crediticia y cheques rechazados</div>
        </div>
    `;

    try {
        const resp = await fetch("/api/importar-banco", { method: "POST", body: formData });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "No se pudo leer el archivo del banco");
        mostrarPreviewChequesBanco(data);
        // Auditar automáticamente contra el BCRA para mostrar las tarjetas de dictamen al instante
        await auditarChequesDeBanco();
    } catch (err) {
        alert(`Error al importar archivo: ${err.message}`);
        document.getElementById("banco-preview-section").classList.add("hidden");
    }
}

function mostrarPreviewChequesBanco(data) {
    CHEQUES_IMPORTADOS_BANCO = data.cheques || [];
    LOTE_META_ACTUAL = {
        filename: data.archivo || "cheques_banco.csv",
        banco_origen: data.banco_origen_detectado || "Archivo Bancario",
        delimiter: data.delimiter || ";",
        header_rows: data.header_rows || []
    };
    document.getElementById("banco-preview-section").classList.remove("hidden");
    document.getElementById("banco-resumen-auditoria").classList.add("hidden");
    document.getElementById("banco-export-bar").classList.add("hidden");
    document.getElementById("banco-detectado-badge").textContent = `🏦 ${data.banco_origen_detectado || 'Banco'}`;
    document.getElementById("banco-archivo-nombre").textContent = data.archivo || "";
    document.getElementById("banco-total-cheques").textContent = data.total_cheques || CHEQUES_IMPORTADOS_BANCO.length;
    document.getElementById("banco-total-monto").textContent = `$${(data.monto_total || 0).toLocaleString('es-AR', {minimumFractionDigits: 2})}`;

    const tbody = document.getElementById("tbody-banco");
    tbody.innerHTML = "";

    CHEQUES_IMPORTADOS_BANCO.forEach((ch, idx) => {
        const tr = document.createElement("tr");
        tr.id = `banco-row-${idx}`;
        tr.className = "hover:bg-white/5 transition";
        tr.innerHTML = `
            <td class="p-3">
                <div class="font-mono-numbers font-bold text-white">N° ${ch.numero_cheque || '-'}</div>
                <div class="text-[10px] text-slate-400">${ch.nombre_banco || 'Sin banco'} ${ch.codigo_entidad ? `(Cód. ${ch.codigo_entidad})` : ''}</div>
                ${ch.es_tercero ? '<span class="inline-block mt-1 px-1.5 py-0.5 rounded text-[9px] font-bold bg-purple-500/20 text-purple-300 border border-purple-500/30">Cheque de 3ros (Endosado)</span>' : ''}
            </td>
            <td class="p-3 space-y-1">
                <div>
                    <span class="text-[9px] uppercase text-slate-500 font-bold">Librador:</span>
                    <div class="font-semibold text-slate-200">${ch.razon_social || 'A consultar en BCRA'}</div>
                    <div class="text-[10px] font-mono-numbers ${ch.cuit_valido ? 'text-slate-400' : 'text-rose-400 font-bold'}">
                        CUIT: ${ch.cuit || 'Falta'} ${ch.cuit_valido ? '' : '⚠️ Inválido'}
                    </div>
                </div>
                ${ch.es_tercero ? `
                    <div class="pt-1 border-t border-white/5">
                        <span class="text-[9px] uppercase text-sky-400 font-bold">Entregado / Endosado por:</span>
                        <div class="text-[11px] font-semibold text-sky-300">${ch.nombre_endosante || 'Cliente'}</div>
                        <div class="text-[10px] font-mono-numbers text-sky-400/80">CUIT: ${ch.cuit_endosante}</div>
                    </div>
                ` : ''}
            </td>
            <td class="p-3">
                <div class="font-mono-numbers font-bold text-white">$${(ch.monto || 0).toLocaleString('es-AR', {minimumFractionDigits: 2})}</div>
                <div class="text-[10px] text-slate-400">Vto: ${ch.fecha_vto || 'Al día'}</div>
            </td>
            <td class="p-3 text-slate-500 text-xs">
                ${ch.es_tercero ? 'Controlará Librador + Endosante en BCRA' : 'Pendiente de consulta BCRA'}
            </td>
            <td class="p-3">
                <span class="px-2 py-0.5 rounded-full text-[10px] font-semibold bg-slate-800 text-slate-300 border border-white/10">
                    ⏳ ${ch.estado_banco || 'Listo para auditar'}
                </span>
            </td>
        `;
        tbody.appendChild(tr);
    });

    lucide.createIcons();
}

function limpiarImportacionBanco() {
    CHEQUES_IMPORTADOS_BANCO = [];
    RESULTADOS_BANCO_ACTUALES = [];
    document.getElementById("banco-preview-section").classList.add("hidden");
    document.getElementById("banco-resumen-auditoria").classList.add("hidden");
    document.getElementById("banco-export-bar").classList.add("hidden");
    document.getElementById("banco-controles-vista").classList.add("hidden");
    document.getElementById("banco-tarjetas-container").innerHTML = "";
}

function filtrarResultadosBanco(filtro, btnEl) {
    FILTRO_BANCO_ACTUAL = filtro;
    document.querySelectorAll(".filtro-banco-btn").forEach(b => {
        b.classList.remove("bg-sky-500/20", "text-sky-300", "border-sky-500/40", "font-bold");
        b.classList.add("bg-slate-900", "text-slate-300", "border-white/10", "font-semibold");
    });
    if (btnEl) {
        btnEl.classList.add("bg-sky-500/20", "text-sky-300", "border-sky-500/40", "font-bold");
        btnEl.classList.remove("bg-slate-900", "text-slate-300", "border-white/10", "font-semibold");
    }
    renderizarTarjetasBanco(RESULTADOS_BANCO_ACTUALES);
}

function cambiarVistaBanco(modo) {
    VISTA_BANCO_ACTUAL = modo;
    const tarjetas = document.getElementById("banco-tarjetas-container");
    const tablaWrap = document.getElementById("banco-tabla-wrapper");
    const btnT = document.getElementById("btn-vista-tarjetas");
    const btnL = document.getElementById("btn-vista-tabla");

    if (modo === "tabla") {
        tarjetas.classList.add("hidden");
        tablaWrap.classList.remove("hidden");
        btnL.className = "px-3 py-1 rounded-lg text-xs font-bold bg-sky-600 text-white";
        btnT.className = "px-3 py-1 rounded-lg text-xs font-semibold text-slate-400 hover:text-white";
    } else {
        tarjetas.classList.remove("hidden");
        tablaWrap.classList.add("hidden");
        btnT.className = "px-3 py-1 rounded-lg text-xs font-bold bg-sky-600 text-white";
        btnL.className = "px-3 py-1 rounded-lg text-xs font-semibold text-slate-400 hover:text-white";
    }
}

function renderizarTarjetasBanco(items) {
    const container = document.getElementById("banco-tarjetas-container");
    if (!container) return;

    const filtrados = (items || []).filter(item => {
        if (!item.valido) return FILTRO_BANCO_ACTUAL === "TODOS";
        if (FILTRO_BANCO_ACTUAL === "TODOS") return true;
        return item.resultado === FILTRO_BANCO_ACTUAL;
    });

    if (filtrados.length === 0) {
        container.innerHTML = `<div class="p-8 text-center rounded-2xl bg-white/5 border border-white/5 text-slate-400 text-sm">No hay cheques con este filtro.</div>`;
        return;
    }

    const descSit = {
        1: "Normal al día",
        2: "Mora leve (<90d)",
        3: "Con problemas",
        4: "Alto riesgo",
        5: "Irrecuperable",
        6: "Técnica irrec."
    };

    container.innerHTML = "";
    filtrados.forEach(item => {
        if (!item.valido) {
            const errDiv = document.createElement("div");
            errDiv.className = "rounded-2xl p-5 border-2 border-rose-500/50 bg-rose-950/40 text-rose-300 text-sm font-bold";
            errDiv.textContent = `⚠️ Error leyendo cheque: ${item.error}`;
            container.appendChild(errDiv);
            return;
        }

        const res = item.resultado;
        const juicios = item.total_embargos_juicios || 0;
        const rechTot = item.total_rechazados || 0;
        const impagos = item.total_impagos || 0;
        const maxSit = item.max_situacion || 1;
        const cantEnt = item.cantidad_entidades || 0;
        const deudaMiles = item.total_deuda_miles || 0;
        const diasAtraso = item.dias_atraso_max || 0;
        const pagados = item.total_pagados || 0;
        const end = item.endosante_bcra;

        // Colores del recuadro principal y banner
        let diagBoxCls, diagBadgeCls, diagBadgeTxt;
        let bannerCls, iconBoxCls, iconName, vBadgeCls, vBadgeTxt, vTitulo;

        if (res === "APROBADO") {
            diagBoxCls = "bg-emerald-950/50 border-emerald-500/60 shadow-emerald-950/40";
            diagBadgeCls = "bg-emerald-500/25 text-emerald-300 border-emerald-500/50";
            diagBadgeTxt = "✅ DICTAMEN: CHEQUE APTO PARA RECIBO PRESEA";
            bannerCls = "bg-emerald-950/35 border-emerald-500/40";
            iconBoxCls = "bg-emerald-500/20 text-emerald-400";
            iconName = "check-circle";
            vBadgeCls = "bg-emerald-500/20 text-emerald-300 border-emerald-500/40";
            vBadgeTxt = "🟢 APTO RECIBO PRESEA";
            vTitulo = "CHEQUE APROBADO";
        } else if (res === "OBSERVADO") {
            diagBoxCls = "bg-amber-950/50 border-amber-500/60 shadow-amber-950/40";
            diagBadgeCls = "bg-amber-500/25 text-amber-300 border-amber-500/50";
            diagBadgeTxt = "⚠️ DICTAMEN: REQUIERE AUTORIZACIÓN DE TESORERÍA";
            bannerCls = "bg-amber-950/35 border-amber-500/40";
            iconBoxCls = "bg-amber-500/20 text-amber-400";
            iconName = "alert-triangle";
            vBadgeCls = "bg-amber-500/20 text-amber-300 border-amber-500/40";
            vBadgeTxt = "🟡 GUARDADO EN INVESTIGACIÓN";
            vTitulo = "CHEQUE OBSERVADO";
        } else {
            diagBoxCls = "bg-rose-950/50 border-rose-500/60 shadow-rose-950/40";
            diagBadgeCls = "bg-rose-500/25 text-rose-300 border-rose-500/50";
            diagBadgeTxt = "🚨 DICTAMEN: NO EMITIR RECIBO POR PRESEA (ALTO RIESGO)";
            bannerCls = "bg-rose-950/35 border-rose-500/40";
            iconBoxCls = "bg-rose-500/20 text-rose-400";
            iconName = "ban";
            vBadgeCls = "bg-rose-500/20 text-rose-300 border-rose-500/40";
            vBadgeTxt = "🔴 BLOQUEO PRESEA (EN INVESTIGACIÓN)";
            vTitulo = "CHEQUE RECHAZADO";
        }

        // Subtextos de los 3 indicadores inferiores (exactos a Auditoría Express)
        const estDenItem = item.dictamen?.estado_denuncia || (item.esta_denunciado ? "CONFIRMADA" : "SIN_DENUNCIAS");
        const detDenItem = item.dictamen?.denuncia_detalles_texto || "";
        let denColor, denTxt, denDet;
        if (estDenItem === "CONFIRMADA" || item.esta_denunciado) {
            denColor = "text-rose-400";
            denTxt = "⛔ DENUNCIADO";
            denDet = detDenItem ? `Confirmado en BCRA: ${detDenItem}.` : "Registra denuncia por robo/extravío/orden de no pagar.";
        } else if (estDenItem === "VERIFICAR_SUCURSAL") {
            denColor = "text-emerald-400";
            denTxt = "✓ Sin Denuncia Confirmada";
            denDet = `Sin CMC7/Sucursal; en BCRA existen homónimos en otras cuentas (${detDenItem}).`;
        } else if (estDenItem === "OTRA_CUENTA") {
            denColor = "text-emerald-400";
            denTxt = "✓ Sin Denuncias";
            denDet = `Otras cuentas denunciadas (${detDenItem}); no coincide con este cheque.`;
        } else {
            denColor = "text-emerald-400";
            denTxt = "✓ Sin Denuncias";
            denDet = "Documento verificado contra padrón de cheques denunciados BCRA.";
        }

        const sitColor = maxSit === 1 ? "text-emerald-400" : (maxSit === 2 ? "text-amber-400" : "text-rose-400");
        const sitDet = maxSit === 1
            ? `Normal en ${cantEnt} bancos (${formatearPesosDesdeMiles(deudaMiles)}).`
            : (maxSit === 2
                ? `Seguimiento especial (Atraso máx: ${diasAtraso} días).`
                : `Deudor irregular con alto riesgo o proceso judicial bancario.`);

        let rechColor, rechTxt, rechDet;
        if (impagos > 0) {
            rechColor = "text-rose-400";
            rechTxt = `${impagos} Impagos`;
            rechDet = `Monto impago en BCRA: $${(item.monto_impagos || 0).toLocaleString('es-AR', {minimumFractionDigits: 2})}.`;
        } else if (pagados > 0) {
            rechColor = "text-amber-400";
            rechTxt = `${pagados} Resueltos`;
            rechDet = "Tuvo rechazos anteriores pero figuran abonados.";
        } else {
            rechColor = "text-emerald-400";
            rechTxt = "0 Rechazos";
            rechDet = "Historial impecable sin rechazos en el BCRA.";
        }

        const endosanteBlock = end ? `
            <div class="p-3.5 rounded-xl bg-sky-950/30 border border-sky-500/25 flex flex-wrap items-center justify-between gap-3 text-xs">
                <div>
                    <span class="text-[10px] font-bold uppercase text-sky-400">Cheque de 3ros • Endosante / Cliente Presea:</span>
                    <div class="font-bold text-white mt-0.5">${end.denominacion} <span class="font-mono-numbers text-slate-400 font-normal">(CUIT: ${end.cuit})</span></div>
                    <div class="text-[11px] text-slate-300 mt-0.5">
                        BCRA Endosante:
                        <span class="px-1.5 py-0.5 rounded font-mono-numbers font-bold ${end.max_situacion >= 3 ? 'bg-rose-500/20 text-rose-300' : (end.max_situacion === 2 ? 'bg-amber-500/20 text-amber-300' : 'bg-emerald-500/20 text-emerald-300')}">Sit. ${end.max_situacion}</span>
                        • ${end.total_embargos_juicios} embargos/juicios • ${end.total_rechazados} rechazados (${end.total_impagos} impagos)
                    </div>
                </div>
                <button type="button" onclick="investigarCuitDirectamente('${end.cuit}')" class="px-3 py-1.5 rounded-lg bg-sky-600/25 hover:bg-sky-600/40 border border-sky-500/40 text-sky-300 text-xs font-bold">
                    🔍 Ver BCRA Endosante
                </button>
            </div>
        ` : "";

        const card = document.createElement("div");
        card.className = "rounded-2xl p-5 bg-slate-950/70 border border-white/10 space-y-4 shadow-2xl";
        card.innerHTML = `
            <!-- BARRA DATOS DEL CHEQUE -->
            <div class="flex flex-wrap items-center justify-between gap-2 pb-3 border-b border-white/10 text-xs">
                <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-slate-300">
                    <span class="font-mono-numbers font-bold text-white text-sm">Cheque #${item.numero_cheque}</span>
                    <span>🏦 ${item.nombre_banco}</span>
                    <span class="font-mono-numbers font-bold text-emerald-300 text-sm">$${(item.monto || 0).toLocaleString('es-AR', {minimumFractionDigits: 2})}</span>
                    <span>📅 Pago: <strong>${item.fecha_vto || 'Al día'}</strong></span>
                    <span class="font-mono-numbers text-slate-400">CUIT Librador: ${item.cuit}</span>
                </div>
                <div class="flex items-center gap-2">
                    <button type="button" onclick="investigarCuitDirectamente('${item.cuit}')" class="px-2.5 py-1 rounded-lg bg-sky-600/20 hover:bg-sky-600/35 border border-sky-500/30 text-sky-300 text-[11px] font-bold">
                        🔍 Ver CUIT en BCRA
                    </button>
                    <button type="button" onclick="window.open('/api/certificado/${item.uuid}', '_blank')" class="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 border border-white/10 text-slate-200 text-[11px] font-semibold">
                        🖨️ Certificado
                    </button>
                </div>
            </div>

            <!-- 1. CAJA DE DIAGNÓSTICO DIRECTO -->
            <div class="rounded-2xl p-5 border-2 shadow-xl ${diagBoxCls}">
                <div class="flex flex-wrap items-center justify-between gap-2 mb-2.5">
                    <span class="text-xs font-extrabold uppercase tracking-wider px-3 py-1 rounded-full border ${diagBadgeCls}">
                        ${diagBadgeTxt}
                    </span>
                    <span class="text-xs font-mono-numbers text-slate-400">ID: ${item.uuid}</span>
                </div>
                <div class="text-base md:text-lg font-bold text-white leading-relaxed">
                    ${item.frase_diagnostico || item.recomendacion || ''}
                </div>
            </div>

            <!-- 2. 4 TARJETAS KPI GRANDES -->
            <div class="grid grid-cols-2 md:grid-cols-4 gap-3">
                <div class="glass-panel rounded-xl p-3.5 border text-center ${juicios > 0 ? 'border-rose-500/30 bg-rose-950/30' : 'border-emerald-500/20 bg-emerald-950/10'}">
                    <div class="text-[11px] font-bold text-slate-400 uppercase tracking-wider">⚖️ EMBARGOS / JUICIOS</div>
                    <div class="text-2xl font-black mt-1 font-mono-numbers ${juicios > 0 ? 'text-rose-400' : 'text-emerald-400'}">${juicios}</div>
                    <div class="text-[10px] mt-0.5 ${juicios > 0 ? 'text-rose-300 font-bold' : 'text-emerald-400'}">${juicios > 0 ? `${juicios} juicios / embargos activos` : '0 embargos judiciales'}</div>
                </div>
                <div class="glass-panel rounded-xl p-3.5 border text-center ${rechTot > 0 ? 'border-rose-500/30 bg-rose-950/30' : 'border-emerald-500/20 bg-emerald-950/10'}">
                    <div class="text-[11px] font-bold text-slate-400 uppercase tracking-wider">🚫 RECHAZOS TOTALES</div>
                    <div class="text-2xl font-black mt-1 font-mono-numbers ${rechTot > 0 ? 'text-rose-400' : 'text-emerald-400'}">${rechTot}</div>
                    <div class="text-[10px] mt-0.5 ${rechTot > 0 ? 'text-rose-300 font-bold' : 'text-emerald-400'}">${rechTot > 0 ? `$${(item.monto_rechazos_total || 0).toLocaleString('es-AR')} histórico` : '0 rechazos en historial'}</div>
                </div>
                <div class="glass-panel rounded-xl p-3.5 border text-center ${impagos > 0 ? 'border-rose-500/30 bg-rose-950/30' : 'border-emerald-500/20 bg-emerald-950/10'}">
                    <div class="text-[11px] font-bold text-slate-400 uppercase tracking-wider">💸 IMPAGOS SIN FONDOS</div>
                    <div class="text-2xl font-black mt-1 font-mono-numbers ${impagos > 0 ? 'text-rose-400' : 'text-emerald-400'}">${impagos}</div>
                    <div class="text-[10px] mt-0.5 ${impagos > 0 ? 'text-rose-300 font-bold' : 'text-emerald-400'}">${impagos > 0 ? `$${(item.monto_impagos || 0).toLocaleString('es-AR')} sin pagar` : 'Al día (0 impagos)'}</div>
                </div>
                <div class="glass-panel rounded-xl p-3.5 border text-center ${maxSit >= 3 ? 'border-rose-500/30 bg-rose-950/30' : (maxSit === 2 ? 'border-amber-500/30 bg-amber-950/30' : 'border-emerald-500/20 bg-emerald-950/10')}">
                    <div class="text-[11px] font-bold text-slate-400 uppercase tracking-wider">🏛️ CALIFICACIÓN BCRA</div>
                    <div class="text-2xl font-black mt-1 font-mono-numbers ${sitColor}">Sit. ${maxSit}</div>
                    <div class="text-[10px] mt-0.5 ${maxSit >= 3 ? 'text-rose-300 font-bold' : (maxSit === 2 ? 'text-amber-300 font-bold' : 'text-emerald-400')}">${descSit[maxSit] || 'S/D'}</div>
                </div>
            </div>

            <!-- 3. BANNER PRINCIPAL DE VEREDICTO -->
            <div class="rounded-2xl p-5 border shadow-lg ${bannerCls}">
                <div class="flex flex-wrap items-center justify-between gap-4">
                    <div class="flex items-center gap-4">
                        <div class="w-12 h-12 rounded-xl flex items-center justify-center shadow-lg ${iconBoxCls}">
                            <i data-lucide="${iconName}" class="w-7 h-7"></i>
                        </div>
                        <div>
                            <div class="flex flex-wrap items-center gap-2">
                                <span class="px-2.5 py-0.5 rounded-full text-xs font-bold uppercase tracking-wider border ${vBadgeCls}">${vBadgeTxt}</span>
                                <span class="text-xs font-mono-numbers text-slate-300">Nivel de Riesgo: ${item.nivel_riesgo}</span>
                            </div>
                            <h3 class="text-xl font-black text-white mt-0.5 tracking-tight">${vTitulo}</h3>
                        </div>
                    </div>
                    <div class="text-xs font-mono-numbers text-slate-400">${item.fecha_auditoria || ''}</div>
                </div>
                <p class="mt-3 text-xs md:text-sm font-medium leading-relaxed rounded-xl p-3 bg-black/30 border border-white/10 text-slate-200">
                    ${item.recomendacion || ''}
                </p>
            </div>

            <!-- 4. TRÍO DE INDICADORES CLAVE DEL BCRA -->
            <div class="grid grid-cols-1 md:grid-cols-3 gap-3">
                <div class="glass-panel rounded-xl p-4 border border-white/10">
                    <div class="text-xs font-semibold uppercase tracking-wider text-slate-400 flex items-center justify-between">
                        <span>DENUNCIA BCRA</span>
                        <i data-lucide="shield-alert" class="w-4 h-4 text-slate-400"></i>
                    </div>
                    <div class="text-base font-bold mt-2 ${denColor}">${denTxt}</div>
                    <div class="text-xs text-slate-400 mt-1 leading-tight">${denDet}</div>
                </div>
                <div class="glass-panel rounded-xl p-4 border border-white/10">
                    <div class="text-xs font-semibold uppercase tracking-wider text-slate-400 flex items-center justify-between">
                        <span>CENTRAL DEUDORES</span>
                        <i data-lucide="user-check" class="w-4 h-4 text-slate-400"></i>
                    </div>
                    <div class="text-base font-bold mt-2 ${sitColor}">Situación ${maxSit}</div>
                    <div class="text-xs text-slate-400 mt-1 leading-tight">${sitDet}</div>
                </div>
                <div class="glass-panel rounded-xl p-4 border border-white/10">
                    <div class="text-xs font-semibold uppercase tracking-wider text-slate-400 flex items-center justify-between">
                        <span>CHEQUES RECHAZADOS</span>
                        <i data-lucide="alert-octagon" class="w-4 h-4 text-slate-400"></i>
                    </div>
                    <div class="text-base font-bold mt-2 ${rechColor}">${rechTxt}</div>
                    <div class="text-xs text-slate-400 mt-1 leading-tight">${rechDet}</div>
                </div>
            </div>

            ${endosanteBlock}
        `;
        container.appendChild(card);
    });

    lucide.createIcons();
}

async function auditarChequesDeBanco() {
    if (!CHEQUES_IMPORTADOS_BANCO.length) {
        alert("Primero subí un archivo CSV o Excel del banco.");
        return;
    }

    const btn = document.getElementById("btn-auditar-banco");
    btn.disabled = true;
    btn.innerHTML = `<span class="animate-spin">⏳</span> Auditando ${CHEQUES_IMPORTADOS_BANCO.length} cheques contra el BCRA...`;

    const payload = {
        cheques: CHEQUES_IMPORTADOS_BANCO.map(ch => ({
            cuit: ch.cuit || "",
            codigo_entidad: ch.codigo_entidad || 11,
            nombre_banco: ch.nombre_banco || "",
            numero_cheque: String(ch.numero_cheque || "0"),
            sucursal: ch.sucursal || "",
            numero_cuenta: ch.numero_cuenta || "",
            cmc7: ch.cmc7 || "",
            monto: Number(ch.monto || 0),
            fecha_vto: ch.fecha_vto || "",
            cliente_presea: ch.nombre_endosante || ch.razon_social || "",
            cuit_endosante: ch.cuit_endosante || "",
            nombre_endosante: ch.nombre_endosante || "",
            razon_social_librador: ch.razon_social || "",
            raw_row: ch.raw_row || null
        })),
        usuario_auditor: "Tesorería (Importación Bancaria)",
        lote_meta: LOTE_META_ACTUAL
    };

    try {
        const resp = await fetch("/api/auditar-masivo", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload)
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "Error auditando contra el BCRA");

        let montoApr = 0, cantApr = 0;
        let montoObs = 0, cantObs = 0;
        let montoRec = 0, cantRec = 0;

        const tbody = document.getElementById("tbody-banco");
        tbody.innerHTML = "";

        (data.items || []).forEach(item => {
            const tr = document.createElement("tr");
            tr.className = "hover:bg-white/5 transition";

            if (!item.valido) {
                tr.innerHTML = `<td colspan="5" class="p-3 text-rose-400 font-semibold">⚠️ ${item.error}</td>`;
                tbody.appendChild(tr);
                return;
            }

            let accionHtml = "";
            if (item.resultado === "APROBADO") {
                cantApr++; montoApr += item.monto;
                accionHtml = `
                    <div class="inline-block px-2.5 py-1 rounded-lg text-[11px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/40 mb-1">
                        🟢 ACEPTAR EN BANCO + EMITIR RECIBO PRESEA
                    </div>
                `;
            } else if (item.resultado === "OBSERVADO") {
                cantObs++; montoObs += item.monto;
                accionHtml = `
                    <div class="inline-block px-2.5 py-1 rounded-lg text-[11px] font-bold bg-amber-500/20 text-amber-300 border border-amber-500/40 mb-1">
                        🟡 REVISAR CON TESORERÍA ANTES DE ACEPTAR
                    </div>
                `;
            } else {
                cantRec++; montoRec += item.monto;
                accionHtml = `
                    <div class="inline-block px-2.5 py-1 rounded-lg text-[11px] font-bold bg-rose-500/20 text-rose-300 border border-rose-500/40 mb-1">
                        🔴 REPUDIAR EN BANCO / NO HACER RECIBO PRESEA
                    </div>
                `;
            }

            const juicios = item.total_embargos_juicios || 0;
            const rech = item.total_rechazados || 0;
            const end = item.endosante_bcra;

            let endosanteHtml = "";
            if (end) {
                endosanteHtml = `
                    <div class="mt-2 pt-2 border-t border-white/10">
                        <div class="text-[9px] uppercase font-bold text-sky-400">Endosante / Cliente Presea:</div>
                        <div class="text-[11px] font-semibold text-sky-200">${end.denominacion}</div>
                        <div class="text-[10px] font-mono-numbers text-slate-400">CUIT: ${end.cuit}</div>
                    </div>
                `;
            }

            let endosanteBcraHtml = "";
            if (end) {
                endosanteBcraHtml = `
                    <div class="mt-2 pt-2 border-t border-white/10 text-[10px]">
                        <span class="text-sky-400 font-bold">Endosante:</span>
                        <span class="px-1 py-0.5 rounded font-mono-numbers font-bold ${end.max_situacion > 2 ? 'bg-rose-500/20 text-rose-300' : (end.max_situacion === 2 ? 'bg-amber-500/20 text-amber-300' : 'bg-emerald-500/20 text-emerald-300')}">Sit. ${end.max_situacion}</span>
                        • ${end.total_embargos_juicios} juicios • ${end.total_rechazados} rech. (${end.total_impagos} imp.)
                    </div>
                `;
            }

            tr.innerHTML = `
                <td class="p-3">
                    <div class="font-mono-numbers font-bold text-white">N° ${item.numero_cheque}</div>
                    <div class="text-[10px] text-slate-400">${item.nombre_banco}</div>
                    <button onclick="window.open('/api/certificado/${item.uuid}', '_blank')" class="mt-1 text-[10px] text-sky-400 hover:underline">🖨️ Certificado #${item.uuid}</button>
                </td>
                <td class="p-3">
                    <div class="text-[9px] uppercase font-bold text-slate-500">Librador (Firmante):</div>
                    <div class="font-bold text-slate-200">${item.denominacion || item.cliente_presea}</div>
                    <div class="text-[10px] font-mono-numbers text-slate-400">CUIT: ${item.cuit}</div>
                    ${endosanteHtml}
                </td>
                <td class="p-3">
                    <div class="font-mono-numbers font-bold text-white">$${item.monto.toLocaleString('es-AR', {minimumFractionDigits: 2})}</div>
                    <div class="text-[10px] text-slate-400">Vto: ${item.fecha_vto || 'Al día'}</div>
                </td>
                <td class="p-3 space-y-1">
                    <div>
                        <span class="text-[9px] uppercase text-slate-400 font-bold mr-1">Librador:</span>
                        <span class="px-1.5 py-0.5 rounded font-mono-numbers text-[10px] font-bold ${item.max_situacion > 2 ? 'bg-rose-500/20 text-rose-300' : (item.max_situacion === 2 ? 'bg-amber-500/20 text-amber-300' : 'bg-emerald-500/20 text-emerald-300')}">
                            Sit. ${item.max_situacion}
                        </span>
                        ${item.esta_denunciado ? '<span class="ml-1 text-[10px] font-bold text-rose-400">⛔ DENUNCIADO</span>' : ''}
                    </div>
                    <div class="text-[11px]">
                        ${juicios > 0 ? `<span class="text-rose-400 font-bold">⚖️ ${juicios} embargos/juicios</span>` : '<span class="text-slate-400">0 juicios</span>'}
                        •
                        ${rech > 0 ? `<span class="text-rose-400 font-bold">🚫 ${rech} rechazados (${item.total_impagos || 0} impagos)</span>` : '<span class="text-emerald-400">0 rechazos</span>'}
                    </div>
                    ${endosanteBcraHtml}
                </td>
                <td class="p-3 max-w-sm">
                    ${accionHtml}
                    <div class="text-[11px] text-slate-300 leading-snug">${item.frase_diagnostico || ''}</div>
                </td>
            `;
            tbody.appendChild(tr);
        });

        document.getElementById("banco-resumen-auditoria").classList.remove("hidden");
        document.getElementById("banco-res-apr-monto").textContent = `$${montoApr.toLocaleString('es-AR', {minimumFractionDigits: 2})}`;
        document.getElementById("banco-res-apr-cant").textContent = `${cantApr} cheque(s) aptos`;
        document.getElementById("banco-res-obs-monto").textContent = `$${montoObs.toLocaleString('es-AR', {minimumFractionDigits: 2})}`;
        document.getElementById("banco-res-obs-cant").textContent = `${cantObs} cheque(s) observados`;
        document.getElementById("banco-res-rec-monto").textContent = `$${montoRec.toLocaleString('es-AR', {minimumFractionDigits: 2})}`;
        document.getElementById("banco-res-rec-cant").textContent = `${cantRec} cheque(s) rechazados`;

        // Guardar resultados y renderizar las tarjetas visuales detalladas (estilo Auditoría Express)
        RESULTADOS_BANCO_ACTUALES = data.items || [];
        FILTRO_BANCO_ACTUAL = "TODOS";
        document.getElementById("banco-controles-vista").classList.remove("hidden");
        renderizarTarjetasBanco(RESULTADOS_BANCO_ACTUALES);
        cambiarVistaBanco(VISTA_BANCO_ACTUAL);

        // Habilitar barra de descarga CSV idéntico al banco (solo aprobados)
        if (data.lote_id) {
            const exportBar = document.getElementById("banco-export-bar");
            const btnDesc = document.getElementById("btn-descargar-csv-aprobados");
            const btnInv = document.getElementById("btn-ir-investigacion-lote");
            const lblInv = document.getElementById("lbl-ir-investigacion");

            btnDesc.href = `/api/lotes/${data.lote_id}/exportar-aprobados`;
            exportBar.classList.remove("hidden");

            const noAprobados = cantObs + cantRec;
            if (noAprobados > 0) {
                lblInv.textContent = `🔎 Investigar ${noAprobados} No Aprobado(s) →`;
                btnInv.classList.remove("hidden");
            } else {
                btnInv.classList.add("hidden");
            }
        }

        await cargarLotesBancarios();
        await actualizarMetricas();
    } catch (err) {
        alert(`Error auditando archivo del banco: ${err.message}`);
    } finally {
        btn.disabled = false;
        btn.innerHTML = `<i data-lucide="shield-check" class="w-4 h-4"></i><span>AUDITAR TODOS CON EL BCRA</span>`;
        lucide.createIcons();
    }
}

async function cargarLotesBancarios() {
    const container = document.getElementById("lotes-bancarios-lista");
    if (!container) return;
    try {
        const resp = await fetch("/api/lotes?limite=15");
        const data = await resp.json();
        const lotes = data.lotes || [];
        if (lotes.length === 0) {
            container.innerHTML = `<div class="p-3 rounded-xl bg-white/5 text-slate-500 text-xs">Todavía no se procesaron archivos bancarios. Subí un archivo arriba para generar tu primer CSV solo con aprobados.</div>`;
            return;
        }
        container.innerHTML = "";
        lotes.forEach(l => {
            const row = document.createElement("div");
            row.className = "flex flex-wrap items-center justify-between gap-3 p-3 rounded-xl bg-slate-900/70 border border-white/10";
            row.innerHTML = `
                <div>
                    <div class="font-bold text-slate-200 flex items-center gap-2">
                        <span>🏦 ${l.banco_origen || 'Banco'}</span>
                        <span class="font-mono-numbers text-[11px] text-sky-400">${l.filename}</span>
                    </div>
                    <div class="text-[11px] text-slate-400 mt-0.5">
                        ${l.fecha_creacion} • Total: <strong>${l.total_cheques || 0}</strong> •
                        <span class="text-emerald-400 font-bold">${l.aprobados || 0} aprobados</span> •
                        <span class="text-rose-400 font-bold">${l.en_investigacion || 0} en investigación</span>
                    </div>
                </div>
                <div class="flex items-center gap-2">
                    <a href="/api/lotes/${l.id}/exportar-aprobados" class="px-3.5 py-2 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-bold text-xs flex items-center gap-1.5 shadow">
                        <i data-lucide="download" class="w-3.5 h-3.5"></i>
                        Descargar CSV Aprobados (${l.aprobados || 0})
                    </a>
                </div>
            `;
            container.appendChild(row);
        });
        lucide.createIcons();
    } catch (err) {
        console.warn("Error cargando lotes:", err);
    }
}

// ==============================================================================
//  BANDEJA DE INVESTIGACIÓN (CHEQUES NO APROBADOS)
// ==============================================================================

async function cargarInvestigacion() {
    const container = document.getElementById("lista-investigacion");
    if (!container) return;
    const estado = document.getElementById("filtro-investigacion") ? document.getElementById("filtro-investigacion").value : "EN_INVESTIGACION";

    container.innerHTML = `<div class="p-6 text-center text-slate-400 text-xs">⏳ Cargando cheques en investigación...</div>`;

    try {
        const params = new URLSearchParams();
        params.append("estado", estado);
        agregarParamsFecha(params);
        const resp = await fetch(`/api/investigacion?${params.toString()}`);
        const data = await resp.json();
        const cheques = data.cheques || [];

        if (cheques.length === 0) {
            container.innerHTML = `
                <div class="p-10 text-center rounded-xl bg-white/5 border border-white/5 text-slate-400 text-sm">
                    ✅ No hay cheques en esta categoría.
                </div>
            `;
            return;
        }

        container.innerHTML = "";
        cheques.forEach(ch => {
            const card = document.createElement("div");
            const borderCls = ch.estado_investigacion === "APROBADO_MANUAL"
                ? "border-emerald-500/40 bg-emerald-950/15"
                : (ch.estado_investigacion === "RECHAZADO_DEFINITIVO" ? "border-slate-700 bg-slate-900/60 opacity-80" : "border-rose-500/40 bg-rose-950/15");
            card.className = `rounded-2xl p-5 border ${borderCls} space-y-3`;

            const badgeInv = ch.estado_investigacion === "APROBADO_MANUAL"
                ? `<span class="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/40">✅ APROBADO MANUALMENTE (Incluido en CSV)</span>`
                : (ch.estado_investigacion === "RECHAZADO_DEFINITIVO"
                    ? `<span class="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-slate-700 text-slate-300">🔴 RECHAZADO / DEVUELTO</span>`
                    : `<span class="px-2.5 py-0.5 rounded-full text-[11px] font-bold bg-rose-500/20 text-rose-300 border border-rose-500/40">🔎 PENDIENTE DE INVESTIGACIÓN (${ch.resultado})</span>`);

            const tieneEndosanteDistinto = ch.cuit_endosante && ch.cuit_endosante !== ch.cuit;

            card.innerHTML = `
                <div class="flex flex-wrap items-start justify-between gap-3">
                    <div>
                        <div class="flex flex-wrap items-center gap-2">
                            ${badgeInv}
                            <span class="font-mono-numbers text-xs text-slate-400">#${ch.uuid} • ${ch.fecha_auditoria}</span>
                            ${ch.lote_filename ? `<span class="text-[11px] px-2 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/20">📄 ${ch.lote_filename}</span>` : ''}
                        </div>
                        <h3 class="text-base font-bold text-white mt-1.5">
                            Cheque N° ${ch.numero_cheque} — ${ch.nombre_banco} • <span class="font-mono-numbers text-amber-300">$${(ch.monto || 0).toLocaleString('es-AR', {minimumFractionDigits: 2})}</span>
                        </h3>
                        <div class="text-xs text-slate-300 mt-1 flex flex-wrap gap-x-4 gap-y-1">
                            <span><strong>Librador:</strong> ${ch.denominacion || 'S/D'} (<span class="font-mono-numbers">${ch.cuit}</span>)</span>
                            ${tieneEndosanteDistinto ? `<span><strong>Endosante/Cliente:</strong> ${ch.cliente_presea || '-'} (<span class="font-mono-numbers">${ch.cuit_endosante}</span>)</span>` : (ch.cliente_presea ? `<span><strong>Cliente Presea:</strong> ${ch.cliente_presea}</span>` : '')}
                            <span><strong>Vto:</strong> ${ch.fecha_vto || 'Al día'}</span>
                        </div>
                    </div>
                    <div class="flex flex-wrap items-center gap-1.5">
                        <button onclick="investigarCuitDirectamente('${ch.cuit}')" class="px-3 py-1.5 rounded-lg bg-sky-600/25 hover:bg-sky-600/40 border border-sky-500/40 text-sky-300 text-xs font-bold flex items-center gap-1">
                            🔍 Investigar Librador (BCRA)
                        </button>
                        ${tieneEndosanteDistinto ? `
                            <button onclick="investigarCuitDirectamente('${ch.cuit_endosante}')" class="px-3 py-1.5 rounded-lg bg-purple-600/25 hover:bg-purple-600/40 border border-purple-500/40 text-purple-300 text-xs font-bold flex items-center gap-1">
                                🔍 Investigar Endosante (BCRA)
                            </button>
                        ` : ''}
                    </div>
                </div>

                <div class="p-3 rounded-xl bg-black/30 border border-white/10 text-xs text-slate-200 leading-relaxed">
                    <div class="flex flex-wrap gap-3 mb-1.5 font-mono-numbers text-[11px]">
                        <span class="text-rose-300 font-bold">Sit. ${ch.max_situacion}</span>
                        <span>⚖️ ${ch.total_embargos_juicios || 0} embargos/juicios</span>
                        <span>🚫 ${ch.total_rechazados || 0} cheques rechazados (${ch.total_impagos || 0} impagos)</span>
                        ${ch.esta_denunciado ? '<span class="text-rose-400 font-black">⛔ DENUNCIADO</span>' : ''}
                    </div>
                    <div>${ch.frase_diagnostico || ''}</div>
                </div>

                <div class="grid grid-cols-1 md:grid-cols-12 gap-3 items-end pt-1">
                    <div class="md:col-span-6">
                        <label class="block text-[10px] font-bold uppercase text-slate-400 mb-1">Notas de Investigación / Seguimiento Tesorería</label>
                        <input type="text" id="nota-inv-${ch.id}" value="${(ch.notas_investigacion || '').replace(/"/g, '&quot;')}"
                            placeholder="Ej: Hablé con el cliente, prometió regularizar o gerencia autorizó..."
                            class="w-full bg-slate-950/90 border border-slate-700 focus:border-sky-500 rounded-xl px-3 py-2 text-xs text-white focus:outline-none">
                    </div>
                    <div class="md:col-span-6 flex flex-wrap items-center justify-end gap-2">
                        <button onclick="resolverInvestigacion(${ch.id}, 'EN_INVESTIGACION', ${ch.lote_id || 'null'})" class="px-3 py-2 rounded-xl bg-slate-800 hover:bg-slate-700 text-slate-200 text-xs font-semibold">
                            💾 Guardar Nota
                        </button>
                        ${ch.estado_investigacion !== 'APROBADO_MANUAL' ? `
                            <button onclick="resolverInvestigacion(${ch.id}, 'APROBADO_MANUAL', ${ch.lote_id || 'null'})" class="px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold shadow">
                                ✅ Aprobar y Sumar al CSV
                            </button>
                        ` : (ch.lote_id ? `
                            <a href="/api/lotes/${ch.lote_id}/exportar-aprobados" class="px-3.5 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-bold shadow">
                                📥 Descargar CSV Actualizado
                            </a>
                        ` : '')}
                        ${ch.estado_investigacion !== 'RECHAZADO_DEFINITIVO' ? `
                            <button onclick="resolverInvestigacion(${ch.id}, 'RECHAZADO_DEFINITIVO', ${ch.lote_id || 'null'})" class="px-3 py-2 rounded-xl bg-rose-600/25 hover:bg-rose-600/40 border border-rose-500/40 text-rose-300 text-xs font-bold">
                                🔴 Confirmar Rechazo
                            </button>
                        ` : ''}
                    </div>
                </div>
            `;
            container.appendChild(card);
        });
        lucide.createIcons();
    } catch (err) {
        container.innerHTML = `<div class="p-4 rounded-xl bg-rose-950/40 text-rose-300 text-xs">Error cargando investigación: ${err.message}</div>`;
    }
}

async function resolverInvestigacion(chequeId, decision, loteId) {
    const notaEl = document.getElementById(`nota-inv-${chequeId}`);
    const notas = notaEl ? notaEl.value.trim() : "";

    try {
        const resp = await fetch(`/api/investigacion/${chequeId}/resolver`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ decision, notas, usuario: "Tesorería" })
        });
        if (!resp.ok) throw new Error("No se pudo actualizar el estado del cheque");

        if (decision === "APROBADO_MANUAL" && loteId) {
            if (confirm("✅ Cheque aprobado manualmente y sumado al lote.\n\n¿Querés descargar ahora mismo el CSV actualizado (Formato del Banco) con este cheque incluido?")) {
                window.location.href = `/api/lotes/${loteId}/exportar-aprobados`;
            }
        }
        await cargarInvestigacion();
        await actualizarMetricas();
    } catch (err) {
        alert(`Error: ${err.message}`);
    }
}

// ==============================================================================
//  OPCIÓN 3: ESCANEAR CHEQUE (PDF / FOTO OCR / CMC7)
// ==============================================================================

let ULTIMO_DOC_EXTRAIDO = null;
let ULTIMO_CMC7 = null;

function onDropDocumento(event) {
    event.preventDefault();
    const dz = document.getElementById("dropzone-doc");
    dz.classList.remove("border-purple-400", "bg-purple-950/20");
    if (event.dataTransfer && event.dataTransfer.files && event.dataTransfer.files.length > 0) {
        subirDocumentoCheque(event.dataTransfer.files[0]);
    }
}

function onSelectDocumento(event) {
    if (event.target.files && event.target.files.length > 0) {
        subirDocumentoCheque(event.target.files[0]);
        event.target.value = "";
    }
}

async function subirDocumentoCheque(file) {
    const statusBox = document.getElementById("doc-status-msg");
    const extractedBox = document.getElementById("doc-extracted-box");
    const imgWrap = document.getElementById("doc-preview-img-wrap");
    const imgEl = document.getElementById("doc-preview-img");

    extractedBox.classList.add("hidden");
    statusBox.className = "text-xs p-3 rounded-xl border border-purple-500/30 bg-purple-950/30 text-purple-200";
    statusBox.textContent = `⏳ Leyendo "${file.name}" con motor local (PDF / Apple Vision OCR)...`;
    statusBox.classList.remove("hidden");

    if (file.type && file.type.startsWith("image/")) {
        const reader = new FileReader();
        reader.onload = (e) => {
            imgEl.src = e.target.result;
            imgWrap.classList.remove("hidden");
        };
        reader.readAsDataURL(file);
    } else {
        imgWrap.classList.add("hidden");
    }

    const formData = new FormData();
    formData.append("file", file);

    try {
        const resp = await fetch("/api/extraer-documento", { method: "POST", body: formData });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "No se pudo leer el comprobante");

        ULTIMO_DOC_EXTRAIDO = data;
        statusBox.className = "text-xs p-3 rounded-xl border border-emerald-500/30 bg-emerald-950/30 text-emerald-300";
        statusBox.textContent = `✅ Documento leído correctamente (${data.campos_detectados || 0} campos principales detectados).`;

        document.getElementById("doc-metodo-badge").textContent = data.metodo || "OCR";
        document.getElementById("ext-cuit").textContent = data.cuit || "No detectado (completar a mano)";
        document.getElementById("ext-banco").textContent = data.nombre_banco ? `${data.nombre_banco} (${data.codigo_entidad})` : "No detectado";
        document.getElementById("ext-nro").textContent = data.numero_cheque || "No detectado";
        document.getElementById("ext-monto").textContent = `${data.monto ? '$' + data.monto.toLocaleString('es-AR', {minimumFractionDigits: 2}) : '-'} ${data.fecha_vto ? '• ' + data.fecha_vto : ''}`;
        document.getElementById("ext-texto-raw").textContent = data.texto_reconocido || "";
        extractedBox.classList.remove("hidden");
        lucide.createIcons();
    } catch (err) {
        statusBox.className = "text-xs p-3 rounded-xl border border-rose-500/30 bg-rose-950/30 text-rose-300";
        statusBox.textContent = `❌ ${err.message}`;
    }
}

function pasarDatosExtraidosYAuditar(auditarAhora) {
    if (!ULTIMO_DOC_EXTRAIDO) return;
    const d = ULTIMO_DOC_EXTRAIDO;

    if (d.cuit) {
        document.getElementById("input-cuit").value = d.cuit;
        onCuitInput(d.cuit);
    }
    if (d.codigo_entidad) {
        document.getElementById("select-banco").value = String(d.codigo_entidad);
    }
    if (d.numero_cheque) {
        document.getElementById("input-numero-cheque").value = d.numero_cheque;
    }
    if (d.cmc7 && document.getElementById("input-sucursal")) {
        document.getElementById("input-sucursal").value = d.cmc7.sucursal || "";
    }
    if (d.cmc7 && document.getElementById("input-cuenta")) {
        document.getElementById("input-cuenta").value = d.cmc7.cuenta || d.cmc7.cmc7 || "";
    }
    if (d.monto) {
        document.getElementById("input-monto").value = d.monto;
    }
    if (d.fecha_vto) {
        document.getElementById("input-fecha-vto").value = d.fecha_vto;
    }
    if (d.razon_social) {
        document.getElementById("input-cliente-presea").value = d.razon_social;
    }

    cambiarTab("express");

    if (auditarAhora && d.cuit && d.codigo_entidad && d.numero_cheque) {
        document.getElementById("form-auditoria").requestSubmit();
    }
}

async function decodificarCMC7() {
    const val = document.getElementById("input-cmc7").value.trim();
    if (!val) {
        alert("Ingresá o escaneá el código CMC7 de 29 dígitos.");
        return;
    }

    try {
        const resp = await fetch("/api/parsear-cmc7", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ cmc7: val })
        });
        const data = await resp.json();
        if (!resp.ok) throw new Error(data.detail || "CMC7 inválido");

        ULTIMO_CMC7 = data;
        document.getElementById("cmc7-banco").textContent = `${data.nombre_banco} (Cód. BCRA ${data.codigo_entidad})`;
        document.getElementById("cmc7-nro").textContent = data.numero_cheque;
        document.getElementById("cmc7-cuenta").textContent = `Suc. ${data.sucursal} • Cta. ${data.cuenta}`;
        document.getElementById("cmc7-resultado-box").classList.remove("hidden");
    } catch (err) {
        alert(err.message);
    }
}

function usarCMC7EnExpress() {
    if (!ULTIMO_CMC7) return;
    document.getElementById("select-banco").value = String(ULTIMO_CMC7.codigo_entidad);
    document.getElementById("input-numero-cheque").value = ULTIMO_CMC7.numero_cheque;
    if (document.getElementById("input-sucursal")) {
        document.getElementById("input-sucursal").value = ULTIMO_CMC7.sucursal || "";
    }
    if (document.getElementById("input-cuenta")) {
        document.getElementById("input-cuenta").value = ULTIMO_CMC7.cuenta || "";
    }
    cambiarTab("express");
    document.getElementById("input-cuit").focus();
}

// ==============================================================================
//  OPCIÓN 2 (STANDBY): ESTADO DE CONECTORES API BANCOS
// ==============================================================================

async function cargarEstadoApiBancos() {
    const grid = document.getElementById("api-bancos-grid");
    if (!grid) return;

    try {
        const resp = await fetch("/api/bancos-api-status");
        const data = await resp.json();
        grid.innerHTML = "";
        (data.bancos || []).forEach(b => {
            const card = document.createElement("div");
            card.className = "glass-card rounded-xl p-5 border border-white/10 space-y-2";
            card.innerHTML = `
                <div class="flex items-start justify-between gap-2">
                    <div>
                        <div class="text-sm font-bold text-white">${b.nombre}</div>
                        <div class="text-[11px] font-mono-numbers text-slate-400">${b.codigo_bcra ? 'Cód. BCRA ' + b.codigo_bcra : 'Multi-Entidad'}</div>
                    </div>
                    <span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-500/15 text-amber-300 border border-amber-500/30 whitespace-nowrap">
                        ⏸️ STANDBY
                    </span>
                </div>
                <p class="text-xs text-slate-400 leading-relaxed">${b.requisito}</p>
                <div class="pt-1 text-[11px] text-emerald-400/90 font-medium">
                    ✓ Soporta lectura automática de ECHEQs Recibidos (listo para enchufar credenciales)
                </div>
            `;
            grid.appendChild(card);
        });
    } catch (err) {
        grid.innerHTML = `<div class="text-xs text-rose-400">Error cargando estado de APIs bancarias.</div>`;
    }
}
