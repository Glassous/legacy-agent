<?php

declare(strict_types=1);

Session::checkLoginUser();

$sidecarUrl = rtrim(getenv('AI_SIDECAR_URL') ?: 'http://ai-sidecar:9000', '/');
$action = (string)($_GET['action'] ?? '');
$ticketId = (int)($_GET['ticket_id'] ?? 0);
$threadId = preg_replace('/[^a-zA-Z0-9_\-]/', '', (string)($_GET['thread_id'] ?? ''));

if ($action === 'stream' && $ticketId > 0) {
    @ini_set('output_buffering', 'off');
    @ini_set('zlib.output_compression', '0');
    header('Content-Type: text/event-stream; charset=utf-8');
    header('Cache-Control: no-cache');
    header('X-Accel-Buffering: no');
    while (ob_get_level() > 0) {
        ob_end_flush();
    }

    $ch = curl_init("{$sidecarUrl}/agents/stream/{$ticketId}");
    curl_setopt_array($ch, [
        CURLOPT_RETURNTRANSFER => false,
        CURLOPT_CONNECTTIMEOUT => 3,
        CURLOPT_TIMEOUT        => 0,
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

$method = 'GET';
$targetPath = '';
$rawBody = file_get_contents('php://input') ?: '';

switch ($action) {
    case 'state':
        $targetPath = "/agents/state/{$ticketId}";
        break;
    case 'preflight':
        $method = 'POST';
        $targetPath = '/agents/preflight';
        break;
    case 'triage':
    case 'diagnose':
    case 'compliance':
    case 'distill':
        $method = 'POST';
        $targetPath = "/agents/{$action}/{$ticketId}";
        break;
    case 'resume':
        $method = 'POST';
        $targetPath = "/agents/resume/{$threadId}";
        break;
    default:
        http_response_code(400);
        echo json_encode(['error' => 'Unsupported action']);
        exit;
}

$ch = curl_init($sidecarUrl . $targetPath);
$opts = [
    CURLOPT_CUSTOMREQUEST  => $method,
    CURLOPT_RETURNTRANSFER => true,
    CURLOPT_CONNECTTIMEOUT => 3,
    CURLOPT_TIMEOUT        => 25,
    CURLOPT_HTTPHEADER     => ['Content-Type: application/json'],
];
if ($method === 'POST' && $rawBody !== '') {
    $opts[CURLOPT_POSTFIELDS] = $rawBody;
}
curl_setopt_array($ch, $opts);
$resp = curl_exec($ch);
$httpCode = curl_getinfo($ch, CURLINFO_HTTP_CODE) ?: 502;
curl_close($ch);

http_response_code($httpCode);
echo $resp !== false ? $resp : json_encode(['error' => 'Sidecar unreachable']);
