"""Executa o agente.

Como script:      python -m agent [--dry-run]
Como executável:  inventory-agent.exe [--dry-run] [--instalar-agendamento] [--remover-agendamento]
"""
import argparse
import json
import logging
import os
import sys
from urllib.parse import urlparse

from agent import __version__, scheduler, settings
from agent.collector import get_inventory_data
from agent.sender import SendError, send_inventory

DEFAULT_API_URL = "http://127.0.0.1:5000/api/inventory"
logger = logging.getLogger("inventory.agent")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="inventory-agent", description="Coleta o inventário desta máquina e envia para a API."
    )
    parser.add_argument("--version", action="version", version=f"inventory-agent {__version__}")
    parser.add_argument("--dry-run", action="store_true", help="só coleta e mostra o JSON, sem enviar")
    parser.add_argument("--url", help="URL da API (padrão: INVENTORY_API_URL do agent.env)")
    parser.add_argument("--config", help=f"caminho do arquivo de configuração (padrão: {settings.CONFIG_NAME} "
                                         "na pasta do executável)")
    schedule = parser.add_mutually_exclusive_group()
    schedule.add_argument("--instalar-agendamento", action="store_true",
                          help="cria a tarefa no Agendador do Windows (rodar como administrador)")
    schedule.add_argument("--remover-agendamento", action="store_true", help="remove a tarefa agendada")
    parser.add_argument("--intervalo", type=int, default=4, metavar="HORAS",
                        help="intervalo da coleta agendada, de 1 a 24 horas (padrão: 4)")
    return parser


def install_schedule(hours: int, config_path) -> int:
    if not settings.is_frozen():
        logger.error("O agendamento é feito pelo executável (inventory-agent.exe). Gere com scripts\\build-agent.ps1.")
        return 2
    if config_path is None:
        logger.error("Crie o %s na pasta do executável antes de agendar (veja o agent.env.example).",
                     settings.CONFIG_NAME)
        return 2
    try:
        command = scheduler.create_command(sys.executable, hours)
    except ValueError as exc:
        logger.error("%s", exc)
        return 2
    code, output = scheduler.run(command)
    if code != 0:
        logger.error("Não foi possível criar a tarefa. Abra o terminal como administrador. Detalhe: %s", output)
        return 1
    logger.info("Tarefa %s criada: coleta a cada %s hora(s), como SYSTEM.", scheduler.TASK_NAME, hours)

    code, output = scheduler.run(scheduler.protect_config_command(str(config_path)))
    if code == 0:
        logger.info("Permissões do %s restritas a SYSTEM e administradores (o arquivo tem o token).",
                    config_path.name)
    else:
        logger.warning("Não foi possível restringir as permissões do %s: %s", config_path.name, output)

    code, _ = scheduler.run(scheduler.run_now_command())
    if code == 0:
        logger.info("Primeira coleta iniciada. Acompanhe no %s.", settings.LOG_NAME)
    return 0


def remove_schedule() -> int:
    code, output = scheduler.run(scheduler.delete_command())
    if code != 0:
        logger.error("Não foi possível remover a tarefa (rodar como administrador?). Detalhe: %s", output)
        return 1
    logger.info("Tarefa %s removida.", scheduler.TASK_NAME)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings.setup_logging()
    config_path = settings.load_config(args.config)

    if args.instalar_agendamento:
        return install_schedule(args.intervalo, config_path)
    if args.remover_agendamento:
        return remove_schedule()

    logger.info("inventory-agent %s: coletando dados de inventário...", __version__)
    data = get_inventory_data()

    if args.dry_run:
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return 0

    url = args.url or os.getenv("INVENTORY_API_URL") or DEFAULT_API_URL
    token = os.getenv("INVENTORY_API_TOKEN", "")
    if not token:
        logger.error("INVENTORY_API_TOKEN não configurado. Defina no %s ou use --dry-run.", settings.CONFIG_NAME)
        return 2

    parsed = urlparse(url)
    if parsed.scheme != "https" and parsed.hostname not in {"127.0.0.1", "localhost"}:
        logger.warning("A API está sem HTTPS: o token e os dados trafegam sem criptografia.")

    try:
        result = send_inventory(data, url, token)
    except SendError as exc:
        logger.error("%s", exc)
        return 1

    action = "cadastrado" if result.get("created") else "atualizado"
    logger.info("Inventário de %s %s com sucesso.", data["hostname"], action)
    return 0


if __name__ == "__main__":
    sys.exit(main())
