"""Captura el valor actual de índices de la API Índices MtR de A3.

Uso (desde la carpeta ``backend``, con el entorno virtual activado)::

    python -m app.scripts.import_mtr I.SOJA I.MAIZ
    python -m app.scripts.import_mtr I.SOJA --show

Hace UNA consulta por símbolo y guarda la respuesta original sin modificar.
No es un proceso en segundo plano: cada ejecución es una captura. Respetar las
frecuencias del manual de A3 (soja, maíz y trigo: como máximo 1 por minuto;
I.CCL: 3 por día; I.RFX20: 1 por día al cierre).

Necesita ``MTR_USERNAME`` y ``MTR_PASSWORD`` en el ``.env``. Nunca imprime
credenciales ni el token.
"""

import argparse
import sys
from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.session import get_session_factory
from app.ingestion.mtr_indices import (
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


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m app.scripts.import_mtr",
        description="Captura el valor actual de índices MtR (una consulta por símbolo).",
    )
    p.add_argument("symbols", nargs="+", help="Símbolos, por ejemplo I.SOJA I.MAIZ")
    p.add_argument(
        "--show",
        action="store_true",
        help="Muestra los registros originales guardados en este lote",
    )
    return p


def main(
    argv: Sequence[str] | None = None,
    *,
    client: MtrClient | None = None,
    session: Session | None = None,
) -> int:
    args = _parser().parse_args(argv)
    try:
        symbols = [validate_symbol(s) for s in args.symbols]
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    own_client = client is None
    own_session = session is None
    try:
        if own_client:
            client = MtrClient.from_settings()
        if own_session:
            session = get_session_factory()()
        assert client is not None and session is not None

        result = import_symbols(session, client, symbols)

        print(f"Lote {result.batch_id}: {result.status}")
        print(
            f"  recibidos {result.rows_received} | guardados {result.rows_loaded} | "
            f"duplicados {result.rows_duplicate} | errores {result.errors}"
        )
        print(f"  origen: {client.base_url}")
        if result.rows_duplicate:
            print("  (un duplicado es un valor que no cambió desde la captura anterior)")
        if args.show:
            rows = session.scalars(
                select(RawRecord)
                .where(RawRecord.batch_id == result.batch_id)
                .order_by(RawRecord.id)
            ).all()
            for row in rows:
                print(f"  {row.payload}")
        print(AVISO)
        return 0 if result.status == "succeeded" else 1
    except MtrConfigError as exc:
        print(f"Error de configuración: {exc}", file=sys.stderr)
        return 1
    except MtrError as exc:
        # Solo contiene el código HTTP o una descripción: nunca el cuerpo ni secretos.
        print(f"Error de la API MtR: {exc}", file=sys.stderr)
        return 1
    except SQLAlchemyError as exc:
        print(
            f"Error de base de datos ({type(exc).__name__}): "
            "¿está Docker corriendo y aplicaste 'alembic upgrade head'?",
            file=sys.stderr,
        )
        return 1
    finally:
        if own_client and client is not None:
            client.close()
        if own_session and session is not None:
            session.close()


if __name__ == "__main__":
    sys.exit(main())
