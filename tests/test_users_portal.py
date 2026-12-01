import pytest

from server import db
from server.app import create_app
from server.config import Settings
from tests.conftest import TOKEN, WEB_PASSWORD
from tests.test_web import CSRF, set_csrf

USER_PASSWORD = "senha-da-ana-123"


def login_as(client, username, password):
    set_csrf(client)
    response = client.post("/login", data={"username": username, "password": password, "csrf_token": CSRF})
    set_csrf(client)
    return response


@pytest.fixture
def ana(app, db_path):
    """Usuária comum, com um notebook designado a ela."""
    user_id = db.create_user(db_path, username="ana.silva", name="Ana Silva", password=USER_PASSWORD,
                             role="usuario")
    db.upsert_inventory(db_path, {"hostname": "NB-ANA-01", "logged_user": "ana.silva"})
    db.upsert_inventory(db_path, {"hostname": "PC-OUTRO-02", "logged_user": "joao"})
    return user_id


@pytest.fixture
def portal(client, ana):
    login_as(client, "ana.silva", USER_PASSWORD)
    return client


# ------------------------------------------------------------ usuários e login

def test_admin_inicial_criado_uma_vez(db_path):
    create_app(Settings(db_path=db_path, api_token=TOKEN, web_password=WEB_PASSWORD))
    create_app(Settings(db_path=db_path, api_token=TOKEN, web_password="outra-senha-qualquer"))
    users = db.list_users(db_path)
    assert [(u["username"], u["role"]) for u in users] == [("admin", "suporte")]
    assert db.authenticate(db_path, "admin", WEB_PASSWORD)  # a segunda senha não substituiu a primeira


def test_admin_criado_mesmo_com_usuarios_comuns_ja_cadastrados(db_path):
    """Se só existem usuários comuns, o suporte inicial ainda é criado (ninguém fica trancado fora)."""
    db.init_db(db_path)
    db.create_user(db_path, username="teste", name="Teste", password="teste1234", role="usuario")
    create_app(Settings(db_path=db_path, api_token=TOKEN, web_password=WEB_PASSWORD))
    assert db.authenticate(db_path, "admin", WEB_PASSWORD)["role"] == "suporte"
    assert db.authenticate(db_path, "teste", "teste1234")["role"] == "usuario"


def test_senha_curta_no_env_avisa_na_tela_de_login(db_path):
    db.init_db(db_path)
    db.create_user(db_path, username="teste", name="Teste", password="teste1234", role="usuario")
    client = create_app(Settings(db_path=db_path, api_token=TOKEN, web_password="1234")).test_client()
    assert not db.has_active_support(db_path)
    assert "Nenhum usuário de suporte ativo" in client.get("/login").get_data(as_text=True)


def test_senha_guardada_como_hash(app, db_path):
    with db.connect(db_path) as conn:
        stored = conn.execute("SELECT password_hash FROM users WHERE username = 'admin'").fetchone()[0]
    assert WEB_PASSWORD not in stored
    assert "password_hash" not in db.get_user(db_path, 1)


def test_suporte_cria_usuario_pelo_painel(client, db_path):
    login_as(client, "admin", WEB_PASSWORD)
    response = client.post("/usuarios", data={
        "csrf_token": CSRF, "name": "João Lima", "username": "Joao.Lima", "role": "usuario", "password": "12345678",
    })
    assert response.status_code == 302
    assert db.authenticate(db_path, "joao.lima", "12345678")["role"] == "usuario"  # usuário salvo em minúsculas


@pytest.mark.parametrize("changes", [{"username": "a"}, {"password": "curta"}, {"role": "root"}, {"email": "x@"}])
def test_valida_cadastro_de_usuario(client, db_path, changes):
    login_as(client, "admin", WEB_PASSWORD)
    data = {"csrf_token": CSRF, "name": "Teste", "username": "teste", "role": "usuario", "password": "12345678"}
    data.update(changes)
    assert client.post("/usuarios", data=data).status_code == 400
    assert len(db.list_users(db_path)) == 1


def test_usuario_duplicado(client, db_path, ana):
    login_as(client, "admin", WEB_PASSWORD)
    response = client.post("/usuarios", data={"csrf_token": CSRF, "name": "Outra Ana", "username": "ana.silva",
                                              "role": "usuario", "password": "12345678"})
    assert "já existe" in response.get_data(as_text=True)


def test_usuario_desativado_perde_acesso(client, db_path, ana):
    login_as(client, "ana.silva", USER_PASSWORD)
    assert client.get("/portal").status_code == 200
    db.set_user_active(db_path, ana, False)
    assert client.get("/portal").status_code == 302  # sessão derrubada na próxima requisição
    assert login_as(client, "ana.silva", USER_PASSWORD).status_code == 401


def test_suporte_nao_desativa_a_si_mesmo(client, db_path):
    login_as(client, "admin", WEB_PASSWORD)
    client.post("/usuarios/1/ativo", data={"csrf_token": CSRF})
    assert db.get_user(db_path, 1)["active"] == 1


def test_troca_de_senha(portal, db_path, ana):
    response = portal.post("/conta", data={"csrf_token": CSRF, "current_password": "errada",
                                           "new_password": "nova-senha-123", "confirm_password": "nova-senha-123"})
    assert "senha atual está incorreta" in response.get_data(as_text=True)
    response = portal.post("/conta", data={"csrf_token": CSRF, "current_password": USER_PASSWORD,
                                           "new_password": "nova-senha-123", "confirm_password": "nova-senha-123"})
    assert response.status_code == 302
    assert db.authenticate(db_path, "ana.silva", "nova-senha-123")


# ------------------------------------------------------------ permissões

def test_usuario_comum_vai_para_o_portal(client, ana):
    response = login_as(client, "ana.silva", USER_PASSWORD)
    assert response.headers["Location"] == "/portal"


@pytest.mark.parametrize("path", ["/", "/tickets", "/usuarios", "/ativos/NB-ANA-01", "/tickets/novo"])
def test_usuario_comum_nao_ve_telas_do_suporte(portal, path):
    response = portal.get(path)
    assert response.status_code == 302 and response.headers["Location"] == "/portal"


def test_usuario_comum_nao_executa_acoes_do_suporte(portal, db_path):
    ticket_id = db.create_ticket(db_path, title="Qualquer", description="x")
    response = portal.post(f"/tickets/{ticket_id}/atualizar", data={"csrf_token": CSRF, "status": "Fechado"})
    assert response.status_code == 403
    assert portal.post("/usuarios", data={"csrf_token": CSRF, "name": "X", "username": "hacker",
                                          "role": "suporte", "password": "12345678"}).status_code == 403
    assert db.get_ticket(db_path, ticket_id)["status"] == "Aberto"


def test_suporte_e_redirecionado_do_portal(client):
    login_as(client, "admin", WEB_PASSWORD)
    assert client.get("/portal").headers["Location"] == "/"


# ------------------------------------------------------------ portal

def test_abre_chamado_pelo_portal(portal, db_path, ana):
    page = portal.get("/portal/novo").get_data(as_text=True)
    assert "NB-ANA-01" in page and "PC-OUTRO-02" not in page  # só os computadores dela

    response = portal.post("/portal/novo", data={
        "csrf_token": CSRF, "title": "Outlook não abre", "description": "Erro ao iniciar", "category": "Software",
        "priority": "Alta", "asset_hostname": "NB-ANA-01", "technician": "tentando escolher",
    })
    assert response.status_code == 302
    ticket = db.list_tickets(db_path)[0]
    assert ticket["requester_user_id"] == ana
    assert (ticket["requester"], ticket["asset_hostname"]) == ("Ana Silva", "NB-ANA-01")
    assert ticket["technician"] is None


def test_portal_nao_vincula_computador_de_outra_pessoa(portal, db_path):
    portal.post("/portal/novo", data={"csrf_token": CSRF, "title": "Teste", "description": "x",
                                      "asset_hostname": "PC-OUTRO-02"})
    assert db.list_tickets(db_path)[0]["asset_hostname"] is None


def test_portal_lista_so_os_proprios_chamados(portal, db_path, ana):
    db.create_ticket(db_path, title="Meu chamado", description="x", requester_user_id=ana)
    db.create_ticket(db_path, title="Chamado de outra pessoa", description="x")
    html = portal.get("/portal").get_data(as_text=True)
    assert "Meu chamado" in html and "Chamado de outra pessoa" not in html


def test_portal_nao_abre_chamado_de_outra_pessoa(portal, db_path):
    other = db.create_ticket(db_path, title="Segredo", description="x")
    assert portal.get(f"/portal/chamados/{other}").status_code == 404
    response = portal.post(f"/portal/chamados/{other}/responder", data={"csrf_token": CSRF, "message": "oi"})
    assert response.status_code == 404


def test_portal_esconde_notas_internas(portal, db_path, ana):
    ticket_id = db.create_ticket(db_path, title="Wi-Fi", description="x", requester_user_id=ana)
    db.update_ticket(db_path, ticket_id, author="Takaki", message="Usuária sempre reclama", internal=True)
    db.update_ticket(db_path, ticket_id, author="Takaki", message="Já estamos verificando", status="Em andamento")
    html = portal.get(f"/portal/chamados/{ticket_id}").get_data(as_text=True)
    assert "Já estamos verificando" in html
    assert "Usuária sempre reclama" not in html
    assert "Status: Aberto → Em andamento" in html


def test_resposta_do_usuario_e_reabertura(portal, db_path, ana):
    ticket_id = db.create_ticket(db_path, title="VPN", description="x", requester_user_id=ana)
    portal.post(f"/portal/chamados/{ticket_id}/responder", data={"csrf_token": CSRF, "message": "Voltou a cair"})
    ticket = db.get_ticket(db_path, ticket_id)
    assert ticket["updates"][-1]["author"] == "Ana Silva" and ticket["status"] == "Aberto"

    db.update_ticket(db_path, ticket_id, author="Takaki", status="Resolvido")
    portal.post(f"/portal/chamados/{ticket_id}/responder",
                data={"csrf_token": CSRF, "message": "O problema voltou", "reopen": "1"})
    assert db.get_ticket(db_path, ticket_id)["status"] == "Aberto"


def test_chamado_do_portal_aparece_para_o_suporte(client, db_path, ana):
    ticket_id = db.create_ticket(db_path, title="Teclado", description="x", requester_user_id=ana,
                                 requester="Ana Silva")
    login_as(client, "admin", WEB_PASSWORD)
    html = client.get(f"/tickets/{ticket_id}").get_data(as_text=True)
    assert "Portal do usuário" in html and "@ana.silva" in html


def test_portal_nao_altera_device_do_chamado(portal, db_path, ana):
    ticket_id = db.create_ticket(db_path, title="Meu", description="x", requester_user_id=ana)
    portal.post(f"/portal/chamados/{ticket_id}/responder",
                data={"csrf_token": CSRF, "message": "oi", "asset_hostname": "PC-OUTRO-02"})
    assert db.get_ticket(db_path, ticket_id)["asset_hostname"] is None


def test_device_do_solicitante_aparece_primeiro(client, db_path, ana):
    ticket_id = db.create_ticket(db_path, title="Do portal", description="x", requester_user_id=ana)
    login_as(client, "admin", WEB_PASSWORD)
    html = client.get(f"/tickets/{ticket_id}").get_data(as_text=True)
    assert html.index('label="Do solicitante"') < html.index("NB-ANA-01") < html.index('label="Todos os devices"')


def test_usuario_duplicado_em_corrida_vira_erro_tratado(db_path, monkeypatch):
    """Dois processos criando o mesmo usuário: o segundo recebe ValueError, não IntegrityError."""
    db.init_db(db_path)
    db.create_user(db_path, username="admin", name="A", password="12345678", role="suporte")
    real_connect = db.connect

    class SkipCheck:  # faz a checagem "já existe?" não achar nada, como numa corrida
        def __init__(self, conn):
            self.conn = conn

        def execute(self, sql, params=()):
            if sql.startswith("SELECT 1 FROM users"):
                return self.conn.execute("SELECT 1 WHERE 0")
            return self.conn.execute(sql, params)

    from contextlib import contextmanager

    @contextmanager
    def racing_connect(path):
        with real_connect(path) as conn:
            yield SkipCheck(conn)

    monkeypatch.setattr(db, "connect", racing_connect)
    with pytest.raises(ValueError, match="já existe"):
        db.create_user(db_path, username="admin", name="B", password="12345678", role="suporte")
