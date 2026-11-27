# PyInstaller: gera dist\AI Dungeon Classic\ (pasta, não arquivo único:
# abre mais rápido e dispara menos alarmes falsos de antivírus).
# Uso: pyinstaller --noconfirm packaging\aidungeon.spec  (o build.bat faz isso)

from pathlib import Path

from PyInstaller.utils.hooks import collect_dynamic_libs

ROOT = Path(SPECPATH).parent
NAME = "AI Dungeon Classic"

a = Analysis(
    [str(ROOT / "desktop.py")],
    pathex=[str(ROOT)],
    # DLLs do CTranslate2 (tradutor local)
    binaries=collect_dynamic_libs("ctranslate2"),
    datas=[
        (str(ROOT / "web"), "web"),
        (str(ROOT / "assets"), "assets"),
        # encoding do GPT-2 já baixado pelo setup.bat: o app funciona sem internet
        (str(ROOT / ".cache" / "tiktoken"), ".cache/tiktoken"),
    ],
    hiddenimports=[
        "tiktoken_ext",
        "tiktoken_ext.openai_public",
        "webview.platforms.edgechromium",
        "webview.platforms.winforms",
        "ctranslate2",
        "sentencepiece",
        "segno",  # QR code do modo remoto (importado só na hora de gerar)
        # ícone da bandeja (app/background.py): o pystray escolhe o backend do Windows
        # na hora, e o Pillow abre o assets/icon.png
        "pystray",
        "pystray._win32",
        "PIL.Image",
        "PIL.PngImagePlugin",
    ],
    excludes=["pytest", "tkinter", "PyInstaller", "_pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=NAME,
    icon=str(ROOT / "assets" / "icon.ico"),
    console=False,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name=NAME, upx=False)
