"""Relatório do inventário no terminal: python -m server.report"""
from server import db
from server.config import load_settings


def print_report(db_path) -> None:
    assets = db.list_assets(db_path)
    if not assets:
        print("Nenhum ativo encontrado no inventário.")
        return

    print("=" * 100)
    print("INVENTÁRIO DE ATIVOS DE TI".center(100))
    print("=" * 100)
    for summary in assets:
        asset = db.get_asset(db_path, summary["hostname"])
        print(f"Hostname: {asset['hostname']}  [{asset.get('status') or '-'}]")
        print(f"  Modelo: {asset.get('device_model') or 'Desconhecido'}")
        print(f"  SO: {asset.get('os')} ({asset.get('architecture')})")
        print(f"  IP: {asset.get('ip_address') or '-':<15} | MAC: {asset.get('mac_address') or '-'}")
        print(
            f"  CPU: {asset.get('cpu_model')} "
            f"({asset.get('cpu_cores_physical')} núcleos / {asset.get('cpu_cores_logical')} threads)"
        )
        print(f"  RAM: {asset.get('ram_total_gb')} GB")
        for disk in asset["disks"]:
            print(
                f"  Disco {disk.get('mountpoint')}: {disk.get('total_gb', 0):.2f} GB "
                f"(usado {disk.get('used_gb', 0):.2f} GB - {disk.get('percent_used', 0)}%)"
            )
        print(f"  Última coleta: {asset.get('last_updated')}")
        print("-" * 100)


if __name__ == "__main__":
    print_report(load_settings().db_path)
