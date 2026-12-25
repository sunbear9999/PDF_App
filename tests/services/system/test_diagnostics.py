"""The diagnostics report never gives away the user's work: planted secrets must not come through."""
from core.services.system.diagnostics import build_report, clean_log

SECRETS = ("The defendant argued sovereignty", "sk-ant-abcdef0123456789abcdef0123", "hunter2", "thesis draft.pdf",
           "marta", "marta@example.org", "What does chapter two say", "Tribal Notes", "internal.example.org")
LOG = '''[Startup] Papyrus 0.9.0 on win32 at 2026-12-24 10:00:00
[LLM] response: The defendant argued sovereignty
[LLM] prompt: What does chapter two say
[PluginLoader] Loaded: Zotero Integration (zotero) v1.0.0
[PluginLoader] Failed 'x': C:\\Users\\marta\\My Work\\thesis draft.pdf
[System] api_key=sk-ant-abcdef0123456789abcdef0123 password: hunter2 https://internal.example.org/a marta@example.org
The defendant argued sovereignty
  The defendant argued sovereignty: error
2026-12-24 10:00:01,123 WARNING [core.services.x] The defendant argued sovereignty
Traceback (most recent call last):
  File "C:\\Users\\marta\\Tribal Notes\\plugin.py", line 12, in run
    raise ValueError("The defendant argued sovereignty")
  File "/home/marta/app/venv/lib/python3.12/site-packages/fitz/utils.py", line 7, in open
ValueError: The defendant argued sovereignty
json.decoder.JSONDecodeError: Expecting value: The defendant argued sovereignty
FileNotFoundError: [Errno 2] No such file or directory: '/home/marta/Tribal Notes/thesis draft.pdf'
ModuleNotFoundError: No module named 'pyzotero'
'''


def test_planted_secrets_do_not_come_through(tmp_path):
    (tmp_path / "logs").mkdir()
    for name in ("logs/papyrus.log", "logs/native_crash.log", "crash.log", "stall.log"):
        (tmp_path / name).write_text(LOG, encoding="utf-8")
    report = build_report(["Screen 1: 960x540 at 200%"], ["theme", "recent/thesis draft.pdf", "C:\\Users\\marta\\x",
                                                          "notes/Tribal Notes/open"], {"zotero": "1.0"}, str(tmp_path))
    for secret in SECRETS:
        assert secret not in report, secret
    for useful in ("Papyrus 0.9.0", "960x540 at 200%", "zotero 1.0", "recent (1)", "theme (1)",
                   "Loaded: Zotero Integration", "fitz/utils.py, line 7, in open",
                   "ValueError: (message hidden)", "FileNotFoundError: [Errno 2] No such file or directory: <hidden>",
                   "[LLM] (message hidden)", "2026-12-24 10:00:01 WARNING [core.services.x] (message hidden)"):
        assert useful in report, useful


def test_document_lines_are_only_counted():
    assert clean_log("first line of a chat\nsecond line\n[LLM] done") == ["(2 lines hidden)", "[LLM] (message hidden)"]


def test_missing_logs_are_fine(tmp_path):
    assert "empty" in build_report(data_dir=str(tmp_path))
