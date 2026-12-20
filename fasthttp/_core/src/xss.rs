use memchr::{memchr2_iter, memmem, memrchr};
use once_cell::sync::Lazy;
use pyo3::prelude::*;
use regex::Regex;

// Reference definition of what counts as XSS. The fast scan below gives the same answer;
// this regex is only run for the rare inputs it does not handle (non-ASCII edge cases).
static XSS_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(
        r"(?i)<(?:script|iframe|object|embed|applet)[^>]*>|(?:java|vb)script:|data:text/html|on\w+\s*=",
    )
    .unwrap()
});

const XSS_TAGS: &[&[u8]] = &[b"<script", b"<iframe", b"<object", b"<embed", b"<applet"];

/// Case-insensitive: does `bytes` contain `literal` starting at `at`?
#[inline]
fn literal_at(bytes: &[u8], at: usize, literal: &[u8]) -> bool {
    bytes
        .get(at..at + literal.len())
        .is_some_and(|found| found.eq_ignore_ascii_case(literal))
}

static HTML_TAG_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"<[^>]+>").unwrap());
static SCRIPT_TAG_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"(?is)<script[^>]*>.*?</script>").unwrap());

/// Is there an `on<word> =` right before the '=' at `eq`?
/// None means a non-ASCII character is involved and the regex has to decide.
fn handler_before(bytes: &[u8], eq: usize) -> Option<bool> {
    let is_space = |b: u8| matches!(b, b' ' | b'\t'..=b'\r');
    let is_word = |b: u8| b.is_ascii_alphanumeric() || b == b'_';

    let mut end = eq;
    while end > 0 && is_space(bytes[end - 1]) {
        end -= 1;
    }
    let mut start = end;
    while start > 0 && is_word(bytes[start - 1]) {
        start -= 1;
    }
    let word = &bytes[start..end];
    // "on" followed by at least one more word character
    if word.len() >= 3 && word[..word.len() - 1].windows(2).any(|w| w.eq_ignore_ascii_case(b"on")) {
        return Some(true);
    }
    if start > 0 && !bytes[start - 1].is_ascii() {
        return None;
    }
    Some(false)
}

fn has_xss(content: &str) -> bool {
    let bytes = content.as_bytes();

    // U+017F case-folds to 's', so the regex accepts it inside "script".
    if memmem::find(bytes, "\u{17f}".as_bytes()).is_some() {
        return XSS_RE.is_match(content);
    }

    // Jump between rare bytes with SIMD search and only look closer around them.
    // Both "javascript:" and "vbscript:" contain a 'v', "data:text/html" an 'x'.
    for v in memchr2_iter(b'v', b'V', bytes) {
        if literal_at(bytes, v, b"vbscript:")
            || (v >= 2 && literal_at(bytes, v - 2, b"javascript:"))
        {
            return true;
        }
    }
    for x in memchr2_iter(b'x', b'X', bytes) {
        if x >= 7 && literal_at(bytes, x - 7, b"data:text/html") {
            return true;
        }
    }

    let last_gt = memrchr(b'>', bytes).unwrap_or(0);
    for pos in memchr2_iter(b'<', b'=', bytes) {
        if bytes[pos] == b'<' {
            // a tag only counts if it is closed by a '>' somewhere later
            if last_gt > pos && XSS_TAGS.iter().any(|tag| literal_at(bytes, pos, tag)) {
                return true;
            }
            continue;
        }
        match handler_before(bytes, pos) {
            Some(true) => return true,
            Some(false) => {}
            None => return XSS_RE.is_match(content),
        }
    }
    false
}

/// Scan content for XSS patterns. Returns (found: bool, reason: str | None).
#[pyfunction]
pub fn detect_xss(content: &str) -> (bool, Option<String>) {
    if has_xss(content) {
        return (true, Some("Potential XSS detected in response".to_string()));
    }
    (false, None)
}

/// Strip script tags and all HTML tags from content.
#[pyfunction]
pub fn sanitize_html(content: &str) -> String {
    let r = SCRIPT_TAG_RE.replace_all(content, "");
    let r = HTML_TAG_RE.replace_all(r.as_ref(), "");
    r.into_owned()
}
