"""Configuração do servidor lida de variáveis de ambiente (ou do arquivo .env)."""
import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # python-dotenv é opcional
    pass

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "inventory.db"


def _as_bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    db_path: Path
    api_token: str
    host: str = "127.0.0.1"
    port: int = 5000
    debug: bool = False
    max_payload_mb: int = 2
    web_password: str = ""
    admin_user: str = "admin"
    secret_key: str = ""
    cookie_secure: bool = False


def load_settings() -> Settings:
    """Monta as configurações a partir do ambiente, com padrões seguros."""
    return Settings(
        db_path=Path(os.getenv("INVENTORY_DB_PATH") or DEFAULT_DB_PATH),
        api_token=os.getenv("INVENTORY_API_TOKEN", ""),
        # Padrão 127.0.0.1: só aceita conexões locais. No Docker, o gunicorn faz o bind em 0.0.0.0.
        host=os.getenv("INVENTORY_HOST") or "127.0.0.1",
        port=int(os.getenv("INVENTORY_PORT") or 5000),
        debug=_as_bool(os.getenv("INVENTORY_DEBUG", "false")),
        max_payload_mb=int(os.getenv("INVENTORY_MAX_PAYLOAD_MB") or 2),
        # Senha do primeiro usuário de suporte, criado só quando ainda não existe nenhum usuário.
        web_password=os.getenv("INVENTORY_WEB_PASSWORD", ""),
        admin_user=os.getenv("INVENTORY_ADMIN_USER") or "admin",
        secret_key=os.getenv("INVENTORY_SECRET_KEY", ""),
        # Ligue quando o painel estiver atrás de HTTPS: o cookie de sessão só trafega criptografado.
        cookie_secure=_as_bool(os.getenv("INVENTORY_COOKIE_SECURE", "false")),
    )
