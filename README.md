# legacy-agent — 企业老 B 端 ITSM 系统与非侵入式 AI 旁路升级演示项目

本项目采用 **“开源真实老 B 端系统（Phase 1） + 加钩子与 Python AI 旁路服务（Phase 2）”** 的演进式架构，面向简历展示与公网云服务器 Docker 部署。

## 仓库结构（单一根 Git 仓，便于 CI/CD 与云端一键拉取）

```text
legacy-agent/
├── glpi/           # 上游原版开源 ITSM/ITAM 系统源码 (glpi-project/glpi @ cd3d684，保持未修改)
├── glpi-docker/    # 上游官方 Docker 部署模板参考 (glpi-project/docker-images @ b3b5be7，保持未修改)
├── docs/           # 架构文档、AI 旁路钩子调研、部署指南与演进记录
├── .gitignore
└── README.md
```

> 说明：`glpi/` 与 `glpi-docker/` 已移除嵌套 `.git` 目录，由根目录统一做 Git 版本管理（保留了各自原始 `.gitignore`），确保 `git clone` 与 CI/CD 流水线无需 `--recursive` 即可拉取完整代码。
