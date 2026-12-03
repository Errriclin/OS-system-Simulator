"""Windows teaching console for the C simulated operating system.

Run: py -3.9 gui/app.py [--disk PATH] [--smoke]
The Tk main thread serializes every core operation and advances the logical
clock through bounded os_step calls. Wall-clock speed never changes semantics.
"""
from __future__ import annotations

import argparse
import ctypes
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk
from typing import Callable, Optional

try:
    from .bridge import CoreError, Kernel
except ImportError:
    from bridge import CoreError, Kernel

BG = "#edf1f5"
PAPER = "#ffffff"
INK = "#172b43"
MUTED = "#60748a"
BLUE = "#205f91"
TEAL = "#147b72"
LINE = "#dce4ec"
FONT = "Microsoft YaHei UI"
PID_COLORS = ["#5a86c4", "#29a38b", "#b58a42", "#9a76c2", "#ce7e71", "#4fa3bb", "#7c9d4b", "#b46e9e", "#658299", "#ba975e"]
BLOCK_COLORS = {"system": "#284763", "root": "#e7bd61", "directory": "#9d86bd", "file": "#5baba2", "free": "#e8edf2"}
STATE_LABELS = {"ready": "就绪", "running": "运行", "blocked": "阻塞"}
REASON_LABELS = {"memory": "等待内存", "pcb": "等待 PCB", "completed": "正常结束", "": "—"}


def reason_label(value: object) -> str:
    text = str(value or "")
    if text.startswith("waiting "):
        return "等待 " + text[8:] + " 类设备"
    if text.startswith("I/O "):
        return text[4:] + " 执行 I/O"
    return REASON_LABELS.get(text, text or "—")


def enable_high_dpi() -> None:
    """Use physical window coordinates on Windows without bitmap scaling."""
    if sys.platform == "win32":
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except (AttributeError, OSError):
            pass


class Editor(tk.Toplevel):
    def __init__(self, app: "Console", path: str, text: str, create: bool = False):
        super().__init__(app.root)
        self.app, self.path, self.creating = app, path, create
        self.title(("新建文件 · " if create else "编辑文件 · ") + path)
        self.geometry("{}x{}".format(int(720 * app.scale_factor), int(540 * app.scale_factor)))
        self.minsize(500, 350)
        self.configure(bg=BG)
        self.transient(app.root)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        ttk.Label(self, text=path, style="Title.TLabel").grid(row=0, column=0, sticky="w", padx=18, pady=(16, 4))
        hint = "每行一条：x=0~99  /  x++  /  x--  /  !A1~!C9  /  end；最后一条必须为 end。" if path.endswith(".e") else "文本内容按 UTF-8 保存；文件长度以字节为单位。"
        ttk.Label(self, text=hint, wraplength=670, style="Muted.TLabel").grid(row=1, column=0, sticky="w", padx=18, pady=(0, 10))
        frame = ttk.Frame(self)
        frame.grid(row=2, column=0, sticky="nsew", padx=18)
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        self.text = tk.Text(frame, font=("Consolas", 12), bg=PAPER, fg=INK, insertbackground=INK, undo=True, wrap="none", relief="flat", padx=12, pady=10)
        self.text.grid(row=0, column=0, sticky="nsew")
        yscroll = ttk.Scrollbar(frame, command=self.text.yview)
        yscroll.grid(row=0, column=1, sticky="ns")
        xscroll = ttk.Scrollbar(frame, command=self.text.xview, orient="horizontal")
        xscroll.grid(row=1, column=0, sticky="ew")
        self.text.configure(yscrollcommand=yscroll.set, xscrollcommand=xscroll.set)
        self.text.insert("1.0", text)
        bottom = ttk.Frame(self)
        bottom.grid(row=3, column=0, sticky="ew", padx=18, pady=14)
        self.note = tk.StringVar(value="编辑后点击保存；语法与保护检查由内核执行。")
        ttk.Label(bottom, textvariable=self.note, style="Muted.TLabel").pack(side="left")
        ttk.Button(bottom, text="保存", style="Accent.TButton", command=self.save).pack(side="right")
        ttk.Button(bottom, text="关闭", command=self.destroy).pack(side="right", padx=8)
        self.bind("<Control-s>", lambda event: self.save())
        self.text.focus_set()

    def save(self) -> None:
        payload = self.text.get("1.0", "end-1c")
        command = ("create " if self.creating else "write ") + self.path
        if self.app.action(lambda: self.app.kernel.command(command, payload), "已保存 " + self.path):
            self.creating = False
            self.note.set("保存成功。正在运行的进程继续执行原有内存内容。")
            self.app.select_file(self.path)


class Console:
    def __init__(self, root: tk.Tk, kernel: Kernel):
        self.root, self.kernel = root, kernel
        self.running = False
        self.timer: Optional[str] = None
        self.last_snapshot: dict = {}
        self.file_signature: tuple = ()
        self.log_sequence = -1
        self.history: list[str] = []
        self.history_index = 0
        self.metrics: dict[str, tk.StringVar] = {}
        self.auto_var = tk.BooleanVar(value=False)
        self.seed_var = tk.StringVar(value="42")
        self.speed_var = tk.StringVar(value="2 单位/秒")
        self.status_var = tk.StringVar(value="就绪。可选择程序运行，或开启自动随机到达。")
        self.mode_var = tk.StringVar(value="已暂停")
        self.queue_var = tk.StringVar()
        self.file_detail = tk.StringVar(value="选择文件查看详情；双击打开编辑器。")
        self.disk_detail = tk.StringVar(value="将鼠标移至盘块，查看所属文件与 FAT 链接。")
        self.memory_detail = tk.StringVar()
        self.command_var = tk.StringVar()
        self.root.title("模拟操作系统 · 实验控制台")
        self.scale_factor = max(0.8, float(root.tk.call("tk", "scaling")) / (96 / 72))
        width = min(int(1400 * self.scale_factor), root.winfo_screenwidth() - 80)
        height = min(int(920 * self.scale_factor), root.winfo_screenheight() - 160)
        self.root.geometry("{}x{}+20+20".format(width, height))
        self.root.minsize(min(int(1120 * self.scale_factor), width), min(int(780 * self.scale_factor), height))
        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self._style()
        self._build()
        self.refresh()

    def _style(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=(FONT, 9), background=BG, foreground=INK)
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=PAPER)
        style.configure("TLabel", background=BG)
        style.configure("Title.TLabel", font=(FONT, 12, "bold"))
        style.configure("Muted.TLabel", foreground=MUTED)
        style.configure("Card.TLabel", background=PAPER)
        style.configure("Section.TLabel", background=PAPER, foreground=INK, font=(FONT, 10, "bold"))
        style.configure("TButton", padding=(10, 6), background="#e5ebf1", borderwidth=0)
        style.map("TButton", background=[("active", "#d5e0eb")])
        style.configure("Accent.TButton", foreground="white", background=BLUE)
        style.map("Accent.TButton", background=[("active", "#184f7b"), ("disabled", "#a8b9c9")])
        style.configure("TCheckbutton", padding=3)
        style.configure("Treeview", background=PAPER, fieldbackground=PAPER, rowheight=25, borderwidth=0, font=(FONT, 9))
        style.configure("Treeview.Heading", font=(FONT, 9, "bold"), background="#e9eef4", padding=(5, 7), relief="flat")
        style.map("Treeview", background=[("selected", "#d7e8f5")], foreground=[("selected", INK)])
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", padding=(13, 7))
        style.map("TNotebook.Tab", background=[("selected", PAPER)], foreground=[("selected", BLUE)])
        style.configure("TLabelframe", background=PAPER, bordercolor=LINE)
        style.configure("TLabelframe.Label", font=(FONT, 10, "bold"), background=BG)

    def _build(self) -> None:
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(2, weight=1)
        header = tk.Frame(self.root, bg=INK)
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        tk.Label(header, text="模拟操作系统", font=(FONT, 18, "bold"), bg=INK, fg="white").grid(row=0, column=0, sticky="w", padx=20, pady=(8, 0))
        tk.Label(header, text="单 CPU  ·  时间片轮转  ·  动态分区  ·  FAT 文件系统", font=(FONT, 9), bg=INK, fg="#afc4d7").grid(row=1, column=0, sticky="w", padx=22, pady=(0, 9))
        tk.Label(header, textvariable=self.mode_var, font=(FONT, 11, "bold"), bg=INK, fg="#9dd9c7").grid(row=0, column=1, rowspan=2, padx=24)

        toolbar = ttk.Frame(self.root)
        toolbar.grid(row=1, column=0, sticky="ew", padx=16, pady=10)
        self.run_button = ttk.Button(toolbar, text="▶  开始运行", style="Accent.TButton", command=self.toggle_running)
        self.run_button.pack(side="left")
        self.step_button = ttk.Button(toolbar, text="单步 +1", command=self.single_step)
        self.step_button.pack(side="left", padx=6)
        ttk.Button(toolbar, text="重置模拟", command=self.reset).pack(side="left")
        ttk.Separator(toolbar, orient="vertical").pack(side="left", fill="y", padx=12)
        ttk.Checkbutton(toolbar, text="自动随机到达", variable=self.auto_var, command=self.set_automatic).pack(side="left")
        ttk.Label(toolbar, text="种子").pack(side="left", padx=(12, 4))
        ttk.Entry(toolbar, textvariable=self.seed_var, width=8).pack(side="left")
        ttk.Button(toolbar, text="应用", command=self.apply_seed).pack(side="left", padx=4)
        ttk.Label(toolbar, text="速度").pack(side="left", padx=(10, 4))
        ttk.Combobox(toolbar, textvariable=self.speed_var, state="readonly", values=["0.5 单位/秒", "1 单位/秒", "2 单位/秒", "5 单位/秒", "10 单位/秒"], width=12).pack(side="left")
        ttk.Button(toolbar, text="帮助", command=self.help).pack(side="right")
        ttk.Button(toolbar, text="检查系统", command=lambda: self.action(self.kernel.check, "系统不变量检查通过。")).pack(side="right", padx=6)

        body = ttk.Panedwindow(self.root, orient="horizontal")
        body.grid(row=2, column=0, sticky="nsew", padx=16)
        files = ttk.Frame(body, style="Card.TFrame", padding=12)
        body.add(files, weight=0)
        main = ttk.Frame(body)
        body.add(main, weight=1)
        files.configure(width=260)
        self._files(files)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(1, weight=3)
        main.rowconfigure(2, weight=2)
        self._cpu(main)
        upper = ttk.Panedwindow(main, orient="horizontal")
        upper.grid(row=1, column=0, sticky="nsew", pady=(10, 8))
        scheduling = ttk.Frame(upper, style="Card.TFrame", padding=10)
        resources = ttk.Frame(upper, style="Card.TFrame", padding=10)
        upper.add(scheduling, weight=3)
        upper.add(resources, weight=2)
        self._scheduling(scheduling)
        self._resources(resources)
        self._bottom(main)
        self._command()

    def _files(self, frame: ttk.Frame) -> None:
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(2, weight=1)
        ttk.Label(frame, text="文件管理器", style="Section.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 8))
        tools = ttk.Frame(frame, style="Card.TFrame")
        tools.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        for index, (text, fn) in enumerate([("新建文件", self.new_file), ("新建目录", self.new_directory), ("编辑", self.edit_file), ("运行程序", self.run_selected), ("复制", self.copy_file), ("删除", self.delete_file)]):
            ttk.Button(tools, text=text, command=fn).grid(row=index // 2, column=index % 2, sticky="ew", padx=(0, 4), pady=2)
        tools.columnconfigure((0, 1), weight=1)
        tree_frame = ttk.Frame(frame, style="Card.TFrame")
        tree_frame.grid(row=2, column=0, sticky="nsew")
        tree_frame.columnconfigure(0, weight=1)
        tree_frame.rowconfigure(0, weight=1)
        self.files = ttk.Treeview(tree_frame, show="tree", selectmode="browse")
        self.files.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(tree_frame, orient="vertical", command=self.files.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.files.configure(yscrollcommand=scroll.set)
        self.files.bind("<<TreeviewSelect>>", self.file_selected)
        self.files.bind("<Double-1>", self.file_double_click)
        self.files.bind("<Button-3>", self.file_menu)
        self.file_popup = tk.Menu(self.root, tearoff=False, font=(FONT, 10))
        for text, fn in [("打开 / 编辑", self.edit_file), ("创建进程", self.run_selected), ("复制文件", self.copy_file), ("切换只读属性", self.toggle_readonly), ("删除", self.delete_file)]:
            self.file_popup.add_command(label=text, command=fn)
        ttk.Label(frame, textvariable=self.file_detail, style="Card.TLabel", wraplength=225).grid(row=3, column=0, sticky="ew", pady=10)
        ttk.Button(frame, text="切换只读属性", command=self.toggle_readonly).grid(row=4, column=0, sticky="ew")
        ttk.Separator(frame).grid(row=5, column=0, sticky="ew", pady=10)
        ttk.Button(frame, text="初始化磁盘…", command=self.format_disk).grid(row=6, column=0, sticky="ew")

    def _cpu(self, parent: ttk.Frame) -> None:
        panel = ttk.Frame(parent, style="Card.TFrame", padding=(12, 10))
        panel.grid(row=0, column=0, sticky="ew")
        labels = [("clock", "系统时间"), ("pid", "运行 PID"), ("ax", "AX / x"), ("pc", "PC"), ("ir", "IR"), ("psw", "PSW"), ("remaining", "剩余时间片")]
        for i, (key, label) in enumerate(labels):
            panel.columnconfigure(i, weight=1)
            tk.Label(panel, text=label, bg=PAPER, fg=MUTED, font=(FONT, 9)).grid(row=0, column=i, sticky="w", padx=8)
            var = self.metrics[key] = tk.StringVar(value="0")
            tk.Label(panel, textvariable=var, bg=PAPER, fg=BLUE, font=("Consolas", 20, "bold")).grid(row=1, column=i, sticky="w", padx=8)
        self.instruction_var = tk.StringVar(value="IDLE")
        ttk.Label(panel, text="下一条指令", style="Card.TLabel").grid(row=2, column=0, sticky="w", padx=8, pady=(6, 0))
        tk.Label(panel, textvariable=self.instruction_var, bg="#eaf4f1", fg=TEAL, font=("Consolas", 12, "bold"), padx=12).grid(row=2, column=1, columnspan=3, sticky="w", pady=(6, 0))
        self.pcb_var = tk.StringVar()
        ttk.Label(panel, textvariable=self.pcb_var, style="Card.TLabel").grid(row=2, column=4, columnspan=3, sticky="e", pady=(6, 0), padx=8)

    def table(self, parent, columns, widths, height=7):
        frame = ttk.Frame(parent, style="Card.TFrame")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)
        tree = ttk.Treeview(frame, columns=[c[0] for c in columns], show="headings", height=height)
        for (key, title), width in zip(columns, widths):
            tree.heading(key, text=title)
            tree.column(key, width=width, minwidth=35, anchor="center", stretch=True)
        tree.grid(row=0, column=0, sticky="nsew")
        y = ttk.Scrollbar(frame, command=tree.yview)
        y.grid(row=0, column=1, sticky="ns")
        x = ttk.Scrollbar(frame, command=tree.xview, orient="horizontal")
        x.grid(row=1, column=0, sticky="ew")
        tree.configure(yscrollcommand=y.set, xscrollcommand=x.set)
        tree.tag_configure("running", background="#e0f2e9", foreground="#216447")
        tree.tag_configure("blocked", background="#fff2dc", foreground="#8d611d")
        tree.tag_configure("ready", background="#eef4fc")
        tree.tag_configure("stripe", background="#f6f8fb")
        return frame, tree

    def _scheduling(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(2, weight=1)
        ttk.Label(parent, text="进程调度", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(parent, textvariable=self.queue_var, wraplength=530, style="Card.TLabel").grid(row=1, column=0, sticky="ew", pady=7)
        notebook = ttk.Notebook(parent)
        notebook.grid(row=2, column=0, sticky="nsew")
        frame, self.processes = self.table(notebook, [("pid", "PID"), ("program", "程序"), ("state", "状态"), ("pc", "PC"), ("ax", "x"), ("memory", "内存"), ("reason", "阻塞原因 / 等待")], [45, 115, 55, 38, 38, 70, 130])
        notebook.add(frame, text="活动进程")
        frame, self.pending = self.table(notebook, [("id", "请求"), ("path", "程序"), ("reason", "等待原因")], [60, 180, 140])
        notebook.add(frame, text="等待装入")
        frame, self.results = self.table(notebook, [("pid", "PID"), ("path", "程序"), ("x", "最终 x"), ("tick", "结束时间"), ("reason", "结果")], [45, 140, 60, 75, 90])
        notebook.add(frame, text="完成结果")

    def _resources(self, parent: ttk.Frame) -> None:
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(4, weight=1)
        ttk.Label(parent, text="用户内存 · 512 B", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        self.memory_canvas = tk.Canvas(parent, height=54, bg=PAPER, highlightthickness=0)
        self.memory_canvas.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        self.memory_canvas.bind("<Configure>", lambda event: self.draw_memory())
        self.memory_canvas.bind("<Motion>", self.memory_hover)
        ttk.Label(parent, textvariable=self.memory_detail, style="Card.TLabel", wraplength=420).grid(row=2, column=0, sticky="ew", pady=(2, 8))
        ttk.Label(parent, text="独占设备 · A×2  B×3  C×3", style="Section.TLabel").grid(row=3, column=0, sticky="w", pady=(0, 6))
        frame, self.devices = self.table(parent, [("name", "设备"), ("pid", "占用 PID"), ("remaining", "剩余"), ("waiting", "同类等待队列")], [50, 70, 50, 150], height=8)
        frame.grid(row=4, column=0, sticky="nsew")

    def _bottom(self, parent: ttk.Frame) -> None:
        self.lower_tabs = ttk.Notebook(parent)
        self.lower_tabs.grid(row=2, column=0, sticky="nsew")
        disk = ttk.Frame(self.lower_tabs, style="Card.TFrame", padding=10)
        disk.columnconfigure(0, weight=1)
        disk.rowconfigure(1, weight=1)
        self.lower_tabs.add(disk, text="模拟磁盘 · 256 块")
        legend = ttk.Frame(disk, style="Card.TFrame")
        legend.grid(row=0, column=0, sticky="ew")
        for kind, label in [("system", "FAT"), ("root", "根目录"), ("directory", "目录"), ("file", "文件"), ("free", "空闲")]:
            tk.Label(legend, text="  ", bg=BLOCK_COLORS[kind]).pack(side="left", padx=(0, 4))
            ttk.Label(legend, text=label, style="Card.TLabel").pack(side="left", padx=(0, 15))
        self.disk_usage = tk.StringVar()
        ttk.Label(legend, textvariable=self.disk_usage, style="Card.TLabel").pack(side="right")
        self.disk_canvas = tk.Canvas(disk, height=178, bg=PAPER, highlightthickness=0)
        self.disk_canvas.grid(row=1, column=0, sticky="nsew", pady=(8, 3))
        self.disk_canvas.bind("<Configure>", lambda event: self.draw_disk())
        self.disk_canvas.bind("<Motion>", self.disk_hover)
        ttk.Label(disk, textvariable=self.disk_detail, style="Card.TLabel", wraplength=950).grid(row=2, column=0, sticky="ew")
        log_frame = ttk.Frame(self.lower_tabs, style="Card.TFrame", padding=8)
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.lower_tabs.add(log_frame, text="事件日志")
        self.log_text = tk.Text(log_frame, height=9, bg="#f8fafc", fg=INK, font=("Consolas", 10), relief="flat", wrap="word", padx=8, pady=8, state="disabled")
        self.log_text.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        self.log_text.configure(yscrollcommand=scroll.set)

    def _command(self) -> None:
        frame = ttk.Frame(self.root)
        frame.grid(row=3, column=0, sticky="ew", padx=16, pady=(10, 8))
        frame.columnconfigure(1, weight=1)
        ttk.Label(frame, text="命令  $", font=("Consolas", 11, "bold")).grid(row=0, column=0, padx=(0, 8))
        self.command_entry = ttk.Entry(frame, textvariable=self.command_var, font=("Consolas", 11))
        self.command_entry.grid(row=0, column=1, sticky="ew")
        self.command_entry.bind("<Return>", lambda event: self.execute_command())
        self.command_entry.bind("<Up>", lambda event: self.command_history(-1))
        self.command_entry.bind("<Down>", lambda event: self.command_history(1))
        ttk.Button(frame, text="执行", style="Accent.TButton", command=self.execute_command).grid(row=0, column=2, padx=(8, 0))
        ttk.Label(frame, textvariable=self.status_var, style="Muted.TLabel", wraplength=1250).grid(row=1, column=0, columnspan=3, sticky="w", pady=(6, 0))

    def action(self, fn: Callable[[], None], success: str = "操作完成。", show_error: bool = True) -> bool:
        try:
            fn()
        except (CoreError, ValueError, OSError) as exc:
            self.status_var.set(str(exc))
            if show_error:
                messagebox.showerror("操作未完成", str(exc), parent=self.root)
            self.refresh()
            return False
        self.status_var.set(success)
        self.refresh()
        return True

    def refresh(self) -> None:
        self.last_snapshot = self.kernel.snapshot()
        fs, sim = self.last_snapshot.get("fs", {}), self.last_snapshot.get("sim", {})
        cpu = sim.get("cpu", {})
        for key, variable in self.metrics.items():
            val = sim.get("clock", 0) if key == "clock" else cpu.get(key, 0)
            variable.set("IDLE" if key == "pid" and not val else (format(int(val), "03b") if key == "psw" else str(val)))
        self.instruction_var.set(cpu.get("instruction", "IDLE"))
        self.pcb_var.set("空白 PCB：{} / 10".format(sim.get("free_pcb", 10)))
        self.auto_var.set(bool(sim.get("auto", False)))
        self.queue_var.set("就绪：{}    阻塞：{}".format(self.pid_list(sim.get("ready", [])), self.pid_list(sim.get("blocked", []))))
        self.replace_rows(self.processes, [(str(p["pid"]), [p["pid"], p["path"], STATE_LABELS.get(p["state"], p["state"]), p["pc"], p["ax"], "{}+{}".format(p["base"], p["size"]), "{} · {}".format(reason_label(p.get("reason")), p.get("wait", 0)) if p["state"] == "blocked" else "—"], p["state"]) for p in sim.get("processes", [])])
        self.replace_rows(self.pending, [(str(p["id"]), [p["id"], p["path"], reason_label(p["reason"])], "") for p in sim.get("pending", [])])
        self.replace_rows(self.results, [(str(i), [p["pid"], p["path"], p["x"], p["tick"], reason_label(p["reason"])], "") for i, p in enumerate(reversed(sim.get("results", [])))])
        self.replace_rows(self.devices, [(d["name"], [d["name"], d["pid"] or "空闲", d["remaining"] if d["pid"] else "—", self.pid_list(d.get("waiting", []))], "running" if d["pid"] else "") for d in sim.get("devices", [])])
        entries = fs.get("entries", [])
        signature = tuple((e["path"], e["attr"], e["size"], e["start"]) for e in entries)
        if signature != self.file_signature or not self.files.exists("/"):
            self.update_files(entries)
            self.file_signature = signature
        self.disk_usage.set("空闲 {} / 256 块".format(fs.get("free_blocks", 0)))
        self.draw_memory()
        self.draw_disk()
        self.update_logs()
        self.file_selected()

    @staticmethod
    def pid_list(values) -> str:
        return " → ".join(str(value) for value in values) or "空"

    @staticmethod
    def replace_rows(tree, rows) -> None:
        wanted = {row[0] for row in rows}
        for old in tree.get_children():
            if old not in wanted:
                tree.delete(old)
        for index, (identifier, values, tag) in enumerate(rows):
            tags = (tag,) if tag else (("stripe",) if index % 2 else ())
            if tree.exists(identifier):
                tree.item(identifier, values=values, tags=tags)
                tree.move(identifier, "", index)
            else:
                tree.insert("", "end", iid=identifier, values=values, tags=tags)

    def update_files(self, entries: list) -> None:
        selected = self.selected_path()
        opened = {"/"}
        def collect(parent):
            for child in self.files.get_children(parent):
                if self.files.item(child, "open"):
                    opened.add(child)
                collect(child)
        collect("")
        self.files.delete(*self.files.get_children())
        self.files.insert("", "end", iid="/", text="  /   模拟磁盘", open=True)
        for entry in sorted(entries, key=lambda e: (e["path"].count("/"), not e["directory"], e["path"])):
            path = entry["path"]
            parent = path.rsplit("/", 1)[0] or "/"
            name = path.rsplit("/", 1)[-1]
            marker = "▸ " if entry["directory"] else ("▶ " if path.endswith(".e") else "· ")
            self.files.insert(parent, "end", iid=path, text=" " + marker + name + ("  [只读]" if entry.get("readonly") else ""), open=path in opened)
        self.select_file(selected)

    def selected_path(self) -> str:
        selection = self.files.selection()
        return selection[0] if selection else "/"

    def selected_entry(self):
        path = self.selected_path()
        return next((e for e in self.last_snapshot.get("fs", {}).get("entries", []) if e["path"] == path), None)

    def select_file(self, path: str) -> None:
        if self.files.exists(path):
            self.files.selection_set(path)
            self.files.focus(path)
            self.files.see(path)

    def file_selected(self, event=None) -> None:
        entry = self.selected_entry()
        if not entry:
            self.file_detail.set("根目录 · 第 2 块\n最多 8 个目录项")
        else:
            self.file_detail.set("{}\n{} · {} B · 起始块 {}\n{}".format(entry["path"], "目录" if entry["directory"] else "文件", entry["size"], entry["start"], "只读保护" if entry.get("readonly") else "可读写"))

    def file_double_click(self, event) -> None:
        row = self.files.identify_row(event.y)
        if row:
            self.select_file(row)
            entry = self.selected_entry()
            if entry and not entry["directory"]:
                self.edit_file()

    def file_menu(self, event) -> None:
        row = self.files.identify_row(event.y)
        if row:
            self.select_file(row)
            self.file_popup.tk_popup(event.x_root, event.y_root)

    def initial_parent(self) -> str:
        path, entry = self.selected_path(), self.selected_entry()
        if entry and not entry["directory"]:
            path = path.rsplit("/", 1)[0] or "/"
        return path.rstrip("/") + "/"

    def ask_path(self, title: str, prompt: str, initial: str) -> Optional[str]:
        answer = simpledialog.askstring(title, prompt, initialvalue=initial, parent=self.root)
        return answer.strip().replace("\\", "/") if answer and answer.strip() else None

    def new_file(self) -> None:
        path = self.ask_path("新建文件", "输入绝对路径。名称 1–3 位，扩展名最多 1 位；程序使用 .e。", self.initial_parent() + "new.e")
        if path:
            Editor(self, path, "x=10\nx++\n!A3\nx--\nend\n" if path.endswith(".e") else "", create=True)

    def new_directory(self) -> None:
        path = self.ask_path("新建目录", "输入目录的绝对路径；每级目录名最多 3 位。", self.initial_parent() + "new")
        if path:
            self.action(lambda: self.kernel.command("mkdir " + path), "已创建目录 " + path)
            self.select_file(path)

    def edit_file(self) -> None:
        entry = self.selected_entry()
        if not entry or entry["directory"]:
            self.status_var.set("请先选择一个文件。")
            return
        self.open_editor(entry["path"])

    def open_editor(self, path: str) -> None:
        try:
            content = self.kernel.read(path)
        except CoreError as exc:
            messagebox.showerror("无法打开文件", str(exc), parent=self.root)
            return
        Editor(self, path, content)

    def run_selected(self) -> None:
        path = self.selected_path()
        if self.action(lambda: self.kernel.command("run " + path), "已提交进程创建请求：" + path):
            self.status_var.set("已提交 {}；点击“开始运行”或“单步 +1”推进系统。".format(path))

    def copy_file(self) -> None:
        source = self.selected_path()
        entry = self.selected_entry()
        if not entry or entry["directory"]:
            self.status_var.set("请选择要复制的文件。")
            return
        destination = self.ask_path("复制文件", "输入目标文件的完整绝对路径。", self.initial_parent() + "cpy" + (".e" if source.endswith(".e") else ".t"))
        if destination:
            self.action(lambda: self.kernel.command("copy " + source + " " + destination), "已复制到 " + destination)

    def delete_file(self) -> None:
        path, entry = self.selected_path(), self.selected_entry()
        if not entry:
            self.status_var.set("根目录不能删除。")
            return
        if messagebox.askyesno("删除确认", "确定删除 {}？\n目录必须为空。已装入内存的程序不受影响。".format(path), parent=self.root):
            self.action(lambda: self.kernel.command(("rmdir " if entry["directory"] else "delete ") + path), "已删除 " + path)

    def toggle_readonly(self) -> None:
        path, entry = self.selected_path(), self.selected_entry()
        if not entry or entry["directory"]:
            self.status_var.set("请选择一个文件后修改只读属性。")
            return
        flag = "rw" if entry.get("readonly") else "ro"
        self.action(lambda: self.kernel.command("change " + path + " " + flag), "文件属性已更新。")

    def seed(self) -> int:
        try:
            value = int(self.seed_var.get())
        except ValueError as exc:
            raise CoreError("随机种子必须是 0～4294967295 的整数。") from exc
        if not 0 <= value <= 0xFFFFFFFF:
            raise CoreError("随机种子必须是 0～4294967295 的整数。")
        return value

    def set_automatic(self) -> None:
        enabled = self.auto_var.get()
        self.action(lambda: self.kernel.automatic(enabled, self.seed()), "自动随机到达已{}。".format("开启" if enabled else "关闭"))

    def apply_seed(self) -> None:
        self.action(lambda: self.kernel.automatic(self.auto_var.get(), self.seed()), "随机种子已应用；后续随机序列从该种子开始。")

    def delay(self) -> int:
        return int(1000 / float(self.speed_var.get().split()[0]))

    def toggle_running(self) -> None:
        if self.running:
            self.pause()
        else:
            self.running = True
            self.mode_var.set("运行中")
            self.run_button.configure(text="Ⅱ  暂停运行")
            self.step_button.state(["disabled"])
            self.timer = self.root.after(self.delay(), self.pulse)

    def pause(self) -> None:
        self.running = False
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None
        self.mode_var.set("已暂停")
        self.run_button.configure(text="▶  开始运行")
        self.step_button.state(["!disabled"])

    def pulse(self) -> None:
        self.timer = None
        if not self.running:
            return
        if not self.action(self.kernel.step, "模拟时钟持续推进；暂停可检查状态。", show_error=False):
            self.pause()
            return
        self.timer = self.root.after(self.delay(), self.pulse)

    def single_step(self) -> None:
        self.pause()
        self.action(self.kernel.step, "已推进一个模拟时间单位。")

    def reset(self) -> None:
        if not messagebox.askyesno("重置模拟", "将清空进程、内存、设备和运行结果，模拟磁盘内容会保留。继续？", parent=self.root):
            return
        self.pause()
        self.action(lambda: self.kernel.reset(self.seed()), "模拟已重置；磁盘内容保留。")

    def format_disk(self) -> None:
        sim = self.last_snapshot.get("sim", {})
        if sim.get("processes") or sim.get("pending"):
            messagebox.showinfo("需要先重置模拟", "当前仍有活动进程或等待装入请求。请先暂停并重置模拟，再初始化磁盘。", parent=self.root)
            return
        self.pause()
        if messagebox.askyesno("初始化磁盘", "此操作会清除当前模拟磁盘的全部文件，并恢复示例目录和程序。\n确定继续？", parent=self.root, icon="warning"):
            self.action(lambda: self.kernel.command("format"), "模拟磁盘已初始化。")

    def draw_memory(self) -> None:
        canvas = self.memory_canvas
        canvas.delete("all")
        width = max(canvas.winfo_width(), 100) - 4
        memory = self.last_snapshot.get("sim", {}).get("memory", [])
        for part in memory:
            x0 = 2 + part["start"] / 512 * width
            x1 = 2 + (part["start"] + part["size"]) / 512 * width
            color = PID_COLORS[(part["pid"] - 1) % len(PID_COLORS)] if part["pid"] else "#e4eaf0"
            canvas.create_rectangle(x0, 3, x1, 31, fill=color, outline="white")
            if x1 - x0 > 34:
                canvas.create_text((x0 + x1) / 2, 17, text="P{}".format(part["pid"]) if part["pid"] else "空闲", fill="white" if part["pid"] else MUTED, font=(FONT, 8))
        canvas.create_text(2, 45, anchor="w", text="0", fill=MUTED, font=("Consolas", 8))
        canvas.create_text(width + 2, 45, anchor="e", text="511", fill=MUTED, font=("Consolas", 8))
        free = sum(p["size"] for p in memory if not p["pid"])
        self.memory_detail.set("已用 {} B  ·  空闲 {} B  ·  {} 个分区".format(512 - free, free, len(memory)))

    def memory_hover(self, event) -> None:
        width = max(self.memory_canvas.winfo_width() - 4, 1)
        address = min(511, max(0, int((event.x - 2) / width * 512)))
        for part in self.last_snapshot.get("sim", {}).get("memory", []):
            if part["start"] <= address < part["start"] + part["size"]:
                self.memory_detail.set("地址 {}–{}  ·  {} B  ·  {}".format(part["start"], part["start"] + part["size"] - 1, part["size"], "PID {}".format(part["pid"]) if part["pid"] else "空闲分区"))
                break

    def draw_disk(self) -> None:
        canvas = self.disk_canvas
        canvas.delete("all")
        width, height = max(canvas.winfo_width(), 1), max(canvas.winfo_height(), 1)
        cw, ch = width / 32, height / 8
        for block in self.last_snapshot.get("fs", {}).get("blocks", []):
            index, kind = block["index"], block["kind"]
            x, y = (index % 32) * cw, (index // 32) * ch
            canvas.create_rectangle(x + 1, y + 1, x + cw - 1, y + ch - 1, fill=BLOCK_COLORS.get(kind, "#e8edf2"), outline="")
            canvas.create_text(x + cw / 2, y + ch / 2, text=str(index), fill="white" if kind in ("system", "directory", "file") else INK, font=("Consolas", 8))

    def disk_hover(self, event) -> None:
        width, height = max(self.disk_canvas.winfo_width(), 1), max(self.disk_canvas.winfo_height(), 1)
        column, row = int(event.x / width * 32), int(event.y / height * 8)
        if not (0 <= column < 32 and 0 <= row < 8):
            return
        index = row * 32 + column
        blocks = self.last_snapshot.get("fs", {}).get("blocks", [])
        block = next((b for b in blocks if b["index"] == index), None)
        if block:
            nxt = block["next"]
            next_label = {0: "空闲", 1: "链尾", 2: "系统保留"}.get(nxt, "下一块 {}".format(nxt))
            self.disk_detail.set("盘块 {:03d}  ·  64 B  ·  {}  ·  FAT：{}".format(index, block.get("owner") or "空闲", next_label))

    def update_logs(self) -> None:
        logs = self.last_snapshot.get("logs", [])
        if logs and logs[-1]["seq"] < self.log_sequence:
            self.log_text.configure(state="normal")
            self.log_text.delete("1.0", "end")
            self.log_text.configure(state="disabled")
            self.log_sequence = -1
        new = [entry for entry in logs if entry["seq"] > self.log_sequence]
        if not new:
            return
        self.log_text.configure(state="normal")
        for entry in new:
            self.log_text.insert("end", "[t={:>5}] {}\n".format(entry["tick"], entry["message"]))
        line_count = int(self.log_text.index("end-1c").split(".")[0])
        if line_count > 1200:
            self.log_text.delete("1.0", str(line_count - 1000) + ".0")
        self.log_text.configure(state="disabled")
        self.log_text.see("end")
        self.log_sequence = new[-1]["seq"]

    def execute_command(self) -> None:
        command = self.command_var.get().strip()
        if not command:
            return
        self.history.append(command)
        self.history_index = len(self.history)
        self.command_var.set("")
        parts = command.replace("\\", "/").split()
        operation = parts[0].lower()
        if operation == "help":
            self.help()
        elif operation == "format" and len(parts) == 1:
            self.format_disk()
        elif operation == "reset" and len(parts) == 1:
            self.reset()
        elif operation in ("type", "write") and len(parts) == 2:
            self.open_editor(parts[1])
        elif operation == "create" and len(parts) == 2:
            Editor(self, parts[1], "end\n" if parts[1].endswith(".e") else "", create=True)
        else:
            if self.action(lambda: self.kernel.command(command), "已执行：" + command) and operation == "seed":
                self.seed_var.set(str(self.last_snapshot.get("sim", {}).get("seed", self.seed_var.get())))

    def command_history(self, direction: int) -> str:
        if self.history:
            self.history_index = max(0, min(len(self.history), self.history_index + direction))
            self.command_var.set(self.history[self.history_index] if self.history_index < len(self.history) else "")
        return "break"

    def help(self) -> None:
        text = (
            "开始使用\n"
            "选择一个 .e 文件 → 运行程序 → 单步或开始运行。\n"
            "开启自动随机到达后，系统会随机选择程序并在随机间隔创建进程。\n"
            "暂停会冻结 CPU、设备倒计时和随机到达；重置保留磁盘。\n\n"
            "命令示例\n"
            "create /bin/new.e    创建文件并打开编辑器\n"
            "write /bin/new.e     编辑文件\n"
            "type /bin/new.e      查看文件\n"
            "run /bin/new.e       创建进程\n"
            "copy /bin/new.e /bin/cpy.e\n"
            "delete /bin/cpy.e\n"
            "mkdir /new           创建目录\n"
            "rmdir /new           删除空目录\n"
            "change /bin/new.e ro  设置只读（rw 取消）\n"
            "auto on / auto off   自动到达开关\n"
            "seed 42              设置随机种子\n\n"
            "规则\n"
            "名称最多 3 位字母、数字或下划线；扩展名最多 1 位，区分大小写。\n"
            "指令：x=0~99、x++、x--、!A1~!C9、end；x 在 0~255 内循环。\n"
            "内存 512 B；最多 10 个进程；时间片 6；每条指令耗时 1 单位。\n"
            "PSW 位：bit0 程序结束、bit1 时间片结束、bit2 I/O 完成。\n\n"
            "磁盘位置\n" + str(self.kernel.disk)
        )
        window = tk.Toplevel(self.root)
        window.title("使用帮助")
        window.geometry("{}x{}".format(int(720 * self.scale_factor), min(int(650 * self.scale_factor), self.root.winfo_screenheight() - 100)))
        frame = ttk.Frame(window)
        frame.pack(fill="both", expand=True)
        content = tk.Text(frame, font=(FONT, 10), wrap="word", padx=20, pady=15, bg=PAPER, fg=INK)
        content.pack(side="left", fill="both", expand=True)
        scroll = ttk.Scrollbar(frame, command=content.yview)
        scroll.pack(side="right", fill="y")
        content.configure(yscrollcommand=scroll.set)
        content.insert("1.0", text)
        content.configure(state="disabled")
        ttk.Button(window, text="关闭", command=window.destroy).pack(pady=8)

    def close(self) -> None:
        self.pause()
        self.kernel.close()
        self.root.destroy()


def main() -> int:
    parser = argparse.ArgumentParser(description="C + Python 模拟操作系统实验控制台")
    parser.add_argument("--disk", type=Path, help="模拟磁盘文件路径")
    parser.add_argument("--smoke", action="store_true", help="打开窗口，验证界面和内核后退出")
    args = parser.parse_args()
    enable_high_dpi()
    root = tk.Tk()
    try:
        kernel = Kernel(args.disk)
        app = Console(root, kernel)
    except Exception as exc:
        root.withdraw()
        if args.smoke:
            print("GUI initialization failed: " + str(exc), file=sys.stderr)
        else:
            messagebox.showerror("启动失败", str(exc), parent=root)
        root.destroy()
        return 1
    if args.smoke:
        smoke_result = [0]
        def smoke():
            try:
                kernel.check()
                app.single_step()
                kernel.check()
                root.update_idletasks()
                print("GUI_SMOKE_OK")
                app.close()
            except Exception as exc:
                print("GUI smoke failed: " + str(exc), file=sys.stderr)
                smoke_result[0] = 1
                app.close()
        root.after(400, smoke)
    root.mainloop()
    return smoke_result[0] if args.smoke else 0


if __name__ == "__main__":
    raise SystemExit(main())
