# Frontend: propuesta inicial

Fecha: 2026-12-27. Es una **propuesta para discutir**, todavía sin código. Stack ya
definido en el proyecto: React + TypeScript + Plotly.

## Por qué ahora

Ya hay una fuente real capturando (A3 Índices MtR) y una herramienta usable sin
datos externos (calculadora de pase, `POST /tools/carry`). Es el punto donde una
interfaz aporta algo concreto y no una cáscara vacía.

## Qué existe en el backend hoy

- `GET /health` y `GET /health/db`.
- `POST /tools/carry` (pase contra costo de guardado y warrant opcional). Los
  decimales salen como **texto** para no perder precisión.
- Documentación automática de la API (`/docs` y `/openapi.json`).
- **No existe ningún endpoint de lectura de datos.** Lo capturado está en
  `raw_record` (original sin modificar) y no hay tablas normalizadas, así que un
  gráfico de I.SOJA hoy no tiene de dónde leer.

## Reglas del proyecto que la interfaz tiene que cumplir

1. **Todo número muestra su ficha:** unidad, tipo de precio (settlement, último, bid,
   ask o sin especificar), tipo de dato (real, histórico, de prueba, simulado) y
   fuente con fecha y hora. Un componente único (`FichaDato`) para toda la app.
2. **Nunca presentar datos simulados o de prueba como reales:** distinción visual
   obligatoria, no un detalle de estilo.
3. **Lo faltante se ve como faltante:** en los gráficos, huecos (sin unir puntos ni
   interpolar). Un año sin dato aparece vacío con su motivo.
4. **Sin conversiones implícitas:** la unidad viene de la API. Cuando no está
   confirmada (hoy, la de I.SOJA) se muestra "unidad sin confirmar".
5. **Los decimales no se convierten a `float` para calcular.** El frontend solo
   formatea el texto que entrega la API; los cálculos viven en el backend.
6. **Horas:** el backend guarda UTC; la interfaz muestra hora local con la UTC a la
   vista.

## Decisiones técnicas propuestas (a confirmar)

- **Vite + React + TypeScript**, en `frontend/`, separado del backend.
- **Plotly** (`react-plotly.js`) para gráficos, como ya estaba en el stack.
- **TanStack Query** para pedir datos y manejar carga y errores.
- **Tipos generados desde el OpenAPI del backend**, para que un cambio en la API se
  note al compilar y no en producción.
- En desarrollo, un **proxy de Vite** hacia FastAPI (`localhost:8000`): evita
  configurar CORS por ahora.
- **Pruebas** con Vitest y Testing Library, sobre todo para `FichaDato` y las
  reglas de arriba.
- Requiere **Node.js** en tu PC (no verificado que esté instalado: `node -v`).

## Primera porción recomendada

Una aplicación completa de punta a punta, pero chica:

1. **Estructura de la terminal:** barra lateral, tema, `FichaDato`, manejo de errores.
2. **Calculadora de pase:** usa el endpoint que ya existe. Es la única herramienta
   que hoy funciona con datos reales cargados por vos.
3. **Estado de fuentes y capturas:** qué se capturó, cuándo, cuántos registros y qué
   falló. Hace visible la acumulación de historia. **Requiere un endpoint nuevo de
   solo lectura** sobre lotes e importaciones.

Después, en orden:

4. **Primer gráfico de I.SOJA.** Antes hace falta una **tabla normalizada** de
   observaciones del índice (valor como `Numeric`, `maturity`, hora UTC y
   referencia al registro original), con unidad marcada como no confirmada. Tiene
   sentido hacerlo cuando haya varios días de capturas.
5. Comparador estacional (necesita historia suficiente; ver `herramientas-planificadas.md`).

## Preguntas abiertas para el usuario

- ¿Qué primera porción preferís (la de arriba u otra)?
- ¿Estilo visual: oscuro y denso tipo terminal, claro y limpio, o ambos con selector?
- ¿Tenés Node.js instalado? (`node -v` en PowerShell).
- ¿La usás solo vos en tu PC, o más adelante la vas a compartir? Cambia la
  autenticación y el despliegue, no la primera porción.
