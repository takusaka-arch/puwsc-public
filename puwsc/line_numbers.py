"""Line numbers beside the script editor, and marks for the running / failed line."""
import tkinter as tk
from tkinter import font as tkfont

CURRENT_BG = "#fff2a8"   # line that is running now
ERROR_BG = "#ffcccc"     # line where the run stopped with an error
GUTTER_BG = "#f0f0f0"


class LineNumbers:
    """Draws line numbers in a gutter left of a ScrolledText (which keeps working as before)."""

    def __init__(self, text):
        self.text = text
        self.current = None
        self.error = None
        self._pending = False
        self.canvas = tk.Canvas(text.master, width=40, background=GUTTER_BG, highlightthickness=0, borderwidth=0)
        # ScrolledText's str() names its outer frame, so the Text is named by its Tcl path.
        self.canvas.tk.call("pack", "configure", self.canvas._w, "-side", "left", "-fill", "y",
                            "-before", text._w)
        vbar = getattr(text, "vbar", None)

        def yscroll(first, last):
            if vbar is not None:
                vbar.set(first, last)
            self.schedule()

        text.configure(yscrollcommand=yscroll)
        text.tag_configure("puwsc_current", background=CURRENT_BG)
        text.tag_configure("puwsc_error", background=ERROR_BG)
        # A selection stays visible on a marked line.
        text.tag_lower("puwsc_current", "sel")
        text.tag_lower("puwsc_error", "sel")
        for event in ("<Configure>", "<KeyRelease>", "<ButtonRelease-1>", "<MouseWheel>"):
            text.bind(event, lambda _e: self.schedule(), add="+")
        text.bind("<<Modified>>", self._modified, add="+")
        self.canvas.bind("<Configure>", lambda _e: self.schedule())

    def _modified(self, _event=None):
        self.text.edit_modified(False)
        self.schedule()

    def schedule(self):
        if not self._pending:
            self._pending = True
            self.text.after_idle(self.redraw)

    def redraw(self):
        self._pending = False
        text, canvas = self.text, self.canvas
        try:
            last = int(text.index("end-1c").split(".")[0])
        except tk.TclError:
            return
        fnt = tkfont.Font(font=text.cget("font"))
        bold = tkfont.Font(font=text.cget("font"))
        bold.configure(weight="bold")
        pad = fnt.measure("0") // 2 + 2
        width = fnt.measure("0" * max(3, len(str(last)))) + fnt.measure("▶") + pad * 3
        if int(canvas.cget("width")) != width:
            canvas.configure(width=width)
        canvas.delete("all")
        index = text.index("@0,0")
        while True:
            info = text.dlineinfo(index)
            if info is None:
                break
            y = info[1]
            no = int(index.split(".")[0])
            if no == self.error:
                canvas.create_rectangle(0, y, width, y + info[3], fill=ERROR_BG, width=0)
                canvas.create_text(pad, y, anchor="nw", text="✖", font=fnt, fill="#c00000")
                canvas.create_text(width - pad, y, anchor="ne", text=str(no), font=bold, fill="#c00000")
            elif no == self.current:
                canvas.create_rectangle(0, y, width, y + info[3], fill=CURRENT_BG, width=0)
                canvas.create_text(pad, y, anchor="nw", text="▶", font=fnt, fill="#1a5fb4")
                canvas.create_text(width - pad, y, anchor="ne", text=str(no), font=bold, fill="#1a5fb4")
            else:
                canvas.create_text(width - pad, y, anchor="ne", text=str(no), font=fnt, fill="#808080")
            following = text.index(f"{index}+1line")
            if following == index:
                break
            index = following

    def _mark(self, tag, no):
        self.text.tag_remove(tag, "1.0", "end")
        if no:
            self.text.tag_add(tag, f"{no}.0", f"{no}.0+1line")
            self.text.see(f"{no}.0")

    def set_current(self, no):
        """Highlight the line that runs now and scroll it into view."""
        if no == self.current:
            return
        self.current = no
        self._mark("puwsc_current", no)
        self.schedule()

    def set_error(self, no):
        """Show the line where the run failed (the running-line mark moves there)."""
        self.current = None
        self._mark("puwsc_current", None)
        self.error = no
        self._mark("puwsc_error", no)
        self.schedule()

    def clear(self):
        self.current = self.error = None
        self._mark("puwsc_current", None)
        self._mark("puwsc_error", None)
        self.schedule()


def attach_line_numbers(text):
    return LineNumbers(text)
