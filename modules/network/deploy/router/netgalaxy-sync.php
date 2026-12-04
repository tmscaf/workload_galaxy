<?php
// Copyright (C) 2026 Troy Scafuro
// SPDX-License-Identifier: AGPL-3.0-only
/*
 * Network Galaxy block-list sync for pfSense. Runs from cron every minute as root.
 *
 * Pulls the addresses you blocked in Network Galaxy, checks every line again here, and loads what
 * passes into the pfBlockerNG table pfB_NetGalaxy_v4 (pfBlockerNG's "NetGalaxy" list, Deny Both,
 * reads a copy, /var/db/pfblockerng/netgalaxy.txt, on its hourly update, so the table survives filter reloads and reboots).
 * On each fetch it reports the hash of the list it has loaded, so the app knows what is in force.
 *
 * It also reports who is connected to the VPN: the OpenVPN server's own client list (user, real
 * address, tunnel address, data totals, connected since), read through pfSense's
 * openvpn_get_active_servers() and posted to <app>/api/v1/vpn-status with the same token. Read-only:
 * nothing about the VPN is changed. A failure here never stops the block-list sync below.
 *
 * The router trusts nothing from the app: a line is loaded only if it is a single IPv4 address or
 * a range no wider than /24, is a public internet address, and does not touch any address of this
 * router, its networks or its gateways, or anything in /root/netgalaxy/protect. At most 2000 lines.
 *
 * Whole countries are a part of the list of their own, after a "# country XX" line: thousands of
 * ranges each, far wider than a /24. They are asked for, and loaded, only while ALLOW_COUNTRIES
 * below is true. Each of those lines is checked the same way, may be no wider than a /8, may not
 * touch any private or reserved range either, and there may be at most 150000 of them. Set
 * ALLOW_COUNTRIES to false and this router never loads anything wider than a /24, whatever the app sends.
 *
 * A list with countries in it is loaded only if the firewall's tables have room for it twice over, counting what
 * the other tables hold: pf keeps two copies of every table while it reloads its rules, and a firewall that cannot
 * reload its rules is worse than a country that is not blocked. Short of room, nothing is changed and the app is told.
 *
 * Files: /root/netgalaxy/url (the list's address), /root/netgalaxy/token (mode 600),
 *        /root/netgalaxy/protect (optional, one CIDR per line), /var/db/netgalaxy/ (state).
 *
 * TESTED ON ONE ROUTER ONLY: a Netgate 3100 (32-bit ARM, 2 GB) running pfSense Plus 23.09.1 (PHP 8.2) with
 * pfBlockerNG. Other models, pfSense CE and other versions have not been tried. This script runs as root and
 * changes what the firewall blocks: read it first, and install it at your own discretion and risk. Country blocks
 * in particular load thousands of ranges; on a router with little memory, leave ALLOW_COUNTRIES false.
 */
const TABLE = 'pfB_NetGalaxy_v4';
const DIR = '/var/db/netgalaxy';
const MAX_LINES = 2000;
const MIN_PREFIX = 24;
const ALLOW_COUNTRIES = true;
const COUNTRY_MAX_LINES = 150000;
const COUNTRY_MIN_PREFIX = 8;
const FEED = '/var/db/pfblockerng/netgalaxy.txt';
const PFCTL = '/sbin/pfctl';

function readf($p) { return is_readable($p) ? trim(file_get_contents($p)) : ''; }
function logmsg($m) { openlog('netgalaxy-sync', LOG_PID, LOG_USER); syslog(LOG_NOTICE, $m); closelog(); }

$url = readf('/root/netgalaxy/url');
$token = readf('/root/netgalaxy/token');
if ($url === '' || $token === '') { exit(0); }
@mkdir(DIR, 0750, true);

// ---- VPN status (who is connected right now)
require_once('config.inc');
try {
    require_once('openvpn.inc');
    $servers = [];
    foreach (openvpn_get_active_servers() as $srv) {
        $conns = [];
        foreach ((array)($srv['conns'] ?? []) as $c) {
            $conns[] = array_intersect_key((array)$c, array_flip(['common_name', 'user_name', 'remote_host', 'virtual_addr',
                'bytes_recv', 'bytes_sent', 'connect_time_unix', 'cipher']));
        }
        $servers[] = ['name' => $srv['name'] ?? '', 'port' => $srv['port'] ?? '', 'mode' => $srv['mode'] ?? '', 'conns' => $conns];
    }
    $vpnurl = preg_replace('#/blocklist(\?.*)?$#', '/vpn-status', $url);
    if ($vpnurl !== $url) {
        $vctx = stream_context_create(['http' => ['method' => 'POST', 'timeout' => 10, 'ignore_errors' => true,
            'header' => "Content-Type: application/json\r\nX-NetGalaxy-Token: $token\r\n",
            'content' => json_encode(['at' => time(), 'servers' => $servers])]]);
        @file_get_contents($vpnurl, false, $vctx);
    }
} catch (Throwable $e) {
    logmsg('vpn status report failed: ' . $e->getMessage());
}

$have = readf(DIR . '/applied.hash');
$rejected = readf(DIR . '/rejected');
$skipped = readf(DIR . '/skipped');
// What is reported with each fetch: the list this router has loaded (its hash after the checks here, and the hash
// of it as it was fetched), how many lines were refused, and whether the firewall could not load the last one.
$ctx = stream_context_create(['http' => ['timeout' => 30, 'ignore_errors' => true]]);
$q = http_build_query(['token' => $token, 'have' => $have, 'rejected' => $rejected === '' ? null : $rejected,
    'saw' => substr(readf(DIR . '/raw.hash'), 0, 16), 'countries' => ALLOW_COUNTRIES ? 1 : null,
    'skipped' => $skipped === '' ? null : $skipped, 'failed' => is_file(DIR . '/failed') ? 1 : null]);
$body = @file_get_contents($url . (strpos($url, '?') === false ? '?' : '&') . $q, false, $ctx);
$status = isset($http_response_header[0]) ? $http_response_header[0] : '';
if ($body === false || strpos($status, ' 200') === false) { exit(0); }   // app down: keep what is loaded

$raw = hash('sha256', $body);
if ($raw === readf(DIR . '/raw.hash') && $have !== '') { exit(0); }      // nothing changed since last time

// ---- what may never be blocked: every address, network and gateway of this router
require_once('interfaces.inc');
require_once('gwlb.inc');
$protect = [];
foreach (get_configured_interface_list() as $if) {
    $ip = get_interface_ip($if);
    $bits = get_interface_subnet($if);
    if (is_ipaddrv4($ip)) {
        $protect[] = $ip . '/32';
        if (is_numeric($bits)) { $protect[] = gen_subnet($ip, $bits) . '/' . $bits; }
    }
    $gw = get_interface_gateway($if);
    if (is_ipaddrv4($gw)) { $protect[] = $gw . '/32'; }
}
foreach (explode("\n", readf('/root/netgalaxy/protect')) as $l) { if (is_subnetv4(trim($l)) || is_ipaddrv4(trim($l))) { $protect[] = trim($l); } }

function range4($cidr) {
    if (strpos($cidr, '/') === false) { $cidr .= '/32'; }
    list($ip, $bits) = explode('/', $cidr);
    $start = ip2long($ip) & (-1 << (32 - (int)$bits));
    return [$start, $start + (1 << (32 - (int)$bits)) - 1];
}
$guards = array_map('range4', $protect);
// A country's range is wide enough to reach across private and reserved space, so none of it may be touched either.
$reserved = array_map('range4', ['0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8', '169.254.0.0/16', '172.16.0.0/12',
    '192.0.0.0/24', '192.168.0.0/16', '198.18.0.0/15', '224.0.0.0/4', '240.0.0.0/4']);
$global = defined('FILTER_FLAG_GLOBAL_RANGE') ? FILTER_FLAG_GLOBAL_RANGE : (FILTER_FLAG_NO_PRIV_RANGE | FILTER_FLAG_NO_RES_RANGE);

$ok = []; $bad = 0; $wide = []; $left = 0; $country = false;
foreach (explode("\n", $body) as $line) {
    $t = trim($line);
    if ($t === '') { continue; }
    if ($t[0] === '#') { if (strpos($t, '# country ') === 0) { $country = true; } continue; }
    $parts = explode('/', $t);
    $bits = count($parts) === 2 ? $parts[1] : '32';
    $min = $country ? COUNTRY_MIN_PREFIX : MIN_PREFIX;
    if (count($parts) > 2 || !ctype_digit($bits) || (int)$bits < $min || (int)$bits > 32
        || !filter_var($parts[0], FILTER_VALIDATE_IP, FILTER_FLAG_IPV4 | $global)) { if ($country) { $left++; } else { $bad++; } continue; }
    list($s, $e) = range4($t);
    foreach ($guards as $g) { if ($s <= $g[1] && $g[0] <= $e) { if ($country) { $left++; } else { $bad++; } continue 2; } }
    if (!$country) {
        if (count($ok) < MAX_LINES) { $ok[] = $t; } else { $bad++; }
        continue;
    }
    foreach ($reserved as $g) { if ($s <= $g[1] && $g[0] <= $e) { $left++; continue 2; } }
    if (ALLOW_COUNTRIES && count($wide) < COUNTRY_MAX_LINES) { $wide[] = $t; } else { $left++; }
}
$clean = implode('', array_map(function ($l) { return $l . "\n"; }, array_merge($ok, $wide)));
if ($wide) {
    // ---- room for a country: the firewall's limit on table entries against what every other table holds
    $limit = 0; $others = 0; $name = '';
    exec(PFCTL . ' -sm 2>/dev/null', $lim);
    foreach ($lim as $l) { if (preg_match('/^table-entries\s+hard limit\s+(\d+)/', trim($l), $m)) { $limit = (int)$m[1]; } }
    exec(PFCTL . ' -vvsT 2>/dev/null', $tabs);
    foreach ($tabs as $l) {
        if ($l !== '' && $l[0] !== "\t" && $l[0] !== ' ') { $f = preg_split('/\s+/', trim($l)); $name = $f[1] ?? ''; }     // "-pa-r--  name"
        elseif ($name !== TABLE && preg_match('/^\s*Addresses:\s+(\d+)/', $l, $m)) { $others += (int)$m[1]; }
    }
    $need = 2 * ($others + count($ok) + count($wide));
    if ($limit > 0 && $need > $limit) {
        $why = sprintf('not enough room in the firewall\'s tables for the countries: %d entries with the other tables, twice over for a reload is %d, the limit is %d',
            $others + count($ok) + count($wide), $need, $limit);
        file_put_contents(DIR . '/failed', $why);
        logmsg($why . '; nothing changed');
        exit(1);
    }
}
file_put_contents(DIR . '/blocklist.txt.new', $clean);
exec(PFCTL . ' -t ' . TABLE . ' -T replace -f ' . escapeshellarg(DIR . '/blocklist.txt.new') . ' 2>&1', $out, $rc);
if ($rc !== 0) {
    // Most likely the firewall's table is full (System > Advanced > Firewall & NAT > Firewall Maximum Table Entries).
    // What was loaded before stays loaded; the app is told at the next fetch.
    file_put_contents(DIR . '/failed', implode(' ', $out));
    logmsg('pfctl failed: ' . implode(' ', $out));
    exit(1);
}
@unlink(DIR . '/failed');
rename(DIR . '/blocklist.txt.new', DIR . '/blocklist.txt');
// The file pfBlockerNG's NetGalaxy list reads (it only reads its own folders). It always holds 192.0.2.1, an
// address reserved for documentation that is never used on the internet: pfBlockerNG drops the list's firewall
// rules while the list is empty, and it filters out loopback placeholders such as 127.1.7.7.
file_put_contents(FEED, "192.0.2.1\n" . $clean);
file_put_contents(DIR . '/applied.hash', substr(hash('sha256', $clean), 0, 16));
file_put_contents(DIR . '/raw.hash', $raw);
file_put_contents(DIR . '/rejected', (string)$bad);
file_put_contents(DIR . '/skipped', (string)$left);
logmsg(sprintf('loaded %d blocked address(es)%s into %s%s%s', count($ok), $wide ? sprintf(' and %d country range(s)', count($wide)) : '',
    TABLE, $bad ? ", refused $bad" : '', $left ? ", left out $left country range(s)" : ''));
