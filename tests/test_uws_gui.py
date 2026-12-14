import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import MagicMock, patch

from puwsc import gui


class UwsGui(unittest.TestCase):
    def test_open_check_run_raw_cp932_then_return_to_puws(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "手順.uws"
            raw = "// 日本語のコメント\r\nCALL child()\r\n".encode("cp932")
            path.write_bytes(raw)
            (folder / "child.uws").write_text("EXITEXIT 17", encoding="utf-8")
            native = folder / "new.puws"
            native.write_bytes(b"SLEEP(0)\n")
            buttons = {}
            source = MagicMock()
            logs = MagicMock()
            root = MagicMock()

            def button(*_, **opts):
                widget = MagicMock()
                buttons[opts["text"]] = (widget, opts["command"])
                return widget

            def use_gui():
                buttons["スクリプトを開く"][1]()
                source.insert.assert_called_with("1.0", raw.decode("cp932"))
                source.configure.assert_called_with(state="disabled")
                buttons["スクリプトを保存"][0].configure.assert_called_with(state="disabled")
                buttons["事前チェック"][1]()
                self.assertIn("事前チェック合格", logs.insert.call_args.args[1])
                buttons["実行"][1]()
                # Drain the completed worker's result just as the UI event loop would.
                root.after.call_args.args[1]()
                self.assertIn(("end", "終了コード: 17\n"), [c.args for c in logs.insert.call_args_list])
                self.assertEqual(path.read_bytes(), raw)
                self.assertEqual({f.name for f in folder.iterdir()} - {"logs"}, {"手順.uws", "child.uws", "new.puws"})
                buttons["スクリプトを開く"][1]()
                source.insert.assert_called_with("1.0", "SLEEP(0)\n")
                source.configure.assert_called_with(state="normal")
                buttons["スクリプトを保存"][0].configure.assert_called_with(state="normal")

            class InlineWorker:
                def __init__(self, target, daemon):
                    self.target = target

                def start(self):
                    self.target()

            root.mainloop.side_effect = use_gui
            with (patch.object(gui, "tk", Tk := MagicMock()),
                  patch.object(gui, "ttk", Ttk := MagicMock()),
                  patch.object(gui, "configure_ui_dpi"),
                  patch.object(gui, "scaled_px", return_value=720),
                  patch.object(gui, "ScrolledText", side_effect=[source, logs]),
                  patch.object(gui, "attach_line_numbers"),
                  patch.object(gui, "Thread", InlineWorker),
                  patch.object(gui, "sys", MagicMock(platform="linux")),
                  patch.object(gui.filedialog, "askopenfilename", side_effect=[str(path), str(native)]),
                  patch.dict(os.environ, {"PUWSC_LOG_DIR": str(Path(tmp) / "logs")}),
                  patch.object(gui.messagebox, "askokcancel", return_value=True)):
                Tk.Tk.return_value = root
                Ttk.Button.side_effect = button
                gui.main()


class TypedUwscGui(unittest.TestCase):
    def test_uwsc_typed_into_the_editor_checks_runs_and_saves_as_uws(self):
        text = 'x = 2 + 3\r\nIF x = 5 THEN EXITEXIT 23\r\n'
        typed = text.replace("\r\n", "\n")
        with TemporaryDirectory() as tmp:
            saved = Path(tmp) / "typed.uws"
            buttons = {}
            source = MagicMock()
            source.get.return_value = typed
            logs = MagicMock()
            root = MagicMock()

            def button(*_, **opts):
                widget = MagicMock()
                buttons[opts["text"]] = (widget, opts["command"])
                return widget

            def use_gui():
                buttons["事前チェック"][1]()
                self.assertIn("事前チェック合格", logs.insert.call_args.args[1])
                buttons["実行"][1]()
                root.after.call_args.args[1]()
                self.assertIn(("end", "終了コード: 23\n"), [c.args for c in logs.insert.call_args_list])
                logged = [c.args[1] for c in logs.insert.call_args_list if c.args[1].startswith("実行ログ: ")]
                self.assertEqual(len(logged), 1)
                run_log = Path(logged[0][len("実行ログ: "):].strip())
                self.assertEqual(run_log.parent, Path(tmp) / "logs")
                self.assertIn("終了コード: 23", run_log.read_text(encoding="utf-8"))
                buttons["スクリプトを保存"][1]()
                self.assertEqual(saved.read_bytes(), ("\ufeff" + text).encode("utf-8"))

            class InlineWorker:
                def __init__(self, target, daemon):
                    self.target = target

                def start(self):
                    self.target()

            root.mainloop.side_effect = use_gui
            with (patch.object(gui, "tk", Tk := MagicMock()),
                  patch.object(gui, "ttk", Ttk := MagicMock()),
                  patch.object(gui, "configure_ui_dpi"),
                  patch.object(gui, "scaled_px", return_value=720),
                  patch.object(gui, "ScrolledText", side_effect=[source, logs]),
                  patch.object(gui, "attach_line_numbers"),
                  patch.object(gui, "Thread", InlineWorker),
                  patch.object(gui, "sys", MagicMock(platform="linux")),
                  patch.object(gui.filedialog, "asksaveasfilename", return_value=str(saved)),
                  patch.dict(os.environ, {"PUWSC_LOG_DIR": str(Path(tmp) / "logs")}),
                  patch.object(gui.messagebox, "askokcancel", return_value=True)):
                Tk.Tk.return_value = root
                Ttk.Button.side_effect = button
                gui.main()
