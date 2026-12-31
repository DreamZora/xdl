//! Small synchronous client: exercise the installed protocol, including frame boundaries.
use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Read, Write};
use std::process::{Child, ChildStdout, Command, Stdio};

pub struct Client {
    process: Child,
    input: BufReader<ChildStdout>,
    next: u32,
}

impl Client {
    pub fn start(args: &[&str]) -> Self {
        let mut process = Command::new(env!("CARGO_BIN_EXE_xumi"))
            .args(["editor", "lsp"])
            .args(args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let input = BufReader::new(process.stdout.take().unwrap());
        let mut client = Self {
            process,
            input,
            next: 0,
        };
        let reply = client.request("initialize", json!({"capabilities": {
            "workspace":{"workspaceEdit":{"documentChanges":true,"failureHandling":"transactional"}},
            "textDocument":{"rename":{"prepareSupport":true}}
        }}));
        let caps = &reply["result"]["capabilities"];
        assert_eq!(caps["positionEncoding"], "utf-16");
        assert_eq!(caps["renameProvider"]["prepareProvider"], true);
        client.notify("initialized", json!({}));
        client
    }

    pub fn raw(&mut self, data: &[u8]) {
        let out = self.process.stdin.as_mut().unwrap();
        write!(
            out,
            "Content-Type: application/vscode-jsonrpc; charset=utf-8\r\ncontent-length: {}\r\n\r\n",
            data.len()
        )
        .unwrap();
        out.write_all(data).unwrap();
        out.flush().unwrap();
    }

    pub fn receive(&mut self) -> Value {
        let mut header = String::new();
        self.input.read_line(&mut header).unwrap();
        let n = header
            .trim()
            .strip_prefix("Content-Length: ")
            .unwrap()
            .parse::<usize>()
            .unwrap();
        header.clear();
        self.input.read_line(&mut header).unwrap();
        assert_eq!(header, "\r\n");
        let mut bytes = vec![0; n];
        self.input.read_exact(&mut bytes).unwrap();
        let packet: Value = serde_json::from_slice(&bytes).unwrap();
        assert_eq!(packet["jsonrpc"], "2.0");
        packet
    }

    pub fn notify(&mut self, method: &str, params: Value) {
        let data = json!({"jsonrpc":"2.0","method":method,"params":params});
        self.raw(&serde_json::to_vec(&data).unwrap());
    }

    pub fn request(&mut self, method: &str, params: Value) -> Value {
        self.next += 1;
        let data = json!({"jsonrpc":"2.0","id":self.next,"method":method,"params":params});
        self.raw(&serde_json::to_vec(&data).unwrap());
        let response = self.receive();
        assert_eq!(response["id"], self.next, "{response}");
        response
    }

    pub fn open(&mut self, uri: &str, text: &str) {
        self.notify(
            "textDocument/didOpen",
            json!({"textDocument":{
                "uri":uri,"version":1,"text":text,"languageId":"xumi"
            }}),
        );
    }

    pub fn shutdown(&mut self) {
        assert_eq!(self.request("shutdown", Value::Null)["result"], Value::Null);
        self.notify("exit", Value::Null);
        assert!(self.process.wait().unwrap().success());
    }
}

impl Drop for Client {
    fn drop(&mut self) {
        let _ = self.process.kill();
        let _ = self.process.wait();
    }
}
