"""Agendamento da coleta no Agendador de Tarefas do Windows (schtasks).

A tarefa roda como SYSTEM: funciona mesmo sem ninguém logado e consegue ler dados que exigem
privilégio (número de série, softwares de todos os usuários). Instalar e remover exige o
terminal aberto como administrador.
"""
import os
import subprocess  # nosec B404 - comandos fixos do Windows, sem shell

TASK_NAME = "\\InventarioTI\\Agente"
SYSTEM_SID = "*S-1-5-18"           # SYSTEM
ADMINISTRATORS_SID = "*S-1-5-32-544"  # Administradores (o nome muda conforme o idioma do Windows)


def create_command(exe_path: str, hours: int) -> list[str]:
    if not 1 <= hours <= 24:
        raise ValueError("O intervalo precisa ficar entre 1 e 24 horas.")
    return [
        "schtasks", "/Create", "/TN", TASK_NAME, "/TR", f'"{exe_path}"',
        "/SC", "HOURLY", "/MO", str(hours), "/RU", "SYSTEM", "/RL", "HIGHEST", "/F",
    ]


def run_now_command() -> list[str]:
    return ["schtasks", "/Run", "/TN", TASK_NAME]


def delete_command() -> list[str]:
    return ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"]


def protect_config_command(config_path: str) -> list[str]:
    """Deixa o agent.env (que tem o token) legível só por SYSTEM e administradores."""
    return ["icacls", config_path, "/inheritance:r", "/grant:r", f"{SYSTEM_SID}:F", f"{ADMINISTRATORS_SID}:F"]


def run(command: list[str]) -> tuple[int, str]:
    """Executa e devolve (código de saída, saída de texto)."""
    try:
        result = subprocess.run(command, capture_output=True, check=False)  # nosec B603 - lista fixa
    except OSError as exc:
        return 1, str(exc)
    encoding = "oem" if os.name == "nt" else "utf-8"  # o schtasks responde na página de código do console
    output = (result.stdout + result.stderr).decode(encoding, errors="replace").strip()
    return result.returncode, output
