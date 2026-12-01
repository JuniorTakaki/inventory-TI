"""Partes do agente usadas quando ele roda como .exe (configuração, agendamento, usuário da sessão)."""
import os
import sys

import pytest

from agent import __version__, collector, scheduler, settings
from agent.__main__ import build_parser, main


@pytest.fixture
def frozen(monkeypatch, tmp_path):
    """Simula o executável do PyInstaller numa pasta temporária."""
    exe = tmp_path / "inventory-agent.exe"
    exe.write_text("")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    return tmp_path


def test_config_fica_na_pasta_do_executavel(frozen, monkeypatch):
    monkeypatch.delenv("INVENTORY_API_URL", raising=False)
    (frozen / "agent.env").write_text("INVENTORY_API_URL=https://inventario.exemplo/api/inventory\n")
    monkeypatch.chdir("/")  # a tarefa agendada roda em C:\Windows\System32, não na pasta do agente
    assert settings.load_config() == frozen / "agent.env"
    assert os.environ["INVENTORY_API_URL"] == "https://inventario.exemplo/api/inventory"
    monkeypatch.delenv("INVENTORY_API_URL")


def test_config_explicita_tem_prioridade(tmp_path):
    custom = tmp_path / "outro.env"
    custom.write_text("X=1\n")
    assert settings.config_candidates(str(custom)) == [custom]


def test_sem_config_retorna_none(frozen):
    assert settings.load_config() is None


def test_versao(capsys):
    with pytest.raises(SystemExit) as exit_info:
        build_parser().parse_args(["--version"])
    assert exit_info.value.code == 0
    assert __version__ in capsys.readouterr().out


def test_comando_de_agendamento():
    command = scheduler.create_command(r"C:\Program Files\InventarioTI\inventory-agent.exe", 4)
    assert command[:5] == ["schtasks", "/Create", "/TN", scheduler.TASK_NAME, "/TR"]
    assert command[5] == r'"C:\Program Files\InventarioTI\inventory-agent.exe"'  # aspas por causa do espaço
    assert ["/SC", "HOURLY", "/MO", "4", "/RU", "SYSTEM"] == command[6:12]


@pytest.mark.parametrize("hours", [0, 25, -1])
def test_intervalo_invalido(hours):
    with pytest.raises(ValueError):
        scheduler.create_command("agent.exe", hours)


def test_protecao_do_arquivo_usa_sids():
    command = scheduler.protect_config_command(r"C:\Agente\agent.env")
    assert "*S-1-5-18:F" in command and "*S-1-5-32-544:F" in command  # independe do idioma do Windows


def test_agendar_exige_executavel(monkeypatch):
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert main(["--instalar-agendamento"]) == 2


def test_agendar_exige_config(frozen):
    assert main(["--instalar-agendamento"]) == 2


def test_instalar_agendamento(frozen, monkeypatch):
    (frozen / "agent.env").write_text("INVENTORY_API_TOKEN=x\n")
    calls = []
    monkeypatch.setattr(scheduler, "run", lambda command: calls.append(command) or (0, "SUCESSO"))
    assert main(["--instalar-agendamento", "--intervalo", "2"]) == 0
    assert [c[0:2] for c in calls] == [["schtasks", "/Create"], ["icacls", str(frozen / "agent.env")],
                                       ["schtasks", "/Run"]]
    monkeypatch.delenv("INVENTORY_API_TOKEN", raising=False)


def test_instalar_sem_permissao_de_administrador(frozen, monkeypatch):
    (frozen / "agent.env").write_text("X=1\n")
    monkeypatch.setattr(scheduler, "run", lambda command: (1, "ERRO: Acesso negado."))
    assert main(["--instalar-agendamento"]) == 1


def test_remover_agendamento(monkeypatch):
    monkeypatch.setattr(scheduler, "run", lambda command: (0, "ok") if command[1] == "/Delete" else (1, ""))
    assert main(["--remover-agendamento"]) == 0


def test_usuario_da_sessao_via_wmi(monkeypatch):
    class System:
        UserName = "EMPRESA\\ana.silva"

    class FakeWmi:
        def Win32_ComputerSystem(self):
            return [System()]

    monkeypatch.setattr(collector, "_wmi", lambda namespace="root\\cimv2": FakeWmi())
    assert collector.get_logged_user() == "ana.silva"


def test_system_nao_conta_como_usuario(monkeypatch):
    monkeypatch.setattr(collector, "_wmi", lambda namespace="root\\cimv2": None)
    monkeypatch.setattr(collector.getpass, "getuser", lambda: "SYSTEM")
    assert collector.get_logged_user() == collector.UNKNOWN
    monkeypatch.setattr(collector.getpass, "getuser", lambda: "NOTE-01$")
    assert collector.get_logged_user() == collector.UNKNOWN
