"""命令行入口。所有子命令都是只读查询。"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys

from . import __version__
from .config import ConfigError, find_db_root, load_passphrase
from .store import ChatNotFound, Store


def _parse_time(value):
    if value is None:
        return None
    text = value.strip()
    if text.isdigit():
        return int(text)
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return int(dt.datetime.strptime(text, fmt).timestamp())
        except ValueError:
            continue
    raise SystemExit("无法解析时间：" + value)


def _cut(text, width=80):
    text = (text or "").replace(chr(10), " ")
    return text if len(text) <= width else text[:width] + "…"


def _out(args, data, render):
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        render(data)


def cmd_doctor(args):
    store = Store(find_db_root(), load_passphrase())
    data = store.stats(with_messages=args.messages)
    data["read_only"] = True

    def render(d):
        print("只读校验：")
        for key in ("db_root", "sessions", "contacts", "groups", "labels", "message_dbs", "message_tables", "messages"):
            if key in d:
                print("  " + key + ": " + str(d[key]))
        print("  read_only: True（mode=ro + PRAGMA query_only）")

    _out(args, data, render)


def cmd_chats(args):
    store = Store(find_db_root(), load_passphrase())
    data = store.sessions(limit=args.limit, query=args.query)

    def render(rows):
        for item in rows:
            unread = (" [" + str(item["unread_count"]) + "]") if item["unread_count"] else ""
            print(item["last_time_iso"] + "  " + _cut(item["display_name"], 28) + unread + "  " + _cut(item["summary"], 60))

    _out(args, data, render)


def cmd_messages(args):
    store = Store(find_db_root(), load_passphrase())
    username = store.resolve_chat(args.chat)
    data = store.messages(username, limit=args.limit, since=_parse_time(args.since), until=_parse_time(args.until), ascending=args.asc)

    def render(rows):
        for item in rows:
            print(item["time_iso"] + "  " + _cut(item["sender_name"], 18) + "  [" + item["type_name"] + "] " + _cut(item["content"]))

    _out(args, data, render)


def cmd_search(args):
    store = Store(find_db_root(), load_passphrase())
    chat = store.resolve_chat(args.chat) if args.chat else None
    data = store.search(args.keyword, chat=chat, limit=args.limit, since=_parse_time(args.since), until=_parse_time(args.until))

    def render(rows):
        for item in rows:
            print(item["time_iso"] + "  " + _cut(item.get("chat_name", ""), 20) + "  " + _cut(item["sender_name"], 14) + "  " + _cut(item["content"]))

    _out(args, data, render)


def cmd_contacts(args):
    store = Store(find_db_root(), load_passphrase())
    rows = store.contacts()
    data = []
    for username, info in rows.items():
        name = info.get("remark") or info.get("nick_name") or info.get("alias") or username
        if args.query and args.query.lower() not in (name + " " + username).lower():
            continue
        data.append({"username": username, "display_name": name, "local_type": info.get("local_type")})
        if args.limit and len(data) >= args.limit:
            break

    def render(items):
        for item in items:
            print(_cut(item["display_name"], 30) + "  " + item["username"])

    _out(args, data, render)


def cmd_groups(args):
    store = Store(find_db_root(), load_passphrase())
    data = store.groups(limit=args.limit)

    def render(items):
        for item in items:
            print(_cut(item["display_name"], 34) + "  成员 " + str(item["member_count"]) + "  " + item["username"])

    _out(args, data, render)


def cmd_labels(args):
    store = Store(find_db_root(), load_passphrase())
    data = store.labels()

    def render(items):
        for item in items:
            print(str(item["id"]) + "  " + item["name"])

    _out(args, data, render)


def cmd_tui(args):
    from .tui import run
    run()


def cmd_list(args):
    what = args.what or "chats"
    if what == "chats":
        return cmd_chats(args)
    if what == "contacts":
        return cmd_contacts(args)
    if what == "groups":
        return cmd_groups(args)
    if what == "labels":
        return cmd_labels(args)
    raise SystemExit("未知列表类型：" + str(what))


def build_parser():
    parser = argparse.ArgumentParser(prog="wecheat", description="只读微信聊天记录查询（CLI / TUI / MCP）")
    parser.add_argument("--json", action="store_true", help="输出 JSON，便于 Agent 调用")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("doctor", help="校验密钥与数据库只读可用性")
    p.add_argument("--messages", action="store_true", help="同时统计消息总数（较慢）")
    p.set_defaults(func=cmd_doctor)

    p = sub.add_parser("chats", help="列出会话")
    p.add_argument("-q", "--query")
    p.add_argument("-n", "--limit", type=int, default=30)
    p.set_defaults(func=cmd_chats)

    p = sub.add_parser("messages", help="查看某个会话的消息")
    p.add_argument("chat", help="会话名、备注或 username")
    p.add_argument("-n", "--limit", type=int, default=30)
    p.add_argument("--since")
    p.add_argument("--until")
    p.add_argument("--asc", action="store_true", help="按时间正序")
    p.set_defaults(func=cmd_messages)

    p = sub.add_parser("search", help="搜索聊天内容")
    p.add_argument("keyword")
    p.add_argument("-c", "--chat")
    p.add_argument("-n", "--limit", type=int, default=30)
    p.add_argument("--since")
    p.add_argument("--until")
    p.set_defaults(func=cmd_search)

    p = sub.add_parser("contacts", help="列出联系人")
    p.add_argument("-q", "--query")
    p.add_argument("-n", "--limit", type=int, default=50)
    p.set_defaults(func=cmd_contacts)

    p = sub.add_parser("groups", help="列出群聊")
    p.add_argument("-n", "--limit", type=int, default=50)
    p.set_defaults(func=cmd_groups)

    p = sub.add_parser("labels", help="列出微信标签")
    p.set_defaults(func=cmd_labels)

    p = sub.add_parser("tui", help="启动终端界面")
    p.set_defaults(func=cmd_tui)

    p = sub.add_parser("list", help="列出会话/联系人/群/标签（默认 chats）")
    p.add_argument("what", nargs="?", default="chats", choices=["chats", "contacts", "groups", "labels"])
    p.add_argument("-q", "--query")
    p.add_argument("-n", "--limit", type=int, default=30)
    p.set_defaults(func=cmd_list)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        args.func(args)
    except ConfigError as exc:
        print("配置错误：" + str(exc), file=sys.stderr)
        return 2
    except ChatNotFound as exc:
        print(str(exc), file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
