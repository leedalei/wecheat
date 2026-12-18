# wecheat

只读微信聊天记录工具：CLI + TUI，并提供 Skill 供 Agent 直接调用。
复用 WeFlow 已经取得的数据库密钥，**不获取密钥、不写入任何数据**。

## 特性

- 严格只读：连接用 SQLite URI `mode=ro`，并加 `PRAGMA query_only = ON`
- 两种入口：命令行、终端界面（TUI）；Agent 通过 Skill 调用 CLI
- 密钥复用：读取 WeFlow 设置页「查看与复制密钥」里的 64 位十六进制主口令
- 每库独立派生：PBKDF2-HMAC-SHA512（256000 次，32 字节），salt 取库文件前 16 字节
- 自动定位账号目录与消息表（表名规则：`Msg_` + md5(username)）

## 安装

```bash
cd ~/Documents/wecheat
/usr/bin/python3 -m venv .venv
.venv/bin/pip install -e .
```

注意：不要用 PATH 里那个 Rosetta 的 python3（3.7），用 `/usr/bin/python3`（arm64）。

## 密钥与数据目录

- 密钥默认读 `~/.config/wecheat/key`（权限 0600，64 位十六进制）
- 可改用环境变量 `WECHEAT_KEY` 或 `WECHEAT_KEY_FILE`
- 数据库目录默认自动选择最近活跃账号；可用 `WECHEAT_DB_ROOT` 指定

## 命令行

```bash
.venv/bin/wecheat doctor                        # 校验密钥与只读可用性
.venv/bin/wecheat list                          # 最近会话（= list chats）
.venv/bin/wecheat list chats -q 关键字          # 过滤会话
.venv/bin/wecheat list contacts -q 关键字       # 联系人
.venv/bin/wecheat list groups                   # 群聊与成员数
.venv/bin/wecheat list labels                   # 微信标签
.venv/bin/wecheat messages "某人或群名" -n 50   # 某个会话的消息
.venv/bin/wecheat search "关键词" -n 50         # 全库搜索
.venv/bin/wecheat search "关键词" -c "某群"     # 限定会话搜索
```

所有子命令都支持 `--json`，输出结构化 JSON。
时间参数 `--since` / `--until` 支持 `YYYY-MM-DD`、`YYYY-MM-DD HH:MM` 或时间戳。
旧的 `chats` / `contacts` / `groups` / `labels` 子命令仍然可用。

## 终端界面

```bash
.venv/bin/wecheat tui
```

快捷键：`q` 退出，`r` 刷新，`/` 聚焦过滤框；光标移动即加载该会话消息。

## 给 Agent 用（Skill）

仓库自带 Skill：`skills/wecheat/SKILL.md`，已软链到：

- `~/.minimax/skills/wecheat`
- `~/.codex/skills/wecheat`

Agent 直接执行 CLI（建议加 `--json`）即可，不需要 MCP。

## 只读保证与已知限制

- 不发送消息、不修改数据库、不获取密钥；所有连接为只读
- 只覆盖已同步到本机且可读的数据，不含离线期间未同步的手机消息
- 压缩存储的消息（WCDB_CT_message_content = 4）会尝试 zstd 解码，但全文搜索不覆盖压缩内容
- 媒体文件只涉及路径，不解密 `.dat`

## 目录结构

```
wecheat/
  config.py   路径与密钥发现
  keys.py     主口令 -> 每库原始密钥
  db.py       只读连接
  store.py    查询层（会话/联系人/消息/搜索/统计）
  cli.py      命令行
  tui.py      终端界面
skills/wecheat/SKILL.md   Agent 调用说明
tests/                    自测脚本
```
