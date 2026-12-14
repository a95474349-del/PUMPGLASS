"""Lectura de configuración (.env / variables de entorno) para las capas élite.

Se lee en tiempo de llamada, así que da igual si load_dotenv() se ejecuta
antes o después de importar los módulos.
"""
import os

_TRUE = {"1", "true", "yes", "on", "y", "si", "sí"}


def env_bool(name: str, default: bool = True) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in _TRUE


def env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return float(default)


def env_int(name: str, default: int) -> int:
    try:
        return int(float(os.getenv(name, default)))
    except (TypeError, ValueError):
        return int(default)
