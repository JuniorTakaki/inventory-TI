"""Coleta de hardware e sistema (Windows via WMI, Linux via /sys e utilitários do sistema).

Cada função devolve um valor seguro ("Desconhecido", lista vazia) quando a
informação não está disponível, para que uma falha pontual não derrube a coleta.
"""
import getpass
import platform
import re
import shutil
import socket
import subprocess  # nosec B404 - comandos fixos, sem shell e sem entrada do usuário
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

import psutil

try:
    import wmi
except ImportError:  # fora do Windows o módulo não existe
    wmi = None

UNKNOWN = "Desconhecido"
IS_WINDOWS = platform.system() == "Windows"
IS_LINUX = platform.system() == "Linux"


@lru_cache(maxsize=None)
def _wmi(namespace: str = "root\\cimv2"):
    """Conexão WMI reaproveitada (antes era criada uma nova em cada função)."""
    if not IS_WINDOWS or wmi is None:
        return None
    try:
        return wmi.WMI(namespace=namespace)
    except Exception:
        return None


def _run(command: list[str], timeout: int = 30) -> str | None:
    """Executa um comando sem shell e devolve a saída, ou None se falhar."""
    if shutil.which(command[0]) is None:
        return None
    try:
        result = subprocess.run(  # nosec B603 - lista de argumentos fixa
            command, capture_output=True, text=True, timeout=timeout, check=True,
            encoding="utf-8", errors="ignore",
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout


def _read_file(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8", errors="ignore").strip() or None
    except OSError:
        return None


def get_hostname() -> str:
    return platform.node() or socket.gethostname()


def get_device_model() -> str:
    """Fabricante e modelo (ex.: Dell Latitude 5420)."""
    conn = _wmi()
    if conn:
        try:
            system = conn.Win32_ComputerSystem()[0]
            return f"{system.Manufacturer.strip()} {system.Model.strip()}"
        except Exception:
            return UNKNOWN
    if IS_LINUX:
        vendor = _read_file("/sys/class/dmi/id/sys_vendor")
        product = _read_file("/sys/class/dmi/id/product_name")
        if vendor or product:
            return " ".join(part for part in (vendor, product) if part)
    return UNKNOWN


def get_serial_number() -> str:
    conn = _wmi()
    if conn:
        try:
            return conn.Win32_BIOS()[0].SerialNumber.strip() or UNKNOWN
        except Exception:
            return UNKNOWN
    if IS_LINUX:
        # Normalmente exige root para leitura
        return _read_file("/sys/class/dmi/id/product_serial") or UNKNOWN
    return UNKNOWN


def get_os_info() -> tuple[str, str, str]:
    """Retorna (sistema operacional, arquitetura, modelo da CPU)."""
    uname = platform.uname()
    conn = _wmi()
    if conn:
        try:
            os_info = conn.Win32_OperatingSystem()[0]
            cpu = conn.Win32_Processor()[0]
            return os_info.Caption.strip(), os_info.OSArchitecture.strip(), cpu.Name.strip()
        except Exception:
            pass
    os_name = f"{uname.system} {uname.release}"
    if IS_LINUX:
        pretty = _read_file("/etc/os-release")
        match = re.search(r'^PRETTY_NAME="?([^"\n]+)"?', pretty or "", re.MULTILINE)
        if match:
            os_name = match.group(1)
    return os_name, uname.machine, _linux_cpu_model() or platform.processor() or UNKNOWN


def _linux_cpu_model() -> str | None:
    if not IS_LINUX:
        return None
    match = re.search(r"^model name\s*:\s*(.+)$", _read_file("/proc/cpuinfo") or "", re.MULTILINE)
    return match.group(1).strip() if match else None


def get_ram_slots() -> str:
    conn = _wmi()
    if conn:
        try:
            return f"{len(conn.Win32_PhysicalMemory())} slots ocupados"
        except Exception:
            return UNKNOWN
    if IS_LINUX:
        output = _run(["dmidecode", "-t", "memory"])  # precisa de root
        if output:
            return f"{count_occupied_slots(output)} slots ocupados"
    return UNKNOWN


def count_occupied_slots(dmidecode_output: str) -> int:
    """Conta módulos instalados na saída do dmidecode (linhas 'Size:' com tamanho real)."""
    sizes = re.findall(r"^\s*Size:\s*(.+)$", dmidecode_output, re.MULTILINE)
    return sum(1 for size in sizes if re.match(r"\d", size.strip()))


def get_installed_software() -> list[str]:
    if IS_WINDOWS:
        script = (
            "Get-ItemProperty "
            "'HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*',"
            "'HKLM:\\Software\\WOW6432Node\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\*' "
            "-ErrorAction SilentlyContinue | Where-Object DisplayName | "
            "Select-Object -ExpandProperty DisplayName | Sort-Object -Unique"
        )
        output = _run(["powershell", "-NoProfile", "-Command", script], timeout=60)
    elif IS_LINUX:
        output = _run(["dpkg-query", "-W", "-f=${binary:Package}\n"]) or _run(["rpm", "-qa"])
    else:
        output = None
    return sorted({line.strip() for line in (output or "").splitlines() if line.strip()})


def get_storage_health() -> str:
    conn = _wmi()
    if conn:
        try:
            disks = [f"{d.Model.strip()}: {getattr(d, 'Status', UNKNOWN)}" for d in conn.Win32_DiskDrive()]
            return "; ".join(disks) or UNKNOWN
        except Exception:
            return UNKNOWN
    if IS_LINUX:
        output = _run(["smartctl", "-H", "/dev/sda"])
        if output is None:
            return "smartctl indisponível ou sem permissão"
        for line in output.splitlines():
            if "overall-health" in line or "SMART Health Status" in line:
                return line.split(":")[-1].strip()
        return "Sem informação SMART"
    return UNKNOWN


def get_gpu_info() -> str:
    conn = _wmi()
    if conn:
        try:
            return "; ".join(g.Name for g in conn.Win32_VideoController()) or "Nenhuma GPU detectada"
        except Exception:
            return UNKNOWN
    if IS_LINUX:
        output = _run(["lspci"])
        if output is None:
            return UNKNOWN
        gpus = [line.split(": ", 1)[-1] for line in output.splitlines() if "VGA" in line or "3D controller" in line]
        return "; ".join(gpus) or "Nenhuma GPU detectada"
    return UNKNOWN


def get_windows_update_status() -> str:
    conn = _wmi()
    if not conn:
        return "Não aplicável"
    try:
        return f"{len(conn.Win32_QuickFixEngineering())} atualizações instaladas"
    except Exception:
        return UNKNOWN


def _decode_wmi_string(values) -> str:
    return "".join(chr(v) for v in (values or []) if v).strip()


def get_monitors() -> list[dict]:
    """Sempre devolve uma lista (antes podia devolver texto de erro, o que quebrava a GUI)."""
    monitors: list[dict] = []
    conn = _wmi("root\\wmi")
    if conn:
        try:
            for monitor in conn.WmiMonitorID():
                monitors.append({
                    "manufacturer": _decode_wmi_string(monitor.ManufacturerName) or UNKNOWN,
                    "model": _decode_wmi_string(monitor.UserFriendlyName) or UNKNOWN,
                    "serial_number": _decode_wmi_string(monitor.SerialNumberID) or UNKNOWN,
                })
        except Exception:
            return []
    elif IS_LINUX:
        output = _run(["xrandr", "--query"]) or ""
        for line in output.splitlines():
            if " connected" not in line:
                continue
            resolution = re.search(r"(\d+x\d+)\+\d+\+\d+", line)
            monitors.append({
                "device_name": line.split()[0],
                "resolution": resolution.group(1) if resolution else "N/A",
            })
    return monitors


def get_disks() -> list[dict]:
    disks = []
    for partition in psutil.disk_partitions():
        opts = partition.opts.split(",")
        # Pendrives e CD/DVD ficam de fora: entram e saem toda hora e poluiriam o histórico de hardware
        if {"loop", "removable", "cdrom"} & set(opts) or not partition.fstype:
            continue
        if partition.device.startswith("/dev/loop"):
            continue
        try:
            usage = psutil.disk_usage(partition.mountpoint)
        except (PermissionError, OSError):
            continue
        disks.append({
            "device": partition.device,
            "mountpoint": partition.mountpoint,
            "total_gb": round(usage.total / 1024**3, 2),
            "used_gb": round(usage.used / 1024**3, 2),
            "percent_used": usage.percent,
        })
    return disks


def get_mac_address() -> str:
    return ":".join(re.findall("..", f"{uuid.getnode():012x}"))


def get_ip_address() -> str:
    """IP da interface de saída principal.

    gethostbyname(hostname) costuma devolver 127.0.1.1 no Linux; conectar um
    socket UDP não envia nenhum pacote, só pergunta ao SO qual interface usaria.
    """
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return "127.0.0.1"


def get_logged_user() -> str:
    """Quem está usando a máquina.

    No Windows, lê o usuário da sessão no console via WMI: rodando como tarefa agendada (SYSTEM),
    getpass.getuser() devolveria "SYSTEM", e o histórico de rodízio de usuários ficaria errado.
    """
    conn = _wmi()
    if conn:
        try:
            session_user = conn.Win32_ComputerSystem()[0].UserName  # ex.: EMPRESA\\ana.silva
            if session_user:
                return session_user.split("\\")[-1]
        except Exception:
            pass
    try:
        user = getpass.getuser()
    except Exception:
        return UNKNOWN
    return UNKNOWN if user.upper() == "SYSTEM" or user.endswith("$") else user


def get_inventory_data() -> dict:
    """Coleta tudo. Envia só dados da máquina; campos administrativos ficam com a equipe."""
    os_name, architecture, cpu_model = get_os_info()
    return {
        "hostname": get_hostname(),
        "serial_number": get_serial_number(),
        "device_model": get_device_model(),
        "os": os_name,
        "architecture": architecture,
        "cpu_model": cpu_model,
        "cpu_cores_physical": psutil.cpu_count(logical=False),
        "cpu_cores_logical": psutil.cpu_count(logical=True),
        "ram_total_gb": round(psutil.virtual_memory().total / 1024**3, 2),
        "ram_slots": get_ram_slots(),
        "mac_address": get_mac_address(),
        "ip_address": get_ip_address(),
        "logged_user": get_logged_user(),
        "disks": get_disks(),
        "storage_health": get_storage_health(),
        "gpu_info": get_gpu_info(),
        "windows_update_status": get_windows_update_status(),
        "installed_software": get_installed_software(),
        "monitors": get_monitors(),
        "last_updated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
