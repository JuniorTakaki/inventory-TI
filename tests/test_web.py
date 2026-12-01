from datetime import datetime, timedelta, timezone

import pytest

from server import db
from server.app import create_app
from server.config import Settings
from server.web import bar_class, safe_next, time_ago
from tests.conftest import TOKEN, WEB_PASSWORD

CSRF = "csrf-de-teste"


def set_csrf(client):
    with client.session_transaction() as sess:
        sess["csrf"] = CSRF


def login(client):
    set_csrf(client)
    return client.post("/login", data={"username": "admin", "password": WEB_PASSWORD, "csrf_token": CSRF})


@pytest.fixture
def logged(client, auth, payload):
    client.post("/api/inventory", json=payload, headers=auth)
    login(client)
    set_csrf(client)  # o login gera uma sessão nova
    return client


def test_painel_exige_login(client):
    response = client.get("/")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_login_com_senha_errada(client):
    set_csrf(client)
    response = client.post("/login", data={"username": "admin", "password": "errada", "csrf_token": CSRF})
    assert response.status_code == 401
    assert "Usuário ou senha incorretos" in response.get_data(as_text=True)


def test_login_sem_csrf_e_recusado(client):
    response = client.post("/login", data={"username": "admin", "password": WEB_PASSWORD})
    assert response.status_code == 400
    assert "text/html" in response.content_type


def test_login_bloqueia_apos_muitas_tentativas(client):
    for _ in range(5):
        set_csrf(client)
        client.post("/login", data={"username": "admin", "password": "errada", "csrf_token": CSRF})
    set_csrf(client)
    response = client.post("/login", data={"username": "admin", "password": WEB_PASSWORD, "csrf_token": CSRF})
    assert response.status_code == 429


def test_login_ok_mostra_ativos(logged):
    response = logged.get("/")
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "PC-TESTE-01" in html
    assert "Total de ativos" in html


def test_login_ignora_redirecionamento_externo(client):
    set_csrf(client)
    response = client.post("/login?next=//site-malicioso.com",
                           data={"username": "admin", "password": WEB_PASSWORD, "csrf_token": CSRF})
    assert response.headers["Location"] == "/"


@pytest.mark.parametrize(
    "target, expected",
    [("/ativos/PC", "/ativos/PC"), ("//evil.com", "/"), ("https://evil.com", "/"), ("/\\evil.com", "/"), (None, "/")],
)
def test_safe_next(app, target, expected):
    with app.test_request_context():
        assert safe_next(target) == expected


def test_filtros_do_painel(logged, auth, payload):
    payload["hostname"] = "NB-OUTRO-02"
    logged.post("/api/inventory", json=payload, headers=auth)

    html = logged.get("/?q=OUTRO").get_data(as_text=True)
    assert "NB-OUTRO-02" in html and "PC-TESTE-01" not in html

    html = logged.get("/?status=Em+manuten%C3%A7%C3%A3o").get_data(as_text=True)
    assert "Nenhum ativo encontrado" in html


def test_pagina_do_ativo(logged):
    response = logged.get("/ativos/PC-TESTE-01")
    html = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Intel Core i5-1145G7" in html
    assert "P2422H" in html

    missing = logged.get("/ativos/NAO-EXISTE")
    assert missing.status_code == 404
    assert "text/html" in missing.content_type


def test_atualiza_status_pelo_painel(logged, db_path):
    response = logged.post("/ativos/PC-TESTE-01/status", data={
        "csrf_token": CSRF, "status": "Em manutenção", "description": "Troca de SSD", "technician": "Takaki",
    })
    assert response.status_code == 302
    assert db.get_asset(db_path, "PC-TESTE-01")["status"] == "Em manutenção"
    assert db.get_maintenance_logs(db_path, "PC-TESTE-01")[0]["technician"] == "Takaki"


def test_formulario_sem_csrf_e_recusado(logged, db_path):
    response = logged.post("/ativos/PC-TESTE-01/status", data={"status": "Descartado"})
    assert response.status_code == 400
    assert db.get_asset(db_path, "PC-TESTE-01")["status"] == "Em uso"


def test_relatorio_sem_tecnico_mostra_erro(logged, db_path):
    logged.post("/ativos/PC-TESTE-01/status", data={"csrf_token": CSRF, "status": "Em uso", "description": "x"})
    html = logged.get("/ativos/PC-TESTE-01").get_data(as_text=True)
    assert "técnico é obrigatório" in html
    assert db.get_maintenance_logs(db_path, "PC-TESTE-01") == []


def test_edita_dados_administrativos_e_coleta_preserva(logged, db_path, auth, payload):
    response = logged.post("/ativos/PC-TESTE-01/dados", data={
        "csrf_token": CSRF, "id_patrimonio": "PAT-0042", "custo": "4.500,90", "data_compra": "2025-01-15",
        "departamento": "Financeiro",
    })
    assert response.status_code == 302
    asset = db.get_asset(db_path, "PC-TESTE-01")
    assert (asset["id_patrimonio"], asset["custo"], asset["data_compra"]) == ("PAT-0042", 4500.9, "2025-01-15")

    logged.post("/api/inventory", json=payload, headers=auth)  # nova coleta
    assert db.get_asset(db_path, "PC-TESTE-01")["id_patrimonio"] == "PAT-0042"


@pytest.mark.parametrize("field, value", [("data_compra", "31/12/2025"), ("custo", "caro"), ("custo", "-10")])
def test_valida_dados_administrativos(logged, db_path, field, value):
    logged.post("/ativos/PC-TESTE-01/dados", data={"csrf_token": CSRF, "id_patrimonio": "PAT-1", field: value})
    assert db.get_asset(db_path, "PC-TESTE-01")["id_patrimonio"] is None  # nada foi salvo


def test_conteudo_coletado_e_escapado(logged, auth, payload):
    """Um nome de software malicioso não pode virar script na página (XSS)."""
    payload["installed_software"] = ["<script>alert(1)</script>"]
    logged.post("/api/inventory", json=payload, headers=auth)
    html = logged.get("/ativos/PC-TESTE-01").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_headers_de_seguranca(client):
    for path in ("/login", "/health"):
        headers = client.get(path).headers
        assert "default-src 'self'" in headers["Content-Security-Policy"]
        assert headers["X-Frame-Options"] == "DENY"
        assert headers["X-Content-Type-Options"] == "nosniff"


def test_cookie_de_sessao_protegido(client):
    response = login(client)
    cookie = response.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie


def test_logout(logged):
    response = logged.post("/logout", data={"csrf_token": CSRF})
    assert response.status_code == 302
    assert logged.get("/").status_code == 302


def test_painel_desligado_sem_senha(db_path):
    client = create_app(Settings(db_path=db_path, api_token=TOKEN)).test_client()
    assert client.get("/").status_code == 404
    assert client.get("/health").status_code == 200


def test_erros_da_api_continuam_em_json(client, auth):
    response = client.get("/api/assets/NAO-EXISTE", headers=auth)
    assert response.is_json


def test_metricas_do_painel(logged, auth, payload, db_path):
    payload.update(hostname="PC-DISCO-CHEIO", disks=[{"mountpoint": "C:\\", "percent_used": 95.0}])
    payload["last_updated"] = (datetime.now(timezone.utc) - timedelta(days=10)).isoformat()
    logged.post("/api/inventory", json=payload, headers=auth)
    rows = db.dashboard_rows(db_path)
    assert {r["hostname"]: r["max_disk_percent"] for r in rows}["PC-DISCO-CHEIO"] == 95.0

    html = logged.get("/").get_data(as_text=True)
    assert "há 10 dias" in html


@pytest.mark.parametrize(
    "delta, expected",
    [(timedelta(seconds=10), "agora"), (timedelta(minutes=5), "há 5 min"), (timedelta(hours=3), "há 3 h"),
     (timedelta(days=1), "há 1 dia"), (timedelta(days=9), "há 9 dias")],
)
def test_time_ago(delta, expected):
    assert time_ago((datetime.now(timezone.utc) - delta).isoformat()) == expected


def test_time_ago_sem_data():
    assert time_ago(None) == "nunca"
    assert time_ago("data-invalida") == "nunca"


@pytest.mark.parametrize(
    "value, expected",
    [(0, "bar-0"), (62.4, "bar-60"), (100, "bar-100"), (130, "bar-100"), (None, "bar-0")],
)
def test_bar_class(value, expected):
    assert bar_class(value) == expected
