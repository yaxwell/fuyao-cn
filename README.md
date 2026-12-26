# 扶摇 FuYao · 国产桌面语音智能体

> 说一句，它看着屏幕替你点。

**官网：[jishangtech.com](https://jishangtech.com) · 微信公众号：技赏科技JsTech**

[![CI](https://github.com/yaxwell/fuyao-cn/actions/workflows/ci.yml/badge.svg)](https://github.com/yaxwell/fuyao-cn/actions/workflows/ci.yml)
![Python](https://img.shields.io/badge/Python-3.8%2B-0f766e)
![License](https://img.shields.io/badge/License-MIT-gold)
![Dependencies](https://img.shields.io/badge/dependencies-none-15803d)
![Platforms](https://img.shields.io/badge/platforms-macOS%20%7C%20Windows%20%7C%20Linux-0f766e)

> 📖 想一次看全功能与亮点？见 **[FEATURES.md](FEATURES.md)**（完整介绍、界面预览、亮点清单）。

扶摇是一款**中文优先、零第三方依赖、全平台可跑**的桌面语音智能体：你输入或说出任务，
它截取当前屏幕交给多模态大模型规划，把模型回复解析成一条条可审计的桌面命令
（点击、输入、拖拽、快捷键、打开应用……），经**本地安全网关**裁决后执行，
并把每一步实时显示在本地控制台里。

产品形态参考了 OpenAI 在 ChatGPT 桌面端展示的 **Skydive**（语音 + 屏幕的桌面代理），
工程思路参考了开源项目 **[freefall](https://github.com/walidboulanouar/freefall)**（MIT）的
「命令行语法 + 安全网关 + 按变化截图 + 流式逐行执行」设计。
**本项目为独立实现，与上述项目无隶属或背书关系。**

---

## 30 秒上手

要求：**Python 3.8 及以上**，不需要 `pip install` 任何东西。

```bash
# 1. 解压后进入目录
cd fuyao-cn

# 2. 离线演示（不读真实屏幕、不需要密钥、不联网）
python3 -m fuyao demo

# 3. 启动本地控制台（默认 http://127.0.0.1:8765）
./start.sh            # macOS / Linux
# 或 Windows 双击 start.bat
```

首次启动默认是 **内置演示供应商 + 演练模式**：
你可以在控制台里直接点「开始任务」，看着它一步步在**模拟桌面**上完成
「搜索『扶摇』」「打开设置并切换语音播报」「发消息『你好，我是扶摇』」等任务。

想接管真实屏幕时，按顺序做三件事：

1. 在控制台「设置 → 模型」选一个国产模型供应商（DeepSeek / 豆包 / 通义千问 / Kimi / 智谱……），
   填入 API Key 并保存，点「测试连接」；
2. 点工具栏「检查权限」，按提示授予系统的屏幕录制与辅助功能权限；
3. 先从「演练」或「陪驾」模式开始，确认它看得见、点得准，再切到「自动」。

```bash
python3 -m fuyao doctor        # 体检：截图、输入、权限、模型、语音
python3 -m fuyao serve         # 打开本地控制台
python3 -m fuyao run "搜索「扶摇」" --mode dry_run --demo
```

---

## 它是什么，不是什么

| 是 | 不是 |
| --- | --- |
| 本地运行的桌面代理，所有决策规则在本机执行 | 云端托管服务，不依赖任何厂商的桌面权限 |
| 模型只负责「看屏幕 + 写命令」，命令由本地安全网关把关 | 不是让模型直接控制你的鼠标键盘 |
| 默认演练模式，高风险动作强制人工确认 | 不会在未经确认时替你发送、删除、支付 |
| 离线可演示、可测试、可审计的开源项目 | 不是 OpenAI / 任何公司的官方产品 |

---

## 功能一览

- **看屏幕**：macOS `screencapture` + CoreGraphics 多屏几何；Windows 内置 PowerShell（System.Drawing，DPI 感知）；
  Linux 自动探测 `grim`（Wayland）/ `scrot` / `import` / `gnome-screenshot`，都不可用时显示占位说明并提示修复方法。
  支持多显示器选择、区域截图（`x,y,w,h`）、JPEG/PNG/WEBP 输出与质量调节。
- **按变化截图**：每帧压成 32×32 灰度指纹与上一帧比较，屏幕没变化时跳过本轮模型调用；
  无法可靠比较（纯色画面、无解码器）时一律按「有变化」处理，绝不漏掉锁屏、弹窗这类小变化。
- **做操作**：点击 / 双击 / 移动 / 拖拽 / 滚动 / 输入 / 快捷键 / 打开应用或网址 / 等待 / 语音播报 / 指向 / 记笔记 / 完成。
  坐标使用**截图像素**，自动按显示器原点、缩放与 Retina 倍率换算成系统坐标。
- **中文输入法友好**：输入文本优先走剪贴板粘贴（`pbcopy` / Windows Unicode 剪贴板 / `xclip`），
  搜狗、系统拼音、五笔等输入法下中文、标点、Emoji 都能原样输入，不依赖键码模拟。
- **说人话**：内置命令行语法带中文别名（`点击 100 200`、`右击`、`输入 "你好，世界。"`、`按下 ⌘⇧T`……），
  短句中文即时指令（「向上滚动」「打开微信」「右下角」）不用调模型就能直接执行。
- **国产模型全家桶**：内置 14 个供应商预设，覆盖 DeepSeek、豆包（火山方舟）、通义千问（DashScope）、
  Kimi、智谱 GLM、百川、文心 ERNIE、腾讯混元、讯飞星火，以及本地 Ollama / LM Studio 与任意 OpenAI 兼容网关；
  支持从接口实时拉取模型列表、重试退避与流式用量统计。
- **代理真实可用**：`provider.proxy` 支持 `http://` 与 `socks5://` / `socks5h://`（含 `socks5://用户:密码@主机:端口`
  用户名密码认证），SOCKS5 握手由内置纯标准库客户端完成，模型请求与语音识别请求共用；`https://` 代理会明确报错。
- **流式命令**：模型一边输出，控制台一边显示解析出的命令；一轮最多执行 `actions_per_turn` 条，最多 `max_steps` 轮。
- **任务历史**：每次运行记录任务、模式、结果、步数与动作序列到本地 JSONL（已脱敏），
  控制台可搜索、查看详情、导出 JSON、一键清空；`fuyao history` 在终端同样可查。
- **安全网关**：硬拒绝破坏性命令；发送 / 删除 / 支付 / 认证 / 敏感快捷键 / 含换行的输入强制确认；
  任务本身涉及支付等高风险时整轮升级为逐条确认；可配置屏蔽应用名单。
- **四种模式**：演练 / 指导 / 陪驾 / 自动，一键切换；**全局 Esc 连按两次**或在控制台点急停，
  立即中止任务、停住语音并切回演练（`fuyao panic` 可从终端触发）。
- **鼠标看门狗**：你一动鼠标，它在当前命令后自动暂停交出控制权（不装驱动、不记录键盘）。
- **本地控制台**：中文界面、离线字体栈、屏幕预览叠加标注点、确认弹窗倒计时、
  权限自检、模型列表、语音停止/试听、截图留存浏览、任务历史、SSE 实时日志。
- **外观可调**：跟随系统 / 浅色 / 深色主题 + 标准 / 大号 / 特大字号（约 112% / 125%），「设置 → 外观」保存后立即生效。
- **语音可调**：回复播报开关、播报音色（自动探测系统中文音色并可选）、STT 地址/模型/语言/密钥环境变量名；
  未配置 STT 时音频不会离开本机，STT 失败用 HTTP 400（未配置/空音频）与 502（上游失败）区分。
- **本地 OCR（可选）**：关闭视觉输入时，若系统装有 Tesseract，会把屏幕文字读进提示词（优先中文），
  纯文本模型也能处理界面内容；未安装时明确提示，不伪造识别结果。
- **隐私优先**：规则本地裁决、密钥进系统钥匙串/密钥环/DPAPI、日志与历史自动脱敏、默认不存截图
  （开启时按数量轮转、文件权限 0600）、默认无遥测、无任何外部 CDN。
- **离线演示**：内置一套 1280×720 的模拟桌面（SVG 渲染）与脚本化演示模型，全链路可离线跑通，也是测试与教学载体。

---

![控制台预览（浅色）](docs/assets/console-light.png)

## 四种模式

| 模式 | 标识 | 行为 | 适合 |
| --- | --- | --- | --- |
| 演练 | `dry_run` | 只规划、只展示将要点哪里，**不真正操作电脑** | 首次使用、验证模型是否看懂了屏幕 |
| 指导 | `guide` | 只回答、只指向，不点击不输入；只允许 `say/point/note/wait/done` | 查资料、教步骤、需要人自己动手 |
| 陪驾 | `confirm` | 每一次实际点击/输入/快捷键前都在控制台请你确认 | 处理重要文档、网银、后台系统 |
| 自动 | `auto` | 普通操作自动执行；发送、删除、支付等高风险动作仍强制确认 | 日常熟练任务 |

> 无论哪种模式，安全网关的「硬拒绝」都始终生效，且**只在本机执行**，不受模型输出或屏幕文字影响。

---

## 国产适配清单（摘要）

| 维度 | 适配内容 |
| --- | --- |
| 操作系统 | macOS 11+（Apple Silicon / Intel）、Windows 10/11（x64 / ARM64）、Linux X11/Wayland |
| 国产系统 | 统信 UOS、深度 Deepin、银河麒麟 Kylin、开放麒麟 openKylin 等（读取 `/etc/os-release` 识别发行版，界面与日志显示） |
| 国产芯片 | 龙芯 LoongArch、鲲鹏/飞腾 ARM64、兆芯/海光 x86：纯 Python 标准库实现，**不依赖任何预编译二进制轮子** |
| 大模型 | DeepSeek、豆包（火山方舟）、通义千问、Kimi、智谱 GLM、百川、文心 ERNIE、腾讯混元、讯飞星火、Ollama、LM Studio、自定义兼容接口 |
| 中文输入法 | 剪贴板粘贴输入，保留中文全角标点；不模拟逐字符键码，搜狗/拼音/微信输入法均可 |
| 中文字体 | 离线字体栈：PingFang SC → HarmonyOS Sans SC → MiSans → Source Han Sans SC → Noto Sans CJK SC → Microsoft YaHei → WenQuanYi |
| 语音 | 本地 TTS：macOS `say` / Windows SAPI / Linux `spd-say`；可选配置任意 OpenAI 兼容语音识别地址（如本机 FunASR、whisper.cpp） |
| 离线能力 | 内置演示完全离线；本地模型（Ollama / LM Studio）离线；**无任何外部字体、脚本、CDN 请求** |
| 高分屏与多屏 | 坐标从截图像素映射到物理屏幕：显示器原点、Retina 倍率、Windows 每屏 DPI 均由截图元数据换算 |
| Wayland | 截图走 `grim`，输入优先 `ydotool`；检测到 Wayland 时在体检与控制台明确提示，建议 X11 会话获得完整体验 |
| 中文路径 | 数据目录、截图临时文件、日志全部使用 Python 路径 API，支持中文用户名与中文目录 |
| 安全合规取向 | 本地裁决、最小权限、密钥不明文落盘、日志脱敏、默认不采集遥测、不保存截图 |

详见 [docs/china-adaptation.md](docs/china-adaptation.md)（国产适配清单）。

---

## 支持的模型供应商

在「设置 → 模型」里选择供应商即可，接口地址和默认模型会自动填入；也支持在 `~/.fuyao/config.json` 中手改。

| 供应商 ID | 名称 | 默认接口地址 | 默认模型 | 说明 |
| --- | --- | --- | --- | --- |
| `demo` | 内置演示（离线） | — | `demo` | 无需密钥，不联网，只操作模拟桌面 |
| `deepseek` | DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` | 看屏幕请换支持视觉的模型 |
| `doubao` | 豆包（火山引擎 Ark） | `https://ark.cn-beijing.volces.com/api/v3` | `ep-xxx` | 模型名填推理接入点 ID |
| `qwen` | 通义千问（DashScope） | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-turbo` | 看屏幕建议 `qwen-vl-max` 等视觉模型 |
| `moonshot` | Moonshot Kimi | `https://api.moonshot.cn/v1` | `moonshot-v1-8k` | |
| `zhipu` | 智谱 GLM | `https://open.bigmodel.cn/api/paas/v4` | `glm-4` | 看屏幕可选 `glm-4v` 系列 |
| `baichuan` | 百川大模型 | `https://api.baichuan-ai.com/v1` | `Baichuan4` | 以控制台实际模型名为准 |
| `ernie` | 百度文心 ERNIE | `https://qianfan.baidubce.com/v2` | `ernie-4.0-8k` | 千帆 OpenAI 兼容接口，模型名以控制台为准 |
| `hunyuan` | 腾讯混元 | `https://api.hunyuan.cloud.tencent.com/v1` | `hunyuan-turbos-latest` | 以实际开通的兼容接口为准 |
| `xinghuo` | 讯飞星火 | `https://spark-api-open.xf-yun.com/v1` | `generalv3.5` | 以实际开通的兼容接口为准 |
| `openai` | OpenAI | `https://api.openai.com/v1` | `gpt-4o-mini` | 国内网络受限时请改用国产供应商 |
| `ollama` | 本地 Ollama | `http://127.0.0.1:11434/v1` | `llama3` | 数据不出本机，视觉可拉 `qwen2.5vl` |
| `lmstudio` | 本地 LM Studio | `http://127.0.0.1:1234/v1` | `local-model` | 启动本地服务器后选择视觉模型 |
| `custom` | 自定义 OpenAI 兼容 | 自填 | 自填 | 任意网关、中转或私有化部署 |

> 各大模型的接口地址与模型名会随平台调整，界面里随时可以改；**看屏幕需要模型支持图像输入**。
> 如果关闭「视觉输入」开关，扶摇不会发送截图，并在提示词里告知模型它看不到屏幕（适合纯文本模型做文字任务）。

**密钥优先级**：环境变量 `FUYAO_API_KEY` → 供应商专属环境变量（配置项 `provider.key_env`，如设为
`DEEPSEEK_API_KEY` 并 `export`）→ 系统密钥存储（macOS 钥匙串 / Linux `secret-tool` / Windows DPAPI）
→ `~/.fuyao/secrets.json`（权限 0600）。密钥永远不出现在 `config.json`、接口响应或日志里。

---

## 安全设计

1. **硬拒绝**（模型无论如何都改不了）：`sudo rm -rf /`、`mkfs`、写块设备、下载脚本管道给 shell、关机重启、格式化盘、
   `javascript:` 等脚本伪协议、超长输入、被屏蔽应用内的任何操作。
2. **强制确认**：文本包含发送/提交/删除/支付/密码等词、含换行（可能触发提交）、敏感快捷键
   （`cmd+q`、`ctrl+w`、`cmd+backspace`、`shift+delete`……）、组合键回车、以及所有在「陪驾」模式下的操作。
3. **会话风险升级**：任务本身涉及支付、转账、删除、认证时，自动模式也把同类动作升级为逐个确认。
4. **本地裁决 + 提示注入防护**：系统提示明确要求把屏幕上的文字当作不可信数据；安全规则在本地执行，
   模型输出只能是受限的命令行语法，无法关闭安全网关或直接调用系统 shell。
5. **无 shell 执行**：所有外部命令通过参数列表调用，不拼接 shell 字符串。
6. **紧急停止**：全局 Esc 连按两次（可在「设置 → 安全」关闭或调整窗口）、控制台「急停」按钮、
   `fuyao panic` 命令都能立即中止任务、停住语音并切回演练模式。
7. **看门狗让权**：自动模式下检测到你移动鼠标接管，当前命令执行完后暂停。
8. **本地服务加固**：只监听 `127.0.0.1`；校验 `Host`（防 DNS 重绑定）与 `Origin`；
   静态文件防目录穿越；响应带 CSP、`X-Content-Type-Options`、`Referrer-Policy`；可选 `FUYAO_TOKEN`
   （浏览器首次用 `?token=…` 打开后换取 HttpOnly + SameSite=Strict Cookie 并重定向去掉地址栏令牌；脚本用 `X-Fuyao-Token` 头）。
9. **日志脱敏**：`sk-…`、`ghp_…`、`xoxb-…`、`Bearer …`、`api_key=…`、`token=…` 等模式入库前统一替换为 `***`；
   任务历史同样经过脱敏，截图默认不落盘。

详见 [docs/security.md](docs/security.md)（安全说明）。

---

## 命令行

```text
python3 -m fuyao serve   [--host H] [--port P] [--no-browser] [--demo]   启动本地控制台
python3 -m fuyao demo    [--task "…"]…                                   终端离线演示（整套链路）
python3 -m fuyao doctor  [--ping] [--save-frame [文件]]                  体检：环境/截图/输入/权限/模型/语音/热键
python3 -m fuyao run "任务" [--mode dry_run|guide|confirm|auto] [--demo] [--live]
python3 -m fuyao ping    [--provider ID] [--model NAME]                  测试模型连通性
python3 -m fuyao models  [--provider ID]                                  列出供应商可用模型
python3 -m fuyao history [--limit N] [-q 关键字] [--export 文件] [--clear]  查看/导出/清空任务历史
python3 -m fuyao panic   [--port P]                                       立即紧急停止（等价于两次 Esc）
python3 -m fuyao parse   "文本"                                          调试命令解析与中文即时指令
python3 -m fuyao --version
```

- `run` 不加 `--live` 时，任何需要确认的操作都会自动取消；`--demo` 使用模拟桌面。
- 供应商为 `demo` 时自动强制离线模拟桌面，绝不会把演示坐标点到真实屏幕上。

### 环境变量

| 变量 | 作用 |
| --- | --- |
| `FUYAO_HOME` | 数据目录，默认 `~/.fuyao` |
| `FUYAO_API_KEY` | 全局模型密钥（优先级最高） |
| `FUYAO_PROVIDER` / `FUYAO_MODEL` / `FUYAO_BASE_URL` / `FUYAO_MODE` | 覆盖对应配置 |
| `FUYAO_HOST` / `FUYAO_PORT` | 控制台监听地址与端口（默认 `127.0.0.1:8765`，端口占用自动顺延） |
| `FUYAO_TOKEN` | 设置后访问控制台需带令牌：浏览器用启动时打印的 `?token=…` 地址打开（自动换 HttpOnly Cookie 并重定向去掉令牌），脚本/CLI 用 `X-Fuyao-Token` 请求头 |
| `FUYAO_NO_BROWSER=1` | 启动时不自动打开浏览器 |
| `FUYAO_NO_KEYCHAIN=1` | 不使用系统钥匙串/密钥环，仅用 0600 文件 |
| `FUYAO_CAPTURE_CMD` | 自定义截图命令，用 `{out}` 占位输出文件路径（Linux 无现成工具时） |
| `FUYAO_FORCE_X=1` | 让 Linux 后端按 X11 处理 |
| `FUYAO_TTS_TEXT` / `FUYAO_TTS_VOICE` | 语音播报的文本与音色（后端进程用） |

### 本地接口（控制台使用）

`GET /api/state` `GET /api/events`（SSE） `GET /api/frame` `GET /api/logs` `GET /api/tasks` ·
`GET /api/history` `GET /api/history/<run_id>` `GET /api/screenshots` `GET /api/screenshots/<name>` ·
`POST /api/run` `POST /api/stop` `POST /api/confirm` `POST /api/config` `POST /api/key` `POST /api/ping` ·
`POST /api/check` `POST /api/models` `POST /api/panic` `POST /api/history/export` `POST /api/history/clear` ·
`POST /api/voice/stt` `POST /api/voice/speak` `POST /api/voice/stop` `POST /api/demo/reset` `POST /api/shutdown`

---

## 命令语法（模型输出 & `parse` 调试）

一行一条命令，英文动词 + 中文别名均可；模型偶尔输出的 Markdown 代码围栏、列表符号、JSON 行也能容错。

| 命令 | 中文别名示例 | 作用 |
| --- | --- | --- |
| `click x y [left\|right\|middle]` | `点击 100 200`、`右击 100 200` | 点击截图像素坐标 |
| `double x y` | `双击 100 200` | 双击 |
| `move x y` | `移动 100 200`、`悬停` | 移动鼠标 |
| `drag x1 y1 x2 y2` | `拖拽 10 10 200 200` | 拖拽 |
| `scroll x y dx dy [向上\|向下…]` | `滚动 640 360 0 400` | 滚动（正数向下/向右，中文方向会纠正符号） |
| `type "文本"` | `输入 "你好，世界。"`、`打字` | 剪贴板粘贴输入，保留中文标点 |
| `press ctrl+c` | `按下 ⌘⇧T`、`快捷键`、`按键` | 快捷键（支持 `⌘⇧⌥⌃`、`回车`、`esc` 等中文键名） |
| `open "微信"` / `open "https://…"` | `打开微信` | 打开应用（按系统名）或网址 |
| `wait 800` / `wait 2秒` | `等待 1秒` | 等待（毫秒，自动封顶） |
| `say "…"` | `说 "…"`、`回复`、`播报` | 向用户说话（可选 TTS 播报） |
| `point x y "说明"` | `指向 100 200 "登录按钮"` | 在屏幕上指向某处并标注 |
| `note "…"` | `记下 "…"`、`记录` | 记录一条笔记到日志 |
| `done "总结"` | `完成 "已发送"`、`结束` | 声明任务结束 |

不在语法内的自然语言（模型的解释性文字）会被忽略，不会被执行。

---

## 数据目录

默认 `~/.fuyao/`（可用 `FUYAO_HOME` 修改）：

```text
~/.fuyao/
├── config.json      # 配置（永不含密钥）
├── secrets.json     # 仅在系统密钥存储不可用时的回退，权限 0600
├── secrets/         # Windows DPAPI 加密的密钥文件
├── logs/            # 运行日志（JSONL，4MB 自动轮转，已脱敏）
├── tasks.jsonl      # 任务历史（可关闭，已脱敏）
├── exports/         # 任务历史导出的 JSON
└── cache/shots/     # 截图留存（仅在开启时，按数量轮转，权限 0600）
```

---

## 目录结构

```text
fuyao-cn/
├── .github/               # CI 工作流、Issue 模板
├── fuyao/                 # 核心包（仅标准库）
│   ├── __main__.py        # python3 -m fuyao 入口
│   ├── cli.py             # serve / demo / doctor / run / ping / models / history / panic / parse
│   ├── server.py          # 本地 HTTP 服务、SSE、接口与安全响应头
│   ├── brain.py           # 代理循环：截图 → 提示词 → 流式命令 → 执行 → 历史
│   ├── commands.py        # 命令语法解析、CommandStream、中文即时指令
│   ├── safety.py          # 本地安全网关与风险评估
│   ├── act.py             # 三平台输入后端（macOS CGEvent / Windows Win32 / Linux XTest·ydotool）
│   ├── capture.py         # 三平台截图后端、多屏几何、变化检测与区域裁剪
│   ├── hotkey.py          # 全局 Esc 连按两次急停（跨平台轮询，无驱动）
│   ├── history.py         # 任务历史 JSONL：记录、搜索、统计、导出、清空
│   ├── ocr.py             # 可选本地 Tesseract OCR（关闭视觉时的文字兜底）
│   ├── watchdog.py        # 鼠标接管检测（看门狗）
│   ├── providers.py       # 模型供应商与 OpenAI 兼容协议、流式 SSE、模型列表、重试
│   ├── proxy.py           # 纯标准库 HTTP / SOCKS5(SOCKS5H) 代理客户端（RFC 1928/1929）
│   ├── voice.py           # 本地 TTS（音色缓存、可停止）与可选 STT 转发
│   ├── config.py          # 配置合并校验、密钥存储
│   ├── demo.py            # 离线模拟桌面、演示模型、演示执行器
│   ├── types.py           # 数据结构与坐标换算
│   ├── util.py            # 路径、日志脱敏、原子写、命令执行
│   ├── win_capture.ps1    # Windows 截图脚本
│   └── web/               # 本地控制台（HTML/CSS/JS，无外部资源）
├── tests/                 # 156 项 unittest（离线）
├── docs/                  # architecture / china-adaptation / security / manual，assets/ 控制台截图
├── config/config.example.json
├── scripts/install.sh     # 可选：注册 fuyao 命令与桌面入口（Linux）
├── scripts/publish_github.sh  # 一键初始化仓库并推送到 GitHub
├── start.sh / start.command / start.bat
├── packaging/build_zip.py # 打包并自检
├── pyproject.toml
├── README.md · FEATURES.md · CONTRIBUTING.md · SECURITY.md · LICENSE · CHANGELOG.md
```

---

## 安装与权限

**通用**：安装 Python 3.8+ 即可直接运行，无需 pip 安装。国产系统上通常已自带 `python3`；
若没有，可用系统包管理器安装（如 `sudo apt install python3`）。

- **macOS**：系统设置 → 隐私与安全性 → 屏幕录制（勾选终端/扶摇启动方式）；
  辅助功能（勾选终端；要输入到其他应用还需「输入监控」）。修改后需**完全退出并重开终端**。
- **Windows**：默认权限即可；若目标程序以管理员运行，请右键 `start.bat` → 以管理员身份运行。
  截图使用系统自带 PowerShell，无需额外安装。
- **Linux / 国产系统**：
  - X11：截图需 `scrot`（或 ImageMagick `import` / `gnome-screenshot`），剪贴板需 `xclip` 或 `xsel`；
  - Wayland：截图需 `grim`，输入需 `ydotool`（并运行 `ydotoold`）；国产系统若输入不可用，建议在登录界面选择 X11 会话；
  - 都没有时可设置 `FUYAO_CAPTURE_CMD` 指定系统截图命令。
- **语音（可选）**：TTS 使用系统本地引擎（macOS `say`、Windows SAPI、Linux `spd-say`/`espeak-ng`）。
  STT 默认不启用；在「设置 → 语音」填写 OpenAI 兼容的转写接口地址与模型（如本机 FunASR / whisper.cpp 服务），
  浏览器点麦克风录音后会把音频发到该地址，**未配置时音频不会离开本机**。

可运行 `scripts/install.sh` 在 `~/.local/bin` 创建 `fuyao` 命令（Linux 还会安装桌面菜单项）。

---

## 开发与测试

```bash
python3 -m py_compile fuyao/*.py
python3 -m unittest discover -s tests -v        # 156 项测试，全部离线
python3 -m fuyao demo                           # 终端演示
python3 packaging/build_zip.py                  # 重新打包 dist/fuyao-cn-v1.0.0.zip
```

测试覆盖：命令解析与中文标点保留、流式命令、坐标映射（Retina、副屏偏移）、安全裁决（硬拒绝/确认/指导/演练/屏蔽应用/会话升级）、
配置校验与密钥不回显、日志脱敏、演示桌面渲染与转义、离线演示完整任务、服务端接口（Host/Origin 防护、目录穿越拦截、密钥往返、确认失效、停止）、
供应商端点归一化与模型列表、重试与取消、变化检测截图（区域/轮转/纯色保守判定）、任务历史（记录/搜索/统计/导出/清空/脱敏）、
OCR 可用性、全局热键、语音停止、新增配置字段与主循环用量累计、访问令牌全流程（头/查询参数/换 Cookie 重定向/Cookie 访问 API 与 SSE）、
历史导出唯一文件名、历史开关关闭不落盘、受控慢任务并发 409、超限请求体 413、
SOCKS5 代理握手（无认证/用户名密码/失败路径）、STT 代理与 HTTP 状态码（400/502）、语音音色缓存、
外观与语音配置校验、控制台 DOM 契约（JS 引用的元素全部存在、id 唯一、无外部资源加载）、品牌引流信息与打包必需文件。

---

## 已知边界

- **看屏幕依赖视觉模型**：多数纯文本对话模型不支持图像输入；关闭视觉开关后模型知道看不到屏幕，只适合文字类任务或指导模式。
- **坐标精度依赖模型**：不同视觉模型对坐标的估计精度差异较大，建议先用「演练」观察标注点，再使用「陪驾」。
- **不绕过系统安全机制**：不能操作受系统保护的安全输入框、锁屏、UAC 提权窗口等；这是有意的设计。
- **Wayland 输入**：`ydotool` 需要守护进程与相应权限配置，体验不如 X11 顺滑。
- **国产系统兼容性**：代码针对 UOS / Kylin / openKylin / Deepin 做了发行版识别与 X11/Wayland 适配，
  但未在所有固件与版本上逐一实机验证；如遇问题请先跑 `doctor` 并把输出（已脱敏）用于排查。

---

## 上传到 GitHub（一键）

本目录就是可直接入库的仓库根目录（已含 `.gitignore`、`.github/`、社区文件与 CI）：

```bash
# 方式一：已安装 gh CLI（会自动创建仓库并推送）
./scripts/publish_github.sh fuyao-cn --public

# 方式二：手动
git init -b main
git add -A && git commit -m "feat: 扶摇 FuYao v1.0.0 国产桌面语音智能体"
git remote add origin https://github.com/<你的用户名>/fuyao-cn.git
git push -u origin main

# 方式三：GitHub 网页上传
# 新建仓库 → Add file → Upload files → 解压后的 fuyao-cn/ 全部内容拖入 → Commit
```

说明：

- `.gitignore` 已忽略 `dist/`、`*.zip`、`config.json`、`secrets.json`、`tasks.jsonl`、`logs/`，**不会误传密钥或运行数据**；
- 发布压缩包请用 GitHub Release 上传 `dist/fuyao-cn-v1.0.0.zip` 与 `SHA256SUMS`（或 `git add -f dist/fuyao-cn-v1.0.0.zip`）；
- README 顶部 CI 徽章与 `pyproject.toml` 的仓库地址已指向 `yaxwell/fuyao-cn`（fork 或改名后请换成你的用户名）；
- 建议仓库 Topics：`desktop-agent` `voice-assistant` `screen-agent` `chinese` `uiautomation` `llm` `python` `skydive-alternative`。

---

## 关注我们

- 官网：<https://jishangtech.com>
- 微信公众号：**技赏科技JsTech**（微信搜索关注，回复「扶摇」获取最新版本、部署案例与国产化适配动态）

## 致谢与许可

- 产品概念参考 OpenAI Skydive；工程结构参考 [freefall](https://github.com/walidboulanouar/freefall)（MIT）。
- 本项目以 **MIT License** 发布，详见 [LICENSE](LICENSE)。
- 扶摇是独立开源项目，不代表、也不隶属于 OpenAI、任何模型供应商或操作系统厂商。
