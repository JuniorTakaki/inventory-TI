import json

import pytest
import requests

from agent import collector
from agent.__main__ import main
from agent.sender import SendError, send_inventory
from server.validation import validate_inventory


def test_coleta_real_gera_payload_aceito_pela_api():
    """Teste de contrato: o que o agente coleta nesta máquina passa na validação da API."""
    data = collector.get_inventory_data()
    json.dumps(data)  # precisa ser serializável
    clean = validate_inventory(data)
    assert clean["hostname"]
    assert isinstance(clean["disks"], list)
    assert isinstance(clean["monitors"], list)
    assert isinstance(clean["installed_software"], list)


def test_conta_slots_de_memoria_no_dmidecode():
    output = """
Memory Device
\tSize: 8 GB
\tLocator: DIMM 0
Memory Device
\tSize: No Module Installed
\tLocator: DIMM 1
Memory Device
\tSize: 16384 MB
\tLocator: DIMM 2
"""
    assert collector.count_occupied_slots(output) == 2


def test_run_devolve_none_para_comando_inexistente():
    assert collector._run(["comando-que-nao-existe-123"]) is None


class FakeResponse:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self._body = body or {}
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


def test_envio_manda_token_no_header(monkeypatch):
    captured = {}

    def fake_post(url, json, headers, timeout):
        captured.update(url=url, headers=headers)
        return FakeResponse(201, {"created": True})

    monkeypatch.setattr(requests, "post", fake_post)
    result = send_inventory({"hostname": "PC"}, "http://api/inventory", "meu-token")
    assert result == {"created": True}
    assert captured["headers"]["Authorization"] == "Bearer meu-token"


@pytest.mark.parametrize("status", [400, 401, 500])
def test_envio_falha_com_erro_claro(monkeypatch, status):
    monkeypatch.setattr(requests, "post", lambda *a, **k: FakeResponse(status, {"message": "erro"}))
    with pytest.raises(SendError):
        send_inventory({"hostname": "PC"}, "http://api/inventory", "token")


def test_envio_falha_sem_conexao(monkeypatch):
    def fake_post(*args, **kwargs):
        raise requests.ConnectionError("recusado")

    monkeypatch.setattr(requests, "post", fake_post)
    with pytest.raises(SendError, match="Não foi possível conectar"):
        send_inventory({"hostname": "PC"}, "http://api/inventory", "token")


def test_cli_dry_run_nao_envia(monkeypatch, capsys):
    monkeypatch.setattr("agent.__main__.get_inventory_data", lambda: {"hostname": "PC-CLI"})
    monkeypatch.setattr(requests, "post", lambda *a, **k: pytest.fail("não deveria enviar"))
    assert main(["--dry-run"]) == 0
    assert "PC-CLI" in capsys.readouterr().out


def test_cli_sem_token_retorna_erro(monkeypatch):
    monkeypatch.setattr("agent.__main__.get_inventory_data", lambda: {"hostname": "PC-CLI"})
    monkeypatch.delenv("INVENTORY_API_TOKEN", raising=False)
    assert main([]) == 2
