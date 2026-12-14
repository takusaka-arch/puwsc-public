"""Bounded local text I/O for the deliberately small UWSC interpreter."""
from dataclasses import dataclass
import codecs
import csv
from fnmatch import fnmatchcase
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import tempfile

LIMIT = 1024 * 1024
OPEN_MODES = {"f_read", "f_write", "f_write8", "f_write8b", "f_write16", "f_write1", "f_exists"}
ENCODING = {"f_write": "utf-8", "f_write8": "utf-8", "f_write8b": "utf-8-sig",
            "f_write16": "utf-16", "f_write1": "cp932"}
FILE_FUNCS = {"fopen", "fget", "fput", "fclose", "getdir"}


def split(text):
    return re.split(r"\r\n|\r|\n", re.sub(r"(?:\r\n|\r|\n)\Z", "", text)) if text else []


def decode(data):
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encoding = "utf-16"
    elif data.startswith(codecs.BOM_UTF8):
        encoding = "utf-8-sig"
    else:
        try:
            return data.decode("utf-8"), "utf-8"
        except UnicodeDecodeError:
            encoding = "cp932"
    return data.decode(encoding), encoding


@dataclass
class TextFile:
    path: Path
    original: bytes | None
    text: str
    encoding: str
    can_read: bool
    can_write: bool
    dirty: bool


class FileSession:
    def __init__(self, base):
        self.base = Path(base).resolve()
        self.handles = {}
        self.serial = 0

    def path(self, raw, *, directory=False):
        if not isinstance(raw, str) or not 1 <= len(raw) <= 512 or any(ord(c) < 32 for c in raw):
            raise ValueError("ファイル名は空でない相対パスを指定してください。")
        name = PureWindowsPath(raw)
        if name.anchor or ".." in name.parts or raw.startswith(("/", "\\")):
            raise ValueError("手順ファイルのフォルダー配下だけを指定できます。")
        if not name.parts and not directory:
            raise ValueError("ファイル名を指定してください。")
        path = self.base
        for part in name.parts:
            if (part.endswith((".", " ")) or re.search(r'[:*?"<>|]', part)
                    or re.fullmatch(r"(?:CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³])(?:\..*)?", part, re.I)):
                raise ValueError("ファイル名に使えない名前が含まれています。")
            path = path / part
            info = self.info(path)
            if info is not None and self.is_link(info):
                raise ValueError("リンクやジャンクションは指定できません。")
        if not path.resolve().is_relative_to(self.base):
            raise ValueError("手順ファイルのフォルダー配下だけを指定できます。")
        return path

    @staticmethod
    def info(path):
        try:
            return path.lstat()
        except FileNotFoundError:
            return None

    @staticmethod
    def is_link(info):
        return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)

    def snapshot(self, path):
        info = self.info(path)
        if info is None:
            return None
        if self.is_link(info) or not stat.S_ISREG(info.st_mode):
            raise ValueError("通常のテキストファイルだけを指定できます。")
        with path.open("rb") as fp:
            data = fp.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError("テキストファイルは1 MiBまでです。")
        return data

    def open(self, raw, mode):
        if mode == "f_exists":
            directory = isinstance(raw, str) and raw.endswith(("/", "\\"))
            path = self.path(raw, directory=directory)
            return path.is_dir() if directory else path.is_file()
        path = self.path(raw)
        can_read = mode in {"f_read", "rw"}
        can_write = mode != "f_read"
        if can_write and path.suffix.casefold() not in {".txt", ".log", ".csv", ".tsv", ".ini"}:
            raise ValueError("書き込みはTXT、LOG、CSV、TSV、INIに限定しています。")
        if len(self.handles) >= 16:
            raise ValueError("同時に開けるファイルは16件までです。")
        if not path.parent.is_dir():
            return -1
        if any(h.path == path and (h.can_write or can_write) for h in self.handles.values()):
            raise ValueError("同じファイルを複数の書き込み対象として開けません。")
        original = self.snapshot(path)
        if original is None and not can_write:
            return -1
        text, encoding = decode(original or b"") if can_read else ("", ENCODING[mode])
        if "\x00" in text or (not can_read and original and b"\x00" in original
                              and not original.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))):
            raise ValueError("バイナリファイルは扱いません。")
        self.serial += 1
        self.handles[self.serial] = TextFile(path, original, text, encoding, can_read, can_write,
                                             can_write and (not can_read or original is None))
        return self.serial

    def handle(self, fid):
        if fid not in self.handles:
            raise ValueError("ファイルIDが無効か、すでに閉じています。")
        return self.handles[fid]

    def get(self, fid, line, column=0):
        h = self.handle(fid)
        if not h.can_read:
            raise ValueError("読み取りモードで開いたファイルが必要です。")
        if line == "f_alltext":
            return h.text
        lines = split(h.text)
        if line == "f_linecount":
            return len(lines)
        if line < 1 or not 0 <= column <= 1000:
            raise ValueError("行番号は1以上、列番号は0〜1,000で指定してください。")
        value = lines[line-1] if line <= len(lines) else ""
        if not column:
            return value
        try:
            fields = next(csv.reader([value], strict=True), [])
        except csv.Error as exc:
            raise ValueError("単一行のCSVとして読み込めません。") from exc
        return fields[column-1] if column <= len(fields) else ""

    def put(self, fid, value, line):
        h = self.handle(fid)
        if not h.can_write:
            raise ValueError("書き込みモードで開いたファイルが必要です。")
        if type(value) not in {str, int, float, bool}:
            raise ValueError("FPUTには文字列、数値、真偽値を指定してください。")
        value = str(value)
        if "\x00" in value:
            raise ValueError("テキストにNULは書けません。")
        if line == "f_alltext":
            text = value
        else:
            if not 0 <= line <= 10000 or "\r" in value or "\n" in value:
                raise ValueError("行書き込みは1行・行番号0〜10,000に対応します。")
            sep = "\r\n" if "\r\n" in h.text or not h.text else "\n"
            end = sep if line == 0 or h.text.endswith(("\r", "\n")) else ""
            if line == 0:
                prefix = h.text + (sep if h.text and not h.text.endswith(("\r", "\n")) else "")
                text = prefix + value + sep
            else:
                lines = split(h.text)
                lines.extend([""] * max(0, line - len(lines)))
                lines[line-1] = value
                text = sep.join(lines) + end
        if len(text.encode(h.encoding)) > LIMIT:
            raise ValueError("テキストファイルは1 MiBまでです。")
        h.text, h.dirty = text, True

    def close(self, fid, quiet=False):
        try:
            h = self.handle(fid)
            if h.dirty:
                rel = str(h.path.relative_to(self.base))
                if self.snapshot(self.path(rel)) != h.original:
                    raise ValueError("開いた後にファイルが変更されたため保存しませんでした。")
                data = h.text.encode(h.encoding)
                named = tempfile.NamedTemporaryFile(dir=h.path.parent, prefix=".puwsc-", delete=False)
                temporary = Path(named.name)
                try:
                    with named:
                        named.write(data)
                        named.flush()
                        os.fsync(named.fileno())
                    if self.snapshot(self.path(rel)) != h.original:
                        raise ValueError("保存前にファイルが変更されたため上書きしませんでした。")
                    if h.original is None:
                        # A new file must not replace another writer's newly created file.
                        if os.name == "nt":
                            os.rename(temporary, h.path)  # Windows rename does not overwrite.
                        else:
                            os.link(temporary, h.path)
                    else:
                        os.chmod(temporary, stat.S_IMODE(h.path.stat().st_mode))
                        os.replace(temporary, h.path)
                finally:
                    temporary.unlink(missing_ok=True)
            del self.handles[fid]
            return True
        except (OSError, ValueError):
            if quiet:
                return False
            raise

    def listing(self, raw, pattern):
        path = self.path(raw, directory=True)
        if not isinstance(pattern, str) or len(pattern) > 260:
            raise ValueError("GETDIRのファイル指定が正しくありません。")
        directories = pattern == "\\"
        if not directories and any(ch in pattern for ch in "/\\:[]"):
            raise ValueError("GETDIRにはファイル名パターンだけを指定してください。")
        matches = []
        for count, p in enumerate(path.iterdir(), 1):
            if count > 10000:
                raise ValueError("GETDIRの確認は10,000件までです。")
            info = self.info(p)
            if info is None or self.is_link(info) or p.name.startswith(".") or getattr(info, "st_file_attributes", 0) & 2:
                continue
            if (directories and stat.S_ISDIR(info.st_mode)) or (
                    not directories and stat.S_ISREG(info.st_mode)
                    and fnmatchcase(p.name.casefold(), "*" if pattern in {"", "*.*"} else pattern.casefold())):
                matches.append(p.name)
        if len(matches) > 1000:
            raise ValueError("GETDIRの結果は1,000件までです。")
        def key(name):
            return tuple((0, int(s)) if s.isascii() and s.isdigit() else (1, s)
                         for s in re.split(r"([0-9]+)", name.casefold())), name
        return tuple(sorted(matches, key=key))
