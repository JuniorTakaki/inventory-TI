"""Executa o agente: python -m agent [--dry-run]"""
import argparse
import json
import logging
import os
import sys
from urllib.parse import urlparse

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass

from agent.collector import get_inventory_data
from agent.sender import SendError, send_inventory

DEFAULT_API_URL = "http://127.0.0.1:5000/api/inventory"
logger = logging.getLogger("inventory.agent")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Coleta o inventário desta máquina e envia para a API.")
    parser.add_argument("--dry-run", action="store_true", help="só coleta e mostra o JSON, sem enviar")
    parser.add_argument("--url", default=os.getenv("INVENTORY_API_URL") or DEFAULT_API_URL, help="URL da API")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    logger.info("Coletando dados de inventário...")
    data = get_inventory_data()

    if args.dry_run:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0

    token = os.getenv("INVENTORY_API_TOKEN", "")
    if not token:
        logger.error("INVENTORY_API_TOKEN não configurado. Defina no .env ou use --dry-run.")
        return 2

    parsed = urlparse(args.url)
    if parsed.scheme != "https" and parsed.hostname not in {"127.0.0.1", "localhost"}:
        logger.warning("A API está sem HTTPS: o token e os dados trafegam sem criptografia.")

    try:
        result = send_inventory(data, args.url, token)
    except SendError as exc:
        logger.error("%s", exc)
        return 1

    action = "cadastrado" if result.get("created") else "atualizado"
    logger.info("Inventário de %s %s com sucesso.", data["hostname"], action)
    return 0


if __name__ == "__main__":
    sys.exit(main())
