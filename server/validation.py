"""Validação do JSON enviado pelo agente e dos formulários do painel."""
import re
from datetime import date

from server.db import (
    HARDWARE_COLUMNS, MIN_PASSWORD_LENGTH, ROLES, TICKET_CATEGORIES, TICKET_PRIORITIES, TICKET_STATUSES,
)
from server.history import MANUAL_LABELS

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


DATE_FIELDS = {"data_compra", "garantia_venc"}
MAX_MANUAL_TEXT = 200


def _parse_money(text: str) -> float:
    if "," in text:  # formato brasileiro: 1.234,56
        text = text.replace(".", "").replace(",", ".")
    return float(text)


def validate_manual_fields(form) -> dict:
    """Valida o formulário de dados administrativos. Campo vazio vira None (apaga o valor)."""
    errors: list[str] = []
    clean: dict = {}
    for field, label in MANUAL_LABELS.items():
        value = (form.get(field) or "").strip()
        if not value:
            clean[field] = None
        elif len(value) > MAX_MANUAL_TEXT:
            errors.append(f"{label}: use até {MAX_MANUAL_TEXT} caracteres.")
        elif field in DATE_FIELDS:
            try:
                date.fromisoformat(value)
            except ValueError:
                errors.append(f"{label}: informe uma data válida.")
            else:
                clean[field] = value
        elif field == "custo":
            try:
                amount = _parse_money(value)
            except ValueError:
                errors.append(f"{label}: informe um valor numérico, como 4500,00.")
            else:
                if amount < 0:
                    errors.append(f"{label}: o valor não pode ser negativo.")
                else:
                    clean[field] = round(amount, 2)
        else:
            clean[field] = value
    if errors:
        raise ValidationError(errors)
    return clean


def _text(form, field: str, label: str, errors: list, *, required: bool = False, minimum: int = 0, maximum: int = 200):
    value = (form.get(field) or "").strip()
    if required and not value:
        errors.append(f"{label}: campo obrigatório.")
    elif value and len(value) < minimum:
        errors.append(f"{label}: use pelo menos {minimum} caracteres.")
    elif len(value) > maximum:
        errors.append(f"{label}: use até {maximum} caracteres.")
    return value


def validate_ticket_form(form) -> dict:
    """Valida a abertura de ticket (formulário do painel ou JSON da API)."""
    errors: list[str] = []
    clean = {
        "title": _text(form, "title", "Título", errors, required=True, minimum=3, maximum=150),
        "description": _text(form, "description", "Descrição", errors, required=True, maximum=5000),
        "requester": _text(form, "requester", "Solicitante", errors, maximum=100) or None,
        "technician": _text(form, "technician", "Técnico", errors, maximum=100) or None,
        "asset_hostname": _text(form, "asset_hostname", "Device", errors, maximum=255) or None,
        "category": (form.get("category") or "Outro").strip(),
        "priority": (form.get("priority") or "Média").strip(),
    }
    if clean["category"] not in TICKET_CATEGORIES:
        errors.append("Categoria inválida.")
    if clean["priority"] not in TICKET_PRIORITIES:
        errors.append("Prioridade inválida.")
    if errors:
        raise ValidationError(errors)
    return clean


def validate_ticket_update(form) -> dict:
    """Valida a atualização de um ticket: comentário e/ou mudança de status, prioridade e técnico.

    O autor não vem do formulário: é sempre o usuário logado.
    """
    errors: list[str] = []
    clean = {
        "message": _text(form, "message", "Comentário", errors, maximum=5000),
        "internal": form.get("internal") in ("1", "on", "true"),
        # Sem o campo no formulário, o valor atual é mantido (None = não alterar)
        "technician": _text(form, "technician", "Técnico", errors, maximum=100) if "technician" in form else None,
        "asset_hostname": _text(form, "asset_hostname", "Device", errors, maximum=255)
        if "asset_hostname" in form else None,
        "status": (form.get("status") or "").strip(),
        "priority": (form.get("priority") or "").strip(),
    }
    if clean["status"] and clean["status"] not in TICKET_STATUSES:
        errors.append("Status inválido.")
    if clean["priority"] and clean["priority"] not in TICKET_PRIORITIES:
        errors.append("Prioridade inválida.")
    if errors:
        raise ValidationError(errors)
    return clean


USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,49}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_user_form(form) -> dict:
    """Cadastro de usuário pelo suporte."""
    errors: list[str] = []
    username = (form.get("username") or "").strip().lower()
    if not USERNAME_RE.match(username):
        errors.append("Usuário: use de 3 a 50 caracteres, só letras minúsculas, números, ponto, hífen ou _.")
    clean = {
        "username": username,
        "name": _text(form, "name", "Nome", errors, required=True, minimum=2, maximum=100),
        "email": _text(form, "email", "E-mail", errors, maximum=200) or None,
        "role": (form.get("role") or "").strip(),
        "password": form.get("password") or "",
    }
    if clean["email"] and not EMAIL_RE.match(clean["email"]):
        errors.append("E-mail: informe um endereço válido.")
    if clean["role"] not in ROLES:
        errors.append("Perfil inválido.")
    if len(clean["password"]) < MIN_PASSWORD_LENGTH:
        errors.append(f"Senha: use pelo menos {MIN_PASSWORD_LENGTH} caracteres.")
    if errors:
        raise ValidationError(errors)
    return clean


def validate_password_change(form) -> str:
    """Troca de senha: confirmação igual e tamanho mínimo. Devolve a senha nova."""
    new, confirm = form.get("new_password") or "", form.get("confirm_password") or ""
    errors = []
    if len(new) < MIN_PASSWORD_LENGTH:
        errors.append(f"A senha nova precisa de pelo menos {MIN_PASSWORD_LENGTH} caracteres.")
    if new != confirm:
        errors.append("A confirmação não é igual à senha nova.")
    if errors:
        raise ValidationError(errors)
    return new
