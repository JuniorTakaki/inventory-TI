"""Detecção do que mudou entre duas coletas de uma máquina.

As funções aqui são puras (não tocam no banco): recebem o estado anterior e o
novo e devolvem a lista de mudanças. O módulo db.py grava o resultado.
"""
import json

# Valores que significam "não coletado". Mudança de/para eles não é registrada,
# para uma falha pontual de coleta não aparecer como troca de componente.
UNKNOWN_VALUES = {None, "", "Desconhecido", "N/A", "Não aplicável", "Não disponível"}

RAM_TOLERANCE_GB = 0.5   # variações pequenas vêm de memória reservada, não de troca de pente
DISK_TOLERANCE_GB = 1.0  # idem para o tamanho reportado do disco
SOFTWARE_PREVIEW = 5

CATEGORY_LABELS = {
    "cadastro": "Cadastro",
    "hardware": "Hardware",
    "usuario": "Usuário",
    "software": "Software",
    "rede": "Rede e sistema",
    "administrativo": "Administrativo",
    "ticket": "Ticket",
}

TRACKED_FIELDS = {
    "hardware": {
        "device_model": "Modelo",
        "serial_number": "Número de série",
        "cpu_model": "CPU",
        "cpu_cores_physical": "Núcleos físicos",
        "cpu_cores_logical": "Threads",
        "ram_total_gb": "Memória RAM",
        "ram_slots": "Slots de memória",
        "gpu_info": "GPU",
        "storage_health": "Saúde do armazenamento",
    },
    "usuario": {"logged_user": "Usuário logado"},
    "rede": {
        "ip_address": "Endereço IP",
        "mac_address": "Endereço MAC",
        "os": "Sistema operacional",
        "architecture": "Arquitetura",
        "windows_update_status": "Windows Update",
    },
}

MANUAL_LABELS = {
    "id_patrimonio": "ID de patrimônio",
    "fabricante": "Fabricante",
    "fornecedor": "Fornecedor",
    "local_fisico": "Local físico",
    "centro_custo": "Centro de custo",
    "usuario_designado": "Usuário designado",
    "departamento": "Departamento",
    "data_compra": "Data da compra",
    "garantia_venc": "Vencimento da garantia",
    "custo": "Custo",
}


def _known(value) -> bool:
    return value not in UNKNOWN_VALUES


def _format(field: str, value) -> str:
    if field == "ram_total_gb":
        return f"{float(value):.1f} GB"
    return str(value)


def _scalar_changes(old: dict, new: dict) -> list[tuple]:
    changes = []
    for category, fields in TRACKED_FIELDS.items():
        for field, label in fields.items():
            if field not in new:
                continue
            before, after = old.get(field), new.get(field)
            if not (_known(before) and _known(after)):
                continue
            if field == "ram_total_gb":
                try:
                    if abs(float(before) - float(after)) < RAM_TOLERANCE_GB:
                        continue
                except (TypeError, ValueError):
                    continue
            elif str(before) == str(after):
                continue
            summary = f"{label}: {_format(field, before)} → {_format(field, after)}"
            changes.append((category, field, str(before), str(after), summary))
    return changes


def _disk_key(disk: dict):
    return disk.get("mountpoint") or disk.get("device")


def _disk_size(disk: dict) -> str:
    total = disk.get("total_gb")
    return f"{float(total):.1f} GB" if isinstance(total, (int, float)) else "tamanho desconhecido"


def _disk_changes(old_disks: list, new_disks: list) -> list[tuple]:
    old = {_disk_key(d): d for d in old_disks if isinstance(d, dict) and _disk_key(d)}
    new = {_disk_key(d): d for d in new_disks if isinstance(d, dict) and _disk_key(d)}
    if not old:  # primeira coleta com discos: nada para comparar
        return []
    changes = []
    for key in sorted(new.keys() - old.keys()):
        changes.append(("hardware", "disks", None, json.dumps(new[key]),
                        f"Disco {key} adicionado ({_disk_size(new[key])})"))
    for key in sorted(old.keys() - new.keys()):
        changes.append(("hardware", "disks", json.dumps(old[key]), None,
                        f"Disco {key} removido ({_disk_size(old[key])})"))
    for key in sorted(old.keys() & new.keys()):
        before, after = old[key].get("total_gb"), new[key].get("total_gb")
        if isinstance(before, (int, float)) and isinstance(after, (int, float)):
            if abs(before - after) >= DISK_TOLERANCE_GB:
                changes.append(("hardware", "disks", json.dumps(old[key]), json.dumps(new[key]),
                                f"Disco {key} trocado ou redimensionado: {before:.1f} GB → {after:.1f} GB"))
    return changes


def describe_monitor(monitor: dict) -> str:
    if monitor.get("device_name"):
        return str(monitor["device_name"])
    text = f"{monitor.get('manufacturer', '')} {monitor.get('model', '')}".strip() or "Monitor"
    serial = monitor.get("serial_number")
    if serial and serial not in UNKNOWN_VALUES:
        text += f" (S/N {serial})"
    return text


def _monitor_changes(old_monitors: list, new_monitors: list) -> list[tuple]:
    old = {describe_monitor(m) for m in old_monitors if isinstance(m, dict)}
    new = {describe_monitor(m) for m in new_monitors if isinstance(m, dict)}
    changes = [("hardware", "monitors", None, name, f"Monitor conectado: {name}") for name in sorted(new - old)]
    changes += [("hardware", "monitors", name, None, f"Monitor desconectado: {name}") for name in sorted(old - new)]
    return changes


def _preview(names: list[str]) -> str:
    shown = ", ".join(names[:SOFTWARE_PREVIEW])
    extra = len(names) - SOFTWARE_PREVIEW
    return f"{shown} e mais {extra}" if extra > 0 else shown


def _software_changes(old_list: list, new_list: list) -> list[tuple]:
    old, new = {str(s) for s in old_list}, {str(s) for s in new_list}
    if not old:  # sem lista anterior, a primeira coleta viraria centenas de "instalações"
        return []
    added, removed = sorted(new - old), sorted(old - new)
    if not added and not removed:
        return []
    parts = []
    if added:
        parts.append(f"{len(added)} instalado(s): {_preview(added)}")
    if removed:
        parts.append(f"{len(removed)} removido(s): {_preview(removed)}")
    summary = "Softwares: " + "; ".join(parts)
    return [("software", "installed_software", json.dumps(removed), json.dumps(added), summary)]


def detect_changes(old: dict, new: dict) -> list[tuple]:
    """Compara duas coletas. Cada mudança é (categoria, campo, antes, depois, resumo).

    Só compara campos presentes na coleta nova; listas antigas já vêm decodificadas.
    """
    changes = _scalar_changes(old, new)
    if "disks" in new:
        changes += _disk_changes(old.get("disks") or [], new.get("disks") or [])
    if "monitors" in new:
        changes += _monitor_changes(old.get("monitors") or [], new.get("monitors") or [])
    if "installed_software" in new:
        changes += _software_changes(old.get("installed_software") or [], new.get("installed_software") or [])
    return changes
