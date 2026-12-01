import re

import pytest

from server import db
from tests.conftest import WEB_PASSWORD
from tests.test_web import CSRF, set_csrf


@pytest.fixture
def asset(db_path):
    db.init_db(db_path)
    db.upsert_inventory(db_path, {"hostname": "PC-01", "device_model": "Dell Latitude"})
    return "PC-01"


def new_ticket(db_path, **kwargs):
    data = {"title": "Notebook lento", "description": "Demora para abrir o Excel", "asset_hostname": "PC-01"}
    data.update(kwargs)
    return db.create_ticket(db_path, **data)


# ------------------------------------------------------------ banco

def test_cria_ticket_vinculado_ao_device(db_path, asset):
    ticket_id = new_ticket(db_path, priority="Alta", requester="Ana")
    ticket = db.get_ticket(db_path, ticket_id)
    assert ticket["status"] == "Aberto"
    assert ticket["device_model"] == "Dell Latitude"
    assert ticket["updates"][0]["message"] == "Ticket aberto."
    assert db.get_asset_history(db_path, asset)[0]["summary"] == f"TK-{ticket_id} aberto: Notebook lento"


def test_ticket_sem_device(db_path, asset):
    ticket_id = new_ticket(db_path, asset_hostname=None)
    assert db.get_ticket(db_path, ticket_id)["asset_hostname"] is None


def test_ticket_para_device_inexistente(db_path, asset):
    with pytest.raises(LookupError):
        new_ticket(db_path, asset_hostname="NAO-EXISTE")


@pytest.mark.parametrize("field, value", [("priority", "Urgentíssima"), ("category", "Inventada")])
def test_ticket_valida_opcoes(db_path, asset, field, value):
    with pytest.raises(ValueError):
        new_ticket(db_path, **{field: value})


def test_ciclo_de_vida_do_ticket(db_path, asset):
    ticket_id = new_ticket(db_path)
    db.update_ticket(db_path, ticket_id, author="Takaki", message="Verificando", status="Em andamento",
                     technician="Takaki")
    db.update_ticket(db_path, ticket_id, author="Takaki", status="Resolvido")
    ticket = db.get_ticket(db_path, ticket_id)
    assert ticket["status"] == "Resolvido" and ticket["closed_at"]
    messages = [u["message"] for u in ticket["updates"]]
    assert "Status: Aberto → Em andamento" in messages
    assert "Técnico: — → Takaki" in messages
    assert "Verificando" in messages

    db.update_ticket(db_path, ticket_id, author="Takaki", status="Aberto")  # reaberto
    assert db.get_ticket(db_path, ticket_id)["closed_at"] is None

    ticket_events = [e for e in db.get_asset_history(db_path, asset) if e["category"] == "ticket"]
    assert len(ticket_events) == 4  # aberto + 3 mudanças de status


def test_atualizacao_vazia_e_recusada(db_path, asset):
    ticket_id = new_ticket(db_path)
    with pytest.raises(ValueError, match="Nada para atualizar"):
        db.update_ticket(db_path, ticket_id, author="Takaki", status="Aberto", technician="")


def test_technician_none_mantem_o_atual(db_path, asset):
    ticket_id = new_ticket(db_path, technician="Takaki")
    db.update_ticket(db_path, ticket_id, author="X", message="ok", technician=None)
    assert db.get_ticket(db_path, ticket_id)["technician"] == "Takaki"


def test_lista_e_filtra_tickets(db_path, asset):
    baixa = new_ticket(db_path, priority="Baixa", title="Mouse")
    critica = new_ticket(db_path, priority="Crítica", title="Servidor fora")
    fechado = new_ticket(db_path, title="Resolvido ontem")
    db.update_ticket(db_path, fechado, author="X", status="Fechado")

    abertos = [t["id"] for t in db.list_tickets(db_path)]
    assert abertos == [critica, baixa]  # crítica primeiro, fechados de fora
    assert len(db.list_tickets(db_path, scope="todos")) == 3
    assert [t["id"] for t in db.list_tickets(db_path, scope="Fechado")] == [fechado]
    assert [t["id"] for t in db.list_tickets(db_path, search="Servidor")] == [critica]
    assert [t["id"] for t in db.list_tickets(db_path, search=f"#{baixa}")] == [baixa]
    assert [t["id"] for t in db.list_tickets(db_path, search=f"tk-{baixa}")] == [baixa]
    assert [t["id"] for t in db.list_tickets(db_path, scope="encerrados")] == [fechado]
    assert db.open_ticket_counts(db_path) == {"PC-01": 2}


# ------------------------------------------------------------ painel

@pytest.fixture
def web(client, auth, payload):
    client.post("/api/inventory", json=payload, headers=auth)
    set_csrf(client)
    client.post("/login", data={"username": "admin", "password": WEB_PASSWORD, "csrf_token": CSRF})
    set_csrf(client)
    return client


def test_abre_ticket_pelo_painel(web, db_path):
    page = web.get("/tickets/novo?hostname=PC-TESTE-01").get_data(as_text=True)
    assert re.search(r'value="PC-TESTE-01"\s+selected', page)  # device já vem selecionado

    response = web.post("/tickets/novo", data={
        "csrf_token": CSRF, "title": "Tela piscando", "description": "Desde ontem", "asset_hostname": "PC-TESTE-01",
        "category": "Hardware", "priority": "Alta", "technician": "Takaki",
    })
    assert response.status_code == 302
    ticket = db.list_tickets(db_path)[0]
    assert (ticket["title"], ticket["asset_hostname"], ticket["priority"]) == ("Tela piscando", "PC-TESTE-01", "Alta")


def test_formulario_de_ticket_invalido(web, db_path):
    response = web.post("/tickets/novo", data={"csrf_token": CSRF, "title": "x", "description": ""})
    assert response.status_code == 400
    html = response.get_data(as_text=True)
    assert "Título" in html and "obrigatório" in html
    assert db.list_tickets(db_path, scope="todos") == []


def test_ticket_sem_csrf_e_recusado(web, db_path):
    response = web.post("/tickets/novo", data={"title": "Sem token", "description": "x"})
    assert response.status_code == 400
    assert db.list_tickets(db_path, scope="todos") == []


def test_device_mostra_seus_tickets_e_historico(web, db_path):
    ticket_id = db.create_ticket(db_path, title="Bateria viciada", description="Dura 30 min",
                                 asset_hostname="PC-TESTE-01")
    html = web.get("/ativos/PC-TESTE-01").get_data(as_text=True)
    assert "Bateria viciada" in html
    assert f"/tickets/{ticket_id}" in html
    assert "Histórico de alterações" in html
    assert "Ativo cadastrado pela primeira coleta" in html


def test_atualiza_ticket_pelo_painel(web, db_path):
    ticket_id = db.create_ticket(db_path, title="Wi-Fi caindo", description="x", asset_hostname="PC-TESTE-01")
    response = web.post(f"/tickets/{ticket_id}/atualizar", data={
        "csrf_token": CSRF, "author": "Alguém Inventado", "message": "Driver atualizado", "status": "Resolvido",
        "priority": "Média", "technician": "Takaki",
    })
    assert response.status_code == 302
    ticket = db.get_ticket(db_path, ticket_id)
    assert ticket["status"] == "Resolvido"
    assert {u["author"] for u in ticket["updates"][1:]} == {"Administrador"}  # autor é sempre quem está logado
    assert "Driver atualizado" in web.get(f"/tickets/{ticket_id}").get_data(as_text=True)


def test_nota_interna_aparece_so_para_o_suporte(web, db_path):
    ticket_id = db.create_ticket(db_path, title="Impressora", description="x")
    web.post(f"/tickets/{ticket_id}/atualizar", data={"csrf_token": CSRF, "message": "Senha do admin: na pasta X",
                                                      "internal": "1"})
    assert db.get_ticket(db_path, ticket_id)["updates"][-1]["kind"] == "interno"
    assert "Nota interna" in web.get(f"/tickets/{ticket_id}").get_data(as_text=True)
    assert db.get_ticket(db_path, ticket_id, include_internal=False)["updates"][-1]["kind"] != "interno"


def test_titulo_de_ticket_e_escapado(web, db_path):
    ticket_id = db.create_ticket(db_path, title="<img src=x onerror=alert(1)>", description="<script>x</script>")
    html = web.get(f"/tickets/{ticket_id}").get_data(as_text=True)
    assert "<img src=x" not in html and "<script>x</script>" not in html


def test_ticket_inexistente(web):
    assert web.get("/tickets/999").status_code == 404


def test_lista_de_tickets_no_painel(web, db_path):
    db.create_ticket(db_path, title="Servidor fora do ar", description="x", priority="Crítica")
    html = web.get("/tickets").get_data(as_text=True)
    assert "Servidor fora do ar" in html
    assert "Tickets abertos" in web.get("/").get_data(as_text=True)


# ------------------------------------------------------------ API

def test_api_abre_e_lista_tickets(client, auth, payload):
    client.post("/api/inventory", json=payload, headers=auth)
    response = client.post("/api/tickets", headers=auth, json={
        "title": "Disco acima de 90%", "description": "Alerta automático", "hostname": "PC-TESTE-01",
        "priority": "Alta",
    })
    assert response.status_code == 201
    ticket_id = response.get_json()["id"]

    listing = client.get("/api/tickets?hostname=PC-TESTE-01", headers=auth).get_json()["tickets"]
    assert [t["id"] for t in listing] == [ticket_id]

    detail = client.get("/api/assets/PC-TESTE-01", headers=auth).get_json()
    assert detail["tickets"][0]["title"] == "Disco acima de 90%"
    assert detail["history"]


def test_api_tickets_exige_token(client):
    assert client.post("/api/tickets", json={"title": "x"}).status_code == 401
    assert client.get("/api/tickets").status_code == 401


@pytest.mark.parametrize(
    "body, status",
    [({"title": "ok", "description": ""}, 400), ("texto", 400),
     ({"title": "Válido", "description": "x", "hostname": "NAO-EXISTE"}, 404)],
)
def test_api_valida_ticket(client, auth, body, status):
    assert client.post("/api/tickets", headers=auth, json=body).status_code == status


def test_lista_agrupa_por_status(web, db_path):
    andamento = db.create_ticket(db_path, title="Em atendimento", description="x")
    db.update_ticket(db_path, andamento, author="X", status="Em andamento")
    db.create_ticket(db_path, title="Novo chamado", description="x")
    html = web.get("/tickets").get_data(as_text=True)
    assert html.index('aria-label="Aberto"') < html.index('aria-label="Em andamento"')
    assert f"TK-{andamento}" in html


def test_acoes_rapidas_usam_o_usuario_logado(web, db_path):
    ticket_id = db.create_ticket(db_path, title="Monitor sem imagem", description="x")
    page = web.get(f"/tickets/{ticket_id}").get_data(as_text=True)
    assert "Assumir" in page and "Resolver" in page

    web.post(f"/tickets/{ticket_id}/atualizar",
             data={"csrf_token": CSRF, "technician": "Administrador", "status": "Em andamento"})
    ticket = db.get_ticket(db_path, ticket_id)
    assert (ticket["technician"], ticket["status"]) == ("Administrador", "Em andamento")
    assert ticket["updates"][-1]["author"] == "Administrador"

    web.post(f"/tickets/{ticket_id}/atualizar", data={"csrf_token": CSRF, "status": "Resolvido"})
    assert db.get_ticket(db_path, ticket_id)["status"] == "Resolvido"
    assert "Reabrir" in web.get(f"/tickets/{ticket_id}").get_data(as_text=True)


def test_suporte_vincula_e_troca_device_do_ticket(web, db_path, auth, payload):
    payload["hostname"] = "PC-NOVO-02"
    web.post("/api/inventory", json=payload, headers=auth)
    ticket_id = db.create_ticket(db_path, title="Chamado do portal sem device", description="x")

    web.post(f"/tickets/{ticket_id}/atualizar", data={"csrf_token": CSRF, "asset_hostname": "PC-TESTE-01"})
    ticket = db.get_ticket(db_path, ticket_id)
    assert ticket["asset_hostname"] == "PC-TESTE-01"
    assert ticket["updates"][-1]["message"] == "Device: — → PC-TESTE-01"
    assert ticket_id in [t["id"] for t in db.list_tickets(db_path, hostname="PC-TESTE-01")]

    web.post(f"/tickets/{ticket_id}/atualizar", data={"csrf_token": CSRF, "asset_hostname": "PC-NOVO-02"})
    old = [e["summary"] for e in db.get_asset_history(db_path, "PC-TESTE-01")]
    new = [e["summary"] for e in db.get_asset_history(db_path, "PC-NOVO-02")]
    assert any("desvinculado" in s for s in old) and any("vinculado a este device" in s for s in new)

    web.post(f"/tickets/{ticket_id}/atualizar", data={"csrf_token": CSRF, "asset_hostname": ""})
    assert db.get_ticket(db_path, ticket_id)["asset_hostname"] is None


def test_device_inexistente_no_ticket_e_recusado(web, db_path):
    ticket_id = db.create_ticket(db_path, title="X", description="x")
    web.post(f"/tickets/{ticket_id}/atualizar", data={"csrf_token": CSRF, "asset_hostname": "NAO-EXISTE"})
    assert db.get_ticket(db_path, ticket_id)["asset_hostname"] is None


def test_alterar_status_nao_mexe_no_device(db_path, asset):
    ticket_id = db.create_ticket(db_path, title="X", description="x", asset_hostname="PC-01")
    db.update_ticket(db_path, ticket_id, author="Takaki", status="Resolvido")  # asset_hostname=None
    assert db.get_ticket(db_path, ticket_id)["asset_hostname"] == "PC-01"
