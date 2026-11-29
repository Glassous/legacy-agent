# 本地与云服务器 Docker 部署说明

## 1. 快速启动（本地开发）

```bash
cd deploy
cp .env.example .env   # Windows PowerShell: Copy-Item .env.example .env
docker compose up -d
```

启动后容器会自动完成 MySQL 初始化与 GLPI 首次数据库安装（约需 30-90 秒），随后访问：
- Web 控制台：`http://localhost:8880`
- 默认管理员账号：`glpi` / `glpi`（首次登录后建议在右上角切换界面语言为 **简体中文**，并修改默认密码）

## 2. 常用运维命令

```bash
# 查看容器与健康检查状态
docker compose ps

# 查看 GLPI 初始化日志（确认出现 "GLPI installation completed successfully!"）
docker compose logs -f glpi

# 停止容器（保留持久化数据卷）
docker compose down

# 彻底重置数据库与 GLPI 配置卷（重来一次时使用）
docker compose down -v
```

## 3. 预留的 Phase 2 AI 旁路网络

`docker-compose.yml` 已创建独立桥接网络 `legacy-itsm-net`，后续在同网络下新增 Python AI Sidecar 容器时，可直接通过容器服务名 `http://glpi` 访问老系统 API，无需走宿主机回环绕行。
