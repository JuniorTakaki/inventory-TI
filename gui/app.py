"""Interface desktop do inventário.

Lê o mesmo banco da API pelo módulo server.db, então o schema é um só.
O botão de coleta roda o agente (python -m agent), que envia os dados pela API;
por isso a API precisa estar no ar para a coleta funcionar.
"""
import datetime
import sqlite3
import subprocess  # nosec B404 - executa apenas o próprio agente do projeto
import sys
import tkinter as tk
from tkinter import messagebox, ttk

from server import db
from server.config import BASE_DIR, load_settings

FONT = "Segoe UI"
MAIN_COLUMNS = ("Hostname", "Modelo", "Status", "SO", "IP", "Usuário", "Última coleta")


def format_datetime(iso_string) -> str:
    if not iso_string:
        return "N/A"
    try:
        value = datetime.datetime.fromisoformat(iso_string)
    except (ValueError, TypeError):
        return str(iso_string)
    if value.tzinfo is not None:
        value = value.astimezone()  # mostra no fuso local
    return value.strftime("%d/%m/%Y às %H:%M:%S")


def describe_monitor(monitor: dict) -> str:
    if "device_name" in monitor:  # formato coletado no Linux
        return f"{monitor['device_name']} ({monitor.get('resolution', 'N/A')})"
    info = f"{monitor.get('manufacturer', '')} {monitor.get('model', '')}".strip()
    serial = monitor.get("serial_number")
    if serial and serial != "Desconhecido":
        info += f" (S/N: {serial})"
    return info or "Desconhecido"


def add_field(parent, title, value, row) -> None:
    parent.columnconfigure(1, weight=1)
    ttk.Label(parent, text=title, font=(FONT, 10, "bold")).grid(row=row, column=0, sticky="nw", padx=5, pady=3)
    ttk.Label(parent, text="" if value is None else str(value), wraplength=350, justify="left").grid(
        row=row, column=1, sticky="w", padx=5, pady=3
    )


class InventoryApp:
    def __init__(self, root: tk.Tk, db_path):
        self.root = root
        self.db_path = db_path
        self.detail_windows: dict[str, tk.Toplevel] = {}
        db.init_db(db_path)
        self._build_main_window()
        self.load_assets()

    # ---------- janela principal ----------
    def _build_main_window(self) -> None:
        self.root.title("Inventário de TI")
        self.root.geometry("1200x700")
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview.Heading", font=(FONT, 10, "bold"))

        frame = ttk.Frame(self.root, padding="10")
        frame.pack(fill="both", expand=True)

        top = ttk.Frame(frame)
        top.pack(fill="x", pady=(0, 10))
        self.search_var = tk.StringVar()
        search_entry = ttk.Entry(top, textvariable=self.search_var, width=40)
        search_entry.pack(side="left", padx=(0, 5))
        search_entry.bind("<Return>", self.search)
        ttk.Button(top, text="Pesquisar", command=self.search).pack(side="left")
        ttk.Button(top, text="Coletar/Atualizar Dados", command=self.run_collector).pack(side="left", padx=5)
        ttk.Button(top, text="Sair", command=self.root.destroy).pack(side="right")

        self.tree = ttk.Treeview(frame, columns=MAIN_COLUMNS, show="headings")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        for column in MAIN_COLUMNS:
            self.tree.heading(column, text=column)
            self.tree.column(column, width=150, anchor="w")
        self.tree.tag_configure("evenrow", background="#f0f0f0")
        self.tree.tag_configure("oddrow", background="#ffffff")
        self.tree.bind("<Double-1>", self.open_details)

    def load_assets(self, search: str = "") -> None:
        self.tree.delete(*self.tree.get_children())
        try:
            assets = db.list_assets(self.db_path, search)
        except sqlite3.Error as exc:
            messagebox.showerror("Erro", f"Erro ao carregar inventário:\n{exc}")
            return
        for index, asset in enumerate(assets):
            self.tree.insert("", "end", tags=("evenrow" if index % 2 == 0 else "oddrow",), values=(
                asset["hostname"], asset["device_model"], asset["status"], asset["os"], asset["ip_address"],
                asset["usuario_designado"] or asset["logged_user"], format_datetime(asset["last_updated"]),
            ))

    def search(self, event=None) -> None:
        self.load_assets(self.search_var.get().strip())

    def run_collector(self) -> None:
        try:
            result = subprocess.run(  # nosec B603 - comando fixo: o agente deste projeto
                [sys.executable, "-m", "agent"], cwd=BASE_DIR, capture_output=True, text=True, timeout=300
            )
        except (OSError, subprocess.SubprocessError) as exc:
            messagebox.showerror("Erro", f"Não foi possível executar o agente:\n{exc}")
            return
        if result.returncode != 0:
            details = (result.stderr or result.stdout or "").strip()[-800:]
            messagebox.showerror("Erro", f"A coleta falhou. A API está no ar?\n\n{details}")
            return
        messagebox.showinfo("Atualização", "Inventário atualizado com sucesso!")
        self.search()

    # ---------- janela de detalhes ----------
    def open_details(self, event=None) -> None:
        selected = self.tree.focus()
        if not selected:
            return
        hostname = self.tree.item(selected, "values")[0]

        window = self.detail_windows.get(hostname)
        if window is not None and window.winfo_exists():
            window.lift()
            window.focus_force()
            return

        window = tk.Toplevel(self.root)
        window.title(f"Propriedades de {hostname}")
        window.geometry("900x700")
        window.protocol("WM_DELETE_WINDOW", lambda: self._close_details(hostname, window))
        self.detail_windows[hostname] = window
        self.render_details(window, hostname)

    def _close_details(self, hostname, window) -> None:
        self.detail_windows.pop(hostname, None)
        window.destroy()

    def render_details(self, window, hostname) -> None:
        for widget in window.winfo_children():
            widget.destroy()

        asset = db.get_asset(self.db_path, hostname)
        if asset is None:
            messagebox.showerror("Erro", "Ativo não encontrado.", parent=window)
            self._close_details(hostname, window)
            return

        notebook = ttk.Notebook(window)
        notebook.pack(fill="both", expand=True, padx=10, pady=10)
        self._tab_status(notebook, window, asset)
        self._tab_identification(notebook, asset)
        self._tab_specs(notebook, asset)
        self._tab_purchase(notebook, asset)
        self._tab_location(notebook, asset)
        self._tab_software(notebook, asset)

    def _tab_status(self, notebook, window, asset) -> None:
        hostname = asset["hostname"]
        tab = ttk.Frame(notebook, padding="10")
        notebook.add(tab, text="Status e Manutenção")

        form = ttk.Frame(tab)
        form.pack(fill="x", padx=10, pady=10)
        ttk.Label(form, text="Status do Ativo:", font=(FONT, 10, "bold")).grid(row=0, column=0, sticky="w", pady=5)
        current = asset.get("status") if asset.get("status") in db.STATUS_OPTIONS else db.STATUS_OPTIONS[0]
        status_var = tk.StringVar(value=current)
        ttk.Combobox(form, textvariable=status_var, values=db.STATUS_OPTIONS, state="readonly", width=30).grid(
            row=0, column=1, sticky="w", pady=5
        )
        ttk.Separator(tab, orient="horizontal").pack(fill="x", padx=10, pady=15)

        new_log = ttk.LabelFrame(tab, text=" Adicionar Novo Relatório de Manutenção ", padding="10")
        new_log.pack(fill="x", padx=10, pady=5)
        ttk.Label(new_log, text="Descrição do Serviço:").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 5))
        desc_text = tk.Text(new_log, height=5, width=60, font=(FONT, 10), relief="solid", borderwidth=1)
        desc_text.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        ttk.Label(new_log, text="Técnico:").grid(row=2, column=0, sticky="w", pady=5)
        tech_var = tk.StringVar()
        ttk.Entry(new_log, textvariable=tech_var, width=32).grid(row=2, column=1, sticky="w", pady=5)
        ttk.Button(
            new_log,
            text="Salvar Alterações e Adicionar Relatório",
            command=lambda: self.save_status(
                hostname, status_var.get(), desc_text.get("1.0", "end-1c").strip(), tech_var.get().strip(), window
            ),
        ).grid(row=3, column=0, columnspan=2, pady=10)

        history = ttk.LabelFrame(tab, text=" Histórico de Manutenções ", padding="10")
        history.pack(fill="both", expand=True, padx=10, pady=10)
        log_columns = ("Data", "Técnico", "Descrição")
        log_tree = ttk.Treeview(history, columns=log_columns, show="headings", height=5)
        log_tree.pack(fill="both", expand=True, side="left")
        log_scroll = ttk.Scrollbar(history, orient="vertical", command=log_tree.yview)
        log_scroll.pack(side="right", fill="y")
        log_tree.configure(yscrollcommand=log_scroll.set)
        for column, width in zip(log_columns, (120, 150, 400)):
            log_tree.heading(column, text=column)
            log_tree.column(column, width=width)
        for log in db.get_maintenance_logs(self.db_path, hostname):
            log_tree.insert("", "end", values=(log["maintenance_date"], log["technician"], log["description"]))

    def _two_columns(self, notebook, title, left_fields, right_fields) -> None:
        tab = ttk.Frame(notebook, padding="10")
        notebook.add(tab, text=title)
        tab.columnconfigure((0, 1), weight=1)
        for column, fields in enumerate((left_fields, right_fields)):
            frame = ttk.Frame(tab)
            frame.grid(row=0, column=column, sticky="new", padx=(0, 10) if column == 0 else (10, 0))
            for row, (label, value) in enumerate(fields):
                add_field(frame, label, value, row)

    def _tab_identification(self, notebook, asset) -> None:
        self._two_columns(
            notebook, "Identificação",
            [("ID Patrimônio:", asset.get("id_patrimonio")), ("Número de Série:", asset.get("serial_number"))],
            [("Fabricante:", asset.get("fabricante")), ("Modelo:", asset.get("device_model"))],
        )

    def _tab_specs(self, notebook, asset) -> None:
        tab = ttk.Frame(notebook, padding="10")
        notebook.add(tab, text="Especificações Técnicas")
        tab.columnconfigure((0, 1), weight=1, uniform="group1")

        def section(title, row, column, fields, rowspan=1):
            frame = ttk.LabelFrame(tab, text=f" {title} ", padding=10)
            frame.grid(row=row, column=column, rowspan=rowspan, sticky="nsew",
                       padx=(0, 5) if column == 0 else (5, 0), pady=5)
            for index, (label, value) in enumerate(fields):
                add_field(frame, label, value, index)

        ram = asset.get("ram_total_gb")
        section("Sistema", 0, 0, [("SO:", asset.get("os")), ("Arquitetura:", asset.get("architecture"))])
        section("Processador (CPU)", 1, 0, [
            ("Modelo:", asset.get("cpu_model")),
            ("Núcleos físicos:", asset.get("cpu_cores_physical")),
            ("Threads:", asset.get("cpu_cores_logical")),
        ])
        section("Memória (RAM)", 2, 0, [
            ("Total:", f"{ram:.2f} GB" if isinstance(ram, (int, float)) else "N/A"),
            ("Slots:", asset.get("ram_slots")),
        ])
        section("Gráficos e Sistema", 3, 0, [
            ("GPU:", asset.get("gpu_info")),
            ("Windows Update:", asset.get("windows_update_status")),
        ])
        section("Rede", 0, 1, [
            ("Endereço IP:", asset.get("ip_address")),
            ("Endereço MAC:", asset.get("mac_address")),
            ("Usuário logado:", asset.get("logged_user")),
        ])
        disks = [("Saúde Geral:", asset.get("storage_health"))] + [
            (
                f"Disco {disk.get('mountpoint', '')}:",
                f"{disk.get('total_gb', 0):.2f} GB (Usado: {disk.get('used_gb', 0):.2f} GB - "
                f"{disk.get('percent_used', 0)}%)",
            )
            for disk in asset["disks"] if isinstance(disk, dict)
        ]
        section("Armazenamento", 1, 1, disks)
        monitors = [
            (f"Monitor {index}:", describe_monitor(monitor))
            for index, monitor in enumerate(asset["monitors"], start=1) if isinstance(monitor, dict)
        ] or [("Info:", "Nenhum monitor detectado.")]
        section("Monitores Conectados", 2, 1, monitors, rowspan=2)

        footer = ttk.Frame(tab)
        footer.grid(row=4, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        ttk.Label(footer, text="Última Coleta de Dados:", font=(FONT, 9, "italic")).pack(side="left")
        ttk.Label(footer, text=format_datetime(asset.get("last_updated")), font=(FONT, 9, "italic")).pack(
            side="left", padx=5
        )

    def _tab_purchase(self, notebook, asset) -> None:
        self._two_columns(
            notebook, "Compra",
            [("Data da Compra:", asset.get("data_compra")), ("Fornecedor:", asset.get("fornecedor"))],
            [("Custo (R$):", asset.get("custo")), ("Venc. Garantia:", asset.get("garantia_venc"))],
        )

    def _tab_location(self, notebook, asset) -> None:
        self._two_columns(
            notebook, "Localização e Usuário",
            [("Usuário Designado:", asset.get("usuario_designado")), ("Departamento:", asset.get("departamento"))],
            [("Local Físico:", asset.get("local_fisico")), ("Centro de Custo:", asset.get("centro_custo"))],
        )

    def _tab_software(self, notebook, asset) -> None:
        tab = ttk.Frame(notebook, padding="10")
        notebook.add(tab, text="Softwares")
        text = tk.Text(tab, wrap="word", font=(FONT, 10), relief="solid", borderwidth=1)
        scroll = ttk.Scrollbar(tab, orient="vertical", command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        software = sorted(str(item) for item in asset["installed_software"]) or ["Nenhum software encontrado."]
        text.insert("1.0", "\n".join(software))
        text.config(state="disabled")

    def save_status(self, hostname, status, description, technician, window) -> None:
        try:
            db.update_status(self.db_path, hostname, status, description, technician)
        except ValueError as exc:
            messagebox.showwarning("Aviso", str(exc), parent=window)
            return
        except (LookupError, sqlite3.Error) as exc:
            messagebox.showerror("Erro de Banco de Dados", f"Não foi possível salvar:\n{exc}", parent=window)
            return
        messagebox.showinfo("Sucesso", "Dados salvos com sucesso!", parent=window)
        self.render_details(window, hostname)
        self.search()


def main() -> None:
    root = tk.Tk()
    InventoryApp(root, load_settings().db_path)
    root.mainloop()
