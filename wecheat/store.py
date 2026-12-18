"""只读查询层：会话、联系人、消息、搜索、统计。全部走 mode=ro 连接。"""
from __future__ import annotations

import datetime as dt
import hashlib
import pathlib
import re

from .db import connect_readonly

MSG_TYPE_NAMES = {
    1: "文本", 3: "图片", 34: "语音", 42: "名片", 43: "视频", 47: "表情",
    48: "位置", 49: "应用消息", 50: "语音通话", 66: "企业微信", 10000: "系统", 10002: "系统",
}

MSG_COLUMNS = (
    "local_id, server_id, local_type, sort_seq, real_sender_id, create_time,"
    " status, message_content, compress_content, WCDB_CT_message_content, packed_info_data"
)

NUL = chr(0)


def msg_table_name(username: str) -> str:
    return "Msg_" + hashlib.md5(username.encode("utf-8")).hexdigest()


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _iso(ts):
    try:
        return dt.datetime.fromtimestamp(int(ts)).isoformat(timespec="seconds")
    except Exception:
        return ""


class ChatNotFound(RuntimeError):
    pass


class Store:
    def __init__(self, db_root, passphrase: bytes):
        self.root = pathlib.Path(db_root)
        self._pw = passphrase
        self._conns = {}
        self._msg_tables = None
        self._name2id = None
        self._contacts = None
        self._owner = None

    def _open(self, path):
        key = str(path)
        if key not in self._conns:
            self._conns[key] = connect_readonly(path, self._pw)
        return self._conns[key]

    @property
    def session_db(self):
        return self._open(self.root / "session" / "session.db")

    @property
    def contact_db(self):
        return self._open(self.root / "contact" / "contact.db")

    def message_dbs(self):
        return sorted((self.root / "message").glob("message_*.db"))

    def msg_tables(self):
        if self._msg_tables is None:
            tables = {}
            for path in self.message_dbs():
                con = self._open(path)
                for (name,) in con.execute(
                    "select name from sqlite_master where type='table' and name like 'Msg_%'"
                ):
                    tables[name] = path
            self._msg_tables = tables
        return self._msg_tables

    def name2id(self):
        if self._name2id is None:
            self._name2id = {
                row[0]: row[1]
                for row in self.session_db.execute("select rowid, user_name from Name2Id")
            }
        return self._name2id

    def contacts(self):
        if self._contacts is None:
            out = {}
            for row in self.contact_db.execute(
                "select id, username, local_type, alias, remark, nick_name, chat_room_type from contact"
            ):
                out[row["username"]] = dict(row)
            self._contacts = out
        return self._contacts

    def table_owner(self):
        if self._owner is None:
            names = set(self.name2id().values())
            names.update(r[0] for r in self.session_db.execute("select username from SessionTable"))
            self._owner = {msg_table_name(n): n for n in names}
        return self._owner

    def display_name(self, username: str) -> str:
        info = self.contacts().get(username)
        if not info:
            return username
        return info.get("remark") or info.get("nick_name") or info.get("alias") or username

    def sessions(self, limit=50, query=None):
        rows = self.session_db.execute(
            "select username, type, unread_count, summary, draft, last_timestamp, sort_timestamp,"
            " last_msg_type, last_msg_sender, last_sender_display_name"
            " from SessionTable order by sort_timestamp desc"
        ).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["display_name"] = self.display_name(item["username"])
            item["is_group"] = item["username"].endswith("@chatroom")
            item["last_time_iso"] = _iso(item.get("sort_timestamp"))
            if query:
                hay = (item["display_name"] + " " + item["username"]).lower()
                if query.lower() not in hay:
                    continue
            out.append(item)
            if limit and len(out) >= limit:
                break
        return out

    def resolve_chat(self, query: str) -> str:
        known = set(self.name2id().values())
        if query in self.contacts() or query in known:
            return query
        hits = []
        needle = query.lower()
        for username, info in self.contacts().items():
            fields = [info.get("remark") or "", info.get("nick_name") or "", info.get("alias") or "", username]
            if any(needle in f.lower() for f in fields):
                hits.append(username)
        if not hits:
            raise ChatNotFound("找不到会话：" + query)
        if len(hits) > 1:
            names = ", ".join(self.display_name(h) + "(" + h + ")" for h in hits[:8])
            raise ChatNotFound("匹配到多个会话，请用更精确的名字或 username：" + names)
        return hits[0]

    def _decode(self, content, ct):
        if isinstance(content, bytes):
            if ct == 4:
                try:
                    import zstandard
                    content = zstandard.ZstdDecompressor().decompress(content)
                except Exception:
                    pass
            try:
                content = content.decode("utf-8", "replace")
            except Exception:
                content = repr(content)
        if isinstance(content, str):
            content = content.replace(NUL, "").strip()
        return content or ""

    def _row(self, row, chat_username=None):
        sender_id = row["real_sender_id"]
        sender_username = self.name2id().get(sender_id, "")
        item = {
            "local_id": row["local_id"],
            "sort_seq": row["sort_seq"],
            "server_id": row["server_id"],
            "type": row["local_type"],
            "type_name": MSG_TYPE_NAMES.get(row["local_type"], "类型" + str(row["local_type"])),
            "create_time": row["create_time"],
            "time_iso": _iso(row["create_time"]),
            "sender_id": sender_id,
            "sender": sender_username,
            "sender_name": self.display_name(sender_username) if sender_username else "",
            "content": self._decode(row["message_content"], row["WCDB_CT_message_content"]),
        }
        if row["local_type"] == 3:
            data = row["packed_info_data"] or b""
            if isinstance(data, str):
                data = data.encode("utf-8", "replace")
            hit = re.search(rb"[0-9a-f]{32}", data)
            item["image_md5"] = hit.group(0).decode() if hit else ""

        if chat_username:
            item["chat"] = chat_username
            item["chat_name"] = self.display_name(chat_username)
        return item

    def messages(self, username, limit=50, since=None, until=None, ascending=False):
        table = msg_table_name(username)
        path = self.msg_tables().get(table)
        if not path:
            return []
        sql = "select " + MSG_COLUMNS + " from " + _quote(table)
        clauses, params = [], []
        if since is not None:
            clauses.append("create_time >= ?")
            params.append(int(since))
        if until is not None:
            clauses.append("create_time <= ?")
            params.append(int(until))
        if clauses:
            sql += " where " + " and ".join(clauses)
        sql += " order by sort_seq " + ("asc" if ascending else "desc") + " limit ?"
        params.append(int(limit))
        rows = self._open(path).execute(sql, params).fetchall()
        return [self._row(r, username) for r in rows]

    def chat_category(self, username: str) -> str:
        """会话分类：private / group / official / openim / system。"""
        if username.endswith("@chatroom"):
            return "group"
        if username.startswith("@placeholder_"):
            return "system"
        if username.endswith("@openim"):
            return "openim"
        info = self.contacts().get(username) or {}
        verify = info.get("verify_flag") or 0
        if username.startswith("gh_") or verify:
            return "official"
        return "private"

    def messages_before(self, username, before_sort_seq, limit=100):
        """取 sort_seq 更早的一页消息，按时间正序返回（用于向上加载）。"""
        table = msg_table_name(username)
        path = self.msg_tables().get(table)
        if not path:
            return []
        sql = (
            "select " + MSG_COLUMNS + " from " + _quote(table)
            + " where sort_seq < ? order by sort_seq desc limit ?"
        )
        rows = self._open(path).execute(sql, [int(before_sort_seq), int(limit)]).fetchall()
        items = [self._row(r, username) for r in rows]
        items.reverse()
        return items

    def search(self, keyword, chat=None, limit=50, since=None, until=None):
        backslash = chr(92)
        escaped = keyword.replace(backslash, backslash * 2).replace("%", backslash + "%").replace("_", backslash + "_")
        pattern = "%" + escaped + "%"
        tables = self.msg_tables()
        if chat:
            table = msg_table_name(chat)
            targets = [(table, tables[table])] if table in tables else []
        else:
            targets = list(tables.items())
        owners = self.table_owner()
        results = []
        for table, path in targets:
            sql = (
                "select " + MSG_COLUMNS + " from " + _quote(table)
                + " where message_content like ? escape " + chr(39) + backslash + chr(39)
            )
            params = [pattern]
            if since is not None:
                sql += " and create_time >= ?"
                params.append(int(since))
            if until is not None:
                sql += " and create_time <= ?"
                params.append(int(until))
            sql += " order by create_time desc limit ?"
            params.append(int(limit))
            try:
                rows = self._open(path).execute(sql, params).fetchall()
            except Exception:
                continue
            owner = owners.get(table)
            for row in rows:
                results.append(self._row(row, owner))
        results.sort(key=lambda x: x["create_time"], reverse=True)
        return results[:limit]

    def groups(self, limit=200):
        rooms = {r["id"]: dict(r) for r in self.contact_db.execute("select id, username, owner from chat_room")}
        counts = {
            r[0]: r[1]
            for r in self.contact_db.execute("select room_id, count(*) from chatroom_member group by room_id")
        }
        out = []
        for room_id, room in rooms.items():
            out.append({
                "id": room_id,
                "username": room["username"],
                "display_name": self.display_name(room["username"]),
                "owner": room["owner"],
                "member_count": counts.get(room_id, 0),
            })
        out.sort(key=lambda x: x["display_name"])
        return out[:limit]

    def labels(self):
        return [
            {"id": r[0], "name": r[1]}
            for r in self.contact_db.execute("select label_id_, label_name_ from contact_label order by sort_order_")
        ]

    def stats(self, with_messages=False):
        data = {
            "db_root": str(self.root),
            "sessions": self.session_db.execute("select count(*) from SessionTable").fetchone()[0],
            "contacts": len(self.contacts()),
            "groups": self.contact_db.execute("select count(*) from chat_room").fetchone()[0],
            "labels": self.contact_db.execute("select count(*) from contact_label").fetchone()[0],
            "message_dbs": len(self.message_dbs()),
            "message_tables": len(self.msg_tables()),
        }
        if with_messages:
            total = 0
            for table, path in self.msg_tables().items():
                try:
                    total += self._open(path).execute("select count(*) from " + _quote(table)).fetchone()[0]
                except Exception:
                    continue
            data["messages"] = total
        return data
