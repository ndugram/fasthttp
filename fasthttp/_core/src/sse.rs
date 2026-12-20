use pyo3::prelude::*;

/// (event type, data, id)
type Event = (String, String, Option<String>);

/// Incremental Server-Sent Events parser.
///
/// Feed it decoded text chunks of any size; it returns the events completed by each
/// chunk. Lines end with LF, CRLF or CR, as the SSE specification requires.
#[pyclass(module = "fasthttp._core")]
pub struct SSEParser {
    line: String,
    skip_lf: bool,
    event: Option<String>,
    data: Option<String>,
    id: Option<String>,
}

impl SSEParser {
    fn process_line(&mut self, line: &str, out: &mut Vec<Event>) {
        if line.is_empty() {
            let event = self.event.take();
            let id = self.id.take();
            if let Some(data) = self.data.take() {
                out.push((event.unwrap_or_else(|| "message".to_string()), data, id));
            }
        } else if let Some(value) = line.strip_prefix("data:") {
            let value = value.trim_start();
            match &mut self.data {
                Some(data) => {
                    data.push('\n');
                    data.push_str(value);
                }
                None => self.data = Some(value.to_string()),
            }
        } else if let Some(value) = line.strip_prefix("event:") {
            self.event = Some(value.trim().to_string());
        } else if let Some(value) = line.strip_prefix("id:") {
            let value = value.trim();
            if !value.is_empty() && !value.starts_with('\0') {
                self.id = Some(value.to_string());
            }
        }
    }
}

#[pymethods]
impl SSEParser {
    #[new]
    fn new() -> Self {
        Self { line: String::new(), skip_lf: false, event: None, data: None, id: None }
    }

    /// Parse a text chunk. Returns a list of (event, data, id) tuples.
    fn feed(&mut self, chunk: &str) -> Vec<Event> {
        let mut out = Vec::new();
        let mut rest = chunk;

        // The previous chunk ended with CR: an LF right after it belongs to the same line end.
        if self.skip_lf && !rest.is_empty() {
            rest = rest.strip_prefix('\n').unwrap_or(rest);
            self.skip_lf = false;
        }

        while let Some(pos) = memchr::memchr2(b'\n', b'\r', rest.as_bytes()) {
            if self.line.is_empty() {
                self.process_line(&rest[..pos], &mut out);
            } else {
                let mut line = std::mem::take(&mut self.line);
                line.push_str(&rest[..pos]);
                self.process_line(&line, &mut out);
            }

            let is_cr = rest.as_bytes()[pos] == b'\r';
            rest = &rest[pos + 1..];
            if is_cr {
                if rest.is_empty() {
                    self.skip_lf = true;
                } else if let Some(after) = rest.strip_prefix('\n') {
                    rest = after;
                }
            }
        }

        self.line.push_str(rest);
        out
    }
}
