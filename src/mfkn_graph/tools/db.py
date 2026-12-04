"""Read-only adgang til Neo4j for MCP-værktøjerne.

Én cachet driver pr. proces (forbindelsesparametre fra NEO4J_URI/USER/PASSWORD/DATABASE) og en
`read()`-funktion, der kun kører læse-transaktioner. Neo4j-datotyper konverteres til ISO-strenge,
så resultater altid er JSON-serialiserbare.
"""
from __future__ import annotations

import os
import sys
import threading
from datetime import date, datetime
from typing import Any

from neo4j import GraphDatabase, RoutingControl
from neo4j.exceptions import AuthError, ClientError, ServiceUnavailable

from .. import config

__all__ = ["DatabaseError", "QueryError", "get_driver", "close_driver", "read", "settings"]


class DatabaseError(RuntimeError):
    """Neo4j kan ikke nås (eller afviser loginet). Beskeden er på dansk og vises til brugeren."""


class QueryError(RuntimeError):
    """Neo4j afviste forespørgslen (fx ugyldig Lucene-syntaks)."""


_lock = threading.Lock()
_driver = None
_driver_key: tuple | None = None


def settings() -> dict[str, str]:
    """Forbindelsesindstillinger; env læses ved hvert kald, så tests kan skifte dem."""
    return {
        "uri": os.environ.get("NEO4J_URI", config.NEO4J_URI),
        "user": os.environ.get("NEO4J_USER", config.NEO4J_USER),
        "password": os.environ.get("NEO4J_PASSWORD", config.NEO4J_PASSWORD),
        "database": os.environ.get("NEO4J_DATABASE", config.NEO4J_DATABASE),
    }


def get_driver():
    """Cachet driver (genskabes hvis miljøvariablerne er ændret)."""
    global _driver, _driver_key
    s = settings()
    key = (s["uri"], s["user"], s["password"])
    with _lock:
        if _driver is None or _driver_key != key:
            if _driver is not None:
                try:
                    _driver.close()
                except Exception:  # pragma: no cover
                    pass
            _driver = GraphDatabase.driver(
                s["uri"], auth=(s["user"], s["password"]), connection_timeout=5,
                max_connection_lifetime=1800, max_transaction_retry_time=1.0,
            )
            _driver_key = key
        return _driver


def close_driver() -> None:
    global _driver, _driver_key
    with _lock:
        if _driver is not None:
            try:
                _driver.close()
            finally:
                _driver, _driver_key = None, None


def _clean(v: Any) -> Any:
    """Neo4j-typer -> JSON-venlige Python-typer (datoer som ISO-strenge)."""
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if hasattr(v, "iso_format"):  # neo4j.time.DateTime/Date/Time
        return v.iso_format()
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    return v


def _forbindelsesfejl(exc: Exception) -> DatabaseError:
    s = settings()
    return DatabaseError(
        f"Kan ikke forbinde til Neo4j på {s['uri']} — er databasen startet? ({type(exc).__name__})"
    )


def read(query: str, **params: Any) -> list[dict[str, Any]]:
    """Kør en parametriseret læse-forespørgsel og returnér rækkerne som dicts.

    Brugerinput må ALDRIG sammensættes i `query`; send det som parametre.
    """
    s = settings()
    try:
        records, _summary, _keys = get_driver().execute_query(
            query, parameters_=params, database_=s["database"], routing_=RoutingControl.READ,
        )
    except AuthError as exc:
        raise DatabaseError(
            f"Neo4j på {s['uri']} afviste brugernavn/adgangskode (NEO4J_USER/NEO4J_PASSWORD)."
        ) from exc
    except ServiceUnavailable as exc:
        raise _forbindelsesfejl(exc) from exc
    except ClientError as exc:
        raise QueryError(str(exc)) from exc
    except OSError as exc:  # fx forbindelse afvist før driveren når at pakke den ind
        raise _forbindelsesfejl(exc) from exc
    return [_clean(r.data()) for r in records]


def log(msg: str) -> None:
    """Log til stderr (stdout er forbeholdt MCP-protokollen)."""
    print(f"[mfkn-praksis] {msg}", file=sys.stderr, flush=True)
