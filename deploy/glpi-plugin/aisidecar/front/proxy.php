<?php

declare(strict_types=1);

Session::checkLoginUser();

$sidecarUrl     = rtrim(getenv('AI_SIDECAR_URL') ?: 'http://ai-sidecar:9000', '/');
$identitySecret = getenv('AI_IDENTITY_SECRET') ?: 'aisec_glpi_phase2_demo_identity_2026';

$action   = (string)($_GET['action'] ?? '');
$ticketId = (int)($_GET['ticket_id'] ?? 0);
$threadId = preg_replace('/[^a-zA-Z0-9_\-]/', '', (string)($_GET['thread_id'] ?? ''));
$actionId = preg_replace('/[^a-zA-Z0-9]/', '', (string)($_GET['action_id'] ?? ''));
$kind     = preg_replace('/[^a-zA-Z0-9_\-]/', '', (string)($_GET['kind'] ?? ''));

$rawBody = file_get_contents('php://input') ?: '';

/**
 * Build the signed identity headers for a sidecar call.
 *
 * The sidecar re-derives the caller identity from these headers only; the browser can
 * never spoof a user id or a right, because the payload is HMAC-signed with a secret
 * that only GLPI and the sidecar share.
 */
function aisidecar_identity_headers(string $method, string $path, string $body, string $secret): array
{
    $rights = [
        'ticket_read'            => Session::haveRight('ticket', READ),
        'ticket_read_all'        => Session::haveRight('ticket', Ticket::READALL),
        'ticket_read_group'      => Session::haveRight('ticket', Ticket::READGROUP),
        'ticket_read_assign'     => Session::haveRight('ticket', Ticket::READASSIGN),
        'ticket_update'          => Session::haveRight('ticket', UPDATE),
        'ticket_create'          => Session::haveRight('ticket', CREATE),
        'ticket_assign'          => Session::haveRight('ticket', Ticket::ASSIGN),
        'ticket_own'             => Session::haveRight('ticket', Ticket::OWN),
        'ticket_change_priority' => Session::haveRight('ticket', Ticket::CHANGEPRIORITY),
        'ticket_readnote'        => Session::haveRight('ticket', READNOTE),
        'ticket_updatenote'      => Session::haveRight('ticket', UPDATENOTE),
        'knowbase_read'          => Session::haveRight('knowbase', READ),
        'knowbase_update'        => Session::haveRight('knowbase', UPDATE),
        'computer_read'          => Session::haveRight('computer', READ),
        'networking_read'        => Session::haveRight('networking', READ),
    ];

    $identity = [
        'user_id'   => (int)Session::getLoginUserID(),
        'name'      => (string)($_SESSION['glpiname'] ?? ''),
        'realname'  => trim((string)($_SESSION['glpifirstname'] ?? '') . ' ' . (string)($_SESSION['glpirealname'] ?? '')),
        'profile'   => (string)($_SESSION['glpiactiveprofile']['name'] ?? ''),
        'interface' => (string)($_SESSION['glpiactiveprofile']['interface'] ?? ''),
        'groups'    => array_map('intval', array_keys($_SESSION['glpigroups'] ?? [])),
        'entity_id' => (int)($_SESSION['glpiactive_entity'] ?? 0),
        'rights'    => $rights,
    ];

    $identityB64 = rtrim(strtr(base64_encode(json_encode($identity, JSON_UNESCAPED_UNICODE)), '+/', '-_'), '=');
    $timestamp   = (string)time();
    $canonical   = 'v1|' . $timestamp . '|' . strtoupper($method) . '|' . $path . '|'
        . hash('sha256', $body) . '|' . $identityB64;
    $signature   = hash_hmac('sha256', $canonical, $secret);

    return [
        'Content-Type: application/json',
        'X-AI-Identity: ' . $identityB64,
        'X-AI-Timestamp: ' . $timestamp,
        'X-AI-Signature: ' . $signature,
    ];
}

if ($action === 'stream' && $ticketId > 0) {
    @ini_set('output_buffering', 'off');
    @ini_set('zlib.output_compression', '0');
    header('Content-Type: text/event-stream; charset=utf-8');
    header('Cache-Control: no-cache');
    header('X-Accel-Buffering: no');
    while (ob_get_level() > 0) {
        ob_end_flush();
    }

    $path = "/agents/stream/{$ticketId}";
    $ch   = curl_init($sidecarUrl . $path);
    curl_setopt_array($ch, [
        CURLOPT_RETURNTRANSFER => false,
        CURLOPT_CONNECTTIMEOUT => 3,
        CURLOPT_TIMEOUT        => 0,
        CURLOPT_HTTPHEADER     => aisidecar_identity_headers('GET', $path, '', $identitySecret),
        CURLOPT_WRITEFUNCTION  => function ($ch, $data) {
            echo $data;
            flush();
            return strlen($data);
        },
    ]);
    @curl_exec($ch);
    curl_close($ch);
    exit;
}

header('Content-Type: application/json; charset=utf-8');

$method     = 'GET';
$targetPath = '';

switch ($action) {
    case 'state':
        $targetPath = "/agents/state/{$ticketId}";
        break;
    case 'whoami':
        $targetPath = '/chat/whoami';
        break;
    case 'chat_history':
        $targetPath = '/chat/history';
        break;
    case 'audit':
        $targetPath = '/audit';
        break;
    case 'preflight':
        $method     = 'POST';
        $targetPath = '/agents/preflight';
        break;
    case 'chat':
        $method     = 'POST';
        $targetPath = '/chat';
        break;
    case 'chat_confirm':
        $method     = 'POST';
        $targetPath = "/chat/actions/{$actionId}/confirm";
        break;
    case 'chat_reject':
        $method     = 'POST';
        $targetPath = "/chat/actions/{$actionId}/reject";
        break;
    case 'triage':
    case 'diagnose':
    case 'compliance':
    case 'distill':
    case 'supervise':
        $method     = 'POST';
        $targetPath = "/agents/{$action}/{$ticketId}";
        break;
    case 'ops':
        $method     = 'POST';
        $targetPath = "/agents/ops/{$kind}";
        break;
    case 'resume':
        $method     = 'POST';
        $targetPath = "/agents/resume/{$threadId}";
        break;
    default:
        http_response_code(400);
        echo json_encode(['error' => 'Unsupported action']);
        exit;
}

$query = '';
if ($action === 'chat_history' && $ticketId > 0) {
    $query = '?ticket_id=' . $ticketId;
}
if ($action === 'audit') {
    $query = '?limit=50' . ($ticketId > 0 ? '&ticket_id=' . $ticketId : '');
}

$bodyToSend = $method === 'POST' ? ($rawBody !== '' ? $rawBody : '{}') : '';

$ch   = curl_init($sidecarUrl . $targetPath . $query);
$opts = [
    CURLOPT_CUSTOMREQUEST  => $method,
    CURLOPT_RETURNTRANSFER => true,
    CURLOPT_CONNECTTIMEOUT => 3,
    CURLOPT_TIMEOUT        => 60,
    CURLOPT_HTTPHEADER     => aisidecar_identity_headers($method, $targetPath, $bodyToSend, $identitySecret),
];
if ($method === 'POST') {
    $opts[CURLOPT_POSTFIELDS] = $bodyToSend;
}
curl_setopt_array($ch, $opts);
$resp     = curl_exec($ch);
$httpCode = curl_getinfo($ch, CURLINFO_HTTP_CODE) ?: 502;
curl_close($ch);

http_response_code($httpCode);
echo $resp !== false ? $resp : json_encode(['error' => 'Sidecar unreachable']);
