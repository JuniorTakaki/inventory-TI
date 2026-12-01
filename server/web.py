"""Painel web do inventário, servido pela mesma aplicação Flask da API."""
import hmac
import secrets
import time
from datetime import datetime, timezone
from functools import wraps
from urllib.parse import urlparse

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for

from server import db
from server.history import CATEGORY_LABELS
from server.validation import (
    ValidationError, validate_manual_fields, validate_ticket_form, validate_ticket_update,
)

MAX_LOGIN_FAILURES = 5
LOCK_SECONDS = 600
STALE_DAYS = 7
DISK_ALERT_PERCENT = 90

# Cor do selo para status de ativo, status de ticket e prioridade
BADGE_CLASSES = {
    "Em uso": "ok",
    "Em manutenção": "warn",
    "Em estoque": "info",
    "Danificado": "danger",
    "Descartado": "muted",
    "Aberto": "info",
    "Em andamento": "accent",
    "Aguardando": "warn",
    "Resolvido": "ok",
    "Fechado": "muted",
    "Baixa": "muted",
    "Média": "info",
    "Alta": "warn",
    "Crítica": "danger",
}


def parse_iso(value) -> datetime | None:
    """Lê datas ISO. Datas sem fuso (versão antiga do agente) são tratadas como hora local."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc)


def time_ago(value) -> str:
    moment = parse_iso(value)
    if moment is None:
        return "nunca"
    seconds = max((datetime.now(timezone.utc) - moment).total_seconds(), 0)
    if seconds < 60:
        return "agora"
    if seconds < 3600:
        return f"há {int(seconds // 60)} min"
    if seconds < 86400:
        return f"há {int(seconds // 3600)} h"
    days = int(seconds // 86400)
    return "há 1 dia" if days == 1 else f"há {days} dias"


def format_datetime(value) -> str:
    moment = parse_iso(value)
    return moment.astimezone().strftime("%d/%m/%Y %H:%M") if moment else "N/A"


def is_stale(value) -> bool:
    moment = parse_iso(value)
    return moment is None or (datetime.now(timezone.utc) - moment).days >= STALE_DAYS


def bar_class(percent) -> str:
    """Classe CSS da barra de uso, em passos de 5% (a CSP bloqueia estilo inline)."""
    if not isinstance(percent, (int, float)):
        return "bar-0"
    return f"bar-{min(max(int(percent // 5) * 5, 0), 100)}"


def safe_next(target: str | None) -> str:
    """Só aceita redirecionar para caminhos do próprio site (evita open redirect)."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        if not urlparse(target).netloc:
            return target
    return url_for("web.dashboard")


def initials(name) -> str:
    """Iniciais para o avatar do técnico (ex.: 'Armando Takaki' -> 'AT')."""
    parts = [p for p in str(name or "").replace(".", " ").split() if p]
    if not parts:
        return "?"
    return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else "")).upper()


def compute_stats(rows: list[dict], open_tickets: int = 0) -> dict:
    return {
        "open_tickets": open_tickets,
        "total": len(rows),
        "maintenance": sum(1 for r in rows if r["status"] == "Em manutenção"),
        "disk_alert": sum(1 for r in rows if (r["max_disk_percent"] or 0) >= DISK_ALERT_PERCENT),
        "stale": sum(1 for r in rows if is_stale(r["last_updated"])),
    }


def create_web_blueprint(db_path, password: str) -> Blueprint:
    bp = Blueprint("web", __name__)
    # Tentativas de login por IP. Fica em memória: zera ao reiniciar e vale por processo.
    failures: dict[str, list[float]] = {}

    def is_locked(ip: str) -> bool:
        now = time.monotonic()
        recent = [t for t in failures.get(ip, []) if now - t < LOCK_SECONDS]
        failures[ip] = recent
        return len(recent) >= MAX_LOGIN_FAILURES

    def csrf_token() -> str:
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return session["csrf"]

    def check_csrf() -> None:
        sent = request.form.get("csrf_token", "")
        expected = session.get("csrf", "")
        if not sent or not expected or not hmac.compare_digest(sent, expected):
            abort(400, description="Formulário expirado. Recarregue a página e tente de novo.")

    def login_required(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if not session.get("auth"):
                target = request.full_path if request.query_string else request.path
                return redirect(url_for("web.login", next=target))
            return view(*args, **kwargs)

        return wrapper

    @bp.app_context_processor
    def inject_helpers():
        return {
            "csrf_token": csrf_token,
            "tech_name": session.get("tech_name", ""),
            "status_class": lambda value: BADGE_CLASSES.get(value, "muted"),
            "category_labels": CATEGORY_LABELS,
        }

    def remember_name(name: str) -> None:
        if name:
            session["tech_name"] = name[:100]

    bp.add_app_template_filter(time_ago, "time_ago")
    bp.add_app_template_filter(format_datetime, "datetime_br")
    bp.add_app_template_filter(bar_class, "bar_class")
    bp.add_app_template_filter(is_stale, "is_stale")
    bp.add_app_template_filter(db.ticket_key, "ticket_key")
    bp.add_app_template_filter(initials, "initials")

    @bp.route("/login", methods=["GET", "POST"])
    def login():
        if session.get("auth"):
            return redirect(url_for("web.dashboard"))
        if request.method == "GET":
            return render_template("login.html")

        check_csrf()
        ip = request.remote_addr or "desconhecido"
        if is_locked(ip):
            return render_template("login.html", error="Muitas tentativas. Aguarde alguns minutos."), 429
        if hmac.compare_digest(request.form.get("password", "").encode(), password.encode()):
            failures.pop(ip, None)
            session.clear()  # nova sessão a cada login
            session.permanent = True
            session["auth"] = True
            return redirect(safe_next(request.args.get("next")))
        failures.setdefault(ip, []).append(time.monotonic())
        return render_template("login.html", error="Senha incorreta."), 401

    @bp.post("/logout")
    @login_required
    def logout():
        check_csrf()
        session.clear()
        return redirect(url_for("web.login"))

    @bp.get("/")
    @login_required
    def dashboard():
        search = request.args.get("q", "").strip()[:100]
        status = request.args.get("status", "")
        if status not in db.STATUS_OPTIONS:
            status = ""
        all_rows = db.dashboard_rows(db_path)
        rows = db.dashboard_rows(db_path, search, status) if (search or status) else all_rows
        open_counts = db.open_ticket_counts(db_path)
        open_total = len(db.list_tickets(db_path, scope="abertos"))
        return render_template(
            "dashboard.html", rows=rows, stats=compute_stats(all_rows, open_total), search=search,
            status=status, status_options=db.STATUS_OPTIONS, disk_alert=DISK_ALERT_PERCENT,
            open_counts=open_counts,
        )

    @bp.get("/ativos/<hostname>")
    @login_required
    def asset_detail(hostname):
        asset = db.get_asset(db_path, hostname)
        if asset is None:
            abort(404, description="Ativo não encontrado.")
        history = db.get_asset_history(db_path, hostname)
        return render_template(
            "asset.html", asset=asset, logs=db.get_maintenance_logs(db_path, hostname),
            status_options=db.STATUS_OPTIONS, disk_alert=DISK_ALERT_PERCENT,
            tickets=db.list_tickets(db_path, scope="todos", hostname=hostname),
            history=history,
            history_categories=sorted({e["category"] for e in history}, key=list(CATEGORY_LABELS).index),
        )

    @bp.post("/ativos/<hostname>/status")
    @login_required
    def update_status(hostname):
        check_csrf()
        try:
            db.update_status(
                db_path, hostname, request.form.get("status", ""),
                request.form.get("description", "").strip()[:2000],
                request.form.get("technician", "").strip()[:100],
            )
        except ValueError as exc:
            flash(str(exc), "error")
        except LookupError:
            abort(404, description="Ativo não encontrado.")
        else:
            remember_name(request.form.get("technician", "").strip())
            flash("Status salvo.", "success")
        return redirect(url_for("web.asset_detail", hostname=hostname) + "#manutencao")

    @bp.post("/ativos/<hostname>/dados")
    @login_required
    def update_manual(hostname):
        check_csrf()
        try:
            fields = validate_manual_fields(request.form)
            db.update_manual_fields(db_path, hostname, fields, source=session.get("tech_name") or "painel")
        except ValidationError as exc:
            for message in exc.errors:
                flash(message, "error")
        except LookupError:
            abort(404, description="Ativo não encontrado.")
        else:
            flash("Dados administrativos salvos.", "success")
        return redirect(url_for("web.asset_detail", hostname=hostname) + "#administrativo")

    # ------------------------------------------------------------ tickets
    @bp.get("/tickets")
    @login_required
    def tickets():
        scope = request.args.get("status", "abertos")
        if scope not in ("abertos", "encerrados", "todos", *db.TICKET_STATUSES):
            scope = "abertos"
        priority = request.args.get("priority", "")
        if priority not in db.TICKET_PRIORITIES:
            priority = ""
        search = request.args.get("q", "").strip()[:100]
        found = db.list_tickets(db_path, scope=scope, priority=priority, search=search)
        # Agrupa por status, na ordem do fluxo (como o board do Linear)
        groups = [(status, [t for t in found if t["status"] == status]) for status in db.TICKET_STATUSES]
        return render_template(
            "tickets.html", groups=[g for g in groups if g[1]], total=len(found),
            scope=scope, priority=priority, search=search,
            statuses=db.TICKET_STATUSES, priorities=db.TICKET_PRIORITIES,
        )

    @bp.route("/tickets/novo", methods=["GET", "POST"])
    @login_required
    def new_ticket():
        form = request.form if request.method == "POST" else {
            "asset_hostname": request.args.get("hostname", ""), "priority": "Média", "category": "Hardware",
            "technician": session.get("tech_name", ""),
        }
        if request.method == "POST":
            check_csrf()
            try:
                data = validate_ticket_form(request.form)
                author = data["technician"] or session.get("tech_name") or "painel"
                ticket_id = db.create_ticket(db_path, author=author, **data)
            except ValidationError as exc:
                for message in exc.errors:
                    flash(message, "error")
            except LookupError as exc:
                flash(str(exc), "error")
            else:
                remember_name(data["technician"] or "")
                flash(f"{db.ticket_key(ticket_id)} aberto.", "success")
                return redirect(url_for("web.ticket_detail", ticket_id=ticket_id))
        return render_template(
            "ticket_new.html", form=form, assets=db.list_assets(db_path),
            categories=db.TICKET_CATEGORIES, priorities=db.TICKET_PRIORITIES,
        ), 400 if request.method == "POST" else 200

    @bp.get("/tickets/<int:ticket_id>")
    @login_required
    def ticket_detail(ticket_id):
        ticket = db.get_ticket(db_path, ticket_id)
        if ticket is None:
            abort(404, description="Ticket não encontrado.")
        return render_template(
            "ticket.html", ticket=ticket, statuses=db.TICKET_STATUSES, priorities=db.TICKET_PRIORITIES,
            closed_statuses=db.TICKET_CLOSED_STATUSES,
        )

    @bp.post("/tickets/<int:ticket_id>/atualizar")
    @login_required
    def update_ticket(ticket_id):
        check_csrf()
        form = request.form.to_dict()
        if not form.get("author", "").strip():  # quem já se identificou não precisa repetir o nome
            form["author"] = session.get("tech_name", "")
        try:
            data = validate_ticket_update(form)
            db.update_ticket(db_path, ticket_id, **data)
        except ValidationError as exc:
            for message in exc.errors:
                flash(message, "error")
        except ValueError as exc:
            flash(str(exc), "error")
        except LookupError:
            abort(404, description="Ticket não encontrado.")
        else:
            remember_name(data["author"])
            flash("Ticket atualizado.", "success")
        return redirect(url_for("web.ticket_detail", ticket_id=ticket_id) + "#atualizar")

    return bp
