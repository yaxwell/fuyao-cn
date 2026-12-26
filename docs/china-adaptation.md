# 国产适配清单

本清单按「系统 → 芯片 → 依赖 → 权限 → 输入法 → 字体 → 模型 → 语音 → 显示 → 路径 → 离线 → 安全」逐项说明
扶摇在国产环境中的适配方式、验证方法与已知边界。

## 1. 操作系统与芯片矩阵

| 系统 | 版本建议 | 架构 | 截图 | 输入 | 状态 |
| --- | --- | --- | --- | --- | --- |
| 统信 UOS 桌面版 | 20 / 21 / 1070 | x86_64、ARM64、LoongArch | X11：scrot/import；Wayland：grim | X11：XTest + xclip；Wayland：ydotool | 适配，建议 X11 会话 |
| 深度 Deepin | 20 / 23 | x86_64、ARM64 | 同上 | 同上 | 适配 |
| 银河麒麟 Kylin V10 | 桌面版/服务器版 | x86_64、ARM64、LoongArch | 同上 | 同上 | 适配 |
| 开放麒麟 openKylin | 1.0 / 2.0 | x86_64、ARM64、RISC-V | 同上 | 同上 | 适配（RISC-V 需自行确认 Python） |
| Ubuntu / Debian | 20.04+ | 全架构 | 同上 | 同上 | 适配 |
| Windows | 10 / 11 | x64、ARM64 | 内置 PowerShell | Win32 API | 适配 |
| macOS | 11+ | Apple Silicon、Intel | screencapture | CGEvent | 适配 |

识别逻辑：`fuyao/util.py` 读取 `/etc/os-release` 的 `NAME/PRETTY_NAME/ID`，
在控制台标题栏与 `doctor` 输出中显示发行版；不依赖 `lsb_release`。

> 纯 Python 标准库实现意味着**不需要为 LoongArch/ARM64 准备 wheel**；
> 只要系统有 Python 3.8+，代码即可运行。真正的平台差异只在截图工具与输入后端。

## 2. 运行时依赖

| 平台 | 必需 | 可选（按功能） |
| --- | --- | --- |
| 全部 | Python 3.8+ | — |
| macOS | 系统自带 `screencapture`、`say`、`pbcopy` | `sips`（缩放，系统自带） |
| Windows | 系统自带 PowerShell 5.1+ | — |
| Linux X11 | Python 3.8+ | `scrot` 或 `imagemagick` 或 `gnome-screenshot`；`xclip` 或 `xsel` |
| Linux Wayland | `grim` | `ydotool` + `ydotoold`；`wl-copy`（剪贴板） |
| 语音播报 | — | `spd-say`（speech-dispatcher）或 `espeak-ng` |
| 语音识别 | — | 任意 OpenAI 兼容 ASR 服务（本机 FunASR / whisper.cpp / 云端） |

安装示例（Debian/Ubuntu/UOS/Deepin/麒麟）：

```bash
sudo apt install python3 scrot xclip          # X11 基础
sudo apt install grim ydotool                 # Wayland（可选）
sudo apt install speech-dispatcher            # 语音播报（可选）
```

> 不同发行版的包名可能略有差异（如 `imagemagick` 提供 `import`）。
> 扶摇会依次探测多个后端，缺失时在 `doctor` 与控制台给出具体安装建议。

## 3. 权限

| 平台 | 权限 | 授予方式 | 验证 |
| --- | --- | --- | --- |
| macOS | 屏幕录制 | 系统设置 → 隐私与安全性 → 屏幕录制 → 勾选终端/启动器 | `python3 -m fuyao doctor` |
| macOS | 辅助功能 | 系统设置 → 隐私与安全性 → 辅助功能 → 勾选终端 | `doctor` 会调用 `AXIsProcessTrusted` |
| macOS | 输入监控（向其他应用输入时） | 系统设置 → 隐私与安全性 → 输入监控 | 实际输入测试 |
| Windows | 普通用户 | 默认 | `doctor` |
| Windows | 管理员（仅目标程序提权时） | 右键 `start.bat` → 以管理员身份运行 | 实际点击测试 |
| Linux X11 | 当前会话访问 | 默认 | `doctor` |
| Linux Wayland | `ydotool` 守护进程与 `/dev/uinput` 权限 | 按发行版配置 udev/组 | `ydotool` 测试 |

> 修改 macOS 权限后必须**完全退出并重新打开终端**，否则旧进程仍持有旧权限。

## 4. 中文输入法

扶摇输入文本时**不逐字符模拟键码**，而是：

1. 把文本写入系统剪贴板（macOS `pbcopy`、Windows `CF_UNICODETEXT`、Linux `xclip/xsel/wl-copy`）；
2. 发送粘贴快捷键（`cmd+v` / `ctrl+v`）；
3. 恢复原剪贴板内容（可用时）。

优点：

- 搜狗、微软拼音、微信输入法、五笔、双拼等都不会把中文拆成拼音；
- 中文全角标点、书名号、省略号、Emoji 原样保留；
- 不受键盘布局（US/中文）影响；
- 长文本一次粘贴，速度快。

边界：

- 某些安全输入框（银行、密码框）会禁止粘贴，这是系统/应用的安全设计，扶摇不会绕过；
- 极少数应用只接受逐键输入（如部分游戏），此时 `type` 可能无效，可改用 `press` 组合键或人工操作。

## 5. 中文字体与界面

控制台使用离线字体栈，不加载任何 Web Font：

```css
font-family: "PingFang SC", "HarmonyOS Sans SC", "MiSans",
             "Source Han Sans SC", "Noto Sans CJK SC",
             "Microsoft YaHei", "WenQuanYi Micro Hei", sans-serif;
```

- macOS：PingFang SC；
- Windows：微软雅黑；
- HarmonyOS / 鸿蒙生态：HarmonyOS Sans SC；
- 小米 / 统信 / 麒麟：MiSans、Source Han Sans SC、Noto Sans CJK SC；
- 老旧环境：文泉驿微米黑兜底。

界面所有文案为中文；时间、文件大小、错误信息也用中文表述。深色/浅色主题默认跟随系统 `prefers-color-scheme`，也可在「设置 → 外观」手动切换，并支持标准 / 大号 / 特大字号。

## 6. 国产大模型

| 供应商 | 接入方式 | 视觉 | 备注 |
| --- | --- | --- | --- |
| DeepSeek | OpenAI 兼容 | 取决于模型 | 默认 `deepseek-chat`；看屏幕需选视觉模型 |
| 豆包（火山方舟） | OpenAI 兼容 | 取决于模型 | 模型名填推理接入点 `ep-xxx` |
| 通义千问（DashScope） | OpenAI 兼容模式 | `qwen-vl-*` | 默认 `qwen-turbo` |
| Kimi（Moonshot） | OpenAI 兼容 | 取决于模型 | 长文本强 |
| 智谱 GLM | v4 接口 | `glm-4v-*` | 默认 `glm-4` |
| 百川 | OpenAI 兼容 | 取决于模型 | 以控制台为准 |
| 文心 ERNIE | 千帆兼容地址 | 取决于模型 | 地址/模型以千帆控制台为准 |
| 腾讯混元 | 兼容接口 | 取决于模型 | 以实际开通接口为准 |
| 讯飞星火 | 兼容接口 | 取决于模型 | 以实际开通接口为准 |
| Ollama | 本地 OpenAI 兼容 | `qwen2.5vl` 等 | 数据不出本机 |
| LM Studio | 本地 OpenAI 兼容 | 已下载的视觉模型 | 默认 1234 端口 |
| 自定义 | 任意 OpenAI 兼容 | 自定 | 私有化网关/中转 |

配置建议：

- 只做文字任务：任选文本模型，关闭「视觉输入」；
- 需要看屏幕：选明确支持图像输入的模型（`*-vl`、`*-vision`、`glm-4v` 等）；
- 内网/涉密环境：Ollama + 本地视觉模型，或私有化 OpenAI 兼容网关；
- 网络受限：在「设置 → 模型」改 `base_url` 为可达地址。

## 7. 语音

- **TTS（播报）**：macOS `say`（中文音色）、Windows SAPI、Linux `spd-say`/`espeak-ng`。
  默认只在用户开启「语音播报」或模型输出 `say` 且配置开启时使用；失败不影响文字界面。
- **STT（识别）**：默认关闭。配置 `voice.stt_url`（OpenAI 兼容 `/audio/transcriptions`）与模型后，
  浏览器录音 → 本地服务转发 → 返回文字填入任务框。
  推荐本机部署 FunASR、whisper.cpp server、vosk 等，避免音频出网。
- **隐私**：未配置 STT 时，点击麦克风会明确提示「尚未配置语音识别」，不会偷偷上传。

## 8. 显示：高分屏、多屏、缩放

- 截图返回实际像素尺寸与所属显示器几何；`Frame.to_screen()` 先归一化再映射到显示器点坐标。
- macOS Retina：`scale=2`，点坐标与像素坐标分离。
- Windows 每屏 DPI：截图脚本返回物理像素与显示器矩形，换算时按比例映射。
- 多显示器：支持副屏原点为负（主屏左侧/上方）；截图默认主屏，可在配置 `capture.display` 指定索引。
- 截图缩放：`capture.max_edge` 默认 1280，降低模型 token 与带宽；坐标换算不受影响。

## 9. Wayland

| 能力 | Wayland 方案 | 说明 |
| --- | --- | --- |
| 截图 | `grim` | 需要 compositor 支持 `wlr-screencopy`；GNOME/KDE 新版通常可用 |
| 鼠标键盘 | `ydotool` | 需要 `ydotoold` 守护进程与 `/dev/uinput` 权限 |
| 剪贴板 | `wl-copy` / `wl-paste` | 输入中文用 |
| 光标位置 | 多数环境不可读 | 看门狗自动禁用 |

检测：`WAYLAND_DISPLAY` 存在且 `XDG_SESSION_TYPE=wayland` 时按 Wayland 处理；
可用 `FUYAO_FORCE_X=1` 强制按 X11（XWayland 场景）。

> 国产系统若在 Wayland 下输入无效，最稳妥的做法是在登录界面选择「X11 会话」；
> 扶摇会在体检与控制台明确提示当前会话类型。

## 10. 中文路径与编码

- 数据目录默认 `~/.fuyao`，支持中文用户名（如 `/home/张三/.fuyao`）。
- 所有文件操作使用 `os.path`/`pathlib`，不拼接 shell 字符串。
- Windows 外部命令输出按 `utf-8-sig → utf-16-le → gb18030 → latin-1` 依次尝试解码，
  避免中文系统 PowerShell 输出乱码。
- 日志 JSON 使用 `ensure_ascii=False`，中文直接可读；写入采用临时文件 + 原子替换。
- 截图临时文件使用系统临时目录，文件名 ASCII，避免某些工具对中文路径支持不佳。

## 11. 离线能力

| 场景 | 是否需要网络 |
| --- | --- |
| 内置演示（`demo` 供应商） | 否 |
| 本地模型（Ollama / LM Studio） | 否（模型已下载） |
| 云端国产模型 | 是（仅模型 API） |
| 控制台静态资源 | 否（全部本地，无 CDN/Web Font） |
| 语音播报 | 否（系统本地引擎） |
| 语音识别 | 取决于配置；本机 ASR 则否 |

离线自检：

```bash
python3 -m fuyao demo          # 全链路离线
python3 -m unittest discover -s tests   # 155 项离线测试
```

## 12. 安全与合规取向

- 本地裁决，模型无法关闭安全规则；
- 最小权限：不申请管理员/root，不安装驱动；
- 密钥：系统钥匙串/密钥环/DPAPI，回退 0600 文件；接口不回显；
- 日志脱敏；默认不保存截图；默认无遥测；
- 本地服务只监听回环地址，校验 Host/Origin，可选令牌；
- 高风险动作强制确认，紧急停止随时可用。

> 本清单描述的是工程实现，不构成任何合规认证结论。在金融、医疗、政务等场景部署前，
> 请按所在单位的安全规范进行评审与渗透测试。

## 13. 验收清单（建议逐项勾选）

```text
[ ] python3 --version ≥ 3.8
[ ] python3 -m fuyao doctor          截图/输入/权限/模型全部通过（可选能力除外）
[ ] python3 -m fuyao demo            三个演示任务全部完成
[ ] python3 -m unittest discover -s tests   155 项通过
[ ] 控制台可打开，明暗主题正常，中文字体正常
[ ] 演练模式：标注点位置与实际控件一致
[ ] 陪驾模式：确认弹窗、倒计时、拒绝生效
[ ] 自动模式：发送/删除类动作仍弹确认
[ ] Esc 两次或 fuyao panic：任务停止并切回演练
[ ] 断开网络：演示与本地模型仍可用；云端模型给出清晰错误
[ ] 中文用户名/中文目录：配置、日志、截图临时文件正常
[ ] 多显示器/高分屏：点击位置准确
[ ] 关闭视觉开关：不再发送截图，模型提示看不到屏幕
[ ] 屏幕无变化：等待后跳过本轮，连续两轮暂停并提示
[ ] 任务历史：记录、搜索、导出、清空正常且内容已脱敏
```

## 14. 已知未验证项

- 未在全部国产固件、桌面环境版本上实机验证；UOS/麒麟的不同版本对 Wayland/截图工具支持差异较大。
- RISC-V 平台需自行确认 Python 3.8+ 与 `grim`/`ydotool` 可用性。
- 部分国产浏览器（基于 Chromium 的旧版本）对 SSE/MediaRecorder 支持不一，建议使用系统自带新版浏览器。
- 云模型的接口地址与模型名会随平台调整，以各厂商控制台为准。
