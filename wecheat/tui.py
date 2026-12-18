"""终端界面（textual）。全程只读。支持深浅主题自适配与手动切换。"""
from __future__ import annotations

from textual.app import App, ComposeResult
from textual.containers import Horizontal
from textual.widgets import Footer, Header, Input, ListItem, ListView, Static

from . import theme as themes
from .config import ConfigError, find_db_root, load_passphrase
from .store import Store

NL = chr(10)


class ChatItem(ListItem):
    def __init__(self, username: str, label: str):
        super().__init__(Static(label, markup=False))
        self.username = username


class WecheatApp(App):
    TITLE = "wecheat"
    SUB_TITLE = "只读微信聊天记录"

    CSS = """
    Screen { background: $background; }
    #filter { height: 3; }
    #body { height: 1fr; }
    #left { width: 38%; height: 100%; border-right: solid $panel; }
    #right { width: 62%; height: 100%; padding: 1 2; }
    """

    BINDINGS = [
        ("q", "quit", "退出"),
        ("r", "refresh", "刷新"),
        ("slash", "focus_filter", "过滤"),
        ("ctrl+t", "cycle_theme", "主题"),
    ]

    def __init__(self, theme_name="auto"):
        super().__init__()
        themes.register_all(self)
        self.store = Store(find_db_root(), load_passphrase())
        self.current = None
        self.preset = themes.resolve(theme_name)

    def compose(self) -> ComposeResult:
        yield Header()
        yield Input(placeholder="输入关键字过滤会话，回车生效", id="filter")
        with Horizontal(id="body"):
            yield ListView(id="left")
            yield Static("在左侧选择会话查看消息", id="right", markup=False)
        yield Footer()

    def on_mount(self):
        self.theme = self.preset
        self.load_chats("")
        self.notify("主题：" + themes.preset_label(self.preset), title="wecheat")

    def load_chats(self, query):
        view = self.query_one("#left", ListView)
        view.clear()
        for item in self.store.sessions(limit=300, query=query or None):
            label = item["display_name"]
            if item["unread_count"]:
                label += "  [" + str(item["unread_count"]) + "]"
            label += "  " + str(item["last_time_iso"])
            view.append(ChatItem(item["username"], label))

    def show_messages(self, username):
        rows = self.store.messages(username, limit=100, ascending=True)
        lines = []
        for row in rows:
            lines.append(row["time_iso"] + "  " + row["sender_name"] + "  [" + row["type_name"] + "]")
            lines.append("  " + row["content"])
            lines.append("")
        text = NL.join(lines) if lines else "（这个会话没有消息）"
        self.query_one("#right", Static).update(text)

    def on_list_view_selected(self, event):
        item = event.item
        if isinstance(item, ChatItem):
            self.current = item.username
            self.show_messages(item.username)

    def on_list_view_highlighted(self, event):
        item = event.item
        if isinstance(item, ChatItem):
            self.current = item.username
            self.show_messages(item.username)

    def on_input_submitted(self, event):
        self.load_chats(event.value.strip())

    def action_refresh(self):
        self.load_chats(self.query_one("#filter", Input).value.strip())
        if self.current:
            self.show_messages(self.current)

    def action_focus_filter(self):
        self.query_one("#filter", Input).focus()

    def action_cycle_theme(self):
        self.preset = themes.next_preset(self.preset)
        self.theme = self.preset
        self.notify("主题：" + themes.preset_label(self.preset), title="wecheat")


def run(theme_name="auto"):
    try:
        WecheatApp(theme_name).run()
    except ConfigError as exc:
        print("配置错误：" + str(exc))
