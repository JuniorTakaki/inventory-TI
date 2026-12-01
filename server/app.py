"""API Flask do inventário.

Rodar em desenvolvimento:  python -m server
Rodar em produção:         gunicorn "server.app:create_app()"
"""
import hmac
import logging
from functools import wraps

from flask import Flask, jsonify, request
from werkzeug.exceptions import HTTPException

from server import db
from server.config import Settings, load_settings
from server.validation import ValidationError, validate_inventory

logger = logging.getLogger("inventory.api")


def create_app(settings: Settings | None = None) -> Flask:
    settings = settings or load_settings()
    if not settings.api_token:
        raise RuntimeError(
            "INVENTORY_API_TOKEN não configurado. Defina um token no .env antes de subir a API."
        )

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = settings.max_payload_mb * 1024 * 1024
    db.init_db(settings.db_path)
    db_path = settings.db_path
    expected_token = settings.api_token.encode()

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
        return jsonify(asset)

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
        return jsonify(status="error", message=exc.description), exc.code

    @app.errorhandler(Exception)
    def handle_unexpected(exc):
        # O detalhe vai para o log; o cliente recebe só uma mensagem genérica.
        logger.exception("Erro inesperado em %s", request.path)
        return jsonify(status="error", message="Erro interno do servidor."), 500

    return app
