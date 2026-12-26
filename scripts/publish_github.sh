#!/usr/bin/env bash
# 扶摇 FuYao · 一键把当前目录发布到 GitHub
#
# 用法：
#   ./scripts/publish_github.sh [仓库名] [--public|--private] [--org 组织名] [--push-only]
#
# 说明：
#   - 优先使用 GitHub CLI（gh）；没装 gh 时会初始化本地仓库并打印手动推送命令；
#   - 不会提交 config.json / secrets.json / tasks.jsonl / 日志 / 密钥（.gitignore 已忽略）；
#   - ZIP 交付物被 .gitignore 忽略，建议在 GitHub Release 页上传 dist/fuyao-cn-v1.0.0.zip。
set -euo pipefail

REPO_NAME="fuyao-cn"
VISIBILITY="--public"
ORG=""
PUSH_ONLY=0

while [ $# -gt 0 ]; do
  case "$1" in
    --public) VISIBILITY="--public" ;;
    --private) VISIBILITY="--private" ;;
    --org) ORG="${2:-}"; shift ;;
    --push-only) PUSH_ONLY=1 ;;
    -h|--help)
      sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
      exit 0 ;;
    -*) echo "未知参数：$1（--help 查看用法）" >&2; exit 2 ;;
    *) REPO_NAME="$1" ;;
  esac
  shift
done

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if ! command -v git >/dev/null 2>&1; then
  echo "✗ 未找到 git，请先安装 Git。" >&2
  exit 1
fi

# 1) 防呆：确认没有把运行数据放进仓库
for f in config.json secrets.json tasks.jsonl; do
  if [ -f "$f" ] && ! git check-ignore -q "$f" 2>/dev/null; then
    echo "✗ 发现 $f 且未被 .gitignore 忽略，已中止，避免泄漏本机数据。" >&2
    exit 1
  fi
done

# 2) 初始化仓库
if [ ! -d .git ]; then
  git init -b main >/dev/null 2>&1 || git init >/dev/null
  git symbolic-ref HEAD refs/heads/main
  echo "✓ 已初始化本地仓库（main 分支）"
else
  echo "✓ 已是 git 仓库"
fi

# 3) 配置身份（缺省时给一个仅本仓库生效的占位身份，不污染全局配置）
if ! git config user.email >/dev/null 2>&1; then
  git config user.email "fuyao@localhost"
  git config user.name "FuYao Builder"
  echo "· 未检测到 git 身份，已为本仓库设置占位作者（可随后自行修改）"
fi

# 4) 提交
git add -A
if git diff --cached --quiet; then
  echo "· 没有新的改动需要提交"
else
  git commit -m "feat: 扶摇 FuYao v1.0.0 国产桌面语音智能体" >/dev/null
  echo "✓ 已提交：$(git log -1 --format='%h %s')"
fi

# 5) 推送到 GitHub
if [ "$PUSH_ONLY" = "1" ]; then
  git push -u origin main
  echo "✓ 已推送"
  exit 0
fi

if ! command -v gh >/dev/null 2>&1; then
  echo ""
  echo "未检测到 GitHub CLI（gh）。本地仓库已就绪，请手动执行："
  echo "  git remote add origin https://github.com/<你的用户名>/$REPO_NAME.git"
  echo "  git push -u origin main"
  echo "或安装 gh 后重新运行本脚本： https://cli.github.com/"
  exit 0
fi

if ! gh auth status >/dev/null 2>&1; then
  echo "· gh 尚未登录，正在执行 gh auth login …"
  gh auth login
fi

FULL_NAME="$REPO_NAME"
if [ -n "$ORG" ]; then
  FULL_NAME="$ORG/$REPO_NAME"
fi

if git remote get-url origin >/dev/null 2>&1; then
  git push -u origin main
  echo "✓ 已推送到现有远端 origin"
else
  gh repo create "$FULL_NAME" "$VISIBILITY" --source=. --remote=origin --description "扶摇 FuYao：国产桌面语音智能体（语音 + 屏幕，中文优先，零第三方依赖）" --push
  echo "✓ 已创建并推送：$(gh repo view "$FULL_NAME" --json url -q .url 2>/dev/null || echo "$FULL_NAME")"
fi

cat <<'TIP'

下一步（可选）：
  · 到 GitHub 仓库 Settings → Topics 添加：desktop-agent voice-assistant screen-agent chinese uiautomation llm
  · 到 Releases → Draft a new release，上传 dist/fuyao-cn-v1.0.0.zip 与 dist/SHA256SUMS
  · 徽章与 pyproject.toml 仓库地址已指向 yaxwell/fuyao-cn；建在其他用户名/组织下时请一并替换
  · 官网 https://jishangtech.com · 公众号 技赏科技JsTech
TIP
