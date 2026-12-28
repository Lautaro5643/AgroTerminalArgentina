# Registro de decisiones técnicas

Cada decisión indica qué se eligió, por qué y qué consecuencias tiene.
Fecha de inicio del registro: 2026-11-22 (Sprint 01).

## D-001. Backend: una sola aplicación FastAPI modular

- **Decisión:** una única aplicación FastAPI, organizada por módulos de
  dominio. Sin microservicios.
- **Motivo:** menor complejidad operativa mientras el producto se define.
  Se puede separar más adelante si hay una razón concreta.
- **Consecuencia:** las carpetas de módulos (`market_watch`, etc.) se crean
  cuando exista funcionalidad que las necesite, no antes.

## D-002. Base de datos: PostgreSQL 17 en Docker, puerto local 5433

- **Decisión:** PostgreSQL 17 (`postgres:17-alpine`) con volumen persistente,
  expuesto solo en `127.0.0.1:5433`.
- **Motivo:** puerto 5433 para evitar conflicto con una posible instalación
  local en 5432. Escuchar solo en localhost evita exponer la base a la red.
- **Consecuencia:** `docker compose down -v` borra los datos; no usarlo de
  forma rutinaria.

## D-003. Python 3.12 y dependencias fijadas

- **Decisión:** Python 3.12 dentro de `.venv`. Versiones exactas en
  `requirements.txt` (verificadas con `pip check`).
- **Motivo:** reproducibilidad. Solo se instala lo necesario para la
  infraestructura; pandas, numpy y librerías cuantitativas se agregan cuando
  una funcionalidad las requiera.
- **Pendiente:** el TestClient de Starlette muestra una advertencia de
  deprecación sobre `httpx` (sugiere `httpx2`). No afecta el funcionamiento;
  revisar al actualizar dependencias.

## D-004. Configuración por variables de entorno (`.env`)

- **Decisión:** la configuración se lee con `pydantic-settings` desde `.env`.
  `.env` está ignorado por Git; `.env.example` es la plantilla versionada.
- **Motivo:** no guardar credenciales en el código ni en el repositorio.
- **Consecuencia:** la URL de la base se arma con `URL.create`, de modo que
  caracteres especiales en la contraseña no rompen la conexión.

## D-005. Conexión a la base creada de forma perezosa

- **Decisión:** el engine y las sesiones de SQLAlchemy se crean la primera vez
  que se usan, no al importar el módulo.
- **Motivo:** los tests y herramientas que no usan la base no requieren `.env`.

## D-006. Migraciones con Alembic, sin URL en `alembic.ini`

- **Decisión:** Alembic administra el esquema. `env.py` obtiene la URL desde
  la configuración de la aplicación; `alembic.ini` no contiene credenciales.
- **Consecuencia:** los modelos nuevos deben importarse en `env.py` para que
  la autogeneración de migraciones los detecte.

## D-007. Dos endpoints de salud separados

- **Decisión:** `/health` confirma que la aplicación responde (sin tocar la
  base). `/health/db` confirma la conexión a PostgreSQL y responde 503 si
  falla, sin exponer el detalle del error.

## D-008. Flujo de ramas

- **Decisión:** el trabajo se integra en `dev`; `main` se mantiene estable.
- **Consecuencia:** los cambios pasan de `dev` a `main` cuando están
  verificados en el entorno local.

## D-009. Esquema de ingesta independiente de la fuente

- **Decisión:** tablas `data_source`, `import_batch`, `raw_record` e
  `import_error`. El registro original se guarda como JSONB sin modificar,
  con su hash SHA-256; la unicidad `(source_id, payload_hash)` evita
  duplicados. Los lotes registran parámetros, versión de normalización y
  contadores.
- **Motivo:** trazabilidad y preservación de originales (reglas de datos).
- **Pendiente deliberado:** las tablas de precios normalizados (pizarra,
  tipo de cambio, futuros) no se crean hasta ver una respuesta real de cada
  fuente. Supuestos a verificar entonces: unidad y moneda de cada precio,
  significado del indicador "estimado" de la BCR.
- **Verificación:** la migración se aplicó, revirtió y reaplicó sobre un
  PostgreSQL real de prueba; se comprobó que la base rechaza duplicados,
  estados inválidos y claves foráneas inexistentes.

## D-010. Importador genérico y tests con rollback

- **Decisión:** `app/ingestion/importer.py` expone `run_import(session,
  source_code, records)`. Guarda cada registro original en `raw_record`
  (JSONB sin modificar), deduplica por `(fuente, hash)` con
  `INSERT ... ON CONFLICT DO NOTHING`, registra registros inválidos en
  `import_error` y cierra el lote con estado `succeeded`, `partial` o
  `failed`.
- **Límite de responsabilidad:** no conoce ninguna fuente. Cada proveedor
  necesita un adaptador propio (conexión, paginación, partir la respuesta en
  registros) y un paso posterior de normalización a tablas de precios.
- **Errores de la fuente:** si la fuente falla a mitad de camino se conserva
  lo cargado, el lote queda `partial`/`failed` y la excepción se vuelve a
  lanzar. En el registro de errores se guarda solo el tipo de excepción, no
  su mensaje (podría contener URLs o credenciales).
- **Errores de base de datos:** se propagan; el lote queda en `running`
  (importación interrumpida).
- **Tests:** los que usan PostgreSQL corren dentro de una transacción que se
  deshace, por lo que no dejan datos; se saltean solos si la base no está
  disponible o faltan migraciones. Usan datos de prueba inventados.

## D-011. Cliente de la API GIX (BCR) con supuestos aislados

- **Decisión:** `app/ingestion/bcr_gix.py` usa `httpx`. Hace login, reutiliza
  el token, renueva una vez ante HTTP 401, parte los rangos en ventanas de 7
  días corridos, recorre todas las páginas y entrega los items de `data` sin
  modificar a `run_import`.
- **Verificado contra el Swagger de la BCR:** login por `POST /v1.0/Login`
  con `api_key` y `secret` en headers (un primer supuesto de cuerpo JSON
  resultó incorrecto y se corrigió) y `GET /v1.0/PreciosCamara`.
- **También verificado en el Swagger:** header `Authorization`,
  `GET /v1.0/Cotizacion` y URL base de pruebas
  `https://apiuat.bcr.com.ar/gix` (el prefijo `/gix` tiene test propio).
- **Todavía sin confirmar:** formato de fecha (se envía `YYYY-MM-DD`), URL
  base productiva y si los datos de UAT son reales. Cada lote guarda la
  `base_url` en `import_batch.parameters` para distinguir pruebas de
  producción y no mezclarlas.
- **Credenciales:** `BCR_GIX_BASE_URL`, `BCR_GIX_API_KEY` y `BCR_GIX_SECRET`
  en `.env` (opcionales). Se leen como `SecretStr`; el cliente no las muestra
  en `repr` ni en mensajes de error, y los errores informan solo el código
  HTTP, nunca el cuerpo.
- **Tests:** con respuestas simuladas (`httpx.MockTransport`) y valores
  inventados. Prueban el comportamiento del cliente, **no** que la API real
  responda así.
- **Tests de base de datos rápidos:** la conexión se prueba una sola vez con
  un tiempo máximo de 3 segundos; si falla, todos los tests de base se
  saltean. (Antes cada test reintentaba y la suite llegó a tardar 21 min con
  la base caída.)

## D-012. Maestro de instrumentos, unidades y vencimientos estimados

- **Decisión:** `app/instruments/` con tres módulos. `units.py` hace todas las
  conversiones con `Decimal` (rechaza `float`, `bool` y texto) y precios con
  unidad explícita (`Price`), de modo que convertir un precio en la unidad
  equivocada falla con `UnitMismatchError`. `contracts.py` describe cada
  contrato (CBOT ZS y tres de A3) citando su fuente y declarando lo no
  confirmado (`None` o `caveats`). `expiry.py` aplica las reglas de vencimiento.
- **Motivo:** el error más caro y menos visible es mezclar toneladas con
  bushels o dólares con centavos; un contrato CBOT (≈136 t) tampoco es
  comparable uno a uno con uno de A3 (100, 10 o 5 t).
- **Vencimientos:** son **estimaciones**, no fechas oficiales. No se incluyen
  feriados porque no se verificó ningún calendario oficial; el llamador los
  pasa. La regla de Soja Chicago se cita pero no se calcula.
- **Pendiente:** pesos por bushel confirmados en una sola fuente secundaria
  (falta el manual USDA AH-697); vigencia y meses listados de A3.
  Detalle y fuentes en `docs/especificaciones-contratos.md`.
- **Alcance:** solo soja. Sin rondeo implícito: quien llama decide los
  decimales.

## D-013. Comparador estacional, relaciones y calculadora de pase

- **Decisión:** tres piezas independientes de las fuentes.
  `app/analytics/` (series, comparador estacional, relaciones) y
  `app/calculators/carry.py` (pase contra costo de guardado), esta última
  expuesta en `POST /tools/carry`.
- **"Misma fecha":** la misma fecha de calendario en cada año anterior
  (definido por el usuario el 2026-11-27). El 29/2 no se reemplaza por el 28/2:
  los años sin esa fecha quedan como faltantes.
- **Campaña:** no se definió una fecha de inicio por cultivo. La descripción del
  usuario (soja de primera en nov/dic, trigo de segunda, soja de tercera) es
  una rotación, no un año comercial. Por eso el comparador trabaja por fecha de
  calendario y todavía no hay comparación "campaña por campaña".
- **Sin interpolación:** un año sin dato figura como faltante con su motivo. Con
  `tolerance_days` se acepta la observación anterior más cercana y se informa
  qué fecha real se usó. Nunca se mira hacia adelante.
- **Series con trazabilidad:** cada `Series` declara unidad, tipo de precio
  (settlement/último/bid/ask/sin especificar), tipo de dato (real, histórico,
  prueba o simulado) y fuente. Las relaciones rechazan mezclar tipos de dato o
  de precio, y la diferencia exige la misma unidad. Nada se convierte solo.
- **Calculadora de pase:** `pase = lejano - cercano`, interés simple con base de
  días configurable (365 por defecto). Todos los costos los carga el usuario; no
  hay valores por defecto. No recomienda operar.
- **Validación numérica:** `float`, `bool`, texto, `NaN` e infinitos se rechazan
  (`as_decimal`).
- **Verificación:** los tests usan datos de prueba inventados y marcados como
  tales; un caso de pase se contrastó a mano (91 días, pase 3,33 %, anualizado
  13,37 %). Eso prueba la aritmética, **no** que los resultados sirvan para
  decidir: no hay todavía datos reales cargados.
- **Warrant (2026-11-27):** `calculate_carry` acepta `WarrantTerms`: % financiado,
  tasa anual simple sobre lo financiado y gastos de una sola vez (% del precio
  cercano). Todo lo carga el usuario, sin valores por defecto, y la tasa debe
  estar en la misma moneda que el precio (no hay conversión de moneda). El interés
  suma a los costos anuales; los gastos únicos restan del neto pero no son
  anuales. Es un modelo simple: **no verifiqué que represente cómo cobra un
  warrant real** (el material oficial leído no informa porcentajes, tasas ni
  plazos), así que sirve para ordenar la cuenta, no para reemplazar las
  condiciones de la entidad financiera.
- **Pendiente:** definición de campaña y conectar series reales.

## D-014. Cliente de la API Índices MtR (A3) con supuestos aislados

- **Contexto:** A3 aprobó el acceso el 2026-12-09. La documentación oficial solo
  describe el valor **actual** de cada índice (`GET /v2/symbol/{symbol}`) y un
  WebSocket; **no figura ningún endpoint histórico**.
- **Decisión:** `app/ingestion/mtr_indices.py` (`MtrClient`, `import_symbols`).
  Hace login (`POST /v2/token/`, JSON), consulta el valor actual y guarda la
  respuesta original sin modificar en `raw_record`, con la hora de captura en los
  parámetros del lote. Si el valor no cambió desde la captura anterior, el
  importador lo descarta como duplicado.
- **Consecuencia:** esta fuente sirve para **juntar historia propia desde hoy**.
  La profundidad histórica que necesita el comparador estacional hay que pedirla
  a A3 (pregunta pendiente por mail).
- **Cuota:** el cliente rechaza consultar el mismo símbolo dos veces en menos de
  60 s (lo que pide el manual de buenas prácticas para soja, maíz y trigo). Es una
  guardia dentro del proceso: los límites diarios (I.CCL, I.RFX20) los debe
  respetar quien programe las corridas.
- **Primera captura real (2026-12-27, I.SOJA):** el login con el campo `access` y
  el header `Authorization: Bearer` funcionaron, así que esos dos supuestos
  quedan **confirmados**. Respuesta recibida (un registro):
  `{"name": "I.SOJA", "maturity": 198, "indexValue": 353.32, "unixTimestamp":
  1798056060.0073, "mdEntryDateTime": "2026-12-23 20:01:00"}`. Lo que se sabe:
  - `mdEntryDateTime` está en **UTC**: coincide con `unixTimestamp` (20:01 UTC =
    17:01 en Buenos Aires). Se verificó con un solo registro.
  - `maturity` es el promedio ponderado del tiempo a vencimiento, en días
    (metodología de A3, punto 15; allí dice que ronda 145 a 200 días).
  - Los valores llegan como números JSON (`353.32`). Al normalizar hay que
    convertirlos a `Decimal` desde el texto (por ejemplo `Decimal(str(x))`), nunca
    operar con el `float`.
  - La respuesta de I.SOJA no trae `representativeness`, que sí figura en el
    ejemplo de I.BTC de la documentación: los campos varían por índice.
  - **Qué es el índice:** la metodología de A3 describe el "Índice Continuo de
    Soja Matba Rofex" como el precio promedio ponderado por tiempo a vencimiento
    de posiciones de futuros de soja en dólares (ene, may, jul, sep, nov). La
    metodología no usa el código `I.SOJA`: que sea ese índice es una **inferencia**
    (el valor y el `maturity` son consistentes, pero no está confirmado por A3).
    **No es un precio spot ni el ajuste de un contrato**: no mezclar con ellos.
  - El último dato disponible era del 2026-12-23 (la captura fue el 27/12). No se
    investigó el motivo; no asumir que el índice se actualiza todos los días.
- **Supuestos todavía sin confirmar:** unidad y moneda del índice (la metodología
  no declara la unidad; solo dice que los futuros son en dólares y su ejemplo
  muestra "$335,46"), horario de cálculo, y condiciones de almacenamiento y
  redistribución. La renovación con el token de refresco no se usa porque el
  ejemplo de la documentación no es JSON válido; ante un 401 se vuelve a iniciar
  sesión una vez.
- **Captura programada (2026-12-27):** `import_mtr` guarda **un lote por símbolo**
  y sigue con los demás si uno falla; corta todo ante un error de autenticación
  o de base de datos (seguir solo repetiría el error). `--log-file` agrega cada
  línea informada, con hora UTC. Se programa **una ejecución por día** porque cada
  ejecución inicia sesión y el manual de A3 pide 1 `token/` por día. Detalle y
  comandos en `docs/captura-programada.md`.
- **Redirecciones (2026-12-27):** la primera captura real recibió HTTP 301 en
  `/v2/symbol/I.SOJA` (el login sí funcionó). Se desconoce el destino. El cliente
  sigue hasta 2 redirecciones **solo si son del mismo servidor y bajo `/v2/`**,
  para no enviar el token a otro destino; si el destino es distinto, el error
  informa host y ruta (sin consulta). Pendiente: confirmar con la respuesta real
  cuál es la ruta definitiva (se sospecha la barra final, como en `token/`, pero
  **no está verificado**).
- **Seguridad:** `MTR_USERNAME` y `MTR_PASSWORD` solo en `.env` local; la clave se
  lee como `SecretStr`; los errores informan solo el código HTTP. El símbolo se
  valida (va dentro de la URL).
- **Captura manual:** `python -m app.scripts.import_mtr I.SOJA I.MAIZ [--show]`
  (desde `backend`). Una consulta por símbolo y por ejecución; no corre en
  segundo plano. `--show` imprime los registros originales guardados, para
  verificar los supuestos con la primera respuesta real.
- **Tests:** respuestas simuladas con valores inventados. Prueban el
  comportamiento del cliente, **no** que la API real responda así.

## Reglas de datos vigentes (aplican a todo el desarrollo futuro)

1. Preservar los datos originales; la normalización no los reemplaza.
2. No mezclar settlement, último operado, bid y ask.
3. Sin conversiones implícitas de unidad o moneda; toda conversión se documenta.
4. Distinguir siempre datos reales, históricos, de prueba y simulados.
   Nunca presentar datos simulados como reales.
5. Verificar existencia, formato, acceso y licencia de cada fuente antes de
   integrarla.
