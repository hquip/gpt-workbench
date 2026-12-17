# GPT Workbench

<p align="center">
  <b>一体化的 ChatGPT / Codex 账号注册、凭证运维、Team 协作与外部推送工作台</b>
</p>

<p align="center">
  <a href="README.md">简体中文</a> ·
  <a href="README_en.md">English</a>
</p>

> 声明：本项目仅用于自动化工程研究与个人账号运维管理，使用前请遵守目标平台服务条款及相关法律法规。

---

## 核心能力

### 1. ChatGPT 协议注册与任务编排
- **纯协议注册链路**：内置无头协议执行器，支持单条/批量并发任务、实时 SSE 日志流、断点重试与任务历史追溯。
- **灵活的代理池调度**：支持代理池管理、多条手动代理导入、单账号独立出口 IP 绑定与退出国家记录。
- **多来源注册邮箱**：支持私有域名邮箱池、iCloud 隐私邮箱（Hide My Email）、Outlook / Hotmail OAuth、任意邮箱 + 收码 URL，以及主流临时/自建域名邮箱接口。
- **手机接码联动**：支持注册流程触发手机号验证时的自动化租号、轮询收码与重试控制。

### 2. 账号凭证全生命周期运维
- **自动登录与凭证补全**：支持 `邮箱----密码----2FA密钥` 批量导入、单条/批量自动登录获取凭证、批量补 Refresh Token（RT）。
- **2FA 自动换绑 & 本地 TOTP 工具**：
  - 支持首次绑定 2FA 以及已有 2FA 的**一键/批量自动换绑**（优先复用现有凭证，需二次验证时自动登录；新密钥验证落库后再移除旧验证器）。
  - 内置 **「2FA 本地」** 页面，纯浏览器内存批量计算 6 位 TOTP 验证码，密钥不上传服务器、不落盘。
- **精准查活与定时续期**：
  - 区分 Access Token 过期、上游撤销（`token_revoked`）与 Codex 单接口未授权，复检通过自动恢复状态。
  - 后台定时扫描即将过期的 OAuth 凭证并自动轮换保存新 RT，保护已有 RT 不被网页刷新覆盖。
- **多格式批量导出**：支持自定义字段与 `----` 分隔导出，空字段自动占位不错列。

### 3. Team 空间与订阅提链
- **Team 邀请自动加入**：支持在创建注册任务时填写 Team 邀请链接（`https://chatgpt.com/invite#...`）或邀请码，账号入库后自动加入空间；支持已有账号单条 / 批量加入与 `request-seat` 席位申请。
- **Plus / Team 试用探测与协议提链**：支持试用资格检测、独立 Checkout/Approve 代理池协议提链，以及 UPI 支付链接实时状态监控与倒计时追踪。

### 4. 一键推送至外部生态
- **Cockpit Tools 桌面推送**：单条一键或批量通过桌面协议（`cockpit-tools://import?provider=codex&import_url=...&auto_import=1`）推送至本机 Cockpit Tools：
  - 后端生成 256-bit 短期签名票据（默认 5 分钟过期、限次拉取、不落盘明文）；
  - 同时兼容全量 Token（AT + ID Token + RT）、仅 RT 与仅 AT 账号；
  - 支持指定目标分组、标签、同步密码 / 2FA 密钥 / 邮箱链接、单号自动切换激活及实时拉取回执，并内置 JSON 复制兜底。
- **多面板同步**：内置 **Sub2API**（支持自定义分组 ID）、**CLIProxyAPI (CPA)**、**Team Manager**、**CodexProxy** 推送与状态同步。

---

## 技术栈

| 层级 | 技术选型 |
| --- | --- |
| 后端 | Python 3.12 · FastAPI · SQLModel (SQLite) · `curl_cffi` · Uvicorn |
| 前端 | React 19 · TypeScript · Vite · Ant Design 5 |
| 安全 | 本地凭据加密存储（`CREDENTIAL_ENCRYPTION_KEY_FILE`）· 面板管理员 JWT 滑动续签 · 短期签名导入票据 |
| 部署 | Docker / Docker Compose（无头服务器版 `Dockerfile.server` & 完整浏览器版 `Dockerfile`） |

---

## 快速部署

### Docker Compose（推荐，无头服务器版）

```bash
git clone https://github.com/hquip/gpt-workbench.git
cd gpt-workbench
docker compose -f docker-compose.server.yml up -d --build
```

默认监听端口可通过 `docker-compose.server.yml` 调整（容器内监听 `8000`），运行时数据与加密密钥持久化在宿主机 `./data`（容器内 `/runtime`）。

> 首次打开 Web 面板时，请按引导设置管理员密码；随后在 **设置** 中按需配置邮箱来源、代理池、Cockpit Tools / Sub2API 等参数。

### 本地开发运行

**1. 启动后端**

```bash
python -m venv .venv
# Windows: .venv\Scriptsctivate
# Linux / macOS: source .venv/bin/activate
pip install -r requirements.txt
python main.py
```

**2. 启动前端**

```bash
cd frontend
npm ci
npm run dev
```

生产构建前端静态资源（输出至 `static/`）：

```bash
cd frontend
npm run build
```

---

## 常用环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `HOST` | `0.0.0.0` | 服务监听地址 |
| `PORT` | `8000` | 服务监听端口 |
| `APP_RUNTIME_DIR` | `/runtime` | 运行时数据目录（数据库、日志、密钥） |
| `DATABASE_URL` | `sqlite:////runtime/account_manager.db` | SQLite 数据库路径 |
| `CREDENTIAL_ENCRYPTION_KEY_FILE` | `/runtime/.secrets/credential_key` | 账号凭据加密密钥文件路径 |
| `APP_JWT_EXPIRE_DAYS` | `365` | 面板登录 JWT 有效期（天），支持滑动续签 |
| `APP_ENABLE_SOLVER` | `0` | 是否启用内置 Turnstile Solver |
| `APP_ENABLE_UPI_MONITOR` | `1` | 是否启用 UPI 支付链接后台状态监控 |
| `TZ` | `Asia/Shanghai` | 容器时区 |

---

## 项目结构

```text
gpt-workbench/
├── main.py                  # FastAPI 入口、鉴权中间件与静态站点挂载
├── api/                     # REST API 路由（账号、任务、配置、Cockpit Tools、支付、邮箱等）
├── core/                    # 数据库模型、凭据加密箱、代理池、邮箱基类、调度器
├── platforms/
│   ├── chatgpt/             # ChatGPT 协议注册、Team 邀请、Token 刷新、状态探测、外部上传
│   └── icloud/              # iCloud 登录与 Hide My Email 管理
├── services/                # 账号运维、2FA 换绑、Cockpit Tools 推送、导出、协议提链与外部同步
├── frontend/                # React + TypeScript + Ant Design Web 工作台
├── tests/                   # 后端单元测试与接口集成测试
├── Dockerfile.server        # 轻量无头服务端镜像
└── Dockerfile               # 含浏览器运行时的完整镜像
```

---

## 运行测试

```bash
pytest -q
```

---

## 致谢与协议

- 本项目最初基于开源项目 [zc-zhangchen/any-auto-register](https://github.com/zc-zhangchen/any-auto-register) 进行架构扩展与功能重构，特此致谢。
- 仓库内不包含任何运行态数据库、密钥或个人配置；请勿将 `.secrets/`、`data/`、`.env` 等文件提交至公开仓库。
