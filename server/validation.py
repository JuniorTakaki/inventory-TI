"""Validação do JSON enviado pelo agente antes de chegar ao banco."""
import re

from server.db import HARDWARE_COLUMNS

HOSTNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
INT_FIELDS = {"cpu_cores_physical", "cpu_cores_logical"}
FLOAT_FIELDS = {"ram_total_gb"}
LIST_FIELDS = {"disks", "installed_software", "monitors"}
MAX_TEXT = 2000
MAX_LIST_ITEMS = 5000


class ValidationError(ValueError):
    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


def validate_inventory(payload) -> dict:
    """Retorna só os campos conhecidos e válidos. Campos desconhecidos são ignorados."""
    if not isinstance(payload, dict):
        raise ValidationError(["O corpo da requisição deve ser um objeto JSON."])

    errors: list[str] = []
    clean: dict = {}

    hostname = payload.get("hostname")
    if not isinstance(hostname, str) or not HOSTNAME_RE.match(hostname):
        errors.append("hostname ausente ou inválido.")
    else:
        clean["hostname"] = hostname

    for field in HARDWARE_COLUMNS:
        value = payload.get(field)
        if value is None:
            continue
        if field in INT_FIELDS:
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                errors.append(f"{field} deve ser um inteiro não negativo.")
                continue
        elif field in FLOAT_FIELDS:
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                errors.append(f"{field} deve ser um número não negativo.")
                continue
            value = float(value)
        elif field in LIST_FIELDS:
            if not isinstance(value, list) or len(value) > MAX_LIST_ITEMS:
                errors.append(f"{field} deve ser uma lista com até {MAX_LIST_ITEMS} itens.")
                continue
        elif not isinstance(value, str) or len(value) > MAX_TEXT:
            errors.append(f"{field} deve ser um texto com até {MAX_TEXT} caracteres.")
            continue
        clean[field] = value

    if errors:
        raise ValidationError(errors)
    return clean
