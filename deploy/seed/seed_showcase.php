<?php

declare(strict_types=1);

/**
 * UniOps Legacy Showcase Seeder for GLPI 12.x
 *
 * Idempotently configures:
 * 1. Global & per-user Simplified Chinese (zh_CN) & Asia/Shanghai timezone
 * 2. Exhibition login page notice card (glpi_configs.text_login) with demo accounts/passwords
 * 3. REST API client & reserved Phase 2 Outgoing Webhook hook
 * 4. Enterprise ITSM demo data: Groups, Users, ITIL Categories, Static Keyword Rules,
 *    CMDB Assets, SOP Knowledge Base articles, Realistic Tickets + Followups + Approvals
 */

chdir('/var/www/glpi');
require_once '/var/www/glpi/vendor/autoload.php';

$kernel = new \Glpi\Kernel\Kernel();
$kernel->boot();

// Load Chinese translations for any localized GLPI strings during CLI seeding
Session::loadLanguage('zh_CN');

global $DB;

echo "[UniOps Seeder] Starting idempotent showcase initialization...\n";

// -----------------------------------------------------------------------------
// 1. Global Locale, Timezone, REST API & Login Showcase Banner (text_login)
// -----------------------------------------------------------------------------
$loginBannerHtml = <<<'HTML'
<div style="max-width:740px;margin:0 auto 12px;padding:10px 14px;border:1px solid #bcd4ff;border-radius:6px;background:#f4f8ff;text-align:left;font-size:12px;line-height:1.45;color:#1e293b;">
  <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;margin-bottom:6px;">
    <strong style="font-size:13px;color:#0f3d99;">🏢 企业 ITSM 老系统演进展厅（GLPI 12 仿真底座）</strong>
    <span style="background:#0f3d99;color:#fff;padding:1px 7px;border-radius:4px;font-size:11px;">真实入库演示 · 闲置30分钟自动还原</span>
  </div>
  <div style="margin-bottom:6px;color:#334155;font-size:11.5px;">
    所有工单增删改、审批、知识库编辑均<strong>真实写入 MySQL 数据库</strong>；若连续 30 分钟无访客操作，系统将自动重置回初始演示数据。
  </div>
  <table style="width:100%;border-collapse:collapse;font-size:11.5px;background:#fff;border:1px solid #dbe4f0;">
    <thead>
      <tr style="background:#eaf1fb;color:#1e293b;">
        <th style="padding:3px 6px;border:1px solid #dbe4f0;text-align:left;">账号</th>
        <th style="padding:3px 6px;border:1px solid #dbe4f0;text-align:left;">密码</th>
        <th style="padding:3px 6px;border:1px solid #dbe4f0;text-align:left;">角色 / 所属组</th>
        <th style="padding:3px 6px;border:1px solid #dbe4f0;text-align:left;">演示看点</th>
      </tr>
    </thead>
    <tbody>
      <tr>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;"><code>glpi</code></td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;"><code>glpi</code></td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;">超级管理员</td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;">全局管理、业务规则、Webhooks 与 API 客户端</td>
      </tr>
      <tr>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;"><code>limin</code></td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;"><code>Demo@2026</code></td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;">服务台调度员</td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;">一线兜底人工分拣、关键字漏判工单</td>
      </tr>
      <tr>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;"><code>wangqiang</code></td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;"><code>Demo@2026</code></td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;">网络安全工程师</td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;">VPN 809、防火墙白名单与资产关联</td>
      </tr>
      <tr>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;"><code>chenchen</code></td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;"><code>Demo@2026</code></td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;">资深 DBA</td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;">MySQL 锁等待应急、只读权限审批</td>
      </tr>
      <tr>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;"><code>zhoujie</code></td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;"><code>Demo@2026</code></td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;">应用 SRE</td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;">ERP 504 超时、K8s OOMKilled 排障</td>
      </tr>
      <tr>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;"><code>linxiaoxue</code></td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;"><code>Demo@2026</code></td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;">业务研发员工</td>
        <td style="padding:3px 6px;border:1px solid #dbe4f0;">自助提单门户与传统关键字检索 SOP</td>
      </tr>
    </tbody>
  </table>
</div>
HTML;

Config::setConfigurationValues('core', [
    'language'                          => 'zh_CN',
    'timezone'                          => 'Asia/Shanghai',
    'date_format'                       => 0,
    'is_demo_dashboards'                => 0,
    'text_login'                        => $loginBannerHtml,
    'enable_api'                        => 1,
    'enable_api_login_credentials'      => 1,
    'enable_api_login_external_token'   => 1,
]);

// Ensure default built-in users also use zh_CN
$DB->update('glpi_users', ['language' => 'zh_CN', 'timezone' => 'Asia/Shanghai'], ['id' => ['>', 0]]);

echo "[UniOps Seeder] Global zh_CN & login banner applied.\n";

// -----------------------------------------------------------------------------
// Helper functions
// -----------------------------------------------------------------------------
function findOneId(string $table, array $criteria): ?int
{
    global $DB;
    $it = $DB->request(['SELECT' => ['id'], 'FROM' => $table, 'WHERE' => $criteria, 'LIMIT' => 1]);
    if ($row = $it->current()) {
        return (int)$row['id'];
    }
    return null;
}

function getProfileIdByName(string $name): int
{
    $id = findOneId('glpi_profiles', ['name' => $name]);
    return $id ?? 4;
}

// -----------------------------------------------------------------------------
// 2. Support Groups
// -----------------------------------------------------------------------------
$groupsData = [
    ['name' => 'IT服务台一线兜底组', 'comment' => '负责全公司基础咨询、桌面软件及未命中静态关键字规则的兜底工单分拣', 'is_assign' => 1, 'is_requester' => 1],
    ['name' => '网络与信息安全组',   'comment' => '负责 VPN、内网防火墙策略、办公 Wi-Fi、DNS 及堡垒机接入问题', 'is_assign' => 1, 'is_requester' => 1],
    ['name' => '数据库运维组',       'comment' => '负责 MySQL、Redis、ClickHouse 性能调优与生产只读权限审批', 'is_assign' => 1, 'is_requester' => 1],
    ['name' => '应用SRE与中间件组',  'comment' => '负责 K8s 容器集群、微服务发布故障、ERP/CRM 核心业务保障', 'is_assign' => 1, 'is_requester' => 1],
];

$groupIds = [];
foreach ($groupsData as $g) {
    $id = findOneId('glpi_groups', ['name' => $g['name']]);
    if ($id === null) {
        $grp = new Group();
        $id = (int)$grp->add([
            'entities_id'  => 0,
            'is_recursive' => 1,
            'name'         => $g['name'],
            'comment'      => $g['comment'],
            'is_assign'    => $g['is_assign'],
            'is_requester' => $g['is_requester'],
        ]);
    }
    $groupIds[$g['name']] = $id;
}

// -----------------------------------------------------------------------------
// 3. Demo Users across Enterprise Roles
// -----------------------------------------------------------------------------
$usersData = [
    [
        'name'      => 'limin',
        'realname'  => '李',
        'firstname' => '敏 (服务台调度员)',
        'profile'   => 'Supervisor',
        'group'     => 'IT服务台一线兜底组',
    ],
    [
        'name'      => 'wangqiang',
        'realname'  => '王',
        'firstname' => '强 (网络安全工程师)',
        'profile'   => 'Technician',
        'group'     => '网络与信息安全组',
    ],
    [
        'name'      => 'chenchen',
        'realname'  => '陈',
        'firstname' => '晨 (资深DBA)',
        'profile'   => 'Technician',
        'group'     => '数据库运维组',
    ],
    [
        'name'      => 'zhoujie',
        'realname'  => '周',
        'firstname' => '杰 (应用SRE)',
        'profile'   => 'Technician',
        'group'     => '应用SRE与中间件组',
    ],
    [
        'name'      => 'linxiaoxue',
        'realname'  => '林',
        'firstname' => '晓雪 (供应链研发员工)',
        'profile'   => 'Self-Service',
        'group'     => null,
    ],
];

$userIds = [
    'glpi' => findOneId('glpi_users', ['name' => 'glpi']) ?? 2,
];

foreach ($usersData as $u) {
    $uid = findOneId('glpi_users', ['name' => $u['name']]);
    if ($uid === null) {
        $userObj = new User();
        $uid = (int)$userObj->add([
            'name'           => $u['name'],
            'password'       => 'Demo@2026',
            'password2'      => 'Demo@2026',
            'realname'       => $u['realname'],
            'firstname'      => $u['firstname'],
            'language'       => 'zh_CN',
            'timezone'       => 'Asia/Shanghai',
            'is_active'      => 1,
            'entities_id'    => 0,
            'profiles_id'    => getProfileIdByName($u['profile']),
        ]);

        if ($uid > 0) {
            $pu = new Profile_User();
            $pu->add([
                'users_id'     => $uid,
                'profiles_id'  => getProfileIdByName($u['profile']),
                'entities_id'  => 0,
                'is_recursive' => 1,
            ]);
            if ($u['group'] !== null && isset($groupIds[$u['group']])) {
                $gu = new Group_User();
                $gu->add([
                    'users_id'  => $uid,
                    'groups_id' => $groupIds[$u['group']],
                ]);
            }
        }
    }
    $userIds[$u['name']] = $uid;
}

echo "[UniOps Seeder] Groups and demo users ready.\n";

// -----------------------------------------------------------------------------
// 4. ITIL Categories
// -----------------------------------------------------------------------------
$catNames = ['网络与VPN', '数据库与存储', '账号与权限', '应用系统故障', '终端设备与办公软件'];
$catIds = [];
foreach ($catNames as $cn) {
    $cid = findOneId('glpi_itilcategories', ['name' => $cn]);
    if ($cid === null) {
        $cat = new ITILCategory();
        $cid = (int)$cat->add([
            'entities_id'        => 0,
            'is_recursive'       => 1,
            'name'               => $cn,
            'is_helpdeskvisible' => 1,
            'is_incident'        => 1,
            'is_request'         => 1,
            'is_change'          => 1,
            'is_problem'         => 1,
        ]);
    }
    $catIds[$cn] = $cid;
}

// -----------------------------------------------------------------------------
// 5. Legacy Static Keyword Business Rules (RuleTicket)
// -----------------------------------------------------------------------------
$rulesData = [
    ['name' => '[传统规则-01] 标题含 VPN/809/防火墙 自动分派网络组', 'pattern' => 'VPN|809|789|防火墙|Wi-Fi|DNS', 'group' => '网络与信息安全组'],
    ['name' => '[传统规则-02] 标题含 MySQL/Redis/只读权限 自动分派DBA组', 'pattern' => 'MySQL|Redis|ClickHouse|慢查询|只读权限', 'group' => '数据库运维组'],
    ['name' => '[传统规则-03] 标题含 504/502/OOM/Pod 自动分派SRE组', 'pattern' => '504|502|OOM|Pod|K8s|ERP', 'group' => '应用SRE与中间件组'],
];

foreach ($rulesData as $idx => $rd) {
    if (findOneId('glpi_rules', ['name' => $rd['name'], 'sub_type' => 'RuleTicket']) === null) {
        $rule = new RuleTicket();
        $ruleId = (int)$rule->add([
            'entities_id'  => 0,
            'is_recursive' => 1,
            'sub_type'     => 'RuleTicket',
            'name'         => $rd['name'],
            'match'        => 'AND',
            'is_active'    => 1,
            'ranking'      => ($idx + 1) * 10,
            'description'  => '传统正则表达式关键字匹配规则（遇到模糊描述或同义词时易漏判，适合 Phase 2 用语义 Agent 替代）',
        ]);
        if ($ruleId > 0) {
            $rc = new RuleCriteria();
            $rc->add([
                'rules_id'  => $ruleId,
                'criteria'  => 'name',
                'condition' => Rule::REGEX_MATCH,
                'pattern'   => '/' . $rd['pattern'] . '/i',
            ]);
            $ra = new RuleAction();
            $ra->add([
                'rules_id'    => $ruleId,
                'action_type' => 'assign',
                'field'       => '_groups_id_assign',
                'value'       => $groupIds[$rd['group']],
            ]);
        }
    }
}

// -----------------------------------------------------------------------------
// 6. CMDB Assets (Computers & Network Equipment)
// -----------------------------------------------------------------------------
$computersData = [
    ['name' => 'erp-report-svc-01 (ERP核心报表节点)', 'serial' => 'CI-SRV-003', 'comment' => '生产环境 JDK17 / 8G Heap，月底发票批量导出易触发 GC 停顿', 'tech' => 'zhoujie'],
    ['name' => 'mysql-order-master-01 (订单MySQL主库)', 'serial' => 'CI-DB-001', 'comment' => '生产环境 MySQL 8.0.32 (32C/128G)，高峰期偶发锁等待', 'tech' => 'chenchen'],
    ['name' => 'mysql-order-replica-01 (订单只读从库)', 'serial' => 'CI-DB-002', 'comment' => '生产只读从库，BI 报表及研发脱敏排查入口', 'tech' => 'chenchen'],
    ['name' => 'k8s-prod-node-01 (生产K8s计算节点)', 'serial' => 'CI-SRV-001', 'comment' => 'Ubuntu 22.04 / 64C / 256G，运行库存与支付核心 Pod', 'tech' => 'zhoujie'],
    ['name' => 'gitlab-runner-01 (研发CI/CD构建机)', 'serial' => 'CI-SRV-005', 'comment' => '办公内网 GitLab EE Runner 节点', 'tech' => 'zhoujie'],
    ['name' => 'mbp-linxiaoxue (MacBook Pro 14 M3)', 'serial' => 'CI-WS-001', 'comment' => '研发员工林晓雪办公主力机', 'tech' => 'limin'],
];

$computerIds = [];
foreach ($computersData as $cd) {
    $cid = findOneId('glpi_computers', ['serial' => $cd['serial']]);
    if ($cid === null) {
        $comp = new Computer();
        $cid = (int)$comp->add([
            'entities_id'   => 0,
            'name'          => $cd['name'],
            'serial'        => $cd['serial'],
            'comment'       => $cd['comment'],
            'users_id_tech' => $userIds[$cd['tech']] ?? $userIds['glpi'],
        ]);
    }
    $computerIds[$cd['serial']] = $cid;
}

$netData = [
    ['name' => 'vpn-gw-sh-01 (总部Cisco SSL-VPN网关)', 'serial' => 'CI-NET-001', 'comment' => '10.10.0.1，承载全员远程接入隧道', 'tech' => 'wangqiang'],
    ['name' => 'fw-bj-core-01 (北京分部核心防火墙)', 'serial' => 'CI-NET-002', 'comment' => '10.20.0.1，外联端口开通须走审批流', 'tech' => 'wangqiang'],
];
$netIds = [];
foreach ($netData as $nd) {
    $nid = findOneId('glpi_networkequipments', ['serial' => $nd['serial']]);
    if ($nid === null) {
        $net = new NetworkEquipment();
        $nid = (int)$net->add([
            'entities_id'   => 0,
            'name'          => $nd['name'],
            'serial'        => $nd['serial'],
            'comment'       => $nd['comment'],
            'users_id_tech' => $userIds[$nd['tech']] ?? $userIds['glpi'],
        ]);
    }
    $netIds[$nd['serial']] = $nid;
}

echo "[UniOps Seeder] CMDB assets & routing rules ready.\n";

// -----------------------------------------------------------------------------
// 7. SOP Knowledge Base Articles (KnowbaseItem)
// -----------------------------------------------------------------------------
$kbArticles = [
    [
        'name' => '[SOP-01] Windows/macOS 连接公司 L2TP VPN 报错 809 / 789 排查手册',
        'answer' => "<h3>适用场景</h3><p>员工在家庭宽带或酒店网络下使用 L2TP VPN 拨号失败，弹窗提示错误 <strong>809</strong> 或 <strong>789</strong>。</p><h3>常见原因</h3><ul><li><strong>错误 809</strong>：光猫 NAT 拦截 UDP 500/4500 穿透端口，或 Windows 注册表缺少 <code>AssumeUDPEncapsulationContextOnSendRule=2</code>。</li><li><strong>错误 789</strong>：本机 IKEEXT 服务异常或与 Clash/代理客户端冲突。</li></ul><h3>处理步骤</h3><ol><li>优先切换为 <strong>Cisco AnyConnect SSL-VPN</strong>（走 TCP 443 端口不受 UDP 阻断）。</li><li>关闭本地全局代理后重拨。</li></ol>",
        'faq' => 1,
    ],
    [
        'name' => '[SOP-02] 生产环境 MySQL 连接池打满与慢查询锁等待应急指南',
        'answer' => "<h3>故障特征</h3><p>应用日志出现 <code>HikariPool-1 - Connection is not available</code> 或 <code>Too many connections</code>。</p><h3>应急诊断</h3><pre>SHOW FULL PROCESSLIST;\nSELECT * FROM information_schema.innodb_trx ORDER BY trx_started ASC LIMIT 20;</pre><p>定位阻塞时间超过 15 秒的未提交长事务，确认非核心交易后执行 <code>KILL &lt;thread_id&gt;;</code>。<strong>严禁未经审批重启生产主库！</strong></p>",
        'faq' => 0,
    ],
    [
        'name' => '[SOP-03] Kubernetes Pod 频繁 OOMKilled (Exit Code 137) 排查规范',
        'answer' => "<h3>故障识别</h3><p><code>kubectl describe pod</code> 显示 <code>Reason: OOMKilled, Exit Code: 137</code>。</p><h3>根因与规范</h3><ul><li>容器内存 limit 与 JVM <code>-Xmx</code> 比例不当，堆外内存 + Metaspace 叠加超出 cgroup 上限。</li><li>建议将 <code>-Xmx</code> 控制在容器 limits 的 <strong>65%~70%</strong>。</li></ul>",
        'faq' => 0,
    ],
    [
        'name' => '[SOP-04] 生产库只读权限与堡垒机临时授权审批规范',
        'answer' => "<h3>安全红线</h3><p>严禁业务研发直连生产主库（CI-DB-001）。排查线上异常仅限申请 <strong>只读从库（CI-DB-002）</strong> 7天临时权限，须经 DBA 审批通过后通过 Metabase 或脱敏终端查询。</p>",
        'faq' => 1,
    ],
    [
        'name' => '[SOP-05] ERP 财务发票批量导出超时 (504 Gateway Timeout) 处置指引',
        'answer' => "<h3>原因说明</h3><p>Nginx 默认 <code>proxy_read_timeout</code> 为 60s，单次导出超过 2,000 张专票会导致报表节点 FullGC 阻塞并触发 504。</p><h3>临时方案</h3><p>指导财务同学按周分批导出（单批不超过 800 张）；全月导出由 SRE 后台离线生成后加密共享。</p>",
        'faq' => 1,
    ],
    [
        'name' => '[SOP-06] Redis 认证集群大 Key / 热 Key 延迟抖动排查与安全清理',
        'answer' => "<h3>排查命令</h3><p>使用 <code>redis-cli --bigkeys -i 0.1</code> 定位大 Key。</p><h3>清理规范</h3><p>严禁对百万级 Hash 直接执行 <code>DEL</code>（会阻塞主线程），必须改用 <code>UNLINK</code> 异步释放。</p>",
        'faq' => 0,
    ],
    [
        'name' => '[SOP-07] 生产防火墙外联端口白名单开通五元组审批标准',
        'answer' => "<h3>必填五元组</h3><p>源 IP/网段、目标 IP/端口（禁止申请 ANY）、协议、有效期及安全负责人确认。所有变更须在工单内挂载审批流程。</p>",
        'faq' => 1,
    ],
    [
        'name' => '[SOP-08] 办公区 UniOps-Corp-5G Wi-Fi 频繁掉线与 802.1X 证书续期',
        'answer' => "<h3>处置要点</h3><p>检查本机企业设备证书是否已过 1 年有效期，在 macOS 描述文件中重新触发更新，或联系网络组核查 3F AP 地址池使用率。</p>",
        'faq' => 1,
    ],
];

foreach ($kbArticles as $kb) {
    $kid = findOneId('glpi_knowbaseitems', ['name' => $kb['name']]);
    if ($kid === null) {
        $item = new KnowbaseItem();
        $kid = (int)$item->add([
            'name'        => $kb['name'],
            'answer'      => $kb['answer'],
            'is_faq'      => $kb['faq'],
            'users_id'    => $userIds['glpi'],
            'entities_id' => 0,
            'is_recursive'=> 1,
            'view'        => random_int(40, 320),
        ]);
        if ($kid > 0) {
            $ek = new Entity_KnowbaseItem();
            $ek->add([
                'knowbaseitems_id' => $kid,
                'entities_id'      => 0,
                'is_recursive'     => 1,
            ]);
        }
    }
}

echo "[UniOps Seeder] Knowledge base SOP articles ready.\n";

// -----------------------------------------------------------------------------
// 8. Realistic Enterprise Tickets + Followups + Approvals + Solutions
// -----------------------------------------------------------------------------
$ticketsSeed = [
    [
        'name'       => '财务结算系统月底发票批量导出报 504 Gateway Timeout',
        'content'    => "<p>今天上午 10:15 起，财务部在 ERP 发票中心导出 11 月全量专票明细（约 3,800 条）时页面转圈 60 秒后报 <strong>504 Gateway Timeout</strong>，开票对账受阻。</p>",
        'type'       => Ticket::INCIDENT_TYPE,
        'status'     => CommonITILObject::ASSIGNED,
        'urgency'    => 5,
        'impact'     => 4,
        'priority'   => 5,
        'category'   => '应用系统故障',
        'requester'  => 'linxiaoxue',
        'tech'       => 'zhoujie',
        'group'      => '应用SRE与中间件组',
        'comp_serial'=> 'CI-SRV-003',
        'followups'  => [
            ['user' => 'zhoujie', 'private' => 1, 'text' => '已登录 erp-report-svc-01 查看 Nginx error.log：<code>upstream timed out (110: Connection timed out)</code>，JVM Heap 占用 7.6G/8G 正在持续 FullGC。'],
            ['user' => 'zhoujie', 'private' => 0, 'text' => '财务同事您好，目前已定位为单批导出数量过多引起报表服务内存高压，请先按周分批导出（单批 &lt; 800 张），SRE 正在协助后台离线导出全月包。'],
        ],
    ],
    [
        'name'       => '订单中心 MySQL 主库连接数飙升至 1980/2000，支付回调大面积超时',
        'content'    => "<p>监控告警：<code>CI-DB-001</code> Active Connections 达到 99%，支付回调日志持续报 <code>HikariPool-1 - Connection is not available</code>，疑似长事务或慢 SQL 锁表。</p>",
        'type'       => Ticket::INCIDENT_TYPE,
        'status'     => CommonITILObject::ASSIGNED,
        'urgency'    => 5,
        'impact'     => 5,
        'priority'   => 5,
        'category'   => '数据库与存储',
        'requester'  => 'linxiaoxue',
        'tech'       => 'chenchen',
        'group'      => '数据库运维组',
        'comp_serial'=> 'CI-DB-001',
        'followups'  => [
            ['user' => 'chenchen', 'private' => 1, 'text' => '执行 <code>SHOW FULL PROCESSLIST</code> 发现 42 个会话阻塞在 <code>Waiting for table metadata lock</code>，源头为一个 BI 脚本未提交的长事务，正在联系脚本负责人确认后 KILL。'],
        ],
    ],
    [
        'name'       => '申请生产订单只读从库查询权限用于排查双十一历史异常单',
        'content'    => "<p>需要临时开通 <code>mysql-order-replica-01</code> 只读查询权限 7 天，用于核对跨境订单同步遗漏，仅通过 Metabase 脱敏终端执行。</p>",
        'type'       => Ticket::DEMAND_TYPE,
        'status'     => CommonITILObject::WAITING,
        'urgency'    => 3,
        'impact'     => 3,
        'priority'   => 3,
        'category'   => '账号与权限',
        'requester'  => 'linxiaoxue',
        'tech'       => 'chenchen',
        'group'      => '数据库运维组',
        'comp_serial'=> 'CI-DB-002',
        'approval'   => ['status' => CommonITILValidation::WAITING, 'submit' => '高危数据访问：申请生产只读从库 7 天权限，请管理员与 DBA 审批。'],
        'followups'  => [
            ['user' => 'chenchen', 'private' => 1, 'text' => '已发起生产从库权限审批单，等待管理员确认后授权。'],
        ],
    ],
    [
        'name'       => '居家办公连不上公司内网 GitLab，系统弹窗报错 809',
        'content'    => "<p>在家用宽带拨公司远程隧道时一直卡在“正在验证”，随后报错 809，导致今天无法拉取 GitLab 代码。注：在公司办公网 Wi-Fi 下一切正常。</p>",
        'type'       => Ticket::INCIDENT_TYPE,
        'status'     => CommonITILObject::INCOMING,
        'urgency'    => 3,
        'impact'     => 3,
        'priority'   => 3,
        'category'   => '网络与VPN',
        'requester'  => 'linxiaoxue',
        'tech'       => 'wangqiang',
        'group'      => '网络与信息安全组',
        'net_serial' => 'CI-NET-001',
        'followups'  => [],
    ],
    [
        'name'       => '研发本地访问第三方合作方测试地址一直被重置，怀疑出口策略阻断',
        'content'    => "<p>调用外部联调地址 <code>api-sandbox.partner.com:8443</code> 报 Connection reset，标题未写 VPN/防火墙关键字，当前落入服务台人工兜底等待分拣（典型传统规则漏判案例）。</p>",
        'type'       => Ticket::INCIDENT_TYPE,
        'status'     => CommonITILObject::INCOMING,
        'urgency'    => 3,
        'impact'     => 2,
        'priority'   => 3,
        'category'   => '网络与VPN',
        'requester'  => 'linxiaoxue',
        'tech'       => 'limin',
        'group'      => 'IT服务台一线兜底组',
        'net_serial' => 'CI-NET-002',
        'followups'  => [
            ['user' => 'limin', 'private' => 1, 'text' => '【传统规则漏判示例】因工单标题未出现“防火墙/VPN”等静态关键字，被兜底到服务台一线，待人工转交网络安全组。'],
        ],
    ],
    [
        'name'       => '申请为物流回调服务开通北京核心防火墙 8443 端口白名单',
        'content'    => "<p>供应链物流回调需接收合作方节点推送，申请在 <code>fw-bj-core-01</code> 开通源 IP <code>221.130.44.0/24 -&gt; 10.20.18.9:8443</code> TCP 入站规则。</p>",
        'type'       => Ticket::DEMAND_TYPE,
        'status'     => CommonITILObject::WAITING,
        'urgency'    => 4,
        'impact'     => 4,
        'priority'   => 4,
        'category'   => '网络与VPN',
        'requester'  => 'linxiaoxue',
        'tech'       => 'wangqiang',
        'group'      => '网络与信息安全组',
        'net_serial' => 'CI-NET-002',
        'approval'   => ['status' => CommonITILValidation::WAITING, 'submit' => '生产防火墙入站白名单变更，需安全评估及管理员审批。'],
        'followups'  => [],
    ],
    [
        'name'       => '库存同步微服务 Pod 夜间频繁无故重启，应用日志无异常堆栈',
        'content'    => "<p>凌晨 02:00 起 <code>inventory-sync-worker</code> 每 3 小时重启一次，进程直接退出。</p>",
        'type'       => Ticket::INCIDENT_TYPE,
        'status'     => CommonITILObject::SOLVED,
        'urgency'    => 4,
        'impact'     => 4,
        'priority'   => 4,
        'category'   => '应用系统故障',
        'requester'  => 'linxiaoxue',
        'tech'       => 'zhoujie',
        'group'      => '应用SRE与中间件组',
        'comp_serial'=> 'CI-SRV-001',
        'solution'   => '排查 kubectl describe pod 为 OOMKilled (Exit Code 137)，因 JVM -Xmx 占满容器 2G 上限未留堆外空间。已扩容至 4Gi 并设定 -Xmx2560m，观察 12 小时稳定。',
        'followups'  => [
            ['user' => 'zhoujie', 'private' => 1, 'text' => '确认是 cgroup OOMKilled (137)，已参照 SOP-03 完成 JVM 参数调优并恢复。'],
        ],
    ],
    [
        'name'       => 'GitLab CI 流水线打包镜像报错 No space left on device',
        'content'    => "<p>前端及后端合并 MR 后构建全部失败，提示磁盘空间已满。</p>",
        'type'       => Ticket::INCIDENT_TYPE,
        'status'     => CommonITILObject::CLOSED,
        'urgency'    => 4,
        'impact'     => 3,
        'priority'   => 4,
        'category'   => '应用系统故障',
        'requester'  => 'linxiaoxue',
        'tech'       => 'zhoujie',
        'group'      => '应用SRE与中间件组',
        'comp_serial'=> 'CI-SRV-005',
        'solution'   => '已清理 Runner 节点 180GB 悬空 Docker build cache 并配置每日自动清理定时任务。',
        'followups'  => [],
    ],
    [
        'name'       => 'MacBook Pro 外接 4K 显示器画面闪烁且系统卡顿',
        'content'    => "<p>工位 Type-C 扩展坞连接显示器后分辨率异常降级，影响研发日常编码。</p>",
        'type'       => Ticket::INCIDENT_TYPE,
        'status'     => CommonITILObject::ASSIGNED,
        'urgency'    => 2,
        'impact'     => 2,
        'priority'   => 2,
        'category'   => '终端设备与办公软件',
        'requester'  => 'linxiaoxue',
        'tech'       => 'limin',
        'group'      => 'IT服务台一线兜底组',
        'comp_serial'=> 'CI-WS-001',
        'followups'  => [
            ['user' => 'limin', 'private' => 0, 'text' => '已安排备用的雷电4直连线缆，下午送至工位更换测试。'],
        ],
    ],
    [
        'name'       => '申请临时关闭堡垒机测试账号 MFA 校验以便脚本自动化登录',
        'content'    => "<p>调试定时巡检脚本时觉得二次验证码麻烦，申请临时关闭某运维测试号 MFA。</p>",
        'type'       => Ticket::DEMAND_TYPE,
        'status'     => CommonITILObject::CLOSED,
        'urgency'    => 2,
        'impact'     => 3,
        'priority'   => 2,
        'category'   => '账号与权限',
        'requester'  => 'linxiaoxue',
        'tech'       => 'wangqiang',
        'group'      => '网络与信息安全组',
        'approval'   => ['status' => CommonITILValidation::REFUSED, 'submit' => '申请关闭测试账号 MFA', 'decision' => '违反等保安全基线，已驳回！请改为申请受控 API Service Token。'],
        'solution'   => '安全审批已驳回关闭 MFA 请求，已引导申请人改用受控 API Token。',
        'followups'  => [],
    ],
];

foreach ($ticketsSeed as $ts) {
    $tid = findOneId('glpi_tickets', ['name' => $ts['name']]);
    if ($tid !== null) {
        continue;
    }

    $ticket = new Ticket();
    $tid = (int)$ticket->add([
        'entities_id'         => 0,
        'name'                => $ts['name'],
        'content'             => $ts['content'],
        'type'                => $ts['type'],
        'status'              => $ts['status'],
        'urgency'             => $ts['urgency'],
        'impact'              => $ts['impact'],
        'priority'            => $ts['priority'],
        'itilcategories_id'   => $catIds[$ts['category']] ?? 0,
        'users_id_recipient'  => $userIds[$ts['requester']] ?? $userIds['glpi'],
        '_users_id_requester' => $userIds[$ts['requester']] ?? $userIds['glpi'],
        '_users_id_assign'    => $userIds[$ts['tech']] ?? $userIds['glpi'],
        '_groups_id_assign'   => $groupIds[$ts['group']] ?? 0,
    ]);

    if ($tid <= 0) {
        continue;
    }

    if (!empty($ts['comp_serial']) && isset($computerIds[$ts['comp_serial']])) {
        $it = new Item_Ticket();
        $it->add([
            'itemtype'   => 'Computer',
            'items_id'   => $computerIds[$ts['comp_serial']],
            'tickets_id' => $tid,
        ]);
    }
    if (!empty($ts['net_serial']) && isset($netIds[$ts['net_serial']])) {
        $it = new Item_Ticket();
        $it->add([
            'itemtype'   => 'NetworkEquipment',
            'items_id'   => $netIds[$ts['net_serial']],
            'tickets_id' => $tid,
        ]);
    }

    foreach ($ts['followups'] as $fu) {
        $f = new ITILFollowup();
        $f->add([
            'itemtype'   => 'Ticket',
            'items_id'   => $tid,
            'users_id'   => $userIds[$fu['user']] ?? $userIds['glpi'],
            'is_private' => $fu['private'],
            'content'    => '<p>' . $fu['text'] . '</p>',
        ]);
    }

    if (!empty($ts['approval'])) {
        $val = new TicketValidation();
        $val->add([
            'entities_id'        => 0,
            'tickets_id'         => $tid,
            'users_id'           => $userIds[$ts['requester']] ?? $userIds['glpi'],
            'itemtype_target'    => 'User',
            'items_id_target'    => $userIds['glpi'],
            'users_id_validate'  => $userIds['glpi'],
            'comment_submission' => $ts['approval']['submit'],
            'comment_validation' => $ts['approval']['decision'] ?? '',
            'status'             => $ts['approval']['status'],
        ]);
    }

    if (!empty($ts['solution'])) {
        $sol = new ITILSolution();
        $sol->add([
            'itemtype' => 'Ticket',
            'items_id' => $tid,
            'users_id' => $userIds[$ts['tech']] ?? $userIds['glpi'],
            'content'  => '<p>' . $ts['solution'] . '</p>',
            'status'   => CommonITILValidation::ACCEPTED,
        ]);
    }
}

echo "[UniOps Seeder] Tickets, followups, approvals & solutions ready.\n";

// -----------------------------------------------------------------------------
// 9. Reserved Phase 2 API Client & Outgoing Webhook Hook
// -----------------------------------------------------------------------------
if (findOneId('glpi_apiclients', ['name' => 'Phase2-Python-AI-Sidecar']) === null) {
    $client = new APIClient();
    $client->add([
        'entities_id'  => 0,
        'is_recursive' => 1,
        'name'         => 'Phase2-Python-AI-Sidecar',
        'is_active'    => 1,
        'dolog_method' => 1,
        'app_token'    => 'uops_glpi_phase2_demo_app_token_2026',
        'comment'      => '预留给 Phase 2 Python AI Sidecar / MCP Server 调用的 REST API 客户端凭证',
    ]);
}

if (findOneId('glpi_webhooks', ['name' => 'Phase2-AI-Sidecar-Ticket-Hook']) === null) {
    $wh = new Webhook();
    $wh->add([
        'entities_id'         => 0,
        'is_recursive'        => 1,
        'name'                => 'Phase2-AI-Sidecar-Ticket-Hook',
        'itemtype'            => 'Ticket',
        'event'               => 'new',
        'http_method'         => 'POST',
        'url'                 => 'http://ai-sidecar:9000/hooks/glpi',
        'secret'              => 'whsec_glpi_phase2_demo_secret',
        'use_default_payload' => 1,
        'sent_try'            => 3,
        'is_active'           => 0, // Disabled until Phase 2 Python Sidecar container is started
        'log_in_item_history' => 1,
        'comment'             => '【Phase 2 旁路预留钩子】当新工单创建时推送 JSON 至 Python AI Sidecar 进行语义分派与 SOP 推荐（启用前请先启动旁路服务）',
    ]);
}

echo "[UniOps Seeder] Phase 2 API Client & Webhook placeholder ready.\n";

// -----------------------------------------------------------------------------
// 10. Deterministic API User Token for glpi & Auto-Enable aisidecar Plugin
// -----------------------------------------------------------------------------
$glpiAdminId = $userIds['glpi'] ?? 2;
// GLPI 12 encrypts `api_token` at rest, so it MUST be written through the User object.
// A raw SQL update stores a plaintext token that can never authenticate (Auth::login
// decrypts the stored value before comparing), which breaks the AI sidecar API client.
$adminUser = new User();
if ($adminUser->getFromDB($glpiAdminId)) {
    $adminUser->update([
        'id'        => $glpiAdminId,
        'api_token' => 'uops_glpi_phase2_demo_user_token_2026',
    ]);
} else {
    echo "[UniOps Seeder] WARNING: glpi admin user not found, API token not configured.\n";
}

$plugin = new Plugin();
$plugin->checkStates(true);
$pluginId = findOneId('glpi_plugins', ['directory' => 'aisidecar']);
if ($pluginId !== null) {
    $pluginRow = $DB->request(['FROM' => 'glpi_plugins', 'WHERE' => ['id' => $pluginId]])->current();
    $state = (int)($pluginRow['state'] ?? Plugin::NOTINSTALLED);
    if ($state === Plugin::NOTINSTALLED) {
        $plugin->install($pluginId);
    }
    $pluginRow = $DB->request(['FROM' => 'glpi_plugins', 'WHERE' => ['id' => $pluginId]])->current();
    if ((int)($pluginRow['state'] ?? 0) !== Plugin::ACTIVATED) {
        $plugin->activate($pluginId);
    }
    echo "[UniOps Seeder] aisidecar plugin installed & activated.\n";
} else {
    echo "[UniOps Seeder] aisidecar plugin directory not mounted; skipped activation.\n";
}

echo "[UniOps Seeder] Showcase initialization completed!\n";
