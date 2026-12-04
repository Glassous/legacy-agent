<?php

declare(strict_types=1);

function plugin_aisidecar_install(): bool
{
    return true;
}

function plugin_aisidecar_uninstall(): bool
{
    return true;
}

function plugin_aisidecar_is_from_sidecar_api(): bool
{
    $appToken = $_SERVER['HTTP_APP_TOKEN'] ?? '';
    $expected = getenv('AI_GLPI_APP_TOKEN') ?: 'uops_glpi_phase2_demo_app_token_2026';
    return $appToken !== '' && hash_equals($expected, $appToken);
}

function plugin_aisidecar_send_event(string $event, CommonDBTM $item): void
{
    if (PHP_SAPI === 'cli' || plugin_aisidecar_is_from_sidecar_api()) {
        return;
    }

    $sidecarUrl = rtrim(getenv('AI_SIDECAR_URL') ?: 'http://ai-sidecar:9000', '/');
    $secret = getenv('AI_WEBHOOK_SECRET') ?: 'whsec_glpi_phase2_demo_secret';

    $payload = json_encode([
        'event'    => $event,
        'itemtype' => $item->getType(),
        'items_id' => (int)$item->getID(),
        'status'   => $item->fields['status'] ?? null,
        'type'     => $item->fields['type'] ?? 1,
    ], JSON_UNESCAPED_UNICODE);

    if ($payload === false) {
        return;
    }

    $ts = (string)time();
    $sig = hash_hmac('sha256', $payload . $ts, $secret);

    $ch = curl_init($sidecarUrl . '/hooks/glpi');
    if ($ch === false) {
        return;
    }
    curl_setopt_array($ch, [
        CURLOPT_POST           => true,
        CURLOPT_POSTFIELDS     => $payload,
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_CONNECTTIMEOUT => 1,
        CURLOPT_TIMEOUT        => 2,
        CURLOPT_HTTPHEADER     => [
            'Content-Type: application/json',
            'X-GLPI-timestamp: ' . $ts,
            'X-GLPI-signature: ' . $sig,
        ],
    ]);
    @curl_exec($ch);
    curl_close($ch);
}

function plugin_aisidecar_item_add(CommonDBTM $item): void
{
    plugin_aisidecar_send_event('new', $item);
}

function plugin_aisidecar_item_update(CommonDBTM $item): void
{
    plugin_aisidecar_send_event('update', $item);
}
