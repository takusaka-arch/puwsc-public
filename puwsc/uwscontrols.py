"""Recognized UWSC control query targets and argument values."""
import re

ITEM_TYPES = {"itm_btn": ("Button", "CheckBox", "RadioButton"),
              "itm_list": ("List", "ComboBox"), "itm_static": ("Text",),
              "itm_tab": ("Tab",)}
TEXT_TYPES = {"str_edit": "Edit", "str_acc_edit": "Edit",
              "str_static": "Text", "str_acc_static": "Text"}
AUTH = re.compile(r"ログ\s*(?:オン|イン)|サインイン|パスワード|\blog\s*(?:in|on)\b|\bsign\s*in\b|\bpassword\b|認証", re.I)
WINDOW_STATUS = {"st_title", "st_class", "st_x", "st_y", "st_width", "st_height",
                 "st_clx", "st_cly", "st_clwidth", "st_clheight", "st_icon",
                 "st_maximized", "st_visible", "st_active", "st_isid", "st_process"}
WINDOW_ACTIONS = {"activate", "min", "max", "normal", "show", "hide", "close",
                  "topmost", "notopmost", "topnoactv"}
CONSTS = set(ITEM_TYPES) | set(TEXT_TYPES)
FUNCS = {"getstr", "getitem", "sendstr", "status", "chkbtn", "ctrlwin"}

# Capture only first arguments of recognized calls, ignoring all quoted strings.
PREFIX = re.compile(r"""(?:"[^"]*"|'[^']*')|\b(GETSTR|GETITEM|SENDSTR|STATUS|CHKBTN|CTRLWIN)\s*\(\s*([A-Za-z_]\w*)\s*(?=[,)])""",
                    re.I | re.ASCII)


def explicit_windows(expr, aliases):
    import json
    def replace(m):
        if m[1] and m[2].casefold() in aliases:
            title, cls = aliases[m[2].casefold()]
            if any(c in title + (cls or "") for c in ['"', "\r", "\n"]):
                return m[0]  # reject rather than interpolate an unsupported literal
            args = [title] + ([cls] if cls else [])
            return m[1] + "(GETID(" + ", ".join(json.dumps(v, ensure_ascii=False) for v in args) + ")"
        return m[0]
    return PREFIX.sub(replace, expr)
