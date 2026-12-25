# -*- mode: python ; coding: utf-8 -*-
# Papyrus build:   pyinstaller --clean --noconfirm main.spec      -> dist/Papyrus/
#
# One folder, not one file: it starts faster, antivirus programs suspect it less, and the LGPL
# libraries stay replaceable. No UPX (it damages Qt files) and no obfuscation (AGPL).
#
# Bundled files keep their place in the repository, because core/utils/app_paths.resource() looks
# there. `Papyrus --self-check` in the finished build reports anything that is missing.

import os
import sys

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

sys.path.insert(0, os.path.join(SPECPATH, 'release'))
import make_notices
import make_windows_files

WINDOWS = sys.platform == 'win32'
NOTICES = os.path.join(workpath, 'THIRD_PARTY_NOTICES.txt')
make_notices.write(NOTICES)
ICON, VERSION_DETAILS = make_windows_files.make(workpath)


def plugin_files():
    """The plugin loader reads plugins from disk by path, so they are shipped as files."""
    for folder, folders, files in os.walk('plugins'):
        folders[:] = [name for name in folders if name not in ('__pycache__', 'dbs', 'tests')]
        for name in files:
            if not name.endswith(('.pyc', '.db', '.sqlite3')):
                yield os.path.join(folder, name), folder


def plugin_imports():
    """Standard-library and package modules that only plugins use: the build cannot see those imports."""
    import ast
    found = set()
    for path, _folder in plugin_files():
        if path.endswith('.py'):
            with open(path, encoding='utf-8') as handle:
                for node in ast.walk(ast.parse(handle.read())):
                    if isinstance(node, ast.Import):
                        found.update(alias.name for alias in node.names)
                    elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
                        found.add(node.module)
    return sorted(name for name in found if name.split('.')[0] not in ('plugins', '__future__'))


datas = [
    ('icon.png', '.'),
    ('LICENSE', '.'),
    (NOTICES, '.'),
    ('core/pdf_worker.py', 'core'),
    ('core/analysis_templates.json', 'core'),
    ('core/bias_datasets/*.json', 'core/bias_datasets'),
    ('core/help/content/*.json', 'core/help/content'),
    ('core/help/content/*.yaml', 'core/help/content'),
    ('assets', 'assets'),
    ('qtwebengine_dictionaries', 'qtwebengine_dictionaries'),
    ('gui/components/examples/*.gif', 'gui/components/examples'),
    ('web/frontend/dist', 'web/frontend/dist'),
] + list(plugin_files()) + collect_data_files('faster_whisper') + collect_data_files('chromadb')

hiddenimports = [
    'chromadb.telemetry.product.posthog', 'chromadb.api.rust',
    'PySide6.QtMultimedia', 'PySide6.QtMultimediaWidgets', 'PySide6.QtSvg',
    'faster_whisper', 'ctranslate2',
    'fastapi', 'multipart', 'python_multipart', 'qrcode', 'PIL', 'PIL.Image',
    'huggingface_hub', 'duckdb', 'pyarrow', 'pandas', 'pyzotero', 'pyzotero.zotero',
] + plugin_imports() \
  + [name for package in ('core', 'gui', 'web') for name in collect_submodules(package)] \
  + collect_submodules('tokenizers') + collect_submodules('uvicorn')

# Never shipped: development tools, and packages the app only uses when a developer installed them.
excludes = ['tests', 'tools', 'release', 'pytest', '_pytest', 'tkinter', 'PyInstaller', 'pyarmor',
            'pymupdf.layout', 'pymupdf_layout', 'spacy', 'torch', 'IPython', 'matplotlib', 'py',
            'sympy', 'mpmath', 'jinja2', 'markupsafe', 'pydot', 'simplejson', 'uvloop', 'httptools',
            'watchfiles', 'itsdangerous', 'tzlocal']

a = Analysis(
    ['main.py'],
    pathex=[SPECPATH],
    binaries=collect_dynamic_libs('onnxruntime') + collect_dynamic_libs('tokenizers'),
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=excludes,
    noarchive=False,
)
make_notices.check_bundle([entry[0] for entry in a.pure]
                          + [entry[0].replace('\\', '/').replace('/', '.') for entry in a.binaries])
make_notices.check_files([entry[1] for entry in a.datas])
pyz = PYZ(a.pure)

exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name='Papyrus',
    icon=ICON if WINDOWS else None,
    version=VERSION_DETAILS if WINDOWS else None,
    debug=False, strip=False, upx=False, console=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name='Papyrus', strip=False, upx=False)
