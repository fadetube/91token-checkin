#!/usr/bin/env python3
# -*- coding: utf-8 -*-
#依赖项:Pillow playwright
# 上一行是青龙面板的依赖声明，青龙会据此自动安装 Pillow 与 playwright，请勿删除或改动格式
"""
91Token 工厂 自动签到脚本（自动过滑块验证码）
================================================================
适用环境：青龙面板 / 1Panel 计划任务 / 任意 Linux+Python3 / Windows
依赖：Pillow（解码拼图图片）；站点启用阿里云验证码时还需要 playwright + Chrome/Chromium

站点：https://91token.com

原理说明
--------
该站基于 New-API 二次开发，签到流程为：
  1) POST /api/user/login                账号密码登录（需先过登录验证码）
  2) GET  /api/user/daily-reward?month=  查询当月签到状态
  3) 取签到验证码 token（阿里云 SDK 或自研拼图滑块）
  4) POST /api/user/daily-reward         header: X-Captcha-Token -> 完成签到

验证码自适应
------------
脚本从 /api/status 读取 captcha_provider，自动选择对应方案：
  - aliyun（当前站点）：使用 playwright 驱动真实浏览器执行阿里云验证码 SDK，
    模拟人类轨迹拖动条形滑块，通过回调钩子捕获服务端签发的 captcha token。
  - slider（旧版）：纯 HTTP 取题 + 图像差分求缺口 x 坐标，无需浏览器。
  - turnstile：需人工介入，脚本会明确报错。

阿里云模式首次部署需要在服务器安装浏览器：
  pip install playwright
  playwright install chromium --with-deps
若系统已有 Chrome/Edge，可通过 TOKEN91_CHROME_PATH 指定路径复用，无需再下载。

环境变量
--------
  TOKEN91_ACCOUNTS     多账号，每行一个，格式  账号----密码
                       也支持 账号:密码（以第一个冒号分割）
  TOKEN91_USERNAME     单账号：登录账号（邮箱）
  TOKEN91_PASSWORD     单账号：登录密码
  TOKEN91_ACCESS_TOKEN 可选，直接用已有 access token，跳过登录
  TOKEN91_API_BASE     可选，默认 https://91token.com
  TOKEN91_MAX_RETRY    可选，滑块/请求重试次数，默认 8
  TOKEN91_DELAY        可选，滑块提交前随机延迟秒数上限，默认 1.5（0 关闭）
  TOKEN91_STATE_FILE   可选，token 缓存文件路径，默认脚本同目录
  TOKEN91_NO_CACHE     设为 1 则不使用 token 缓存，每次都重新登录
  TOKEN91_CAPTCHA_PROVIDER  可选 auto/aliyun/slider，默认 auto
  TOKEN91_CHROME_PATH  可选，Chrome/Chromium/Edge 可执行文件路径
  TOKEN91_BROWSER_HEADLESS  可选，默认 1（无头）；桌面调试可设 0

推送通知（按需任选其一，不配则只打印日志）
------------------------------------------
  PUSH_PLUS_TOKEN                      PushPlus
  SERVERCHAN_KEY / SCKEY               Server酱
  BARK_URL 或 BARK_KEY                 Bark
  TG_BOT_TOKEN + TG_CHAT_ID            Telegram
  NOTIFY_WEBHOOK                       POST {"title","content"}
  GOTIFY_URL + GOTIFY_TOKEN            Gotify

作者备注
--------
- 同一个验证码 id 只能校验一次，失败必须重新取题，脚本已按此实现。
- 签到接口对已签到账号会返回“今日已签到”类提示，脚本视为成功。
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import math
import os
import random
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import http.cookiejar

# ----------------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------------

LOG_PREFIX = "[91token]"
START_TS = time.time()


def log(msg: str) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {LOG_PREFIX} {msg}", flush=True)


def warn(msg: str) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {LOG_PREFIX} [WARN] {msg}", flush=True)


def err(msg: str) -> None:
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {LOG_PREFIX} [ERROR] {msg}", flush=True)


def env(name: str, default: str = "") -> str:
    v = os.environ.get(name)
    return default if v is None or v.strip() == "" else v.strip()


def env_int(name: str, default: int) -> int:
    try:
        return int(env(name, str(default)))
    except (TypeError, ValueError):
        return default


def env_float(name: str, default: float) -> float:
    try:
        return float(env(name, str(default)))
    except (TypeError, ValueError):
        return default


UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


# ----------------------------------------------------------------------------
# HTTP 会话（标准库实现，零第三方依赖）
# ----------------------------------------------------------------------------

class HttpSession:
    """带 Cookie 的极简 HTTP 客户端。"""

    def __init__(self, base: str, timeout: float = 30.0):
        self.base = base.rstrip("/")
        self.timeout = timeout
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )
        self.headers = {
            "User-Agent": UA,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9",
            "Accept-Encoding": "identity",
            "Content-Type": "application/json",
            "Origin": self.base,
            "Referer": self.base + "/",
            "Cache-Control": "no-cache, no-store",
        }

    # -- cookie 序列化，便于 token 缓存复用会话 ------------------------------
    def dump_cookies(self) -> list:
        out = []
        for c in self.jar:
            out.append(
                {
                    "name": c.name,
                    "value": c.value,
                    "domain": c.domain,
                    "path": c.path,
                    "secure": c.secure,
                    "expires": c.expires,
                }
            )
        return out

    def load_cookies(self, items) -> None:
        if not isinstance(items, list):
            return
        for it in items:
            try:
                self.jar.set_cookie(
                    http.cookiejar.Cookie(
                        version=0,
                        name=it["name"],
                        value=it["value"],
                        port=None,
                        port_specified=False,
                        domain=it.get("domain") or "91token.com",
                        domain_specified=True,
                        domain_initial_dot=False,
                        path=it.get("path") or "/",
                        path_specified=True,
                        secure=bool(it.get("secure")),
                        expires=it.get("expires"),
                        discard=False,
                        comment=None,
                        comment_url=None,
                        rest={},
                        rfc2109=False,
                    )
                )
            except Exception:
                continue

    # -- 请求 --------------------------------------------------------------
    def request(
        self,
        method: str,
        path: str,
        body=None,
        params=None,
        extra_headers=None,
        timeout=None,
        retries: int = 3,
    ):
        url = self.base + path
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)

        headers = dict(self.headers)
        if extra_headers:
            for k, v in extra_headers.items():
                if v is None:
                    headers.pop(k, None)
                else:
                    headers[k] = v

        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
        elif method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
            data = b""

        last_exc = None
        for attempt in range(max(1, retries)):
            req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
            try:
                with self.opener.open(req, timeout=timeout or self.timeout) as resp:
                    raw = resp.read()
                    return self._parse(raw, resp.status)
            except urllib.error.HTTPError as e:
                try:
                    raw = e.read()
                except Exception:
                    raw = b""
                return self._parse(raw, e.code)
            except Exception as e:  # 网络抖动 / TLS 握手超时
                last_exc = e
                if attempt < retries - 1:
                    time.sleep(1.5 * (attempt + 1))
                    continue
        raise RuntimeError(f"网络请求失败: {method} {path} -> {last_exc}")

    @staticmethod
    def _parse(raw: bytes, status: int):
        text = ""
        try:
            text = raw.decode("utf-8", "replace")
        except Exception:
            pass
        try:
            return status, json.loads(text)
        except Exception:
            return status, {"success": False, "message": text[:300] or f"HTTP {status}"}

    def get(self, path, params=None, extra_headers=None, retries: int = 3):
        return self.request("GET", path, params=params, extra_headers=extra_headers, retries=retries)

    def post(self, path, body=None, extra_headers=None, retries: int = 3):
        return self.request("POST", path, body=body, extra_headers=extra_headers, retries=retries)


# ----------------------------------------------------------------------------
# 图像处理：滑块拼图求解
# ----------------------------------------------------------------------------

def _load_pillow():
    try:
        from PIL import Image  # noqa: F401
        return True
    except ImportError:
        err("缺少 Pillow 库，无法解析验证码图片。请执行： pip install Pillow")
        return False


def _data_url_to_image(data_url: str):
    from PIL import Image

    if not isinstance(data_url, str) or "," not in data_url:
        raise ValueError("验证码图片数据格式异常")
    b64 = data_url.split(",", 1)[1]
    raw = base64.b64decode(b64)
    return Image.open(io.BytesIO(raw))


def _build_masks(piece_img, piece_size: int):
    """从拼图块 alpha 生成 (mask 点集, 外环 ring 点集)，坐标相对块左上角。"""
    from PIL import Image

    ps = int(piece_size)
    piece = piece_img.convert("RGBA")
    if piece.size != (ps, ps):
        piece = piece.resize((ps, ps), Image.LANCZOS)

    # alpha 通道按行优先展开，长度 ps*ps；>200 视为拼图实体
    alpha = piece.getchannel("A").tobytes()
    mask = [(i % ps, i // ps) for i, a in enumerate(alpha) if a > 200]
    if not mask:
        # alpha 全透明兜底：取整块
        mask = [(x, y) for y in range(ps) for x in range(ps)]

    mask_set = set(mask)
    ring = set()
    for (mx, my) in mask:
        for d in (5, 6, 7):
            for dx, dy in ((d, 0), (-d, 0), (0, d), (0, -d),
                           (d, d), (d, -d), (-d, d), (-d, -d),
                           (d, d // 2), (-d, d // 2), (d, -(d // 2)), (-d, -(d // 2)),
                           (d // 2, d), (-(d // 2), d), (d // 2, -d), (-(d // 2), -d)):
                p = (mx + dx, my + dy)
                if 0 <= p[0] < ps and 0 <= p[1] < ps and p not in mask_set:
                    ring.add(p)
    if not ring:
        ring = set((x, y) for y in range(ps) for x in range(ps)) - mask_set
    return mask, list(ring)


def _solve_numpy(bg_img, mask, ring, y: int, ps: int, width: int):
    import numpy as np

    bg = bg_img.convert("RGB")
    if bg.size[0] != width:
        bg = bg.resize((width, bg.size[1]))
    arr = np.asarray(bg, dtype=np.float32)
    dark = 255.0 - arr.mean(axis=2)
    H = dark.shape[0]

    mask_arr = np.array(mask, dtype=np.int32)
    ring_arr = np.array(ring, dtype=np.int32)

    max_x = max(0, width - ps)
    best_x, best_score = 0, -1e18
    for x in range(max_x + 1):
        # mask
        mx = mask_arr[:, 0] + x
        my = mask_arr[:, 1] + y
        ok = (mx >= 0) & (mx < width) & (my >= 0) & (my < H)
        if not ok.any():
            continue
        v_in = dark[my[ok], mx[ok]].mean()

        rx = ring_arr[:, 0] + x
        ry = ring_arr[:, 1] + y
        rok = (rx >= 0) & (rx < width) & (ry >= 0) & (ry < H)
        v_ring = dark[ry[rok], rx[rok]].mean() if rok.any() else v_in

        score = v_in - v_ring
        if score > best_score:
            best_score, best_x = score, x
    return best_x


def _solve_pure(bg_img, mask, ring, y: int, ps: int, width: int):
    """纯 Python 实现，无需 numpy。"""
    bg = bg_img.convert("L")
    if bg.size[0] != width:
        bg = bg.resize((width, bg.size[1]))
    W, H = bg.size
    data = bg.tobytes()

    def dark_at(px: int, py: int) -> int:
        return 255 - data[py * W + px]

    # 预筛有效偏移
    mask_off = [(mx, my) for (mx, my) in mask if 0 <= y + my < H]
    ring_off = [(rx, ry) for (rx, ry) in ring if 0 <= y + ry < H]
    if not mask_off:
        return 0

    max_x = max(0, W - ps)
    best_x, best_score = 0, -1e18
    for x in range(max_x + 1):
        s_in = 0.0
        n_in = 0
        for (mx, my) in mask_off:
            px = x + mx
            if 0 <= px < W:
                s_in += dark_at(px, y + my)
                n_in += 1
        if n_in == 0:
            continue
        v_in = s_in / n_in

        s_r = 0.0
        n_r = 0
        for (rx, ry) in ring_off:
            px = x + rx
            if 0 <= px < W:
                s_r += dark_at(px, y + ry)
                n_r += 1
        v_ring = s_r / n_r if n_r else v_in

        score = v_in - v_ring
        if score > best_score:
            best_score, best_x = score, x
    return best_x


def solve_slider(payload: dict) -> int:
    """根据验证码题目数据计算滑块应拖到的 x 坐标（拼图块左边缘绝对值）。"""
    width = int(payload.get("width") or 320)
    ps = int(payload.get("piece_size") or 52)
    y = int(payload.get("y") or 0)

    bg_img = _data_url_to_image(payload["background"])
    piece_img = _data_url_to_image(payload["piece"])

    mask, ring = _build_masks(piece_img, ps)

    try:
        import numpy  # noqa: F401
        return _solve_numpy(bg_img, mask, ring, y, ps, width)
    except ImportError:
        return _solve_pure(bg_img, mask, ring, y, ps, width)


# ----------------------------------------------------------------------------
# 密码加密（站点开启 RSA-OAEP 时使用）
# ----------------------------------------------------------------------------

def _der_read(buf: bytes, pos: int):
    """读取一个 DER TLV，返回 (tag, value, next_pos)。"""
    tag = buf[pos]
    pos += 1
    ln = buf[pos]
    pos += 1
    if ln & 0x80:
        n = ln & 0x7F
        ln = int.from_bytes(buf[pos:pos + n], "big")
        pos += n
    return tag, buf[pos:pos + ln], pos + ln


def _rsa_from_spki_pem(pem: str):
    body = re.sub(r"-----[^-]+-----", "", pem)
    der = base64.b64decode(re.sub(r"\s+", "", body))

    _, spki, _ = _der_read(der, 0)              # SubjectPublicKeyInfo
    _, _, p = _der_read(spki, 0)                # AlgorithmIdentifier
    _, bitstr, _ = _der_read(spki, p)           # BIT STRING
    inner = bitstr[1:]                          # 去掉 unused-bits 字节
    _, rsakey, _ = _der_read(inner, 0)          # RSAPublicKey
    _, n_bytes, p2 = _der_read(rsakey, 0)
    _, e_bytes, _ = _der_read(rsakey, p2)
    return int.from_bytes(n_bytes, "big"), int.from_bytes(e_bytes, "big")


def _mgf1(seed: bytes, length: int) -> bytes:
    out = b""
    counter = 0
    while len(out) < length:
        out += hashlib.sha256(seed + counter.to_bytes(4, "big")).digest()
        counter += 1
    return out[:length]


def rsa_oaep_encrypt(message: bytes, pem: str) -> str:
    """RSA-OAEP(SHA-256) 加密，返回 base64。"""
    n, e = _rsa_from_spki_pem(pem)
    k = (n.bit_length() + 7) // 8
    h_len = 32
    mLen = len(message)
    if mLen > k - 2 * h_len - 2:
        raise ValueError("密码过长，超出单块 RSA-OAEP 容量")

    l_hash = hashlib.sha256(b"").digest()
    ps = b"\x00" * (k - mLen - 2 * h_len - 2)
    db = l_hash + ps + b"\x01" + message
    seed = os.urandom(h_len)
    db_mask = _mgf1(seed, k - h_len - 1)
    masked_db = bytes(a ^ b for a, b in zip(db, db_mask))
    seed_mask = _mgf1(masked_db, h_len)
    masked_seed = bytes(a ^ b for a, b in zip(seed, seed_mask))
    em = b"\x00" + masked_seed + masked_db
    c = pow(int.from_bytes(em, "big"), e, n)
    return base64.b64encode(c.to_bytes(k, "big")).decode("ascii")


# ----------------------------------------------------------------------------
# 站点 API 封装
# ----------------------------------------------------------------------------

# 这些错误重试无意义：鉴权失效、功能未开启、账号被封
_FATAL_PATTERNS = (
    "invalid access token",
    "unauthorized",
    "not enabled",
    "not open",
    "banned",
    "forbidden",
)


def _is_fatal(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return any(p in msg for p in _FATAL_PATTERNS)


def _is_rate_limited(exc: BaseException) -> bool:
    msg = str(exc).lower()
    return "429" in msg or "too many" in msg or "rate" in msg


# ----------------------------------------------------------------------------
# 阿里云验证码（浏览器自动化后端）
# ----------------------------------------------------------------------------

_HOOK_ALIYUN_JS = r"""
(() => {
  let _fn = null;
  Object.defineProperty(window, 'initAliyunCaptcha', {
    configurable: true,
    get() { return _fn; },
    set(v) {
      if (typeof v !== 'function') { _fn = v; return; }
      window.__ALIYUN_RAW__ = v;
      _fn = function(cfg) {
        const orig = cfg.success;
        cfg.success = function(token) {
          window.__CAPTCHA_TOKEN__ = token;
          return orig && orig.apply(this, arguments);
        };
        return v.apply(this, arguments);
      };
    }
  });
})();
"""

_ANTI_DETECT_JS = r"""
Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
window.chrome = {runtime: {}};
Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN', 'zh']});
"""


def _find_browser_path() -> str:
    custom = env("TOKEN91_CHROME_PATH")
    if custom:
        if os.path.exists(custom):
            return custom
        warn(f"TOKEN91_CHROME_PATH 指向的文件不存在：{custom}")
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        "/usr/bin/google-chrome",
        "/usr/bin/google-chrome-stable",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
        "/usr/bin/microsoft-edge",
    ]
    for p in candidates:
        if os.path.exists(p):
            return p
    return ""


class AliyunBrowserCaptcha:
    """用 Playwright 驱动真实浏览器完成阿里云条形滑块，捕获签发的 captcha token。"""

    def __init__(self, base: str, proxy: str = ""):
        self.base = base.rstrip("/")
        self.proxy = proxy or (
            env("HTTPS_PROXY") or env("https_proxy") or env("HTTP_PROXY") or env("http_proxy")
        )
        self.headless = env("TOKEN91_BROWSER_HEADLESS", "1") != "0"
        self._pw = None
        self._browser = None
        self._ctx = None
        self._page = None

    def _ensure_browser(self):
        if self._browser is not None:
            return
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as e:
            raise RuntimeError(
                "站点已启用阿里云验证码，需要 playwright："
                "pip install playwright && playwright install chromium --with-deps"
            ) from e

        self._pw = sync_playwright().start()
        exe = _find_browser_path()
        launch_kw = {
            "headless": self.headless,
            "args": ["--no-sandbox", "--disable-blink-features=AutomationControlled"],
        }
        if exe:
            launch_kw["executable_path"] = exe
        if self.proxy:
            launch_kw["proxy"] = {"server": self.proxy}
        try:
            self._browser = self._pw.chromium.launch(**launch_kw)
        except Exception as e:
            self._pw.stop()
            self._pw = None
            raise RuntimeError(
                f"启动浏览器失败（{e}）；请执行 playwright install chromium --with-deps "
                "或用 TOKEN91_CHROME_PATH 指定已安装的 Chrome"
            ) from e
        self._ctx = self._browser.new_context(viewport={"width": 1280, "height": 900}, locale="zh-CN")
        self._ctx.add_init_script(_HOOK_ALIYUN_JS)
        self._ctx.add_init_script(_ANTI_DETECT_JS)
        self._page = self._ctx.new_page()

    def close(self):
        for obj, fn in ((self._browser, "close"), (self._pw, "stop")):
            if obj is not None:
                try:
                    getattr(obj, fn)()
                except Exception:
                    pass
        self._browser = self._pw = self._ctx = self._page = None

    def _mount_checkin(self, page):
        """在 /profile 页面按站点参数实例化签到场景的阿里云验证码。"""
        for _ in range(40):
            if page.evaluate("typeof window.__ALIYUN_RAW__ === 'function' && typeof window.initAliyunCaptcha === 'function'"):
                break
            time.sleep(0.5)
        else:
            raise RuntimeError("阿里云验证码 SDK 未加载")

        info = page.evaluate("""async () => {
          const s = await (await fetch('/api/status')).json();
          const d = s.data || {};
          const sc = await (await fetch('/api/captcha/aliyun/scene?purpose=checkin')).json();
          return {
            prefix: d.aliyun_captcha_prefix,
            region: d.aliyun_captcha_region || 'cn',
            sceneId: d.aliyun_captcha_checkin_scene_id || d.aliyun_captcha_scene_id,
            enc: sc.data && sc.data.encrypted_scene_id
          };
        }""")
        if not info.get("sceneId") or not info.get("enc"):
            raise RuntimeError("无法获取签到验证码场景参数")

        page.evaluate("""(info) => {
          const old = document.getElementById('tk_box');
          if (old) old.remove();
          const oldBtn = document.getElementById('tk_btn');
          if (oldBtn) oldBtn.remove();
          document.body.insertAdjacentHTML('beforeend',
            '<div id="tk_box" style="position:fixed;left:40px;top:40px;width:400px;z-index:99999;background:#fff"></div>' +
            '<button id="tk_btn" style="display:none"></button>');
          window.__CAPTCHA_TOKEN__ = null;
          window.AliyunCaptchaConfig = {region: info.region, prefix: info.prefix};
          window.initAliyunCaptcha({
            SceneId: info.sceneId, EncryptedSceneId: info.enc,
            mode: 'embed', element: '#tk_box', button: '#tk_btn',
            success: t => { window.__CAPTCHA_TOKEN__ = t; },
            slideStyle: {width: 360, height: 40}, language: 'cn', timeout: 10000
          });
        }""", info)

    def _drag_once(self, page) -> str:
        """模拟人类轨迹将条形滑块拖到最右，返回捕获到的 token。"""
        slider = page.locator("#aliyunCaptcha-sliding-slider")
        body = page.locator("#aliyunCaptcha-sliding-body")
        slider.wait_for(state="visible", timeout=35000)
        time.sleep(0.9)

        sb = slider.bounding_box()
        bb = body.bounding_box()
        if not sb or not bb:
            return ""
        sx = sb["x"] + sb["width"] / 2
        sy = sb["y"] + sb["height"] / 2
        target = bb["x"] + bb["width"] - sb["width"] / 2
        dur = random.uniform(1.05, 1.40)
        steps = 60

        page.mouse.move(sx - random.uniform(15, 35), sy + random.uniform(-4, 4))
        page.mouse.move(sx, sy, steps=6)
        time.sleep(random.uniform(0.15, 0.28))
        page.mouse.down()
        time.sleep(0.08)
        for i in range(1, steps + 1):
            t = i / steps
            ease = 0.5 - 0.5 * math.cos(math.pi * t)
            x = sx + (target - sx) * ease + random.uniform(-0.4, 0.4)
            y = sy + random.uniform(-0.6, 0.6)
            page.mouse.move(x, y)
            time.sleep(dur / steps)
        page.mouse.up()

        for _ in range(12):
            time.sleep(0.35)
            token = page.evaluate("window.__CAPTCHA_TOKEN__")
            if isinstance(token, str) and token:
                return token
            cls = page.evaluate(
                "document.querySelector('#aliyunCaptcha-sliding-slider')?.className || ''"
            )
            if "fail" in cls:
                break
        return ""

    def get_token(self, purpose: str) -> str:
        """purpose: login 或 checkin。"""
        self._ensure_browser()
        page = self._page
        last = ""
        for attempt in range(1, 6):
            try:
                page.evaluate("window.__CAPTCHA_TOKEN__ = null")
                if purpose == "login":
                    page.goto(self.base + "/sign-in", wait_until="domcontentloaded", timeout=60000)
                    page.locator("#aliyunCaptcha-sliding-slider").wait_for(state="visible", timeout=35000)
                    time.sleep(1.0)
                else:
                    page.goto(self.base + "/profile", wait_until="domcontentloaded", timeout=60000)
                    self._mount_checkin(page)
                    page.locator("#aliyunCaptcha-sliding-slider").wait_for(state="visible", timeout=35000)
                    time.sleep(0.8)
                token = self._drag_once(page)
                if token:
                    log(f"阿里云滑块通过（{purpose}，第 {attempt} 次，token {len(token)} 字符）")
                    return token
                last = "校验未通过"
            except Exception as e:
                last = str(e)
            warn(f"阿里云滑块 {purpose} 第 {attempt}/5 次未通过：{last}")
            time.sleep(random.uniform(1.0, 2.0))
        raise RuntimeError(f"阿里云滑块 {purpose} 连续 5 次失败：{last}")


_ALIYUN_BROWSER = None


def get_aliyun_browser(base: str) -> AliyunBrowserCaptcha:
    global _ALIYUN_BROWSER
    if _ALIYUN_BROWSER is None:
        _ALIYUN_BROWSER = AliyunBrowserCaptcha(base)
    return _ALIYUN_BROWSER


def close_aliyun_browser():
    global _ALIYUN_BROWSER
    if _ALIYUN_BROWSER is not None:
        _ALIYUN_BROWSER.close()
        _ALIYUN_BROWSER = None


class Token91Client:
    def __init__(self, base: str, max_retry: int = 8, delay: float = 1.5):
        self.base = base.rstrip("/")
        self.sess = HttpSession(self.base)
        self.max_retry = max(1, max_retry)
        self.delay = max(0.0, delay)
        self.username = ""
        self.access_token = ""
        self.access_expires_at = 0
        self.session_sid = ""
        self.captcha_provider = ""

    # -- 验证码类型自适应 ---------------------------------------------------
    def detect_captcha_provider(self) -> str:
        """从 /api/status 判断站点当前使用的验证码类型。"""
        if self.captcha_provider:
            return self.captcha_provider
        override = env("TOKEN91_CAPTCHA_PROVIDER", "auto").lower()
        if override in ("aliyun", "slider", "turnstile"):
            self.captcha_provider = override
            return override
        try:
            status, data = self.sess.get("/api/status")
            d = (data or {}).get("data") or {}
            p = str(d.get("captcha_provider") or "").lower()
            if p in ("aliyun", "slider", "turnstile"):
                self.captcha_provider = p
            elif d.get("aliyun_captcha_enabled"):
                self.captcha_provider = "aliyun"
            else:
                self.captcha_provider = "slider"
        except Exception:
            self.captcha_provider = "slider"
        return self.captcha_provider

    # -- 滑块通用流程 -------------------------------------------------------
    def _captcha_headers(self, path: str) -> dict:
        """登录滑块是匿名接口；用户侧滑块（签到等）必须带 Bearer。"""
        h = {"X-Captcha-Request": "1"}
        if path.startswith("/api/user/"):
            if not self.access_token:
                raise RuntimeError("签到滑块需要登录态，但当前没有 access token")
            h["Authorization"] = f"Bearer {self.access_token}"
        return h

    def _captcha(self, path: str) -> dict:
        status, data = self.sess.post(path, None, self._captcha_headers(path))
        if not isinstance(data, dict) or not data.get("success"):
            msg = (data or {}).get("message", f"HTTP {status}")
            raise RuntimeError(f"获取滑块失败: {msg}")
        return data.get("data") or {}

    def _captcha_verify(self, path: str, cid: str, x: int) -> str:
        status, data = self.sess.post(
            f"{path}/verify", {"id": cid, "x": int(x)}, self._captcha_headers(path)
        )
        if isinstance(data, dict) and data.get("success"):
            token = (data.get("data") or {}).get("token")
            if isinstance(token, str) and token:
                return token
        msg = (data or {}).get("message", f"HTTP {status}")
        raise RuntimeError(f"滑块校验未通过: {msg}")

    def solve_captcha(self, path: str, tag: str) -> str:
        """取题 -> 求解 -> 校验，返回 captcha token。自动适配阿里云/自研滑块。"""
        provider = self.detect_captcha_provider()
        if provider == "aliyun":
            purpose = "checkin" if path.startswith("/api/user/") else "login"
            return get_aliyun_browser(self.base).get_token(purpose)
        if provider == "turnstile":
            raise RuntimeError("站点启用了 Cloudflare Turnstile，需要人工验证，脚本无法自动完成")
        last = ""
        for attempt in range(1, self.max_retry + 1):
            try:
                payload = self._captcha(path)
                x = solve_slider(payload)
                if self.delay > 0:
                    time.sleep(random.uniform(self.delay * 0.6, self.delay))
                token = self._captcha_verify(path, payload.get("id", ""), x)
                log(f"{tag} 滑块通过（第 {attempt} 次，x={x}）")
                return token
            except Exception as e:
                last = str(e)
                if _is_fatal(e):
                    # 鉴权失效 / 功能未开启等，重试没有意义
                    raise RuntimeError(f"{tag} 滑块无法完成：{last}") from e
                # 429 限流：退避时间要足够长，否则越试越糟
                if _is_rate_limited(e):
                    wait = min(60, 10 * attempt) + random.uniform(0, 3)
                    warn(f"{tag} 触发限流，等待 {wait:.0f}s 后继续")
                    time.sleep(wait)
                    continue
                log(f"{tag} 滑块第 {attempt}/{self.max_retry} 次未通过：{last}")
                time.sleep(random.uniform(1.5, 3.0))
        raise RuntimeError(f"{tag} 滑块连续 {self.max_retry} 次失败：{last}")

    # -- 登录 --------------------------------------------------------------
    def login(self, username: str, password: str) -> str:
        self.username = username
        encrypt_enabled = self._password_encryption_enabled()
        captcha_path = "/api/captcha/login"

        last_msg = ""
        for attempt in range(1, self.max_retry + 1):
            captcha_token = self.solve_captcha(captcha_path, "登录")
            body = {"username": username}
            if encrypt_enabled:
                try:
                    pem = self._fetch_login_pubkey()
                    if pem:
                        body["password_encrypted"] = rsa_oaep_encrypt(password.encode("utf-8"), pem[0])
                        body["encryption_key_id"] = pem[1]
                    else:
                        body["password"] = password
                except Exception as e:
                    warn(f"密码加密失败，回退明文提交：{e}")
                    body["password"] = password
            else:
                body["password"] = password

            status, data = self.sess.post(
                "/api/user/login", body, {"X-Captcha-Token": captcha_token}
            )
            if isinstance(data, dict) and data.get("success"):
                d = data.get("data") or {}
                token = d.get("access_token") or ""
                if not token:
                    raise RuntimeError("登录响应缺少 access_token")
                self.access_token = token
                self.access_expires_at = int(d.get("access_expires_at") or 0)
                self.session_sid = ((d.get("session") or {}).get("sid")) or ""
                user = d.get("user") or {}
                log(f"登录成功：{user.get('username') or username}（ID {user.get('id')}）")
                return token

            msg = (data or {}).get("message", f"HTTP {status}")
            last_msg = msg
            code = str((data or {}).get("code") or "")
            # 会话数达上限：重试无用，需先在已登录设备清理旧会话
            if code == "AUTH_SESSION_LIMIT" or "too many active login sessions" in msg.lower():
                raise RuntimeError(
                    "登录会话数已达站点上限（50），请先在浏览器登录该账号 → "
                    "Login sessions → Sign out other sessions 清理旧会话后重试"
                )
            # 只有验证码类失败才重试；账号密码错误直接抛出
            if "Puzzle" in msg or "验证" in msg or "滑块" in msg or "captcha" in msg.lower():
                log(f"登录第 {attempt}/{self.max_retry} 次被验证码拦截，换题重试")
                time.sleep(random.uniform(1.0, 2.0))
                continue
            raise RuntimeError(f"登录失败：{msg}")
        raise RuntimeError(f"登录失败（已重试 {self.max_retry} 次）：{last_msg}")

    def _password_encryption_enabled(self) -> bool:
        try:
            status, data = self.sess.get("/api/status")
            if isinstance(data, dict) and data.get("success"):
                return bool((data.get("data") or {}).get("password_login_encryption_enabled"))
        except Exception:
            pass
        return False

    def _fetch_login_pubkey(self):
        status, data = self.sess.get("/api/user/login/encryption-key")
        if isinstance(data, dict) and data.get("success"):
            d = data.get("data") or {}
            pem = d.get("public_key")
            kid = d.get("kid")
            if pem and kid:
                return pem, kid
        return None

    # -- 鉴权头 ------------------------------------------------------------
    def _auth_headers(self, extra=None) -> dict:
        h = {"Authorization": f"Bearer {self.access_token}"}
        if extra:
            h.update(extra)
        return h

    # -- 签到状态 ----------------------------------------------------------
    def reward_status(self) -> dict:
        month = time.strftime("%Y-%m")
        status, data = self.sess.get(
            "/api/user/daily-reward", {"month": month}, self._auth_headers()
        )
        if isinstance(data, dict) and data.get("success"):
            return data.get("data") or {}
        msg = (data or {}).get("message", f"HTTP {status}")
        raise RuntimeError(f"获取签到状态失败：{msg}")

    # -- 执行签到 ----------------------------------------------------------
    def do_checkin(self) -> dict:
        path = "/api/user/daily-reward/captcha"
        last_msg = ""
        for attempt in range(1, self.max_retry + 1):
            try:
                captcha_token = self.solve_captcha(path, "签到")
            except Exception as e:
                if _is_fatal(e):
                    raise
                last_msg = str(e)
                continue

            status, data = self.sess.post(
                "/api/user/daily-reward", None, self._auth_headers({"X-Captcha-Token": captcha_token})
            )
            if isinstance(data, dict) and data.get("success"):
                return data.get("data") or {}
            msg = (data or {}).get("message", f"HTTP {status}")
            last_msg = msg
            low = msg.lower()
            # 账号维度已签到
            if ("已签到" in msg or "already checked in" in low) and "ip" not in low:
                return {"already": True, "message": msg}
            # IP 维度已签到：账号本身还没签到，是共享出口 IP 被别人用掉了
            if "ip" in low and "already" in low:
                return {"ip_limited": True, "message": msg}
            if _is_fatal(RuntimeError(msg)):
                raise RuntimeError(f"签到被拒绝：{msg}")
            log(f"签到第 {attempt}/{self.max_retry} 次失败：{msg}")
            time.sleep(random.uniform(1.0, 2.0))
        raise RuntimeError(f"签到失败（已重试 {self.max_retry} 次）：{last_msg}")

    # -- 会话续期 ----------------------------------------------------------
    def try_refresh(self) -> bool:
        try:
            headers = {}
            if self.session_sid:
                headers["X-Auth-Session"] = self.session_sid
            status, data = self.sess.post("/api/user/auth/refresh", None, headers)
            if isinstance(data, dict) and data.get("success"):
                d = data.get("data") or {}
                token = d.get("access_token")
                if token:
                    self.access_token = token
                    self.access_expires_at = int(d.get("access_expires_at") or 0)
                    self.session_sid = ((d.get("session") or {}).get("sid")) or self.session_sid
                    return True
        except Exception:
            pass
        return False


# ----------------------------------------------------------------------------
# token 缓存
# ----------------------------------------------------------------------------

def state_path() -> str:
    p = env("TOKEN91_STATE_FILE")
    if p:
        return p
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), ".91token_state.json")


def load_state() -> dict:
    if env("TOKEN91_NO_CACHE") == "1":
        return {}
    try:
        with open(state_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(state: dict) -> None:
    if env("TOKEN91_NO_CACHE") == "1":
        return
    try:
        tmp = state_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.replace(tmp, state_path())
        try:
            os.chmod(state_path(), 0o600)
        except Exception:
            pass
    except Exception as e:
        warn(f"写入 token 缓存失败（不影响签到）：{e}")


# ----------------------------------------------------------------------------
# 通知推送
# ----------------------------------------------------------------------------

def _http_post_json(url: str, payload: dict, timeout: float = 15.0):
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, headers={"Content-Type": "application/json", "User-Agent": UA}, method="POST"
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()[:300]


def _http_get(url: str, timeout: float = 15.0):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()[:300]


def notify(title: str, content: str) -> None:
    ok_any = False

    token = env("PUSH_PLUS_TOKEN")
    if token:
        try:
            _http_post_json(
                "https://www.pushplus.plus/send",
                {"token": token, "title": title, "content": content, "template": "txt"},
            )
            log("PushPlus 推送成功")
            ok_any = True
        except Exception as e:
            warn(f"PushPlus 推送失败：{e}")

    key = env("SERVERCHAN_KEY") or env("SCKEY")
    if key:
        try:
            if key.upper().startswith("SCT"):
                # Server酱³
                _http_post_json(
                    f"https://sctapi.ftqq.com/{key}.send",
                    {"title": title, "desp": content},
                )
            else:
                # Server酱 Turbo
                _http_post_json(
                    f"https://sc.ftqq.com/{key}.send",
                    {"text": title, "desp": content},
                )
            log("Server酱 推送成功")
            ok_any = True
        except Exception as e:
            warn(f"Server酱 推送失败：{e}")

    bark = env("BARK_URL") or env("BARK_KEY")
    if bark:
        try:
            if bark.startswith("http"):
                base = bark.rstrip("/")
            else:
                base = f"https://api.day.app/{bark}"
            _http_get(
                f"{base}/{urllib.parse.quote(title)}/{urllib.parse.quote(content)}"
                f"?group=91token"
            )
            log("Bark 推送成功")
            ok_any = True
        except Exception as e:
            warn(f"Bark 推送失败：{e}")

    tg_token = env("TG_BOT_TOKEN")
    tg_chat = env("TG_CHAT_ID")
    if tg_token and tg_chat:
        try:
            _http_post_json(
                f"https://api.telegram.org/bot{tg_token}/sendMessage",
                {"chat_id": tg_chat, "text": f"{title}\n\n{content}"},
            )
            log("Telegram 推送成功")
            ok_any = True
        except Exception as e:
            warn(f"Telegram 推送失败：{e}")

    gotify_url = env("GOTIFY_URL")
    gotify_token = env("GOTIFY_TOKEN")
    if gotify_url and gotify_token:
        try:
            url = gotify_url.rstrip("/") + f"/message?token={urllib.parse.quote(gotify_token)}"
            _http_post_json(url, {"title": title, "message": content, "priority": 5})
            log("Gotify 推送成功")
            ok_any = True
        except Exception as e:
            warn(f"Gotify 推送失败：{e}")

    webhook = env("NOTIFY_WEBHOOK")
    if webhook:
        try:
            _http_post_json(webhook, {"title": title, "content": content})
            log("自定义 Webhook 推送成功")
            ok_any = True
        except Exception as e:
            warn(f"自定义 Webhook 推送失败：{e}")

    if not ok_any:
        log("未配置推送渠道，仅输出日志")


# ----------------------------------------------------------------------------
# 账号解析
# ----------------------------------------------------------------------------

def parse_accounts() -> list:
    raw = os.environ.get("TOKEN91_ACCOUNTS", "") or ""
    items = []
    for line in re.split(r"[\r\n;&]+", raw):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "----" in line:
            user, pwd = line.split("----", 1)
        elif ":" in line:
            user, pwd = line.split(":", 1)
        else:
            warn(f"账号行格式无法识别，已跳过：{line[:20]}...")
            continue
        user, pwd = user.strip(), pwd.strip()
        if user and pwd:
            items.append((user, pwd))

    if not items:
        u = env("TOKEN91_USERNAME")
        p = env("TOKEN91_PASSWORD")
        if u and p:
            items.append((u, p))
    return items


# ----------------------------------------------------------------------------
# 单账号处理
# ----------------------------------------------------------------------------

def _trim_sessions(client, tag: str) -> None:
    """历史会话接近站点上限时自动清理，防止下次登录被 AUTH_SESSION_LIMIT 拒绝。"""
    try:
        status, data = client.sess.get("/api/user/sessions", None, client._auth_headers())
        items = (data or {}).get("data") or []
        if not isinstance(items, list) or len(items) < 45:
            return
        st, res = client.sess.post("/api/user/sessions/revoke-others", None, client._auth_headers())
        if isinstance(res, dict) and res.get("success"):
            log(f"{tag} 已清理 {len(items) - 1} 个历史登录会话（避免触发会话上限）")
    except Exception:
        pass


def process_account(index: int, username: str, password: str, state: dict) -> dict:
    base = env("TOKEN91_API_BASE", "https://91token.com")
    max_retry = env_int("TOKEN91_MAX_RETRY", 8)
    delay = env_float("TOKEN91_DELAY", 1.5)

    tag = f"[账号{index} {username}]"
    log(f"{tag} 开始处理")

    client = Token91Client(base, max_retry=max_retry, delay=delay)
    client.username = username

    # 1) 尝试复用缓存 token；过期则先用刷新令牌续期，避免反复登录累积会话
    cached = state.get(username) or {}
    reused = False
    if isinstance(cached, dict) and cached.get("access_token"):
        exp = int(cached.get("access_expires_at") or 0)
        client.access_token = cached["access_token"]
        client.access_expires_at = exp
        client.session_sid = cached.get("session_sid") or ""
        client.sess.load_cookies(cached.get("cookies") or [])
        try:
            client.reward_status()
            reused = True
            log(f"{tag} 复用缓存 token 有效")
        except Exception:
            client.access_token = ""
            if client.try_refresh():
                cached["access_token"] = client.access_token
                cached["access_expires_at"] = client.access_expires_at
                cached["session_sid"] = client.session_sid
                cached["cookies"] = client.sess.dump_cookies()
                cached["updated_at"] = int(time.time())
                state[username] = cached
                save_state(state)
                try:
                    client.reward_status()
                    reused = True
                    log(f"{tag} 缓存会话已自动续期")
                except Exception:
                    reused = False
            if not reused:
                log(f"{tag} 缓存会话已失效，重新登录")
                client.access_token = ""
                client.access_expires_at = 0

    # 2) 登录
    if not reused:
        manual = env("TOKEN91_ACCESS_TOKEN")
        if manual and len(parse_accounts()) <= 1:
            client.access_token = manual
            try:
                client.reward_status()
                reused = True
                log(f"{tag} 使用环境变量中的 access token")
            except Exception:
                warn(f"{tag} 环境变量 access token 无效，改用账号密码登录")
                client.access_token = ""

    if not reused:
        client.login(username, password)
        state[username] = {
            "access_token": client.access_token,
            "access_expires_at": client.access_expires_at,
            "session_sid": client.session_sid,
            "cookies": client.sess.dump_cookies(),
            "updated_at": int(time.time()),
        }
        save_state(state)
        _trim_sessions(client, tag)

    # 3) 查状态
    status_data = client.reward_status()
    stats = status_data.get("stats") or {}
    if stats.get("checked_in_today") is True:
        log(f"{tag} 今日已签到，无需重复签到")
        return {
            "account": username,
            "status": "already",
            "message": "今日已签到",
            "total_checkins": stats.get("total_checkins"),
            "total": stats.get("total_quota"),
        }

    # 4) 签到
    result = client.do_checkin()
    if result.get("already"):
        log(f"{tag} 服务端返回已签到：{result.get('message')}")
        return {"account": username, "status": "already", "message": result.get("message", "今日已签到")}
    if result.get("ip_limited"):
        msg = result.get("message") or "该 IP 今日已签到"
        warn(f"{tag} {msg}")
        warn(f"{tag} 说明：账号本身尚未签到（checked_in_today=False），是当前出口 IP 被别人签过了")
        return {"account": username, "status": "ip_limited", "message": msg}

    quota = result.get("quota_awarded")
    if quota is None:
        quota = result.get("quota")
    try:
        quota_str = f"{float(quota):g}"
    except (TypeError, ValueError):
        quota_str = str(quota if quota is not None else "未知")

    log(f"{tag} 签到成功，获得额度 {quota_str}")

    # 5) 刷新状态用于汇报
    total_checkins = None
    total = None
    try:
        s2 = client.reward_status().get("stats") or {}
        total_checkins = s2.get("total_checkins")
        total = s2.get("total_quota")
    except Exception:
        pass

    return {
        "account": username,
        "status": "success",
        "quota": quota_str,
        "total_checkins": total_checkins,
        "total": total,
    }


# ----------------------------------------------------------------------------
# 入口
# ----------------------------------------------------------------------------

def main() -> int:
    log("=" * 58)
    log("91Token 自动签到启动")

    if not _load_pillow():
        return 2

    accounts = parse_accounts()
    if not accounts:
        err("未配置账号。请设置环境变量 TOKEN91_ACCOUNTS（格式：账号----密码）")
        err("或分别设置 TOKEN91_USERNAME 与 TOKEN91_PASSWORD")
        return 2

    log(f"共 {len(accounts)} 个账号待处理")
    state = load_state()

    results = []
    for i, (user, pwd) in enumerate(accounts, 1):
        try:
            results.append(process_account(i, user, pwd, state))
        except Exception as e:
            err(f"[账号{i} {user}] 处理失败：{e}")
            results.append({"account": user, "status": "error", "message": str(e)})
        if i < len(accounts):
            time.sleep(random.uniform(2.0, 4.0))

    # 汇总
    ok = sum(1 for r in results if r["status"] in ("success", "already"))
    limited = sum(1 for r in results if r["status"] == "ip_limited")
    fail = len(results) - ok - limited
    lines = []
    for r in results:
        if r["status"] == "success":
            extra = f"获得 {r.get('quota')}"
            if r.get("total_checkins") is not None:
                extra += f"，累计 {r['total_checkins']} 次"
            lines.append(f"[成功] {r['account']}：{extra}")
        elif r["status"] == "already":
            lines.append(f"[跳过] {r['account']}：今日已签到")
        elif r["status"] == "ip_limited":
            lines.append(f"[受限] {r['account']}：{r.get('message')}（账号未签到，出口 IP 已被占用）")
        else:
            lines.append(f"[失败] {r['account']}：{r.get('message', '未知错误')}")

    elapsed = round(time.time() - START_TS, 1)
    summary = "\n".join(lines)
    if fail:
        title = f"91Token 签到 {fail} 个失败"
    elif limited:
        title = f"91Token 签到 IP 受限 {limited} 个"
    else:
        title = "91Token 签到 全部成功"
    body = f"{summary}\n\n耗时 {elapsed}s"

    log("-" * 58)
    for line in lines:
        log(line)
    log(f"完成：成功/跳过 {ok}，IP受限 {limited}，失败 {fail}，耗时 {elapsed}s")

    notify(title, body)
    return 0 if (fail == 0 and limited == 0) else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        err("用户中断")
        sys.exit(130)
    except Exception as exc:
        err(f"脚本异常终止：{exc}")
        sys.exit(1)
    finally:
        close_aliyun_browser()
