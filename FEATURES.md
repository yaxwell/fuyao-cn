# 扶摇 FuYao · 功能与亮点完整介绍

> 说一句，它看着屏幕替你点。—— **国产桌面语音智能体**，中文优先、零第三方依赖、全平台可跑。

- 官网：<https://jishangtech.com>
- 微信公众号：**技赏科技JsTech**
- 版本：v1.0.0 · 许可证：MIT · 运行要求：Python 3.8+（仅标准库，无需 `pip install`）

---

## 1. 一句话认识扶摇

扶摇是一款运行在你本机的**桌面语音智能体**：你输入或说出任务（例如「搜索『扶摇』」「打开设置并切换语音播报」「发消息『你好，我是扶摇』」），
扶摇截取当前屏幕交给多模态大模型规划，把模型回复解析成一条条**可审计的桌面命令**
（点击、双击、拖拽、滚动、输入、快捷键、打开应用、等待、播报、指向、笔记、完成），
经**本地安全网关**逐条裁决后再用系统原生接口替你操作鼠标键盘，并把每一步实时显示在本地控制台里。

产品形态参考了 OpenAI 在 ChatGPT 桌面端展示的 **Skydive**（语音 + 屏幕的桌面代理），
工程思路参考了开源项目 **freefall**（MIT）的「命令行语法 + 安全网关 + 按变化截图 + 流式逐行执行」设计。
**本项目为独立实现，与上述项目无隶属或背书关系。**

## 2. 它是什么，不是什么

| 是 | 不是 |
| --- | --- |
| 本地运行、中文优先的桌面代理 | 云端托管服务，不需要把桌面权限交给任何厂商 |
| 模型只负责「看屏幕 + 写命令」，命令由本地安全网关把关 | 不是让模型直接控制你的鼠标键盘 |
| 默认演练模式，发送/删除/支付/认证等高风险动作必须人工确认 | 不会未经确认就替你发送、删除、支付 |
| 零第三方依赖、离线可演示、可测试、可审计的开源项目 | 不是 OpenAI 或任何公司的官方产品 |

## 3. 界面预览

| 浅色主题 | 深色主题 |
| --- | --- |
| ![控制台·浅色](docs/assets/console-light.png) | ![控制台·深色](docs/assets/console-dark.png) |

## 4. 核心亮点

### 4.1 看得见屏幕：三平台原生截图 + 变化门控 + 多屏/高分屏换算
- **macOS**：`screencapture` + CoreGraphics 读取显示器几何与 Retina 倍率。
- **Windows**：内置 PowerShell（`System.Drawing`，DPI 感知），无需安装任何工具。
- **Linux**：自动探测 `grim`（Wayland）/ `scrot` / `import` / `gnome-screenshot`，缺失时明确给出修复建议。
- **变化门控**：每帧压成 32×32 灰度指纹与上一帧比较，屏幕没变化就跳过本轮模型调用（省时、省钱）；
  纯色画面或无法可靠比较时一律按「有变化」处理，绝不漏掉小弹窗。
- **精细控制**：多显示器选择、区域截图（`x,y,w,h`）、JPEG/PNG/WEBP 与质量/长边上限。

### 4.2 动得了电脑：三平台原生输入 + 中文输入法友好
- 点击 / 双击 / 移动 / 拖拽 / 滚动 / 输入 / 快捷键 / 打开应用或网址 / 等待 / 播报 / 指向 / 笔记 / 完成。
- 坐标以**截图像素**表示，自动按显示器原点、缩放与 Retina 倍率换算成系统坐标。
- **中文输入法友好**：文本优先走剪贴板粘贴（`pbcopy` / Windows Unicode 剪贴板 / `xclip` / `wl-copy`），
  搜狗、系统拼音、五笔、微信输入法下中文、全角标点、Emoji 都能原样输入。

### 4.3 听得懂人话：命令行语法 + 中文即时指令
- 一行一条命令，英文动词与中文别名均可：`点击 100 200`、`右击 100 200`、`输入 "你好，世界。"`、`按下 ⌘⇧T`。
- 短句中文即时指令（「向上滚动」「打开微信」「右下角」）**不调模型**就能直接执行；`python3 -m fuyao parse "…"` 可调试解析。
- 兼容模型偶尔输出的 Markdown 代码围栏、列表符号与 JSON 行。

### 4.4 国产模型全家桶：14 个内置预设 + 任意 OpenAI 兼容接口
- 内置：DeepSeek、豆包（火山方舟）、通义千问（DashScope）、Kimi、智谱 GLM、百川、文心 ERNIE、腾讯混元、讯飞星火、
  OpenAI、本地 Ollama、本地 LM Studio、自定义兼容网关、不联网的内置演示。
- 支持从接口实时拉取模型列表（「列出」按钮）、流式输出与 token 用量累计、失败重试与退避、请求取消。
- **代理真实可用**：`http://` 与 `socks5://` / `socks5h://`（含 `socks5://用户:密码@主机:端口`）由内置纯标准库客户端完成握手；
  `https://` 代理不支持并明确报错，不会静默失败。

### 4.5 流式、可控、可中止
- 模型一边输出，控制台一边显示解析出的命令并逐条执行；一轮最多 `actions_per_turn` 条，全程最多 `max_steps` 轮。
- **紧急停止**：全局 **Esc 连按两次**（任何窗口都有效，可关闭/调窗口）、控制台「紧急停止」、`python3 -m fuyao panic` 三路急停，
  立即中止任务、停住正在朗读的语音并切回演练模式。
- **鼠标看门狗**：自动模式下检测到鼠标移动即让出控制权，不装驱动、不记录键盘。

### 4.6 本地安全网关：最终裁决权留在本机
- **硬拒绝**（模型改不了）：`sudo rm -rf /`、`mkfs`、写块设备、下载脚本管道给 shell、关机重启、格式化、`javascript:` 伪协议、超长输入、屏蔽应用内的一切操作。
- **强制确认**：发送/提交/删除/支付/密码验证码等词、含换行的输入、敏感快捷键（`cmd+q`、`ctrl+w` 等）、组合键回车、陪驾模式下的所有操作。
- **会话风险升级**：任务本身涉及支付、转账、删除、认证时，自动模式也把同类动作逐条升级为确认。
- **提示注入防护**：系统提示明确把屏幕文字当作不可信数据；模型只能输出受限命令语法，无法关闭网关或直接调用 shell；外部命令一律参数列表调用，不拼 shell 字符串。
- **屏蔽应用**：前台窗口命中名单时拒绝一切操作；**所有操作都需确认**可一键开启最严格模式。

### 4.7 四种模式，场景化选择
| 模式 | 标识 | 行为 | 适合 |
| --- | --- | --- | --- |
| 演练 | `dry_run` | 只规划、只展示将要点哪里，不真正操作 | 首次使用、验证模型是否看懂屏幕 |
| 指导 | `guide` | 只回答、只指向，不点击不输入 | 查资料、教步骤 |
| 陪驾 | `confirm` | 每次实际点击/输入/快捷键前都在控制台确认 | 重要文档、网银、后台系统 |
| 自动 | `auto` | 普通操作自动执行，发送/删除/支付等仍强制确认 | 日常熟练任务 |

### 4.8 中文优先的本地控制台
- 纯原生 HTML/CSS/JS，**无外部字体、脚本、CDN**，自带离线中文字体栈（PingFang SC → HarmonyOS Sans SC → MiSans → Source Han Sans → Noto CJK → 微软雅黑 → 文泉驿）。
- 七个功能页签 + 外观页：模型 / 捕捉 / 安全 / 语音 / 外观 / 隐私 / 历史 / 说明。
- **外观设置真实生效**：跟随系统 / 浅色 / 深色主题 + 标准 / 大号 / 特大字号（约 112% / 125%），保存后立即生效并写入本机配置。
- 屏幕预览叠加标注点与点击圈、确认弹窗倒计时、权限自检、截图留存浏览、任务历史搜索/详情/导出/清空、SSE 实时日志。

### 4.9 语音：本地 TTS + 可选任意 OpenAI 兼容 STT
- **播报**：macOS `say`、Windows SAPI、Linux `spd-say` / `espeak-ng`；可指定音色（如 `Tingting`），支持试听与**真正停止**正在朗读的进程。
- **识别**：在「设置 → 语音」填写任意 OpenAI 兼容 `/audio/transcriptions` 地址（本机 FunASR / whisper.cpp 或国产云端 ASR），
  持麦说话松手即转文字并填入任务框；可指定识别模型、语言与密钥环境变量名。**未配置时音频绝不离开本机。**
- STT 走与模型相同的代理配置；接口用 HTTP 状态码区分「未配置/输入为空」(400) 与「上游失败」(502)。

### 4.10 隐私与合规
- 截图只保存在内存，默认不落盘；开启「保存截图用于排查」后只写本机 `~/.fuyao/cache/shots`（0600），按张数轮转（5–500）。
- 密钥只存系统钥匙串（macOS Keychain / Linux Secret Service / Windows DPAPI），不可用时回退 0600 文件；**永不回显、不写日志、不写 config.json**。
- 日志与任务历史自动脱敏（`sk-…`、`ghp_…`、`xoxb-…`、`Bearer …`、`api_key=…`、`token=…` → `***`）；
  任务历史可一键关闭（`agent.task_history=false`）、搜索、导出、清空。
- **无遥测**、无统计上报、无外部 CDN；默认只监听 `127.0.0.1`，校验 `Host`/`Origin`，CSP 等安全响应头齐全。
- 可选 `FUYAO_TOKEN`：浏览器 `?token=…` 首次访问自动换 HttpOnly + SameSite=Strict Cookie 并 302 去掉地址栏令牌；脚本用 `X-Fuyao-Token` 头。

### 4.11 国产化适配
- 操作系统：macOS 11+、Windows 10/11、Linux X11/Wayland；识别统信 UOS、深度 Deepin、银河麒麟、开放麒麟 openKylin 等发行版。
- 芯片：Intel/AMD x86_64 与飞腾、鲲鹏、龙芯等 ARM/LoongArch 平台均只需 Python 3.8+，**无任何预编译二进制依赖**。
- 中文字体、中文输入法、中文语音、中文界面、中文错误信息、中文路径全链路适配；本地 OCR（可选 Tesseract）在关闭视觉时兜底。

### 4.12 GitHub 原生工程化
- 纯标准库、可离线运行的 **156 项 unittest**；GitHub Actions CI 在 Ubuntu / macOS / Windows × Python 3.8–3.12 上跑测试与离线演示。
- 附 `CONTRIBUTING.md`、`SECURITY.md`、Issue 模板、`.gitattributes` 与一键发布脚本 `scripts/publish_github.sh`。
- `packaging/build_zip.py` 打包后自动解压、校验可执行位、跑测试与演示，并输出 `SHA256SUMS`。

## 5. 30 秒上手

```bash
# 1. 解压后进入目录
cd fuyao-cn

# 2. 离线演示（不读真实屏幕、不需要密钥、不联网）
python3 -m fuyao demo

# 3. 启动本地控制台（默认 http://127.0.0.1:8765）
./start.sh                 # macOS / Linux；Windows 双击 start.bat

# 4. 体检
python3 -m fuyao doctor
```

首次启动默认是**内置演示供应商 + 演练模式**，可以直接点「开始任务」看它一步步操作模拟桌面。
接管真实屏幕请按顺序：在「设置 → 模型」选国产供应商并填密钥 → 点「权限自检」授权 → 先用演练/陪驾模式。

## 6. 命令行速查

```text
python3 -m fuyao serve   [--host H] [--port P] [--no-browser] [--demo]
python3 -m fuyao demo    [--task "…"]…
python3 -m fuyao doctor  [--ping] [--save-frame [文件]]
python3 -m fuyao run "任务" [--mode dry_run|guide|confirm|auto] [--demo] [--live]
python3 -m fuyao ping    [--provider ID] [--model NAME]
python3 -m fuyao models  [--provider ID]
python3 -m fuyao history [--limit N] [-q 关键字] [--export 文件] [--clear]
python3 -m fuyao panic   [--port P]
python3 -m fuyao parse   "点击 100 200"
python3 -m fuyao --version
```

## 7. 文档地图

| 文档 | 内容 |
| --- | --- |
| [README.md](README.md) | 项目总览、快速上手、供应商表、安全设计、目录结构 |
| [docs/manual.md](docs/manual.md) | 使用手册：启动、配置、四种模式、设置项、排错 |
| [docs/architecture.md](docs/architecture.md) | 架构与模块设计、事件流、数据流、测试策略 |
| [docs/security.md](docs/security.md) | 威胁模型、逐层防御、边界与部署建议 |
| [docs/china-adaptation.md](docs/china-adaptation.md) | 国产化适配清单与验收项 |
| [CHANGELOG.md](CHANGELOG.md) | 版本记录 |

## 8. 关注与反馈

- 官网：<https://jishangtech.com>
- 微信公众号：**技赏科技JsTech**（微信搜索或扫码关注，回复「扶摇」获取最新版本、部署案例与国产化适配动态）
- 问题反馈：在 GitHub 仓库提交 Issue（附系统、Python 版本、`doctor` 输出与复现步骤，已脱敏）；安全问题请按 [SECURITY.md](SECURITY.md) 私下报告。

---

以 **MIT License** 发布。扶摇是独立开源项目，不代表、也不隶属于 OpenAI、任何模型供应商或操作系统厂商。
