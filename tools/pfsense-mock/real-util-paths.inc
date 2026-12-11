<?php
/* REAL array_*_path helpers, verbatim from pfSense RELENG_2_7_2 src/etc/inc/util.inc */
function array_get_path(array &$arr, string $path, $default = null) {
	$vpath = explode('/', $path);
	$el = $arr;
	foreach ($vpath as $key) {
		if (mb_strlen($key) == 0) {
			continue;
		}
		if (is_array($el) && array_key_exists($key, $el)) {
			$el = $el[$key];
		} else {
			return ($default);
		}
	}

	if (($default !== null) && ($el === '')) {
		return ($default);
	}

	return ($el);
}

/*
 * Initialize an arbitrary array multiple levels deep only if unset
 * @param $arr top of array
 * @param $path string path with '/' separators
 */
function array_init_path(mixed &$arr, ?string $path)
{
	if (!is_array($arr)) {
		$arr = [];
	}
	if (is_null($path)) {
		return;
	}
	$tmp = &$arr;
	foreach (explode('/', $path) as $key) {
		if (!is_array($tmp[$key])) {
			$tmp[$key] = [];
		}
		$tmp = &$tmp[$key];
	}
}

/**
 * Set a value by path in a nested array, creating arrays for intermediary keys
 * as necessary. If the path cannot be reached because an intermediary exists
 * but is not empty or an array, return $default.
 * @param $arr array value to search
 * @param $path string path with '/' separators
 * @param $value mixed
 * @param $default mixed value to return if the path is not found
 * @returns mixed $val or $default if the path prefix does not exist
 */
function array_set_path(array &$arr, string $path, $value, $default = null) {
	$vpath = explode('/', $path);
	$vkey = null;
	do {
		$vkey = array_pop($vpath);
	} while (mb_strlen($vkey) == 0);
	if ($vkey == null) {
		return ($default);
	}
	$el =& $arr;
	foreach ($vpath as $key) {
		if (mb_strlen($key) == 0) {
			continue;
		}
		if (array_key_exists($key, $el) && !empty($el[$key])) {
			if (!is_array($el[$key])) {
					return ($default);
			}
		} else {
				$el[$key] = [];
		}
		$el =& $el[$key];
	}
	$el[$vkey] = $value;
	return ($value);
}

/**
 * Determine whether a path in a nested array has a non-null value keyed by
 * $enable_key.
 * @param $arr array value to search
 * @param $path string path with '/' separators
 * @param $enable_key string an optional alternative key value for the enable key
 * @returns bool true if $enable_key exists in the array at $path, and has a
 * non-null value, otherwise false
 */
function array_path_enabled(array &$arr, string $path, $enable_key = "enable") {
	$el = array_get_path($arr, $path, []);
	if (is_array($el) && isset($el[$enable_key])) {
		return (true);
	}
	return (false);
}

/**
 * Remove a key from the nested array by path.
 * @param $arr array value to search
 * @param $path string path with '/' separators
 * @returns array copy of the removed value or null
 */
function array_del_path(array &$arr, string $path) {
	$vpath = explode('/', $path);
	$vkey = array_pop($vpath);
	$el =& $arr;
	foreach($vpath as $key) {
		if (mb_strlen($key) == 0) {
			continue;
		}
		if (is_array($el) && array_key_exists($key, $el)) {
			$el =& $el[$key];
		} else {
			return null;
		}
	}

	if (!(is_array($el) && array_key_exists($vkey, $el))) {
		return null;
	}

	$ret = $el[$vkey];
	unset($el[$vkey]);
	return ($ret);
}
