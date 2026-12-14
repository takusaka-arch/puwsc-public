"""Turn recorded clicks into UWSC script lines (GETID / CLKITEM / MOUSEORG + BTN)."""

HEADER = ("// puwsc で録画した操作。入力欄の文字はクリックした時点の内容を SENDSTR で入れます。"
          "Ctrl+S などのキー操作は記録されないので、必要なら SCKEY や KBD を書き足してください。")

FLAGS = {"Button": "CLK_BTN", "SplitButton": "CLK_BTN", "CheckBox": "CLK_BTN", "RadioButton": "CLK_BTN",
         "MenuItem": "CLK_MENU", "TabItem": "CLK_TAB", "ListItem": "CLK_LIST", "TreeItem": "CLK_TREEVIEW",
         "DataItem": "CLK_LISTVIEW", "Hyperlink": "CLK_LINK"}


def _q(text):
    return '"' + str(text).replace('"', "<#DBL>") + '"'


def _plain(name):
    """Drop the access-key "&" the way Windows draws it ("はい(&Y)" -> "はい(Y)", "&&" -> "&")."""
    return name.replace("&&", "\0").replace("&", "").replace("\0", "&")


def _title(window):
    # "(無題)(更新) - 秀丸" changes with the document; GETID matches partially,
    # so keep only the application part for main windows. Dialogs keep their title.
    title = window.title
    if window.cls != "#32770" and " - " in title:
        tail = title.rsplit(" - ", 1)[1].strip()
        if tail:
            return tail
    return title


def to_uwsc(items, header=True):
    """items: [(Window, action)] as the recorder returns them."""
    lines = [HEADER] if header else []
    previous = None
    waits = 0
    typed = {}
    for i, (target, action) in enumerate(items):
        rec = action.get("_rec") or {}
        nxt = items[i + 1][1] if i + 1 < len(items) else None
        if action["op"] == "app.start":
            if previous is not None:
                lines.append("")
            lines.append(f"EXEC({_q(action['path'])})")
            previous = None
            continue
        if target != previous:
            if previous is not None:
                lines.append("")
            lines.append(f"id = GETID({_q(_title(target))}, {_q(target.cls)}, 10)")
            previous = target
        if rec.get("typed"):
            num, text = rec["typed"]
            if typed.get((target, num)) != text:
                typed[(target, num)] = text
                lines.append(f"SENDSTR(id, {_q(text)}, {num}, TRUE)")
        op = action["op"]
        if op == "app.menu_key":
            lines.append(f'CLKITEM(id, "({action["key"]})", CLK_MENU)')
            continue
        if op == "app.menu":
            lines.append(f"CLKITEM(id, {_q(_plain(action['path_labels'][-1]))}, CLK_MENU)")
            continue
        if op == "app.action":
            t = action.get("target", {})
            name = t.get("name") or rec.get("label") or ""
            flag = FLAGS.get(t.get("type"))
            # A menu opened by a click and followed by a click inside it is replayed by position too.
            opener = t.get("type") == "MenuItem" and nxt is not None and nxt["op"] == "app.click_at"
            if name and flag and not opener:
                name = _plain(name)
                if flag == "CLK_BTN":
                    # A dialog with the same title may still be on screen (秀丸エディタ: 印刷中 → 保存の確認).
                    # Wait until the window GETID finds really has this button.
                    waits += 1
                    lines += [f"FOR _w{waits} = 1 TO 50",
                              f"  IF CHKBTN(id, {_q(name)}) >= 0 THEN BREAK",
                              "  SLEEP(0.2)",
                              f"  id = GETID({_q(_title(target))}, {_q(target.cls)}, 10)",
                              "NEXT"]
                lines.append(f"CLKITEM(id, {_q(name)}, {flag})")
                continue
            if "x" not in rec:
                lines.append(f"// 名前の分からない {t.get('type', '部品')} のクリック（ID {t.get('id', '?')}）")
                continue
            x, y = rec["x"], rec["y"]
        elif op == "app.click_at":
            x, y = action["x"], action["y"]
        else:
            continue
        if rec.get("menu"):
            # 秀丸 draws its menus itself: the item names cannot be read from outside.
            lines.append("// メニューの項目名をアプリから読めないため位置で記録しました。"
                         "名前で押すには CLKITEM(id, \"ファイル(F)\") で開いてから"
                         " CLKITEM(id, \"印刷(P)...\", CLK_MENU) のように書きます"
                         "（ショートカットキーがあれば SCKEY でも可）")
        lines += [f"// 位置でクリック（{_title(target)} の左上から）", "MOUSEORG(id)",
                  f"BTN(LEFT, CLICK, {x}, {y})", "MOUSEORG(0)", "SLEEP(0.5)"]
    return "\n".join(lines) + "\n"


def is_blank_editor(text):
    """Empty, comments only, or just the PUWSC(1) header of a new editor."""
    from .lexer import strip_comment
    rest = [strip_comment(raw).strip(" \t\r　") for raw in text.splitlines()]
    rest = [line for line in rest if line]
    return not rest or (len(rest) == 1 and rest[0].upper().replace(" ", "") == "PUWSC(1)")
