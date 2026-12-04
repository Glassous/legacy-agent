<?php

declare(strict_types=1);

use Glpi\Plugin\Hooks;

define('PLUGIN_AISIDECAR_VERSION', '0.1.0');

function plugin_init_aisidecar(): void
{
    global $PLUGIN_HOOKS;

    $PLUGIN_HOOKS['csrf_compliant']['aisidecar'] = true;

    $PLUGIN_HOOKS[Hooks::ITEM_ADD]['aisidecar'] = [
        'Ticket' => 'plugin_aisidecar_item_add',
    ];
    $PLUGIN_HOOKS[Hooks::ITEM_UPDATE]['aisidecar'] = [
        'Ticket' => 'plugin_aisidecar_item_update',
    ];

    $PLUGIN_HOOKS[Hooks::ADD_CSS]['aisidecar'] = ['css/aisidecar.css'];
    $PLUGIN_HOOKS[Hooks::ADD_JAVASCRIPT]['aisidecar'] = ['js/aisidecar.js'];
}

function plugin_version_aisidecar(): array
{
    return [
        'name'         => 'AI Agent Sidecar',
        'version'      => PLUGIN_AISIDECAR_VERSION,
        'author'       => 'UniOps Legacy-Agent Demo',
        'license'      => 'MIT',
        'homepage'     => 'https://github.com',
        'requirements' => [
            'glpi' => [
                'min' => '10.0',
                'max' => '12.99',
            ],
        ],
    ];
}

function plugin_aisidecar_check_prerequisites(): bool
{
    return true;
}

function plugin_aisidecar_check_config(bool $verbose = false): bool
{
    return true;
}
