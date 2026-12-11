<?php
/* php check-xml.php file.xml [other.xml]
 * Parses with pfSense's REAL xmlparse.inc, dumps it back with the real dump_xml_config() and reports whether the
 * text is identical (i.e. the file is exactly what pfSense itself would have written). With a second file:
 * also compares the parsed filter/aliases of both (ignoring tracker, created, updated, detail). */
function log_error($m) { echo "log_error: $m\n"; }
require __DIR__ . '/real-xmlparse.inc';
function load($f) {
    $c = parse_xml_config($f, 'pfsense');
    if (!is_array($c)) { echo "FAIL parse $f\n"; exit(1); }
    return $c;
}
$c = load($argv[1]);
$txt = file_get_contents($argv[1]);
$dump = dump_xml_config($c, 'pfsense');
echo basename($argv[1]) . ": parsed OK (" . count($c) . " top-level sections); dump(parse(file)) " . ($dump === $txt ? "== file, byte for byte" : "DIFFERS from file (" . strlen($dump) . " vs " . strlen($txt) . " bytes)") . "\n";
if ($dump !== $txt) {
    $a = explode("\n", $txt); $b = explode("\n", $dump);
    for ($i = 0; $i < min(count($a), count($b)); $i++) { if ($a[$i] !== $b[$i]) { echo "first difference at line " . ($i + 1) . ":\n  file: " . substr($a[$i], 0, 120) . "\n  dump: " . substr($b[$i], 0, 120) . "\n"; break; } }
}
if (isset($argv[2])) {
    $d = load($argv[2]);
    $norm = function ($cfg) {
        $o = ['rules' => [], 'aliases' => []];
        foreach ($cfg['filter']['rule'] as $r) { unset($r['tracker'], $r['created'], $r['updated']); $o['rules'][] = $r; }
        foreach ($cfg['aliases']['alias'] as $a) { unset($a['detail']); $o['aliases'][$a['name']] = $a; }
        ksort($o['aliases']);
        return $o;
    };
    $x = $norm($c); $y = $norm($d);
    echo "filter rules equal: " . ($x['rules'] === $y['rules'] ? 'YES' : 'NO') . " (" . count($x['rules']) . " vs " . count($y['rules']) . ")\n";
    echo "aliases equal: " . ($x['aliases'] === $y['aliases'] ? 'YES' : 'NO') . " (" . count($x['aliases']) . " vs " . count($y['aliases']) . ")\n";
}
