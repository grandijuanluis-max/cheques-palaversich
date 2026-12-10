# Control de Cheques BCRA — Pre-Recibo Presea ERP

**Sistema de Auditoría Antifraude y Solvencia en Tiempo Real con el Banco Central de la República Argentina (BCRA).**

Diseñado para implementarse en el circuito de Tesorería y Cobranzas de empresas que utilizan **Presea ERP (Neuralsoft)**, permitiendo validar la viabilidad y riesgo de cheques físicos y ECHEQs **antes** de que los operadores emitan el Recibo de Cobranza en el ERP.

---

## 🌟 El Problema Operativo que Resuelve

1. **Riesgo de Incobrabilidad & Rechazo**: Cuando un cliente o cobrador entrega cheques para cancelar facturas, imputar el recibo en Presea ERP sin validar el valor expone a la empresa a recibir cheques denunciados (robados o extraviados) o emitidos por libradores en cesación de pagos (Situaciones 3, 4 y 5 del BCRA).
2. **Costo Administrativo de Anulaciones**: Anular un recibo oficial en Presea ERP implica desimputar facturas, revertir retenciones, comisiones y asientos contables.
3. **Gastos Bancarios de Clearing**: El rechazo de cheques en el clearing bancario genera comisiones punitorias y demoras financieras innecesarias.

---

## 🚀 Funcionalidades Principales

- **Auditoría Express en 1 Clic**:
  - Validación del CUIT del librador (algoritmo oficial Módulo 11 de AFIP).
  - Selector de entidades bancarias sincronizado con el catálogo oficial del BCRA.
  - Consulta en tiempo real a:
    1. **BCRA Cheques Denunciados** (`/cheques/v1.0/denunciados/{entidad}/{nroCheque}`).
    2. **BCRA Central de Deudores** (`/centraldedeudores/v1.0/Deudas/{cuit}`).
    3. **BCRA Cheques Rechazados** (`/centraldedeudores/v1.0/Deudas/ChequesRechazados/{cuit}`).
- **Semáforo y Motor de Reglas Presea**:
  - 🟢 **APROBADO**: Librador en Situación 1, 0 cheques rechazados impagos, cheque sin denuncias. Habilitado para generar Recibo en Presea.
  - 🟡 **OBSERVADO**: Situación 2 (seguimiento especial), o antecedentes de rechazos ya cancelados. Requiere visto bueno de Tesorería.
  - 🔴 **RECHAZADO / BLOQUEO TOTAL**: Cheque denunciado por robo/extravío, Situaciones 3/4/5/6, o cheques rechazados sin fondos impagos. Prohibido emitir recibo.
- **Auditoría Masiva (Lotes / Cartera de Cheques)**:
  - Procesamiento concurrente asíncrono de hasta 50 cheques simultáneamente.
  - Matriz financiera con cálculo de Total Cartera, Total Aprobado $ y Total en Riesgo $.
- **Bandeja de Control Pre-Recibo**:
  - Registro de auditorías con identificador único (UUID).
  - Workflow de imputación: permite cargar el N° de recibo oficial de Presea ERP (ej: `REC-A-0001-00045129`) para cerrar la trazabilidad.
- **Certificado Digital de Validación**:
  - Comprobante imprimible en PDF con dictamen y sellos de seguridad para adjuntar físicamente o digitalmente al legajo de cobranza.
- **Exportación a Excel / CSV**:
  - Descarga del historial en formato CSV con codificación UTF-8 BOM para apertura nativa en Microsoft Excel en Mac y Windows.

---

## 💻 Puesta en Marcha Rápida (1 Clic)

1. En la carpeta raíz `/Users/melanigrandi/ANTY`, hacer doble clic en:
   ```bash
   Iniciar_Control_Cheques.command
   ```
2. El lanzador liberará el puerto 8080, levantará el backend Python (FastAPI/Uvicorn) y abrirá automáticamente el navegador en:
   ```
   http://localhost:8080
   ```
3. Accesible también desde cualquier PC, tablet o celular conectado a la red local (Wi-Fi).
