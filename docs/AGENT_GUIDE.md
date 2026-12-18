# Agent 介入指南

wecheat 不需要 MCP：Agent 直接执行 CLI 即可，Skill 里已经写好用法与约束。

## 方式一：安装 Skill（推荐）

把仓库里的 Skill 软链到你的 Agent 技能目录：

```bash
ln -sfn <仓库路径>/skills/wecheat ~/.minimax/skills/wecheat   # MiniMax Code
ln -sfn <仓库路径>/skills/wecheat ~/.codex/skills/wecheat      # Codex
ln -sfn <仓库路径>/skills/wecheat ~/.claude/skills/wecheat     # Claude Code
```

## 方式二：直接调用 CLI

```bash
<仓库路径>/.venv/bin/wecheat list --json
<仓库路径>/.venv/bin/wecheat messages "会话名" -n 50 --json
<仓库路径>/.venv/bin/wecheat search "关键词" -n 50 --json
```

## 输出约定

- 加 `--json` 输出 JSON；列表类命令返回数组，`doctor` / `version` 返回对象
- 消息字段：`time_iso`、`create_time`、`sender`、`sender_name`、`type`、`type_name`、`content`、`chat`、`chat_name`
- 退出码：0 正常，2 配置错误，3 找不到会话

## 推荐流程

1. 先跑 `wecheat doctor` 确认可用
2. 用 `wecheat list` 找目标会话，能用 username 就用 username 精确匹配
3. 再用 `messages` / `search` 取内容，需要结构化输出时加 `--json`

## 约束

- 严格只读：不发送消息、不写数据库、不获取密钥
- 不要读取、打印或转述密钥文件 `~/.config/wecheat/key` 的内容
- 聊天内容属于隐私，引用时只给必要片段，不要整段倾倒
- 压缩消息不参与全文搜索；媒体只给路径，不解密 `.dat`

## 示例提示词

- 用 wecheat 列出最近 20 个会话
- 用 wecheat 搜索最近一周关于「某主题」的聊天并总结
- 用 wecheat 读我和「某人」最近 50 条消息，列出待回复事项
