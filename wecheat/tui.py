"""终端界面（textual）。全程只读。

布局与交互：
- 默认浅色主题（GitHub Light），按 ctrl+t 循环切换 6 套 hurt 配色
- 顶部单行栏（左 44 列分组标签 + 右 1fr 会话标题与主题）与底部单行状态栏严格左右对齐
- 左侧默认只展示「私聊」分组（每页 20 条）；[ / ] 或 c 切分组，p / n 或 PageUp / PageDown 翻页，1~20+Enter 跳转
- 右侧消息按 IM 左右气泡排布（右=我、左=对方、中=系统），最新在底部，向上滚动加载更早一页
- 图片：支持 Kitty 协议（Rex/Ghostty/Kitty/WezTerm）高清内联显示；按 Enter / o 用系统快速预览打开高清原图
- 隐藏滚动条，保持鼠标滚轮/触控板/键盘正常滚动
"""
from __future__ import annotations

import atexit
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
from textual.widgets import Input, OptionList, Static
from textual.widgets.option_list import Option

from . import theme as themes
from .config import ConfigError, find_db_root, load_passphrase
from .media import (
    attach_root,
    build_kitty_placeholder,
    decode_dat,
    detect_xor_key,
    fit_image_cells,
    guess_extension_bytes,
    image_candidates,
    load_image_keys,
    prepare_kitty_image,
    render_halfblock_bytes,
    supports_kitty_graphics,
)
from .store import Store

NL = chr(10)
MSG_PAGE = 100
CHAT_PAGE_SIZE = 20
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
    lines = [chr(0x250C) + chr(0x2500) * inner + chr(0x2510)]
    rows = [title, detail, "按 Enter / o 查看高清原图"]
    for row in rows:
        lines.append(chr(0x2502) + _fit(row, inner) + chr(0x2502))
    while len(lines) < height - 1:
        lines.append(chr(0x2502) + " " * inner + chr(0x2502))
    lines.append(chr(0x2514) + chr(0x2500) * inner + chr(0x2518))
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


def chat_prompt(number: int, item: dict) -> str:
    unread = " [" + str(item["unread_count"]) + "]" if item["unread_count"] else ""
    when = (item["last_time_iso"] or "")[11:16]
    return "%2d  %s%s  %s" % (number, item["display_name"], unread, when)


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


class WecheatApp(App):
    TITLE = "wecheat"

    CSS = """
    Screen { background: $background; scrollbar-size: 0 0; }
    #topbar { height: 2; background: $surface; border-bottom: solid $panel; }
    #tabs { width: 44; height: 1; border-right: solid $panel; padding: 0 1; }
    #title { width: 1fr; height: 1; padding: 0 2; }
    #theme-tag { width: auto; height: 1; padding: 0 2; color: $text-muted; }
    #search { display: none; height: 3; margin: 0 1; }
    #search.show { display: block; }
    #body { height: 1fr; }
    #left { width: 44; min-width: 36; border-right: solid $panel; scrollbar-size: 0 0; }
    #chats { height: 1fr; padding: 1 1; scrollbar-size: 0 0; }
    #pager { height: 1; padding: 0 2; background: $surface; color: $text-muted; }
    #right { width: 1fr; scrollbar-size: 0 0; }
    #messages { height: 1fr; padding: 0 2; scrollbar-size: 0 0; }
    #bottombar { height: 2; background: $surface; border-top: solid $panel; }
    #status-left { width: 44; height: 1; border-right: solid $panel; padding: 0 2; color: $text-muted; }
    #status-right { width: 1fr; height: 1; padding: 0 2; color: $text-muted; text-align: right; }
    """

    BINDINGS = [
        ("q", "quit", "退出"),
        ("left_square_bracket", "prev_tab", "上一分组"),
        ("right_square_bracket", "next_tab", "下一分组"),
        ("c", "next_tab", "切分组"),
        ("p", "prev_chat_page", "上页"),
        ("n", "next_chat_page", "下页"),
        ("o", "open_media", "看原图"),
        ("slash", "open_search", "搜索"),
        ("r", "refresh", "刷新"),
        ("ctrl+t", "cycle_theme", "主题"),
    ]

    def __init__(self, theme_name="auto"):
        super().__init__()
        themes.register_all(self)
        self.store = Store(find_db_root(), load_passphrase())
        self.media_root = attach_root(self.store.root)
        self.image_aes, self.image_xor = load_image_keys()
        if self.image_xor is None:
            self.image_xor = detect_xor_key(self.store.root)
        self._img_cache = {}
        self._kitty_sent = {}  # key -> (image_id, cols, rows, orig_w, orig_h)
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
            yield Static("[ ]切分组  p/n翻页  Tab切焦点  /搜索  o看原图  ctrl+t主题  q退出", id="status-right")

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
        return max(48, (self.size.width or 120) - 50)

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
        rows = self._current_list()
        total_pages = self._total_pages()
        self.chat_page = max(0, min(self.chat_page, total_pages - 1))
        start = self.chat_page * CHAT_PAGE_SIZE
        slice_rows = rows[start:start + CHAT_PAGE_SIZE]
        self.page_chats = [item["username"] for item in slice_rows]

        view = self.query_one("#chats", ChatList)
        view.clear_options()
        for idx, item in enumerate(slice_rows, start=1):
            view.add_option(Option(chat_prompt(idx, item), id="chat:" + item["username"]))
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

        # 高清终端优先用原图，半块模式用缩略图更快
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
                cap = "%dx%d · 按 o / Enter 看原图" % (ow, oh)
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
                cap = "按 o / Enter 系统预览高清原图"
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
        """用系统快速预览打开当前选中（或最近一条）高清原图。"""
        if not self.msg_rows:
            return
        view = self.query_one("#messages", MessageList)
        idx = view.highlighted if view.highlighted is not None else len(self.msg_rows) - 1
        row = self.msg_rows[idx] if 0 <= idx < len(self.msg_rows) else None
        if not row or row["type"] != 3:
            # 若当前不是图片，找该会话最近一张图片
            imgs = [r for r in reversed(self.msg_rows) if r["type"] == 3]
            if not imgs:
                self.notify("当前会话没有可打开的图片", severity="information")
                return
            row = imgs[0]
        md5 = row.get("image_md5", "")
        paths = image_candidates(self.media_root, row.get("chat", ""), md5, row["create_time"], prefer_thumb=False)
        for path in paths:
            try:
                plain = decode_dat(path, image_aes=self.image_aes, image_xor=self.image_xor)
                ext = guess_extension_bytes(plain)
                if ext == ".bin":
                    continue
                dest = _get_preview_dir() / (str(row["local_id"]) + "_" + md5[:12] + ext)
                dest.write_bytes(plain)
                os.chmod(str(dest), 0o600)
                if sys.platform == "darwin":
                    subprocess.Popen(["open", str(dest)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:
                    subprocess.Popen(["xdg-open", str(dest)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.notify("已打开原图：" + dest.name)
                return
            except Exception:
                continue
        self.notify("无法解码这张图片（请确认已运行 sudo wecheat image-key）", severity="warning")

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
        self.render_tabs()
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
