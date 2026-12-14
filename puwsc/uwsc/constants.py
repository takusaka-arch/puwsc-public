"""Built-in UWSC constants.

Values only need to be distinct and combinable with OR the way UWSC scripts
use them; scripts compare them by name, not by literal number.
"""

VK = {
    "LBUTTON": 0x01, "RBUTTON": 0x02, "CANCEL": 0x03, "MBUTTON": 0x04,
    "BACK": 0x08, "TAB": 0x09, "CLEAR": 0x0C, "RETURN": 0x0D, "ENTER": 0x0D,
    "SHIFT": 0x10, "CONTROL": 0x11, "CTRL": 0x11, "MENU": 0x12, "ALT": 0x12,
    "PAUSE": 0x13, "CAPITAL": 0x14, "KANA": 0x15, "KANJI": 0x19, "CONVERT": 0x1C,
    "NONCONVERT": 0x1D, "ESCAPE": 0x1B, "ESC": 0x1B, "SPACE": 0x20,
    "PRIOR": 0x21, "PGUP": 0x21, "NEXT": 0x22, "PGDN": 0x22, "END": 0x23, "HOME": 0x24,
    "LEFT": 0x25, "UP": 0x26, "RIGHT": 0x27, "DOWN": 0x28, "SELECT": 0x29,
    "PRINT": 0x2A, "EXECUTE": 0x2B, "SNAPSHOT": 0x2C, "INSERT": 0x2D, "DELETE": 0x2E,
    "HELP": 0x2F, "LWIN": 0x5B, "RWIN": 0x5C, "WIN": 0x5B, "APPS": 0x5D,
    "NUMPAD0": 0x60, "NUMPAD1": 0x61, "NUMPAD2": 0x62, "NUMPAD3": 0x63, "NUMPAD4": 0x64,
    "NUMPAD5": 0x65, "NUMPAD6": 0x66, "NUMPAD7": 0x67, "NUMPAD8": 0x68, "NUMPAD9": 0x69,
    "MULTIPLY": 0x6A, "ADD": 0x6B, "SEPARATOR": 0x6C, "SUBTRACT": 0x6D, "DECIMAL": 0x6E,
    "DIVIDE": 0x6F, "NUMLOCK": 0x90, "SCROLL": 0x91,
    "LSHIFT": 0xA0, "RSHIFT": 0xA1, "LCONTROL": 0xA2, "RCONTROL": 0xA3,
    "LMENU": 0xA4, "RMENU": 0xA5,
    "OEM_1": 0xBA, "OEM_PLUS": 0xBB, "OEM_COMMA": 0xBC, "OEM_MINUS": 0xBD,
    "OEM_PERIOD": 0xBE, "OEM_2": 0xBF, "OEM_3": 0xC0, "OEM_4": 0xDB, "OEM_5": 0xDC,
    "OEM_6": 0xDD, "OEM_7": 0xDE, "OEM_102": 0xE2,
    "START": 0x5B,
}
for _i in range(10):
    VK[str(_i)] = 0x30 + _i
for _c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    VK[_c] = ord(_c)
for _i in range(1, 25):
    VK[f"F{_i}"] = 0x6F + _i

CONSTANTS = {f"VK_{k}": v for k, v in VK.items()}

CONSTANTS.update({
    # KBD / BTN state
    "CLICK": 0, "DOWN": 1, "UP": 2,
    # BTN buttons
    "LEFT": 0, "RIGHT": 1, "MIDDLE": 2, "WHEEL": 5, "WHEEL2": 6, "TOUCH": 7,
    # CLKITEM kinds and options
    "CLK_BTN": 1, "CLK_LIST": 2, "CLK_TAB": 4, "CLK_MENU": 8, "CLK_TREEVIEW": 16,
    "CLK_TREEVEW": 16, "CLK_LISTVIEW": 32, "CLK_TOOLBAR": 64, "CLK_LINK": 128,
    "CLK_SHORT": 256, "CLK_BACK": 512, "CLK_MUSMOVE": 1024, "CLK_RIGHTCLK": 4096,
    "CLK_LEFTCLK": 8192, "CLK_DBLCLK": 16384, "CLK_FROMLAST": 32768, "CLK_ACC": 65536,
    "CLK_API": 131072, "CLK_UIA": 262144, "CLK_HWND": 524288,
    # GETITEM kinds
    "ITM_BTN": 1, "ITM_LIST": 2, "ITM_MENU": 4, "ITM_TAB": 8, "ITM_TREEVIEW": 16,
    "ITM_TREEVEW": 16, "ITM_LISTVIEW": 32, "ITM_EDIT": 64, "ITM_STATIC": 128,
    "ITM_STATUSBAR": 256, "ITM_TOOLBAR": 512, "ITM_LINK": 1024, "ITM_ACCCLK": 2048,
    "ITM_ACCCLK2": 4096, "ITM_ACCTXT": 8192, "ITM_ACCEDIT": 16384, "ITM_BACK": 32768,
    "ITM_FROMLAST": 65536,
    # GETSTR kinds
    "STR_EDIT": 0, "STR_STATIC": 1, "STR_STATUS": 2, "STR_ACC_EDIT": 3,
    "STR_ACC_STATIC": 4, "STR_ACC_CELL": 5, "STR_UIA": 6,
    # STATUS kinds
    "ST_TITLE": 0, "ST_CLASS": 1, "ST_X": 2, "ST_Y": 3, "ST_WIDTH": 4, "ST_HEIGHT": 5,
    "ST_CLX": 6, "ST_CLY": 7, "ST_CLWIDTH": 8, "ST_CLHEIGHT": 9, "ST_PARENT": 10,
    "ST_ICON": 11, "ST_MAXIMIZED": 12, "ST_VISIBLE": 13, "ST_ACTIVE": 14, "ST_BUSY": 15,
    "ST_ISID": 16, "ST_WIN64": 17, "ST_PATH": 18, "ST_PROCESS": 19, "ST_MONITOR": 20,
    "ST_HWND": 21, "ST_ALL": 22,
    # CTRLWIN commands
    "CLOSE": 1, "CLOSE2": 2, "ACTIVATE": 3, "HIDE": 4, "SHOW": 5, "MIN": 6, "MAX": 7,
    "NORMAL": 8, "TOPMOST": 9, "NOTOPMOST": 10, "TOPNOACTV": 11,
    # GETID special targets
    "GET_ACTIVE_WIN": "__ACTIVE__", "GET_FROMPOINT_WIN": "__FROMPOINT__",
    "GET_FROMPOINT_OBJ": "__FROMPOINTOBJ__", "GET_THISUWSC_WIN": "__THISUWSC__",
    "GET_LOGPRINT_WIN": "__LOGPRINT__", "GET_BALLOON_WIN": "__BALLOON__",
    "GET_FUNC_WIN": "__FUNC__", "GET_FORM_WIN": "__FORM__",
    # MSGBOX buttons / results
    "BTN_OK": 1, "BTN_CANCEL": 2, "BTN_ABORT": 4, "BTN_RETRY": 8, "BTN_IGNORE": 16,
    "BTN_YES": 32, "BTN_NO": 64,
    # BROWSERCONTROL
    "BC_CHROME": 1, "BC_MSEDGE": 2, "BC_EDGE": 2,
    # FOPEN / FGET / FPUT
    "F_READ": 1, "F_WRITE": 2, "F_WRITE1": 4, "F_WRITE8": 8, "F_WRITE8B": 16,
    "F_WRITE16": 32, "F_EXISTS": 64, "F_NOCR": 128, "F_TAB": 256, "F_EXCLUSIVE": 512,
    "F_LINECOUNT": -1, "F_ALLTEXT": -2, "F_INSERT": -3,
    # HASHTBL
    "HASH_CASECARE": 0x1000, "HASH_SORT": 0x2000,
    "HASH_EXISTS": -103, "HASH_REMOVE": -104, "HASH_KEY": -101, "HASH_VAL": -102,
    "HASH_REMOVEALL": -105,
    # STRCONV
    "SC_LOWERCASE": 0x100, "SC_UPPERCASE": 0x200, "SC_HIRAGANA": 0x100000,
    "SC_KATAKANA": 0x200000, "SC_HALFWIDTH": 0x400000, "SC_FULLWIDTH": 0x800000,
    # REPLACE / POS etc.
    "SLCT_BTN": 1, "SLCT_CHK": 2, "SLCT_RDO": 4, "SLCT_CMB": 8, "SLCT_LST": 16,
    "SLCT_STR": 64, "SLCT_NUM": 128,
})
