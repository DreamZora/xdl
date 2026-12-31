//! Live editing requests, including checked generic ownership and inactive code.
mod editor_client;
use editor_client::Client;
use serde_json::{json, Value};
use std::fs;
use std::path::PathBuf;

struct Sources(PathBuf);
impl Sources {
    fn new(name: &str, files: &[(&str, &str)]) -> Self {
        let root = std::env::temp_dir().join(format!("xumi-nav-{name}-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        for (name, text) in files {
            fs::write(root.join(name), text).unwrap();
        }
        Self(root)
    }
    fn uri(&self, name: &str) -> String {
        format!("file://{}", self.0.join(name).display())
    }
    fn open(&self, client: &mut Client, name: &str, text: &str, count: usize) -> String {
        let uri = self.uri(name);
        client.open(&uri, text);
        for _ in 0..count {
            let packet = client.receive();
            assert_eq!(packet["params"]["diagnostics"], json!([]), "{packet}");
        }
        uri
    }
}
impl Drop for Sources {
    fn drop(&mut self) {
        fs::remove_dir_all(&self.0).unwrap();
    }
}

fn site(uri: &str, text: &str, marker: &str, name: &str) -> Value {
    let n = text.find(marker).unwrap() + marker.find(name).unwrap();
    let start = &text[..n];
    let line = start.matches('\n').count();
    let character = start.rsplit('\n').next().unwrap().encode_utf16().count();
    json!({"textDocument":{"uri":uri},"position":{"line":line,"character":character}})
}

fn expect(client: &mut Client, mut at: Value, target: Value, count: usize) {
    let response = client.request("textDocument/definition", at.clone());
    assert_eq!(
        response["result"]["uri"], target["textDocument"]["uri"],
        "{response}"
    );
    assert_eq!(response["result"]["range"]["start"], target["position"]);
    at["context"] = json!({"includeDeclaration":true});
    let references = client.request("textDocument/references", at);
    let items = references["result"].as_array().unwrap();
    assert!(items.contains(&response["result"]));
    assert_eq!(items.len(), count, "{items:?}");
}

fn rename(client: &mut Client, mut at: Value, old: &str, new: &str) -> Value {
    let ready = client.request("textDocument/prepareRename", at.clone());
    assert_eq!(ready["result"]["placeholder"], old, "{ready}");
    at["newName"] = json!(new);
    client.request("textDocument/rename", at)
}

#[test]
fn unsaved_arrays_const_lists_and_private_scope() {
    let text="module top[R:pos=2,const WIDTHS=[8,R,3]](in x:uint[6*R],in i:uint[2],out v:sint[2],out ok:bit){
const fn plus(n:nat)->pos { let value=n+1 return value }
const K=plus($at(WIDTHS,1))
array Grid[R,3]:sint[2]
let tile=Grid(x)
drive v=tile[1][i]
drive ok=in_bounds(tile,1,i) // 😀 Grid(x)
}".replace('\n',"\r\n");
    let sources = Sources::new("array", &[]);
    let mut client = Client::start(&[]);
    let uri = sources.open(&mut client, "top.xum", &text, 1);
    let at = |marker, name| site(&uri, &text, marker, name);
    let outline = client.request(
        "textDocument/documentSymbol",
        json!({"textDocument":{"uri":uri}}),
    );
    let symbols = outline["result"].as_array().unwrap();
    assert!(symbols
        .iter()
        .any(|s| s["name"] == "Grid" && s["kind"] == 18));
    assert!(symbols
        .iter()
        .any(|s| s["name"] == "value" && s["containerName"] == "top.plus"));
    expect(
        &mut client,
        at("tile[1]", "tile"),
        at("let tile", "tile"),
        3,
    );
    expect(&mut client, at("Grid[R", "R"), at("R:pos", "R"), 4);
    expect(
        &mut client,
        at("$at(WIDTHS", "WIDTHS"),
        at("const WIDTHS", "WIDTHS"),
        2,
    );
    expect(
        &mut client,
        at("return value", "value"),
        at("let value", "value"),
        2,
    );
    let preview = rename(&mut client, at("=Grid(x)", "Grid"), "Grid", "Matrix");
    let change = &preview["result"]["documentChanges"][0];
    assert_eq!(change["edits"].as_array().unwrap().len(), 2);
    assert_eq!(
        change["edits"][0]["range"]["start"],
        at("=Grid(x)", "Grid")["position"]
    );
    assert_eq!(
        change["edits"][1]["range"]["start"],
        at("array Grid", "Grid")["position"]
    );
    client.shutdown();
}

#[test]
fn multiple_specializations_distinguish_formals_from_actuals() {
    let manifest =
        "version=1\ntop=\"top\"\nsource=\"top.xum\"\nlibs=[\"through.xum\",\"relay.xum\"]\n";
    let top = "module top(in x:Packet,out q:Packet,in mode:Mode,out selected:Mode){
struct Packet{T:bit}
enum Mode{go,stop}
inst pass=through[T=Packet](d=x)
inst route=through[T=Mode](d=mode)
drive q=pass.q
drive selected=route.q
}";
    let through = "module through[T:type](in d:T,out q:T){inst u=relay[T=T](d=d) drive q=u.q}";
    let relay = "module relay[T:type](in d:T,out q:T){drive q=d}";
    let sources = Sources::new(
        "generic",
        &[
            ("xumi.toml", manifest),
            ("top.xum", top),
            ("through.xum", through),
            ("relay.xum", relay),
        ],
    );
    let mut client = Client::start(&["--project", sources.0.join("xumi.toml").to_str().unwrap()]);
    let caller = sources.open(&mut client, "top.xum", top, 1);
    let mid = sources.open(&mut client, "through.xum", through, 2);
    let formal = site(&mid, through, "T:type", "T");
    expect(
        &mut client,
        site(&caller, top, "[T=", "T"),
        formal.clone(),
        6,
    );
    expect(
        &mut client,
        site(&mid, through, "=T]", "T"),
        formal.clone(),
        6,
    );
    expect(
        &mut client,
        site(&mid, through, "T=T", "T"),
        site(&sources.uri("relay.xum"), relay, "T:type", "T"),
        4,
    );
    assert_eq!(
        client.request("textDocument/prepareRename", formal)["error"]["code"],
        -32602
    );
    let preview = rename(
        &mut client,
        site(&caller, top, "=Packet]", "Packet"),
        "Packet",
        "Frame",
    );
    assert_eq!(
        preview["result"]["documentChanges"][0]["edits"]
            .as_array()
            .unwrap()
            .len(),
        4
    );
    client.shutdown();
}

#[test]
fn generated_connections_skip_unselected_endpoints() {
    let manifest = "version=1\ntop=\"top\"\nsource=\"top.xum\"\nlibs=[\"pass.xum\"]\n";
    let top = "module top(sink src:Wire,source dst:Wire){
interface Wire{out data:bit,in ready:bit}
for i in 1 {inst u[i]=pass() connect src->u[i].a}
connect u[0].b->dst
if 0==1 { connect u[0].b -> src }
}";
    let leaf="module pass(sink a:Link,source b:Link){interface Link{in ready:bit,out data:bit} connect a->b}";
    let sources = Sources::new(
        "connect",
        &[
            ("xumi.toml", manifest),
            ("top.xum", top),
            ("pass.xum", leaf),
        ],
    );
    let mut client = Client::start(&["--project", sources.0.join("xumi.toml").to_str().unwrap()]);
    let uri = sources.open(&mut client, "top.xum", top, 1);
    let at = |marker, name| site(&uri, top, marker, name);
    expect(&mut client, at("src->", "src"), at("sink src", "src"), 2);
    expect(&mut client, at("u[0]", "u"), at("inst u", "u"), 3);
    expect(
        &mut client,
        at(".a", "a"),
        site(&sources.uri("pass.xum"), leaf, "sink a", "a"),
        3,
    );
    let skipped = client.request("textDocument/definition", at("b -> src", "src"));
    assert_eq!(skipped.get("result"), Some(&Value::Null));
    client.shutdown();
}

#[test]
fn logical_aliases_and_member_rename_preserve_the_other_library() {
    let top="import vendor.first as A\nimport other.first as B\nmodule Top(in d:bit,out q:bit){inst u=A.Cell(d=d) inst v=B.Cell(d=u.q) drive q=v.q}";
    let library = "library Blocks {export Cell from \"Cell.xum\"}";
    let other = "library Blocks {export Cell from \"right.xum\"}";
    let cell = "module Cell(in d:bit,out q:bit){drive q=d}";
    let sources = Sources::new(
        "libraries",
        &[
            ("Top.xum", top),
            ("lib.xum", library),
            ("Cell.xum", cell),
            ("other.xum", other),
            ("right.xum", cell),
        ],
    );
    let mut client = Client::start(&[
        "--library",
        &format!("vendor.first={}", sources.0.join("lib.xum").display()),
        "--library",
        &format!("other.first={}", sources.0.join("other.xum").display()),
    ]);
    let uri = sources.open(&mut client, "Top.xum", top, 1);
    let at = |marker, name| site(&uri, top, marker, name);
    let selected = at("A.Cell", "Cell");
    expect(
        &mut client,
        selected.clone(),
        site(&sources.uri("Cell.xum"), cell, "module Cell", "Cell"),
        3,
    );
    expect(&mut client, at("A.Cell", "A"), at("as A", "A"), 2);
    assert_eq!(
        client.request("textDocument/prepareRename", selected.clone())["error"]["code"],
        -32602
    );
    let leaf = sources.open(&mut client, "Cell.xum", cell, 2);
    let index = sources.open(&mut client, "lib.xum", library, 3);
    let preview = rename(&mut client, selected, "Cell", "Pass");
    let changes = preview["result"]["documentChanges"].as_array().unwrap();
    assert_eq!(changes.len(), 3);
    for file in [uri, leaf, index] {
        let item = changes
            .iter()
            .find(|c| c["textDocument"]["uri"] == file)
            .unwrap();
        assert_eq!(item["textDocument"]["version"], 1);
        assert_eq!(item["edits"].as_array().unwrap().len(), 1);
        assert_eq!(item["edits"][0]["newText"], "Pass");
    }
    assert_eq!(
        fs::read_to_string(sources.0.join("Cell.xum")).unwrap(),
        cell
    );
    client.shutdown();
}

#[test]
fn preview_rejects_capture_and_unchecked_arguments() {
    let text = "module Guard[N:pos=16, const A=extra(N), const B=bits(N)](out q:uint[8]) {
    const fn extra(n:nat) -> nat { return n + 1 }
    struct Packet{source:bit}
    if 0==1 { inst spare=unselected[T=Packet](a=N) }
    drive q=A+B
}";
    let sources = Sources::new("guard", &[]);
    let mut client = Client::start(&[]);
    let uri = sources.open(&mut client, "Guard.xum", text, 1);
    let at = |marker, name| site(&uri, text, marker, name);
    let reply = rename(&mut client, at("A=extra", "extra"), "extra", "bits");
    assert_eq!(reply["error"]["code"], -32602, "{reply}");
    let rejected = client.request("textDocument/prepareRename", at("struct Packet", "Packet"));
    assert_eq!(rejected["error"]["code"], -32602);
    assert_eq!(
        client
            .request("textDocument/definition", at("=Packet]", "Packet"))
            .get("result"),
        Some(&Value::Null)
    );
    client.shutdown();
}

#[cfg(feature = "named-data")]
#[test]
fn unpack_and_zero_are_references_to_the_declared_record() {
    let text = "module top(in raw:uint[4],in blank:bit,out q:Item){
struct Item { zero:bit,value:uint[3] }
drive q=blank ? Item.zero : unpack(Item,raw)
}";
    let sources = Sources::new("record-value", &[]);
    let mut client = Client::start(&[]);
    let uri = sources.open(&mut client, "top.xum", text, 1);
    let at = |marker| site(&uri, text, marker, "Item");
    expect(&mut client, at("unpack(Item"), at("struct Item"), 4);
    let edit = rename(&mut client, at("Item.zero"), "Item", "Packet");
    let updates = edit["result"]["documentChanges"][0]["edits"]
        .as_array()
        .unwrap();
    assert_eq!(updates.len(), 4);
    client.shutdown();
}

#[cfg(all(feature = "named-data", feature = "pure-functions"))]
#[test]
fn generic_calls_keep_labels_and_local_payloads_in_different_scopes() {
    let source = "module top[W:pos=4](in take:bit,in l:Item,in r:Item,out q:Item){
struct Item{T:bit}
fn choose[T:type](s:bit,x:T,y:T)->T{return pick[U=uint[W],T=T](s,x,y)}
fn pick[T:type,U:type(word)](s:bit,a:T,b:T)->T{let flag:Item=Item(T=s) return flag.T?a:b}
drive q=choose[T=Item](take,l,r)
}";
    let sources = Sources::new("generic-fn", &[]);
    let mut client = Client::start(&[]);
    let uri = sources.open(&mut client, "top.xum", source, 1);
    let at = |marker, name| site(&uri, source, marker, name);
    let outline = client.request(
        "textDocument/documentSymbol",
        json!({"textDocument":{"uri":uri}}),
    );
    let symbols = outline["result"].as_array().unwrap();
    for name in ["choose", "pick"] {
        assert!(symbols.iter().any(|s| s["name"] == name && s["kind"] == 12));
        assert!(symbols.iter().any(|s| s["name"] == "T"
            && s["kind"] == 26
            && s["containerName"] == format!("top.{name}")));
    }
    expect(
        &mut client,
        at("return pick", "pick"),
        at("fn pick", "pick"),
        2,
    );
    expect(&mut client, at("T=T", "T"), at("pick[T:", "T"), 5);
    expect(&mut client, at("=T]", "T"), at("choose[T:", "T"), 6);
    expect(&mut client, at("U=uint", "U"), at("U:type", "U"), 2);
    expect(&mut client, at("uint[W]", "W"), at("W:pos", "W"), 2);
    expect(
        &mut client,
        at("=Item]", "Item"),
        at("struct Item", "Item"),
        7,
    );
    let preview = rename(&mut client, at("=Item]", "Item"), "Item", "Entry");
    let edits = preview["result"]["documentChanges"][0]["edits"]
        .as_array()
        .unwrap();
    assert_eq!(edits.len(), 7);
    assert_eq!(edits[0]["range"]["start"], at("=Item]", "Item")["position"]);
    client.shutdown();
}

#[cfg(all(
    feature = "named-data",
    feature = "pure-functions",
    feature = "static-generate"
))]
#[test]
fn inferred_numeric_calls_and_static_array_callbacks_keep_function_references() {
    let source = "module top(in x:Row,out y:uint[3]){
array Row[1]:uint[3]
fn keep[T:type(int)](a:T)->T{return a}
fn plus[P:type(int)](a:P,b:P)->P{return a +% b}
let cells=array_map(Row,x,keep)
let v=array_reduce(cells,plus)
drive y=keep(v)
}";
    let sources = Sources::new("numeric-calls", &[]);
    let mut client = Client::start(&[]);
    let uri = sources.open(&mut client, "top.xum", source, 1);
    let at = |marker, name| site(&uri, source, marker, name);
    expect(&mut client, at("x,keep", "keep"), at("fn keep", "keep"), 3);
    expect(&mut client, at("keep(v)", "keep"), at("fn keep", "keep"), 3);
    expect(
        &mut client,
        at("cells,plus", "plus"),
        at("fn plus", "plus"),
        2,
    );
    expect(&mut client, at("(Row,x", "Row"), at("array Row", "Row"), 3);
    client.shutdown();
}
