"""Cliente de la API Índices MtR de A3 Mercados (Matba Rofex).

Entrega las respuestas originales (sin modificar) para pasarlas a ``run_import``.
No normaliza ni convierte nada.

=====================  QUÉ FIGURA EN LA DOCUMENTACIÓN  =====================
Fuente: https://matbarofex.com.ar/Indices-mtr/documentacion y manual de buenas
prácticas (https://matbarofex.com.ar/documentos/investigacion/manual-de-buenas-practicas-api-mtr),
leídos el 2026-12-09. Es una copia guardada, sin fecha de consulta confirmada.

* ``POST https://api.matbarofex.com.ar/v2/token/`` con JSON
  ``{"username": ..., "password": ...}``; devuelve un token de acceso (hasta
  24 horas) y uno de renovación (hasta 7 días).
* ``GET /v2/symbol/{symbol}`` devuelve el valor ACTUAL del índice. Ejemplo de la
  documentación (I.BTC): ``indexValue``, ``nominalValue``, ``costOfTrade``,
  ``mdEntryDateTime``, ``unixTimestamp``, ``representativeness``, ``name``. Los
  campos varían según el índice.
* Límite: 10 requests por segundo por IP. Buenas prácticas: ``token/`` 1 vez por
  día; I.SOJA, I.MAIZ e I.TRIGO 1 request por minuto (más frecuente: WebSocket);
  I.CCL 3 por día; I.RFX20 1 por día al cierre.
* Disponibilidad 24 h, pero los índices ligados a futuros y opciones solo
  devuelven valores durante la rueda.

===========================  NO FIGURA / SUPUESTOS  ===========================
Cada uno se verifica con la primera respuesta real:
* **Endpoint histórico:** no figura ninguno. Esta API sirve para juntar historia
  propia desde hoy, no para cargar años anteriores.
* **Header de autorización REST:** no figura (solo el del WebSocket). Se supone
  ``Authorization: Bearer <access>``.
* **Nombres de los campos del token:** no figuran. Se suponen ``access`` y
  ``refresh``. Si faltan, el cliente falla con un error claro.
* **Unidad y moneda de cada índice**, **condiciones de uso, almacenamiento y
  redistribución**: no figuran. No se asume ninguna unidad.
* **Renovación con el token de refresco:** el ejemplo de la documentación no es
  JSON válido; este cliente no la usa. Si el token vence (HTTP 401) vuelve a
  iniciar sesión una vez.

Protección de cuota: el cliente rechaza consultar el mismo símbolo dos veces
dentro de ``min_interval_seconds`` (60 por defecto, lo que pide el manual para
soja, maíz y trigo). Es una guardia dentro del proceso: no recuerda consultas de
ejecuciones anteriores, así que los límites diarios de I.CCL e I.RFX20 los debe
respetar quien programe las corridas.
"""

import re
import time
from collections.abc import Callable, Iterator, Sequence
from datetime import datetime, timezone
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.ingestion.importer import ImportResult, run_import
from app.models import DataSource

SOURCE_CODE = "a3_mtr_indices"

DEFAULT_BASE_URL = "https://api.matbarofex.com.ar"  # figura en la documentación
TOKEN_PATH = "/v2/token/"  # figura
SYMBOL_PATH = "/v2/symbol/"  # figura (GET /v2/symbol/{symbol})
AUTH_HEADER = "Authorization"  # SUPUESTO para REST (figura solo para WebSocket)
TOKEN_FIELD = "access"  # SUPUESTO

DEFAULT_MIN_INTERVAL_SECONDS = 60.0

_REDIRECT_CODES = (301, 302, 307, 308)
MAX_REDIRECT_HOPS = 2

# Símbolos que menciona la documentación (no se valida contra esta lista: A3 puede
# agregar índices; solo se valida el formato).
_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9._]{0,30}$")


class MtrError(RuntimeError):
    """Error al consultar la API Índices MtR."""


class MtrConfigError(MtrError):
    """Faltan credenciales en la configuración (.env o variables de entorno)."""


class MtrAuthError(MtrError):
    """No se pudo autenticar (credenciales inválidas o token rechazado)."""


class MtrRateLimitError(MtrError):
    """Se intentó consultar un símbolo antes del intervalo mínimo."""


def validate_symbol(symbol: str) -> str:
    """El símbolo va dentro de la URL: solo se aceptan letras, números, '.' y '_'."""
    if not isinstance(symbol, str) or not _SYMBOL_RE.fullmatch(symbol):
        raise ValueError(f"símbolo inválido: {symbol!r}")
    return symbol


class MtrClient:
    """Cliente HTTP de la API Índices MtR. Usar como context manager o close()."""

    def __init__(
        self,
        username: str,
        password: str,
        *,
        base_url: str = DEFAULT_BASE_URL,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 30.0,
        min_interval_seconds: float = DEFAULT_MIN_INTERVAL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if min_interval_seconds < 0:
            raise ValueError("min_interval_seconds no puede ser negativo")
        self._username = username
        self._password = password
        self._token: str | None = None
        self._min_interval = min_interval_seconds
        self._clock = clock
        self._last_request: dict[str, float] = {}
        self._http = httpx.Client(base_url=base_url, timeout=timeout, transport=transport)

    @classmethod
    def from_settings(
        cls,
        settings: Settings | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> "MtrClient":
        settings = settings or get_settings()
        faltan = [
            nombre
            for nombre, valor in (
                ("MTR_USERNAME", settings.mtr_username),
                ("MTR_PASSWORD", settings.mtr_password),
            )
            if not valor
        ]
        if faltan:
            # Solo se nombran las variables, nunca sus valores.
            raise MtrConfigError(
                f"Falta o está vacía: {', '.join(faltan)}. Revisar en .env que la "
                "línea no empiece con '#', que el nombre esté bien escrito, que el "
                "archivo esté guardado y que no exista una variable de entorno "
                "vacía con el mismo nombre."
            )
        return cls(
            settings.mtr_username,
            settings.mtr_password.get_secret_value(),
            base_url=settings.mtr_base_url or DEFAULT_BASE_URL,
            transport=transport,
        )

    def __enter__(self) -> "MtrClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    @property
    def base_url(self) -> str:
        return str(self._http.base_url).rstrip("/")

    def __repr__(self) -> str:  # nunca mostrar credenciales ni token
        return f"MtrClient(base_url={self._http.base_url!s})"

    # ------------------------------------------------------------------ auth

    def login(self) -> None:
        response = self._http.post(
            TOKEN_PATH,
            json={"username": self._username, "password": self._password},
        )
        if response.status_code in (400, 401, 403):
            raise MtrAuthError(f"Login rechazado (HTTP {response.status_code})")
        body = self._parse(response, "token")
        token = body.get(TOKEN_FIELD)
        if not isinstance(token, str) or not token:
            raise MtrAuthError(f"La respuesta de token/ no trae '{TOKEN_FIELD}'")
        self._token = token

    # --------------------------------------------------------------- requests

    @staticmethod
    def _parse(response: httpx.Response, where: str) -> Any:
        # Solo se informa el código HTTP: el cuerpo podría contener datos
        # sensibles y nunca se registra el token.
        if response.status_code != 200:
            raise MtrError(f"{where}: HTTP {response.status_code}")
        try:
            return response.json()
        except ValueError as exc:
            raise MtrError(f"{where}: la respuesta no es JSON") from exc

    def _redirect_path(self, response: httpx.Response, where: str) -> str:
        """Destino de una redirección, solo si es del mismo sitio y bajo /v2/.

        Se sigue únicamente dentro del mismo servidor para no enviar el token a
        otro destino. Si el destino es otro, el error informa a dónde apunta
        (sin la parte de consulta).
        """
        location = response.headers.get("location")
        if not location:
            raise MtrError(f"{where}: HTTP {response.status_code} sin Location")
        target = response.url.join(location)
        base = self._http.base_url
        mismo_sitio = (target.scheme, target.host, target.port) == (
            base.scheme,
            base.host,
            base.port,
        )
        if not mismo_sitio or not target.path.startswith("/v2/"):
            raise MtrError(
                f"{where}: HTTP {response.status_code} hacia {target.host}{target.path}"
                " (destino no permitido)"
            )
        return target.raw_path.decode("ascii")

    def _authed_get(self, path: str) -> Any:
        """GET con token: renueva la sesión una vez ante 401 y sigue hasta
        ``MAX_REDIRECT_HOPS`` redirecciones del mismo sitio."""
        relogged = False
        hops = 0
        where = path
        while True:
            response = self._http.get(
                path, headers={AUTH_HEADER: f"Bearer {self._token}"}
            )
            if response.status_code == 401:
                if relogged:
                    raise MtrAuthError(f"{where}: token rechazado tras renovarlo")
                self.login()
                relogged = True
                continue
            if response.status_code in _REDIRECT_CODES:
                hops += 1
                if hops > MAX_REDIRECT_HOPS:
                    raise MtrError(f"{where}: demasiadas redirecciones")
                path = self._redirect_path(response, where)
                continue
            return self._parse(response, where)

    def _check_quota(self, symbol: str) -> None:
        last = self._last_request.get(symbol)
        if last is not None and self._clock() - last < self._min_interval:
            raise MtrRateLimitError(
                f"{symbol}: se consultó hace menos de {self._min_interval:g} s "
                "(buenas prácticas de A3)"
            )

    def symbol(self, symbol: str) -> list[dict[str, Any]]:
        """Valor actual de un índice. Devuelve los registros originales.

        La documentación muestra un objeto por símbolo; si la API devolviera una
        lista, se entregan sus elementos. Cualquier otra forma es un error.
        """
        validate_symbol(symbol)
        self._check_quota(symbol)
        if self._token is None:
            self.login()
        body = self._authed_get(f"{SYMBOL_PATH}{symbol}")
        self._last_request[symbol] = self._clock()
        if isinstance(body, dict):
            return [body]
        if isinstance(body, list) and all(isinstance(x, dict) for x in body):
            return list(body)
        raise MtrError(f"{SYMBOL_PATH}{symbol}: formato de respuesta inesperado")


# ------------------------------------------------------------ integración


def ensure_source(session: Session) -> DataSource:
    """Devuelve la fuente 'a3_mtr_indices', creándola si no existe."""
    source = session.scalar(select(DataSource).where(DataSource.code == SOURCE_CODE))
    if source is None:
        source = DataSource(
            code=SOURCE_CODE,
            name="A3 Mercados / Matba Rofex - API Índices MtR",
            license_notes=(
                "API privada y sin costo con permiso otorgado por A3. Condiciones "
                "de uso, almacenamiento y redistribución NO confirmadas "
                "(la documentación no las incluye). Consulta pendiente."
            ),
        )
        session.add(source)
        session.commit()
    return source


def _records(client: MtrClient, symbols: Sequence[str]) -> Iterator[dict[str, Any]]:
    for symbol in symbols:
        yield from client.symbol(symbol)


def import_symbols(
    session: Session, client: MtrClient, symbols: Sequence[str]
) -> ImportResult:
    """Guarda el valor actual de cada símbolo como registro original en un lote.

    ``captured_at`` (hora UTC de la captura) queda en los parámetros del lote:
    el registro original no se toca. Si el valor no cambió desde la captura
    anterior, el importador lo descarta como duplicado.
    """
    if not symbols:
        raise ValueError("hay que indicar al menos un símbolo")
    for symbol in symbols:
        validate_symbol(symbol)
    ensure_source(session)
    return run_import(
        session,
        SOURCE_CODE,
        _records(client, symbols),
        parameters={
            "base_url": client.base_url,
            "endpoint": SYMBOL_PATH,
            "symbols": list(symbols),
            "captured_at": datetime.now(timezone.utc).isoformat(),
        },
    )
