"""Interactive selection in a frozen WGC preview or on the desktop."""
import tkinter as tk
from tkinter import ttk

from PIL import ImageTk


def map_box(start, end, shown, original):
    """Map any drag direction to a clamped pixel box in the source frame."""
    width, height = shown
    w, h = original
    def point(x, y):
        return (round(min(max(0, x), width) * w / width),
                round(min(max(0, y), height) * h / height))
    ax, ay = point(*start)
    bx, by = point(*end)
    return min(ax, bx), min(ay, by), max(ax, bx), max(ay, by)


class Picker(tk.Toplevel):
    def __init__(self, root, callback, image=None):
        super().__init__(root)
        self.withdraw()
        self.callback = callback
        self.desktop = image is None
        self.start = None
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.bind("<Escape>", self.cancel)
        self.title("Caption Keeper 2.0  |  框選字幕")
        self.canvas = canvas = tk.Canvas(self, cursor="crosshair", bg="#111b27",
                                         highlightthickness=0)
        if self.desktop:
            self.configure(bg="black")
            self.attributes("-fullscreen", True)
            self.attributes("-alpha", 0.32)
            self.attributes("-topmost", True)
            canvas.pack(fill="both", expand=True)
        else:
            self.transient(root)
            self.resizable(False, False)
            self.original = image.size
            scale = min(1, self.winfo_screenwidth() * 0.84 / image.width,
                        self.winfo_screenheight() * 0.72 / image.height)
            self.shown = tuple(max(1, round(n * scale)) for n in image.size)
            self.photo = ImageTk.PhotoImage(image.resize(self.shown), master=self)
            ttk.Label(self, text="在預覽上拖曳框選姓名與字幕，放開完成。按 Esc 取消。",
                      wraplength=max(250, self.shown[0]), padding=12).pack(anchor="w")
            canvas.configure(width=self.shown[0], height=self.shown[1])
            canvas.pack()
            canvas.create_image(0, 0, image=self.photo, anchor="nw")
            self.note = ttk.Label(self, text="請略過頭像、工具列與其他內容。", padding=10)
            self.note.pack(anchor="w")
        canvas.bind("<ButtonPress-1>", self.press)
        canvas.bind("<B1-Motion>", self.drag)
        canvas.bind("<ButtonRelease-1>", self.finish)
        self.deiconify()
        self.wait_visibility()
        self.update_idletasks()
        self.grab_set()
        self.focus_set()

    def press(self, event):
        self.start = event.x, event.y
        self.canvas.delete("selection")
        self.canvas.create_rectangle(*self.start, *self.start, tags="selection",
                                     outline="#2ee5bd", width=3)

    def drag(self, event):
        if self.start is not None:
            self.canvas.coords("selection", *self.start, event.x, event.y)

    def finish(self, event):
        if self.start is None:
            return
        if self.desktop:
            shown = self.canvas.winfo_width(), self.canvas.winfo_height()
            original = shown
        else:
            shown, original = self.shown, self.original
        left, top, right, bottom = map_box(self.start, (event.x, event.y), shown, original)
        self.start = None
        if right - left < 80 or bottom - top < 25:
            if self.desktop:
                self.cancel()
            else:
                self.note.configure(text="選取範圍太小，請重新拖曳。")
            return
        if self.desktop:
            result = {"left": left + self.canvas.winfo_rootx(),
                      "top": top + self.canvas.winfo_rooty(),
                      "width": right - left, "height": bottom - top}
        else:
            result = left, top, right, bottom
        self.close(result)

    def cancel(self, event=None):
        self.close(None)

    def close(self, result):
        self.destroy()
        if self.desktop:
            self.master.deiconify()
        self.callback(result)
