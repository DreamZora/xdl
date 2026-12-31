//! Synchronous JSON-RPC. Bad JSON can be skipped; broken framing loses the boundary.
use super::{server::Server, Workspace, LIMIT};
use serde_json::{json, Value};
use std::io::{self, BufRead, Read, Write};
use std::process::ExitCode;

pub(super) struct Error {
    code: i32,
    message: String,
}

impl From<String> for Error {
    fn from(message: String) -> Self {
        Self {
            code: -32602,
            message,
        }
    }
}

impl From<&str> for Error {
    fn from(message: &str) -> Self {
        message.to_string().into()
    }
}

impl Error {
    pub fn stale(message: &str) -> Self {
        Self {
            code: -32801,
            message: message.into(),
        }
    }
}

fn frame(input: &mut impl BufRead) -> io::Result<Option<Vec<u8>>> {
    let bad = || {
        io::Error::new(
            io::ErrorKind::InvalidData,
            "invalid LSP header or Content-Length",
        )
    };
    let mut length = None;
    let mut header = input.take(8192);
    let mut line = String::new();
    loop {
        line.clear();
        if header.read_line(&mut line)? == 0 {
            return if header.limit() == 8192 {
                Ok(None)
            } else {
                Err(bad())
            };
        }
        if line == "\r\n" {
            break;
        }
        let (name, value) = line
            .strip_suffix("\r\n")
            .and_then(|s| s.split_once(':'))
            .ok_or_else(bad)?;
        if name.eq_ignore_ascii_case("Content-Length") {
            let value = value.trim();
            if length.is_some() || !value.bytes().all(|c| c.is_ascii_digit()) {
                return Err(bad());
            }
            length = Some(value.parse::<usize>().map_err(|_| bad())?);
        }
    }
    let mut data = vec![0; length.filter(|n| *n <= LIMIT).ok_or_else(bad)?];
    input.read_exact(&mut data)?;
    Ok(Some(data))
}

fn send(output: &mut impl Write, mut packet: Value) -> io::Result<()> {
    packet["jsonrpc"] = json!("2.0");
    let bytes = serde_json::to_vec(&packet)?;
    write!(output, "Content-Length: {}\r\n\r\n", bytes.len())?;
    output.write_all(&bytes)?;
    output.flush()
}

fn failure(id: &Value, code: i32, message: &str) -> Value {
    json!({"id":id,"error":{"code":code,"message":message}})
}

pub(super) fn serve(workspace: Workspace) -> Result<ExitCode, String> {
    let mut server = Server::new(workspace);
    let mut input = io::stdin().lock();
    let mut output = io::stdout().lock();
    let mut write = |packet| send(&mut output, packet).map_err(|e| e.to_string());
    let mut initialized = false;
    let mut shutdown = false;
    while let Some(data) = frame(&mut input).map_err(|e| e.to_string())? {
        let Ok(packet) = serde_json::from_slice::<Value>(&data) else {
            write(failure(&Value::Null, -32700, "Parse error"))?;
            continue;
        };
        let id = &packet["id"];
        let request = packet.get("id").is_some();
        if packet["jsonrpc"] != "2.0"
            || !packet["method"].is_string()
            || (request && !id.is_string() && !id.is_i64())
        {
            write(failure(&Value::Null, -32600, "Invalid Request"))?;
            continue;
        }
        let method = packet["method"].as_str().unwrap();
        let params = &packet["params"];
        if !request && method == "exit" {
            return Ok(if shutdown {
                ExitCode::SUCCESS
            } else {
                ExitCode::FAILURE
            });
        }
        if !initialized && method != "initialize" {
            if request {
                write(failure(id, -32002, "Server not initialized"))?
            }
        } else if shutdown || (initialized && method == "initialize") {
            if request {
                write(failure(id, -32600, "Invalid server state"))?
            }
        } else if !request {
            if matches!(
                method,
                "textDocument/didOpen" | "textDocument/didChange" | "textDocument/didClose"
            ) {
                match server.update(method, params) {
                    Ok(notices) => {
                        for notice in notices {
                            write(notice)?
                        }
                    }
                    Err(err) => write(
                        json!({"method":"window/logMessage","params":{"type":1,"message":err}}),
                    )?,
                }
            }
        } else {
            let result = match method {
                "initialize" => {
                    initialized = true;
                    Ok(server.initialize(&params["capabilities"]))
                }
                "shutdown" => {
                    shutdown = true;
                    Ok(Value::Null)
                }
                "textDocument/documentSymbol"
                | "textDocument/formatting"
                | "textDocument/rangeFormatting"
                | "textDocument/definition"
                | "textDocument/references"
                | "textDocument/prepareRename"
                | "textDocument/rename"
                | "xumi/hardwareBaseline"
                | "xumi/hardwareDiff"
                | "xumi/hardwareEdit" => server.request(method, params),
                _ => Err(Error {
                    code: -32601,
                    message: "Method not found".into(),
                }),
            };
            write(match result {
                Ok(value) => json!({"id":id,"result":value}),
                Err(e) => failure(id, e.code, &e.message),
            })?;
        }
    }
    Ok(ExitCode::FAILURE)
}
