#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
自检工具 —— 不需要账号，验证滑块求解器在当前网络/环境下是否正常。

用法：
    python selftest.py

它会连续取 5 道题、求解、提交校验，最后打印成功率。
成功率 5/5 说明环境正常，可以直接跑主脚本。

注意：本工具只请求匿名验证码接口，不需要账号密码，
也不会读取 token 缓存或任何私密配置。

可用环境变量 SELFTEST_ROUNDS 调整测试轮数，默认 5。
"""

import importlib.util
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
MAIN = os.path.join(HERE, "checkin.py")
ROUNDS = int(os.environ.get("SELFTEST_ROUNDS", "5") or 5)


def load_main():
    if not os.path.exists(MAIN):
        print(f"[x] 找不到主脚本：{MAIN}")
        sys.exit(2)
    spec = importlib.util.spec_from_file_location("token91_checkin", MAIN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> int:
    mod = load_main()
    if not mod._load_pillow():
        return 2

    try:
        import numpy  # noqa: F401
        impl = "numpy"
    except ImportError:
        impl = "pure-python"

    print(f"求解实现：{impl}")
    print(f"测试轮数：{ROUNDS}")
    print("-" * 46)

    client = mod.Token91Client("https://91token.com", max_retry=1, delay=0.0)
    ok = 0
    t0 = time.time()

    for i in range(1, ROUNDS + 1):
        try:
            payload = client._captcha("/api/captcha/login")
            x = mod.solve_slider(payload)
            time.sleep(1.2)
            client._captcha_verify("/api/captcha/login", payload.get("id", ""), x)
            ok += 1
            print(f"  #{i}  x={x:<4} y={payload.get('y'):<4} 通过")
        except Exception as e:
            print(f"  #{i}  失败：{e}")
        time.sleep(1.2)

    print("-" * 46)
    print(f"结果：{ok}/{ROUNDS} 通过，耗时 {round(time.time() - t0, 1)}s")
    if ok == ROUNDS:
        print("环境正常，可以运行主脚本签到。")
        return 0
    if ok >= ROUNDS * 0.6:
        print("部分失败，通常是网络抖动。可尝试把主脚本 TOKEN91_DELAY 调大。")
        return 0
    print("大面积失败，请检查网络连通性，或把 TOKEN91_DELAY 调到 2.5 再试。")
    return 1


if __name__ == "__main__":
    sys.exit(main())
