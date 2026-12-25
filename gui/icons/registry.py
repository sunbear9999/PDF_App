"""Icon names used across Papyrus, the drawing behind each, and the symbols they replace.

Code (``core/`` included) stores a *name* such as ``"save"``. The drawing is looked up here, so
an icon can change in one place. The third column lists the emoji and symbols that plugins, older
projects and saved to-do groups may still carry; they are converted when shown, never rewritten.
"""
from __future__ import annotations

from typing import Dict, Tuple

# name | Lucide file (a leading "*" fills the shape) | symbols shown as this icon
_TABLE = """
add                 | plus                  | ➕ ＋
ai                  | bot                   | 🤖 👾
aliases             | at-sign               |
all_items           | circle-dot-dashed     | ◎
archive             | archive               | 🗄
attachment          | paperclip             | 📎
audio               | headphones            | 🎧
balance             | scale                 | ⚖
bell                | bell                  | 🔔
blocked             | ban                   | ⛔
board               | layout-dashboard      |
board_new           | badge-plus            | 🆕
book                | book-open             | 📖
books               | library               | 📚
box                 | square                | ◻ ⬜
brain               | brain                 | 🧠
calendar            | calendar              | 📅
camera              | camera                | 📸
chart               | chart-column          | 📊
chat                | message-circle        | 💬
check               | check                 | ✓ ✔
clean               | brush-cleaning        | 🧹
clipboard           | clipboard-list        | 📋
clock               | clock                 | 🕒 ◷
close               | x                     | ✕ ✖ ✗
collapsed           | chevron-right         | ▸
compass             | compass               | 🧭
contents            | list-tree             | 📑
copy                | copy                  |
court               | landmark              | 🏛
cut                 | scissors              | ✂
dark                | moon                  | 🌙
data                | table-2               | ▦
delete              | trash-2               | 🗑
document            | file-text             | 📄
dot                 | *circle               | ● ⬤
dot_error           | *circle               | 🔴
dot_ok              | *circle               | 🟢
dot_warning         | *circle               | 🟡
down                | chevron-down          | 🔽
download            | download              | ⬇
dropped             | square-x              | ☒
edit                | pencil                | ✎ ✏
error               | circle-x              | ❌
expand              | maximize-2            | ⤢
expanded            | chevron-down          | ▾
external            | arrow-up-right        | ↗
eye                 | eye                   | 👁
flag                | flag                  | ⚑
focus               | *star                 | ★ ⭐
focus_off           | star                  | ☆
folder              | folder                | 📁
folder_open         | folder-open           | 📂 🗂
fullscreen          | maximize              | ⛶
fullscreen_exit     | minimize              | 🗗
ghost               | ghost                 | 👻
globe               | globe                 | 🌐
graduation          | graduation-cap        | 🎓
health              | stethoscope           | 🩺
help                | circle-question-mark  | ❓
highlight           | highlighter           | 🖍
history             | history               | 🕘
hourglass           | hourglass             | ⏳
idea                | lightbulb             | 💡
image               | image                 | 🖼
import              | inbox                 | 📥
info                | info                  | ℹ ⓘ
jump_source         | arrow-up-left         | ⇱
jump_target         | arrow-down-right      | ⇲
key                 | key                   | 🔑
keyboard            | keyboard              | ⌨
launch              | rocket                | 🚀
lightning           | zap                   | ⚡
link                | link                  | 🔗 ⛓
location            | map-pin               | 📍
mapping             | map                   | 🗺
measure             | ruler                 | 📏
memory              | memory-stick          |
menu                | menu                  | ☰
merge               | git-merge             | ⇉ 🔀
microscope          | microscope            | 🔬
more                | ellipsis              | ⋯
muted               | volume-x              | 🔇
network             | network               | 🕸
news                | newspaper             | 📰
next                | chevron-right         |
not_equal           | equal-not             | ≠
note                | notebook-pen          | 📝
number              | text-cursor-input     |
open                | arrow-up-right        |
outline             | list                  |
package             | package               | 📦
palette             | palette               | 🎨
pause               | pause                 | ⏸
phone               | smartphone            | 📱
pin                 | pin                   | 📌
play                | play                  | ▶
plug                | plug                  | 🔌
previous            | chevron-left          | ◀
puzzle              | puzzle                | 🧩
quote               | quote                 | ❝ ❞
radio               | radio                 | 📡
raw                 | braces                |
read                | book-open-text        |
redo                | redo-2                | ↪ ↷
refresh             | refresh-cw            | 🔄 🔃 ⟳
remove              | minus                 | ➖
reset               | rotate-ccw            | ↺ ⟲
resize              | arrow-up-down         | ↕
save                | save                  | 💾
search              | search                | 🔍 🔎
select_target       | target                | 🎯
send                | arrow-right           | ➜
settings            | settings              | ⚙
shield              | shield                | 🛡
skip                | skip-forward          | ⏭
source_text         | scroll-text           | 📜
sparkles            | sparkles              | ✨
speaker             | volume-2              | 🔊
sticky_note         | sticky-note           | 🗒
stop                | octagon-x             | 🛑
stop_playback       | square                | ⏹
subgroup            | group                 | ⊂
success             | circle-check          | ✅
swap                | arrow-left-right      | ⇄
swatch              | *square               | ■
swatch_on           | circle-dot            | ◉
tag                 | tag                   | 🏷
then                | corner-down-right     | ⤳
timer               | timer                 | ⏱
todo                | square                | ☐
todo_done           | square-check          | ☑
toolbox             | toolbox               | 🧰
tools               | wrench                | 🛠 🔧
tree                | list-tree             | 🌳
undo                | undo-2                | ↶ ↩
unset               | circle                | ○
up                  | chevron-up            | 🔼 ▲ ▴
user                | user                  | 👤
video               | film                  | 🎬
warning             | triangle-alert        | ⚠
window              | app-window            | 🗔 🪟
write               | pen-line              | ✍
zoom_in             | zoom-in               |
zoom_out            | zoom-out              |
card                | square-dot            | ▣
move_down           | chevron-down          | ▼
"""

# Theme colour of icons that report a state. Every use also says the state in words.
ROLE_COLORS = {"dot_ok": "success", "dot_error": "error", "dot_warning": "warning"}
VARIATION_SELECTOR = "\ufe0f"


def _parse() -> Tuple[Dict[str, str], Dict[str, str]]:
    files, symbols = {}, {}
    for line in _TABLE.strip().splitlines():
        name, file, marks = (part.strip() for part in line.split("|"))
        files[name] = file
        symbols.update(dict.fromkeys(marks.split(), name))
    return files, symbols


FILES, SYMBOLS = _parse()


def lucide_files() -> set:
    """Files that must be in ``assets/icons/lucide``."""
    return {file.lstrip("*") + ".svg" for file in FILES.values()}


def resolve(value: str) -> str:
    """Icon name for a name or a symbol; "" when Papyrus has no drawing for it."""
    value = str(value or "").replace(VARIATION_SELECTOR, "").strip()
    return value if value in FILES else SYMBOLS.get(value, "")


def split_symbol(text: str) -> Tuple[str, str]:
    """``"💾 Save"`` -> ``("save", "Save")``. Text without a known leading symbol is unchanged.

    For labels that come from plugins. Never use it on what a user or a document wrote."""
    clean = str(text or "").replace(VARIATION_SELECTOR, "").lstrip()
    name = SYMBOLS.get(clean[:1], "")
    return (name, clean[1:].lstrip()) if name else ("", str(text or ""))
