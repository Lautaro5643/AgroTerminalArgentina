"""Captura el valor actual de índices de la API Índices MtR de A3.

Uso (desde la carpeta ``backend``, con el entorno virtual activado)::

    python -m app.scripts.import_mtr I.SOJA I.MAIZ I.TRIGO
    python -m app.scripts.import_mtr I.SOJA --show
    python -m app.scripts.import_mtr I.SOJA I.MAIZ --log-file ../data/logs/capture_mtr.log

Hace UNA consulta por símbolo y guarda la respuesta original sin modificar, en un
lote por símbolo: si un símbolo falla (por ejemplo, un permiso que falta), los
demás se capturan igual y el resultado final es un error (código de salida 1).
Si falla la autenticación o la base de datos, se corta todo: seguir solo
repetiría el error.

No es un proceso en segundo plano: cada ejecución es una captura. Respetar las
frecuencias del manual de A3 (soja, maíz y trigo: como máximo 1 por minuto;
I.CCL: 3 por día; I.RFX20: 1 por día al cierre; ``token/``: 1 por día, y cada
ejecución inicia sesión una vez, así que conviene no programar más de una por día).

Con ``--log-file`` cada línea informada se agrega también a ese archivo, con la
hora UTC. Necesita ``MTR_USERNAME`` y ``MTR_PASSWORD`` en el ``.env``. Nunca
imprime credenciales ni el token.
"""

import argparse
import sys
from collections.abc import Callable, Sequence
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.session import get_session_factory
from app.ingestion.mtr_indices import (
    MtrAuthError,
    MtrClient,
    MtrConfigError,
    MtrError,
    import_symbols,
    validate_symbol,
)
from app.models import RawRecord

AVISO = (
    "AVISO: son datos reales de la API de A3. La unidad de cada índice y las "
    "condiciones de almacenamiento y redistribución NO están confirmadas."
)

Emit = Callable[..., None]


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m app.scripts.import_mtr",
        description="Captura el valor actual de índices MtR (una consulta por símbolo).",
    )
    p.add_argument("symbols", nargs="+", help="Símbolos, por ejemplo I.SOJA I.MAIZ")
    p.add_argument(
        "--show",
        action="store_true",
        help="Muestra los registros originales guardados en cada lote",
    )
    p.add_argument(
        "--log-file",
        type=Path,
        default=None,
        help="Agrega también cada línea informada a este archivo (hora UTC)",
    )
    return p


def _make_emit(log_file: Path | None) -> Emit:
    """Imprime y, si se pidió, agrega la línea al archivo de registro."""
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)

    def emit(message: str, *, err: bool = False) -> None:
        print(message, file=sys.stderr if err else sys.stdout)
        if log_file is not None:
            stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            with log_file.open("a", encoding="utf-8") as fh:
                fh.write(f"{stamp} {message}\n")

    return emit


def main(
    argv: Sequence[str] | None = None,
    *,
    client: MtrClient | None = None,
    session: Session | None = None,
) -> int:
    args = _parser().parse_args(argv)
    emit = _make_emit(args.log_file)
    try:
        symbols = [validate_symbol(s) for s in args.symbols]
    except ValueError as exc:
        emit(f"Error: {exc}", err=True)
        return 2

    own_client = client is None
    own_session = session is None
    try:
        try:
            if own_client:
                client = MtrClient.from_settings()
            if own_session:
                session = get_session_factory()()
        except MtrConfigError as exc:
            emit(f"Error de configuración: {exc}", err=True)
            return 1
        assert client is not None and session is not None

        emit(f"Captura MtR: {', '.join(symbols)} (origen {client.base_url})")
        failed: list[str] = []
        for symbol in symbols:
            try:
                result = import_symbols(session, client, [symbol])
            except MtrAuthError as exc:
                emit(f"{symbol}: error de autenticación: {exc}. Se corta la captura.", err=True)
                failed.extend(symbols[symbols.index(symbol):])
                break
            except MtrError as exc:
                # Solo contiene el código HTTP o una descripción: nunca el cuerpo ni secretos.
                emit(f"{symbol}: error de la API MtR: {exc}", err=True)
                failed.append(symbol)
                continue
            except SQLAlchemyError as exc:
                emit(
                    f"Error de base de datos ({type(exc).__name__}): ¿está Docker "
                    "corriendo y aplicaste 'alembic upgrade head'? Se corta la captura.",
                    err=True,
                )
                failed.extend(symbols[symbols.index(symbol):])
                break

            emit(
                f"{symbol}: lote {result.batch_id} {result.status} | recibidos "
                f"{result.rows_received} | guardados {result.rows_loaded} | "
                f"duplicados {result.rows_duplicate} | errores {result.errors}"
            )
            if result.status != "succeeded":
                failed.append(symbol)
            if result.rows_duplicate:
                emit("  (un duplicado es un valor que no cambió desde la captura anterior)")
            if args.show:
                rows = session.scalars(
                    select(RawRecord)
                    .where(RawRecord.batch_id == result.batch_id)
                    .order_by(RawRecord.id)
                ).all()
                for row in rows:
                    emit(f"  {row.payload}")

        if failed:
            emit(f"Resumen: fallaron {len(failed)} de {len(symbols)}: {', '.join(failed)}", err=True)
        else:
            emit(f"Resumen: {len(symbols)} de {len(symbols)} símbolos capturados")
        emit(AVISO)
        return 1 if failed else 0
    finally:
        if own_client and client is not None:
            client.close()
        if own_session and session is not None:
            session.close()


if __name__ == "__main__":
    sys.exit(main())
