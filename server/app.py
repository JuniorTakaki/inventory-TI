"""API Flask do inventário.

Rodar em desenvolvimento:  python -m server
Rodar em produção:         gunicorn "server.app:create_app()"
"""
import hashlib
import hmac
import logging
from datetime import timedelta
from functools import wraps

from flask import Flask, jsonify, render_template, request
from werkzeug.exceptions import HTTPException

from server import db
from server.config import Settings, load_settings
from server.validation import ValidationError, validate_inventory, validate_ticket_form
from server.web import create_web_blueprint

logger = logging.getLogger("inventory.api")

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "same-origin",
}


def _wants_json() -> bool:
    return request.path.startswith("/api/") or request.path == "/health"


def create_app(settings: Settings | None = None) -> Flask:
    settings = settings or load_settings()
    if not settings.api_token:
        raise RuntimeError(
            "INVENTORY_API_TOKEN não configurado. Defina um token no .env antes de subir a API."
        )

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    app = Flask(__name__)
    # Sem INVENTORY_SECRET_KEY, a chave da sessão é derivada do token: igual em todos os workers do gunicorn.
    app.secret_key = settings.secret_key or hashlib.sha256(f"session:{settings.api_token}".encode()).hexdigest()
    app.config.update(
        MAX_CONTENT_LENGTH=settings.max_payload_mb * 1024 * 1024,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=settings.cookie_secure,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
    )
    db.init_db(settings.db_path)
    db_path = settings.db_path
    expected_token = settings.api_token.encode()

    if settings.web_password and not db.has_active_support(db_path):
        # Sem nenhum suporte ativo (primeiro acesso, ou só usuários comuns cadastrados): cria o suporte
        # inicial com a senha do .env, para ninguém ficar trancado fora do painel.
        try:
            db.create_user(db_path, username=settings.admin_user, name="Administrador",
                           password=settings.web_password, role="suporte")
        except ValueError as exc:
            logger.error("Não foi possível criar o suporte inicial '%s': %s Ajuste INVENTORY_WEB_PASSWORD no .env "
                         "e reinicie o servidor.", settings.admin_user, exc)
        else:
            logger.warning("Usuário de suporte '%s' criado com a senha de INVENTORY_WEB_PASSWORD. "
                           "Troque a senha em Minha conta.", settings.admin_user)
    if db.count_users(db_path) > 0:
        app.register_blueprint(create_web_blueprint(db_path))
    else:
        logger.warning("Nenhum usuário e INVENTORY_WEB_PASSWORD não definido: painel desligado, só a API responde.")

    @app.after_request
    def add_security_headers(response):
        for header, value in SECURITY_HEADERS.items():
            response.headers.setdefault(header, value)
        return response

    def require_token(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            scheme, _, token = request.headers.get("Authorization", "").partition(" ")
            # compare_digest evita ataques de tempo na comparação do token
            if scheme.lower() != "bearer" or not hmac.compare_digest(token.encode(), expected_token):
                logger.warning("Requisição sem token válido de %s em %s", request.remote_addr, request.path)
                return jsonify(status="error", message="Não autorizado."), 401
            return view(*args, **kwargs)

        return wrapper

    @app.get("/health")
    def health():
        with db.connect(db_path) as conn:
            conn.execute("SELECT 1")
        return jsonify(status="ok")

    @app.post("/api/inventory")
    @require_token
    def receive_inventory():
        try:
            data = validate_inventory(request.get_json(silent=True))
        except ValidationError as exc:
            return jsonify(status="error", message="Dados inválidos.", errors=exc.errors), 400

        created = db.upsert_inventory(db_path, data)
        logger.info("Inventário %s: %s", "criado" if created else "atualizado", data["hostname"])
        return (
            jsonify(status="success", hostname=data["hostname"], created=created),
            201 if created else 200,
        )

    @app.get("/api/assets")
    @require_token
    def list_assets():
        return jsonify(assets=db.list_assets(db_path, request.args.get("q", "").strip()))

    @app.get("/api/assets/<hostname>")
    @require_token
    def get_asset(hostname):
        asset = db.get_asset(db_path, hostname)
        if asset is None:
            return jsonify(status="error", message="Ativo não encontrado."), 404
        asset["maintenance_logs"] = db.get_maintenance_logs(db_path, hostname)
        asset["tickets"] = db.list_tickets(db_path, scope="todos", hostname=hostname)
        asset["history"] = db.get_asset_history(db_path, hostname, limit=100)
        return jsonify(asset)

    @app.get("/api/tickets")
    @require_token
    def api_list_tickets():
        return jsonify(tickets=db.list_tickets(
            db_path, scope=request.args.get("status", "abertos"), hostname=request.args.get("hostname", ""),
        ))

    @app.post("/api/tickets")
    @require_token
    def api_create_ticket():
        """Permite abrir tickets por automação (ex.: n8n, alertas de monitoramento)."""
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(status="error", message="O corpo da requisição deve ser um objeto JSON."), 400
        payload = {k: v for k, v in payload.items() if isinstance(v, str)}
        if "hostname" in payload:
            payload.setdefault("asset_hostname", payload["hostname"])
        try:
            data = validate_ticket_form(payload)
            ticket_id = db.create_ticket(db_path, author="api", **data)
        except ValidationError as exc:
            return jsonify(status="error", message="Dados inválidos.", errors=exc.errors), 400
        except LookupError as exc:
            return jsonify(status="error", message=str(exc)), 404
        logger.info("Ticket #%s aberto pela API", ticket_id)
        return jsonify(status="success", id=ticket_id), 201

    @app.get("/api/support_status")
    @require_token
    def support_status():
        """Simulação de consulta de garantia (mock): seriais terminados em dígito par têm suporte."""
        serial = request.args.get("serial", "").strip()
        if not serial:
            return jsonify(status="error", message="Serial não informado."), 400
        has_support = serial[-1].isdigit() and int(serial[-1]) % 2 == 0
        message = "Este ativo ainda possui suporte." if has_support else "Este ativo não possui mais suporte."
        return jsonify(serial=serial, suporte=has_support, mensagem=message, simulado=True)

    @app.errorhandler(HTTPException)
    def handle_http_error(exc):
        if _wants_json():
            return jsonify(status="error", message=exc.description), exc.code
        message = exc.description if exc.code in (400, 404) else exc.name
        return render_template("error.html", code=exc.code, message=message), exc.code

    @app.errorhandler(Exception)
    def handle_unexpected(exc):
        # O detalhe vai para o log; o cliente recebe só uma mensagem genérica.
        logger.exception("Erro inesperado em %s", request.path)
        if _wants_json():
            return jsonify(status="error", message="Erro interno do servidor."), 500
        return render_template("error.html", code=500, message="Erro interno do servidor."), 500

    return app
