"""Acesso ao banco SQLite.

Este módulo é a única fonte do schema: a API, o painel e o relatório usam as
mesmas funções, então não existe uma tabela diferente para cada parte.
"""
import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from werkzeug.security import check_password_hash, generate_password_hash

from server.history import MANUAL_LABELS, detect_changes

logger = logging.getLogger(__name__)

# Campos coletados automaticamente pelo agente. São atualizados a cada coleta.
HARDWARE_COLUMNS = {
    "serial_number": "TEXT",
    "device_model": "TEXT",
    "os": "TEXT",
    "architecture": "TEXT",
    "cpu_model": "TEXT",
    "cpu_cores_physical": "INTEGER",
    "cpu_cores_logical": "INTEGER",
    "ram_total_gb": "REAL",
    "ram_slots": "TEXT",
    "mac_address": "TEXT",
    "ip_address": "TEXT",
    "logged_user": "TEXT",
    "disks": "TEXT",
    "storage_health": "TEXT",
    "gpu_info": "TEXT",
    "windows_update_status": "TEXT",
    "installed_software": "TEXT",
    "monitors": "TEXT",
    "last_updated": "TEXT",
}

# Campos guardados como JSON (listas).
JSON_COLUMNS = {"disks", "installed_software", "monitors"}

# Campos preenchidos pela equipe de TI. A coleta automática NUNCA sobrescreve estes.
MANUAL_COLUMNS = {
    "id_patrimonio": "TEXT",
    "fabricante": "TEXT",
    "data_compra": "TEXT",
    "fornecedor": "TEXT",
    "custo": "REAL",
    "garantia_venc": "TEXT",
    "local_fisico": "TEXT",
    "centro_custo": "TEXT",
    "usuario_designado": "TEXT",
    "departamento": "TEXT",
    "status": "TEXT DEFAULT 'Em uso'",
    "ultima_manutencao": "TEXT",
    "created_at": "TEXT",
}

STATUS_OPTIONS = ["Em uso", "Em manutenção", "Em estoque", "Danificado", "Descartado"]

SUMMARY_COLUMNS = (
    "hostname", "device_model", "status", "os", "ip_address",
    "usuario_designado", "logged_user", "last_updated",
)

TICKET_STATUSES = ["Aberto", "Em andamento", "Aguardando", "Resolvido", "Fechado"]
TICKET_OPEN_STATUSES = ("Aberto", "Em andamento", "Aguardando")
TICKET_CLOSED_STATUSES = ("Resolvido", "Fechado")
TICKET_PRIORITIES = ["Baixa", "Média", "Alta", "Crítica"]
TICKET_CATEGORIES = ["Hardware", "Software", "Rede", "Acesso e contas", "Periféricos", "Outro"]
TICKET_PREFIX = "TK"

# Perfis: "suporte" usa o painel completo; "usuario" só abre e acompanha os próprios chamados.
ROLES = {"suporte": "Suporte", "usuario": "Usuário"}


def ticket_key(ticket_id) -> str:
    """Identificador exibido do ticket, no estilo TK-12."""
    return f"{TICKET_PREFIX}-{ticket_id}"


MAINTENANCE_DDL = """
CREATE TABLE IF NOT EXISTS maintenance_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_hostname TEXT NOT NULL,
    maintenance_date TEXT NOT NULL,
    description TEXT NOT NULL,
    technician TEXT NOT NULL,
    FOREIGN KEY (asset_hostname) REFERENCES assets (hostname) ON DELETE CASCADE
)
"""

HISTORY_DDL = """
CREATE TABLE IF NOT EXISTS asset_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_hostname TEXT NOT NULL REFERENCES assets (hostname) ON DELETE CASCADE,
    changed_at TEXT NOT NULL,
    category TEXT NOT NULL,
    field TEXT,
    old_value TEXT,
    new_value TEXT,
    summary TEXT NOT NULL,
    source TEXT NOT NULL
)
"""

TICKETS_DDL = """
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    asset_hostname TEXT REFERENCES assets (hostname) ON DELETE SET NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    category TEXT NOT NULL,
    priority TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'Aberto',
    technician TEXT,
    requester TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    closed_at TEXT
)
"""

USERS_DDL = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    name TEXT NOT NULL,
    email TEXT,
    role TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    last_login TEXT
)
"""

TICKET_UPDATES_DDL = """
CREATE TABLE IF NOT EXISTS ticket_updates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id INTEGER NOT NULL REFERENCES tickets (id) ON DELETE CASCADE,
    created_at TEXT NOT NULL,
    author TEXT NOT NULL,
    kind TEXT NOT NULL,
    message TEXT NOT NULL
)
"""

INDEXES = (
    "CREATE INDEX IF NOT EXISTS idx_history_asset ON asset_history (asset_hostname, changed_at)",
    "CREATE INDEX IF NOT EXISTS idx_tickets_asset ON tickets (asset_hostname, status)",
    "CREATE INDEX IF NOT EXISTS idx_ticket_updates ON ticket_updates (ticket_id, created_at)",
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _assets_ddl() -> str:
    columns = ["hostname TEXT PRIMARY KEY"]
    columns += [f"{name} {kind}" for name, kind in {**HARDWARE_COLUMNS, **MANUAL_COLUMNS}.items()]
    return "CREATE TABLE IF NOT EXISTS assets (\n    " + ",\n    ".join(columns) + "\n)"


@contextmanager
def connect(db_path):
    """Abre uma conexão, faz commit no sucesso e rollback em caso de erro."""
    conn = sqlite3.connect(db_path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path) -> None:
    """Cria as tabelas e adiciona colunas que faltarem em bancos antigos (migração leve)."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with connect(db_path) as conn:
        conn.execute(_assets_ddl())
        for ddl in (MAINTENANCE_DDL, HISTORY_DDL, USERS_DDL, TICKETS_DDL, TICKET_UPDATES_DDL, *INDEXES):
            conn.execute(ddl)
        ticket_columns = {row["name"] for row in conn.execute("PRAGMA table_info(tickets)")}
        if "requester_user_id" not in ticket_columns:  # bancos criados antes do portal do usuário
            conn.execute("ALTER TABLE tickets ADD COLUMN requester_user_id INTEGER REFERENCES users (id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tickets_requester ON tickets (requester_user_id, status)")
        existing = {row["name"] for row in conn.execute("PRAGMA table_info(assets)")}
        for name, kind in {**HARDWARE_COLUMNS, **MANUAL_COLUMNS}.items():
            if name not in existing:
                # Nomes e tipos vêm das constantes acima, nunca de entrada do usuário.
                conn.execute(f"ALTER TABLE assets ADD COLUMN {name} {kind}")
                logger.info("Coluna adicionada ao banco existente: %s", name)


def _encode(column: str, value):
    if column in JSON_COLUMNS and value is not None:
        return json.dumps(value, ensure_ascii=False)
    return value


def decode_list(value) -> list:
    """Converte um campo de lista do banco em list.

    Aceita JSON (formato atual) e o formato antigo separado por "; ", para
    continuar lendo bancos criados pela versão anterior do projeto.
    """
    if value in (None, ""):
        return []
    if isinstance(value, list):
        return value
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        return [item.strip() for item in str(value).split(";") if item.strip()]
    return parsed if isinstance(parsed, list) else []


def _row_to_dict(row: sqlite3.Row) -> dict:
    data = dict(row)
    for column in JSON_COLUMNS & data.keys():
        data[column] = decode_list(data[column])
    return data


def upsert_inventory(db_path, data: dict) -> bool:
    """Grava a coleta de uma máquina. Retorna True se o ativo é novo.

    Usa INSERT ... ON CONFLICT DO UPDATE em vez de INSERT OR REPLACE: só os campos
    de hardware são atualizados, então status, patrimônio etc. editados no painel
    continuam intactos depois de uma nova coleta. Na mesma transação, compara com a
    coleta anterior e grava no histórico o que mudou.
    """
    hostname = data["hostname"]
    hardware = list(HARDWARE_COLUMNS)
    columns = ["hostname", *hardware, "created_at"]
    values = [hostname, *(_encode(c, data.get(c)) for c in hardware), _now()]
    placeholders = ", ".join("?" for _ in columns)
    updates = ", ".join(f"{c} = excluded.{c}" for c in hardware)
    # Colunas vêm das constantes do módulo; os valores vão como parâmetros (?).
    insert = f"INSERT INTO assets ({', '.join(columns)}) VALUES ({placeholders})"  # nosec B608
    sql = f"{insert} ON CONFLICT(hostname) DO UPDATE SET {updates}"  # nosec B608
    with connect(db_path) as conn:
        previous = conn.execute("SELECT * FROM assets WHERE hostname = ?", (hostname,)).fetchone()
        conn.execute(sql, values)
        if previous is None:
            add_history(conn, hostname, "cadastro", "Ativo cadastrado pela primeira coleta", source="agente")
        else:
            for category, field, old, new, summary in detect_changes(_row_to_dict(previous), data):
                add_history(conn, hostname, category, summary, field=field, old=old, new=new, source="agente")
    return previous is None


def add_history(conn, hostname: str, category: str, summary: str, *, field=None, old=None, new=None,
                source: str = "painel") -> None:
    """Grava um evento no histórico do ativo (usa a conexão/transação de quem chamou)."""
    conn.execute(
        "INSERT INTO asset_history (asset_hostname, changed_at, category, field, old_value, new_value, "
        "summary, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (hostname, _now(), category, field, old, new, summary, source),
    )


def get_asset_history(db_path, hostname: str, limit: int = 300) -> list[dict]:
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT changed_at, category, field, old_value, new_value, summary, source FROM asset_history "
            "WHERE asset_hostname = ? ORDER BY changed_at DESC, id DESC LIMIT ?",
            (hostname, limit),
        )
        events = [dict(row) for row in rows]
    for event in events:
        if event["field"] == "installed_software":  # listas completas para o painel expandir
            event["removed"] = decode_list(event["old_value"])
            event["added"] = decode_list(event["new_value"])
    return events


def list_assets(db_path, search: str = "") -> list[dict]:
    """Lista resumida dos ativos, com filtro opcional por parte do hostname."""
    sql = f"SELECT {', '.join(SUMMARY_COLUMNS)} FROM assets"  # nosec B608 - colunas constantes
    params: tuple = ()
    if search:
        sql += " WHERE hostname LIKE ?"
        params = (f"%{search}%",)
    sql += " ORDER BY hostname"
    with connect(db_path) as conn:
        return [dict(row) for row in conn.execute(sql, params)]


MANUAL_EDITABLE = (
    "id_patrimonio", "fabricante", "data_compra", "fornecedor", "custo", "garantia_venc",
    "local_fisico", "centro_custo", "usuario_designado", "departamento",
)


def dashboard_rows(db_path, search: str = "", status: str = "") -> list[dict]:
    """Linhas do painel: resumo de cada ativo e o maior uso de disco entre suas partições."""
    where, params = [], []
    if search:
        where.append("(hostname LIKE ? OR usuario_designado LIKE ? OR logged_user LIKE ? OR ip_address LIKE ?)")
        params += [f"%{search}%"] * 4
    if status:
        where.append("status = ?")
        params.append(status)
    base = f"SELECT {', '.join(SUMMARY_COLUMNS)}, disks FROM assets"  # nosec B608 - colunas constantes
    sql = base + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY hostname"  # nosec B608
    rows = []
    with connect(db_path) as conn:
        for row in conn.execute(sql, params):
            data = dict(row)
            usage = [d.get("percent_used") for d in decode_list(data.pop("disks")) if isinstance(d, dict)]
            usage = [u for u in usage if isinstance(u, (int, float))]
            data["max_disk_percent"] = max(usage) if usage else None
            rows.append(data)
    return rows


def _display(value) -> str:
    if value is None or value == "":
        return "—"
    if isinstance(value, float):
        return f"{value:.2f}".replace(".", ",")
    return str(value)


def _same_value(before, after) -> bool:
    if before in (None, "") and after in (None, ""):
        return True
    return before is not None and after is not None and str(before) == str(after)


def update_manual_fields(db_path, hostname: str, fields: dict, source: str = "painel") -> None:
    """Atualiza os dados administrativos (patrimônio, compra, localização...) e registra o que mudou."""
    columns = [c for c in MANUAL_EDITABLE if c in fields]
    if not columns:
        return
    assignments = ", ".join(f"{c} = ?" for c in columns)
    sql = f"UPDATE assets SET {assignments} WHERE hostname = ?"  # nosec B608 - colunas da lista fixa
    with connect(db_path) as conn:
        previous = conn.execute("SELECT * FROM assets WHERE hostname = ?", (hostname,)).fetchone()
        if previous is None:
            raise LookupError(f"Ativo não encontrado: {hostname}")
        conn.execute(sql, [fields[c] for c in columns] + [hostname])
        for column in columns:
            before, after = previous[column], fields[column]
            if _same_value(before, after):
                continue
            category = "usuario" if column == "usuario_designado" else "administrativo"
            summary = f"{MANUAL_LABELS[column]}: {_display(before)} → {_display(after)}"
            add_history(conn, hostname, category, summary, field=column,
                        old=None if before is None else str(before), new=None if after is None else str(after),
                        source=source)


def get_asset(db_path, hostname: str) -> dict | None:
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM assets WHERE hostname = ?", (hostname,)).fetchone()
    return _row_to_dict(row) if row else None


def get_maintenance_logs(db_path, hostname: str) -> list[dict]:
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT maintenance_date, technician, description FROM maintenance_logs "
            "WHERE asset_hostname = ? ORDER BY maintenance_date DESC, id DESC",
            (hostname,),
        )
        return [dict(row) for row in rows]


def update_status(db_path, hostname: str, status: str, description: str = "", technician: str = "") -> None:
    """Atualiza o status e, se houver descrição, registra uma manutenção."""
    if status not in STATUS_OPTIONS:
        raise ValueError(f"Status inválido: {status}")
    if description and not technician:
        raise ValueError("O nome do técnico é obrigatório ao registrar uma manutenção.")
    with connect(db_path) as conn:
        previous = conn.execute("SELECT status FROM assets WHERE hostname = ?", (hostname,)).fetchone()
        if previous is None:
            raise LookupError(f"Ativo não encontrado: {hostname}")
        conn.execute("UPDATE assets SET status = ? WHERE hostname = ?", (status, hostname))
        if previous["status"] != status:
            add_history(conn, hostname, "administrativo", f"Status: {_display(previous['status'])} → {status}",
                        field="status", old=previous["status"], new=status, source=technician or "painel")
        if description:
            when = datetime.now().strftime("%Y-%m-%d %H:%M")
            conn.execute(
                "INSERT INTO maintenance_logs (asset_hostname, maintenance_date, description, technician) "
                "VALUES (?, ?, ?, ?)",
                (hostname, when, description, technician),
            )
            conn.execute(
                "UPDATE assets SET ultima_manutencao = ? WHERE hostname = ?", (when.split(" ")[0], hostname)
            )


# ---------------------------------------------------------------- tickets

_PRIORITY_ORDER = "CASE t.priority WHEN 'Crítica' THEN 0 WHEN 'Alta' THEN 1 WHEN 'Média' THEN 2 ELSE 3 END"


def _open_placeholders() -> str:
    return ", ".join("?" for _ in TICKET_OPEN_STATUSES)


def _add_ticket_update(conn, ticket_id: int, author: str, kind: str, message: str, when: str) -> None:
    conn.execute(
        "INSERT INTO ticket_updates (ticket_id, created_at, author, kind, message) VALUES (?, ?, ?, ?, ?)",
        (ticket_id, when, author, kind, message),
    )


def create_ticket(db_path, *, title: str, description: str, category: str = "Outro", priority: str = "Média",
                  asset_hostname: str | None = None, technician: str | None = None,
                  requester: str | None = None, author: str = "painel",
                  requester_user_id: int | None = None) -> int:
    """Abre um ticket, opcionalmente vinculado a um device. Retorna o número do ticket."""
    if category not in TICKET_CATEGORIES:
        raise ValueError(f"Categoria inválida: {category}")
    if priority not in TICKET_PRIORITIES:
        raise ValueError(f"Prioridade inválida: {priority}")
    now = _now()
    with connect(db_path) as conn:
        if asset_hostname and not conn.execute(
            "SELECT 1 FROM assets WHERE hostname = ?", (asset_hostname,)
        ).fetchone():
            raise LookupError(f"Device não encontrado: {asset_hostname}")
        cursor = conn.execute(
            "INSERT INTO tickets (asset_hostname, title, description, category, priority, status, technician, "
            "requester, requester_user_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'Aberto', ?, ?, ?, ?, ?)",
            (asset_hostname or None, title, description, category, priority, technician, requester,
             requester_user_id, now, now),
        )
        ticket_id = cursor.lastrowid
        _add_ticket_update(conn, ticket_id, author, "sistema", "Ticket aberto.", now)
        if asset_hostname:
            add_history(conn, asset_hostname, "ticket", f"{ticket_key(ticket_id)} aberto: {title}",
                        field="ticket", new=str(ticket_id), source=author)
    return ticket_id


def list_tickets(db_path, *, scope: str = "abertos", priority: str = "", search: str = "",
                 hostname: str = "", requester_user_id: int | None = None) -> list[dict]:
    """Lista tickets. scope: 'abertos', 'encerrados', 'todos' ou um status específico."""
    where, params = [], []
    if scope == "abertos":
        where.append(f"t.status IN ({_open_placeholders()})")
        params += TICKET_OPEN_STATUSES
    elif scope == "encerrados":
        where.append(f"t.status IN ({', '.join('?' for _ in TICKET_CLOSED_STATUSES)})")
        params += TICKET_CLOSED_STATUSES
    elif scope in TICKET_STATUSES:
        where.append("t.status = ?")
        params.append(scope)
    if priority:
        where.append("t.priority = ?")
        params.append(priority)
    if hostname:
        where.append("t.asset_hostname = ?")
        params.append(hostname)
    if requester_user_id is not None:
        where.append("t.requester_user_id = ?")
        params.append(requester_user_id)
    if search:
        where.append("(t.title LIKE ? OR t.asset_hostname LIKE ? OR t.requester LIKE ? OR CAST(t.id AS TEXT) = ?)")
        number = search.upper().removeprefix(f"{TICKET_PREFIX}-").lstrip("#")
        params += [f"%{search}%"] * 3 + [number]
    closed = ", ".join(f"'{status}'" for status in TICKET_CLOSED_STATUSES)
    base = "SELECT t.*, a.device_model FROM tickets t LEFT JOIN assets a ON a.hostname = t.asset_hostname"
    filters = " WHERE " + " AND ".join(where) if where else ""
    order = f" ORDER BY t.status IN ({closed}), {_PRIORITY_ORDER}, t.created_at DESC"
    # Trechos fixos definidos no código; os filtros do usuário vão como parâmetros (?).
    sql = base + filters + order  # nosec B608
    with connect(db_path) as conn:
        return [dict(row) for row in conn.execute(sql, params)]


def get_ticket(db_path, ticket_id: int, *, include_internal: bool = True) -> dict | None:
    """Ticket com a linha do tempo. include_internal=False esconde as notas internas (portal do usuário)."""
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT t.*, a.device_model, a.status AS asset_status, a.usuario_designado, a.logged_user "
            "FROM tickets t LEFT JOIN assets a ON a.hostname = t.asset_hostname WHERE t.id = ?",
            (ticket_id,),
        ).fetchone()
        if row is None:
            return None
        ticket = dict(row)
        updates = [dict(r) for r in conn.execute(
            "SELECT created_at, author, kind, message FROM ticket_updates WHERE ticket_id = ? "
            "ORDER BY created_at, id", (ticket_id,),
        )]
        ticket["updates"] = updates if include_internal else [u for u in updates if u["kind"] != "interno"]
    return ticket


def update_ticket(db_path, ticket_id: int, *, author: str, message: str = "", status: str = "",
                  priority: str = "", technician: str | None = None, internal: bool = False,
                  asset_hostname: str | None = None) -> None:
    """Registra comentário e/ou mudanças de status, prioridade, técnico e device, com histórico de cada uma.

    technician e asset_hostname: None = não alterar; "" = remover.
    """
    if status and status not in TICKET_STATUSES:
        raise ValueError(f"Status inválido: {status}")
    if priority and priority not in TICKET_PRIORITIES:
        raise ValueError(f"Prioridade inválida: {priority}")
    now = _now()
    with connect(db_path) as conn:
        ticket = conn.execute("SELECT * FROM tickets WHERE id = ?", (ticket_id,)).fetchone()
        if ticket is None:
            raise LookupError(f"Ticket não encontrado: {ticket_id}")
        changes = []
        if status and status != ticket["status"]:
            changes.append(("status", "Status", ticket["status"], status))
        if priority and priority != ticket["priority"]:
            changes.append(("priority", "Prioridade", ticket["priority"], priority))
        if technician is not None and technician != (ticket["technician"] or ""):
            changes.append(("technician", "Técnico", ticket["technician"], technician or None))
        if asset_hostname is not None and asset_hostname != (ticket["asset_hostname"] or ""):
            if asset_hostname and not conn.execute(
                "SELECT 1 FROM assets WHERE hostname = ?", (asset_hostname,)
            ).fetchone():
                raise ValueError(f"Device não encontrado: {asset_hostname}")
            changes.append(("asset_hostname", "Device", ticket["asset_hostname"], asset_hostname or None))
        if not changes and not message:
            raise ValueError("Nada para atualizar: escreva um comentário ou altere algum campo.")

        values = {"updated_at": now}
        values.update({column: new for column, _, _, new in changes})
        if any(column == "status" for column, *_ in changes):
            values["closed_at"] = now if status in TICKET_CLOSED_STATUSES else None
        assignments = ", ".join(f"{column} = ?" for column in values)  # colunas fixas definidas acima
        sql = f"UPDATE tickets SET {assignments} WHERE id = ?"  # nosec B608
        conn.execute(sql, [*values.values(), ticket_id])
        for column, label, before, after in changes:
            _add_ticket_update(conn, ticket_id, author, "alteracao",
                               f"{label}: {_display(before)} → {_display(after)}", now)
            if column == "status" and (values.get("asset_hostname", ticket["asset_hostname"])):
                add_history(conn, values.get("asset_hostname", ticket["asset_hostname"]), "ticket",
                            f"{ticket_key(ticket_id)}: {before} → {after}", field="ticket", old=before, new=after,
                            source=author)
            if column == "asset_hostname":  # o vínculo aparece no histórico dos dois devices
                key = ticket_key(ticket_id)
                if before:
                    add_history(conn, before, "ticket", f"{key} desvinculado deste device: {ticket['title']}",
                                field="ticket", old=str(ticket_id), source=author)
                if after:
                    add_history(conn, after, "ticket", f"{key} vinculado a este device: {ticket['title']}",
                                field="ticket", new=str(ticket_id), source=author)
        if message:
            _add_ticket_update(conn, ticket_id, author, "interno" if internal else "comentario", message, now)


def open_ticket_counts(db_path) -> dict[str, int]:
    """Quantidade de tickets abertos por device."""
    cond = f"asset_hostname IS NOT NULL AND status IN ({_open_placeholders()})"  # só placeholders
    sql = f"SELECT asset_hostname, COUNT(*) AS total FROM tickets WHERE {cond} GROUP BY asset_hostname"  # nosec B608
    with connect(db_path) as conn:
        return {row["asset_hostname"]: row["total"] for row in conn.execute(sql, TICKET_OPEN_STATUSES)}


# ---------------------------------------------------------------- usuários

MIN_PASSWORD_LENGTH = 8


def _public_user(row) -> dict | None:
    if row is None:
        return None
    user = dict(row)
    user.pop("password_hash", None)  # o hash nunca sai deste módulo
    return user


def count_users(db_path) -> int:
    with connect(db_path) as conn:
        return conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def has_active_support(db_path) -> bool:
    with connect(db_path) as conn:
        return conn.execute("SELECT 1 FROM users WHERE role = 'suporte' AND active = 1").fetchone() is not None


def create_user(db_path, *, username: str, name: str, password: str, role: str, email: str | None = None) -> int:
    if role not in ROLES:
        raise ValueError(f"Perfil inválido: {role}")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"A senha precisa de pelo menos {MIN_PASSWORD_LENGTH} caracteres.")
    with connect(db_path) as conn:
        if conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            raise ValueError(f"O usuário {username} já existe.")
        try:
            cursor = conn.execute(
                "INSERT INTO users (username, name, email, role, password_hash, active, created_at) "
                "VALUES (?, ?, ?, ?, ?, 1, ?)",
                (username, name, email or None, role, generate_password_hash(password), _now()),
            )
        except sqlite3.IntegrityError:  # outro processo criou o mesmo usuário entre a checagem e o INSERT
            raise ValueError(f"O usuário {username} já existe.") from None
        return cursor.lastrowid


def get_user(db_path, user_id: int) -> dict | None:
    with connect(db_path) as conn:
        return _public_user(conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone())


def list_users(db_path) -> list[dict]:
    with connect(db_path) as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY active DESC, role, name").fetchall()
        cond = f"requester_user_id IS NOT NULL AND status IN ({_open_placeholders()})"  # só placeholders
        sql = f"SELECT requester_user_id, COUNT(*) FROM tickets WHERE {cond} GROUP BY requester_user_id"  # nosec B608
        open_counts = dict(conn.execute(sql, TICKET_OPEN_STATUSES).fetchall())
    users = [_public_user(row) for row in rows]
    for user in users:
        user["open_tickets"] = open_counts.get(user["id"], 0)
    return users


def authenticate(db_path, username: str, password: str) -> dict | None:
    """Confere usuário e senha. Usuário inativo não entra."""
    with connect(db_path) as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        if row is None:
            check_password_hash(generate_password_hash("x"), password)  # tempo parecido com o caso real
            return None
        if not row["active"] or not check_password_hash(row["password_hash"], password):
            return None
        conn.execute("UPDATE users SET last_login = ? WHERE id = ?", (_now(), row["id"]))
    return _public_user(row)


def set_password(db_path, user_id: int, password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"A senha precisa de pelo menos {MIN_PASSWORD_LENGTH} caracteres.")
    with connect(db_path) as conn:
        cursor = conn.execute("UPDATE users SET password_hash = ? WHERE id = ?",
                              (generate_password_hash(password), user_id))
        if cursor.rowcount == 0:
            raise LookupError("Usuário não encontrado.")


def check_password(db_path, user_id: int, password: str) -> bool:
    with connect(db_path) as conn:
        row = conn.execute("SELECT password_hash FROM users WHERE id = ?", (user_id,)).fetchone()
    return bool(row) and check_password_hash(row["password_hash"], password)


def set_user_active(db_path, user_id: int, active: bool) -> None:
    with connect(db_path) as conn:
        cursor = conn.execute("UPDATE users SET active = ? WHERE id = ?", (1 if active else 0, user_id))
        if cursor.rowcount == 0:
            raise LookupError("Usuário não encontrado.")


def user_devices(db_path, user: dict) -> list[dict]:
    """Devices ligados ao usuário: designados a ele ou com ele logado na última coleta."""
    with connect(db_path) as conn:
        rows = conn.execute(
            "SELECT hostname, device_model FROM assets WHERE logged_user = ? COLLATE NOCASE "
            "OR usuario_designado = ? COLLATE NOCASE ORDER BY hostname",
            (user["username"], user["name"]),
        )
        return [dict(row) for row in rows]
