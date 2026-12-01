import sqlite3

import pytest

from server import db


def test_migra_banco_da_versao_antiga(tmp_path):
    """Um banco criado pela versão anterior ganha as colunas novas sem perder dados."""
    path = tmp_path / "antigo.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE assets (hostname TEXT PRIMARY KEY, os TEXT, installed_software TEXT)")
    conn.execute("INSERT INTO assets VALUES ('PC-ANTIGO', 'Windows 10', '7-Zip; Notepad++')")
    conn.commit()
    conn.close()

    db.init_db(path)

    asset = db.get_asset(path, "PC-ANTIGO")
    assert asset["os"] == "Windows 10"
    assert asset["installed_software"] == ["7-Zip", "Notepad++"]  # formato antigo "; " ainda é lido
    assert "logged_user" in asset


@pytest.mark.parametrize(
    "value, expected",
    [(None, []), ("", []), ('["a", "b"]', ["a", "b"]), ("a; b", ["a", "b"]), ('"texto"', []), (["x"], ["x"])],
)
def test_decode_list(value, expected):
    assert db.decode_list(value) == expected


def test_update_status_valida_entradas(db_path):
    db.init_db(db_path)
    db.upsert_inventory(db_path, {"hostname": "PC-01"})

    with pytest.raises(ValueError):
        db.update_status(db_path, "PC-01", "Status inventado")
    with pytest.raises(ValueError):
        db.update_status(db_path, "PC-01", "Em uso", description="Limpeza", technician="")
    with pytest.raises(LookupError):
        db.update_status(db_path, "NAO-EXISTE", "Em uso")


def test_update_status_registra_manutencao(db_path):
    db.init_db(db_path)
    db.upsert_inventory(db_path, {"hostname": "PC-01"})
    db.update_status(db_path, "PC-01", "Em manutenção", "Formatação", "Takaki")

    asset = db.get_asset(db_path, "PC-01")
    logs = db.get_maintenance_logs(db_path, "PC-01")
    assert asset["status"] == "Em manutenção"
    assert asset["ultima_manutencao"]
    assert logs[0]["technician"] == "Takaki"
