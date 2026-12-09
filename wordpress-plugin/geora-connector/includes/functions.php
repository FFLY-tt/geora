<?php
/**
 * Plain functions of the geora connector. They use no WordPress function, so tests/run.php can run them without WordPress.
 */

if ( ! defined( 'GEORA_CONNECTOR_VERSION' ) ) {
	define( 'GEORA_CONNECTOR_VERSION', '1.1.0' );
}

/**
 * Check a JSON-LD text. Returns the text written again in a safe form, or null when it is not valid JSON, is not an object,
 * or has no @type. The safe form cannot close a script tag: < > and & are written as unicode escapes.
 */
function geora_clean_jsonld( $text ) {
	if ( ! is_string( $text ) || '' === trim( $text ) || strlen( $text ) > 200000 ) {
		return null;
	}
	$data = json_decode( $text, true );
	if ( ! is_array( $data ) || ( array_keys( $data ) === range( 0, count( $data ) - 1 ) && count( $data ) > 0 ) ) {
		return null; // a list, or not an object
	}
	if ( empty( $data['@type'] ) && empty( $data['@graph'] ) ) {
		return null;
	}
	$flags = JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE | JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT;
	$out   = json_encode( $data, $flags );
	return false === $out ? null : $out;
}

/**
 * The stored value of a page is a JSON object that maps a ticket type to its JSON-LD object. Returns the list of safe JSON texts.
 * A text that is not valid is left out, so one bad entry never breaks the page.
 */
function geora_jsonld_texts( $stored ) {
	$map = is_string( $stored ) ? json_decode( $stored, true ) : null;
	if ( ! is_array( $map ) ) {
		return array();
	}
	$texts = array();
	foreach ( $map as $key => $data ) {
		if ( ! is_string( $key ) || ! is_array( $data ) ) {
			continue;
		}
		$clean = geora_clean_jsonld( json_encode( $data ) );
		if ( null !== $clean ) {
			$texts[] = $clean;
		}
	}
	return $texts;
}

/** The script tags for a stored value. Empty string when there is nothing valid to print. */
function geora_jsonld_tags( $stored ) {
	$html = '';
	foreach ( geora_jsonld_texts( $stored ) as $text ) {
		$html .= '<script type="application/ld+json">' . $text . "</script>\n";
	}
	return $html;
}

/** Add or replace one entry of the stored map. Returns the new stored text, or null when the data is not valid. */
function geora_merge_jsonld( $stored, $key, $data ) {
	if ( ! is_string( $key ) || ! preg_match( '/^[a-z_]{1,40}$/', $key ) || ! is_array( $data ) ) {
		return null;
	}
	if ( null === geora_clean_jsonld( json_encode( $data ) ) ) {
		return null;
	}
	$map = is_string( $stored ) ? json_decode( $stored, true ) : array();
	if ( ! is_array( $map ) ) {
		$map = array();
	}
	$map[ $key ] = $data;
	return json_encode( $map, JSON_UNESCAPED_SLASHES | JSON_UNESCAPED_UNICODE );
}

/** True when a request path is the llms.txt file at the top of the site (the site may live in a folder: $home_path is that folder). */
function geora_is_llms_path( $path, $home_path = '' ) {
	$path = strtok( (string) $path, '?' );
	$base = '/' . trim( (string) $home_path, '/' );
	$base = '/' === $base ? '' : $base;
	return $path === $base . '/llms.txt';
}

/** The text of an llms.txt file is plain text only, at most 200000 characters. Returns the cleaned text or null. */
function geora_clean_llms( $text ) {
	if ( ! is_string( $text ) || '' === trim( $text ) || strlen( $text ) > 200000 ) {
		return null;
	}
	return str_replace( "\r\n", "\n", $text );
}

/** A page description is one line of plain text, at most 320 characters. Returns the cleaned text or null. */
function geora_clean_description( $text ) {
	if ( ! is_string( $text ) ) {
		return null;
	}
	$text = trim( preg_replace( '/\s+/', ' ', strip_tags( $text ) ) );
	// Characters are counted, not bytes: other alphabets use more than one byte for a letter.
	return ( '' === $text || preg_match_all( '/./u', $text ) > 320 ) ? null : $text;
}

/** The meta tag for a description. The text is escaped for an attribute. */
function geora_meta_tag( $description ) {
	$clean = geora_clean_description( $description );
	return null === $clean ? '' : '<meta name="description" content="' . htmlspecialchars( $clean, ENT_QUOTES, 'UTF-8' ) . "\">\n";
}
