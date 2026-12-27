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
    let source = "// import Hidden from \"invalid\"\r\n\u{3000}import Blocks from \"../元件 甲/blocks.xdl\" // comment
        import More // no semicolons
        from \"./more.xdl\" module Top";
    let Header::Module { name, imports } = header(source).unwrap() else {
        panic!("expected module header")
    };
    assert_eq!(name.text, "Top");
    assert_eq!(name.at, module_name(source).unwrap().at);
    assert_eq!(token(source, name.at), "Top");
    assert_eq!(imports.len(), 2);
    assert_eq!(imports[0].name.text, "Blocks");
    assert_eq!(imports[0].name.at.column, 9);
    assert_eq!(imports[0].path.text, "../元件 甲/blocks.xdl");
    assert_eq!(imports[1].name.text, "More");
    assert_eq!(imports[1].path.text, "./more.xdl");
    for import in imports {
        assert!(!import.logical);
        assert_eq!(token(source, import.name.at), import.name.text);
        assert_eq!(
            token(source, import.path.at),
            format!("\"{}\"", import.path.text)
        );
    }

    let catalog = r#"library Blocks {
        private Leaf from "detail/Leaf.xdl"
        export Buffer from "../共用 库/Buffer.xdl" export Other from "Other.xdl"
    } // eof"#;
    let Header::Library { name, members } = header(catalog).unwrap() else {
        panic!("expected library")
    };
    assert_eq!(name.text, "Blocks");
    assert_eq!(token(catalog, name.at), name.text);
    assert_eq!(members.len(), 3);
    assert!(!members[0].public && members[1].public && members[2].public);
    for (member, (name, path)) in members.iter().zip([
        ("Leaf", "detail/Leaf.xdl"),
        ("Buffer", "../共用 库/Buffer.xdl"),
        ("Other", "Other.xdl"),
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
    for (prefix, expected_tokens) in [("", 2), ("import K from \"k.xdl\" ", 6)] {
        let src = format!(
            "{prefix}module // split\n Unused(??? \"missing quote\n{}",
            "let ".repeat(8192)
        );
        assert_eq!(lexer::lex_header(&src).len(), expected_tokens + 1);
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
    let src = r#"import Blocks from "lib/blocks.xdl"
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
        "import K from \"k.xdl\" import K from \"other.xdl\"",
        "import K from \"k.xdl\" import Other from \"k.xdl\"",
        "import K from k.xdl",
        "import K from \"k.xdl",
        "import K \"k.xdl\"",
        "import from \"k.xdl\"",
        "import K from \"a\nb.xdl\"",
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
        ".xdl",
        "part/.xdl",
        "/abs.xdl",
        "C:/abs.xdl",
        "a\\b.xdl",
        "a\0b.xdl",
        "a\tb.xdl",
        "a.xdlt",
        "a.xdl ",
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
        "library K { private B from \"b.xdl\" }",
        "library K { public B from \"b.xdl\" }",
        "library K { export B from \"b.xdl\" private B from \"other.xdl\" }",
        "library K { export B from \"b.xdl\" export C from \"b.xdl\" }",
        "library K { export B from \"b.xdl\"",
        "library K { export B from \"b.xdl\" } module B(in x:bit) {}",
        "library K { export B from \"b.xdl\" } library W { export A from \"a.xdl\" }",
        "import K from \"k.xdl\" library L { export B from \"b.xdl\" }",
    ] {
        assert!(header(source).is_err(), "{source}");
    }
}
