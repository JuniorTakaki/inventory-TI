"""Acesso ao banco SQLite.

Este módulo é a única fonte do schema: a API, a GUI e o relatório usam as mesmas
funções, então não existe mais uma tabela diferente para cada script.
"""
import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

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
        conn.execute(MAINTENANCE_DDL)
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
    de hardware são atualizados, então status, patrimônio etc. editados na GUI
    continuam intactos depois de uma nova coleta.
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
        exists = conn.execute("SELECT 1 FROM assets WHERE hostname = ?", (hostname,)).fetchone()
        conn.execute(sql, values)
    return exists is None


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


def update_manual_fields(db_path, hostname: str, fields: dict) -> None:
    """Atualiza os dados administrativos (patrimônio, compra, localização...)."""
    columns = [c for c in MANUAL_EDITABLE if c in fields]
    if not columns:
        return
    assignments = ", ".join(f"{c} = ?" for c in columns)
    sql = f"UPDATE assets SET {assignments} WHERE hostname = ?"  # nosec B608 - colunas da lista fixa
    with connect(db_path) as conn:
        cursor = conn.execute(sql, [fields[c] for c in columns] + [hostname])
        if cursor.rowcount == 0:
            raise LookupError(f"Ativo não encontrado: {hostname}")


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
        cursor = conn.execute("UPDATE assets SET status = ? WHERE hostname = ?", (status, hostname))
        if cursor.rowcount == 0:
            raise LookupError(f"Ativo não encontrado: {hostname}")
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
