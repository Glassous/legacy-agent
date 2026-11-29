<?php
// Non-invasive demo showcase extensions:
// 1. Force Simplified Chinese (zh_CN) on login and unauthenticated pages regardless of browser locale.
// 2. Record real visitor HTTP/API activity timestamp (excluding CLI cron, /status.php healthcheck,
//    and /front/cron.php background ping) so sandbox-watchdog accurately detects 30m inactivity.
if (PHP_SAPI !== 'cli') {
    $_SERVER['HTTP_ACCEPT_LANGUAGE'] = 'zh-CN,zh;q=0.9';

    $reqPath = parse_url($_SERVER['REQUEST_URI'] ?? '', PHP_URL_PATH) ?: '';
    if ($reqPath !== '/status.php' && $reqPath !== '/front/cron.php') {
        $marker = '/var/glpi/files/_tmp/last_user_activity.ts';
        $now = time();
        $prev = @is_file($marker) ? (int)@file_get_contents($marker) : 0;
        if ($now - $prev >= 10) {
            @file_put_contents($marker, (string)$now, LOCK_EX);
        }
    }
}
