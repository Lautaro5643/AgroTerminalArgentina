"""Tests del script de captura MtR con respuestas SIMULADAS (valores inventados)."""

import httpx
from sqlalchemy import func, select

from app.ingestion.mtr_indices import SYMBOL_PATH, TOKEN_PATH, MtrClient
from app.models import RawRecord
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


def test_captura_guarda_e_informa(db_session, capsys):
    with _client(_ok) as c:
        codigo = main(["I.SOJA", "I.MAIZ", "--show"], client=c, session=db_session)

    out = capsys.readouterr().out
    assert codigo == 0
    assert "succeeded" in out and "guardados 2" in out
    assert "'name': 'I.SOJA'" in out
    assert "NO están confirmadas" in out
    assert "clave-de-prueba" not in out and "token-de-prueba" not in out
    assert db_session.scalar(select(func.count()).select_from(RawRecord)) >= 2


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
