<?php
/* REAL config_*_path wrappers, verbatim from RELENG_2_7_2 config.lib.inc */
function config_get_path(string $path, $default = null) {
	global $config;
	return(array_get_path($config, $path, $default));
}

/**
 * Set a value by path in the config, creating arrays for intermediary keys as
 * necessary. If the path cannot be reached because an intermediary exists but
 * is not empty or an array, return $default.
 * @param $path string path with '/' separators
 * @param $val mixed
 * @param $default mixed value to return if the path is not found
 * @returns mixed $val or $default if the path prefix does not exist
 */
function config_set_path(string $path, $value, $default = null) {
	global $config;
	return (array_set_path($config, $path, $value, $default));
}

/**
 * Determine whether a path in the config has a non-null value keyed by
 * $enable_key. Some parts of the config historically identify services as
 * enabled by having a key to a non-null value named 'enable', and checking it
 * with isset(). This can be counter-intuitive as isset() will return true if
 * the array element is any non-null value that evaluates to false.
 * @param $path string path with '/' separators
 * @param $enable_key string an optional alternative key value for the enable key
 * @returns bool true if $enable_key exists in the array at $path, and has a
 * non-null value, otherwise false.
 */
function config_path_enabled(string $path, $enable_key = "enable") {
	global $config;
	return (array_path_enabled($config, $path, $enable_key));
}

/**
 * Remove a key from the config by path
 * @param $path string path with '/' separators
 * @returns array copy of the removed value or null
 */
function config_del_path(string $path) {
	global $config;
	return (array_del_path($config, $path));
}
