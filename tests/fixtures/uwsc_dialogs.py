"""Disposable native #32770 dialogs that mimic a maintenance tool's batch flow.

1. "パスワードチェック": focused password edit and a "実　行" button.
2. "制御装置一括処理": list of devices, "追　加　>>" and "OK". OK writes the result
   file, then after a moment shows "OK" in the status edit and focuses it.
"""
import ctypes
import sys

import win32api
import win32con as wc
import win32gui as w

OUT = sys.argv[1]
state = {"pw": "", "added": []}
IDC_PW, IDC_RUN = 101, 102
IDC_LIST, IDC_ADD, IDC_STATUS = 201, 202, 203
STYLE = wc.WS_CHILD | wc.WS_VISIBLE | wc.WS_TABSTOP
DLG = wc.DS_SETFONT | wc.WS_POPUP | wc.WS_CAPTION | wc.WS_SYSMENU | wc.WS_VISIBLE | wc.DS_CENTER


def password_proc(h, msg, wp, lp):
    if msg == wc.WM_INITDIALOG:
        w.SetFocus(w.GetDlgItem(h, IDC_PW))
        return False
    if msg == wc.WM_COMMAND and (wp & 0xFFFF) == IDC_RUN:
        state["pw"] = w.GetWindowText(w.GetDlgItem(h, IDC_PW))
        w.DestroyWindow(h)
        open_batch()
        return True
    if msg == wc.WM_CLOSE:
        w.DestroyWindow(h)
        w.PostQuitMessage(0)
        return True
    return False


def batch_proc(h, msg, wp, lp):
    if msg == wc.WM_INITDIALOG:
        lst = w.GetDlgItem(h, IDC_LIST)
        for name in ("装置A", "装置B", "装置C"):
            w.SendMessage(lst, wc.LB_ADDSTRING, 0, name)
        return True
    if msg == wc.WM_COMMAND:
        cid = wp & 0xFFFF
        if cid == IDC_ADD:
            lst = w.GetDlgItem(h, IDC_LIST)
            i = w.SendMessage(lst, wc.LB_GETCURSEL, 0, 0)
            if i >= 0:
                state["added"].append(["A", "B", "C"][i])
            return True
        if cid == wc.IDOK:
            with open(OUT, "w", encoding="utf-8") as f:
                f.write(state["pw"] + ":" + "".join(state["added"]))
            w.SetWindowText(w.GetDlgItem(h, IDC_STATUS), "処理中")
            ctypes.windll.user32.SetTimer(h, 1, 1500, None)
            return True
    if msg == wc.WM_TIMER:
        ctypes.windll.user32.KillTimer(h, 1)
        st = w.GetDlgItem(h, IDC_STATUS)
        w.SetWindowText(st, "OK")
        w.SetFocus(st)
        return True
    if msg == wc.WM_CLOSE:
        w.DestroyWindow(h)
        w.PostQuitMessage(0)
        return True
    return False


def open_batch():
    template = [
        ["制御装置一括処理", (0, 0, 220, 120), DLG, None, (9, "MS UI Gothic")],
        ["ListBox", "", IDC_LIST, (8, 8, 90, 70), STYLE | wc.WS_BORDER | wc.LBS_NOTIFY | wc.WS_VSCROLL],
        ["Button", "追　加　>>", IDC_ADD, (110, 8, 90, 16), STYLE | wc.BS_PUSHBUTTON],
        ["Edit", "待機", IDC_STATUS, (110, 30, 90, 14), STYLE | wc.WS_BORDER | wc.ES_READONLY],
        ["Button", "OK", wc.IDOK, (110, 90, 90, 16), STYLE | wc.BS_PUSHBUTTON],
    ]
    w.CreateDialogIndirect(win32api.GetModuleHandle(None), template, 0, batch_proc)


def main():
    template = [
        ["パスワードチェック", (0, 0, 180, 70), DLG, None, (9, "MS UI Gothic")],
        ["Edit", "", IDC_PW, (10, 10, 100, 14), STYLE | wc.WS_BORDER | wc.ES_PASSWORD],
        ["Button", "実　行", IDC_RUN, (10, 34, 60, 16), STYLE | wc.BS_PUSHBUTTON],
    ]
    w.CreateDialogIndirect(win32api.GetModuleHandle(None), template, 0, password_proc)
    w.PumpMessages()


if __name__ == "__main__":
    main()
