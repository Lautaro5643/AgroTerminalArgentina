"""Tests del cliente de la API Índices MtR con respuestas SIMULADAS.

La estructura de las respuestas copia el ejemplo de la documentación de A3
(I.BTC), pero todos los valores son DATOS DE PRUEBA inventados. Nada de esto
confirma el comportamiento real de la API: el header de autorización REST y los
nombres de los campos del token son supuestos (ver app/ingestion/mtr_indices.py).
"""

import json

import httpx
import pytest
from sqlalchemy import func, select

from app.core.config import Settings
from app.ingestion.mtr_indices import (
    SYMBOL_PATH,
    TOKEN_PATH,
    MtrAuthError,
    MtrClient,
    MtrConfigError,
    MtrError,
    MtrRateLimitError,
    import_symbols,
    validate_symbol,
)
from app.models import DataSource, ImportBatch, RawRecord

TOKEN = "token-de-prueba-1"


def _item(name: str = "I.PRUEBA", value: int = 1000, when: str = "2026-01-05 14:16:00"):
    return {
        "indexValue": value,
        "nominalValue": 4,
        "mdEntryDateTime": when,
        "unixTimestamp": 1767622560,
        "representativeness": "R",
        "name": name,
    }


class Reloj:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _cliente(handler, **kw) -> MtrClient:
    return MtrClient(
        "usuario-de-prueba",
        "clave-de-prueba",
        base_url="https://mtr.example.test",
        transport=httpx.MockTransport(handler),
        **kw,
    )


def _handler(datos, log=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if log is not None:
            log.append(request)
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, json={"access": TOKEN, "refresh": "r-de-prueba"})
        nombre = request.url.path.removeprefix(SYMBOL_PATH)
        return httpx.Response(200, json=datos(nombre))

    return handler


# ---------- símbolos ----------


@pytest.mark.parametrize("ok", ["I.SOJA", "I.MAIZ", "I.AGTKSOYA", "I.RFX20"])
def test_simbolos_validos(ok):
    assert validate_symbol(ok) == ok


@pytest.mark.parametrize("mal", ["", "i.soja", "I.SOJA/../x", "I.SOJA?a=1", "I SOJA", "../token", 5])
def test_simbolos_invalidos(mal):
    with pytest.raises(ValueError):
        validate_symbol(mal)


# ---------- login y consulta ----------


def test_login_envia_usuario_y_clave_en_json_y_usa_bearer():
    log: list[httpx.Request] = []
    with _cliente(_handler(lambda n: _item(n), log)) as c:
        c.symbol("I.SOJA")

    login, dato = log
    assert login.method == "POST" and login.url.path == TOKEN_PATH
    assert json.loads(login.content) == {
        "username": "usuario-de-prueba",
        "password": "clave-de-prueba",
    }
    assert dato.method == "GET" and dato.url.path == "/v2/symbol/I.SOJA"
    assert dato.headers["Authorization"] == f"Bearer {TOKEN}"


def test_devuelve_el_registro_original_sin_modificar():
    original = _item("I.SOJA", 123456)
    with _cliente(_handler(lambda n: original)) as c:
        assert c.symbol("I.SOJA") == [original]


def test_acepta_una_lista_de_registros():
    with _cliente(_handler(lambda n: [_item("I.A"), _item("I.B")])) as c:
        assert [r["name"] for r in c.symbol("I.A")] == ["I.A", "I.B"]


def test_respuesta_con_formato_inesperado_es_error():
    with _cliente(_handler(lambda n: "texto")) as c:
        with pytest.raises(MtrError):
            c.symbol("I.SOJA")


def test_reutiliza_el_token_entre_simbolos():
    log: list[httpx.Request] = []
    with _cliente(_handler(lambda n: _item(n), log)) as c:
        c.symbol("I.SOJA")
        c.symbol("I.MAIZ")
    assert sum(r.url.path == TOKEN_PATH for r in log) == 1


def test_si_el_token_vence_vuelve_a_iniciar_sesion_una_vez():
    estado = {"datos": 0, "logins": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == TOKEN_PATH:
            estado["logins"] += 1
            return httpx.Response(200, json={"access": f"t{estado['logins']}"})
        estado["datos"] += 1
        if estado["datos"] == 1:
            return httpx.Response(401)
        assert request.headers["Authorization"] == "Bearer t2"
        return httpx.Response(200, json=_item())

    with _cliente(handler) as c:
        assert len(c.symbol("I.SOJA")) == 1
    assert estado["logins"] == 2


def test_token_rechazado_dos_veces_es_error_de_autenticacion():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, json={"access": TOKEN})
        return httpx.Response(401)

    with _cliente(handler) as c:
        with pytest.raises(MtrAuthError):
            c.symbol("I.SOJA")


@pytest.mark.parametrize("codigo", [400, 401, 403])
def test_login_rechazado(codigo):
    with _cliente(lambda r: httpx.Response(codigo)) as c:
        with pytest.raises(MtrAuthError):
            c.symbol("I.SOJA")


def test_login_sin_token_en_la_respuesta():
    with _cliente(lambda r: httpx.Response(200, json={"otra_cosa": 1})) as c:
        with pytest.raises(MtrAuthError):
            c.symbol("I.SOJA")


def test_error_http_informa_solo_el_codigo_no_el_cuerpo():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, json={"access": TOKEN})
        return httpx.Response(500, text="detalle con clave-de-prueba y " + TOKEN)

    with _cliente(handler) as c:
        with pytest.raises(MtrError) as exc:
            c.symbol("I.SOJA")
    texto = str(exc.value)
    assert "500" in texto
    assert "clave-de-prueba" not in texto and TOKEN not in texto


# ---------- redirecciones ----------


def _handler_redirige(destino, log):
    def handler(request: httpx.Request) -> httpx.Response:
        log.append(request)
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, json={"access": TOKEN})
        if request.url.path == "/v2/symbol/I.SOJA":
            return httpx.Response(301, headers={"location": destino})
        return httpx.Response(200, json=_item("I.SOJA", 9))

    return handler


@pytest.mark.parametrize(
    "destino",
    ["/v2/symbol/I.SOJA/", "https://mtr.example.test/v2/symbol/I.SOJA/"],
)
def test_sigue_una_redireccion_del_mismo_sitio_y_conserva_el_token(destino):
    log: list[httpx.Request] = []
    with _cliente(_handler_redirige(destino, log)) as c:
        assert c.symbol("I.SOJA")[0]["indexValue"] == 9
    destinos = [r for r in log if r.url.path == "/v2/symbol/I.SOJA/"]
    assert len(destinos) == 1
    assert destinos[0].headers["Authorization"] == f"Bearer {TOKEN}"


def test_no_sigue_redirecciones_a_otro_servidor_ni_envia_el_token():
    log: list[httpx.Request] = []
    handler = _handler_redirige("https://otro.example.test/v2/symbol/I.SOJA/?x=1", log)
    with _cliente(handler) as c:
        with pytest.raises(MtrError) as exc:
            c.symbol("I.SOJA")
    assert "otro.example.test/v2/symbol/I.SOJA/" in str(exc.value)
    assert "x=1" not in str(exc.value)
    assert all(r.url.host == "mtr.example.test" for r in log)


def test_no_sigue_redirecciones_fuera_de_v2():
    with _cliente(_handler_redirige("/otra/ruta/", [])) as c:
        with pytest.raises(MtrError):
            c.symbol("I.SOJA")


def test_redireccion_sin_location_es_error():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, json={"access": TOKEN})
        return httpx.Response(301)

    with _cliente(handler) as c:
        with pytest.raises(MtrError) as exc:
            c.symbol("I.SOJA")
    assert "301" in str(exc.value)


def test_un_bucle_de_redirecciones_se_corta():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, json={"access": TOKEN})
        return httpx.Response(301, headers={"location": "/v2/symbol/I.SOJA"})

    with _cliente(handler) as c:
        with pytest.raises(MtrError) as exc:
            c.symbol("I.SOJA")
    assert "demasiadas redirecciones" in str(exc.value)


# ---------- cuota ----------


def test_rechaza_repetir_el_simbolo_antes_del_intervalo():
    reloj = Reloj()
    with _cliente(_handler(lambda n: _item(n)), clock=reloj) as c:
        c.symbol("I.SOJA")
        reloj.t += 59
        with pytest.raises(MtrRateLimitError):
            c.symbol("I.SOJA")
        c.symbol("I.MAIZ")  # otro símbolo: sin restricción
        reloj.t += 1
        c.symbol("I.SOJA")  # pasaron 60 s


def test_intervalo_configurable_y_no_negativo():
    reloj = Reloj()
    with _cliente(_handler(lambda n: _item(n)), clock=reloj, min_interval_seconds=0) as c:
        c.symbol("I.SOJA")
        c.symbol("I.SOJA")
    with pytest.raises(ValueError):
        _cliente(_handler(lambda n: _item(n)), min_interval_seconds=-1)


# ---------- configuración y secretos ----------


def test_repr_no_muestra_credenciales_ni_token():
    with _cliente(_handler(lambda n: _item(n))) as c:
        c.symbol("I.SOJA")
        texto = repr(c)
    assert "mtr.example.test" in texto
    for secreto in ("usuario-de-prueba", "clave-de-prueba", TOKEN):
        assert secreto not in texto


def test_from_settings_exige_credenciales():
    s = Settings(postgres_db="d", postgres_user="u", postgres_password="p", _env_file=None)
    with pytest.raises(MtrError):
        MtrClient.from_settings(s)


def test_el_error_de_configuracion_dice_cual_falta_sin_mostrar_valores():
    s = Settings(
        postgres_db="d", postgres_user="u", postgres_password="p",
        mtr_username="usuario-secreto", mtr_password="", _env_file=None,
    )
    with pytest.raises(MtrConfigError) as exc:
        MtrClient.from_settings(s)
    texto = str(exc.value)
    assert "MTR_PASSWORD" in texto and "MTR_USERNAME" not in texto
    assert "usuario-secreto" not in texto


def test_from_settings_usa_la_url_por_defecto_si_no_se_configura():
    s = Settings(
        postgres_db="d", postgres_user="u", postgres_password="p",
        mtr_username="u1", mtr_password="p1", _env_file=None,
    )
    with MtrClient.from_settings(s) as c:
        assert c.base_url == "https://api.matbarofex.com.ar"


# ---------- integración con el importador (PostgreSQL, con rollback) ----------


def _handler_bd(request: httpx.Request) -> httpx.Response:
    if request.url.path == TOKEN_PATH:
        return httpx.Response(200, json={"access": TOKEN})
    nombre = request.url.path.removeprefix(SYMBOL_PATH)
    valor = {"I.SOJA": 111, "I.MAIZ": 222}[nombre]
    return httpx.Response(200, json=_item(nombre, valor))


def test_importa_el_valor_actual_como_registro_original(db_session):
    with _cliente(_handler_bd) as c:
        r = import_symbols(db_session, c, ["I.SOJA", "I.MAIZ"])

    assert (r.rows_loaded, r.rows_duplicate, r.errors) == (2, 0, 0)
    guardados = db_session.scalars(
        select(RawRecord).where(RawRecord.batch_id == r.batch_id)
    ).all()
    assert sorted((g.payload["name"], g.payload["indexValue"]) for g in guardados) == [
        ("I.MAIZ", 222),
        ("I.SOJA", 111),
    ]
    lote = db_session.get(ImportBatch, r.batch_id)
    assert lote.parameters["symbols"] == ["I.SOJA", "I.MAIZ"]
    assert lote.parameters["base_url"] == "https://mtr.example.test"
    assert "captured_at" in lote.parameters
    fuente = db_session.scalar(select(DataSource).where(DataSource.code == "a3_mtr_indices"))
    assert "NO confirmadas" in fuente.license_notes


def test_un_valor_sin_cambios_no_se_duplica(db_session):
    with _cliente(_handler_bd, min_interval_seconds=0) as c:
        r1 = import_symbols(db_session, c, ["I.SOJA"])
        r2 = import_symbols(db_session, c, ["I.SOJA"])

    assert (r2.rows_loaded, r2.rows_duplicate) == (0, 1)
    en_lote = lambda b: db_session.scalar(  # noqa: E731
        select(func.count()).select_from(RawRecord).where(RawRecord.batch_id == b)
    )
    assert (en_lote(r1.batch_id), en_lote(r2.batch_id)) == (1, 0)


def test_si_un_simbolo_falla_se_conserva_lo_anterior(db_session):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, json={"access": TOKEN})
        if request.url.path.endswith("I.SOJA"):
            return httpx.Response(200, json=_item("I.SOJA", 5))
        return httpx.Response(500)

    with _cliente(handler) as c:
        with pytest.raises(MtrError):
            import_symbols(db_session, c, ["I.SOJA", "I.MAIZ"])

    lote = db_session.scalar(select(ImportBatch).order_by(ImportBatch.id.desc()))
    assert lote.status == "partial" and lote.rows_loaded == 1


def test_import_symbols_valida_la_lista(db_session):
    with _cliente(_handler_bd) as c:
        with pytest.raises(ValueError):
            import_symbols(db_session, c, [])
        with pytest.raises(ValueError):
            import_symbols(db_session, c, ["../x"])
