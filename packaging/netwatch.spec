# Build recipe for PyInstaller. Use "Build NetWatch.bat" to run it.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules
from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct,
                                                 StringTable, VarFileInfo, VarStruct,
                                                 VSVersionInfo)

ROOT = Path(SPECPATH).parent
sys.path.insert(0, str(ROOT))
from netwatch.programs import PARTS, VERSION

package = ROOT / "netwatch"
icon = str(package / "ui" / "assets" / "netwatch.ico")
datas = [(str(package / "db" / "schema.sql"), "netwatch/db"),
         (str(package / "ui" / "theme.qss"), "netwatch/ui"),
         (str(package / "ui" / "assets"), "netwatch/ui/assets")]
datas += [(str(f), "netwatch/ui/fonts") for f in (package / "ui" / "fonts").glob("*.ttf")]

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    datas=datas,
    # Libraries that load parts of themselves by name, which PyInstaller cannot see.
    hiddenimports=collect_submodules("winrt") + collect_submodules("dissect")
    + ["win32timezone"],
    excludes=["tkinter", "pytest", "matplotlib", "IPython", "PySide6.QtQml", "PySide6.QtQuick"],
)
pyz = PYZ(a.pure)

DESCRIPTIONS = {"dashboard": "NetWatch", "collector": "NetWatch Collector",
                "admin": "NetWatch Setup"}


def version_info(file_name, description):
    """What Task Manager and the file's Properties show."""
    numbers = tuple(int(n) for n in VERSION.split(".")) + (0,)
    texts = {"FileDescription": description, "ProductName": "NetWatch", "FileVersion": VERSION,
             "ProductVersion": VERSION, "OriginalFilename": file_name}
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[StringFileInfo([StringTable("040904B0", [StringStruct(k, v)
                                                       for k, v in texts.items()])]),
              VarFileInfo([VarStruct("Translation", [1033, 1200])])])


exes = [EXE(pyz, a.scripts, [], exclude_binaries=True, name=Path(file_name).stem, icon=icon,
            console=False, upx=False, uac_admin=part == "admin",
            version=version_info(file_name, DESCRIPTIONS[part]))
        for part, (file_name, _) in PARTS.items()]
coll = COLLECT(*exes, a.binaries, a.datas, name="NetWatch", upx=False)
