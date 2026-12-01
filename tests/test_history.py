import pytest

from server import db
from server.history import detect_changes


def summaries(old, new):
    return [change[4] for change in detect_changes(old, new)]


def test_upgrade_de_memoria():
    assert summaries({"ram_total_gb": 7.8}, {"ram_total_gb": 15.7}) == ["Memória RAM: 7.8 GB → 15.7 GB"]


def test_ignora_pequena_variacao_de_memoria():
    assert summaries({"ram_total_gb": 15.70}, {"ram_total_gb": 15.65}) == []


def test_troca_de_cpu_e_serial():
    changes = detect_changes(
        {"cpu_model": "Intel i5", "serial_number": "ABC"}, {"cpu_model": "Intel i7", "serial_number": "XYZ"}
    )
    assert {(c[0], c[1]) for c in changes} == {("hardware", "cpu_model"), ("hardware", "serial_number")}


@pytest.mark.parametrize("old, new", [("Desconhecido", "ABC"), ("ABC", "Desconhecido"), (None, "ABC"), ("ABC", "")])
def test_ignora_valor_nao_coletado(old, new):
    assert detect_changes({"serial_number": old}, {"serial_number": new}) == []


def test_ignora_campo_que_nao_veio_na_coleta():
    assert detect_changes({"cpu_model": "Intel i5"}, {"hostname": "PC"}) == []


def test_usuario_rotativo():
    changes = detect_changes({"logged_user": "ana.silva"}, {"logged_user": "joao.lima"})
    assert changes == [("usuario", "logged_user", "ana.silva", "joao.lima", "Usuário logado: ana.silva → joao.lima")]


def test_rede_e_sistema():
    changes = detect_changes(
        {"ip_address": "10.0.0.5", "os": "Windows 10 Pro"}, {"ip_address": "10.0.0.9", "os": "Windows 11 Pro"}
    )
    assert {c[0] for c in changes} == {"rede"}
    assert len(changes) == 2


def disk(mount, total, used=10.0):
    return {"mountpoint": mount, "device": mount, "total_gb": total, "used_gb": used, "percent_used": 50.0}


def test_troca_de_disco_por_um_maior():
    assert summaries({"disks": [disk("C:\\", 237.5)]}, {"disks": [disk("C:\\", 953.2)]}) == [
        "Disco C:\\ trocado ou redimensionado: 237.5 GB → 953.2 GB"
    ]


def test_disco_adicionado_e_removido():
    old = {"disks": [disk("C:\\", 237.5), disk("E:\\", 100)]}
    new = {"disks": [disk("C:\\", 237.5), disk("D:\\", 931.5)]}
    result = summaries(old, new)
    assert result == ["Disco D:\\ adicionado (931.5 GB)", "Disco E:\\ removido (100.0 GB)"]


def test_uso_de_disco_nao_e_troca():
    assert summaries({"disks": [disk("C:\\", 237.5, used=10)]}, {"disks": [disk("C:\\", 237.5, used=200)]}) == []


def test_primeira_coleta_de_discos_nao_gera_evento():
    assert summaries({"disks": []}, {"disks": [disk("C:\\", 237.5)]}) == []


def test_troca_de_monitor():
    old = {"monitors": [{"manufacturer": "DEL", "model": "P2422H", "serial_number": "A1"}]}
    new = {"monitors": [{"manufacturer": "LEN", "model": "T24i", "serial_number": "B2"}]}
    assert summaries(old, new) == ["Monitor conectado: LEN T24i (S/N B2)", "Monitor desconectado: DEL P2422H (S/N A1)"]


def test_softwares_instalados_e_removidos():
    changes = detect_changes({"installed_software": ["7-Zip", "Zoom"]}, {"installed_software": ["7-Zip", "Slack"]})
    assert len(changes) == 1
    category, field, removed, added, summary = changes[0]
    assert category == "software"
    assert summary == "Softwares: 1 instalado(s): Slack; 1 removido(s): Zoom"
    assert removed == '["Zoom"]' and added == '["Slack"]'


def test_resumo_de_muitos_softwares_e_abreviado():
    new = [f"App {i:02d}" for i in range(8)]
    assert summaries({"installed_software": ["Base"]}, {"installed_software": ["Base", *new]}) == [
        "Softwares: 8 instalado(s): App 00, App 01, App 02, App 03, App 04 e mais 3"
    ]


def test_primeira_lista_de_softwares_nao_gera_evento():
    assert summaries({"installed_software": []}, {"installed_software": ["7-Zip"]}) == []


# ------------------------------------------------------ gravação no banco

def test_coletas_geram_historico_no_banco(db_path):
    db.init_db(db_path)
    db.upsert_inventory(db_path, {"hostname": "PC-01", "ram_total_gb": 8.0, "logged_user": "ana"})
    db.upsert_inventory(db_path, {"hostname": "PC-01", "ram_total_gb": 16.0, "logged_user": "ana"})
    db.upsert_inventory(db_path, {"hostname": "PC-01", "ram_total_gb": 16.0, "logged_user": "ana"})  # sem mudança

    history = db.get_asset_history(db_path, "PC-01")
    assert [e["summary"] for e in history] == ["Memória RAM: 8.0 GB → 16.0 GB", "Ativo cadastrado pela primeira coleta"]
    assert history[0]["source"] == "agente"


def test_historico_registra_status_e_dados_administrativos(db_path):
    db.init_db(db_path)
    db.upsert_inventory(db_path, {"hostname": "PC-01"})
    db.update_status(db_path, "PC-01", "Em manutenção", "Troca de tela", "Takaki")
    db.update_manual_fields(db_path, "PC-01", {"usuario_designado": "Ana", "custo": 4500.5}, source="Takaki")
    db.update_manual_fields(db_path, "PC-01", {"usuario_designado": "Ana", "custo": 4500.5})  # sem mudança

    events = {(e["category"], e["summary"]) for e in db.get_asset_history(db_path, "PC-01")}
    assert ("administrativo", "Status: Em uso → Em manutenção") in events
    assert ("usuario", "Usuário designado: — → Ana") in events
    assert ("administrativo", "Custo: — → 4500,50") in events
    assert len(events) == 4  # cadastro + 3 mudanças


def test_lista_de_softwares_completa_no_historico(db_path):
    db.init_db(db_path)
    db.upsert_inventory(db_path, {"hostname": "PC-01", "installed_software": ["A"]})
    db.upsert_inventory(db_path, {"hostname": "PC-01", "installed_software": ["B"]})
    event = db.get_asset_history(db_path, "PC-01")[0]
    assert event["added"] == ["B"] and event["removed"] == ["A"]
