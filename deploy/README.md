# 本地与云服务器 Docker 部署说明（展厅模式）

## 1. 一键启动与自动灌库（开箱即用简体中文展厅）

```bash
cd deploy
cp .env.example .env   # Windows PowerShell: Copy-Item .env.example .env
docker compose up -d
```

`docker compose up -d` 会自动完成以下步骤：
1. 启动 `mysql:8.4` 与 `glpi/glpi:latest` 并自动初始化数据库；
2. 挂载无侵入中文强制配置与活动心跳（[force_zh.php](./php/force_zh.php)），无论访客浏览器是什么语言，**登录页与系统界面默认全简体中文**；
3. `demo-seeder` 容器在 GLPI 健康就绪后自动幂等执行 [seed_showcase.php](./seed/seed_showcase.php)，灌入中文企业数据并在登录页展示演示账号密码；
4. `sandbox-watchdog` 容器在初始化完成后自动备份一份黄金基准快照 `showcase_baseline.sql`。

访问地址：`http://localhost:8880`（云端可通过 Nginx 反向代理绑定域名与 HTTPS）。

## 2. 真实数据库持久化 + 闲置 30 分钟自动还原

- **真实操作入库**：在前端页面创建/修改/删除工单、添加处理流水、变更 CMDB 资产、修改知识库或调整审批流，均**真实写入 MySQL 数据库**，刷新页面、切换角色或重启容器都会保留修改。
- **闲置自动还原**：每次真实 HTTP/API 请求（排除 Docker `/status.php` 健康检查与内部定时任务）都会刷新访客活动时间戳；当连续 `SANDBOX_RESET_IDLE_MINUTES`（默认 **30 分钟**）无任何访客操作时，`sandbox-watchdog` 会在约 2~4 秒内自动恢复 `showcase_baseline.sql` 并清空会话与缓存，使系统回到初始演示状态。

## 3. 展厅演示账号（登录页亦有完整提示卡片）

| 账号 | 密码 | 角色 | 演示用途 |
| :--- | :--- | :--- | :--- |
| `glpi` | `glpi` | 超级管理员 | 全局管理、业务规则、Webhooks、API 客户端 |
| `limin` | `Demo@2026` | 服务台调度员 | 一线兜底组人工分拣、规则漏判工单 |
| `wangqiang` | `Demo@2026` | 网络安全工程师 | VPN 809、防火墙白名单变更 |
| `chenchen` | `Demo@2026` | 资深 DBA | MySQL 连接池打满、只读权限审批 |
| `zhoujie` | `Demo@2026` | 应用 SRE | ERP 504 超时、K8s OOMKilled 排障 |
| `linxiaoxue` | `Demo@2026` | 业务研发员工 | 自助提单门户、传统关键字搜索 SOP |

## 4. 常用运维命令

```bash
# 查看容器状态（demo-seeder 正常执行完毕后会显示 Exited (0)，watchdog 为 Up）
docker compose ps -a

# 立即手动触发一次数据重置（无需等待 30 分钟）
docker exec legacy-glpi-watchdog bash /opt/watchdog/reset_now.sh

# 查看自动还原监控日志
docker compose logs -f sandbox-watchdog

# 若更新了 seed_showcase.php，需重建基线快照时可执行：
docker exec legacy-glpi-watchdog rm -f /var/glpi/files/_dumps/showcase_baseline.sql
docker compose up -d --force-recreate demo-seeder sandbox-watchdog

# 彻底重置数据库与卷
docker compose down -v
```
