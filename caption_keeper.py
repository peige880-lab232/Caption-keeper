"""Caption Keeper 2.0 for Windows. All OCR and storage stay on this device."""
from __future__ import annotations

import os
import queue
import threading
from pathlib import Path
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk

from pickers import Picker
from recording import Recorder, new_session, trim_area
from window_source import Selection, WindowSource, enable_dpi_awareness, flash_taskbar, windows


APP_DIR = Path.home() / "Documents" / "CaptionKeeper"
ICON = Path(__file__).with_name("caption-keeper.ico")
VERSION = "2.0"
BG = "#f3f6f9"
NAVY = "#162c46"
TEAL = "#00695d"
MUTED = "#4d6278"
FONT = "Microsoft JhengHei UI"


class CaptionKeeper:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title(f"Caption Keeper {VERSION} — Teams 字幕記錄")
        root.configure(bg=BG)
        if ICON.is_file():
            root.iconbitmap(default=str(ICON))
        self.mode = tk.StringVar(value="window")
        self.interval = tk.IntVar(value=2)
        self.trim = tk.IntVar(value=0)
        self.events = queue.Queue()
        self.recorder = Recorder(self.events)
        self.area = None
        self.targets = []
        self.session_file = None
        self.busy = ""
        self.stopping = threading.Event()
        self.closing = False
        self.error = ""
        self.count = 0
        self._build_ui()
        self.change_mode()
        root.update_idletasks()
        width = min(root.winfo_screenwidth() - 30, max(780, root.winfo_reqwidth()))
        height = min(root.winfo_screenheight() - 95, max(630, root.winfo_reqheight()))
        root.geometry(f"{width}x{height}")
        root.minsize(min(width, 720), min(height, 550))
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(100, self.drain_events)

    def _build_ui(self):
        style = ttk.Style()
        style.theme_use("clam")
        style.configure(".", font=(FONT, 10), foreground=NAVY)
        style.configure("TButton", padding=(11, 7), background="#ffffff",
                        bordercolor="#c8d3df", lightcolor="#ffffff", darkcolor="#ffffff")
        style.map("TButton", background=[("active", "#e7f0f6")])
        style.configure("Action.TButton", background=TEAL, foreground="white",
                        lightcolor=TEAL, darkcolor=TEAL, bordercolor=TEAL)
        style.map("Action.TButton", background=[("disabled", "#ced9dd"), ("active", "#00594e")],
                  foreground=[("disabled", "#506476"), ("!disabled", "white")])
        style.configure("TRadiobutton", background="white")
        style.map("TRadiobutton", background=[("active", "white")])

        outer = tk.Frame(self.root, bg=BG, padx=20, pady=16)
        outer.pack(fill="both", expand=True)
        header = tk.Frame(outer, bg=BG)
        header.pack(fill="x", pady=(0, 12))
        tk.Label(header, text=f"Caption Keeper {VERSION}", fg=NAVY, bg=BG,
                 font=("Segoe UI", 19, "bold")).pack(side="left")
        ttk.Button(header, text="開啟最新紀錄資料夾", command=self.open_folder).pack(side="right")
        box = tk.Frame(outer, bg="white", padx=16, pady=12,
                       highlightthickness=1, highlightbackground="#dbe4ec")
        box.pack(fill="x")
        modes = tk.Frame(box, bg="white")
        modes.pack(fill="x")
        tk.Label(modes, text="擷取模式", font=(FONT, 10, "bold"), fg=NAVY,
                 bg="white").pack(side="left", padx=(0, 18))
        self.controls = []
        for name, mode in (("背景視窗", "window"), ("螢幕區域", "screen")):
            button = ttk.Radiobutton(modes, text=name, value=mode, variable=self.mode,
                                     command=self.change_mode)
            button.pack(side="left", padx=(0, 18))
            self.controls.append(button)
        self.hint = tk.Label(box, bg="white", fg=MUTED, font=(FONT, 10),
                             anchor="w", justify="left", wraplength=650)
        self.hint.pack(fill="x", pady=(8, 10))
        self.source_row = row = tk.Frame(box, bg="white")
        row.pack(fill="x", pady=(0, 12))
        self.combo = ttk.Combobox(row, state="readonly", width=30, font=(FONT, 10))
        self.combo.pack(side="left", fill="x", expand=True)
        self.combo.bind("<<ComboboxSelected>>", self.changed_target)
        refresh = ttk.Button(row, text="重新整理", command=self.refresh)
        refresh.pack(side="left", padx=(8, 0))
        self.controls.append(refresh)
        settings = self.settings = tk.Frame(box, bg="white")
        settings.pack(fill="x")
        for title, var, low, high, step in (
            ("擷取間隔（秒）", self.interval, 1, 10, 1),
            ("略過左欄（px）", self.trim, 0, 500, 1),
        ):
            tk.Label(settings, text=title, fg=NAVY, bg="white",
                     font=(FONT, 10)).pack(side="left")
            spin = ttk.Spinbox(settings, from_=low, to=high, width=5,
                               increment=step, textvariable=var, font=(FONT, 10))
            spin.pack(side="left", padx=(0, 16))
            self.controls.append(spin)
        buttons = tk.Frame(box, bg="white")
        buttons.pack(fill="x", pady=(12, 0))
        self.pick_button = ttk.Button(buttons, command=self.pick)
        self.pick_button.pack(side="left")
        self.start_button = ttk.Button(buttons, text="開始記錄", command=self.toggle,
                                       style="Action.TButton")
        self.start_button.pack(side="left", padx=10)
        self.info = tk.Label(buttons, text="", fg=MUTED, bg="white", font=(FONT, 10))
        self.info.pack(side="left")
        self.status = tk.Label(outer, bg=BG, fg=MUTED, font=(FONT, 10, "bold"),
                               wraplength=650, anchor="w", justify="left")
        self.status.pack(fill="x", pady=10)
        self.preview = scrolledtext.ScrolledText(
            outer, height=10, width=40, wrap="word", state="disabled", bd=0,
            font=("Segoe UI", 11), fg=NAVY, padx=14, pady=10, spacing3=4)
        self.preview.pack(fill="both", expand=True)
        self.preview.tag_configure("speaker", foreground=TEAL, font=(FONT, 10, "bold"))
        self.footer = tk.Label(outer, text="本機辨識　·　不錄音　·　儲存為 Markdown 和 JSON",
                               font=(FONT, 9), bg=BG, fg=MUTED, anchor="w")
        self.footer.pack(fill="x", pady=(10, 0))

    def set_status(self, kind, text):
        color = {"active": TEAL, "warning": "#9a4a04", "normal": MUTED}
        self.status.configure(text=text, fg=color[kind])
        if kind == "warning" and not self.closing:
            flash_taskbar(self.root.winfo_id())

    def update_controls(self):
        idle = not self.busy
        for widget in self.controls:
            widget.configure(state="normal" if idle else "disabled")
        self.combo.configure(state="readonly" if idle else "disabled")
        ready = self.mode.get() == "screen" or self.combo.current() >= 0
        self.pick_button.configure(state="normal" if idle and ready else "disabled")
        if self.busy in ("preview", "record"):
            self.start_button.configure(state="normal", text="停止記錄" if self.busy == "record" else "取消預覽")
        elif self.busy:
            self.start_button.configure(state="disabled", text="停止中…")
        else:
            self.start_button.configure(text="開始記錄", state="normal" if self.area else "disabled")

    def change_mode(self):
        self.area = None
        self.info.configure(text="")
        if self.mode.get() == "window":
            self.source_row.pack(fill="x", before=self.settings, pady=(0, 12))
            self.hint.configure(text="選取 Teams 字幕或會議視窗，再從預覽框選姓名與字幕。可以切換程式，請勿最小化來源視窗。")
            self.trim.set(0)
            self.pick_button.configure(text="預覽並框選字幕")
            self.refresh()
        else:
            self.source_row.pack_forget()
            self.hint.configure(text="依照螢幕座標擷取。框選時請包含頭像、姓名和字幕。其他視窗蓋住此區時，內容也會被辨識。")
            self.trim.set(52)
            self.pick_button.configure(text="選取螢幕區域")
            self.set_status("normal", "請在螢幕上框選字幕。按 Esc 可取消。")
            self.update_controls()

    def changed_target(self, event=None):
        self.area = None
        self.info.configure(text="")
        self.set_status("normal", "先確認來源，再按「預覽並框選字幕」。")
        self.update_controls()

    def refresh(self):
        self.targets = windows()
        self.combo.set("")
        self.combo.configure(values=[f"{i}. {w.title}" for i, w in enumerate(self.targets, 1)])
        self.changed_target()
        self.set_status("normal", "請從清單選取視窗。若找不到 Teams，請開啟字幕後重新整理。")

    def pick(self):
        if self.busy:
            return
        self.area = None
        self.info.configure(text="")
        if self.mode.get() == "screen":
            self.root.withdraw()
            try:
                Picker(self.root, self.selected)
            except tk.TclError:
                self.root.deiconify()
                self.selected(None)
            return
        index = self.combo.current()
        if index < 0:
            return
        target = self.targets[index]
        self.busy = "preview"
        self.stopping.clear()
        self.update_controls()
        self.set_status("normal", "正在取得指定視窗的預覽…")
        threading.Thread(target=self.load_preview, args=(target,), daemon=True).start()

    def load_preview(self, target):
        try:
            with WindowSource(target) as source:
                client = target.client_size()
                image = source.preview(self.stopping)
                if image and client != target.client_size():
                    raise RuntimeError("視窗尺寸已變更，請重新預覽。")
            result = (target, image, client, "")
        except Exception as exc:
            result = (target, None, None, str(exc))
        self.events.put(("preview", result))

    def show_picker(self, target, image, client, error):
        self.busy = ""
        if self.closing:
            return
        self.update_controls()
        if self.stopping.is_set() or not image:
            self.set_status("warning", error or "已取消預覽。")
            return
        size = image.size
        def selected(box):
            self.selected(Selection(target, size, box, client) if box else None)
        self.set_status("normal", "請在預覽中框選姓名與字幕。")
        Picker(self.root, selected, image)

    def selected(self, area):
        self.area = area
        self.update_controls()
        if not area:
            self.set_status("normal", "已取消選取。")
            return
        if isinstance(area, Selection):
            x1, y1, x2, y2 = area.box
            width, height = x2 - x1, y2 - y1
        else:
            width, height = area["width"], area["height"]
        self.info.configure(text=f"已選取 {width} × {height} px")
        self.set_status("active", "已就緒。按「開始記錄」後才會辨識及儲存字幕。")

    def open_folder(self):
        folder = self.session_file.parent if self.session_file else APP_DIR
        try:
            folder.mkdir(parents=True, exist_ok=True)
            os.startfile(folder)
        except OSError as exc:
            messagebox.showerror("無法開啟紀錄資料夾", str(exc), parent=self.root)

    def toggle(self):
        if self.busy:
            self.stopping.set()
            self.busy = "stopping"
            self.update_controls()
            self.set_status("normal", "正在停止擷取…")
            return
        if not self.area:
            return
        try:
            interval, trim = self.interval.get(), self.trim.get()
            if not 1 <= interval <= 10 or not 0 <= trim <= 500:
                raise ValueError
        except (ValueError, tk.TclError):
            self.set_status("warning", "間隔請填 1–10 秒，左欄請填 0–500 px。")
            return
        try:
            area = trim_area(self.area, trim)
            if isinstance(area, Selection):
                reason = area.target.check()
                if reason:
                    self.set_status("warning", reason)
                    return
            self.session_file = new_session(APP_DIR)
        except (RuntimeError, OSError) as exc:
            self.set_status("warning", str(exc))
            return
        self.error = ""
        self.show_entries([])
        self.busy = "record"
        self.stopping.clear()
        self.footer.configure(text=f"本機儲存　·　{self.session_file.name}　及 JSON")
        self.set_status("normal", "啟動本機辨識中…")
        self.update_controls()
        threading.Thread(target=self.recorder.run, daemon=True, args=(
            area, interval, self.session_file, self.stopping)).start()

    def show_entries(self, entries):
        self.count = len(entries)
        widget = self.preview
        first, last = widget.yview()
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        for item in entries:
            widget.insert("end", item["speaker"] + "\n", "speaker")
            widget.insert("end", item["text"] + "\n\n")
        if last > 0.98:
            widget.see("end")
        else:
            widget.yview_moveto(first)
        widget.configure(state="disabled")

    def drain_events(self):
        try:
            while True:
                kind, data = self.events.get_nowait()
                if kind == "preview":
                    self.show_picker(*data)
                elif kind == "entries":
                    self.show_entries(data)
                elif kind == "status" and self.busy == "record":
                    self.set_status(*data)
                elif kind == "failure":
                    self.error = data
                elif kind == "done":
                    self.busy = ""
                    if self.error:
                        self.set_status("warning", "已停止。" + self.error)
                        if isinstance(self.area, Selection):
                            self.area = None
                            self.info.configure(text="")
                    else:
                        self.set_status("active", f"已停止，已儲存 {self.count} 則字幕。")
                    self.update_controls()
        except queue.Empty:
            pass
        if self.closing and not self.busy:
            self.root.destroy()
        else:
            self.root.after(100, self.drain_events)

    def close(self):
        if self.busy:
            self.closing = True
            self.toggle()
        else:
            self.root.destroy()


if __name__ == "__main__":
    enable_dpi_awareness()
    root = tk.Tk()
    CaptionKeeper(root)
    root.mainloop()
