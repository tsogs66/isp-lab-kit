<?php
/*
 * MOCK of pfSense config.inc - TEST ONLY.
 * Serialization and parsing use the REAL xmlparse.inc (dump_xml_config / parse_xml_config) and the REAL
 * config_*_path / array_*_path helpers, all copied from pfSense RELENG_2_7_2 (see extract-real.py).
 * write_config() mimics the real one: dump -> write -> re-parse; on a parse failure the previous
 * config is restored (logged as "CONFIG RESTORED") exactly like the real restore_backup path.
 *
 * Env: KIT_MOCK_CFG   state file (XML). Created from KIT_MOCK_INIT (JSON) if missing.
 *      MOCK_NO_PATHFN do not define config_get_path/config_set_path (tests the global $config fallback)
 *      MOCK_NO_REVFN  do not define make_config_revision_entry
 */
function mock_log($m) { file_put_contents(getenv('KIT_MOCK_CFG') . '.calls', $m . "\n", FILE_APPEND); }
function log_error($m) { mock_log('log_error: ' . $m); }
function file_notice($id, $msg, $name = '', $link = '') { mock_log("file_notice: $msg"); }
function get_config_user() { return 'root@mock'; }

/* pfSense's global $g, as globals.inc sets it (only the keys write_config() needs) */
global $g;
$g = ['xml_rootobj' => 'pfsense', 'conf_path' => '/cf/conf', 'cf_conf_path' => '/cf/conf', 'product_label' => 'pfSense'];
if (getenv('MOCK_BREAK_G')) { $g = ['name' => 'ISP5_GW', 'interface' => 'opt4']; }   /* what the v1 script did to $g */
require_once(__DIR__ . '/real-globals-fns.inc');
if (getenv('MOCK_CORRUPT_DUMP')) { $GLOBALS['custom_listtags'] = ['address']; }   /* makes parse(dump(x)) != x */
require_once(__DIR__ . '/real-xmlparse.inc');
require_once(__DIR__ . '/real-util-paths.inc');

function mock_snapshot($cfg) {
    file_put_contents(getenv('KIT_MOCK_CFG') . '.json', json_encode($cfg, JSON_PRETTY_PRINT));
}

$mock_state = getenv('KIT_MOCK_CFG');
if (!file_exists($mock_state)) {
    $initf = getenv('KIT_MOCK_INIT');
    $raw = file_get_contents($initf);
    if (ltrim($raw)[0] === '<') {          /* an exported config.xml: use it byte for byte */
        file_put_contents($mock_state, $raw);
    } else {                               /* JSON fixture */
        file_put_contents($mock_state, dump_xml_config(json_decode($raw, true), 'pfsense'));
    }
}
global $config;
$config = parse_xml_config($mock_state, 'pfsense');
if ($config == -1) { die("mock: initial config does not parse\n"); }
mock_snapshot($config);

if (!getenv('MOCK_NO_PATHFN')) {
    require_once(__DIR__ . '/real-config-paths.inc');
    mock_log('using config_get_path/config_set_path');
} else {
    mock_log('using global $config fallback');
}
if (!getenv('MOCK_NO_REVFN')) {
    function make_config_revision_entry($desc = null, $override_user = null) {
        $username = empty($override_user) ? get_config_user() : $override_user;
        $revision = array();
        $revision['time'] = time();
        if (!empty($desc)) { $revision['description'] = "{$username}: " . $desc; }
        $revision['username'] = $username;
        return $revision;
    }
}

function write_config($desc = "Unknown", $backup = true, $write_config_only = false) {
    global $config, $g;   /* like the real write_config() */
    $state = getenv('KIT_MOCK_CFG');
    copy($state, $state . '.prev');
    $rev = function_exists('make_config_revision_entry') ? make_config_revision_entry($desc)
         : ['time' => time(), 'description' => $desc, 'username' => 'x'];
    $config['revision'] = $rev;
    $xml = dump_xml_config($config, g_get('xml_rootobj'));      /* real code path: root name comes from $g */
    file_put_contents($state, $xml);
    $new = parse_xml_config($state, g_get('xml_rootobj'));
    if ($new == -1) {
        copy($state, $state . '.bad');
        copy($state . '.prev', $state);
        $config = parse_xml_config($state, g_get('xml_rootobj'));
        mock_log('CONFIG RESTORED (new config did not parse)');
        return false;
    }
    $config = $new;
    mock_snapshot($config);
    mock_log('write_config: ' . $desc);
    return true;
}
function mark_subsystem_dirty($s) {}
function clear_subsystem_dirty($s) { mock_log('clear_subsystem_dirty ' . $s); }
