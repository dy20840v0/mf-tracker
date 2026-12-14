"""登录态（Cookie）失效检测与推送提醒。

采集器在跳转到厦航登录页时会抛出「厦航要求先登录…」异常；本模块负责把
这类错误识别出来，通过已配置的通知渠道推送「重新登录 / 更新 Secret」的
指引，并做冷却去重（同一失效周期只提醒一次，恢复后自动重置）。

核心逻辑（is_login_error / decide / build_message）不依赖数据库或网络，
本地版与 GitHub Actions 版共用；存储与发送由各自调用方完成。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

FMT = "%Y-%m-%d %H:%M:%S"
DEFAULT_COOLDOWN_HOURS = 24
STATE_KEY = "login_alert_state"

# 命中任一关键词即判定为登录态问题。措辞刻意具体，避免把网络错误、
# 无票等正常情况误判为登录过期。
LOGIN_ERROR_KEYWORDS = (
    "要求先登录", "需要先登录", "请先登录", "未登录", "登录态",
    "登录窗口", "跳转到登录", "login", "passport", "sign in",
    "not logged in", "require login", "storage_state", "凭证失效",
)


def is_login_error(text: Any) -> bool:
    """判断一条错误文本是否属于登录态（Cookie）问题。"""
    s = str(text or "").lower()
    return any(k.lower() in s for k in LOGIN_ERROR_KEYWORDS)


def now_str() -> str:
    return datetime.now().strftime(FMT)


def decide(state: dict[str, Any] | None, errors: list[Any],
           cooldown_hours: int = DEFAULT_COOLDOWN_HOURS) -> tuple[bool, dict[str, Any], list[str]]:
    """根据历史状态与本次错误决定是否推送。

    返回 ``(是否应推送, 新状态, 命中的登录错误列表)``。

    - 没有登录错误：视为恢复，清除 active，不推送（下次再过期可立即提醒）。
    - 首次过期（active=False）：立即推送。
    - 持续过期且距上次推送不足 cooldown_hours：不推送。
    - 持续过期且已过冷却期：再推送一次（避免长期静默）。
    """
    st = dict(state or {})
    errs = [str(e) for e in (errors or []) if is_login_error(e)]
    now = datetime.now()

    if not errs:
        if st.get("active"):
            st["active"] = False
            st["last_error"] = ""
        return False, st, errs

    if st.get("active") and st.get("last_alert_at"):
        try:
            elapsed = (now - datetime.strptime(st["last_alert_at"], FMT)).total_seconds()
        except (ValueError, TypeError):
            elapsed = cooldown_hours * 3600 + 1
        if elapsed < cooldown_hours * 3600:
            return False, st, errs

    st["active"] = True
    st["last_alert_at"] = now.strftime(FMT)
    st["last_error"] = errs[0][:500]
    return True, st, errs


def build_message(source: str, errors: list[str], when: str | None = None) -> tuple[str, list[str]]:
    """生成推送标题与正文。source 为 local 或 ci。"""
    when = when or now_str()
    detail = errors[0][:300] if errors else "检测到登录页跳转"

    if source == "ci":
        title = "厦航登录态已过期 · 需更新 GitHub Secret"
        lines = [
            f"GitHub Actions 于 {when} 检测到厦航要求登录，本次采集未能获取票价。",
            "",
            "请按以下步骤更新登录态：",
            "1. 本机项目目录运行：`python -m ci.export_cookies`",
            "2. 在弹出的浏览器登录厦航，登录后回终端按回车",
            "3. 打开生成的 `storage_state_b64.txt`，复制全部内容",
            "4. 仓库 Settings → Secrets and variables → Actions，",
            "   更新 Secret `XIAMEN_STORAGE_STATE`",
            "5. 到 Actions 页面手动 Run workflow 验证",
            "",
            f"错误详情：{detail}",
            "同一失效周期仅提醒一次，24 小时后仍未恢复会再提醒。",
        ]
    else:
        title = "厦航登录态已过期 · 自动跟踪已暂停"
        lines = [
            f"自动跟踪于 {when} 检测到厦航要求登录，本次未能抓取票价。",
            "",
            "请重新登录：",
            "1. 打开网页 → 设置 → 数据源 → 点击「打开登录窗口」",
            "2. 在新弹出的浏览器中登录厦航",
            "3. 登录成功后务必关闭该浏览器窗口（窗口开着会锁住登录态）",
            "4. 下次定时刷新会自动恢复，也可手动点「刷新价格」验证",
            "",
            f"错误详情：{detail}",
            "同一失效周期仅提醒一次，24 小时后仍未恢复会再提醒。",
        ]
    return title, lines


def handle_local(errors: list[Any], cooldown_hours: int | None = None) -> dict[str, Any]:
    """本地版入口：读写 settings 状态并通过已配置渠道推送。

    函数在内部延迟导入 db / notifier，保证本模块的纯逻辑部分可被
    GitHub Actions 侧安全导入。
    """
    from .. import db
    from . import notifier  # noqa: PLC0415

    state = db.get_setting(STATE_KEY) or {}
    if cooldown_hours is None:
        try:
            cooldown_hours = int(db.get_setting("login_alert_cooldown_hours")
                                 or DEFAULT_COOLDOWN_HOURS)
        except (TypeError, ValueError):
            cooldown_hours = DEFAULT_COOLDOWN_HOURS

    should, new_state, errs = decide(state, errors, cooldown_hours)
    db.set_setting(STATE_KEY, new_state)
    if not should:
        return {"alerted": False, "login_errors": errs}

    title, lines = build_message("local", errs)
    results = notifier.notify(title, lines)
    channels = ",".join(k for k, v in results.items()
                        if isinstance(v, dict) and v.get("ok"))
    db.log_fetch("login_alert", "warn",
                 f"登录态失效提醒({channels or '无渠道'}): {errs[0][:200]}")
    return {
        "alerted": True,
        "channels": channels,
        "login_errors": errs,
        "results": results,
    }
