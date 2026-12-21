# Agent 介入与引导指南

wecheat 不需要 MCP，也**不需要克隆源码仓库**：用户安装 Release `.whl` 后，Agent 直接调用 `wecheat` CLI 即可完成环境体检、引导解密、安装 Skill 与日常只读查询。

> **关键语法提醒**：`--json` 是**全局参数**，必须写在子命令**前面**，例如 `wecheat --json list`，不能写成 `wecheat list --json`。

## 场景一：首次引导用户安装与解密

当用户说「帮我装 wecheat」「帮我解密微信聊天记录」或 `wecheat --json doctor` 失败时：

1. **检查是否已安装 `wecheat`**：
   - 未安装则按 **[docs/INSTALL.md](INSTALL.md)** 从 GitHub Release 下载并安装 `.whl`（不要让普通用户 `git clone`）。
2. **一行命令完成全量只读体检**：
   ```bash
   wecheat --json init --check
   ```
3. **根据返回的 `next_steps` 精准引导用户**：
   - 若 `sip.disabled === false`：引导用户进入 macOS 恢复模式执行 `csrutil disable` 并重启。
   - 若 `db_key_ready === false`：请用户在**本机交互终端**执行 `sudo wecheat init`（或 `sudo wecheat db-key`）并输入管理员密码（Agent 不可在非交互 Shell 中代填 `sudo` 密码）。
   - 若 `skills_installed` 全为 `false`：直接执行 `wecheat install-skill` 即可从包内安装 Skill。
4. **验收**：运行 `wecheat --json doctor` 确认返回退出码 `0`。

## 场景二：一键安装 Agent Skill（无需源码）

```bash
wecheat install-skill                  # 自动检测本机 MiniMax Code / Claude Code / Codex 目录
wecheat install-skill --target all     # 一次性安装到全部三个 Agent 目录
```

## 场景三：日常只读查询

```bash
wecheat --json doctor
wecheat --json list -n 30
wecheat --json list chats -q "关键字"
wecheat --json list groups
wecheat --json messages "wxid_xxx" -n 100 --since "2026-01-01" --asc
wecheat --json search "关键词" -c "wxid_xxx" -n 50
wecheat --json media "wxid_xxx" -n 10 -o /tmp/wecheat_imgs
```

## 输出约定与退出码

- `--json` 放在子命令前：列表/消息/搜索输出 JSON 数组；`init --check` / `doctor` / `version` 输出 JSON 对象。
- 常用消息字段：`local_id`、`time_iso`、`create_time`、`sender`、`sender_name`、`is_self`、`type`、`type_name`、`content`、`chat`、`chat_name`。
- 退出码：`0` 正常，`2` 配置/密钥/环境错误，`3` 找不到目标会话。

## 约束与隐私

- **日常查询严格只读**：不发送消息、不写微信数据库、不修改微信进程。
- **严禁触碰密钥内容**：不要读取、打印或转述 `~/.config/wecheat/key`、`~/.config/wecheat/db-keys.json`、`~/.config/wecheat/image-key.json` 的明文。
- **隐私最小化**：汇总分析优先在内存中统计，引用原话只给必要片段，不要整段倾倒。
