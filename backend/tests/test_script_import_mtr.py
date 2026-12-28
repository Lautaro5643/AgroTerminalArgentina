"""Tests del script de captura MtR con respuestas SIMULADAS (valores inventados)."""

import httpx
from sqlalchemy import func, select

from app.ingestion.mtr_indices import SYMBOL_PATH, TOKEN_PATH, MtrClient
from app.models import ImportBatch, RawRecord
from app.scripts.import_mtr import main


def _client(handler) -> MtrClient:
    return MtrClient(
        "usuario-de-prueba",
        "clave-de-prueba",
        base_url="https://mtr.example.test",
        transport=httpx.MockTransport(handler),
    )


def _ok(request: httpx.Request) -> httpx.Response:
    if request.url.path == TOKEN_PATH:
        return httpx.Response(200, json={"access": "token-de-prueba"})
    nombre = request.url.path.removeprefix(SYMBOL_PATH)
    return httpx.Response(200, json={"indexValue": 77, "name": nombre})


def test_simbolo_invalido_no_consulta_nada(capsys):
    assert main(["../x"]) == 2
    assert "símbolo inválido" in capsys.readouterr().err


def test_captura_un_lote_por_simbolo(db_session, capsys):
    with _client(_ok) as c:
        codigo = main(["I.SOJA", "I.MAIZ", "--show"], client=c, session=db_session)

    out = capsys.readouterr().out
    assert codigo == 0
    assert out.count("guardados 1") == 2
    assert "I.SOJA: lote" in out and "I.MAIZ: lote" in out
    assert "'name': 'I.SOJA'" in out
    assert "2 de 2 símbolos capturados" in out
    assert "NO están confirmadas" in out
    assert "clave-de-prueba" not in out and "token-de-prueba" not in out
    lotes = db_session.scalars(select(ImportBatch)).all()
    simbolos = [lote.parameters.get("symbols") for lote in lotes]
    assert ["I.SOJA"] in simbolos and ["I.MAIZ"] in simbolos


def test_un_simbolo_caido_no_frena_a_los_demas(db_session, capsys):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, json={"access": "token-de-prueba"})
        if request.url.path.endswith("I.MAIZ"):
            return httpx.Response(403, text="cuerpo con clave-de-prueba")
        nombre = request.url.path.removeprefix(SYMBOL_PATH)
        return httpx.Response(200, json={"indexValue": 5, "name": nombre})

    with _client(handler) as c:
        codigo = main(["I.SOJA", "I.MAIZ", "I.TRIGO"], client=c, session=db_session)

    cap = capsys.readouterr()
    assert codigo == 1
    assert "I.SOJA: lote" in cap.out and "I.TRIGO: lote" in cap.out
    assert "I.MAIZ: error de la API MtR: /v2/symbol/I.MAIZ: HTTP 403" in cap.err
    assert "fallaron 1 de 3: I.MAIZ" in cap.err
    assert "clave-de-prueba" not in cap.out + cap.err
    guardados = db_session.scalars(
        select(RawRecord.payload["name"].as_string())
    ).all()
    assert "I.SOJA" in guardados and "I.TRIGO" in guardados


def test_si_falla_la_autenticacion_se_corta_todo(db_session, capsys):
    pedidos = {"login": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        pedidos["login"] += 1
        return httpx.Response(401)

    with _client(handler) as c:
        codigo = main(["I.SOJA", "I.MAIZ", "I.TRIGO"], client=c, session=db_session)

    err = capsys.readouterr().err
    assert codigo == 1
    assert pedidos["login"] == 1  # no se insiste con cada símbolo
    assert "autenticación" in err
    assert "fallaron 3 de 3" in err


def test_error_de_la_api_da_codigo_1_sin_filtrar_secretos(db_session, capsys):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == TOKEN_PATH:
            return httpx.Response(200, json={"access": "token-de-prueba"})
        return httpx.Response(500, text="cuerpo con clave-de-prueba")

    with _client(handler) as c:
        codigo = main(["I.SOJA"], client=c, session=db_session)

    err = capsys.readouterr().err
    assert codigo == 1
    assert "500" in err
    assert "clave-de-prueba" not in err


def test_log_file_registra_con_hora_utc_y_crea_la_carpeta(db_session, tmp_path):
    log = tmp_path / "carpeta" / "nueva" / "captura.log"
    with _client(_ok) as c:
        assert main(["I.SOJA", "--log-file", str(log)], client=c, session=db_session) == 0

    lineas = log.read_text(encoding="utf-8").splitlines()
    assert any("I.SOJA: lote" in l for l in lineas)
    assert all(l[:4].isdigit() and l[10] == "T" and "Z " in l[:21] for l in lineas)
    texto = "\n".join(lineas)
    assert "clave-de-prueba" not in texto and "token-de-prueba" not in texto


def test_el_log_tambien_registra_los_errores(db_session, tmp_path):
    log = tmp_path / "captura.log"
    with _client(lambda r: httpx.Response(500)) as c:
        assert main(["I.SOJA", "--log-file", str(log)], client=c, session=db_session) == 1
    texto = log.read_text(encoding="utf-8")
    assert "I.SOJA: error de la API MtR" in texto
    assert "Resumen: fallaron 1 de 1: I.SOJA" in texto
