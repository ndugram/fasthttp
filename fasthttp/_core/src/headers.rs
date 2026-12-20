use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyList, PyString, PyTuple};
use std::borrow::Cow;

const DANGEROUS_RESPONSE_HEADERS: &[&str] = &[
    "x-accel-redirect",
    "x-sendfile",
    "x-accel-limit-rate",
    "x-ratelimit-limit",
    "x-ratelimit-remaining",
    "refresh",
    "content-security-policy",
    "content-security-policy-report-only",
];

const BLOCKED_REQUEST_HEADERS: &[&str] = &[
    "host",
    "content-length",
    "transfer-encoding",
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "upgrade",
];

/// Case-insensitive lookup of a header name in a list of lowercase names.
/// ASCII names (practically all of them) are compared without allocating.
pub(crate) fn name_in(name: &str, list: &[&str]) -> bool {
    if name.is_ascii() {
        list.iter().any(|h| h.eq_ignore_ascii_case(name))
    } else {
        let lower = name.to_lowercase();
        list.contains(&lower.as_str())
    }
}

#[inline]
fn has_crlf(s: &str) -> bool {
    memchr::memchr2(b'\r', b'\n', s.as_bytes()).is_some()
}

/// Trim and drop CR/LF. Borrows when there is nothing to remove.
fn clean(s: &str) -> Cow<'_, str> {
    let trimmed = s.trim();
    if has_crlf(trimmed) {
        Cow::Owned(trimmed.replace(['\r', '\n'], ""))
    } else {
        Cow::Borrowed(trimmed)
    }
}

/// Reuse the original Python string when cleaning did not change it.
fn to_py<'py>(original: &Bound<'py, PyString>, raw: &str, cleaned: &str) -> Bound<'py, PyString> {
    if raw.len() == cleaned.len() {
        original.clone()
    } else {
        PyString::new(original.py(), cleaned)
    }
}

fn check_cookie_security(cookie: &str) -> (bool, Option<String>) {
    let lower = cookie.to_lowercase();
    let parts: Vec<&str> = lower.split(';').collect();
    let has_secure = parts.iter().any(|p| p.trim() == "secure");
    let has_samesite = parts.iter().any(|p| p.trim().starts_with("samesite"));
    if has_samesite {
        for part in &parts {
            if part.contains("samesite=none") && !has_secure {
                return (
                    false,
                    Some("Cookie with SameSite=None without Secure flag".to_string()),
                );
            }
        }
    }
    (true, None)
}

/// Remove CRLF injection and blocked headers from request headers dict.
/// Keeps the original header order.
#[pyfunction]
pub fn sanitize_request_headers<'py>(
    py: Python<'py>,
    headers: &Bound<'py, PyDict>,
) -> PyResult<Bound<'py, PyDict>> {
    let result = PyDict::new(py);
    for (key, value) in headers.iter() {
        let key = key.cast_into::<PyString>()?;
        let value = value.cast_into::<PyString>()?;
        let (raw_key, raw_value) = (key.to_str()?, value.to_str()?);

        let name = clean(raw_key);
        if name.is_empty() || name_in(&name, BLOCKED_REQUEST_HEADERS) {
            continue;
        }
        let val = clean(raw_value);
        if val.is_empty() {
            continue;
        }
        result.set_item(to_py(&key, raw_key, &name), to_py(&value, raw_value, &val))?;
    }
    Ok(result)
}

/// Check response headers for dangerous headers, CRLF, and cookie security.
/// Returns (ok: bool, error: str | None).
#[pyfunction]
pub fn check_response_headers(headers: &Bound<'_, PyDict>) -> PyResult<(bool, Option<String>)> {
    for (key, value) in headers.iter() {
        let key = key.cast_into::<PyString>()?;
        let value = value.cast_into::<PyString>()?;
        let (key, value) = (key.to_str()?, value.to_str()?);

        if name_in(key, DANGEROUS_RESPONSE_HEADERS) {
            return Ok((false, Some(format!("Dangerous header detected: {}", key))));
        }
        if has_crlf(value) {
            return Ok((false, Some(format!("CRLF injection detected in header: {}", key))));
        }
        if name_in(key, &["set-cookie"]) {
            let check = check_cookie_security(value);
            if !check.0 {
                return Ok(check);
            }
        }
    }
    Ok((true, None))
}

/// Collapse raw ``[(name, value), ...]`` header bytes into a plain dict:
/// lowercase names, repeated headers joined with ", ".
/// Same result as ``dict(httpx.Headers(...))``, without its O(n^2) lookups.
#[pyfunction]
pub fn collapse_headers<'py>(
    py: Python<'py>,
    raw: &Bound<'py, PyList>,
) -> PyResult<Bound<'py, PyDict>> {
    let mut pairs: Vec<(Bound<'py, PyBytes>, Bound<'py, PyBytes>)> = Vec::with_capacity(raw.len());
    for item in raw.iter() {
        let pair = item.cast_into::<PyTuple>()?;
        pairs.push((
            pair.get_item(0)?.cast_into::<PyBytes>()?,
            pair.get_item(1)?.cast_into::<PyBytes>()?,
        ));
    }

    // httpx picks one encoding for the whole set: UTF-8 if everything fits, else latin-1.
    let is_utf8 = pairs.iter().all(|(k, v)| {
        std::str::from_utf8(k.as_bytes()).is_ok() && std::str::from_utf8(v.as_bytes()).is_ok()
    });
    let decode = |bytes: &[u8]| -> String {
        if is_utf8 {
            String::from_utf8_lossy(bytes).into_owned()
        } else {
            bytes.iter().map(|&b| b as char).collect()
        }
    };

    let mut names: Vec<Vec<u8>> = Vec::with_capacity(pairs.len());
    let mut values: Vec<String> = Vec::with_capacity(pairs.len());
    for (key, value) in &pairs {
        let name = key.as_bytes().to_ascii_lowercase();
        let value = decode(value.as_bytes());
        match names.iter().position(|n| *n == name) {
            Some(i) => {
                values[i].push_str(", ");
                values[i].push_str(&value);
            }
            None => {
                names.push(name);
                values.push(value);
            }
        }
    }

    let result = PyDict::new(py);
    for (name, value) in names.iter().zip(&values) {
        result.set_item(decode(name), value)?;
    }
    Ok(result)
}
