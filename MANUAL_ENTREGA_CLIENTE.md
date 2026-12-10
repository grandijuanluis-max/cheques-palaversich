# Manual de Entrega y Uso — Control de Cheques BCRA (Pre-Recibo Presea)

**Cliente:** Palaversich y Cía. S.A.C. (CUIT `30-52352296-1`)  
**Domicilio social:** Álvarez Condarco 612, Pergamino, Provincia de Buenos Aires  
**Sistema:** Control de Cheques BCRA — Auditoría Pre-Recibo Presea ERP  
**Disponibilidad:** Acceso web 24/7 desde cualquier PC, notebook o celular (HTTPS seguro)

---

## 1. Datos de Acceso

- **URL del sistema:** `https://<COMPLETAR-URL-RENDER>.onrender.com`
- **Usuarios iniciales (se recomienda cambiar las contraseñas en el primer ingreso):**

| Usuario | Rol | Contraseña inicial | Acceso |
| :--- | :--- | :--- | :--- |
| `admin` | Administrador | `Palaversich2026` *(o la definida en deploy)* | Todas las pestañas + Gestión de usuarios y permisos |
| `tesoreria` | Operador | `Cheques2026` *(o la definida en deploy)* | Operación diaria de control y bandeja Presea |

> **Seguridad:** Cada usuario puede cambiar su contraseña desde el menú superior y el Administrador puede dar de alta/baja usuarios y definir exactamente qué pestañas ve cada persona.

---

## 2. Circuito Operativo Diario

### A. Control de Cheques (`🛡️ Control de Cheques`)
Permite validar cheques físicos y ECHEQs en tiempo real contra el **Banco Central de la República Argentina (BCRA)** antes de emitir el Recibo de Cobranza en Presea ERP:
1. **Carga Masiva desde Home Banking (Excel / CSV):** subir archivos exportados de Santander, Galicia, Banco Nación o Interbanking para auditar toda la cartera en segundos.
2. **Carga Individual / Express:** ingresar CUIT, banco, número de cheque, monto y vencimiento.
3. **Escáner / PDF / CMC7:** pegar línea CMC7 de 29 dígitos o subir el comprobante PDF del ECHEQ para autocompletar los datos.

**Semáforo automático BCRA:**
- **🟢 APROBADO:** Sin denuncias, Situación 1, sin cheques rechazados impagos. Listo para emitir Recibo en Presea.
- **🟡 OBSERVADO:** Situación 2 o antecedentes de rechazos ya cancelados. Requiere revisión de Tesorería.
- **🔴 RECHAZADO:** Cheque denunciado por robo/extravío, Situación 3 a 6, o cheques rechazados impagos. **No emitir recibo.**

### B. En Investigación (`🔎 En Investigación`)
- Agrupa automáticamente todos los cheques **Observados** y **Rechazados**.
- Permite dejar notas internas y resolver manualmente (**Aprobar Manualmente** para incluirlo en el CSV de aprobados, o **Rechazar Definitivo** para devolución al cliente).

### C. Consultar CUIT (`🔍 Consultar CUIT`)
- Consulta directa en tiempo real a la **Central de Deudores del BCRA** y **Cheques Rechazados** de cualquier CUIT/CUIL antes de aceptar operaciones o líneas de crédito.

### D. Bandeja Presea (`📥 Bandeja Presea`)
- Historial trazable con código único (**UUID**) por cada cheque auditado.
- Carga del **N° de Recibo Presea** (ej. `REC-A-0001-00045129`) para cerrar la trazabilidad.
- Emisión de **Certificado Digital imprimible / PDF** y **exportación a Excel / CSV**.

---

## 3. Respaldo y Mantenimiento

- **Base de datos en la nube (Supabase PostgreSQL):** toda la información (cheques auditados, lotes bancarios, resoluciones, usuarios y padrón de clientes) queda resguardada con persistencia continua.
- **Monitoreo de estado:** `https://<COMPLETAR-URL-RENDER>.onrender.com/api/health`
- **Sesiones:** protegidas con contraseñas cifradas (PBKDF2-SHA256) y cookies seguras HTTPS con vencimiento automático de 12 horas.
