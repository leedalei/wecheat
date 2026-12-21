"""命令行入口。所有子命令都是只读查询。"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import shutil
import subprocess
import sys

from . import __version__
from .config import ConfigError, find_db_root, load_key_material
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


DEFAULT_REPO = "leedalei/wecheat"
REPO_ENV = "WECHEAT_REPO"
THEME_ENV = "WECHEAT_THEME"


def _parse_version(text):
    parts = []
    for chunk in str(text).strip().lstrip("vV").split("."):
        digits = ""
        for ch in chunk:
            if ch.isdigit():
                digits += ch
            else:
                break
        parts.append(int(digits or 0))
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def _fetch_latest(repo, timeout=4.0):
    """优先用 gh（私有仓库需要鉴权），失败再退回公开 API。"""
    gh = shutil.which("gh")
    if gh:
        try:
            proc = subprocess.run(
                [gh, "api", "repos/" + repo + "/releases/latest", "--jq", "[.tag_name, .html_url] | @tsv"],
                capture_output=True, text=True, timeout=timeout + 8,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                parts = proc.stdout.strip().split(chr(9))
                if len(parts) >= 2:
                    return parts[0], parts[1]
            stderr = proc.stderr or ""
            if "404" in stderr or "Not Found" in stderr:
                return "", ""
        except Exception:
            pass
    import urllib.error
    import urllib.request

    url = "https://api.github.com/repos/" + repo + "/releases/latest"
    request = urllib.request.Request(
        url, headers={"Accept": "application/vnd.github+json", "User-Agent": "wecheat"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return "", ""
        raise
    return data.get("tag_name") or "", data.get("html_url") or ""


def cmd_version(args):
    repo = os.environ.get(REPO_ENV, DEFAULT_REPO)
    data = {"version": __version__, "repo": repo}
    if args.check:
        try:
            tag, url = _fetch_latest(repo)
            data["latest"] = tag
            data["release_url"] = url
            data["update_available"] = bool(tag) and _parse_version(tag) > _parse_version(__version__)
        except Exception as exc:
            data["check_error"] = str(exc)[:200]

    def render(d):
        print("wecheat " + d["version"])
        if "latest" in d:
            if d["latest"]:
                print("最新版本：" + str(d["latest"]))
                print("有更新：" + ("是" if d.get("update_available") else "否"))
                if d.get("release_url"):
                    print("发布页：" + d["release_url"])
            else:
                print("暂无发布版本")
        if "check_error" in d:
            print("检查更新失败：" + d["check_error"])

    _out(args, data, render)
    return 0


def cmd_update(args):
    repo = os.environ.get(REPO_ENV, DEFAULT_REPO)
    try:
        tag, url = _fetch_latest(repo)
    except Exception as exc:
        print("检查更新失败：" + str(exc)[:200], file=sys.stderr)
        return 2
    if not tag:
        data = {"current": __version__, "latest": "", "update_available": False}

        def render_none(d):
            print("暂无发布版本（当前 " + d["current"] + "）")

        _out(args, data, render_none)
        return 0
    if _parse_version(tag) <= _parse_version(__version__):
        data = {"current": __version__, "latest": tag, "update_available": False}

        def render_same(d):
            print("已是最新版本：" + d["current"])

        _out(args, data, render_same)
        return 0
    command = [sys.executable, "-m", "pip", "install", "--upgrade", "git+https://github.com/" + repo + ".git"]
    data = {
        "current": __version__,
        "latest": tag,
        "update_available": True,
        "release_url": url,
        "command": " ".join(command),
    }

    def render(d):
        print("发现新版本 " + d["latest"] + "（当前 " + d["current"] + "）")
        print("发布页：" + d["release_url"])
        print("升级命令：" + d["command"])

    _out(args, data, render)
    if args.apply:
        print("开始升级…")
        subprocess.call(command)
    return 0


def cmd_install_skill(args):
    from .setup import install_skills

    installed = install_skills(target=args.target)
    data = {"installed": installed}

    def render(d):
        print("已安装 wecheat Agent Skill：")
        for item in d["installed"]:
            print("  · " + item["agent"] + " -> " + item["path"])

    _out(args, data, render)
    return 0


def cmd_init(args):
    from .setup import diagnose_environment, install_skills

    diag = diagnose_environment()
    if args.check or args.json:
        def render_check(d):
            mark = lambda ok: "[OK]" if ok else "[!!]"
            print("wecheat 环境体检：")
            sip = d["sip"]
            sip_txt = "已关闭 (disabled)" if sip.get("disabled") is True else ("未关闭 (enabled)" if sip.get("disabled") is False else str(sip.get("raw")))
            if sip.get("supported"):
                print("  " + mark(sip.get("disabled") is not False) + " macOS SIP: " + sip_txt)
            print("  " + mark(bool(d["db_root"])) + " 微信数据目录: " + (d["db_root"] or "未找到"))
            print("  " + mark(bool(d["wechat_pid"])) + " 微信运行状态: " + (("PID " + str(d["wechat_pid"])) if d["wechat_pid"] else "未运行"))
            if d["os"] == "Darwin" and not d.get("prebuilt_scanner"):
                print("  " + mark(bool(d["clang"])) + " clang 编译器: " + (d["clang"] or "未安装（xcode-select --install）"))
            print("  " + mark(d["db_key_ready"]) + " 数据库密钥: " + (d["db_key_source"] if d["db_key_ready"] else "未配置"))
            print("  " + mark(d["image_key_ready"]) + " 图片密钥: " + ("已就绪" if d["image_key_ready"] else "未配置（可选）"))
            sk = [k for k, v in d["skills_installed"].items() if v]
            print("  " + mark(bool(sk)) + " Agent Skill: " + (", ".join(sk) if sk else "未安装（可运行 wecheat install-skill）"))
            if d["next_steps"]:
                print("下一步建议：")
                for i, step in enumerate(d["next_steps"], 1):
                    print("  " + str(i) + ". " + step)
            else:
                print("全部就绪！可运行 wecheat list 或 wecheat tui 开始使用。")

        _out(args, diag, render_check)
        return 0 if diag["ready"] else 2

    # 交互式一键引导向导
    print("=== wecheat 一键初始化向导 ===")
    sip = diag["sip"]
    if sip.get("supported") and sip.get("disabled") is False:
        print("✗ 检测到 macOS SIP 尚未关闭（csrutil status 为 enabled）。")
        print("  请先按以下步骤关闭 SIP 后再重新运行 wecheat init：")
        print("  1. 彻底关机，进入 macOS 恢复模式（Apple 芯片长按电源键 / Intel 开机按住 Command+R）")
        print("  2. 顶部菜单打开「实用工具 -> 终端」，执行：csrutil disable")
        print("  3. 重启电脑后在终端确认 csrutil status 显示 disabled")
        return 2
    print("✓ macOS SIP 状态正常")

    if not diag["db_root"]:
        print("✗ 未找到本地微信 4.x 数据库目录，请先启动并登录电脑版微信同步数据。")
        return 2
    print("✓ 微信数据目录：" + diag["db_root"])

    if not diag["db_key_ready"]:
        if not diag["wechat_pid"]:
            print("✗ 未检测到微信主进程，请先启动并登录电脑版微信 4.x 后再运行 wecheat init。")
            return 2
        if diag["os"] == "Darwin" and not diag.get("prebuilt_scanner") and not diag["clang"]:
            print("✗ 未检测到 clang，请先运行 xcode-select --install 后重试。")
            return 2
        go = True if args.yes else (input("尚未配置数据库密钥，现在只读扫描微信内存获取？[Y/n]：").strip().lower() in ("", "y", "yes"))
        if not go:
            print("已跳过数据库密钥获取。后续可随时运行 sudo wecheat db-key。")
            return 2
        rc = cmd_db_key(argparse.Namespace(yes=True, raw_only=args.raw_only))
        if rc != 0:
            return rc
    else:
        print("✓ 数据库密钥已就绪（" + diag["db_key_source"] + "）")

    if not diag["image_key_ready"] and not args.skip_image_key:
        go_img = True if args.yes else (input("是否顺便获取图片解密密钥（用于查看/导出图片）？[Y/n]：").strip().lower() in ("", "y", "yes"))
        if go_img:
            cmd_image_key(argparse.Namespace(yes=True, sample=None))
    elif diag["image_key_ready"]:
        print("✓ 图片密钥已就绪")

    if args.install_skill or (not any(diag["skills_installed"].values()) and (args.yes or input("是否安装内置 AI Agent Skill（MiniMax Code / Claude Code / Codex）？[Y/n]：").strip().lower() in ("", "y", "yes"))):
        installed = install_skills(target="auto")
        for item in installed:
            print("✓ 已安装 Skill：" + item["agent"] + " -> " + item["path"])

    print("\n正在执行最终只读校验…")
    return cmd_doctor(argparse.Namespace(json=False, messages=False))


def cmd_db_key(args):
    print("即将只读扫描微信进程内存以获取数据库解密密钥（SQLCipher 4 Page 1 HMAC-SHA512 精确校验，零误报）：")
    print("  · 只读取内存，不注入、不暂停、不修改微信")
    print("  · 前置条件：macOS 需已关闭 SIP（csrutil disable），微信已启动并登录")
    print("  · 若未以 sudo 运行，会弹出 macOS 管理员授权框")
    if not args.yes:
        answer = input("确认继续？[y/N]：")
        if answer.strip().lower() not in ("y", "yes"):
            print("已取消")
            return 1
    from .dbkeyscan import (
        collect_target_dbs,
        find_wechat_pid,
        save_passphrase,
        save_raw_keys,
        scan_db_keys,
        verify_with_sqlcipher,
    )

    db_root = find_db_root()
    pid = find_wechat_pid()
    if not pid:
        print("未找到微信进程（请先启动并登录微信）", file=sys.stderr)
        return 2
    dbs = collect_target_dbs(db_root)
    if not dbs:
        print("未找到任何微信数据库文件：" + str(db_root), file=sys.stderr)
        return 2
    print("微信 PID：" + str(pid))
    print("待校验数据库数：" + str(len(dbs)) + "（主样本：" + str(dbs[0]) + "）")
    try:
        passphrase, raw_keys = scan_db_keys(pid, dbs, raw_only=args.raw_only)
    except Exception as exc:
        print("扫描失败：" + str(exc)[:300], file=sys.stderr)
        return 2
    try:
        tables = verify_with_sqlcipher(db_root, passphrase=passphrase, raw_keys=raw_keys)
    except Exception as exc:
        print("密钥经 sqlcipher3 实测验证失败：" + str(exc)[:200], file=sys.stderr)
        return 3
    saved = []
    if passphrase:
        p = save_passphrase(passphrase)
        saved.append("主口令 -> " + str(p) + "（0600）")
    if raw_keys:
        p = save_raw_keys(raw_keys)
        saved.append("按库密钥(" + str(len(raw_keys)) + "个) -> " + str(p) + "（0600）")
    print("成功：已通过 sqlcipher3 实库复核（session.db 对象数 " + str(tables) + "），密钥未打印：")
    for line in saved:
        print("  · " + line)
    return 0


def cmd_image_key(args):
    print("即将只读扫描微信进程内存以获取图片解密密钥（V2 PKCS7 精确校验，零误报）：")
    print("  · 只读取内存，不注入、不暂停、不修改微信")
    print("  · 仅扫描约数秒；若未以 sudo 运行，会弹出 macOS 管理员授权框")
    if not args.yes:
        answer = input("确认继续？[y/N]：")
        if answer.strip().lower() not in ("y", "yes"):
            print("已取消")
            return 1
    from .keyscan import find_wechat_pid, pick_sample, save_key, scan, verify_key
    from .media import detect_xor_key

    db_root = find_db_root()
    pid = find_wechat_pid()
    if not pid:
        print("未找到微信进程（请先启动并登录微信）", file=sys.stderr)
        return 2
    xor_key = detect_xor_key(db_root)
    if xor_key is None:
        print("未能从本地缩略图自动推算 image_xor 字节", file=sys.stderr)
        return 2
    sample = pathlib.Path(args.sample).expanduser() if args.sample else pick_sample(db_root)
    if not sample:
        print("没有找到 V2 加密图片样本", file=sys.stderr)
        return 2
    print("微信 PID：" + str(pid))
    print("自动推算 image_xor：0x%02x" % xor_key)
    print("V2 校验样本：" + str(sample))
    try:
        aes_key = scan(pid, sample)
    except Exception as exc:
        print("扫描失败：" + str(exc)[:300], file=sys.stderr)
        return 2
    try:
        verify_key(aes_key, sample, xor_key)
    except Exception as exc:
        print("密钥解密样本验证失败：" + str(exc)[:200], file=sys.stderr)
        return 3
    path = save_key(aes_key, xor_key)
    print("成功：图片密钥已通过 Pillow 解图复核，保存到 " + str(path) + "（0600，内容未打印）")
    return 0


def cmd_media(args):
    from .media import (
        attach_root,
        decode_dat,
        detect_xor_key,
        guess_extension_bytes,
        image_candidates,
        load_image_keys,
    )

    store = Store(find_db_root(), load_key_material())
    username = store.resolve_chat(args.chat)
    root = attach_root(store.root)
    image_aes, image_xor = load_image_keys()
    if image_xor is None:
        image_xor = detect_xor_key(store.root)

    rows = store.messages(username, limit=max(args.limit * 10, 200), ascending=False)
    imgs = [r for r in rows if r["type"] == 3][:args.limit]
    out_dir = pathlib.Path(args.out).expanduser() if args.out else None
    if out_dir is not None:
        out_dir.mkdir(parents=True, exist_ok=True)

    results = []
    for row in imgs:
        md5 = row.get("image_md5", "")
        paths = image_candidates(root, username, md5, row["create_time"], prefer_thumb=False)
        entry = {
            "local_id": row["local_id"],
            "time_iso": row["time_iso"],
            "sender_name": row["sender_name"],
            "image_md5": md5,
            "source": str(paths[0]) if paths else "",
            "exported": "",
            "error": "",
        }
        if out_dir is not None and paths:
            for path in paths:
                try:
                    plain = decode_dat(path, image_aes=image_aes, image_xor=image_xor)
                    ext = guess_extension_bytes(plain)
                    dest = out_dir / (str(row["local_id"]) + "_" + md5[:12] + ext)
                    dest.write_bytes(plain)
                    entry["exported"] = str(dest)
                    entry["error"] = ""
                    break
                except Exception as exc:
                    entry["error"] = str(exc)[:120]
        results.append(entry)

    def render(items):
        for item in items:
            tail = item["exported"] or item["error"] or item["source"] or "无本地文件"
            print(item["time_iso"] + "  #" + str(item["local_id"]) + "  " + _cut(item["sender_name"], 16) + "  " + tail)

    _out(args, results, render)


def cmd_doctor(args):
    store = Store(find_db_root(), load_key_material())
    data = store.stats(with_messages=args.messages)
    from .media import detect_xor_key, load_image_keys
    from .keyscan import pick_sample, verify_key

    image_aes, image_xor = load_image_keys()
    if image_xor is None:
        image_xor = detect_xor_key(store.root)
    img_status = "未配置（运行 sudo wecheat image-key 获取）"
    if image_aes and image_xor is not None:
        sample = pick_sample(store.root)
        if sample:
            try:
                verify_key(image_aes, sample, image_xor)
                img_status = "已就绪（V2 样本解码通过）"
            except Exception:
                img_status = "已存在但校验不通过（请重新运行 sudo wecheat image-key）"
        else:
            img_status = "已配置"
    data["image_key"] = img_status
    data["read_only"] = True

    def render(d):
        print("只读校验：")
        for key in ("db_root", "sessions", "contacts", "groups", "labels", "message_dbs", "message_tables", "messages", "image_key"):
            if key in d:
                print("  " + key + ": " + str(d[key]))
        print("  read_only: True（mode=ro + PRAGMA query_only）")

    _out(args, data, render)


def cmd_chats(args):
    store = Store(find_db_root(), load_key_material())
    data = store.sessions(limit=args.limit, query=args.query)

    def render(rows):
        for item in rows:
            unread = (" [" + str(item["unread_count"]) + "]") if item["unread_count"] else ""
            print(item["last_time_iso"] + "  " + _cut(item["display_name"], 28) + unread + "  " + _cut(item["summary"], 60))

    _out(args, data, render)


def cmd_messages(args):
    store = Store(find_db_root(), load_key_material())
    username = store.resolve_chat(args.chat)
    data = store.messages(username, limit=args.limit, since=_parse_time(args.since), until=_parse_time(args.until), ascending=args.asc)

    def render(rows):
        for item in rows:
            print(item["time_iso"] + "  " + _cut(item["sender_name"], 18) + "  [" + item["type_name"] + "] " + _cut(item["content"]))

    _out(args, data, render)


def cmd_search(args):
    store = Store(find_db_root(), load_key_material())
    chat = store.resolve_chat(args.chat) if args.chat else None
    data = store.search(args.keyword, chat=chat, limit=args.limit, since=_parse_time(args.since), until=_parse_time(args.until))

    def render(rows):
        for item in rows:
            print(item["time_iso"] + "  " + _cut(item.get("chat_name", ""), 20) + "  " + _cut(item["sender_name"], 14) + "  " + _cut(item["content"]))

    _out(args, data, render)


def cmd_contacts(args):
    store = Store(find_db_root(), load_key_material())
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
    store = Store(find_db_root(), load_key_material())
    data = store.groups(limit=args.limit)

    def render(items):
        for item in items:
            print(_cut(item["display_name"], 34) + "  成员 " + str(item["member_count"]) + "  " + item["username"])

    _out(args, data, render)


def cmd_labels(args):
    store = Store(find_db_root(), load_key_material())
    data = store.labels()

    def render(items):
        for item in items:
            print(str(item["id"]) + "  " + item["name"])

    _out(args, data, render)


def cmd_tui(args):
    from .tui import run
    chosen = getattr(args, "theme", None) or os.environ.get(THEME_ENV) or "auto"
    run(chosen)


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

    p = sub.add_parser("init", help="一键环境体检、引导解密数据库/图片并安装 Skill")
    p.add_argument("--check", action="store_true", help="仅做只读环境体检并输出下一步建议（不执行扫描）")
    p.add_argument("--yes", action="store_true", help="跳过交互确认")
    p.add_argument("--raw-only", action="store_true", help="数据库密钥仅走按库快速扫描")
    p.add_argument("--skip-image-key", action="store_true", help="跳过图片密钥获取")
    p.add_argument("--install-skill", action="store_true", help="顺便安装内置 Agent Skill")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("install-skill", help="从安装包直接安装内置 Agent Skill（无需克隆源码）")
    p.add_argument("--target", default="auto", choices=["auto", "all", "minimax", "claude", "codex"], help="目标 Agent 目录（默认自动检测）")
    p.set_defaults(func=cmd_install_skill)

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

    p = sub.add_parser("db-key", help="获取数据库解密密钥（只读扫描微信内存，需关闭 SIP 与管理员授权）")
    p.add_argument("--yes", action="store_true", help="跳过交互确认")
    p.add_argument("--raw-only", action="store_true", help="仅快速扫描已打开库的按库密钥，跳过主口令并发检索")
    p.set_defaults(func=cmd_db_key)

    p = sub.add_parser("image-key", help="获取图片解密密钥（只读扫描微信内存，需管理员授权）")
    p.add_argument("--yes", action="store_true", help="跳过交互确认")
    p.add_argument("--sample", help="指定一个加密图片样本文件")
    p.set_defaults(func=cmd_image_key)

    p = sub.add_parser("media", help="列出或导出某个会话的图片（自动解密 V1/V2 .dat）")
    p.add_argument("chat", help="会话名、备注或 username")
    p.add_argument("-n", "--limit", type=int, default=10)
    p.add_argument("-o", "--out", help="导出明文图片到指定目录")
    p.set_defaults(func=cmd_media)

    p = sub.add_parser("tui", help="启动终端界面")
    p.add_argument("--theme", help="auto/light/dark 或预设名；默认读 " + THEME_ENV)
    p.set_defaults(func=cmd_tui)

    p = sub.add_parser("version", help="显示版本，可加 --check 检查更新")
    p.add_argument("--check", action="store_true")
    p.set_defaults(func=cmd_version)

    p = sub.add_parser("update", help="检查新版本并给出升级方式")
    p.add_argument("--apply", action="store_true", help="直接执行升级命令")
    p.set_defaults(func=cmd_update)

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
        result = args.func(args)
        return result if isinstance(result, int) else 0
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
