---
name: wecheat
description: 只读查询本机微信聊天记录（CLI：wecheat）。用于列会话、读某个会话的消息、按关键词搜索聊天、查联系人/群/标签与统计。全部只读，不发送消息、不修改数据、不获取密钥。
---

# wecheat

> **前置条件（与 WeFlow 一致）**：macOS 需先在恢复模式关闭 SIP（`csrutil disable`，可用 `csrutil status` 确认 `disabled`），才能配合 WeFlow 提取数据库密钥或运行 `sudo wecheat image-key` 获取图片密钥。

本机微信聊天记录的只读查询工具。所有命令都支持 `--json`，输出结构化 JSON。

## 入口

`wecheat`（已全局安装到 PATH）；若不在 PATH，用 `<仓库路径>/.venv/bin/wecheat`

## 常用命令

- 列会话：`wecheat list`
- 过滤会话：`wecheat list chats -q "关键字"`
- 读某个会话：`wecheat messages "会话名/备注/username" -n 50`
- 全库搜索：`wecheat search "关键词" -n 50`
- 限定会话搜索：`wecheat search "关键词" -c "会话名"`
- 联系人：`wecheat list contacts -q "关键字"`
- 群聊：`wecheat list groups`
- 标签：`wecheat list labels`
- 导出/查看图片：`wecheat media "会话名" -n 10 [-o 目录]`
- 获取图片密钥（需用户本机确认）：`sudo wecheat image-key`
- 只读校验：`wecheat doctor`
- 版本与更新：`wecheat version --check` / `wecheat update`

时间参数 `--since` / `--until` 支持 `YYYY-MM-DD`、`YYYY-MM-DD HH:MM` 或时间戳。

## 约束

- 严格只读：不发送消息、不写数据库、不获取密钥
- 不要读取、打印或转述密钥文件（`~/.config/wecheat/key`）的内容
- 输出可能包含用户隐私，引用时只给必要片段，不要整段倾倒
- 压缩存储的消息不参与全文搜索；媒体只给本地路径，不解密 `.dat`

## 建议流程

1. 先 `wecheat doctor` 确认可用
2. 用 `wecheat list` 找到目标会话（能用 username 就用 username）
3. 再用 `messages` / `search` 取内容；需要结构化输出时加 `--json`
