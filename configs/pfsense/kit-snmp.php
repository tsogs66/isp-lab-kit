<?php
/*
 * ISP lab kit - turn on pfSense bsnmpd (v2c only; CE has no SNMPv3) and open UDP 161
 * for LibreNMS. Secrets come from /tmp/kit-snmp.env, which this script deletes.
 * It never prints the community.
 *
 *   php /tmp/kit-snmp.php check
 *   php /tmp/kit-snmp.php apply
 *
 * Env file (KEY=value):
 *   SNMP_RO=...
 *   ROLE=edge|home
 *   APPLY_FILTER=yes|no     edge MAIN only: extend alias S2_DST (or add a pass rule)
 *
 * pfSense CE bsnmpd is community-only. MikroTik, VyOS and Linux get SNMPv3 from the shell scripts.
 */
if (PHP_SAPI !== 'cli') { exit("Run this from a shell: php kit-snmp.php check|apply\n"); }
if (getenv('KIT_PF_INC')) { set_include_path(getenv('KIT_PF_INC') . PATH_SEPARATOR . get_include_path()); }
require_once('config.inc');
require_once('util.inc');
require_once('functions.inc');
require_once('filter.inc');
foreach (['services.inc', 'interfaces.inc'] as $kit_inc) {
    if (stream_resolve_include_path($kit_inc) !== false) { require_once($kit_inc); }
}
unset($kit_inc);

function kn_get($path, $default = null)
{
    if (function_exists('config_get_path')) { return config_get_path($path, $default); }
    global $config;
    $c = $config;
    foreach (explode('/', $path) as $k) {
        if (!is_array($c) || !isset($c[$k])) { return $default; }
        $c = $c[$k];
    }
    return $c;
}
function kn_set($path, $value)
{
    if (function_exists('config_set_path')) { config_set_path($path, $value); return; }
    global $config;
    $keys = explode('/', $path);
    $last = array_pop($keys);
    $c = &$config;
    foreach ($keys as $k) {
        if (!isset($c[$k]) || !is_array($c[$k])) { $c[$k] = []; }
        $c = &$c[$k];
    }
    $c[$last] = $value;
}
function kn_env($path)
{
    $out = [];
    foreach (file($path, FILE_IGNORE_NEW_LINES) as $line) {
        if ($line === '' || $line[0] === '#') { continue; }
        $p = strpos($line, '=');
        if ($p === false) { continue; }
        $out[substr($line, 0, $p)] = substr($line, $p + 1);
    }
    return $out;
}
function kn_iface($descr)
{
    $want = strtolower($descr);
    foreach ((array)kn_get('interfaces', []) as $key => $ifc) {
        if (strtolower(trim((string)($ifc['descr'] ?? ''))) === $want) { return (string)$key; }
    }
    return null;
}
function kn_enabled()
{
    $e = kn_get('snmpd/enable', null);
    return $e !== null && $e !== false;
}
function kn_main($argv)
{
    $mode = $argv[1] ?? 'check';
    if (!in_array($mode, ['check', 'apply'], true)) { fwrite(STDERR, "Usage: php kit-snmp.php check|apply\n"); exit(1); }
    global $config;
    if (!is_array($config)) { fwrite(STDERR, "pfSense config is not loaded\n"); exit(1); }
    $envp = '/tmp/kit-snmp.env';
    if (!is_readable($envp)) { fwrite(STDERR, "missing $envp\n"); exit(1); }
    $env = kn_env($envp);
    @unlink($envp);
    $community = (string)($env['SNMP_RO'] ?? '');
    $role = (string)($env['ROLE'] ?? 'edge');
    $do_filter = (($env['APPLY_FILTER'] ?? 'no') === 'yes');
    if ($community === '' || !in_array($role, ['edge', 'home'], true)) {
        fwrite(STDERR, "env needs SNMP_RO and ROLE=edge|home\n"); exit(1);
    }
    $have = (string)kn_get('snmpd/rocommunity', '');
    echo 'snmp_enable=' . (kn_enabled() ? 'on' : 'off') . "\n";
    echo 'community_ok=' . (hash_equals($community, $have) ? 'yes' : 'no') . "\n";
    echo 'v3=unsupported' . "\n";   // pfSense CE bsnmpd has no SNMPv3

    $edge_ok = 'n/a';
    if ($role === 'edge') {
        $edge_ok = 'no';
        foreach ((array)kn_get('aliases/alias', []) as $a) {
            if (($a['name'] ?? '') !== 'S2_DST') { continue; }
            $bits = preg_split('/\s+/', trim((string)($a['address'] ?? '')));
            if (in_array('10.60.0.2', $bits, true) && in_array('10.60.0.3', $bits, true)) { $edge_ok = 'yes'; }
        }
        if ($edge_ok !== 'yes') {
            foreach ((array)kn_get('filter/rule', []) as $r) {
                if (($r['descr'] ?? '') === 'LibreNMS SNMP to this firewall') { $edge_ok = 'yes'; }
            }
        }
        echo "edge_snmp_dst=$edge_ok\n";
    }
    $home_ok = 'n/a';
    if ($role === 'home') {
        $home_ok = 'no';
        foreach ((array)kn_get('filter/rule', []) as $r) {
            if (($r['descr'] ?? '') === 'LibreNMS SNMP to this firewall') { $home_ok = 'yes'; }
        }
        echo "home_rule=$home_ok\n";
    }
    if ($mode === 'check') { exit(0); }

    $before = $config;
    $changes = [];
    if (!kn_enabled() || !hash_equals($community, $have) || (string)kn_get('snmpd/pollport', '') !== '161') {
        kn_set('snmpd/enable', '');
        kn_set('snmpd/rocommunity', $community);
        kn_set('snmpd/pollport', '161');
        kn_set('snmpd/syslocation', 'lab');
        kn_set('snmpd/syscontact', 'isp-lab');
        $changes[] = 'snmpd';
    }
    if ($role === 'edge' && $do_filter && $edge_ok !== 'yes') {
        $aliases = (array)kn_get('aliases/alias', []);
        $found = false;
        foreach ($aliases as $i => $a) {
            if (($a['name'] ?? '') !== 'S2_DST') { continue; }
            $found = true;
            $bits = preg_split('/\s+/', trim((string)($a['address'] ?? '')), -1, PREG_SPLIT_NO_EMPTY);
            foreach (['10.60.0.2', '10.60.0.3'] as $ip) {
                if (!in_array($ip, $bits, true)) { $bits[] = $ip; }
            }
            $aliases[$i]['address'] = implode(' ', $bits);
        }
        if ($found) {
            kn_set('aliases/alias', $aliases);
            $changes[] = 's2_dst';
        } else {
            $svc = kn_iface('SERVICES');
            if ($svc === null) { fwrite(STDERR, "SERVICES interface not found and S2_DST alias is missing\n"); exit(1); }
            kn_insert_rule($svc);
            $changes[] = 'snmp_rule';
        }
    }
    if ($role === 'home' && $home_ok !== 'yes') {
        $wan = kn_iface('WAN');
        if ($wan === null) { fwrite(STDERR, "WAN interface not found on home pfSense\n"); exit(1); }
        kn_insert_rule($wan);
        $changes[] = 'home_rule';
    }
    if (!$changes) { echo "changed=none\n"; exit(0); }

    foreach (['dump_xml_config', 'parse_xml_config', 'g_get'] as $fn) {
        if (!function_exists($fn)) {
            $config = $before;
            fwrite(STDERR, "pfSense function $fn() missing - refusing to write\n");
            exit(1);
        }
    }
    $root = g_get('xml_rootobj');
    $tmp = tempnam(sys_get_temp_dir(), 'kitsnmp');
    $parsed = null;
    try {
        file_put_contents($tmp, dump_xml_config($config, $root));
        $parsed = parse_xml_config($tmp, $root);
    } catch (Throwable $e) { $parsed = null; }
    @unlink($tmp);
    if (!is_array($parsed)) {
        $config = $before;
        fwrite(STDERR, "ERROR - new config does not parse back; nothing was changed\n");
        exit(1);
    }
    write_config('ISP lab kit: LibreNMS SNMP (' . implode(',', $changes) . ')');
    try {
        if (in_array('snmpd', $changes, true) && function_exists('services_snmpd_configure')) { services_snmpd_configure(); }
        if (function_exists('filter_configure')) { filter_configure(); }
    } catch (Throwable $e) {
        echo 'WARNING: reload failed: ' . $e->getMessage() . "\n";
    }
    echo 'changed=' . implode(',', $changes) . "\n";
    exit(0);
}
function kn_insert_rule($iface)
{
    $rules = (array)kn_get('filter/rule', []);
    $max = 1000;
    foreach ($rules as $r) {
        $t = (int)($r['tracker'] ?? 0);
        if ($t > $max) { $max = $t; }
    }
    $rule = [
        'tracker' => (string)($max + 1),
        'type' => 'pass',
        'interface' => $iface,
        'ipprotocol' => 'inet',
        'protocol' => 'udp',
        'source' => ['address' => '10.60.0.32'],
        'destination' => ['network' => '(self)', 'port' => '161'],
        'descr' => 'LibreNMS SNMP to this firewall',
        'created' => ['time' => (string)time(), 'username' => 'isp-lab'],
        'updated' => ['time' => (string)time(), 'username' => 'isp-lab'],
    ];
    $out = [];
    $placed = false;
    foreach ($rules as $r) {
        if (!$placed && (($r['interface'] ?? '') === $iface)) { $out[] = $rule; $placed = true; }
        $out[] = $r;
    }
    if (!$placed) { $out[] = $rule; }
    kn_set('filter/rule', $out);
}
kn_main($argv);
