"""Multi-channel notification dispatcher."""
from __future__ import annotations

import base64
import hashlib
import hmac
import smtplib
import time
import urllib.parse
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import Any

import requests

from .. import db

CHANNEL_NAMES = {
    "wecom": "企业微信机器人",
    "dingtalk": "钉钉机器人",
    "serverchan": "Server酱",
    "email": "邮件",
    "webhook": "自定义 Webhook",
}


def _format_message(title: str, lines: list[str], markdown: bool = True) -> str:
    if markdown:
        body = "\n".join(f"> {line}" for line in lines)
        return f"### {title}\n{body}"
    return title + "\n\n" + "\n".join(lines)


def send_wecom(cfg: dict[str, Any], title: str, lines: list[str]) -> tuple[bool, str]:
    webhook = (cfg.get("webhook") or "").strip()
    if not webhook:
        return False, "未配置 Webhook 地址"
    payload = {
        "msgtype": "markdown",
        "markdown": {"content": _format_message(title, lines)},
    }
    r = requests.post(webhook, json=payload, timeout=15)
    data = r.json() if r.ok else {}
    ok = r.ok and data.get("errcode") == 0
    return ok, str(data.get("errmsg", r.text[:200]))


def send_dingtalk(cfg: dict[str, Any], title: str, lines: list[str]) -> tuple[bool, str]:
    webhook = (cfg.get("webhook") or "").strip()
    if not webhook:
        return False, "未配置 Webhook 地址"
    url = webhook
    secret = (cfg.get("secret") or "").strip()
    if secret:
        ts = str(round(time.time() * 1000))
        sign_str = f"{ts}\n{secret}"
        hmac_code = hmac.new(secret.encode(), sign_str.encode(), digestmod=hashlib.sha256).digest()
        sign = urllib.parse.quote_plus(base64.b64encode(hmac_code).decode())
        url = f"{webhook}&timestamp={ts}&sign={sign}"
    payload = {
        "msgtype": "markdown",
        "markdown": {"title": title, "text": _format_message(title, lines)},
    }
    r = requests.post(url, json=payload, timeout=15)
    data = r.json() if r.ok else {}
    ok = r.ok and data.get("errcode") == 0
    return ok, str(data.get("errmsg", r.text[:200]))


def send_serverchan(cfg: dict[str, Any], title: str, lines: list[str]) -> tuple[bool, str]:
    key = (cfg.get("sendkey") or "").strip()
    if not key:
        return False, "未配置 SendKey"
    if key.startswith("sctp"):
        url = f"https://sctapi.ftqq.com/{key}.send"
    else:
        url = f"https://sc.ftqq.com/{key}.send"
    r = requests.post(url, data={"title": title, "desp": "\n\n".join(lines)}, timeout=15)
    data = r.json() if r.ok else {}
    ok = r.ok and (data.get("code") in (0, 200) or data.get("data", {}).get("errno") == 0)
    return ok, str(data.get("message") or data.get("msg") or r.text[:200])


def send_email(cfg: dict[str, Any], title: str, lines: list[str]) -> tuple[bool, str]:
    host = (cfg.get("smtp_host") or "").strip()
    user = (cfg.get("smtp_user") or "").strip()
    password = (cfg.get("smtp_password") or "").strip()
    recipients = [x.strip() for x in str(cfg.get("recipients") or "").split(",") if x.strip()]
    if not host or not user or not password or not recipients:
        return False, "SMTP 配置不完整"
    port = int(cfg.get("smtp_port") or 465)
    msg = MIMEMultipart("alternative")
    msg["Subject"] = title
    msg["From"] = cfg.get("sender") or user
    msg["To"] = ",".join(recipients)
    text = title + "\n\n" + "\n".join(lines)
    html = f"<h3>{title}</h3>" + "".join(f"<p>{line}</p>" for line in lines)
    msg.attach(MIMEText(text, "plain", "utf-8"))
    msg.attach(MIMEText(html, "html", "utf-8"))
    try:
        if cfg.get("use_ssl", True):
            server = smtplib.SMTP_SSL(host, port, timeout=20)
        else:
            server = smtplib.SMTP(host, port, timeout=20)
            server.starttls()
        with server:
            server.login(user, password)
            server.sendmail(msg["From"], recipients, msg.as_string())
        return True, "已发送"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


def send_webhook(cfg: dict[str, Any], title: str, lines: list[str]) -> tuple[bool, str]:
    url = (cfg.get("url") or "").strip()
    if not url:
        return False, "未配置 URL"
    payload = {"title": title, "text": "\n".join(lines), "lines": lines}
    method = str(cfg.get("method") or "POST").upper()
    if method == "GET":
        r = requests.get(url, params={"title": title, "text": "\n".join(lines)}, timeout=15)
    else:
        r = requests.post(url, json=payload, timeout=15)
    return r.ok, f"HTTP {r.status_code}: {r.text[:200]}"


SENDERS = {
    "wecom": send_wecom,
    "dingtalk": send_dingtalk,
    "serverchan": send_serverchan,
    "email": send_email,
    "webhook": send_webhook,
}


def notify(title: str, lines: list[str], channels: list[str] | None = None) -> dict[str, Any]:
    """Dispatch a message to all enabled channels. Returns per-channel results."""
    settings = db.get_all_settings()
    configured = settings.get("notifiers") or {}
    targets = channels or [k for k, v in configured.items() if isinstance(v, dict) and v.get("enabled")]
    results: dict[str, Any] = {}
    for name in targets:
        cfg = configured.get(name)
        sender = SENDERS.get(name)
        if not cfg or not sender:
            results[name] = {"ok": False, "detail": "未知渠道"}
            continue
        try:
            ok, detail = sender(cfg, title, lines)
            results[name] = {"ok": ok, "detail": detail}
        except Exception as exc:  # noqa: BLE001
            results[name] = {"ok": False, "detail": str(exc)}
    return results
