# Telegram Adapter 配置说明

Telegram adapter 通过 Telegram Bot API 收发消息。私有配置写在本目录的 `config.json` 中，不写入全局 `config.yml`。

## 快速配置

1. 如果没有 `config.json`，复制本目录的 `config.example.json` 为 `config.json`。
2. 在 `config.json` 中填写 BotFather 提供的机器人 token。
3. 启动：

```bash
python main.py --adapter telegram
```

无 TUI 模式：

```bash
python main.py --no-tui --adapter telegram
```

如果你不使用 Telegram，可以保持本目录的 `config.json` 缺失或占位；默认 `--adapter auto` 不会强制校验未启用的平台。

## config.json

```json
{
  "bot_token": "YOUR_TELEGRAM_BOT_TOKEN",
  "local_bot_api": {
    "enabled": false,
    "api_id": "YOUR_API_ID",
    "api_hash": "YOUR_API_HASH",
    "port": 8081,
    "dir": ""
  }
}
```

## 参数说明

| 参数 | 类型 | 默认值 | 必填 | 说明 |
|---|---|---|---|---|
| `bot_token` | string | `YOUR_TELEGRAM_BOT_TOKEN` | 是 | Telegram 机器人 token，由 BotFather 创建机器人后提供。启动时如果为空或仍是占位值，adapter 会报错并提示编辑本文件。 |
| `local_bot_api.enabled` | bool | `false` | 否 | 是否启用自建 Bot API Server。留空时若填了 `api_id`/`api_hash` 会自动视为启用。 |
| `local_bot_api.api_id` | string | — | 启用时必填 | 在 https://my.telegram.org → API development tools 申请。 |
| `local_bot_api.api_hash` | string | — | 启用时必填 | 同上。 |
| `local_bot_api.port` | int | `8081` | 否 | 本地服务监听端口。端口已被占用会自动复用现有进程，不会重复拉起。 |
| `local_bot_api.dir` | string | 空 | 否 | 服务数据目录；留空时由 telegram-bot-api 使用其默认目录。相对路径按 `data/telegram/` 解析。 |

也支持顶层扁平写法 `"api_id": "...", "api_hash": "..."`（不写在 `local_bot_api` 块里），等价于启用。

## 自建 Bot API Server（解除媒体大小限制）

官方云端 Bot API 有硬性大小限制且不可调：机器人 `getFile` **下载（收）上限 20MB**、`sendVideo`/`sendDocument` **上传（发）上限 50MB**。超过的视频要么收不到（内容读不到，只能收到占位提示），要么发不出。

自建 `telegram-bot-api --local` 可把收发上限都提到约 **2000MB**。启用后 adapter 会自动拉起/复用本地服务进程（无需手动 systemd），关闭时只停自己拉起的进程。

启用前提：

1. 本机已安装 `telegram-bot-api`（官方源码编译，或包管理器安装），且它在 `PATH` 里；否则用 `local_bot_api_binary` 填绝对路径。
2. 在 https://my.telegram.org → API development tools 申请 `api_id` / `api_hash`。
3. 在 `config.json` 的 `local_bot_api` 块填入 id / hash，`enabled` 设为 `true`。

不满足上述条件（未填、二进制缺失、拉起失败）时，adapter 会记录警告并**自动回退云端 Bot API**，不影响正常运行，只是媒体仍是 20MB/50MB 限制。

> 本地模式下媒体文件由你的服务器中转，`api.telegram.org` 的 CDN 不再参与；服务器离线时媒体收发会中断（文字消息也走本地转发）。请确保数据目录所在磁盘有足够空间。

## 注意事项

- `config.json` 会被 `.gitignore` 忽略，避免误提交真实 token。
- 只提交 `config.example.json`，不要把真实 token 写入文档、测试或全局 `config.yml`。
- Telegram 群聊默认只有 @机器人时才进入处理链路；私聊默认处理。
- Telegram 群管工具是否成功取决于机器人在群里的管理员权限。
