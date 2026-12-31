# -*- mode: python ; coding: utf-8 -*-
# Papyrus build:   pyinstaller --clean --noconfirm main.spec      -> dist/Papyrus/
#
# One folder, not one file: it starts faster, antivirus programs suspect it less, and the LGPL
# libraries stay replaceable. No UPX (it damages Qt files) and no obfuscation (AGPL).
#
# Bundled files keep their place in the repository, because core/utils/app_paths.resource() looks
# there. `Papyrus --self-check` in the finished build reports anything that is missing.

import os
import subprocess
import sys
from importlib.util import find_spec

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

sys.path.insert(0, os.path.join(SPECPATH, 'release'))
sys.path.insert(1, SPECPATH)
import make_notices
import make_windows_files
from core.plugins.plugin_folders import BUNDLED

WINDOWS = sys.platform == 'win32'
NOTICES = os.path.join(workpath, 'THIRD_PARTY_NOTICES.txt')
make_notices.write(NOTICES)
ONNXRUNTIME = os.path.dirname(find_spec('onnxruntime').origin)
ICON, VERSION_DETAILS = make_windows_files.make(workpath)


def plugin_files():
    """The plugin loader reads plugins from disk by path, so they are shipped as files."""
    for plugin in BUNDLED:
        for folder, folders, files in os.walk(os.path.join('plugins', plugin)):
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


def local_only():
    """Modules that git ignores: features still being built, which are only on a developer's computer."""
    listed = subprocess.run(['git', 'ls-files', '-oi', '--exclude-standard', '-z', 'core', 'gui'],
                            cwd=SPECPATH, capture_output=True, text=True).stdout
    return {path[:-3].replace('/', '.').removesuffix('.__init__') for path in listed.split('\0') if path.endswith('.py')}


LOCAL_ONLY = local_only()
datas = [
    ('icon.png', '.'),
    ('LICENSE', '.'),
    (NOTICES, '.'),
    ('core/pdf_worker.py', 'core'),
    ('core/help/content/*.json', 'core/help/content'),
    ('core/help/content/walkthroughs/*.yaml', 'core/help/content/walkthroughs'),
    ('core/help/content/topics/*.yaml', 'core/help/content/topics'),
    ('core/help/content/images', 'core/help/content/images'),
    ('assets', 'assets'),
    ('qtwebengine_dictionaries', 'qtwebengine_dictionaries'),
    ('gui/components/examples/*.gif', 'gui/components/examples'),
] + list(plugin_files()) + collect_data_files('faster_whisper') + collect_data_files('chromadb')

hiddenimports = [
    'chromadb.telemetry.product.posthog', 'chromadb.api.rust',
    'PySide6.QtMultimedia', 'PySide6.QtMultimediaWidgets', 'PySide6.QtSvg',
    'faster_whisper', 'ctranslate2',
    'PIL', 'PIL.Image',
    # Prepares GLiNER after its download. The other modules are found only through a path that
    # onnxruntime adds while running, so PyInstaller has to be told about them.
    'onnxruntime.quantization', 'sympy', 'fusion_utils', 'onnx_model', 'float16',
    'shape_infer_helper', 'symbolic_shape_infer',
    'huggingface_hub', 'pandas', 'pyzotero', 'pyzotero.zotero',
] + plugin_imports() \
  + [name for package in ('core', 'gui') for name in collect_submodules(package) if name not in LOCAL_ONLY] \
  + collect_submodules('tokenizers')

# Never shipped: development tools, and packages the app only uses when a developer installed them.
excludes = ['tests', 'tools', 'release', 'pytest', '_pytest', 'tkinter', 'PyInstaller', 'pyarmor',
            'pymupdf.layout', 'pymupdf_layout', 'spacy', 'torch', 'IPython', 'matplotlib', 'py',
            'jinja2', 'markupsafe', 'pydot', 'simplejson', 'uvloop', 'httptools',
            'fastapi', 'starlette', 'multipart', 'python_multipart', 'qrcode', 'websockets',
            'watchfiles', 'itsdangerous', 'tzlocal', 'duckdb', 'pyarrow', *sorted(LOCAL_ONLY)]

a = Analysis(
    ['main.py'],
    pathex=[SPECPATH, os.path.join(ONNXRUNTIME, 'transformers'), os.path.join(ONNXRUNTIME, 'tools')],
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
