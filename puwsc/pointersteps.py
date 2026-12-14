"""Explicit layouts of imported UWSC BTN arguments."""
import re

BUTTONS = {"left", "right", "middle"}
STATES = {"": "click", "click": "click", "0": "click",
          "down": "down", "1": "down", "up": "up", "2": "up"}
POINT_KEYS = ("x", "y", "to_x", "to_y", "via_x", "via_y")
ARGUMENTS = {
    **{button: {1: ("delay_ms",), 3: ("x", "y", "delay_ms")}
       for button in BUTTONS | {"touch"}},
    "wheel": {2: ("notches", "delay_ms"), 4: ("notches", "x", "y", "delay_ms")},
    **{"drag-" + button: {6: ("x", "y", "to_x", "to_y", "delay_ms", "hold_ms"),
                           9: ("x", "y", "to_x", "to_y", "delay_ms", "hold_ms",
                               "via_x", "via_y", "via_ms")} for button in BUTTONS},
}


def parse_btn(line, split_args):
    m = re.fullmatch(r"BTN\s*\((.*)\)", line, re.I)
    if not m:
        return None
    args = split_args(m[1])
    if not 1 <= len(args) <= 5:
        raise ValueError("BTNは1〜5引数で指定してください。")
    button, state, x, y, delay = (args + [""] * 5)[:5]
    button = button.casefold()
    if button not in BUTTONS | {"touch", "wheel"}:
        raise ValueError("BTNのボタンはLEFT、RIGHT、MIDDLE、WHEEL、TOUCHです。")
    if bool(x) != bool(y):
        raise ValueError("BTNのxとyは両方指定するか、両方省略してください。")
    if button != "wheel":
        if state.casefold() not in STATES:
            raise ValueError("BTNの状態はCLICK、DOWN、UPまたは0、1、2です。")
        state = STATES[state.casefold()]
    elif not state:
        raise ValueError("WHEELには正または負のノッチ数を指定してください。")
    return button, state, (x, y) if x else (), delay or "0"


def parse_mmv(line, split_args):
    m = re.fullmatch(r"MMV\s*\((.*)\)", line, re.I)
    if not m:
        return None
    args = split_args(m[1])
    if len(args) not in (2, 3) or not all(args[:2]):
        raise ValueError("ドラッグ中のMMVにはx、yと任意の待ち時間を指定してください。")
    return (*args[:2], (args[2] if len(args) == 3 else "") or "0")
