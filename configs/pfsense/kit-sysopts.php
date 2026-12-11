<?php
/*
 * ISP lab kit - small pfSense CE 2.7.x helper: system options that are NOT synced by XMLRPC,
 * plus read-only checks used by scripts/all-in-one.sh.   (hand-written; apply-rules.php is generated)
 *
 *   php /tmp/kit-sysopts.php check     print key=value lines, change nothing (also home_nets_alias / h2_src / h3_src = ok|old|missing)
 *   php /tmp/kit-sysopts.php apply     set what is missing (MAIN), then print the same lines again
 *   php /tmp/kit-sysopts.php apply-sys same, but only the two per-unit settings below (use this on BACKUP:
 *                                      its rules come from MAIN by XMLRPC, never edit them there)
 *
 * Settings handled by "apply" (both are per-unit, they do not sync to BACKUP):
 *   <system><gw_down_kill_states>down</gw_down_kill_states>   System > Advanced > Miscellaneous >
 *        State Killing on Gateway Failure = "Kill states for all gateways which are down"
 *        (pfSense 2.7.2 system_advanced_misc.inc: none | down | all; "down" is the one we want)
 *   <unbound><forwarding></forwarding>                       Services > DNS Resolver > Enable Forwarding Mode
 * "apply" also DISABLES an enabled SERVICES rule that lets 10.60.0.40 reach 10.99.0.2/.3 on 443 (rule S7 stays
 * disabled by default; test-paths.sh needs that path blocked). It never adds or deletes rules or aliases. Same safety net as apply-rules.php: the new config is serialized with
 * pfSense's own dump_xml_config(), parsed back, compared, and only then written.
 */
if (PHP_SAPI !== 'cli') { exit("Run this from a shell: php kit-sysopts.php check|apply\n"); }
if (getenv('KIT_PF_INC')) { set_include_path(getenv('KIT_PF_INC') . PATH_SEPARATOR . get_include_path()); }
require_once('config.inc');
require_once('util.inc');
require_once('functions.inc');
require_once('filter.inc');
foreach (['gwlb.inc', 'interfaces.inc', 'unbound.inc'] as $kit_inc) {
    if (stream_resolve_include_path($kit_inc) !== false) { require_once($kit_inc); }
}
unset($kit_inc);

function ks_get($path, $default = null)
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
function ks_set($path, $value)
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
function ks_svc_key()
{
    foreach ((array)ks_get('interfaces', []) as $key => $ifc) {
        if (strtolower(trim((string)($ifc['descr'] ?? ''))) === 'services') { return (string)$key; }
    }
    return null;
}
/* S7-like rule: pass tcp 10.60.0.40 -> (10.99.0.2 | 10.99.0.3 | alias S7_DST) :443 on SERVICES */
function ks_is_s7($r)
{
    return ($r['type'] ?? '') === 'pass' && ($r['protocol'] ?? '') === 'tcp'
        && ($r['source']['address'] ?? '') === '10.60.0.40'
        && in_array($r['destination']['address'] ?? '', ['S7_DST', '10.99.0.2', '10.99.0.3'], true)
        && ($r['destination']['port'] ?? '') === '443';
}
/* S11b-like rule: pass icmp echo 10.60.0.40 -> any via GW_HOME on SERVICES (hand-made or [KIT S11b]) */
function ks_is_s11b($r)
{
    return ($r['type'] ?? '') === 'pass' && ($r['protocol'] ?? '') === 'icmp'
        && ($r['source']['address'] ?? '') === '10.60.0.40'
        && array_key_exists('any', (array)($r['destination'] ?? []))
        && ($r['gateway'] ?? '') === 'GW_HOME';
}
function ks_state()
{
    $gk = ks_get('system/gw_down_kill_states', null);
    $ub = ks_get('unbound', []);
    $fwd = is_array($ub) && array_key_exists('forwarding', $ub) && $ub['forwarding'] !== false && $ub['forwarding'] !== null;
    $svc = ks_svc_key();
    $s11b = 'missing'; $s7 = 'disabled'; $n = 0;
    foreach ((array)ks_get('filter/rule', []) as $r) {
        if (strpos((string)($r['descr'] ?? ''), '[KIT ') === 0) { $n++; }
        if ($svc === null || ($r['interface'] ?? '') !== $svc) { continue; }
        if (ks_is_s11b($r)) {
            if (!isset($r['disabled'])) { $s11b = 'present'; } elseif ($s11b === 'missing') { $s11b = 'disabled'; }
        }
        if (ks_is_s7($r) && !isset($r['disabled'])) { $s7 = 'enabled'; }
    }
    return [
        'gw_down_kill_states' => ($gk === null || $gk === '') ? 'unset' : (string)$gk,
        'dns_forwarding'      => $fwd ? 'on' : 'off',
        'rule_S11b'           => $s11b,
        'rule_S7'             => $s7,
        'kit_rules'           => (string)$n,
        /* 10 Dec 2026: H2/H3 fix - source of H2 and H3 is the helper alias H2_SRC / H3_SRC = "HOME_NETS 10.41.0.4/32",
           HOME_NETS = the six home VLAN /24s. "old" = still the old 10.40.0.0/22 10.44.0.0/22 entries. */
        'home_nets_alias'     => ks_alias_state('HOME_NETS', '10.40.0.0/24 10.42.0.0/24 10.43.0.0/24 10.44.0.0/24 10.45.0.0/24 10.46.0.0/24'),
        'h2_src'              => ks_alias_state('H2_SRC', 'HOME_NETS 10.41.0.4/32'),
        'h3_src'              => ks_alias_state('H3_SRC', 'HOME_NETS 10.41.0.4/32'),
    ];
}
/* ok | old | missing  (entries compared as a set, order does not matter) */
function ks_alias_state($name, $want)
{
    foreach ((array)ks_get('aliases/alias', []) as $a) {
        if (($a['name'] ?? '') !== $name) { continue; }
        $have = preg_split('/\s+/', trim((string)($a['address'] ?? '')), -1, PREG_SPLIT_NO_EMPTY);
        $exp = explode(' ', $want);
        sort($have); sort($exp);
        return $have === $exp ? 'ok' : 'old';
    }
    return 'missing';
}
function ks_print($st)
{
    foreach ($st as $k => $v) { echo "$k=$v\n"; }
}
function ks_main($argv)
{
    $mode = $argv[1] ?? 'check';
    if (!in_array($mode, ['check', 'apply', 'apply-sys'], true)) { exit("Usage: php kit-sysopts.php check|apply|apply-sys\n"); }
    global $config;
    if (!is_array($config)) { fwrite(STDERR, "pfSense config is not loaded\n"); exit(1); }
    $st = ks_state();
    if ($mode === 'check') { ks_print($st); exit(0); }

    $before = $config;
    $changes = [];
    if ($st['gw_down_kill_states'] !== 'down') {
        ks_set('system/gw_down_kill_states', 'down');
        $changes[] = 'gw_down_kill_states=down';
    }
    if ($st['dns_forwarding'] !== 'on') {
        ks_set('unbound/forwarding', '');
        $changes[] = 'dns_forwarding=on';
    }
    if ($mode === 'apply' && $st['rule_S7'] === 'enabled') {
        $svc = ks_svc_key();
        $rules = (array)ks_get('filter/rule', []);
        foreach ($rules as $i => $r) {
            if (($r['interface'] ?? '') === $svc && ks_is_s7($r) && !isset($r['disabled'])) { $rules[$i]['disabled'] = ''; }
        }
        ks_set('filter/rule', $rules);
        $changes[] = 'rule_S7=disabled';
    }
    if (!$changes) { echo "changed=none\n"; ks_print($st); exit(0); }

    /* validate: serialize + parse back, like write_config() will */
    foreach (['dump_xml_config', 'parse_xml_config', 'g_get'] as $fn) {
        if (!function_exists($fn)) { $config = $before; fwrite(STDERR, "pfSense function $fn() missing - refusing to write\n"); exit(1); }
    }
    $root = g_get('xml_rootobj');
    $tmp = tempnam(sys_get_temp_dir(), 'kitsys');
    try {
        file_put_contents($tmp, dump_xml_config($config, $root));
        $parsed = parse_xml_config($tmp, $root);
    } catch (Throwable $e) { $parsed = null; }
    @unlink($tmp);
    $bad = [];
    if (!is_array($parsed)) { $bad[] = 'new config does not parse back'; }
    else {
        if (in_array('gw_down_kill_states=down', $changes, true) && (($parsed['system']['gw_down_kill_states'] ?? '') !== 'down')) { $bad[] = 'gw_down_kill_states lost in the XML round trip'; }
        if (in_array('dns_forwarding=on', $changes, true) && !(is_array($parsed['unbound'] ?? null) && array_key_exists('forwarding', $parsed['unbound']))) { $bad[] = 'DNS forwarding lost in the XML round trip'; }
        if (count((array)($parsed['filter']['rule'] ?? [])) !== count((array)ks_get('filter/rule', []))) { $bad[] = 'rule count differs after the round trip'; }
    }
    if ($bad) { $config = $before; fwrite(STDERR, "ERROR - nothing was changed:\n  - " . implode("\n  - ", $bad) . "\n"); exit(1); }

    write_config('ISP lab kit: ' . implode(', ', $changes));
    $after = ks_state();
    if ($after['gw_down_kill_states'] !== 'down' || $after['dns_forwarding'] !== 'on' || ($mode === 'apply' && $after['rule_S7'] === 'enabled')) {
        fwrite(STDERR, "ERROR: write_config() did not keep the change (pfSense restored its backup)\n"); exit(2);
    }
    try {
        if (in_array('dns_forwarding=on', $changes, true) && function_exists('services_unbound_configure')) {
            services_unbound_configure();
            if (function_exists('clear_subsystem_dirty')) { clear_subsystem_dirty('unbound'); }
        }
        if ((in_array('gw_down_kill_states=down', $changes, true) || in_array('rule_S7=disabled', $changes, true)) && function_exists('filter_configure')) { filter_configure(); }
    } catch (Throwable $e) { echo "WARNING: reload failed: " . $e->getMessage() . "\n"; }
    echo 'changed=' . implode(',', $changes) . "\n";
    ks_print($after);
    exit(0);
}
ks_main($argv);
