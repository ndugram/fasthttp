use hmac::{Hmac, Mac};
use pyo3::prelude::*;
use pyo3::types::PyDict;
use rand::RngCore;
use sha2::Sha256;
use std::time::{SystemTime, UNIX_EPOCH};

type HmacSha256 = Hmac<Sha256>;

fn now_secs() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

fn bytes_to_hex(bytes: &[u8]) -> String {
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut out = String::with_capacity(bytes.len() * 2);
    for &b in bytes {
        out.push(HEX[(b >> 4) as usize] as char);
        out.push(HEX[(b & 0x0f) as usize] as char);
    }
    out
}

fn hex_decode(s: &str) -> Option<Vec<u8>> {
    if s.len() % 2 != 0 {
        return None;
    }
    (0..s.len())
        .step_by(2)
        .map(|i| u8::from_str_radix(&s[i..i + 2], 16).ok())
        .collect()
}

/// Feed "METHOD\nurl\ntimestamp\nbody" into the MAC without copying the body.
fn update_payload(mac: &mut HmacSha256, method: &str, url: &str, timestamp: u64, body: &[u8]) {
    mac.update(format!("{}\n{}\n{}\n", method, url, timestamp).as_bytes());
    mac.update(std::str::from_utf8(body).unwrap_or("").as_bytes());
}

/// Sign a request with HMAC-SHA256.
/// Returns {"X-Signature": hex_sig, "X-Timestamp": str(ts), "X-Nonce": hex_nonce(16 bytes)}.
#[pyfunction]
pub fn sign_request<'py>(
    py: Python<'py>,
    secret_key: &[u8],
    method: &str,
    url: &str,
    body: &[u8],
) -> PyResult<Bound<'py, PyDict>> {
    let timestamp = now_secs();

    let mut nonce_bytes = [0u8; 16];
    rand::thread_rng().fill_bytes(&mut nonce_bytes);
    let nonce = bytes_to_hex(&nonce_bytes);

    let mut mac = HmacSha256::new_from_slice(secret_key)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
    update_payload(&mut mac, method, url, timestamp, body);
    let signature = bytes_to_hex(&mac.finalize().into_bytes());

    let result = PyDict::new(py);
    result.set_item("X-Signature", signature)?;
    result.set_item("X-Timestamp", timestamp.to_string())?;
    result.set_item("X-Nonce", nonce)?;
    Ok(result)
}

/// Verify a request signature. True if valid and not expired (within max_age seconds).
#[pyfunction]
pub fn verify_request(
    secret_key: &[u8],
    method: &str,
    url: &str,
    timestamp: u64,
    body: &[u8],
    signature: &str,
    max_age: u64,
) -> bool {
    let now = now_secs();
    if now.abs_diff(timestamp) > max_age {
        return false;
    }

    let mut mac = match HmacSha256::new_from_slice(secret_key) {
        Ok(m) => m,
        Err(_) => return false,
    };
    update_payload(&mut mac, method, url, timestamp, body);

    match hex_decode(signature) {
        Some(sig_bytes) => mac.verify_slice(&sig_bytes).is_ok(),
        None => false,
    }
}
