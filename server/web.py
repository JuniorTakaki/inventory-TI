"""Painel web do inventário, servido pela mesma aplicação Flask da API."""
import hmac
import secrets
import time
from datetime import datetime, timezone
from functools import wraps
from urllib.parse import urlparse

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for

from server import db
from server.history import CATEGORY_LABELS
from server.validation import (
    ValidationError, validate_manual_fields, validate_password_change, validate_ticket_form,
    validate_ticket_update, validate_user_form,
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


def safe_next(target: str | None, default: str | None = None) -> str:
    """Só aceita redirecionar para caminhos do próprio site (evita open redirect)."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        if not urlparse(target).netloc:
            return target
    return default or url_for("web.dashboard")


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


def create_web_blueprint(db_path) -> Blueprint:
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

    def home_for(user) -> str:
        return url_for("web.dashboard") if user and user["role"] == "suporte" else url_for("web.portal")

    @bp.before_app_request
    def load_user():
        g.user = None
        user_id = session.get("user_id")
        if user_id is not None:
            user = db.get_user(db_path, user_id)
            if user is None or not user["active"]:  # usuário desativado perde a sessão na hora
                session.clear()
            else:
                g.user = user

    def login_required(role: str | None = None):
        def decorator(view):
            @wraps(view)
            def wrapper(*args, **kwargs):
                if g.user is None:
                    target = request.full_path if request.query_string else request.path
                    return redirect(url_for("web.login", next=target))
                if role and g.user["role"] != role:
                    if request.method == "GET":
                        return redirect(home_for(g.user))
                    abort(403, description="Seu perfil não tem acesso a esta ação.")
                return view(*args, **kwargs)

            return wrapper

        return decorator

    support_required = login_required("suporte")
    user_required = login_required("usuario")
    any_user = login_required()

    @bp.app_context_processor
    def inject_helpers():
        return {
            "csrf_token": csrf_token,
            "current_user": g.get("user"),
            "status_class": lambda value: BADGE_CLASSES.get(value, "muted"),
            "category_labels": CATEGORY_LABELS,
            "roles": db.ROLES,
        }

    bp.add_app_template_filter(time_ago, "time_ago")
    bp.add_app_template_filter(format_datetime, "datetime_br")
    bp.add_app_template_filter(bar_class, "bar_class")
    bp.add_app_template_filter(is_stale, "is_stale")
    bp.add_app_template_filter(db.ticket_key, "ticket_key")
    bp.add_app_template_filter(initials, "initials")

    # ------------------------------------------------------------ autenticação
    @bp.route("/login", methods=["GET", "POST"])
    def login():
        if g.user:
            return redirect(home_for(g.user))
        no_support = not db.has_active_support(db_path)
        if request.method == "GET":
            return render_template("login.html", no_support=no_support)

        check_csrf()
        ip = request.remote_addr or "desconhecido"
        username = request.form.get("username", "").strip().lower()[:50]
        if is_locked(ip):
            return render_template("login.html", error="Muitas tentativas. Aguarde alguns minutos.",
                                   username=username), 429
        user = db.authenticate(db_path, username, request.form.get("password", ""))
        if user is None:
            failures.setdefault(ip, []).append(time.monotonic())
            return render_template("login.html", error="Usuário ou senha incorretos.", username=username,
                                   no_support=no_support), 401
        failures.pop(ip, None)
        session.clear()  # nova sessão a cada login (evita fixação de sessão)
        session.permanent = True
        session["user_id"] = user["id"]
        target = request.args.get("next")
        if user["role"] != "suporte" and not (target or "").startswith("/portal"):
            target = None  # usuário comum só volta para páginas do portal
        return redirect(safe_next(target, home_for(user)))

    @bp.post("/logout")
    @any_user
    def logout():
        check_csrf()
        session.clear()
        return redirect(url_for("web.login"))

    @bp.route("/conta", methods=["GET", "POST"])
    @any_user
    def account():
        if request.method == "POST":
            check_csrf()
            if not db.check_password(db_path, g.user["id"], request.form.get("current_password", "")):
                flash("A senha atual está incorreta.", "error")
            else:
                try:
                    db.set_password(db_path, g.user["id"], validate_password_change(request.form))
                except ValidationError as exc:
                    for message in exc.errors:
                        flash(message, "error")
                else:
                    flash("Senha alterada.", "success")
                    return redirect(url_for("web.account"))
        return render_template("account.html")

    # ------------------------------------------------------------ ativos (suporte)
    @bp.get("/")
    @any_user
    def dashboard():
        if g.user["role"] != "suporte":
            return redirect(url_for("web.portal"))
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
    @support_required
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
    @support_required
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
            flash("Status salvo.", "success")
        return redirect(url_for("web.asset_detail", hostname=hostname) + "#manutencao")

    @bp.post("/ativos/<hostname>/dados")
    @support_required
    def update_manual(hostname):
        check_csrf()
        try:
            fields = validate_manual_fields(request.form)
            db.update_manual_fields(db_path, hostname, fields, source=g.user["name"])
        except ValidationError as exc:
            for message in exc.errors:
                flash(message, "error")
        except LookupError:
            abort(404, description="Ativo não encontrado.")
        else:
            flash("Dados administrativos salvos.", "success")
        return redirect(url_for("web.asset_detail", hostname=hostname) + "#administrativo")

    # ------------------------------------------------------------ tickets (suporte)
    @bp.get("/tickets")
    @support_required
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
            "tickets.html", groups=[grp for grp in groups if grp[1]], total=len(found),
            scope=scope, priority=priority, search=search,
            statuses=db.TICKET_STATUSES, priorities=db.TICKET_PRIORITIES,
        )

    @bp.route("/tickets/novo", methods=["GET", "POST"])
    @support_required
    def new_ticket():
        form = request.form if request.method == "POST" else {
            "asset_hostname": request.args.get("hostname", ""), "priority": "Média", "category": "Hardware",
            "technician": g.user["name"],
        }
        if request.method == "POST":
            check_csrf()
            try:
                data = validate_ticket_form(request.form)
                ticket_id = db.create_ticket(db_path, author=g.user["name"], **data)
            except ValidationError as exc:
                for message in exc.errors:
                    flash(message, "error")
            except LookupError as exc:
                flash(str(exc), "error")
            else:
                flash(f"{db.ticket_key(ticket_id)} aberto.", "success")
                return redirect(url_for("web.ticket_detail", ticket_id=ticket_id))
        return render_template(
            "ticket_new.html", form=form, assets=db.list_assets(db_path),
            categories=db.TICKET_CATEGORIES, priorities=db.TICKET_PRIORITIES,
        ), 400 if request.method == "POST" else 200

    @bp.get("/tickets/<int:ticket_id>")
    @support_required
    def ticket_detail(ticket_id):
        ticket = db.get_ticket(db_path, ticket_id)
        if ticket is None:
            abort(404, description="Ticket não encontrado.")
        requester = db.get_user(db_path, ticket["requester_user_id"]) if ticket["requester_user_id"] else None
        requester_devices = db.user_devices(db_path, requester) if requester else []
        return render_template(
            "ticket.html", ticket=ticket, statuses=db.TICKET_STATUSES, priorities=db.TICKET_PRIORITIES,
            closed_statuses=db.TICKET_CLOSED_STATUSES, requester_user=requester,
            assets=db.list_assets(db_path), requester_devices={d["hostname"] for d in requester_devices},
        )

    @bp.post("/tickets/<int:ticket_id>/atualizar")
    @support_required
    def update_ticket(ticket_id):
        check_csrf()
        try:
            data = validate_ticket_update(request.form)
            db.update_ticket(db_path, ticket_id, author=g.user["name"], **data)
        except ValidationError as exc:
            for message in exc.errors:
                flash(message, "error")
        except ValueError as exc:
            flash(str(exc), "error")
        except LookupError:
            abort(404, description="Ticket não encontrado.")
        else:
            flash("Ticket atualizado.", "success")
        return redirect(url_for("web.ticket_detail", ticket_id=ticket_id) + "#atividade")

    # ------------------------------------------------------------ usuários (suporte)
    @bp.route("/usuarios", methods=["GET", "POST"])
    @support_required
    def users():
        form = {"role": "usuario"}
        if request.method == "POST":
            check_csrf()
            form = request.form
            try:
                data = validate_user_form(request.form)
                db.create_user(db_path, **data)
            except ValidationError as exc:
                for message in exc.errors:
                    flash(message, "error")
            except ValueError as exc:
                flash(str(exc), "error")
            else:
                flash(f"Usuário {data['username']} criado. Passe a senha inicial para a pessoa trocar no "
                      "primeiro acesso.", "success")
                return redirect(url_for("web.users"))
        return render_template("users.html", users=db.list_users(db_path), form=form), \
            400 if request.method == "POST" else 200

    @bp.post("/usuarios/<int:user_id>/ativo")
    @support_required
    def toggle_user(user_id):
        check_csrf()
        if user_id == g.user["id"]:
            flash("Você não pode desativar o próprio usuário.", "error")
            return redirect(url_for("web.users"))
        user = db.get_user(db_path, user_id)
        if user is None:
            abort(404, description="Usuário não encontrado.")
        db.set_user_active(db_path, user_id, not user["active"])
        flash(f"Usuário {user['username']} {'desativado' if user['active'] else 'reativado'}.", "success")
        return redirect(url_for("web.users"))

    @bp.post("/usuarios/<int:user_id>/senha")
    @support_required
    def reset_password(user_id):
        check_csrf()
        try:
            db.set_password(db_path, user_id, request.form.get("password", ""))
        except ValueError as exc:
            flash(str(exc), "error")
        except LookupError:
            abort(404, description="Usuário não encontrado.")
        else:
            flash("Senha redefinida.", "success")
        return redirect(url_for("web.users"))

    # ------------------------------------------------------------ portal do usuário comum
    def own_ticket(ticket_id: int) -> dict:
        ticket = db.get_ticket(db_path, ticket_id, include_internal=False)
        # Ticket de outra pessoa responde 404, para não revelar que ele existe
        if ticket is None or ticket["requester_user_id"] != g.user["id"]:
            abort(404, description="Chamado não encontrado.")
        return ticket

    @bp.get("/portal")
    @user_required
    def portal():
        scope = "encerrados" if request.args.get("status") == "encerrados" else "abertos"
        mine = db.list_tickets(db_path, scope=scope, requester_user_id=g.user["id"])
        open_count = len(db.list_tickets(db_path, scope="abertos", requester_user_id=g.user["id"]))
        return render_template("portal.html", tickets=mine, scope=scope, open_count=open_count)

    @bp.route("/portal/novo", methods=["GET", "POST"])
    @user_required
    def portal_new():
        devices = db.user_devices(db_path, g.user)
        form = request.form if request.method == "POST" else {
            "category": "Hardware", "priority": "Média",
            "asset_hostname": devices[0]["hostname"] if len(devices) == 1 else "",
        }
        if request.method == "POST":
            check_csrf()
            payload = request.form.to_dict()
            payload.pop("technician", None)  # o usuário não escolhe técnico
            payload["requester"] = g.user["name"]
            if payload.get("asset_hostname") not in {d["hostname"] for d in devices}:
                payload["asset_hostname"] = ""  # só pode vincular um device que é dele
            try:
                data = validate_ticket_form(payload)
                ticket_id = db.create_ticket(db_path, author=g.user["name"], requester_user_id=g.user["id"], **data)
            except ValidationError as exc:
                for message in exc.errors:
                    flash(message, "error")
            else:
                flash(f"Chamado {db.ticket_key(ticket_id)} aberto. O suporte vai responder por aqui.", "success")
                return redirect(url_for("web.portal_ticket", ticket_id=ticket_id))
        return render_template(
            "portal_new.html", form=form, devices=devices,
            categories=db.TICKET_CATEGORIES, priorities=db.TICKET_PRIORITIES,
        ), 400 if request.method == "POST" else 200

    @bp.get("/portal/chamados/<int:ticket_id>")
    @user_required
    def portal_ticket(ticket_id):
        return render_template("portal_ticket.html", ticket=own_ticket(ticket_id),
                               closed_statuses=db.TICKET_CLOSED_STATUSES)

    @bp.post("/portal/chamados/<int:ticket_id>/responder")
    @user_required
    def portal_reply(ticket_id):
        check_csrf()
        ticket = own_ticket(ticket_id)
        message = request.form.get("message", "").strip()[:5000]
        reopen = request.form.get("reopen") == "1" and ticket["status"] in db.TICKET_CLOSED_STATUSES
        if not message:
            flash("Escreva uma mensagem.", "error")
        else:
            db.update_ticket(db_path, ticket_id, author=g.user["name"], message=message,
                             status="Aberto" if reopen else "")
            flash("Chamado reaberto e mensagem enviada." if reopen else "Mensagem enviada.", "success")
        return redirect(url_for("web.portal_ticket", ticket_id=ticket_id) + "#responder")

    return bp
