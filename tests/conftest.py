import pytest

from server.app import create_app
from server.config import Settings

TOKEN = "token-de-teste-com-tamanho-suficiente"
WEB_PASSWORD = "senha-do-painel"


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "inventory.db"


@pytest.fixture
def app(db_path):
    return create_app(Settings(db_path=db_path, api_token=TOKEN, web_password=WEB_PASSWORD))


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def auth():
    return {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def payload():
    return {
        "hostname": "PC-TESTE-01",
        "serial_number": "ABC1234",
        "device_model": "Dell Latitude 5420",
        "os": "Windows 11 Pro",
        "architecture": "64 bits",
        "cpu_model": "Intel Core i5-1145G7",
        "cpu_cores_physical": 4,
        "cpu_cores_logical": 8,
        "ram_total_gb": 15.7,
        "ram_slots": "2 slots ocupados",
        "mac_address": "aa:bb:cc:dd:ee:ff",
        "ip_address": "192.168.0.10",
        "logged_user": "usuario.teste",
        "disks": [{"device": "C:\\", "mountpoint": "C:\\", "total_gb": 237.5, "used_gb": 120.1, "percent_used": 50.6}],
        "storage_health": "SSD: OK",
        "gpu_info": "Intel Iris Xe",
        "windows_update_status": "42 atualizações instaladas",
        "installed_software": ["7-Zip", "Google Chrome"],
        "monitors": [{"manufacturer": "DEL", "model": "P2422H", "serial_number": "XYZ"}],
        "last_updated": "2026-12-01T13:00:00+00:00",
    }
