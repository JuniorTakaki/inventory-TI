import pytest

from server import db
from server.app import create_app
from server.config import Settings


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.get_json() == {"status": "ok"}


def test_app_nao_sobe_sem_token(db_path):
    with pytest.raises(RuntimeError):
        create_app(Settings(db_path=db_path, api_token=""))


@pytest.mark.parametrize("header", [None, "Bearer token-errado", "Basic abc", "token-sem-esquema"])
def test_inventario_exige_token_valido(client, payload, header):
    headers = {"Authorization": header} if header else {}
    response = client.post("/api/inventory", json=payload, headers=headers)
    assert response.status_code == 401


def test_cadastra_ativo_novo(client, auth, payload, db_path):
    response = client.post("/api/inventory", json=payload, headers=auth)
    assert response.status_code == 201
    assert response.get_json()["created"] is True

    asset = db.get_asset(db_path, "PC-TESTE-01")
    assert asset["cpu_model"] == "Intel Core i5-1145G7"
    assert asset["installed_software"] == ["7-Zip", "Google Chrome"]
    assert asset["status"] == "Em uso"


def test_nova_coleta_atualiza_ativo_existente(client, auth, payload):
    client.post("/api/inventory", json=payload, headers=auth)
    payload["ram_total_gb"] = 31.7
    response = client.post("/api/inventory", json=payload, headers=auth)
    assert response.status_code == 200
    assert response.get_json()["created"] is False


def test_nova_coleta_preserva_campos_manuais(client, auth, payload, db_path):
    """Regressão: o INSERT OR REPLACE antigo apagava o que a equipe tinha editado."""
    client.post("/api/inventory", json=payload, headers=auth)
    db.update_status(db_path, "PC-TESTE-01", "Em manutenção", "Troca de SSD", "Takaki")
    with db.connect(db_path) as conn:
        conn.execute("UPDATE assets SET id_patrimonio = 'PAT-0042' WHERE hostname = 'PC-TESTE-01'")

    payload["ram_total_gb"] = 31.7
    client.post("/api/inventory", json=payload, headers=auth)

    asset = db.get_asset(db_path, "PC-TESTE-01")
    assert asset["ram_total_gb"] == 31.7
    assert asset["status"] == "Em manutenção"
    assert asset["id_patrimonio"] == "PAT-0042"
    assert len(db.get_maintenance_logs(db_path, "PC-TESTE-01")) == 1


def test_ignora_campos_manuais_enviados_pelo_agente(client, auth, payload, db_path):
    payload["status"] = "Descartado"
    payload["id_patrimonio"] = "INJETADO"
    client.post("/api/inventory", json=payload, headers=auth)
    asset = db.get_asset(db_path, "PC-TESTE-01")
    assert asset["status"] == "Em uso"
    assert asset["id_patrimonio"] is None


@pytest.mark.parametrize(
    "changes",
    [
        {"hostname": ""},
        {"hostname": "nome com espaço"},
        {"hostname": "'; DROP TABLE assets; --"},
        {"cpu_cores_logical": "oito"},
        {"cpu_cores_logical": -1},
        {"ram_total_gb": True},
        {"installed_software": "não é lista"},
        {"os": "x" * 5000},
    ],
)
def test_rejeita_dados_invalidos(client, auth, payload, changes):
    payload.update(changes)
    response = client.post("/api/inventory", json=payload, headers=auth)
    assert response.status_code == 400
    assert response.get_json()["errors"]


def test_rejeita_corpo_que_nao_e_json(client, auth):
    response = client.post("/api/inventory", data="isso não é json", headers=auth)
    assert response.status_code == 400


def test_rejeita_payload_grande_demais(db_path, payload, auth):
    app = create_app(Settings(db_path=db_path, api_token=auth["Authorization"].split()[1], max_payload_mb=1))
    payload["installed_software"] = ["x" * 1000] * 2000
    response = app.test_client().post("/api/inventory", json=payload, headers=auth)
    assert response.status_code == 413


def test_lista_e_detalha_ativos(client, auth, payload):
    client.post("/api/inventory", json=payload, headers=auth)

    listing = client.get("/api/assets?q=TESTE", headers=auth).get_json()["assets"]
    assert [a["hostname"] for a in listing] == ["PC-TESTE-01"]

    detail = client.get("/api/assets/PC-TESTE-01", headers=auth).get_json()
    assert detail["monitors"][0]["model"] == "P2422H"
    assert detail["maintenance_logs"] == []

    assert client.get("/api/assets/NAO-EXISTE", headers=auth).status_code == 404


def test_support_status_simulado(client, auth):
    data = client.get("/api/support_status?serial=ABC1234", headers=auth).get_json()
    assert data["suporte"] is True
    assert data["simulado"] is True
    assert client.get("/api/support_status", headers=auth).status_code == 400
