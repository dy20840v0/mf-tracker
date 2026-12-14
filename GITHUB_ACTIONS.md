# 部署到 GitHub Actions

这套方案把「采集 → 降价检测 → 微信推送」搬到 GitHub Actions 定时运行，
并把结果发布成一个 GitHub Pages 静态页供查看。本地的 Flask 网页保持不变，
两套可以并存。

## 一、先了解限制（重要）

GitHub Actions 能解决「电脑关机后仍定时跟踪推送」，但有两个绕不开的坎：

1. **海外 IP**：GitHub 服务器在海外，厦航中国站对海外 IP 可能限流或触发风控。
   这是本方案最大的不确定性，无法在代码层面规避，需要你自己实测。
2. **登录态会过期**：登录 cookie 有有效期，过期后需重新导出并更新 Secret。
   建议每次推送失败时先检查这一点。

如果你更看重稳定采集，国内 Windows 服务器 / 本机常驻仍是更可靠的选择。

## 二、准备仓库

1. 在 GitHub 新建一个仓库（建议私有，因为 Secrets 虽不公开但仓库内容公开）。
2. 把整个项目文件夹推送到仓库主分支（main）。
3. 仓库 Settings → Pages → Build and deployment：Source 选 `Deploy from a branch`，
   分支选 `gh-pages`、目录选 `/ (root)`，保存。

## 三、配置 Secrets

在本地项目目录运行，一键生成配置文本：

```
python -m ci.gen_secrets
```

然后到仓库 **Settings → Secrets and variables → Actions → New repository secret**
依次添加：

| Secret 名称 | 值 |
|---|---|
| `XIAMEN_SEARCH_URL` | 上面命令输出的查询 URL 模板 |
| `XIAMEN_TRACKS` | 跟踪项 JSON 数组 |
| `XIAMEN_NOTIFIERS` | 通知渠道 JSON（只保留启用的） |
| `XIAMEN_STORAGE_STATE` | 登录态 base64（见下一步） |

### 3.1 导出登录态

```
python -m ci.export_cookies
```

会打开浏览器 → 确认已登录厦航 → 回终端按回车 → 生成 `storage_state_b64.txt`。
把文件内容整个复制，填入 `XIAMEN_STORAGE_STATE`。

> 不要把这个文件提交到仓库。它等同于你的登录凭证。

### 3.2 XIAMEN_TRACKS 格式

```json
[
  {
    "origin": "FOC",
    "destination": "CAN",
    "flight_date": "2027-01-09",
    "cabin": "ECONOMY",
    "target_miles": 7000,
    "alert_on_drop": true
  }
]
```

- `target_miles`：目标积分价，达到时推送（可为 null）
- `alert_on_drop`：降价时是否推送

### 3.3 XIAMEN_NOTIFIERS 格式

与本地设置同结构，只保留要启用的渠道，例如只用 Server 酱：

```json
{
  "serverchan": {"enabled": true, "sendkey": "SCTxxxx"}
}
```

支持 `wecom` / `dingtalk` / `serverchan` / `email` / `webhook`，字段与网页设置页一致。

## 四、运行与验证

1. 打开仓库 Actions 页面，选中「厦航积分票自动跟踪」，点 **Run workflow** 手动触发。
2. 查看运行日志：`[ci] 完成` 表示采集成功；`[ci] ALERT ...` 表示触发了降价推送。
3. 完成后访问 `https://<用户名>.github.io/<仓库名>/` 查看静态页。
4. 定时任务是每 6 小时一次；GitHub 官方说明定时任务可能延迟甚至跳过，属平台限制。

## 五、文件说明

| 文件 | 作用 |
|---|---|
| `.github/workflows/tracker.yml` | 定时工作流定义 |
| `ci/run.py` | 无界面入口：采集/检测/推送/导出 |
| `ci/state.py` | 从 Secret 读配置、用 site/data.json 存状态 |
| `ci/export_cookies.py` | 本地导出登录态 |
| `ci/gen_secrets.py` | 从本地数据库生成 Secret 配置 |
| `site/index.html` | GitHub Pages 静态页 |
| `backend/providers/playwright_scraper.py` | 增加了 CI 模式（注入登录态） |

## 六、常见问题

- **日志报「缺少 XIAMEN_STORAGE_STATE」**：Secret 没配或名称拼错。
- **日志报「要求先登录」**：登录态过期，重新执行 3.1 并更新 Secret。
- **采集返回 0 条**：海外 IP 被风控，或该航线确实无票；可手动触发重试。
- **静态页一直「加载中」**：gh-pages 分支还没生成，先手动跑一次 workflow。
- **推送失败**：检查 `XIAMEN_NOTIFIERS` 里对应渠道的配置是否正确。

## 七、登录态过期自动提醒

登录态（cookie）过期会导致采集失败，程序已内置自动提醒，**无需你主动查看日志**：

- 每次采集若识别到「要求先登录 / 登录态失效 / 未配置登录态」等错误，会通过 `XIAMEN_NOTIFIERS` 配置的渠道推送一条更新指引（本地版走设置页的渠道，Actions 版走 Secret 里的渠道）。
- 提醒带冷却去重：**同一个失效周期只推送一次**，24 小时后若仍未恢复会再提醒一次；恢复采集后自动重置，下次再过期可立即提醒。
- 收到提醒后：本地按提示重新登录；Actions 按提示重跑 `python -m ci.export_cookies` 并更新 `XIAMEN_STORAGE_STATE` Secret。

冷却时间本地可调：设置里的 `login_alert_cooldown_hours`（默认 24 小时）；Actions 版固定 24 小时。
