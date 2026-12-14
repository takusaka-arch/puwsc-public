import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest

from puwsc.core import PlanError, execute
from puwsc.uws import convert
from puwsc.fileops import FileSession, split


def run(root, script, cancel=None):
    entries = []
    execute(convert(script.encode()), cancel or Event(), entries.append, root)
    return entries[:-1]


class UwscFiles(unittest.TestCase):
    def test_import_and_execute_files_in_loop(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "src").mkdir()
            (root / "src" / "data10.csv").write_bytes('名前,値\r\n"日本,語",20\r\n'.encode("cp932"))
            (root / "src" / "data2.csv").write_bytes("種類,付記\r\n".encode("utf-16"))
            messages = run(root, r'''
IF NOT FOPEN("src\", F_EXISTS) THEN EXITEXIT 1
n = GETDIR("src", "data*.csv")
PRINT GETDIR_FILES[0]
FOR name IN GETDIR("src", "*.csv")
  id = FOPEN("src/" + name)
  PRINT FGET(id, 1, 1)
  IF FGET(id, F_LINECOUNT) = 2 THEN PRINT FGET(id, 2, 1)
  ok = FCLOSE(id)
NEXT
id = FOPEN("new.txt", F_WRITE8B)
FPUT(id, "完了")
FCLOSE(id)
''')
            self.assertEqual(messages, ["data2.csv", "種類", "名前", "日本,語"])
            self.assertEqual((root / "new.txt").read_bytes(), "完了\r\n".encode("utf-8-sig"))

    def test_no_flush_on_error_and_preserve_encoding_on_rw(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "note.txt"
            path.write_bytes("元\r\n".encode("cp932"))
            source = '''id = FOPEN("note.txt", F_READ OR F_WRITE)
FPUT(id, "追加")
PRINT FGET(id, F_LINECOUNT)
'''
            with self.assertRaisesRegex(PlanError, "元ファイル 4 行"):
                run(root, source + "n = 1 / 0")
            self.assertEqual(path.read_bytes(), "元\r\n".encode("cp932"))
            self.assertEqual(run(root, source + "FCLOSE(id)"), ["2"])
            self.assertEqual(path.read_bytes(), "元\r\n追加\r\n".encode("cp932"))

    def test_block_path_escape_executable_and_symlink(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            for raw in ('../outside.txt', 'C:\\outside.txt', '\\\\host\\share\\a.txt', 'CON.txt', 'a.txt:stream'):
                with self.subTest(raw=raw), self.assertRaisesRegex(PlanError, "元ファイル 1 行"):
                    run(root, f'id = FOPEN("{raw}", F_EXISTS)')
            with self.assertRaisesRegex(PlanError, "書き込み"):
                run(root, 'id = FOPEN("run.bat", F_WRITE)')
            if os.name != "nt":
                (root / "shortcut").symlink_to(root.parent, target_is_directory=True)
                with self.assertRaisesRegex(PlanError, "リンク"):
                    run(root, 'id = FOPEN("shortcut/a.txt", F_EXISTS)')

    def test_changed_destination_does_not_save_over_a_newer_file(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            path = root / "log.txt"
            path.write_bytes(b"before")
            session = FileSession(root)
            fid = session.open("log.txt", "rw")
            session.put(fid, "proposed", "f_alltext")
            path.write_bytes(b"newer")
            self.assertFalse(session.close(fid, True))
            self.assertEqual(path.read_bytes(), b"newer")
            self.assertEqual(list(root.iterdir()), [path])

    def test_unsupported_options_prevent_earlier_file_actions(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            prefix = 'id = FOPEN("a.txt", F_WRITE)\nFCLOSE(id)\n'
            for unsupported in ['DELETEFILE("a.txt")', 'n = FOPEN("a.txt", F_EXCLUSIVE)',
                                'FPUT(1, "x", 2, 3)', 'count = GETDIR(".", "*", TRUE)']:
                with self.subTest(unsupported=unsupported), self.assertRaisesRegex(PlanError, "元ファイル 3 行"):
                    run(root, prefix + unsupported)
                self.assertEqual(list(root.iterdir()), [])

    def test_line_split_and_missing(self):
        self.assertEqual(split("a\r\n\r\n"), ["a", ""])
        self.assertEqual(split("\r\r\n"), ["", ""])
        with TemporaryDirectory() as temp:
            self.assertEqual(run(Path(temp), 'PRINT FOPEN("missing.txt", F_READ)'), ["-1"])
