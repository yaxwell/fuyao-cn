# 架构设计

本文说明扶摇的内部结构、一次任务的完整链路、关键数据结构与降级策略。
目标读者是想二次开发、审计或移植的工程师。

## 1. 设计目标

1. **模型只做规划，不做裁决**：大模型输出受限的命令行语法，所有危险判定在本机完成。
2. **零第三方依赖**：只用 Python 标准库与操作系统自带工具，避免在国产芯片/国产系统上被预编译轮子卡住。
3. **可离线验证**：内置模拟桌面与演示模型，测试与演示不读真实屏幕、不联网、不需要密钥。
4. **失败可解释**：截图、输入、模型、权限任一环节失败时，界面给出具体原因与修复命令，而不是静默失败。
5. **默认安全**：默认演练模式；高风险动作强制确认；紧急停止随时可用。

非目标：不追求像素级 UI 自动化（如控件树/无障碍 API）、不做云端多租户、不绕过系统安全机制。

## 2. 总览

```text
┌──────────────────────────── 本地控制台（浏览器） ────────────────────────────┐
│  index.html / style.css / app.js  ·  SSE 事件流  ·  确认弹窗  ·  设置中心      │
└───────────────────────────────────┬──────────────────────────────────────────┘
                                    │ HTTP / SSE（仅 127.0.0.1）
┌───────────────────────────────────▼──────────────────────────────────────────┐
│ fuyao/server.py   ThreadingHTTPServer                                        │
│  Host/Origin 校验 · 可选令牌 · 静态文件 · /api/* · Hub 广播 · 任务线程        │
└───────────────────────────────────┬──────────────────────────────────────────┘
                                    │
┌───────────────────────────────────▼──────────────────────────────────────────┐
│ fuyao/brain.py   Brain（代理循环）                                            │
│  capture → prompt → provider.chat(stream) → CommandStream → safety → act     │
│  ↑ 每轮回看屏幕，直到 done / 最大步数 / 停止 / 看门狗暂停                     │
└──────┬───────────────┬───────────────────┬───────────────────┬───────────────┘
       │               │                   │                   │
┌──────▼─────┐  ┌──────▼──────┐  ┌─────────▼────────┐  ┌───────▼──────────┐
│ capture.py │  │ providers.py│  │ commands.py      │  │ safety.py        │
│ 三平台截图 │  │ OpenAI 兼容 │  │ 语法/流式/即时   │  │ 本地裁决         │
│ 多屏几何   │  │ SSE 流式    │  │ 中文别名         │  │ 风险分级         │
└──────┬─────┘  └─────────────┘  └──────────────────┘  └───────┬──────────┘
       │                                                        │
┌──────▼─────┐  ┌─────────────┐  ┌──────────────────┐  ┌───────▼──────────┐
│ types.py   │  │ voice.py    │  │ watchdog.py      │  │ act.py           │
│ Frame 坐标 │  │ TTS/STT     │  │ 鼠标接管检测     │  │ macOS/Win/Linux  │
│ 换算       │  │             │  │                  │  │ 输入后端         │
└────────────┘  └─────────────┘  └──────────────────┘  └──────────────────┘
```

## 3. 模块职责

| 模块 | 职责 | 关键点 |
| --- | --- | --- |
| `cli.py` | 子命令 `serve/demo/doctor/run/ping/models/history/panic/parse` | 所有入口只依赖标准库；`doctor` 输出可复制的修复建议 |
| `server.py` | 本地 HTTP 服务、SSE、任务线程、确认队列、权限自检、急停 | 只绑定回环地址；Host/Origin 校验；路径规范化；CSP |
| `brain.py` | 代理循环、提示词、历史、事件、确认、看门狗、用量统计 | 每轮按变化截图；流式命令；`done` 终止；暂停即停 |
| `commands.py` | 命令行语法、中文别名、`CommandStream`、`parse_instant` | 容错围栏/列表/JSON；文本命令保留全角标点 |
| `safety.py` | 硬拒绝、确认、模式语义、风险分类、规则摘要 | 纯函数式判定；配置与上下文名单合并 |
| `act.py` | 三平台鼠标键盘、打开应用/网址、剪贴板 | 坐标换算后执行；输入走剪贴板；无 shell |
| `capture.py` | 三平台截图、多屏枚举、缩放、区域裁剪、变化检测、留存轮转 | 标准库优先；失败时返回 SVG 占位与修复说明 |
| `history.py` | 任务历史 JSONL：记录、搜索、统计、详情、导出、清空 | 入库前脱敏；权限 0600；演示不落盘 |
| `hotkey.py` | 全局 Esc 连按两次急停 | 只读按键状态轮询，不装驱动、不拦截按键；无权限时明确不可用 |
| `ocr.py` | 可选本地 Tesseract OCR | 仅在关闭视觉时使用；未安装时明确提示，不伪造结果 |
| `watchdog.py` | 轮询鼠标位置，检测用户接管 | 只读光标位置；不装驱动、不记录键盘 |
| `providers.py` | 供应商预设、OpenAI 兼容请求、SSE 解析、模型列表、重试 | 视觉开关；端点归一化；代理（委托 `proxy.py`）；错误脱敏 |
| `proxy.py` | 纯标准库代理：HTTP 代理走 urllib，SOCKS5/SOCKS5H 自实现（RFC 1928/1929，支持用户名密码） | 空代理沿用系统环境；`https://` 代理明确拒绝；配置错误不重试 |
| `voice.py` | 本地 TTS、可选 STT 转发、播报进程管理 | 未配置 STT 时明确报错，不外发音频；STT 复用模型代理；`kind` 区分 400/502；可停止播报；音色列表进程内缓存 |
| `config.py` | 配置合并/校验、密钥存储、公开视图 | 密钥不落 `config.json`；回退文件 0600；补丁字段白名单 |
| `types.py` | `DisplayInfo/Frame/Command/ActionResult/LogEntry` | `Frame.to_screen()` 统一坐标换算 |
| `demo.py` | 模拟桌面、演示模型、演示执行器 | SVG 渲染；热点命中；状态机 |
| `util.py` | 路径、原子写、日志轮转、脱敏、命令执行 | 不拼接 shell；GB18030 解码兜底 |

## 4. 一次任务的时序

```text
用户输入任务
  │
  ├─ parse_instant() 命中？──是──▶ 直接生成 1 条命令（不调模型）
  │
  ▼ 否
Brain.run_task()
  ├─ 初始化：模式、步数上限、停止事件、确认队列、看门狗、run_id
  ├─ 循环 step = 1..max_steps
  │    ├─ capture(force=False) → Frame（变化门控：没变化就等一会儿再截）
  │    │     └─ 连续两轮无变化 → 暂停任务，避免空转烧钱
  │    ├─ 广播 frame 事件（控制台显示截图）
  │    ├─ 构造提示词（系统规则 + 模式 + 任务 + 本机信息 + 最近历史）
  │    │     └─ 视觉关闭时：说明看不到屏幕 +（可选）本地 OCR 文字
  │    ├─ provider.chat(stream=True)
  │    │     └─ 每个增量 → CommandStream.feed() → command 事件
  │    ├─ flush() 得到本轮命令；累计本轮 usage
  │    ├─ 逐条：safety.evaluate() → allow / confirm / deny
  │    │     ├─ confirm → 控制台弹窗（可配置倒计时）→ 允许/拒绝
  │    │     ├─ allow   → Executor.execute()（演练模式只记录）
  │    │     └─ deny    → 记录风险日志，跳过
  │    ├─ 若执行了 done → 结束
  │    └─ 更新历史（只保留最近 8 轮）
  └─ 收尾：看门狗停止、状态广播、任务历史落盘（含 run_id/用量）
```

关键点：

- **每轮重新截图，但先做变化检测**：截图先压成 32×32 灰度指纹，与上一帧比较；
  无实质变化时短暂等待后重截，连续两轮无变化则暂停任务。纯色画面或无法解码时按「有变化」处理，宁可多花一次调用也不漏掉锁屏、弹窗。
- **流式显示**：命令在模型输出过程中就出现在控制台，用户能提前看到它准备做什么。
- **逐条裁决**：不是「整轮允许/拒绝」，而是每条命令单独过网关；`say/point` 等只读命令永远放行。
- **暂停语义**：看门狗触发或用户停止后，当前命令执行完即停，不再发起下一轮模型请求；
  全局 Esc 连按两次或 `/api/panic` 会立即设置停止事件、清空待确认、停止 TTS 并切回演练模式。

## 5. 命令语法与流式解析

### 5.1 语法

```text
click   x y [left|right|middle]
double  x y
move    x y
drag    x1 y1 x2 y2
scroll  x y dx dy [向上|向下|向左|向右]
type    "文本"
press   ctrl+shift+t
open    "应用名或网址"
wait    800 | 2秒
say     "对用户说的话"
point   x y "标注文字"
note    "笔记"
done    "总结"
```

- 坐标一律是**截图像素**，不是屏幕点。
- `type` 的文本支持 `\"`、`\n` 转义；中文引号 `「」『』“”''` 也识别。
- `press` 支持 `⌘⇧⌥⌃` 与中文键名（`回车`、`退格`、`方向键` 等），统一归一化为小写组合。
- 文本类动词（`type/say/note/done/open/press`）走原始参数路径，避免 NFKC 把中文全角标点折成半角。

### 5.2 `CommandStream`

模型输出是流式的，可能跨 chunk 断行，也可能包着 Markdown 围栏或列表符号。`CommandStream`：

1. 累积 buffer，按 `\n` 切行；
2. 去掉代码围栏、列表前缀、`步骤N：` 等噪声；
3. 每行尝试 `parse_line`；失败则记录到 `errors`，不中断流；
4. 支持一行 JSON（`{"action":"click","x":10,"y":20}`）容错；
5. `flush()` 处理最后没有换行的半行。

### 5.3 `parse_instant`

短句中文即时指令在调用模型前拦截，降低延迟与费用：

- 长度 ≤ 40 字；
- 不含逗号/分号/句号与「并、然后、接着、之后、再、同时、并且」等连接词；
- 命中「打开 X」「点击 x y」「向上/下/左/右滚动」「回到桌面」「全屏」等模式。

这样「打开设置并切换语音播报」不会被误判成 `open "设置并切换语音播报"`，而是交给模型分步规划。

## 6. 坐标换算

截图可能被缩放到 `max_edge`（默认 1280），显示器可能是 Retina 或副屏。`Frame` 保存：

- `width/height`：截图实际像素；
- `display`：所属显示器的 `origin_x/origin_y`（点）、`width_pt/height_pt`（点）、`scale`。

换算：

```python
fx = x / frame.width
fy = y / frame.height
screen_x = display.origin_x + fx * display.width_pt
screen_y = display.origin_y + fy * display.height_pt
```

即「先归一化到 0..1，再映射到显示器点坐标」。这同时处理了：

- 截图缩放（1280 宽 vs 2880 物理像素）；
- Retina 2x（点 vs 像素）；
- 多显示器原点（副屏可能在主屏左侧，`origin_x` 为负）；
- Windows 每屏 DPI 不同（由截图脚本返回的显示器矩形换算）。

## 7. 安全网关判定顺序

```text
1. 只读/展示命令（say/done/note/wait/point） → 永远 allow
2. 硬拒绝（危险文本、伪协议、超长输入、屏蔽应用） → deny
3. 指导模式下的变更类命令 → deny
4. 演练模式 → allow（标记 would_confirm，不执行）
5. 强制确认（发送/删除/支付/认证/换行/敏感快捷键/陪驾模式/风险升级） → confirm
6. 其余 → allow
```

风险分类 `classify_risk()` 按 `payment > auth > delete > system > send > privacy` 取最高级；
任务文本与命令文本都会参与分类，因此「帮我退款」这种任务级风险会升级整轮操作。

## 8. 看门狗

`PointerWatcher` 以 180ms 间隔轮询光标位置：

- `expect(x, y)`：执行点击/拖拽前告诉看门狗「接下来光标会到这里」；
- 位置偏离预期超过阈值（默认 24px）且不在宽限期内 → 判定为用户接管；
- 触发后设置 `paused` 事件，Brain 在当前命令后停止；
- 只读光标坐标，不安装驱动、不监听键盘、不注入进程。

Wayland 下无法可靠读取全局光标位置时，看门狗自动禁用（不阻塞任务）。

## 9. 模型供应商

所有供应商统一走 OpenAI 兼容的 `/chat/completions`：

```json
{
  "model": "…",
  "messages": [{"role": "user", "content": [
    {"type": "text", "text": "…"},
    {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,…"}}
  ]}],
  "temperature": 0.1,
  "max_tokens": 900,
  "stream": true
}
```

- 非流式时一次性返回；流式时逐行解析 `data: {...}` 与 `[DONE]`；
- `_endpoint()` 负责把叶子路径拼到 `base_url`，无论 base 是否已带 `/v1` 都只出现一次版本段；
- `provider.vision=False` 时不发送图片，并在提示词中说明模型看不到屏幕；有 Tesseract 时附带本地 OCR 文字；
- `list_models()` 调用 `/models`，返回排序后的模型 ID，供控制台「列出」按钮使用；
- 408/409/425/429/5xx 按指数退避重试（默认 2 次），流式读取中可通过 `cancel_check` 立即中止；
- `last_usage` 汇总本轮 token 用量，Brain 跨轮累计后写入结果与任务历史；
- 代理（`provider.proxy`）：`http://` 由 urllib 处理，`socks5://` / `socks5h://` 由 `proxy.py` 的纯标准库 SOCKS5 客户端（RFC 1928 / RFC 1929）完成握手与转发，支持用户名密码认证；只影响模型与 STT 请求，不影响本地服务；`https://` 代理明确报错；
- 错误统一包装为 `ProviderError`，日志与界面只显示脱敏后的信息；
- 演示供应商 `DemoProvider` 不联网，按任务关键词返回脚本化命令。

## 10. 本地服务与事件

- `ThreadingHTTPServer`，每个请求独立线程；任务在单独线程中跑，SSE 连接由 `Hub` 广播。
- 事件类型：`log`、`frame`、`state`、`confirm`、`reply`、`command`、`run_end`、`panic`、`done`。
- 确认：服务端生成 `PendingConfirm`，超时秒数来自 `agent.confirm_timeout`；前端 `/api/confirm` 回传允许/拒绝；超时按拒绝处理。
- 任务历史：`GET /api/history`（支持 `limit`/`q`）、`GET /api/history/<run_id>`、
  `POST /api/history/export`（写入 `~/.fuyao/exports/`）、`POST /api/history/clear`。
- 截图留存：`GET /api/screenshots` 列出、`GET /api/screenshots/<name>` 读取；文件名做穿越校验。
- 急停：`POST /api/panic` 设置停止事件、取消确认、停止 TTS、切回演练并广播 `panic`；全局热键与 CLI 复用同一逻辑。
- 模型列表：`POST /api/models` 调用当前供应商 `/models`。
- 语音：`POST /api/voice/speak`、`POST /api/voice/stop`、`POST /api/voice/stt`。
- 配置补丁：只接受 `config.PATCH_FIELDS` 白名单内的字段，未知字段丢弃；代理与 `base_url` 校验协议。
- 静态资源：只允许 `fuyao/web/` 下的文件，`realpath` 必须位于该目录内；禁止 `..` 与绝对路径。
- 安全响应头：CSP（禁止外部资源）、`X-Content-Type-Options: nosniff`、`Referrer-Policy: no-referrer`、`X-Frame-Options: DENY`。
- `Host` 必须是 `127.0.0.1`、`localhost` 或显式配置的地址；`Origin` 若存在也必须同源，防止 DNS 重绑定与跨站请求。
- 可选访问令牌 `FUYAO_TOKEN`：脚本用 `X-Fuyao-Token` 头或 `?token=`；浏览器首次访问 `/?token=…` 校验通过后 302 到去掉令牌的地址并下发 `HttpOnly; SameSite=Strict` Cookie，后续 `fetch`/`POST`/SSE 自动携带；启动时打印并打开带令牌地址。
- 任务历史写入受 `agent.task_history` 控制（关闭或演示模式不落盘）；`POST /api/history/export` 文件名带时间戳与随机后缀，连续导出不会互相覆盖。

## 11. 离线演示

`demo.py` 提供：

- `DemoState`：模拟桌面的窗口、搜索框、设置面板、消息应用、滚动位置；
- `render_svg()`：1280×720 SVG，含中文字体栈与热点区域；
- `DemoCapturer`：返回 SVG 字节，`mime=image/svg+xml`；
- `DemoProvider`：按任务关键词返回多步命令（搜索/设置/发消息/滚动/闲聊）；
- `DemoExecutor`：把命令作用到 `DemoState`，并返回与真实执行器相同结构的结果。

因此演示不是「假动画」，而是真的走完解析、安全网关、执行与日志链路，只是执行器换成了内存状态。

## 12. 失败与降级

| 失败点 | 行为 |
| --- | --- |
| 截图工具缺失/无权限 | 返回 SVG 占位帧，`meta.dummy=True`；日志给出平台相关修复命令；任务可继续（模型会看到占位说明） |
| 屏幕无变化 | 短暂等待重截；连续两轮无变化则暂停并说明原因，避免空转与重复计费 |
| 模型无视觉能力 | 不发送图片；提示词说明看不到屏幕；有 Tesseract 时附带本地 OCR 文字；建议指导模式 |
| 模型网络错误 | 可重试错误自动退避重试；最终失败则本轮终止，日志脱敏显示原因 |
| 命令解析失败 | 记录 `errors`，跳过该行，继续后续命令 |
| 确认超时 | 视为拒绝，任务继续或结束（按上下文） |
| 看门狗不可用（Wayland） | 自动禁用，不影响任务 |
| 全局热键不可用（无输入监控权限） | 状态显示「不可用」；控制台急停与 `fuyao panic` 仍有效 |
| 密钥存储不可用 | 回退 0600 文件；界面显示实际存储方式 |
| 端口占用 | 从配置端口向后寻找最多 20 个可用端口 |

## 13. 测试策略

- **纯函数优先**：解析、安全、坐标、配置、脱敏都可离线单测，不依赖 GUI。
- **演示链路集成测试**：`Brain(demo=True)` 跑完整任务，验证截图→命令→执行→完成。
- **服务端集成测试**：启动真实 `ThreadingHTTPServer`，验证路由、SSE、Host/Origin 防护、目录穿越、密钥往返、确认失效、急停、历史与截图接口。
- **供应商与截图测试**：本地 HTTP 桩验证 `/models`、重试与取消；纯 Python PNG 编码器验证变化检测、区域裁剪与留存轮转。
- **前端语法检查**：`node --check fuyao/web/app.js`（开发期；运行时不依赖 Node）。
- **令牌与并发回归**：独立启动带 `FUYAO_TOKEN` 的真实服务，覆盖 401、请求头/查询参数、302 换 Cookie、SSE 与重定向去令牌；受控慢任务验证第二次 `/api/run` 返回 409；连续导出文件名唯一。
- 当前共 **156 项** unittest，全部离线；打包脚本会再次解压并跑测试与演示，确保交付物可运行。
