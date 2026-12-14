"""A slow-starting window with a text box: writes what was pasted into it to a file.

It shows its window, then stays busy for a while before it handles input,
like an editor that is still loading. Closes itself after a few seconds.
"""
import json
import os
import sys
import time
import tkinter as tk

out = sys.argv[1]
root = tk.Tk()
root.title("貼り付け先テスト")
text = tk.Text(root, width=40, height=5)
text.pack()


def select_all(_):
    text.tag_add("sel", "1.0", "end-1c")
    text.mark_set("insert", "end-1c")
    return "break"


text.bind("<Control-a>", select_all)
root.update()
time.sleep(1.5)  # busy: input sent now would be lost without waiting for input idle
text.focus_force()


def save():
    # Write a whole new file and swap it in: the test may read it at any moment.
    with open(out + ".tmp", "w", encoding="utf-8") as f:
        json.dump({"text": text.get("1.0", "end-1c"), "insert": text.index("insert"),
                   "end": text.index("end-1c")}, f, ensure_ascii=False)
    try:
        os.replace(out + ".tmp", out)
    except OSError:
        pass  # the test has the file open right now; the next save swaps it in
    root.after(200, save)


save()
root.after(8000, root.destroy)
root.mainloop()
