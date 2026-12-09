<?php
/**
 * Tests of the plain functions. They need no WordPress and no test framework: run `php tests/run.php`. Exit code 1 on a failure.
 */

require_once __DIR__ . '/../includes/functions.php';

$failures = 0;
function check( $name, $ok ) {
	global $failures;
	if ( ! $ok ) {
		$failures++;
		fwrite( STDERR, "FAIL: $name\n" );
	}
}

// JSON-LD
check( 'a valid object is kept', null !== geora_clean_jsonld( '{"@type":"Organization","name":"Acme"}' ) );
check( 'broken json is refused', null === geora_clean_jsonld( '{"@type":' ) );
check( 'a list is refused', null === geora_clean_jsonld( '[{"@type":"Organization"}]' ) );
check( 'an object with no type is refused', null === geora_clean_jsonld( '{"name":"Acme"}' ) );
check( 'empty is refused', null === geora_clean_jsonld( '' ) && null === geora_clean_jsonld( null ) );
$evil = geora_clean_jsonld( '{"@type":"Organization","name":"</script><script>alert(1)</script>"}' );
check( 'a script tag in a value cannot close the tag', null !== $evil && false === stripos( $evil, '</script' ) && false === strpos( $evil, '<' ) );
check( 'the escaped value still decodes to the same text', json_decode( $evil, true )['name'] === '</script><script>alert(1)</script>' );

// The stored map
$stored = geora_merge_jsonld( '', 'organization_schema', array( '@type' => 'Organization', 'name' => 'Acme' ) );
check( 'a first entry is stored', is_string( $stored ) );
$stored = geora_merge_jsonld( $stored, 'faq_schema', array( '@type' => 'FAQPage', 'mainEntity' => array() ) );
check( 'two entries are kept side by side', 2 === count( json_decode( $stored, true ) ) );
$again = geora_merge_jsonld( $stored, 'organization_schema', array( '@type' => 'Organization', 'name' => 'Acme' ) );
check( 'the same entry again changes nothing', $again === $stored );
$changed = geora_merge_jsonld( $stored, 'organization_schema', array( '@type' => 'Organization', 'name' => 'Acme Two' ) );
check( 'a new value replaces the old one', 2 === count( json_decode( $changed, true ) ) && json_decode( $changed, true )['organization_schema']['name'] === 'Acme Two' );
check( 'a bad key is refused', null === geora_merge_jsonld( $stored, '../x', array( '@type' => 'Organization' ) ) );
check( 'data with no type is refused', null === geora_merge_jsonld( $stored, 'faq_schema', array( 'name' => 'x' ) ) );
check( 'two tags are printed', 2 === substr_count( geora_jsonld_tags( $stored ), '<script type="application/ld+json">' ) );
check( 'nothing is printed for garbage', '' === geora_jsonld_tags( 'not json' ) && '' === geora_jsonld_tags( '' ) );
check( 'one bad entry does not break the others', 1 === substr_count( geora_jsonld_tags( '{"a":{"name":"x"},"b":{"@type":"Organization"}}' ), '<script' ) );

// llms.txt
check( 'the llms path at the top', geora_is_llms_path( '/llms.txt' ) );
check( 'the llms path with a query', geora_is_llms_path( '/llms.txt?x=1' ) );
check( 'the llms path of a site in a folder', geora_is_llms_path( '/blog/llms.txt', '/blog' ) && ! geora_is_llms_path( '/llms.txt', '/blog' ) );
check( 'another path is not llms', ! geora_is_llms_path( '/a/llms.txt' ) && ! geora_is_llms_path( '/llms.txt.bak' ) );
check( 'llms text is kept', "a\nb" === geora_clean_llms( "a\r\nb" ) );
check( 'empty llms text is refused', null === geora_clean_llms( '   ' ) );

// description
check( 'a description is cleaned', 'A b' === geora_clean_description( "  <b>A</b>\n b " ) );
check( 'a long description is refused', null === geora_clean_description( str_repeat( 'a', 400 ) ) );
check( 'letters are counted, not bytes', null !== geora_clean_description( str_repeat( 'é', 300 ) ) && null === geora_clean_description( str_repeat( 'é', 321 ) ) );
check( 'the meta tag is escaped', false === strpos( geora_meta_tag( 'Say "hi" <now>' ), '"hi"' ) && false !== strpos( geora_meta_tag( 'Say "hi"' ), '&quot;hi&quot;' ) );
check( 'no tag for an empty description', '' === geora_meta_tag( '' ) );

if ( $failures > 0 ) {
	fwrite( STDERR, "$failures check(s) failed\n" );
	exit( 1 );
}
echo "All checks passed\n";
