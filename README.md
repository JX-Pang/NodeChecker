# NodeChecker

基于 **Python + PyWebView（Edge WebView2）+ 官方开源 `mihomo` 内核** 的 Windows 桌面工具，用于隔离检测多个代理订阅节点的 **AI 服务可用性** 与 **真实网络性能**。

> 全程只读读取本地配置、不修改系统代理、不开 TUN、不需要管理员权限；所有导出报告均自动脱敏，不包含订阅链接、密码、UUID、密钥或完整服务器域名。

## 功能特性

- **多来源节点读取**
  - 自动只读扫描本机 FlClash 已导入的订阅配置（`%APPDATA%\com.follow\clash\`，不查询订阅 `url` 列）。
  - 支持导入本地 Clash/Mihomo `.yaml` 文件。
  - 支持导入订阅 URL（仅在内存中解析，不落盘、不写入报告）。
  - 自动过滤“剩余流量 / 套餐到期”等占位项，并自动识别节点倍率（如 `0.1倍率`、`0.01x`）。
- **5 项 AI 服务无登录检测**
  - **Gemini**：结合 `youtube.com` 提取的 Google 官方 `GL` 地区码与 `gemini.google.com/app` 实际响应，识别地区封锁、“送中/送俄”及 `/sorry` 风控验证。
  - **OpenAI**：检测 `chatgpt.com/cdn-cgi/trace`、`api.openai.com/v1/models` 与 `chatgpt.com/`。
  - **Claude**：检测 `claude.ai/cdn-cgi/trace`、`api.anthropic.com/v1/messages` 与 `claude.ai/login`。
  - **Microsoft Copilot**：检测 `copilot.microsoft.com/`（兼容跳转到 `copilot.com`）与 `bing.com` 是否强制跳转国区 `cn.bing.com`。
  - **GitHub Copilot**：检测 `github.com/robots.txt` 与 `copilot-proxy.githubusercontent.com/_ping`。
- **四阶段漏斗网络性能测试**
  1. 存活初筛（`generate_204` + Cloudflare 出口信息）
  2. AI 服务可用性检测
  3. 稳定性测试：多次采样计算 **`P50` / `P95` / 抖动（Jitter）/ 丢包率**
  4. 串行带宽测试（`并发=1`，防止互相抢带宽）：测下行速度（MB/s、Mbps），可选上行测速。支持选择测速范围：**全部存活节点 / Top N 延迟优先 / Top N AI 优先 / 不测速**。
- **现代化桌面 UI 与导出**
  - 浅色 / 深色双主题，实时进度条与统计卡片，快捷筛选标签、多列排序、节点诊断详情抽屉。
  - 自动归档脱敏历史报告（`%LOCALAPPDATA%\NodeChecker\reports\`），便于对比不同时间段或不同网络环境。
  - 一键导出：**单文件交互式 HTML 报告**、**CSV 表格**、**FlClash 优选策略组 YAML 片段**。

## 目录结构

```text
node-checker/
├─ app.py               # 桌面端入口与 PyWebView Bridge API
├─ build.ps1            # 一键打包绿色免安装文件夹到桌面
├─ requirements.txt
├─ assets/
│  ├─ make_icon.py      # 生成应用图标脚本
│  └─ app.ico
├─ core/
│  ├─ paths.py          # 路径解析（兼容源码态与 PyInstaller 打包态）
│  ├─ loader.py         # FlClash 只读扫描 / YAML / 订阅链接解析与倍率识别
│  ├─ mihomo_runner.py  # 隔离 mihomo 启停、预校验与临时文件自动清理
│  ├─ probes_net.py     # 存活、出口、P50/P95/抖动/丢包率与上下行测速
│  ├─ probes_ai.py      # Gemini / OpenAI / Claude / MS & GH Copilot 探测
│  ├─ scoring.py        # 动态权重综合评分
│  ├─ engine.py         # 多线程漏斗调度引擎
│  └─ exporter.py       # 脱敏 HTML / CSV / JSON / FlClash 策略组导出
└─ ui/
   ├─ index.html
   ├─ style.css
   └─ app.js
```

## 本地运行

1. 准备环境：Windows 10/11（需安装 Microsoft Edge WebView2 运行时，系统通常已预装）、Python 3.10+。
2. 安装依赖：
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   ```
3. 下载官方开源 [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo/releases) 对应 Windows amd64 压缩包，解压后将可执行文件重命名为 `mihomo.exe`，放到项目的 `bin\mihomo.exe`（本仓库不包含大型二进制文件）。
4. 启动程序：
   ```powershell
   .\.venv\Scripts\python.exe app.py
   ```

## 打包绿色免安装版

确认 `bin\mihomo.exe` 已就位后运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

默认会通过 PyInstaller `--onedir --windowed` 生成绿色免安装文件夹到你的桌面 `Desktop\NodeChecker\`（双击 `NodeChecker.exe` 即可运行）。

> 也可以直接从本仓库 [Releases](https://github.com/JX-Pang/NodeChecker/releases) 页面下载打包好的 Windows 64 位绿色免安装版压缩包。

## 安全与检测边界说明

- **隔离运行**：运行时仅在 `%LOCALAPPDATA%\NodeChecker\temp\` 生成随机临时配置并监听随机 `127.0.0.1` 高端口，使用阿里/腾讯 DoH 解析节点域名；正常结束、手动停止或关闭窗口后自动终止子进程并删除临时配置。
- **脱敏原则**：任何导出文件与历史快照均不包含订阅 URL、密码、UUID、密钥或完整服务器域名。
- **判定边界**：无登录检测可以排查大部分地区封锁、IP“送中/送俄”、API `403` 与死节点，但无法替代账号自身风控状态（如账号归属地、手机号/支付风控、降智等）。请结合自身登录实测结果参考。

## 开源许可与致谢

- 本项目源代码采用 [MIT License](LICENSE)。
- 运行时依赖 [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo)（GPL-3.0）作为独立代理转发内核；本源码仓库未提交其二进制文件。GitHub Release 绿色免安装压缩包中随附的 `_internal/bin/mihomo.exe` 为未经修改的官方 [v1.19.36](https://github.com/MetaCubeX/mihomo/releases/tag/v1.19.36) 发布版，遵循 GPL-3.0 协议，可从上述官方仓库获取其完整源代码。
- 本工具仅用于个人网络性能与连通性诊断，请遵守当地法律法规及各服务条款。
