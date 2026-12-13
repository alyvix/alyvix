// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The syntax tree of a TypeScript or JavaScript script, for the converter of scripts.
//!
//! The script is only parsed, never run. Python gets the whole tree at once as nested tuples:
//! `(kind, field, named, start, end, line, children)`. `kind` is the name of the node in the
//! grammar, or the text of a token (`"const"`, `"=>"`); `ERROR` is text that the grammar could
//! not read, `MISSING` a token that the parser added to go on. `field` is the name the parent
//! gives the node, when it gives one. `start` and `end` are bytes of the source as UTF-8, and
//! `line` counts from 1.

use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyList, PyTuple};
use tree_sitter::{Node, Parser, Tree, TreeCursor};

/// Deeper than any script that a person writes. The converter walks the tree with recursion,
/// and Python allows about a thousand calls inside each other.
const DEPTH_MAX: usize = 400;

/// A node whose children are being read.
struct Open<'py, 'tree> {
    node: Node<'tree>,
    field: Option<&'tree str>,
    children: Vec<Bound<'py, PyTuple>>,
}

impl<'py, 'tree> Open<'py, 'tree> {
    fn under(cursor: &TreeCursor<'tree>) -> Self {
        Self {
            node: cursor.node(),
            field: cursor.field_name(),
            children: Vec::new(),
        }
    }

    fn close(self, py: Python<'py>) -> PyResult<Bound<'py, PyTuple>> {
        let node = self.node;
        let kind = if node.is_missing() {
            "MISSING"
        } else {
            node.kind()
        };
        let children = PyList::new(py, self.children)?;
        (
            kind,
            self.field,
            node.is_named(),
            node.start_byte(),
            node.end_byte(),
            node.start_position().row + 1,
            children,
        )
            .into_pyobject(py)
    }
}

fn parse(source: &str, tsx: bool) -> Option<Tree> {
    let language = if tsx {
        tree_sitter_typescript::LANGUAGE_TSX
    } else {
        tree_sitter_typescript::LANGUAGE_TYPESCRIPT
    };
    let mut parser = Parser::new();
    parser.set_language(&language.into()).ok()?;
    parser.parse(source, None)
}

/// The syntax tree of `source`, read as TypeScript, which JavaScript is a part of; `tsx` reads
/// the tags of JSX too. A script with mistakes still gives a tree, with `ERROR` and `MISSING`
/// nodes where they are.
#[pyfunction]
pub fn parse_script<'py>(
    py: Python<'py>,
    source: &str,
    tsx: bool,
) -> PyResult<Bound<'py, PyTuple>> {
    let tree = py
        .detach(|| parse(source, tsx))
        .ok_or_else(|| PyRuntimeError::new_err("the parser of scripts could not start"))?;
    let mut cursor = tree.walk();
    let mut open: Vec<Open<'py, '_>> = Vec::new();
    loop {
        if open.len() == DEPTH_MAX {
            return Err(PyValueError::new_err("the script is nested too deeply"));
        }
        open.push(Open::under(&cursor));
        if cursor.goto_first_child() {
            continue;
        }
        // The node under the cursor is whole: close it, and each parent that has no child left.
        while let Some(whole) = open.pop() {
            let whole = whole.close(py)?;
            match open.last_mut() {
                Some(parent) => parent.children.push(whole),
                None => return Ok(whole),
            }
            if cursor.goto_next_sibling() {
                break;
            }
            cursor.goto_parent();
        }
    }
}
