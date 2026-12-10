-- ==============================================================================
--  ESQUEMA SUPABASE (PostgreSQL) — CONTROL DE CHEQUES BCRA (PRE-RECIBO PRESEA)
--  Palaversich y Cía. S.A.C. (Barenbrug Argentina)
--  Pegar y ejecutar en: Supabase -> SQL Editor -> New Query -> Run
-- ==============================================================================

CREATE TABLE IF NOT EXISTS public.lotes_bancarios (
    id SERIAL PRIMARY KEY,
    lote_uuid TEXT UNIQUE NOT NULL,
    fecha_creacion TEXT NOT NULL,
    filename TEXT NOT NULL,
    banco_origen TEXT DEFAULT '',
    delimiter TEXT DEFAULT ';',
    header_rows_json TEXT DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS public.cheques_auditados (
    id SERIAL PRIMARY KEY,
    uuid TEXT UNIQUE NOT NULL,
    fecha_auditoria TEXT NOT NULL,
    cuit TEXT NOT NULL,
    denominacion TEXT DEFAULT '',
    codigo_entidad INTEGER DEFAULT 0,
    nombre_banco TEXT DEFAULT '',
    numero_cheque TEXT NOT NULL,
    monto DOUBLE PRECISION DEFAULT 0.0,
    fecha_vto TEXT DEFAULT '',
    cliente_presea TEXT DEFAULT '',
    resultado TEXT NOT NULL,
    nivel_riesgo TEXT NOT NULL,
    esta_denunciado INTEGER DEFAULT 0,
    max_situacion INTEGER DEFAULT 1,
    total_impagos INTEGER DEFAULT 0,
    monto_impagos DOUBLE PRECISION DEFAULT 0.0,
    total_embargos_juicios INTEGER DEFAULT 0,
    total_rechazados INTEGER DEFAULT 0,
    frase_diagnostico TEXT DEFAULT '',
    lote_id INTEGER DEFAULT NULL REFERENCES public.lotes_bancarios(id) ON DELETE SET NULL,
    raw_row_json TEXT DEFAULT NULL,
    cuit_endosante TEXT DEFAULT '',
    estado_investigacion TEXT DEFAULT 'NONE',
    notas_investigacion TEXT DEFAULT '',
    fecha_resolucion TEXT DEFAULT '',
    detalle_json TEXT DEFAULT '{}',
    estado_presea TEXT DEFAULT 'PENDIENTE',
    nro_recibo_presea TEXT DEFAULT '',
    fecha_recibo_presea TEXT DEFAULT '',
    usuario_auditor TEXT DEFAULT 'Operador Tesorería',
    observaciones TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS public.clientes_presea (
    id SERIAL PRIMARY KEY,
    codigo TEXT DEFAULT '',
    nombre TEXT NOT NULL,
    cuit TEXT DEFAULT '',
    telefono TEXT DEFAULT '',
    email TEXT DEFAULT '',
    condicion TEXT DEFAULT '',
    localidad TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS public.usuarios (
    id SERIAL PRIMARY KEY,
    username TEXT UNIQUE NOT NULL,
    nombre_completo TEXT NOT NULL,
    rol TEXT NOT NULL DEFAULT 'OPERADOR',
    password_hash TEXT NOT NULL,
    permisos_json TEXT DEFAULT '["banco","investigacion","cuit","bandeja","api-bancos"]',
    activo INTEGER NOT NULL DEFAULT 1,
    creado_el TEXT NOT NULL,
    ultimo_acceso TEXT DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS public.sesiones (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES public.usuarios(id) ON DELETE CASCADE,
    creado_el DOUBLE PRECISION NOT NULL,
    expira_el DOUBLE PRECISION NOT NULL
);

-- ÍNDICES DE RENDIMIENTO
CREATE INDEX IF NOT EXISTS idx_cheques_uuid ON public.cheques_auditados(uuid);
CREATE INDEX IF NOT EXISTS idx_cheques_cuit ON public.cheques_auditados(cuit);
CREATE INDEX IF NOT EXISTS idx_cheques_resultado ON public.cheques_auditados(resultado);
CREATE INDEX IF NOT EXISTS idx_cheques_estado_presea ON public.cheques_auditados(estado_presea);
CREATE INDEX IF NOT EXISTS idx_cheques_estado_inv ON public.cheques_auditados(estado_investigacion);
CREATE INDEX IF NOT EXISTS idx_cheques_lote ON public.cheques_auditados(lote_id);
CREATE INDEX IF NOT EXISTS idx_clientes_nombre ON public.clientes_presea(nombre);
CREATE INDEX IF NOT EXISTS idx_clientes_cuit ON public.clientes_presea(cuit);
CREATE INDEX IF NOT EXISTS idx_sesiones_expira ON public.sesiones(expira_el);
