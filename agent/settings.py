"""Onde o agente procura a configuração e grava o log.

Rodando como .exe (PyInstaller), tudo fica na pasta do executável: o agent.env com a URL da API e o
token, e o agent.log. Isso é importante porque a tarefa agendada roda como SYSTEM, com a pasta de
trabalho em C:\\Windows\\System32, e não na pasta do agente.
"""
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

CONFIG_NAME = "agent.env"
LOG_NAME = "agent.log"


def is_frozen() -> bool:
    """True quando roda empacotado pelo PyInstaller."""
    return bool(getattr(sys, "frozen", False))


def base_dir() -> Path:
    return Path(sys.executable).resolve().parent if is_frozen() else Path.cwd()


def config_candidates(explicit: str | None = None) -> list[Path]:
    """Arquivos de configuração, do mais para o menos prioritário."""
    if explicit:
        return [Path(explicit)]
    folder = base_dir()
    return [folder / CONFIG_NAME, folder / ".env"]


def load_config(explicit: str | None = None) -> Path | None:
    """Carrega o primeiro arquivo de configuração encontrado. Variáveis já definidas no sistema têm prioridade."""
    try:
        from dotenv import load_dotenv
    except ImportError:  # python-dotenv é opcional rodando como script
        return None
    for path in config_candidates(explicit):
        if path.is_file():
            load_dotenv(path, override=False)
            return path
    return None


def setup_logging() -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if is_frozen():
        try:  # log ao lado do .exe, com rotação para não crescer sem limite
            handlers.append(RotatingFileHandler(base_dir() / LOG_NAME, maxBytes=1_000_000, backupCount=2,
                                                encoding="utf-8"))
        except OSError:
            pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s", handlers=handlers,
                        force=True)
