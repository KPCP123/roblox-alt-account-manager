"""Build the versioned Windows executable from the repository root."""
import ssl
from pathlib import Path

from PyInstaller.__main__ import run
from PyInstaller.archive.readers import CArchiveReader
from PyInstaller.utils.win32 import versioninfo as vi

from roblox_alt_manager import APP_NAME, __version__


if __name__ == "__main__":
    name = f"RobloxAltManager_{__version__}"
    releases = Path(__file__).resolve().parent.parent / "RAAM_Releases"
    output_dir = releases if releases.is_dir() else Path("dist")
    version = (*map(int, __version__.split(".")), 0)
    info = vi.VSVersionInfo(
        ffi=vi.FixedFileInfo(filevers=version, prodvers=version),
        kids=[
            vi.StringFileInfo([vi.StringTable("040904B0", [
                vi.StringStruct("FileDescription", APP_NAME),
                vi.StringStruct("FileVersion", __version__),
                vi.StringStruct("OriginalFilename", f"{name}.exe"),
                vi.StringStruct("ProductName", APP_NAME),
                vi.StringStruct("ProductVersion", __version__),
            ])]),
            vi.VarFileInfo([vi.VarStruct("Translation", [1033, 1200])]),
        ],
    )
    version_file = Path("build/version.txt")
    version_file.parent.mkdir(exist_ok=True)
    version_file.write_text(str(info), encoding="utf-8")

    # Codex Python loads this distrust list beside ssl.py. Stock Python omits it.
    ssl.create_default_context()
    pem = Path(ssl.__file__).with_name("codex-rejected-cas.pem")
    ssl_data = ["--add-data", f"{pem};."] if pem.is_file() else []
    run([
        "--noconfirm", "--clean", "--onefile", "--noconsole", "--uac-admin",
        "--name", name, "--version-file", str(version_file),
        "--distpath", str(output_dir),
        "--icon", "roblox_alt_manager/app_icon.ico",
        "--add-data", "roblox_alt_manager/ui.html;roblox_alt_manager",
        "--add-data", "roblox_alt_manager/app_icon.ico;roblox_alt_manager",
        *ssl_data,
        "--hidden-import", "webview.platforms.winforms",
        "--hidden-import", "webview.platforms.edgechromium",
        "--hidden-import", "clr", "--hidden-import", "pythonnet",
        "--collect-submodules", "clr_loader",
        "roblox_alt_manager/__main__.py",
    ])

    if ssl_data:
        archive = CArchiveReader(str(output_dir / f"{name}.exe"))
        if pem.name not in archive.toc or archive.extract(pem.name) != pem.read_bytes():
            raise RuntimeError(f"Missing or incorrect {pem.name} in {name}.exe")
