# 更新日志

## 1.0.0 — 2026-12-25（国产化发布迭代）

在首个公开版基础上完成「国产版 Skydive」的完整交付：全量功能补齐、真实 SOCKS5 代理、外观可调、
品牌引流与 GitHub 一键上传工程化。

### 新增

- **真实 SOCKS5 代理**（`fuyao/proxy.py`）：纯标准库实现 RFC 1928 / RFC 1929，支持 `socks5://`、`socks5h://` 与
  `socks5://用户:密码@主机:端口` 用户名密码认证；模型请求（非流式/流式/模型列表/连接测试）与语音识别请求共用；
  `https://` 代理明确报错而非静默失败；SOCKS5 握手由内置 `http.client` 子类完成，空代理仍沿用系统环境变量。
- **外观设置真实生效**：新增「设置 → 外观」页签，主题（跟随系统/浅色/深色）与字号（标准/大号 112%/特大 125%）
  保存后立即写入 `ui.theme` / `ui.font_size` 并生效，刷新后保持；替代此前仅存在于 localStorage 的隐藏行为。
- **语音面板补全**：播报音色可直接从系统中文音色下拉选择（`voice.tts_voice`，音色枚举进程内缓存，`/api/state` 不再每次拉起 `say -v ?`）；
  新增「识别密钥环境变量」输入（`voice.stt_key_env`，只填变量名，密钥仍在环境变量或系统钥匙串里）。
- **隐私面板补全**：新增「记录任务历史」开关（`agent.task_history`），关闭后 Brain 不再写 `tasks.jsonl`。
- **STT 接口语义化**：`POST /api/voice/stt` 按结果返回 HTTP 状态码——未配置/空音频/过长 400，上游失败 502，成功 200；
  响应体保留 `kind` 字段；语音识别贯穿 `provider.proxy`（含 SOCKS5）。
- **品牌与引流**：控制台页脚与「说明」页新增官网 <https://jishangtech.com> 与微信公众号「技赏科技JsTech」；
  新增 **[FEATURES.md](FEATURES.md)** 功能与亮点完整介绍（含界面预览图）、`docs/assets/` 控制台浅色/深色截图；
  README、`__init__.py`、`pyproject.toml` 均写入官网与公众号。
- **GitHub 一键上传**：`.github/workflows/ci.yml`（Ubuntu/macOS/Windows × Python 3.8–3.12 矩阵 + 前端语法 + 打包产物）、
  Issue 模板与 PR 模板、`CONTRIBUTING.md`、`SECURITY.md`、`.gitattributes`、`scripts/publish_github.sh`（`gh repo create` 一键建仓推送，
  无 gh 时给出命令）、README「上传到 GitHub」章节。
- **打包强化**：`packaging/build_zip.py` 现在会把 `.github/` 打进压缩包，打包前校验 19 个必需文件，
  解压后校验无运行数据/无字节码缓存/必需文件齐全/README 与 FEATURES 含官网与公众号，并在有 Node 时执行 `node --check`。

### 修复与优化

- **`/api/state` 降耗**：移除每次请求先构建又丢弃的演示大脑；配合音色缓存，轮询开销显著下降。
- **HTTP 方法语义**：`DELETE` / `PUT` / `PATCH` / `OPTIONS` 统一返回 `405` JSON + `Allow: GET, HEAD, POST`（此前落到
  `BaseHTTPRequestHandler` 默认的 501 HTML 页），未知 API 继续返回 JSON `404`。
- **配置校验补全**：`validate_config` 现在校验 `ui.theme/font_size/language/onboarding_done`、`agent.task_history/voice_reply`、
  `voice.tts/stt_*`（URL 仅允许 http/https、环境变量名仅允许合法标识符、语言白名单），`provider.proxy` 仅接受 `http://` / `socks5://` / `socks5h://`。
- **代理校验收紧**：服务端白名单与配置层同步拒绝 `https://` 代理（标准库无法与 HTTPS 代理明文握手），避免"能填不能用"。
- **STT 代理**：修复此前 STT 请求完全不读 `provider.proxy` 的问题；`_post_json/_get_json/_stream` 让 `ProviderError` 直通，
  代理地址写错立即报「代理地址配置有误」而不是无意义重试。
- **安全网关清理**：去掉 `_confirm_reason` 中恒为真的 `_RISK_WORDS["delete"]` 条件，改为模块级 `_DELETE_TASK_WORDS` 常量。
- **移动端顶栏溢出**：修复 390px 宽度下「紧急停止」按钮溢出导致页面横向滚动的问题（`.top-right` 换行 + 隐藏平台胶囊）。
- **文档一致性**：手册更正「任务进行中切换模式会在下一步生效」为「请先停止再切换」（与前端阻塞一致）；
  更正代理说明为真实支持的协议；补充外观页签、音色/识别密钥环境变量/任务历史开关；架构文档补 `proxy.py`；安全文档指向 `SECURITY.md`。

### 测试

- 新增 `tests/test_branding_ui.py`（28 项）：SOCKS5 握手（无认证/用户名密码/失败/经代理 POST）、代理配置校验、
  STT 成功/上游失败/代理/超长输入、`/api/voice/stt` 400/200/502 状态码、HTTP 方法 405 + `Allow`、音色缓存与 `force` 刷新、配置校验与白名单、
  前端 DOM 契约（JS 引用元素全部存在、id 唯一、新控件齐全、无外部资源加载）、品牌引流信息、GitHub 文件齐备、打包输入清单。
- 全量 **156 项** unittest 离线通过（含发布后新增的 1 项 Windows 路径回归测试）；Playwright 真实浏览器验证控制台：演示任务、八个页签、主题/字号即时生效并写入配置、刷新保持、
  零外部网络请求、零控制台错误、手机宽度无横向溢出。
- 盲测：解压 ZIP 到全新目录后重跑 HTTP 盲测（70 项）、令牌盲测（21 项）、新增功能盲测（37 项）、Playwright 浏览器验证（17 项）
  与 CLI 子命令（version/demo/doctor/parse/ping/history/run），全部通过。

### 发布后 CI 修复（2026-12-26）

- **Windows 中文应用匹配**：`_find_desktop_entry` 读取 `XDG_DATA_DIRS` 时改为按 `os.pathsep` 切分（POSIX 为 `:`、Windows 为 `;`），
  修复 Windows 下盘符路径（`C:\...`）被冒号截断、`微信` 等中文 `.desktop` 条目匹配不到的问题；
  新增回归测试 `test_desktop_entry_xdg_dirs_split_uses_pathsep`（现共 156 项）。
- **超大请求体 413 测试去抖动**：改为读取到连接关闭（HTTP/1.0 响应后服务端会关闭连接），不再假设单次 `recv` 能同时拿到响应头与响应体。
- **可执行位与 CI 矩阵**：补齐 `start.sh` / `start.command` / `scripts/install.sh` / `scripts/publish_github.sh` 可执行权限；
  Ubuntu 22.04 (Py3.8) / Ubuntu latest (Py3.10、3.12) / macOS 3.12 / Windows 3.12 与前端语法检查六项全部通过（156 项离线测试）。

---

## 1.0.0 — 2026-12-21

首个公开版本「扶摇 FuYao」。

### 新增

- **桌面代理主链路**：截图 → 多模态提示词 → 流式命令解析 → 本地安全网关 → 执行 → 回看屏幕 → 直到 `done` 或达到最大步数。
- **三平台输入后端**：macOS CGEvent（`ctypes`）、Windows Win32 `SendInput`/`mouse_event`/`keybd_event` 与 Unicode 剪贴板、Linux XTest 与 Wayland `ydotool`。
- **三平台截图后端**：macOS `screencapture` + CoreGraphics 显示器几何、Windows 内置 `win_capture.ps1`（DPI 感知）、Linux `grim`/`scrot`/`import`/`gnome-screenshot`/自定义命令；失败时生成带修复说明的占位帧。
- **命令语法与流式解析**：`click/double/move/drag/scroll/type/press/open/wait/say/point/note/done` 及中文别名；`CommandStream` 容错围栏/列表/JSON；短句中文即时指令 `parse_instant`。
- **安全网关**：硬拒绝危险命令、强制确认（发送/删除/支付/认证/换行输入/敏感快捷键）、会话风险升级、指导与演练语义、屏蔽应用、本地裁决。
- **四种模式**：演练 / 指导 / 陪驾 / 自动；Esc 两次紧急停止并回到演练。
- **看门狗**：鼠标接管检测，在当前命令后暂停并交出控制权。
- **14 个模型供应商预设**：DeepSeek、豆包、通义千问、Kimi、智谱、百川、文心、混元、星火、OpenAI、Ollama、LM Studio、自定义与离线演示；流式 SSE 与视觉开关。
- **本地语音**：系统 TTS 播报；可选 OpenAI 兼容 STT 转发，未配置时不外发音频。
- **密钥与隐私**：macOS 钥匙串 / Linux `secret-tool` / Windows DPAPI，回退 0600 文件；配置与接口不回显密钥；日志脱敏；无遥测、不存截图。
- **本地控制台**：中文优先、明暗主题、离线字体栈、屏幕预览标注、确认倒计时、权限自检、设置中心、SSE 实时日志。
- **本地服务加固**：仅回环地址、Host/Origin 校验、目录穿越防护、CSP 等安全头、可选访问令牌。
- **离线演示**：SVG 模拟桌面、演示模型、演示执行器，覆盖搜索/设置/发消息/滚动等任务。
- **国产适配**：发行版识别、X11/Wayland 处理、剪贴板中文输入、国产芯片纯 Python 运行、离线字体栈。
- **交付物**：README、四份文档、启动脚本（`start.sh` / `start.command` / `start.bat`）、安装脚本、示例配置、离线测试（现 156 项）、打包脚本。

### 增强（发布前迭代）

- **按变化截图**：32×32 灰度指纹比较，屏幕无变化时跳过本轮模型调用；连续两轮无变化自动暂停；纯色/不可解码时保守视为有变化。
- **区域截图与格式选择**：`capture.region`、JPEG/PNG/WEBP、质量与最大边长可调；裁剪后显示器几何同步收窄，坐标仍准确。
- **多显示器与留存**：可选择截图显示器；开启保存时按 `privacy.keep_shots` 轮转，文件权限 0600。
- **模型供应商增强**：修复 `base_url` 已含 `/v1` 时重复拼接；校正文心/混元/星火等国产端点；`/models` 模型列表；408/409/425/429/5xx 退避重试；流式取消；token 用量统计；HTTP/SOCKS 代理。
- **任务历史**：`history.py` + 控制台「历史」页 + `fuyao history`，支持记录、搜索、统计、详情、导出、清空，入库前脱敏。
- **全局急停**：`hotkey.py` 跨平台轮询 Esc 连按两次（macOS/Windows/Linux，无驱动、不拦截按键）；无权限时明确显示不可用；`/api/panic`、`fuyao panic` 与控制台按钮复用同一逻辑，急停同时停止 TTS 并切回演练。
- **本地 OCR 兜底**：关闭视觉输入且装有 Tesseract 时读取屏幕文字（优先中文），仅在本机识别。
- **语音控制**：TTS 进程登记表，支持「停止播报」与「试听」。
- **主循环**：变化门控、OCR 兜底、请求取消、跨轮用量累计、`run_id` 与历史落盘。
- **控制台**：新增「捕捉」「历史」页签，模型列表、确认倒计时改为服务端配置、截图留存浏览、热键状态、代理与确认超时设置；修复模式切换中的逗号表达式错误。
- **CLI**：新增 `models` / `history` / `panic`，`doctor` 增加热键、OCR、截图留存检查。
- **服务端**：新增 `/api/models`、`/api/panic`、`/api/history*`、`/api/screenshots*`、`/api/voice/stop`，配置补丁改为字段白名单。
- **脱敏加强**：新增 `sk-` / `ghp_` / `xoxb-` 等常见密钥前缀识别。
- **测试**：新增 44 项回归测试（供应商端点/重试/取消、变化检测、历史、OCR、配置、主循环用量、服务端新接口、热键即时生效、令牌全流程、导出唯一名、并发 409、历史开关、超限请求体 413），总数 83 → 127；同时修复 HTTPError 未关闭的资源泄漏。
- **热键配置即时生效**：在控制台关闭/调整急停热键后立即停用或重启监听，无需重启服务；`enabled=false` 时也会正确停掉已有监听。
- **访问令牌全流程（盲测修复）**：设置 `FUYAO_TOKEN` 后浏览器用 `?token=…` 打开即换取 HttpOnly + SameSite=Strict Cookie 并 302 重定向去掉地址栏令牌，后续 fetch/POST/SSE 自动携带；仍支持 `X-Fuyao-Token` 请求头与查询参数（供脚本/CLI）。启动时打印并自动打开带令牌的地址；未带令牌打开控制台会提示如何进入。
- **历史导出不覆盖**：同一秒内多次导出改为「时间戳 + 随机后缀」，不再互相覆盖。
- **历史开关真正生效**：`agent.task_history=false`（设置 → 隐私 → 任务历史）现在会让 Brain 跳过写 `tasks.jsonl`，此前该开关只存在于配置中。
- **并发保护回归**：新增受控慢任务测试，确认任务运行期间第二次 `/api/run` 返回 409。
- **超限请求体正确返回 413（盲测修复）**：JSON 接口（2MB）与音频接口（20MB）请求体超限时此前会落入 500「服务内部错误」，现统一返回 413 与中文错误信息。

### 修复（开发期自检）

- `SafetyGate` 现在真正合并配置中的屏蔽应用名单与上下文名单。
- 供应商选「内置演示」时强制使用模拟桌面，避免演示坐标点击真实屏幕。
- 密钥保存接口按指定供应商返回状态，不再误报为 `demo`。
- 视觉开关现在真正决定是否发送截图（关闭时提示模型看不到屏幕）。
- 文本类命令保留中文全角标点与中文引号；「打开设置并切换语音播报」不再被误判为即时指令。
- 去掉重复的「开始任务」日志与重复的 `say` 事件；非流式模型回复也会被送入命令流解析。
- 发现并修复 `providers.py` 漏导入 `Callable` 的类型标注问题。
- 看门狗：修复 Windows 分支局部 `import ctypes` 遮蔽导致光标读取失败，以及 `stop()` 后无法再次启动。
- `doctor`：修复语音播报行格式化参数错误导致的崩溃，总分与未通过项改为动态统计。
- macOS 滚轮：修正 `CGEventCreateScrollWheelEvent` 的变参 `argtypes`，滚轮不再抛 ctypes 异常。
- Linux / 国产系统：补上缺失的 `import ctypes.util`（此前会导致 X11 后端初始化失败）；`open` 支持按中文应用名匹配 `.desktop` 并用 `gtk-launch`/`gio launch` 启动；滚轮 `dx`/`dy` 为 0 时不再误滚；无剪贴板工具时正确键入大写字母并拒绝会打错的符号。
- Windows：为 64 位句柄与指针参数补全 ctypes `argtypes/restype`；剪贴板写入失败时释放内存并检查 `OpenClipboard`；修正滚轮上下方向；补齐 `cmd/win/super/meta` 等键别名与扩展键标志；`open` 优先 `os.startfile` 与开始菜单中文快捷方式，拒绝把含 cmd 元字符的目标交给 `cmd /c start`。
- 执行器：`drag` 两端坐标都做截图范围校验，越界时在注入任何事件前拒绝。
- 新增 3 项回归测试（中文 `.desktop` 匹配、Windows 组合键别名、拖动越界拦截），测试总数 73 项。
