"""终端界面（textual）。全程只读。

布局与交互：
- 左侧会话列表按类型分组（私聊 / 群聊 / 公众号 / 企业微信 / 系统），虚拟滚动，隐藏滚动条
- 右侧消息按 IM 习惯左右排布：右侧为自己、左侧为对方、居中为系统消息，最新在底部
- 数字键 + Enter 序号跳转；PageUp / PageDown 翻页；向上滚动自动加载更早一页
- 搜索框默认隐藏，按 / 弹出，Esc 关闭
- 图片消息固定尺寸展示：支持明文与 V1/V2 .dat 终端真图渲染
"""
from __future__ import annotations

import unicodedata

from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widgets import Footer, Header, Input, OptionList, Static
from textual.widgets.option_list import Option

from . import theme as themes
from .config import ConfigError, find_db_root, load_passphrase
from .media import (
    attach_root,
    decode_dat,
    detect_xor_key,
    image_candidates,
    load_image_keys,
    render_halfblock_bytes,
)
from .store import Store

NL = chr(10)
PAGE = 100
IMAGE_BOX_WIDTH = 34
IMAGE_BOX_HEIGHT = 12

CATEGORY_ORDER = ["private", "group", "official", "openim", "system"]
CATEGORY_LABELS = {
    "private": "私聊",
    "group": "群聊",
    "official": "公众号",
    "openim": "企业微信",
    "system": "系统",
}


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


def image_box(title: str, detail: str, height: int = 7) -> str:
    inner = IMAGE_BOX_WIDTH - 2
    lines = [chr(0x250C) + chr(0x2500) * inner + chr(0x2510)]
    rows = [title, detail, "固定尺寸 " + str(IMAGE_BOX_WIDTH) + "x" + str(height)]
    for row in rows:
        lines.append(chr(0x2502) + _fit(row, inner) + chr(0x2502))
    while len(lines) < height - 1:
        lines.append(chr(0x2502) + " " * inner + chr(0x2502))
    lines.append(chr(0x2514) + chr(0x2500) * inner + chr(0x2518))
    return NL.join(lines)


def _bubble_lines(lines, align: str, pane_width: int, is_self: bool) -> Text:
    """用轻边框画出聊天气泡，右侧为我、左侧为对方。"""
    max_content = max((_display_width(l) for l in lines), default=1)
    inner = max(2, max_content)
    box_w = inner + 4  # "│ " + content + " │"
    left_pad = max(0, pane_width - box_w - 1) if align == "right" else 1
    pad = " " * left_pad
    border_style = "cyan" if is_self else "bright_black"
    top = chr(0x256D) + chr(0x2500) * (inner + 2) + chr(0x256E)
    bot = chr(0x2570) + chr(0x2500) * (inner + 2) + chr(0x256F)

    out = Text()
    out.append(pad + top + NL, style=border_style)
    for line in lines:
        out.append(pad + chr(0x2502) + " ", style=border_style)
        out.append(_fit(line, inner))
        out.append(" " + chr(0x2502) + NL, style=border_style)
    out.append(pad + bot, style=border_style)
    return out


def render_message_item(row, media_root, pane_width=76, image_aes=None, image_xor=None, cache=None) -> Text:
    pane_width = max(48, int(pane_width))
    max_bubble = max(24, min(60, int(pane_width * 0.64)))

    # 系统消息居中显示
    if row["type"] in (10000, 10002) or (not row.get("sender") and not row.get("sender_name")):
        short_time = (row["time_iso"] or "")[5:16].replace("T", " ")
        label = short_time + "  " + (row["content"] or "[系统消息]").replace(NL, " ")
        pad = max(0, (pane_width - _display_width(label)) // 2)
        out = Text(NL)
        out.append(" " * pad + label + NL, style="dim")
        return out

    is_self = bool(row.get("is_self"))
    short_time = (row["time_iso"] or "")[5:16].replace("T", " ")
    who = "我" if is_self else (row["sender_name"] or row["sender"] or "对方")
    type_tag = "" if row["type"] == 1 else ("  [" + row["type_name"] + "]")
    header = (short_time + type_tag + "  " + who) if is_self else (who + "  " + short_time + type_tag)

    out = Text(NL)
    if is_self:
        hpad = max(0, pane_width - _display_width(header) - 1)
        out.append(" " * hpad + header + NL, style="bold cyan")
    else:
        out.append(" " + header + NL, style="bold dim")

    if row["type"] == 3:
        cache_key = (row.get("chat", ""), row.get("local_id"), row.get("image_md5", ""), pane_width, is_self)
        if cache is not None and cache_key in cache:
            return cache[cache_key]

        md5 = row.get("image_md5", "")
        chat = row.get("chat", "")
        paths = image_candidates(media_root, chat, md5, row["create_time"], prefer_thumb=True)
        rendered = None
        reason = "未找到本地图片文件"
        for path in paths:
            try:
                plain = decode_dat(path, image_aes=image_aes, image_xor=image_xor)
                rendered = render_halfblock_bytes(plain, width=IMAGE_BOX_WIDTH, height=IMAGE_BOX_HEIGHT)
                break
            except Exception as exc:
                reason = str(exc)[:28]

        img_pad = max(0, pane_width - IMAGE_BOX_WIDTH - 1) if is_self else 1
        if rendered is not None:
            out.append_text(_indent_rich_text(rendered, img_pad))
            out.append(NL)
        else:
            hint = "运行 sudo wecheat image-key" if ("密钥" in reason or "PKCS7" in reason) else reason
            box = image_box("IMAGE #" + str(row["local_id"]), hint)
            for line in box.split(NL):
                out.append(" " * img_pad + line + NL, style="dim")

        if cache is not None:
            if len(cache) > 256:
                cache.clear()
            cache[cache_key] = out
        return out

    lines = _wrap_lines(row["content"] or "", max_bubble)
    out.append_text(_bubble_lines(lines, "right" if is_self else "left", pane_width, is_self))
    out.append(NL)
    return out


def message_prompt(row):
    who = row["sender_name"] or row["sender"] or ""
    head = row["time_iso"] + "  " + who + "  [" + row["type_name"] + "]"
    if row["type"] == 3:
        body = image_box("IMAGE #" + str(row["local_id"]), "本地图片未解密")
    else:
        body = row["content"] or ""
    return head + NL + body + NL


def chat_prompt(number, item):
    unread = "  [" + str(item["unread_count"]) + "]" if item["unread_count"] else ""
    when = (item["last_time_iso"] or "")[11:16]
    return str(number) + "  " + item["display_name"] + unread + "  " + when


class ChatList(OptionList):
    def action_select(self):
        app = self.app
        if getattr(app, "goto_buffer", ""):
            app.jump_to_number(int(app.goto_buffer))
            app.goto_buffer = ""
            app.update_status()
            return
        super().action_select()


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


class WecheatApp(App):
    TITLE = "wecheat"
    SUB_TITLE = "只读微信聊天记录"

    CSS = """
    Screen { background: $background; scrollbar-size: 0 0; }
    #search { display: none; height: 3; margin: 0 1; }
    #search.show { display: block; }
    #body { height: 1fr; }
    #left { width: 42; min-width: 32; border-right: solid $panel; padding: 1 1; scrollbar-size: 0 0; }
    #right { width: 1fr; scrollbar-size: 0 0; }
    #chats { scrollbar-size: 0 0; }
    #title { height: 3; padding: 1 2; background: $surface; }
    #messages { height: 1fr; padding: 1 2; scrollbar-size: 0 0; }
    #status { height: 1; padding: 0 2; background: $surface; }
    """

    BINDINGS = [
        ("q", "quit", "退出"),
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
        self._last_pane_width = 0
        self.preset = themes.resolve(theme_name)
        self.current = None
        self.filter_query = ""
        self.goto_buffer = ""
        self.chat_index = []
        self.chat_option_index = {}
        self.msg_rows = []
        self.oldest_seq = None

    def compose(self) -> ComposeResult:
        yield Header()
        yield Input(placeholder="搜索会话名 / 备注 / username，回车生效，Esc 关闭", id="search")
        with Horizontal(id="body"):
            with Vertical(id="left"):
                yield ChatList(id="chats", markup=False)
            with Vertical(id="right"):
                yield Static("在左侧选择会话", id="title")
                yield MessageList(id="messages", markup=False)
        yield Static("", id="status")
        yield Footer()

    def on_mount(self):
        self.theme = self.preset
        self.rebuild_chats()
        self.update_title()
        self.update_status()
        self.query_one("#chats", ChatList).focus()

    def _pane_width(self) -> int:
        try:
            w = self.query_one("#messages", MessageList).content_size.width
            if w and w > 30:
                return max(48, w - 2)
        except Exception:
            pass
        return max(48, (self.size.width or 120) - 48)

    def on_resize(self):
        if self.current and self.msg_rows:
            w = self._pane_width()
            if abs(w - self._last_pane_width) >= 4:
                view = self.query_one("#messages", MessageList)
                self.rebuild_messages(highlight=view.highlighted)

    def rebuild_chats(self):
        view = self.query_one("#chats", ChatList)
        view.clear_options()
        self.chat_index = []
        self.chat_option_index = {}
        items = self.store.sessions(limit=0, query=self.filter_query or None)
        grouped = {}
        for item in items:
            grouped.setdefault(self.store.chat_category(item["username"]), []).append(item)
        number = 0
        option_index = 0
        for category in CATEGORY_ORDER:
            rows = grouped.get(category)
            if not rows:
                continue
            view.add_option(Option("-- " + CATEGORY_LABELS[category] + " · " + str(len(rows)) + " --",
                                   id="hdr:" + category, disabled=True))
            option_index += 1
            for item in rows:
                number += 1
                self.chat_index.append(item["username"])
                self.chat_option_index[item["username"]] = option_index
                view.add_option(Option(chat_prompt(number, item), id="chat:" + item["username"]))
                option_index += 1
        self.update_status()

    def jump_to_number(self, number):
        if number < 1 or number > len(self.chat_index):
            self.notify("没有第 " + str(number) + " 个会话", severity="warning")
            return
        username = self.chat_index[number - 1]
        view = self.query_one("#chats", ChatList)
        if username in self.chat_option_index:
            view.highlighted = self.chat_option_index[username]
        self.open_chat(username)

    def open_chat(self, username):
        self.current = username
        rows = self.store.messages(username, limit=PAGE, ascending=False)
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
            prompt = render_message_item(
                row,
                self.media_root,
                pane_width=pane_w,
                image_aes=self.image_aes,
                image_xor=self.image_xor,
                cache=self._img_cache,
            )
            view.add_option(Option(prompt, id="m:" + str(row["local_id"])))
        if not self.msg_rows:
            return
        target = len(self.msg_rows) - 1 if highlight is None else highlight
        target = max(0, min(int(target), len(self.msg_rows) - 1))
        view.highlighted = target

    def has_older(self):
        return self.current is not None and self.oldest_seq is not None

    def load_older(self):
        if not self.has_older():
            return
        older = self.store.messages_before(self.current, self.oldest_seq, limit=PAGE)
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
            view.update("在左侧选择会话（方向键移动，Enter 打开）")
            return
        name = self.store.display_name(self.current)
        category = CATEGORY_LABELS.get(self.store.chat_category(self.current), "")
        more = "  ·  向上可加载更早" if self.has_older() else ""
        view.update(name + "  ·  " + category + "  ·  已载入 " + str(len(self.msg_rows)) + " 条" + more)

    def update_status(self):
        parts = []
        if self.goto_buffer:
            parts.append("跳转到第 " + self.goto_buffer + " 个会话（Enter 确认 / Esc 取消）")
        else:
            parts.append("共 " + str(len(self.chat_index)) + " 个会话")
            parts.append("数字+Enter 跳转 · / 搜索 · PageUp/PageDown 翻页 · ctrl+t 主题")
        if self.filter_query:
            parts.append("过滤：" + self.filter_query)
        self.query_one("#status", Static).update("   ".join(parts))

    def search_visible(self):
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
        self.rebuild_chats()
        self.close_search()

    def action_refresh(self):
        self.image_aes, self.image_xor = load_image_keys()
        if self.image_xor is None:
            self.image_xor = detect_xor_key(self.store.root)
        self._img_cache.clear()
        self.rebuild_chats()
        if self.current:
            self.open_chat(self.current)

    def action_cycle_theme(self):
        self.preset = themes.next_preset(self.preset)
        self.theme = self.preset
        self.notify("主题：" + themes.preset_label(self.preset), title="wecheat")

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
