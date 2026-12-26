#!/usr/bin/env bash
# =============================================================================
# 91Token 自动签到 · 启动包装脚本（1Panel 计划任务 / 系统 crontab 用）
# =============================================================================
# 作用：
#   1. 自动定位 python3（1Panel 的 cron 环境 PATH 很窄，直接写 python3 常失败）
#   2. 自动检查 Pillow / playwright，缺失时尝试安装（装不上就明确报错，不静默失败）
#   3. 切到脚本所在目录，保证 token 缓存写在固定位置
#   4. 支持用环境变量覆盖一切配置
#
# 用法：
#   chmod +x run.sh
#   TOKEN91_ACCOUNTS="邮箱----密码" ./run.sh
#
# 1Panel 计划任务里脚本内容直接写：
#   /opt/scripts/91token/run.sh
#   （账号密码通过计划任务的环境变量注入，或直接 export 在这一行前面）
# =============================================================================

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PY_SCRIPT="$SCRIPT_DIR/checkin.py"

log() { echo "[$(date '+%Y-%m-%d %H:%M:%S')] [run.sh] $*"; }

# --- 1) 定位 python3 ---------------------------------------------------------
find_python() {
    local c
    for c in "${TOKEN91_PYTHON:-}" \
             "$(command -v python3 2>/dev/null)" \
             /usr/bin/python3 \
             /usr/local/bin/python3 \
             /opt/pyvenv/bin/python3 \
             "$(command -v python 2>/dev/null)"; do
        if [ -n "${c:-}" ] && [ -x "$c" ]; then
            echo "$c"
            return 0
        fi
    done
    return 1
}

PY="$(find_python)" || {
    log "错误：找不到 python3。请先安装 Python3，或设置 TOKEN91_PYTHON 指向解释器绝对路径"
    exit 2
}
log "使用解释器：$PY ($("$PY" -V 2>&1))"

# --- 2) 检查脚本存在 ---------------------------------------------------------
if [ ! -f "$PY_SCRIPT" ]; then
    log "错误：找不到签到脚本 $PY_SCRIPT"
    log "请确认本脚本与签到脚本放在同一目录"
    exit 2
fi

# --- 3) 检查 Pillow，缺失则尝试安装 ------------------------------------------
if ! "$PY" -c "import PIL" >/dev/null 2>&1; then
    log "未检测到 Pillow，尝试安装..."
    INSTALLED=0
    for cmd in "$PY -m pip install --quiet Pillow" \
               "$PY -m pip install --quiet --break-system-packages Pillow" \
               "$PY -m pip install --quiet -i https://pypi.tuna.tsinghua.edu.cn/simple Pillow"; do
        if $cmd >/dev/null 2>&1 && "$PY" -c "import PIL" >/dev/null 2>&1; then
            INSTALLED=1
            break
        fi
    done
    if [ "$INSTALLED" -ne 1 ]; then
        log "错误：Pillow 安装失败。请手动执行："
        log "  $PY -m pip install Pillow"
        log "  （国内网络可加 -i https://pypi.tuna.tsinghua.edu.cn/simple）"
        exit 2
    fi
    log "Pillow 安装完成"
fi

# --- 4) 检查 playwright（阿里云验证码需要）----------------------------------
if ! "$PY" -c "import playwright" >/dev/null 2>&1; then
    log "未检测到 playwright，尝试安装..."
    INSTALLED=0
    for cmd in "$PY -m pip install --quiet playwright" \
               "$PY -m pip install --quiet --break-system-packages playwright" \
               "$PY -m pip install --quiet -i https://pypi.tuna.tsinghua.edu.cn/simple playwright"; do
        if $cmd >/dev/null 2>&1 && "$PY" -c "import playwright" >/dev/null 2>&1; then
            INSTALLED=1
            break
        fi
    done
    if [ "$INSTALLED" -ne 1 ]; then
        log "错误：playwright 安装失败。请手动执行："
        log "  $PY -m pip install playwright"
        exit 2
    fi
    log "playwright 安装完成"
fi

# 若系统未安装浏览器，且未指定 TOKEN91_CHROME_PATH，则下载 chromium
if [ -z "${TOKEN91_CHROME_PATH:-}" ] && \
   [ ! -f "/usr/bin/chromium" ] && [ ! -f "/usr/bin/google-chrome" ] && \
   [ ! -f "/usr/bin/google-chrome-stable" ] && \
   [ ! -f "/c/Program Files/Google/Chrome/Application/chrome.exe" ]; then
    if ! "$PY" -c "from playwright.sync_api import sync_playwright; p=sync_playwright().start(); p.chromium.launch(headless=True); p.stop()" >/dev/null 2>&1; then
        log "未检测到可用浏览器，尝试安装 playwright chromium..."
        "$PY" -m playwright install chromium --with-deps >/dev/null 2>&1 || \
        "$PY" -m playwright install chromium >/dev/null 2>&1 || \
        log "警告：chromium 自动安装失败，请手动执行 $PY -m playwright install chromium --with-deps"
    fi
fi

# --- 5) 切目录并执行 ---------------------------------------------------------
cd "$SCRIPT_DIR" || exit 2

"$PY" "$PY_SCRIPT"
CODE=$?

log "脚本退出码：$CODE"
exit $CODE
