"""导出厦航登录态，供 GitHub Actions 的 Secret XIAMEN_STORAGE_STATE 使用。

本地运行（需要已安装 playwright 且有图形界面）：
    python -m ci.export_cookies

流程：
  1. 脚本用本地 login_profile 打开厦航（有头浏览器）。
  2. 如需登录请在浏览器中完成。
  3. 回到终端按回车，脚本导出登录态并生成 base64 文本。
  4. 把输出的 base64 内容填入 GitHub Secret XIAMEN_STORAGE_STATE。

注意：登录态（cookie）有有效期，过期后需重新运行本脚本更新 Secret。
"""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("请先安装 Playwright：python -m pip install playwright")
        return 1

    profile = ROOT / "login_profile"
    profile.mkdir(parents=True, exist_ok=True)
    login_url = "https://www.xiamenair.com/zh-cn/"

    print("[导出] 正在打开浏览器…")
    with sync_playwright() as pw:
        ctx = None
        for extra in ({}, {"channel": "msedge"}, {"channel": "chrome"}):
            try:
                ctx = pw.chromium.launch_persistent_context(
                    user_data_dir=str(profile), headless=False,
                    viewport={"width": 1440, "height": 900}, locale="zh-CN",
                    args=["--disable-blink-features=AutomationControlled"], **extra,
                )
                break
            except Exception:  # noqa: BLE001
                continue
        if ctx is None:
            print("[导出] 无法启动浏览器，请确认已安装 Edge/Chrome 或执行 playwright install chromium")
            return 1

        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(login_url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(2000)
        print("[导出] 若尚未登录，请在弹出的浏览器中完成登录。")
        input("[导出] 登录完成后按回车键导出… ")

        state = ctx.storage_state()
        ctx.close()

    raw = json.dumps(state, ensure_ascii=False).encode("utf-8")
    encoded = base64.b64encode(raw).decode("ascii")
    out = ROOT / "storage_state_b64.txt"
    out.write_text(encoded, encoding="utf-8")

    cookies = state.get("cookies", [])
    print(f"[导出] 已捕获 {len(cookies)} 个 cookie。")
    print(f"[导出] base64 内容已写入：{out}")
    print("[导出] 请打开该文件，复制全部内容填入 GitHub Secret：XIAMEN_STORAGE_STATE")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
