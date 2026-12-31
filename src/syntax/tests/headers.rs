use super::*;

fn token(source: &str, at: Span) -> String {
    source
        .lines()
        .nth(at.line - 1)
        .unwrap()
        .chars()
        .skip(at.column - 1)
        .take(at.end_column - at.column)
        .collect()
}

#[test]
fn imports_and_library_members_retain_order_and_quoted_spans() {
    let source = "// import Hidden from \"invalid\"\r\n\u{3000}import Blocks from \"../元件 甲/blocks.xum\" // comment
        import More // no semicolons
        from \"./more.xum\" module Top";
    let Header::Module { name, imports } = header(source).unwrap() else {
        panic!("expected module header")
    };
    assert_eq!(name.text, "Top");
    assert_eq!(name.at, module_name(source).unwrap().at);
    assert_eq!(token(source, name.at), "Top");
    assert_eq!(imports.len(), 2);
    assert_eq!(imports[0].name.text, "Blocks");
    assert_eq!(imports[0].name.at.column, 9);
    assert_eq!(imports[0].path.text, "../元件 甲/blocks.xum");
    assert_eq!(imports[1].name.text, "More");
    assert_eq!(imports[1].path.text, "./more.xum");
    for import in imports {
        assert!(!import.logical);
        assert_eq!(token(source, import.name.at), import.name.text);
        assert_eq!(
            token(source, import.path.at),
            format!("\"{}\"", import.path.text)
        );
    }

    let catalog = r#"library Blocks {
        private Leaf from "detail/Leaf.xum"
        export Buffer from "../共用 库/Buffer.xum" export Other from "Other.xum"
    } // eof"#;
    let Header::Library { name, members } = header(catalog).unwrap() else {
        panic!("expected library")
    };
    assert_eq!(name.text, "Blocks");
    assert_eq!(token(catalog, name.at), name.text);
    assert_eq!(members.len(), 3);
    assert!(!members[0].public && members[1].public && members[2].public);
    for (member, (name, path)) in members.iter().zip([
        ("Leaf", "detail/Leaf.xum"),
        ("Buffer", "../共用 库/Buffer.xum"),
        ("Other", "Other.xum"),
    ]) {
        assert_eq!((&*member.name.text, &*member.path.text), (name, path));
        assert_eq!(token(catalog, member.name.at), name);
        assert_eq!(token(catalog, member.path.at), format!("\"{path}\""));
    }
    assert!(module_name(catalog).is_err());
    assert!(parse(catalog).is_err());
}

#[test]
fn index_never_lexes_module_bodies_and_full_parse_consumes_one_module() {
    for (prefix, expected_tokens) in [("", 2), ("import K from \"k.xum\" ", 6)] {
        let src = format!(
            "{prefix}module // split\n Unused(??? \"missing quote\n{}",
            "let ".repeat(8192)
        );
        assert_eq!(lexer::lex_header(&src).unwrap().len(), expected_tokens + 1);
        assert_eq!(module_name(&src).unwrap().text, "Unused");
        let Header::Module { name, imports } = header(&src).unwrap() else {
            panic!("expected module header")
        };
        assert_eq!(name.text, "Unused");
        assert_eq!(imports.len(), usize::from(!prefix.is_empty()));
        assert!(parse(&src).is_err());
        let two = format!("{prefix}module A(in x:bit) {{}} module B(in y:bit) {{}}");
        assert_eq!(parse(&two).unwrap_err().code, "E_SYNTAX");
    }
}

#[test]
fn qualified_calls_preserve_parameters_arguments_and_port_references() {
    let src = r#"import Blocks from "lib/blocks.xum"
        module Top(in x:bit, out y:bit) {
            inst first = Blocks.Buffer[W=8](data=x)
            inst second = Blocks // split name
                . Buffer(data=first.result)
            drive y = second.result
        }"#;
    let parsed = parse(src).unwrap();
    let [Binding::Instance(first), Binding::Instance(second)] = &parsed.blocks[0].bindings[..]
    else {
        panic!("expected two instances")
    };
    assert_eq!(first.module.text, "Blocks.Buffer");
    assert_eq!(token(src, first.module.at), "Blocks.Buffer");
    assert_eq!(second.module.text, first.module.text);
    assert_eq!(token(src, second.module.at), "Blocks");
    assert_eq!(first.params[0].0.text, "W");
    assert!(matches!(&first.params[0].1.kind, ExprKind::Number(n) if n == "8"));
    assert!(second.params.is_empty());
    assert_eq!(second.inputs[0].0.text, "data");
    assert!(matches!(&second.inputs[0].1.kind, ExprKind::Ref(n) if n == "first.result"));
    for ty in ["A.", ".B", "A..B", "A.B.C", "A.bit"] {
        let source = format!("module T(in x:bit) {{ inst u = {ty}(x=x) }}");
        assert!(parse(&source).is_err(), "{ty}");
    }
}

#[test]
fn library_keywords_are_contextual() {
    let src = "module library(in import:bit, out export:bit) { let private = import drive export = private }";
    let parsed = parse(src).unwrap();
    assert_eq!(parsed.name.text, "library");
    assert_eq!(parsed.ports[0].name.text, "import");
    assert_eq!(parsed.ports[1].name.text, "export");
    assert!(matches!(&parsed.blocks[0].bindings[0], Binding::Let(n, _) if n.text == "private"));
}

#[test]
fn malformed_imports_are_rejected_by_index_and_full_parser() {
    for prefix in [
        "import K from \"k.xum\" import K from \"other.xum\"",
        "import K from \"k.xum\" import Other from \"k.xum\"",
        "import K from k.xum",
        "import K from \"k.xum",
        "import K \"k.xum\"",
        "import from \"k.xum\"",
        "import K from \"a\nb.xum\"",
    ] {
        let source = format!("{prefix}\n module M(in x:bit) {{}}");
        let error = header(&source).unwrap_err();
        for other in [
            module_name(&source).unwrap_err(),
            parse(&source).unwrap_err(),
        ] {
            assert_eq!((error.code, error.at), (other.code, other.at), "{prefix}");
        }
    }
    for path in [
        "",
        ".xum",
        "part/.xum",
        "/abs.xum",
        "C:/abs.xum",
        "a\\b.xum",
        "a\0b.xum",
        "a\tb.xum",
        "a.xumt",
        "a.xum ",
        "../no_extension",
    ] {
        let import = format!("import A from \"{path}\" module T");
        let library = format!("library A {{ export B from \"{path}\" }}");
        for (src, expected) in [(import, "E_IMPORT"), (library, "E_LIBRARY")] {
            let err = header(&src).unwrap_err();
            assert_eq!(err.code, expected, "{src}");
            assert_eq!(token(&src, err.at), format!("\"{path}\""));
        }
    }
}

#[test]
fn library_is_one_complete_declaration_with_at_least_one_export() {
    for source in [
        "library K {}",
        "library K { private B from \"b.xum\" }",
        "library K { public B from \"b.xum\" }",
        "library K { export B from \"b.xum\" private B from \"other.xum\" }",
        "library K { export B from \"b.xum\" export C from \"b.xum\" }",
        "library K { export B from \"b.xum\"",
        "library K { export B from \"b.xum\" } module B(in x:bit) {}",
        "library K { export B from \"b.xum\" } library W { export A from \"a.xum\" }",
        "import K from \"k.xum\" library L { export B from \"b.xum\" }",
    ] {
        assert!(header(source).is_err(), "{source}");
    }
}

#[test]
fn logical_imports_keep_full_keys_and_only_bind_local_names() {
    let source = r#"import Trial
        import common.math
        import other.math as M
        import Utilities as U
        import Blocks from "lib/blocks.xum"
        module Top(in as:bit, out y:bit) {
            inst a = math.Buffer(data=as)
            inst b = M.Buffer(data=a.result)
            drive y = b.result
        }"#;
    let Header::Module { name, imports } = header(source).unwrap() else {
        panic!("expected module header")
    };
    assert_eq!(module_name(source).unwrap().at, name.at);
    assert_eq!(imports.len(), 5);
    for (import, (key, local)) in imports.iter().zip([
        ("Trial", "Trial"),
        ("common.math", "math"),
        ("other.math", "M"),
        ("Utilities", "U"),
    ]) {
        assert!(import.logical);
        assert_eq!(import.path.text, key);
        assert_eq!(import.name.text, local);
        assert_eq!(token(source, import.path.at), key);
        assert_eq!(token(source, import.name.at), local);
    }
    assert!(!imports[4].logical);
    assert_eq!(imports[4].name.text, "Blocks");
    let parsed = parse(source).unwrap();
    assert_eq!(parsed.ports[0].name.text, "as");
    let [Binding::Instance(a), Binding::Instance(b)] = &parsed.blocks[0].bindings[..] else {
        panic!("expected both instances")
    };
    assert_eq!(a.module.text, "math.Buffer");
    assert_eq!(b.module.text, "M.Buffer");
    assert_eq!(parse_standalone(source).unwrap_err().code, "E_IMPORT");
}

#[test]
fn logical_segments_and_aliases_are_contextual_and_can_span_lines() {
    let src = "import a . b // first line\r\n . as\nimport other.thing as\n    import\nmodule as";
    let Header::Module { name, imports } = header(src).unwrap() else {
        panic!("expected module header")
    };
    assert_eq!(name.text, "as");
    assert_eq!(imports[0].path.text, "a.b.as");
    assert_eq!(token(src, imports[0].path.at), "a . b");
    assert_eq!(imports[0].name.text, "as");
    assert_eq!(imports[0].name.at.line, 2);
    assert_eq!(imports[1].name.text, "import");
    assert_eq!(imports[1].name.at.line, 4);
}

#[test]
fn repeated_keys_and_local_name_collisions_point_to_the_second_occurrence() {
    for (first, second, conflict) in [
        ("a.math", "b.math", "math"),
        ("a.math as M", "other as M", "M"),
        ("a.math as A", "a.math as B", "a.math"),
        ("Trial", "Trial as T", "Trial"),
        ("Trial as T", "lib.T", "T"),
        ("T from \"t.xum\"", "other as T", "T"),
        ("other as T", "T from \"t.xum\"", "T"),
    ] {
        let src = format!("import {first}\nimport {second}\nmodule T(in x:bit) {{}}");
        for err in [
            header(&src).unwrap_err(),
            module_name(&src).unwrap_err(),
            parse(&src).unwrap_err(),
        ] {
            assert_eq!(err.code, "E_IMPORT", "{src}");
            assert_eq!(err.at.line, 2, "{src}");
            assert_eq!(token(&src, err.at), conflict, "{src}");
        }
    }
}

#[test]
fn logical_imports_reject_malformed_names_and_path_aliases() {
    for item in [
        "",
        ".a",
        "a.",
        "a..b",
        "a.1x",
        "a.bit",
        "a/b",
        "a.*",
        "a.\"x\"",
        "a as",
        "a as 123",
        "a as bit",
        "a as x.y",
        "a as x as y",
        "a.b from \"a.xum\"",
        "a as A from \"a.xum\"",
        "a from \"a.xum\" as A",
    ] {
        let src = format!("import {item}\nmodule Top(in x:bit) {{}}");
        let err = header(&src).unwrap_err();
        for other in [parse(&src).unwrap_err(), module_name(&src).unwrap_err()] {
            assert_eq!((err.code, err.at), (other.code, other.at), "{item}");
        }
    }
    let source = "import a.b\nmodule Top(in x:bit) { inst u = a.b.Buffer(data=x) }";
    assert_eq!(parse(source).unwrap_err().code, "E_SYNTAX");
}

#[test]
fn long_logical_imports_are_iterative_and_index_only_the_header() {
    let key = format!("{}tail", "part.".repeat(16_384));
    let mut source = format!("import {key}\n");
    for n in 0..1_024 {
        source.push_str(&format!("import other.unit{n} as Unit{n}\n"));
    }
    source.push_str("module Top(???");
    let Header::Module { imports, .. } = header(&source).unwrap() else {
        panic!("expected module header")
    };
    assert_eq!(imports.len(), 1_025);
    assert_eq!(imports[0].path.text, key);
    assert_eq!(imports[0].name.text, "tail");
    assert_eq!(imports[0].name.at.column, 8 + 5 * 16_384);
    assert_eq!(imports.last().unwrap().name.text, "Unit1023");
    assert_eq!(module_name(&source).unwrap().text, "Top");
    assert!(parse(&source).is_err());
}

#[test]
fn reserved_segments_are_valid_keys_but_require_usable_local_names() {
    let src = "import std.bits as B
        import bits as C
        import a.module.util
        import module as D
        import module.from.clock as E
        import a.module as F
        import from as G
        import from.math
        import Z as import
        module as(in x: bit, out y: bit) {
            inst u = B.Buffer(data=x)
            drive y = u.result
        }";
    let Header::Module { name, imports } = header(src).unwrap() else {
        panic!("expected module header")
    };
    assert_eq!(name.text, "as");
    assert_eq!(module_name(src).unwrap().at, name.at);
    assert_eq!(parse(src).unwrap().name.at, name.at);
    let tokens = lexer::lex_header(src).unwrap();
    assert_eq!(tokens[tokens.len() - 2].at, name.at);
    let expected = [
        ("std.bits", "B"),
        ("bits", "C"),
        ("a.module.util", "util"),
        ("module", "D"),
        ("module.from.clock", "E"),
        ("a.module", "F"),
        ("from", "G"),
        ("from.math", "math"),
        ("Z", "import"),
    ];
    assert_eq!(imports.len(), expected.len());
    for (import, (path, local)) in imports.iter().zip(expected) {
        assert!(import.logical);
        assert_eq!(import.path.text, path);
        assert_eq!(token(src, import.path.at), path);
        assert_eq!(import.name.text, local);
        assert_eq!(token(src, import.name.at), local);
    }

    for key in ["std.bit", "bit", "module", "foo.module"] {
        let src = format!("import {key}\nmodule Top(in x:bit) {{}}");
        for err in [
            header(&src).unwrap_err(),
            module_name(&src).unwrap_err(),
            parse(&src).unwrap_err(),
        ] {
            assert_eq!(err.code, "E_NAME");
            assert_eq!(err.at.line, 1);
            assert_eq!(token(&src, err.at), key.rsplit('.').next().unwrap());
            assert!(err.message.contains("as Alias"), "{}", err.message);
        }
    }
    for src in [
        "import std.bits as bit module Top",
        "import bit from \"bits.xum\" module Top",
        "library bit { export B from \"B.xum\" }",
        "library L { export bit from \"bits.xum\" }",
    ] {
        assert_eq!(header(src).unwrap_err().code, "E_NAME", "{src}");
    }
    let src = "import std.bits as B module Top(in x:bit) {inst u=B.bit(x=x)}";
    assert_eq!(parse(src).unwrap_err().code, "E_NAME");

    for key in ["std.bits", "bits", "exact_div"] {
        let src = format!("import {key}\nmodule Top(in x:bit) {{}}");
        let Header::Module { imports, .. } = header(&src).unwrap() else {
            panic!("expected module header")
        };
        assert_eq!(imports[0].name.text, key.rsplit('.').next().unwrap());
        parse(&src).unwrap();
    }
    header("library bits { export exact_div from \"exact_div.xum\" }").unwrap();
    parse("import bits from \"bits.xum\" module Top(in x:bit) {inst u=bits.bits(x=x)}").unwrap();
}
