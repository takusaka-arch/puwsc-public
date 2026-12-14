"""Copy installed dependency license notices into the Windows distribution."""
from importlib import metadata
from pathlib import Path
import re
from shutil import copyfile
import sys

root = Path(sys.argv[1])
for vendor in ("playwright", "pywinauto", "pywin32", "comtypes", "six", "pyee",
               "greenlet", "typing-extensions", "pyinstaller"):
    try:
        distribution = metadata.distribution(vendor)
    except metadata.PackageNotFoundError:
        continue
    for item in distribution.files or ():
        if not re.match(r"(license|licence|notice|copying|copyright)", item.name.casefold()):
            continue
        if ".." in item.parts or item.is_absolute():
            continue
        source = distribution.locate_file(item)
        if source.is_file():
            target = root / vendor / item
            target.parent.mkdir(parents=True, exist_ok=True)
            copyfile(source, target)
