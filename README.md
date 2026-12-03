# legacy-agent — 企业老 B 端 ITSM 系统与非侵入式 AI 旁路升级演示项目

本项目采用 **“真实开源老 B 端系统（GLPI 12） + 加钩子与 Python AI 旁路服务（Phase 2）”** 的演进式架构，面向简历展示与云服务器 Docker 公网部署。

## 仓库结构说明

```text
legacy-agent/
├── glpi/           # 上游原版 GLPI 源码（本地保留供研读参考，已通过 .gitignore 忽略不计入 Git 仓库）
├── glpi-docker/    # 上游官方 Docker 部署模板（本地保留参考，已通过 .gitignore 忽略）
├── deploy/         # 一键 Docker Compose 展厅部署（免设置全中文、幂等演示数据、30分钟闲置自动还原）
├── docs/           # 架构文档、AI 旁路钩子调研与演进记录
├── .gitattributes
├── .gitignore
└── README.md
```

> 说明：为了保持 GitHub 仓库轻量及语言统计干净，原版 `glpi/` 与 `glpi-docker/` 源码已在根目录 `.gitignore` 中忽略；部署运行直接通过 `deploy/docker-compose.yml` 拉取官方镜像 `glpi/glpi:latest` + `mysql:8.4` 启动。

## 一键启动（本地 / 云服务器 Docker）

```bash
cd deploy
cp .env.example .env   # Windows PowerShell: Copy-Item .env.example .env
docker compose up -d
```

访问：`http://localhost:8880`（登录页内置全部演示账号与密码速查表）。
