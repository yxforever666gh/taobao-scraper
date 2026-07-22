# 淘宝/天猫全手动评论监控器

这是一个只读的淘宝/天猫评论采集工具。程序复用已经打开并登录的 Playwright CLI 永久 Edge 会话，读取页面 React 状态和浏览过程中自然产生的评价响应；所有滚动、展开评价和加载回复操作都由用户手动完成。

程序不会自动点击、滚动、刷新、导航、切换标签或关闭浏览器，也不会保存 Cookie、Token、请求头、MTop 签名或完整签名 URL。

## 环境要求

- Windows 10/11 和 Microsoft Edge
- Python 3.11 或更高版本；运行时仅使用标准库
- Node.js 和 npm
- 已登录淘宝或天猫的 Playwright CLI 永久会话

## 安装

安装项目本地的 Playwright CLI：

```powershell
npm install
```

项目保留了 `requirements.txt`，但当前 Python 运行时没有第三方依赖。

## 浏览器会话

默认会话名是 `blackcat2-control`，默认配置目录是：

```text
%LOCALAPPDATA%\Codex\playwright-profiles\blackcat2-control
```

可以用以下命令打开默认的永久 Edge 会话：

```powershell
npx playwright-cli -s=blackcat2-control open --browser=msedge --headed --persistent --profile="${env:LOCALAPPDATA}\Codex\playwright-profiles\blackcat2-control"
```

如需使用其他会话或配置目录，请在运行程序前设置环境变量：

```powershell
$env:TAOBAO_SESSION_NAME = "my-taobao-session"
$env:TAOBAO_PROFILE_PATH = "D:\browser-profiles\my-taobao-session"
```

`TAOBAO_PROFILE_PATH` 未设置时，程序会根据 `%LOCALAPPDATA%` 和会话名生成默认路径。连接时仍会检查会话是否为已打开、可见、持久化且兼容的 Edge 会话，并确认配置目录一致。

## 使用

1. 保持目标 Playwright CLI Edge 会话打开并完成登录。
2. 手动打开 `detail.tmall.com/item.htm` 或 `item.taobao.com/item.htm` 商品页，并展开“全部评价”。
3. 启动监控器：

   ```powershell
   python main.py
   ```

4. 手动下滑评价列表、打开有回复的评论并加载更多回复。终端会显示新增评论、回复完整度和待展开列表。
5. 按 `Ctrl+C` 安全提交数据并退出；Edge 会话保持打开。

如果多个商品页同时展开评价，程序优先选择已打开回复面板的页面，其次选择已加载评论最多的页面，不依赖标签顺序。

## 输出

- `data/taobao_comments.sqlite3`：唯一可信数据源。
- `data/taobao_comments.jsonl`：实时原子导出，一行一条主评论及其回复树。
- `logs/monitor.log`：运行日志。

淘宝未展示星级时，JSONL 中的 `rating` 为 `null`。SQLite 和 JSONL、日志、历史备份、浏览器配置及临时图片都被 Git 忽略，不会随源码上传。

## 用户信用等级

- 当前主评论信用徽章支持 `红心1-5`、`钻石1-5`、`皇冠1-3`，对应连续数字等级 1-13。
- SQLite 的 `comments` 表保存徽章 URL、资源 ID、数字等级、中文等级、映射证据来源和 88VIP 徽章；`credit_badge_map` 保存可审计映射。
- 回复数据读取接口明确提供的 `features.userCreditLevel`、`userCreditScore`、`userCreditPic`、`purchased` 和 `isAuthor`。
- 新徽章在人工核对前保持 `null`，不会根据 URL 顺序、颜色或出现频率猜测。

## 测试

```powershell
python -m unittest discover -s tests -v
python -m compileall -q main.py settings.py taobao_scraper tests
node --check playwright/passive_probe.js
```

## License

[MIT](LICENSE)
