"""Exercise real LSP requests against the checked owners of modern Xumi names."""

from experiments.editor.test_server import LspClient
from xumi_tools.editor.text import apply_changes, end_position


class Language(LspClient):
    def send(self, method, params=None, **extra):
        if method == "initialize":
            params = {"capabilities": {
                "workspace": {"workspaceEdit": {"documentChanges": True}},
                "textDocument": {"rename": {"prepareSupport": True}},
            }}
        super().send(method, params, **extra)

    def workspace(self, top, **modules):
        self.sources = {k: v.replace("\n", "\r\n") for k, v in {**modules, "top": top}.items()}
        files = [name + ".xum" for name in modules]
        manifest = self.root / "xumi.toml"
        manifest.write_text(f'version=1\ntop="top"\nsource="top.xum"\nlibs={files}\n')
        for name, text in self.sources.items():
            (self.root / f"{name}.xum").write_bytes(text.encode())
        self.start("--project", manifest, "--compiler-session", "persistent")
        opened = set()
        for name, text in self.sources.items():
            uri = self.file(name)["uri"]
            self.open(uri, text)
            opened.add(uri)
            for u in sorted(opened):
                self.assertEqual(self.diagnostics(u, 1), [])

    def file(self, name):
        return {"uri": (self.root / f"{name}.xum").as_uri()}

    def site(self, marker, word, name="top"):
        text = self.sources[name]
        start = text.index(marker) + marker.index(word)
        return dict(textDocument=self.file(name), position=end_position(text[:start]))

    def definition(self, site, where, count):
        found = self.request("textDocument/definition", **site)
        self.assertEqual((found["uri"], found["range"]["start"]),
                         (where["textDocument"]["uri"], where["position"]))
        items = self.request("textDocument/references", **site, context={"includeDeclaration": True})
        self.assertIn(found, items)
        self.assertEqual(len(items), count)

    def preview(self, site, old, new, expected):
        self.assertEqual(self.request("textDocument/prepareRename", **site)["placeholder"], old)
        change, = self.request("textDocument/rename", **site, newName=new)["documentChanges"]
        edits = [dict(range=e["range"], text=e["newText"]) for e in change["edits"]]
        self.assertEqual(change["textDocument"], dict(self.file("top"), version=1))
        self.assertEqual(apply_changes(self.sources["top"], edits), expected)

    def readonly(self, site):
        self.send("textDocument/prepareRename", site, id=17)
        self.assertEqual(self.receive()["error"]["code"], -32602)

    def formatted(self, name, expected):
        args = dict(textDocument=self.file(name), options=dict(tabSize=4, insertSpaces=True))
        edit, = self.request("textDocument/formatting", **args)
        self.assertIn(expected, edit["newText"])
        self.change(self.file(name)["uri"], 2, {"text": edit["newText"]})
        for key in sorted(self.sources):
            self.assertEqual(self.diagnostics(self.file(key)["uri"], 2 if key == name else 1), [])
        self.assertEqual(self.request("textDocument/formatting", **args), [])

    def symbol(self, name, kind, file="top"):
        items = self.request("textDocument/documentSymbol", textDocument=self.file(file))
        self.assertIn((name, kind), [(item["name"], item["kind"]) for item in items])

    def test_array(self):
        self.workspace("""module top[R:pos=2](in x:uint[6*R],in i:uint[2],out v:sint[2],out ok:bit){
array Grid[R,3]:sint[2]
let tile=Grid(x)
drive v=tile[1][i]
drive ok=in_bounds(tile,1,i) // 😀 Grid(x)
}
""")
        self.symbol("Grid", 18)
        self.definition(self.site("tile[1]", "tile"), self.site("let tile", "tile"), 3)
        self.definition(self.site("Grid[R", "R"), self.site("R:pos", "R"), 3)
        grid = self.site("=Grid(x)", "Grid")
        self.definition(grid, self.site("array Grid", "Grid"), 2)
        self.preview(grid, "Grid", "Matrix", self.sources["top"].replace("Grid", "Matrix", 2))
        self.formatted("top", "array Grid[R, 3]: sint[2]")
        self.shutdown()

    def test_generic(self):
        self.workspace("""module top(in x:Packet,out q:Packet,in mode:Mode,out selected:Mode){
struct Packet{T:bit}
enum Mode{go,stop}
inst pass=through[T=Packet](d=x)
inst route=through[T=Mode](d=mode)
drive q=pass.q
drive selected=route.q
}
""", through="""module through[T:type](in d:T,out q:T){
inst u=relay[T=T](d=d)
drive q=u.q
}
""", relay="""module relay[T:type](in d:T,out q:T){
drive q=d
}
""")
        self.symbol("T", 26, "through")
        formal = self.site("[T=", "T")
        self.definition(formal, self.site("T:type", "T", "through"), 6)
        self.definition(self.site("T=T", "T", "through"), self.site("T:type", "T", "relay"), 4)
        self.definition(self.site("=T]", "T", "through"), self.site("T:type", "T", "through"), 6)
        self.readonly(formal)
        actual = self.site("=Packet]", "Packet")
        self.definition(actual, self.site("struct Packet", "Packet"), 4)
        self.preview(actual, "Packet", "Frame", self.sources["top"].replace("Packet", "Frame"))
        self.formatted("through", "through[T: type]")
        self.shutdown()

    def test_unchecked_argument_blocks_local_type_rename(self):
        self.workspace("""module top(in x:Packet,out q:Packet){
struct Packet{source:bit}
if 0==1 { inst spare=unselected[T=Packet](a=x) }
drive q=x
}
""")
        self.readonly(self.site("struct Packet", "Packet"))
        self.assertIsNone(self.request("textDocument/definition", **self.site("=Packet]", "Packet")))
        self.shutdown()

    def test_connect(self):
        self.workspace("""module top(sink src:Wire,source dst:Wire){
interface Wire{out data:bit,in ready:bit}
for i in 1 {
inst u[i]=pass()
connect src->u[i].a
}
connect u[0].b->dst
if 0==1 { connect u[0].b -> src }
}
""", pass_through="""module pass(sink a:Link,source b:Link){
interface Link{in ready:bit,out data:bit}
connect a->b
}
""")
        self.definition(self.site("src->", "src"), self.site("sink src", "src"), 2)
        self.definition(self.site("->dst", "dst"), self.site("source dst", "dst"), 2)
        self.definition(self.site("u[0]", "u"), self.site("inst u", "u"), 3)
        target = self.site(".a", "a")
        self.definition(target, self.site("sink a", "a", "pass_through"), 3)
        self.assertIsNone(self.request("textDocument/definition", **self.site("b -> src", "src")))
        self.readonly(target)
        self.formatted("top", "connect src -> u[i].a")
        self.shutdown()

    def test_const_list(self):
        self.workspace("""module top[W:pos=3,const WIDTHS=[8,W,3]](out q:uint[8]){
const K=$len(WIDTHS)
drive q=$offset(WIDTHS,K)+$at(WIDTHS,1)+$sum(WIDTHS)
}
""")
        self.symbol("WIDTHS", 14)
        self.definition(self.site("[8,W", "W"), self.site("W:pos", "W"), 2)
        ref = self.site("$at(WIDTHS", "WIDTHS")
        self.definition(ref, self.site("const WIDTHS", "WIDTHS"), 5)
        self.preview(ref, "WIDTHS", "sizes", self.sources["top"].replace("WIDTHS", "sizes"))
        self.assertIsNone(self.request("textDocument/definition", **self.site("$at", "at")))
        self.formatted("top", "const WIDTHS = [8, W, 3]")
        self.shutdown()
