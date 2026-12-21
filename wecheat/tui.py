"""终端界面（textual）。全程只读。

视觉规范（参考 Linear / GitHub Light / hurt）：
- 去掉 OptionList 默认的粗 tall 边框与高饱和蓝底选中态，改为极简 1px 细线分隔 + 柔和柔雾选中态
- 默认浅色主题（GitHub Light），按 ctrl+t 循环切换 6 套深浅配色
- 左侧固定 40 列：默认只展示「私聊」分组（每页 20 条），[ / ] 或 c 切分组，p / n 翻页，1~20+Enter 跳转
- 右侧消息区：右=我、左=对方、中=系统；支持 Kitty 高清真图内联显示，按 Enter / o 在 TUI 内全屏放大预览
"""
from __future__ import annotations

import atexit
import io
import math
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unicodedata

from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from . import theme as themes
from .config import ConfigError, find_db_root, load_key_material
from .media import (
    attach_root,
    build_kitty_placeholder,
    decode_dat,
    detect_xor_key,
    guess_extension_bytes,
    image_candidates,
    kitty_delete_sequence,
    load_image_keys,
    prepare_kitty_image,
    render_halfblock_bytes,
    supports_kitty_graphics,
)
from .store import Store

NL = chr(10)
MSG_PAGE = 100
CHAT_PAGE_SIZE = 20
LEFT_COL_WIDTH = 40
IMAGE_MAX_COLS = 34
IMAGE_MAX_ROWS = 13

TABS = [
    ("private", "私聊"),
    ("group", "群聊"),
    ("official", "公众号"),
    ("openim", "企微"),
    ("all", "全部"),
]
TAB_LABELS = dict(TABS)
TAB_KEYS = [k for k, _ in TABS]

_PREVIEW_DIR = None


def _get_preview_dir() -> pathlib.Path:
    global _PREVIEW_DIR
    if _PREVIEW_DIR is None:
        _PREVIEW_DIR = pathlib.Path(tempfile.mkdtemp(prefix="wecheat-img-"))
        os.chmod(str(_PREVIEW_DIR), 0o700)
        atexit.register(lambda d=_PREVIEW_DIR: shutil.rmtree(str(d), ignore_errors=True))
    return _PREVIEW_DIR


def _char_width(ch: str) -> int:
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def _display_width(text: str) -> int:
    return sum(_char_width(ch) for ch in text)


def _fit(text: str, width: int) -> str:
    out = ""
    used = 0
    for ch in text:
        w = _char_width(ch)
        if used + w > width:
            break
        out += ch
        used += w
    return out + " " * (width - used)


def _truncate(text: str, max_width: int) -> str:
    if _display_width(text) <= max_width:
        return text
    out = ""
    used = 0
    for ch in text:
        w = _char_width(ch)
        if used + w + 1 > max_width:
            return out + "…"
        out += ch
        used += w
    return out


def _wrap_lines(text: str, max_width: int):
    max_width = max(16, int(max_width))
    out = []
    for para in (text or "").split(NL):
        if not para:
            out.append("")
            continue
        cur = ""
        used = 0
        for ch in para:
            w = _char_width(ch)
            if used + w > max_width and cur:
                out.append(cur)
                cur = ch
                used = w
            else:
                cur += ch
                used += w
        if cur:
            out.append(cur)
    return out or [""]


def _indent_rich_text(rich_text: Text, left_pad: int) -> Text:
    if left_pad <= 0:
        return rich_text
    pad = " " * left_pad
    lines = rich_text.split(NL)
    out = Text()
    for idx, line in enumerate(lines):
        out.append(pad)
        out.append_text(line)
        if idx + 1 < len(lines):
            out.append(NL)
    return out


def image_box(title: str, detail: str, height: int = 6) -> str:
    width = 34
    inner = width - 2
    lines = [chr(0x256D) + chr(0x2500) * inner + chr(0x256E)]
    rows = [title, detail, "Enter / o 全屏放大预览"]
    for row in rows:
        lines.append(chr(0x2502) + _fit(row, inner) + chr(0x2502))
    while len(lines) < height - 1:
        lines.append(chr(0x2502) + " " * inner + chr(0x2502))
    lines.append(chr(0x2570) + chr(0x2500) * inner + chr(0x256F))
    return NL.join(lines)


def _bubble_lines(lines, align: str, pane_width: int, is_self: bool, pal: dict) -> Text:
    max_content = max((_display_width(l) for l in lines), default=1)
    inner = max(2, max_content)
    box_w = inner + 4
    left_pad = max(0, pane_width - box_w - 1) if align == "right" else 1
    pad = " " * left_pad
    border_style = pal["accent"] if is_self else pal["border_u"]
    fg_style = pal["fg"]
    top = chr(0x256D) + chr(0x2500) * (inner + 2) + chr(0x256E)
    bot = chr(0x2570) + chr(0x2500) * (inner + 2) + chr(0x256F)

    out = Text()
    out.append(pad + top + NL, style=border_style)
    for line in lines:
        out.append(pad + chr(0x2502) + " ", style=border_style)
        out.append(_fit(line, inner), style=fg_style)
        out.append(" " + chr(0x2502) + NL, style=border_style)
    out.append(pad + bot, style=border_style)
    return out


def chat_row_text(number: int, item: dict, pal: dict, row_width: int = 35) -> Text:
    """清爽单行会话项：序号(柔灰) + 会话名(主墨色) + 未读徽标 + 右对齐时间(柔灰)。"""
    when = (item["last_time_iso"] or "")[11:16]
    unread_str = (" " + str(item["unread_count"])) if item["unread_count"] else ""
    right_len = len(when) + len(unread_str) + (2 if unread_str else 1)
    name_budget = max(8, row_width - 4 - right_len)
    name = _truncate(item["display_name"] or item["username"], name_budget)
    gap = max(1, row_width - 4 - _display_width(name) - right_len)

    t = Text()
    t.append("%2d  " % number, style=pal["subtle"])
    t.append(name, style=pal["fg"])
    t.append(" " * gap)
    if unread_str:
        t.append(unread_str + " ", style="bold " + pal["accent"])
    t.append(when, style=pal["muted"])
    t.append(NL)
    return t


def message_prompt(row):
    who = row["sender_name"] or row["sender"] or ""
    head = row["time_iso"] + "  " + who + "  [" + row["type_name"] + "]"
    body = image_box("IMAGE #" + str(row["local_id"]), "本地图片") if row["type"] == 3 else (row["content"] or "")
    return head + NL + body + NL


class ChatList(OptionList):
    def action_select(self):
        app = self.app
        if getattr(app, "goto_buffer", ""):
            app.jump_to_number(int(app.goto_buffer))
            app.goto_buffer = ""
            app.update_status()
            return
        super().action_select()

    def action_page_down(self):
        self.app.action_next_chat_page()

    def action_page_up(self):
        self.app.action_prev_chat_page()


class MessageList(OptionList):
    def action_cursor_up(self):
        app = self.app
        if self.highlighted == 0 and app.has_older():
            app.load_older()
            return
        super().action_cursor_up()

    def action_page_up(self):
        app = self.app
        if self.highlighted is not None and self.highlighted <= 1 and app.has_older():
            app.load_older()
            return
        super().action_page_up()

    def action_select(self):
        self.app.action_open_media()


class ImageViewerScreen(Screen):
    """TUI 内置全屏图片预览器：占满整个终端窗口居中放大，支持 ←/→ 切图与 Esc 返回。"""

    CSS = """
    ImageViewerScreen { background: $background; }
    #viewer-top { height: 3; background: $surface; align-vertical: middle; }
    #viewer-info { width: 1fr; height: 100%; content-align: left middle; padding: 0 2; color: $foreground; }
    #viewer-mode { width: auto; height: 100%; content-align: right middle; padding: 0 2; color: $text-muted; }
    #viewer-canvas { width: 1fr; height: 1fr; content-align: center middle; padding: 0 1; }
    #viewer-bottom { height: 3; background: $surface; align-vertical: middle; }
    #viewer-hint { width: 1fr; height: 100%; content-align: center middle; padding: 0 2; color: $text-muted; }
    """

    BINDINGS = [
        ("escape", "close", "关闭"),
        ("q", "close", "关闭"),
        ("space", "close", "关闭"),
        ("enter", "close", "关闭"),
        ("left", "prev_image", "上一张"),
        ("h", "prev_image", "上一张"),
        ("p", "prev_image", "上一张"),
        ("right", "next_image", "下一张"),
        ("l", "next_image", "下一张"),
        ("n", "next_image", "下一张"),
        ("e", "external_open", "系统预览"),
    ]

    def __init__(self, image_rows: list, index: int = 0):
        super().__init__()
        self.image_rows = image_rows
        self.index = max(0, min(index, len(image_rows) - 1))
        self._active_kitty_id = None
        self._last_decoded = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="viewer-top"):
            yield Static("", id="viewer-info")
            yield Static("", id="viewer-mode")
        yield Static("", id="viewer-canvas")
        with Horizontal(id="viewer-bottom"):
            yield Static("← / → (h/l) 切换图片   ·   e 系统预览   ·   Esc / 空格 / q 返回聊天", id="viewer-hint")

    def on_mount(self):
        self.render_current()

    def on_resize(self):
        self.render_current()

    def _clear_kitty(self):
        if self._active_kitty_id is not None and self.app._can_write_kitty():
            try:
                self.app._write_terminal(kitty_delete_sequence(self._active_kitty_id))
            except Exception:
                pass
            self._active_kitty_id = None

    def _decode_row(self, row: dict):
        md5 = row.get("image_md5", "")
        paths = image_candidates(self.app.media_root, row.get("chat", ""), md5, row["create_time"], prefer_thumb=False)
        last_err = "未找到本地图片文件"
        for path in paths:
            try:
                plain = decode_dat(path, image_aes=self.app.image_aes, image_xor=self.app.image_xor)
                ext = guess_extension_bytes(plain)
                if ext != ".bin":
                    return plain, ext, ""
                last_err = "微信私有格式暂不支持预览"
            except Exception as exc:
                last_err = str(exc)[:48]
        return None, "", last_err

    def render_current(self):
        self._clear_kitty()
        self._last_decoded = None
        row = self.image_rows[self.index]
        app = self.app
        who = "我" if row.get("is_self") else (row.get("sender_name") or row.get("sender") or "对方")
        when = (row.get("time_iso") or "")[5:16].replace("T", " ")

        avail_cols = max(24, min(260, (self.size.width or app.size.width or 120) - 4))
        avail_rows = max(10, min(120, (self.size.height or app.size.height or 40) - 5))

        plain, ext, err = self._decode_row(row)
        use_kitty = app._can_write_kitty()

        if plain is None:
            self.query_one("#viewer-info", Static).update(
                f"图片预览 · {self.index + 1}/{len(self.image_rows)} · {who} · {when}"
            )
            self.query_one("#viewer-mode", Static).update("无法解码")
            self.query_one("#viewer-canvas", Static).update(image_box("无法预览 #" + str(row["local_id"]), err))
            return

        self._last_decoded = (plain, ext, row.get("image_md5", ""), row["local_id"])

        if use_kitty:
            img_id = app._kitty_next_id
            app._kitty_next_id += 1
            seq, cols, rows, ow, oh = prepare_kitty_image(
                plain, img_id, max_cols=avail_cols, max_rows=avail_rows, px_per_col=28
            )
            app._write_terminal(seq)
            self._active_kitty_id = img_id
            self.query_one("#viewer-info", Static).update(
                f"图片预览 · {self.index + 1}/{len(self.image_rows)} · {who} · {when} · {ow}×{oh} {ext.lstrip('.').upper()}"
            )
            self.query_one("#viewer-mode", Static).update(f"Kitty 高清 · {cols}×{rows}")
            self.query_one("#viewer-canvas", Static).update(build_kitty_placeholder(img_id, cols, rows, left_pad=0))
            return

        from PIL import Image
        with Image.open(io.BytesIO(plain)) as im:
            ow, oh = im.size
        hb = render_halfblock_bytes(plain, width=avail_cols, height=avail_rows)
        lines = str(hb).splitlines()
        cols = len(lines[0]) if lines else 0
        rows = len(lines)
        self.query_one("#viewer-info", Static).update(
            f"图片预览 · {self.index + 1}/{len(self.image_rows)} · {who} · {when} · {ow}×{oh} {ext.lstrip('.').upper()}"
        )
        self.query_one("#viewer-mode", Static).update(f"全屏预览 · {cols}×{rows}")
        self.query_one("#viewer-canvas", Static).update(hb)

    def action_prev_image(self):
        if self.index > 0:
            self.index -= 1
            self.render_current()

    def action_next_image(self):
        if self.index + 1 < len(self.image_rows):
            self.index += 1
            self.render_current()

    def action_external_open(self):
        if not self._last_decoded:
            return
        plain, ext, md5, lid = self._last_decoded
        dest = _get_preview_dir() / (str(lid) + "_" + md5[:12] + ext)
        dest.write_bytes(plain)
        os.chmod(str(dest), 0o600)
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(dest)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(["xdg-open", str(dest)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.app.notify("已在系统预览打开：" + dest.name)

    def action_close(self):
        self._clear_kitty()
        self.app.pop_screen()


class WecheatApp(App):
    TITLE = "wecheat"

    CSS = """
    Screen { background: $background; color: $foreground; scrollbar-size: 0 0; }

    /* 彻底移除 OptionList 默认粗 tall 边框与刺眼亮蓝选中块（改用 Linear/GitHub 极简柔雾态） */
    OptionList {
        border: none;
        background: $background;
        color: $foreground;
        padding: 0;
        scrollbar-size: 0 0;
    }
    OptionList:focus {
        border: none;
    }
    OptionList > .option-list--option {
        padding: 0 1;
    }
    OptionList > .option-list--option-hover {
        background: $panel;
        color: $foreground;
    }
    OptionList > .option-list--option-highlighted {
        background: $boost;
        color: $foreground;
    }
    OptionList:focus > .option-list--option-highlighted {
        background: $boost;
        color: $foreground;
    }

    /* 消息区选中项用极淡底色，绝不盖住图片与气泡 */
    #messages > .option-list--option-highlighted {
        background: $panel;
        color: $foreground;
    }
    #messages:focus > .option-list--option-highlighted {
        background: $panel;
        color: $foreground;
    }

    /* 搜索框极简边框 */
    #search {
        display: none;
        height: 3;
        margin: 0 2;
        border: solid $secondary;
        background: $surface;
        color: $foreground;
    }
    #search:focus {
        border: solid $accent;
    }
    #search.show {
        display: block;
    }

    /* 顶栏：height=3 上下各留 1 行呼吸感，文字在 bar 内严格垂直居中 */
    #topbar { height: 3; background: $surface; align-vertical: middle; }
    #tabs { width: 41; height: 100%; content-align: left middle; padding: 0 2; }
    #title { width: 1fr; height: 100%; content-align: left middle; padding: 0 2; color: $foreground; }
    #theme-tag { width: auto; height: 100%; content-align: right middle; padding: 0 2; color: $text-muted; }

    /* 主体：左右窗体各加 1px 圆角细边框（非活跃=$secondary 浅灰，活跃=$accent 主题色） */
    #body { height: 1fr; padding: 0 1; }
    #left {
        width: 40;
        border: round $secondary;
        background: $background;
        scrollbar-size: 0 0;
    }
    #left:focus-within {
        border: round $accent;
    }
    #chats { height: 1fr; padding: 0 1; }
    #pager { height: 1; padding: 0 1; background: $surface; color: $text-muted; }
    #right {
        width: 1fr;
        border: round $secondary;
        background: $background;
        scrollbar-size: 0 0;
    }
    #right:focus-within {
        border: round $accent;
    }
    #messages { height: 1fr; padding: 0 1; }

    /* 底栏：height=3 严格垂直居中，与顶栏/主体左列对齐 */
    #bottombar { height: 3; background: $surface; align-vertical: middle; }
    #status-left { width: 41; height: 100%; content-align: left middle; padding: 0 2; color: $text-muted; }
    #status-right { width: 1fr; height: 100%; content-align: right middle; padding: 0 2; color: $text-muted; }
    """

    BINDINGS = [
        ("q", "quit", "退出"),
        ("left_square_bracket", "prev_tab", "上一分组"),
        ("right_square_bracket", "next_tab", "下一分组"),
        ("c", "next_tab", "切分组"),
        ("p", "prev_chat_page", "上页"),
        ("n", "next_chat_page", "下页"),
        ("o", "open_media", "全屏看图"),
        ("slash", "open_search", "搜索"),
        ("r", "refresh", "刷新"),
        ("ctrl+t", "cycle_theme", "主题"),
    ]

    def __init__(self, theme_name="auto"):
        super().__init__()
        themes.register_all(self)
        self.store = Store(find_db_root(), load_key_material())
        self.media_root = attach_root(self.store.root)
        self.image_aes, self.image_xor = load_image_keys()
        if self.image_xor is None:
            self.image_xor = detect_xor_key(self.store.root)
        self._img_cache = {}
        self._kitty_sent = {}
        self._kitty_next_id = 100
        self._last_pane_width = 0
        self.preset = themes.resolve(theme_name)
        self.current = None
        self.active_tab = "private"
        self.chat_page = 0
        self.filter_query = ""
        self.goto_buffer = ""
        self.all_grouped = {}
        self.page_chats = []
        self.msg_rows = []
        self.oldest_seq = None

    def compose(self) -> ComposeResult:
        with Horizontal(id="topbar"):
            yield Static("", id="tabs")
            yield Static("在左侧选择会话", id="title")
            yield Static("", id="theme-tag")
        yield Input(placeholder="搜索当前分组会话名 / 备注 / username，回车生效，Esc 关闭", id="search")
        with Horizontal(id="body"):
            with Vertical(id="left"):
                yield ChatList(id="chats", markup=False)
                yield Static("", id="pager")
            with Vertical(id="right"):
                yield MessageList(id="messages", markup=False)
        with Horizontal(id="bottombar"):
            yield Static("", id="status-left")
            yield Static("[ ] 切分组  ·  p/n 翻页  ·  Tab 焦点  ·  / 搜索  ·  Enter/o 全屏图  ·  ctrl+t 主题  ·  q 退出", id="status-right")

    def on_mount(self):
        self.theme = self.preset
        self.reload_sessions()
        self.update_title()
        self.update_theme_tag()
        self.query_one("#chats", ChatList).focus()

    def _can_write_kitty(self) -> bool:
        if not supports_kitty_graphics():
            return False
        driver = getattr(self, "_driver", None)
        if driver is None or type(driver).__name__ == "HeadlessDriver":
            return False
        return True

    def _write_terminal(self, seq: str):
        driver = getattr(self, "_driver", None)
        target = getattr(driver, "_file", None) or sys.__stdout__
        if target is not None:
            target.write(seq)
            target.flush()

    def _pane_width(self) -> int:
        try:
            w = self.query_one("#messages", MessageList).content_size.width
            if w and w > 30:
                return max(48, w - 2)
        except Exception:
            pass
        return max(48, (self.size.width or 120) - LEFT_COL_WIDTH - 6)

    def on_resize(self):
        if self.current and self.msg_rows:
            w = self._pane_width()
            if abs(w - self._last_pane_width) >= 4:
                view = self.query_one("#messages", MessageList)
                self.rebuild_messages(highlight=view.highlighted)

    def _palette(self) -> dict:
        return themes.palette_hex(self.preset)

    def update_theme_tag(self):
        label, _ = themes.PRESET_LABELS.get(self.preset, (self.preset, ""))
        self.query_one("#theme-tag", Static).update(label)

    # ---------- 左侧分组与分页 ----------
    def reload_sessions(self):
        items = self.store.sessions(limit=0, query=self.filter_query or None)
        grouped = {key: [] for key in TAB_KEYS}
        for item in items:
            cat = self.store.chat_category(item["username"])
            if cat in grouped:
                grouped[cat].append(item)
            grouped["all"].append(item)
        self.all_grouped = grouped
        self.chat_page = 0
        self.render_chat_page()

    def _current_list(self):
        return self.all_grouped.get(self.active_tab, [])

    def _total_pages(self) -> int:
        return max(1, math.ceil(len(self._current_list()) / CHAT_PAGE_SIZE))

    def render_tabs(self):
        pal = self._palette()
        bar = Text()
        for idx, (key, label) in enumerate(TABS):
            cnt = len(self.all_grouped.get(key, []))
            if key == self.active_tab:
                bar.append(" " + label + " " + str(cnt) + " ", style="bold " + pal["accent_fg"] + " on " + pal["accent"])
            else:
                bar.append(label, style=pal["muted"])
            if idx + 1 < len(TABS):
                bar.append(" ")
        self.query_one("#tabs", Static).update(bar)

    def render_chat_page(self):
        self.render_tabs()
        pal = self._palette()
        rows = self._current_list()
        total_pages = self._total_pages()
        self.chat_page = max(0, min(self.chat_page, total_pages - 1))
        start = self.chat_page * CHAT_PAGE_SIZE
        slice_rows = rows[start:start + CHAT_PAGE_SIZE]
        self.page_chats = [item["username"] for item in slice_rows]

        view = self.query_one("#chats", ChatList)
        view.clear_options()
        row_w = LEFT_COL_WIDTH - 6
        for idx, item in enumerate(slice_rows, start=1):
            view.add_option(Option(chat_row_text(idx, item, pal, row_width=row_w), id="chat:" + item["username"]))
        if slice_rows:
            view.highlighted = 0

        pager = "第 %d/%d 页 · 共 %d 条" % (self.chat_page + 1, total_pages, len(rows))
        self.query_one("#pager", Static).update(pager)
        self.update_status()

    def switch_tab(self, delta: int):
        idx = TAB_KEYS.index(self.active_tab) if self.active_tab in TAB_KEYS else 0
        self.active_tab = TAB_KEYS[(idx + delta) % len(TAB_KEYS)]
        self.chat_page = 0
        self.goto_buffer = ""
        self.render_chat_page()

    def action_prev_tab(self):
        self.switch_tab(-1)

    def action_next_tab(self):
        self.switch_tab(1)

    def action_prev_chat_page(self):
        if self.chat_page > 0:
            self.chat_page -= 1
            self.goto_buffer = ""
            self.render_chat_page()

    def action_next_chat_page(self):
        if self.chat_page + 1 < self._total_pages():
            self.chat_page += 1
            self.goto_buffer = ""
            self.render_chat_page()

    def jump_to_number(self, number: int):
        if number < 1 or number > len(self.page_chats):
            self.notify("本页只有 1~" + str(len(self.page_chats)) + " 号会话", severity="warning")
            return
        username = self.page_chats[number - 1]
        view = self.query_one("#chats", ChatList)
        view.highlighted = number - 1
        self.open_chat(username)

    # ---------- 右侧消息与高清图片 ----------
    def _render_row(self, row: dict, pane_width: int) -> Text:
        pal = self._palette()
        max_bubble = max(24, min(60, int(pane_width * 0.64)))

        if row["type"] in (10000, 10002) or (not row.get("sender") and not row.get("sender_name")):
            short_time = (row["time_iso"] or "")[5:16].replace("T", " ")
            label = short_time + "  " + (row["content"] or "[系统消息]").replace(NL, " ")
            pad = max(0, (pane_width - _display_width(label)) // 2)
            out = Text(NL)
            out.append(" " * pad + label + NL, style=pal["muted"])
            return out

        is_self = bool(row.get("is_self"))
        short_time = (row["time_iso"] or "")[5:16].replace("T", " ")
        who = "我" if is_self else (row["sender_name"] or row["sender"] or "对方")
        type_tag = "" if row["type"] == 1 else ("  [" + row["type_name"] + "]")
        header = (short_time + type_tag + "  " + who) if is_self else (who + "  " + short_time + type_tag)

        out = Text(NL)
        if is_self:
            hpad = max(0, pane_width - _display_width(header) - 1)
            out.append(" " * hpad + header + NL, style="bold " + pal["accent"])
        else:
            out.append(" " + header + NL, style="bold " + pal["muted"])

        if row["type"] == 3:
            return self._render_image_row(out, row, pane_width, is_self, pal)

        lines = _wrap_lines(row["content"] or "", max_bubble)
        out.append_text(_bubble_lines(lines, "right" if is_self else "left", pane_width, is_self, pal))
        out.append(NL)
        return out

    def _render_image_row(self, out: Text, row: dict, pane_width: int, is_self: bool, pal: dict) -> Text:
        md5 = row.get("image_md5", "")
        chat = row.get("chat", "")
        use_kitty = self._can_write_kitty()
        cache_key = (chat, row.get("local_id"), md5, pane_width, is_self, self.preset, use_kitty)
        if cache_key in self._img_cache:
            return self._img_cache[cache_key]

        paths = image_candidates(self.media_root, chat, md5, row["create_time"], prefer_thumb=not use_kitty)
        plain = None
        reason = "未找到本地图片文件"
        for path in paths:
            try:
                plain = decode_dat(path, image_aes=self.image_aes, image_xor=self.image_xor)
                if guess_extension_bytes(plain) != ".bin":
                    break
                plain = None
                reason = "私有格式暂不支持内联"
            except Exception as exc:
                reason = str(exc)[:28]

        if plain is not None and use_kitty:
            kkey = (chat, md5)
            try:
                if kkey not in self._kitty_sent:
                    img_id = self._kitty_next_id
                    self._kitty_next_id += 1
                    seq, cols, rows, ow, oh = prepare_kitty_image(
                        plain, img_id, max_cols=IMAGE_MAX_COLS, max_rows=IMAGE_MAX_ROWS
                    )
                    self._write_terminal(seq)
                    self._kitty_sent[kkey] = (img_id, cols, rows, ow, oh)
                img_id, cols, rows, ow, oh = self._kitty_sent[kkey]
                img_pad = max(0, pane_width - cols - 1) if is_self else 1
                out.append_text(build_kitty_placeholder(img_id, cols, rows, left_pad=img_pad))
                cap = "%dx%d · Enter / o 全屏放大" % (ow, oh)
                cpad = max(0, pane_width - _display_width(cap) - 1) if is_self else 1
                out.append(NL + " " * cpad + cap + NL, style=pal["muted"])
                self._cache_put(cache_key, out)
                return out
            except Exception:
                pass

        if plain is not None:
            try:
                hb = render_halfblock_bytes(plain, width=IMAGE_MAX_COLS, height=IMAGE_MAX_ROWS)
                first_w = len(str(hb).split(NL, 1)[0])
                img_pad = max(0, pane_width - first_w - 1) if is_self else 1
                out.append_text(_indent_rich_text(hb, img_pad))
                cap = "Enter / o 全屏放大预览"
                cpad = max(0, pane_width - _display_width(cap) - 1) if is_self else 1
                out.append(NL + " " * cpad + cap + NL, style=pal["muted"])
                self._cache_put(cache_key, out)
                return out
            except Exception as exc:
                reason = str(exc)[:28]

        hint = "运行 sudo wecheat image-key" if ("密钥" in reason or "PKCS7" in reason) else reason
        box = image_box("IMAGE #" + str(row["local_id"]), hint)
        img_pad = max(0, pane_width - 34 - 1) if is_self else 1
        for line in box.split(NL):
            out.append(" " * img_pad + line + NL, style=pal["muted"])
        self._cache_put(cache_key, out)
        return out

    def _cache_put(self, key, val):
        if len(self._img_cache) > 256:
            self._img_cache.clear()
        self._img_cache[key] = val

    def open_chat(self, username: str):
        self.current = username
        rows = self.store.messages(username, limit=MSG_PAGE, ascending=False)
        rows.reverse()
        self.msg_rows = rows
        self.oldest_seq = rows[0]["sort_seq"] if rows else None
        self.rebuild_messages()
        self.update_title()

    def rebuild_messages(self, highlight=None):
        view = self.query_one("#messages", MessageList)
        pane_w = self._pane_width()
        self._last_pane_width = pane_w
        view.clear_options()
        for row in self.msg_rows:
            prompt = self._render_row(row, pane_w)
            view.add_option(Option(prompt, id="m:" + str(row["local_id"])))
        if not self.msg_rows:
            return
        target = len(self.msg_rows) - 1 if highlight is None else highlight
        target = max(0, min(int(target), len(self.msg_rows) - 1))
        view.highlighted = target

    def action_open_media(self):
        """在 TUI 内全屏放大预览当前选中（或最近一条）图片。"""
        if not self.msg_rows:
            return
        img_rows = [r for r in self.msg_rows if r["type"] == 3]
        if not img_rows:
            self.notify("当前会话已载入消息中没有图片", severity="information")
            return
        view = self.query_one("#messages", MessageList)
        idx = view.highlighted if view.highlighted is not None else len(self.msg_rows) - 1
        cur = self.msg_rows[idx] if 0 <= idx < len(self.msg_rows) else None
        target_index = len(img_rows) - 1
        if cur and cur["type"] == 3:
            for i, r in enumerate(img_rows):
                if r["local_id"] == cur["local_id"]:
                    target_index = i
                    break
        self.push_screen(ImageViewerScreen(img_rows, index=target_index))

    def has_older(self) -> bool:
        return self.current is not None and self.oldest_seq is not None

    def load_older(self):
        if not self.has_older():
            return
        older = self.store.messages_before(self.current, self.oldest_seq, limit=MSG_PAGE)
        if not older:
            self.oldest_seq = None
            self.update_title()
            return
        first_id = self.msg_rows[0]["local_id"] if self.msg_rows else None
        self.msg_rows = older + self.msg_rows
        self.oldest_seq = older[0]["sort_seq"]
        index = 0
        for i, row in enumerate(self.msg_rows):
            if row["local_id"] == first_id:
                index = i
                break
        self.rebuild_messages(highlight=index)
        self.update_title()

    def update_title(self):
        view = self.query_one("#title", Static)
        if not self.current:
            view.update("在左侧选择会话")
            return
        name = self.store.display_name(self.current)
        cat = self.store.chat_category(self.current)
        cat_label = TAB_LABELS.get(cat, "其他")
        more = " · ↑更早" if self.has_older() else ""
        view.update(name + " · " + cat_label + " · " + str(len(self.msg_rows)) + " 条" + more)

    def update_status(self):
        if self.goto_buffer:
            msg = "跳转本页第 " + self.goto_buffer + " 号（Enter 确认）"
        elif self.filter_query:
            msg = "过滤：" + self.filter_query + "（/ 修改）"
        else:
            mode = "Kitty 高清图" if self._can_write_kitty() else "半块预览"
            msg = "只读 · " + mode
        self.query_one("#status-left", Static).update(msg)

    # ---------- 交互 ----------
    def search_visible(self) -> bool:
        return self.query_one("#search", Input).has_class("show")

    def action_open_search(self):
        box = self.query_one("#search", Input)
        box.add_class("show")
        box.focus()

    def close_search(self):
        box = self.query_one("#search", Input)
        box.remove_class("show")
        self.query_one("#chats", ChatList).focus()

    def on_input_submitted(self, event):
        self.filter_query = event.value.strip()
        self.reload_sessions()
        self.close_search()

    def action_refresh(self):
        self.image_aes, self.image_xor = load_image_keys()
        if self.image_xor is None:
            self.image_xor = detect_xor_key(self.store.root)
        self._img_cache.clear()
        self._kitty_sent.clear()
        self.reload_sessions()
        if self.current:
            self.open_chat(self.current)

    def action_cycle_theme(self):
        self.preset = themes.next_preset(self.preset)
        self.theme = self.preset
        self._img_cache.clear()
        self.render_chat_page()
        self.update_theme_tag()
        if self.current and self.msg_rows:
            view = self.query_one("#messages", MessageList)
            self.rebuild_messages(highlight=view.highlighted)

    def on_option_list_option_selected(self, event):
        option = event.option
        if option is None or not option.id:
            return
        if option.id.startswith("chat:"):
            self.open_chat(option.id[5:])

    def on_key(self, event):
        key = event.key
        if self.search_visible():
            if key == "escape":
                self.close_search()
                event.stop()
            return
        if len(key) == 1 and key.isdigit():
            self.goto_buffer += key
            self.update_status()
            event.stop()
            return
        if key == "escape" and self.goto_buffer:
            self.goto_buffer = ""
            self.update_status()
            event.stop()


def run(theme_name="auto"):
    try:
        WecheatApp(theme_name).run()
    except ConfigError as exc:
        print("配置错误：" + str(exc))
