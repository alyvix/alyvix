// SPDX-FileCopyrightText: 2026 Alan Pipitone
// SPDX-License-Identifier: GPL-3.0-or-later

//! The two hashes of a test case and the canonical form they are taken on. The rules are in
//! `alyvix/spec/archive.md`; a change here changes the identity of every stored test case.

use std::borrow::Cow;
use std::fmt::{self, Write as _};
use std::str::FromStr;

use serde::{Deserialize, Serialize};
use serde_json::Value;
use sha2::{Digest as _, Sha256};

use crate::error::{Error, Result};

/// A SHA-256 value, written as 64 lowercase hexadecimal digits.
#[derive(Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(into = "String", try_from = "String")]
pub struct Sha256Digest(pub [u8; 32]);

impl Sha256Digest {
    pub fn of(data: &[u8]) -> Self {
        Self(Sha256::digest(data).into())
    }
}

impl fmt::Display for Sha256Digest {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        self.0.iter().try_for_each(|byte| write!(f, "{byte:02x}"))
    }
}

impl fmt::Debug for Sha256Digest {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{self}")
    }
}

impl FromStr for Sha256Digest {
    type Err = &'static str;

    fn from_str(text: &str) -> std::result::Result<Self, Self::Err> {
        const EXPECTED: &str = "a SHA-256 value is 64 lowercase hexadecimal digits";
        let digits = text.as_bytes();
        if digits.len() != 64 {
            return Err(EXPECTED);
        }
        let digit = |c: u8| match c {
            b'0'..=b'9' => Ok(c - b'0'),
            b'a'..=b'f' => Ok(c - b'a' + 10),
            _ => Err(EXPECTED),
        };
        let mut bytes = [0; 32];
        for (byte, pair) in bytes.iter_mut().zip(digits.chunks_exact(2)) {
            *byte = digit(pair[0])? << 4 | digit(pair[1])?;
        }
        Ok(Self(bytes))
    }
}

impl TryFrom<String> for Sha256Digest {
    type Error = &'static str;

    fn try_from(text: String) -> std::result::Result<Self, Self::Error> {
        text.parse()
    }
}

impl From<Sha256Digest> for String {
    fn from(digest: Sha256Digest) -> Self {
        digest.to_string()
    }
}

/// The two hashes of a test case.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Hashes {
    /// What runs: `testcase.json`, the code, the templates, the files, the requirements.
    pub logic: Sha256Digest,
    /// The logic plus `layout.json` and the screenshots.
    pub content: Sha256Digest,
}

enum Covered {
    Logic,
    ContentOnly,
}

fn covered(path: &str) -> Option<Covered> {
    let starts = |prefix: &str| path.starts_with(prefix);
    if matches!(path, "testcase.json" | "requirements.txt")
        || starts("code/")
        || starts("assets/templates/")
        || starts("assets/files/")
    {
        Some(Covered::Logic)
    } else if path == "layout.json" || starts("assets/screenshots/") {
        Some(Covered::ContentOnly)
    } else {
        None
    }
}

/// Hash the entries of one test case. `entries` gives the paths inside the test case, sorted.
pub(crate) fn hashes<'a>(entries: impl Iterator<Item = (&'a str, &'a [u8])>) -> Result<Hashes> {
    // Each list is what `sha256sum` prints for the canonical files: easy to check by hand.
    let mut logic = String::new();
    let mut content = String::new();
    for (path, data) in entries {
        let Some(covered) = covered(path) else {
            continue;
        };
        let line = format!("{}  {path}\n", Sha256Digest::of(&canonical(path, data)?));
        if matches!(covered, Covered::Logic) {
            logic.push_str(&line);
        }
        content.push_str(&line);
    }
    Ok(Hashes {
        logic: Sha256Digest::of(logic.as_bytes()),
        content: Sha256Digest::of(content.as_bytes()),
    })
}

/// The form of an entry that is hashed, so that formatting and line ends do not change a hash.
fn canonical<'a>(path: &str, data: &'a [u8]) -> Result<Cow<'a, [u8]>> {
    let is_json = matches!(
        path,
        "testcase.json" | "layout.json" | "assets/screenshots/index.json"
    );
    let is_text = path == "requirements.txt" || path.starts_with("code/");
    if !is_json && !is_text {
        return Ok(Cow::Borrowed(data));
    }
    let invalid = |message: String| Error::InvalidEntry {
        path: path.to_owned(),
        message,
    };
    let text = std::str::from_utf8(data).map_err(|_| invalid("it is not UTF-8 text".to_owned()))?;
    let text = text.strip_prefix('\u{feff}').unwrap_or(text);
    if is_json {
        let value: Value =
            serde_json::from_str(text).map_err(|err| invalid(format!("it is not JSON: {err}")))?;
        let mut out = String::new();
        write_canonical_json(&value, &mut out)
            .map_err(|()| invalid("a number is too large".to_owned()))?;
        Ok(Cow::Owned(out.into_bytes()))
    } else {
        Ok(Cow::Owned(
            text.replace("\r\n", "\n").replace('\r', "\n").into_bytes(),
        ))
    }
}

/// JSON Canonicalization Scheme, RFC 8785. Written by hand so that the result does not depend
/// on the features of `serde_json` that another crate of the same build may turn on.
///
/// The only error is a number that is not finite, which RFC 8785 refuses.
fn write_canonical_json(value: &Value, out: &mut String) -> std::result::Result<(), ()> {
    match value {
        Value::Null => out.push_str("null"),
        Value::Bool(flag) => out.push_str(if *flag { "true" } else { "false" }),
        Value::Number(number) => {
            let number = number.as_f64().filter(|n| n.is_finite()).ok_or(())?;
            write_number(number, out);
        }
        Value::String(text) => write_string(text, out),
        Value::Array(items) => {
            out.push('[');
            for (index, item) in items.iter().enumerate() {
                if index > 0 {
                    out.push(',');
                }
                write_canonical_json(item, out)?;
            }
            out.push(']');
        }
        Value::Object(members) => {
            // RFC 8785 sorts the names as UTF-16 code units.
            let mut members: Vec<(&String, &Value)> = members.iter().collect();
            members.sort_by(|a, b| a.0.encode_utf16().cmp(b.0.encode_utf16()));
            out.push('{');
            for (index, (name, member)) in members.into_iter().enumerate() {
                if index > 0 {
                    out.push(',');
                }
                write_string(name, out);
                out.push(':');
                write_canonical_json(member, out)?;
            }
            out.push('}');
        }
    }
    Ok(())
}

fn write_string(text: &str, out: &mut String) {
    out.push('"');
    for c in text.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\u{08}' => out.push_str("\\b"),
            '\u{0c}' => out.push_str("\\f"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c < '\u{20}' => {
                // Writing into a string cannot fail.
                let _ = write!(out, "\\u{:04x}", c as u32);
            }
            c => out.push(c),
        }
    }
    out.push('"');
}

/// A finite number as ECMAScript writes it (`Number.prototype.toString`), which RFC 8785 asks
/// for.
fn write_number(number: f64, out: &mut String) {
    if number == 0.0 {
        out.push('0');
        return;
    }
    // Rust gives the shortest digits that read back to the same double, as "d.ddde-7".
    let scientific = format!("{number:e}");
    let (mantissa, exponent) = scientific.split_once('e').unwrap_or((&scientific, "0"));
    let (sign, mantissa) = match mantissa.strip_prefix('-') {
        Some(rest) => ("-", rest),
        None => ("", mantissa),
    };
    let digits: String = mantissa.chars().filter(char::is_ascii_digit).collect();
    let count = digits.len() as i32;
    // The value is 0.digits x 10^point.
    let point = exponent.parse::<i32>().unwrap_or(0) + 1;

    out.push_str(sign);
    if (count..=21).contains(&point) {
        out.push_str(&digits);
        out.extend(std::iter::repeat_n('0', (point - count) as usize));
    } else if (1..=21).contains(&point) {
        let (whole, fraction) = digits.split_at(point as usize);
        out.push_str(whole);
        out.push('.');
        out.push_str(fraction);
    } else if (-5..=0).contains(&point) {
        out.push_str("0.");
        out.extend(std::iter::repeat_n('0', (-point) as usize));
        out.push_str(&digits);
    } else {
        let (first, rest) = digits.split_at(1);
        out.push_str(first);
        if !rest.is_empty() {
            out.push('.');
            out.push_str(rest);
        }
        let exponent = point - 1;
        // Writing into a string cannot fail.
        let _ = write!(
            out,
            "e{}{}",
            if exponent < 0 { '-' } else { '+' },
            exponent.abs()
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn canonical_json(text: &str) -> String {
        String::from_utf8(
            canonical("testcase.json", text.as_bytes())
                .unwrap()
                .into_owned(),
        )
        .unwrap()
    }

    #[test]
    fn numbers_are_written_as_rfc_8785_asks() {
        // Values from the table of appendix B of RFC 8785 and from the ECMAScript rules.
        for (source, expected) in [
            ("0", "0"),
            ("-0.0", "0"),
            ("1.0", "1"),
            ("-1.50", "-1.5"),
            ("1e21", "1e+21"),
            ("999999999999999900000", "999999999999999900000"),
            ("1E23", "1e+23"),
            ("9007199254740992", "9007199254740992"),
            ("295147905179352830000", "295147905179352830000"),
            ("0.000001", "0.000001"),
            ("0.0000001", "1e-7"),
            ("9.999999999999997e-7", "9.999999999999997e-7"),
            ("333333333.33333329", "333333333.3333333"),
            ("5e-324", "5e-324"),
            ("1.7976931348623157e308", "1.7976931348623157e+308"),
            ("123.456", "123.456"),
            ("1280", "1280"),
        ] {
            assert_eq!(canonical_json(source), expected, "{source}");
        }
    }

    #[test]
    fn formatting_and_member_order_do_not_change_the_canonical_form() {
        // The example of section 3.2.3 of RFC 8785, without its number members.
        let first = "{\r\n  \"\\u20ac\": \"Euro Sign\",\n  \"\\r\": \"Carriage Return\",\n  \
                     \"1\": \"One\",\n  \"\\ud83d\\ude00\": \"Emoji\",\n  \"\\ufb33\": \"Hebrew\"\n}";
        let second = "\u{feff}{\"1\":\"One\",\"\u{fb33}\":\"Hebrew\",\"\u{1f600}\":\"Emoji\",\
                      \"\\r\":\"Carriage Return\",\"\u{20ac}\":\"Euro Sign\"}";
        let expected = "{\"\\r\":\"Carriage Return\",\"1\":\"One\",\"\u{20ac}\":\"Euro Sign\",\
                        \"\u{1f600}\":\"Emoji\",\"\u{fb33}\":\"Hebrew\"}";
        assert_eq!(canonical_json(first), expected);
        assert_eq!(canonical_json(second), expected);
        assert_eq!(
            canonical_json("[\"\\u0000\\u001f\\\"\\\\/\"]"),
            "[\"\\u0000\\u001f\\\"\\\\/\"]"
        );
    }

    #[test]
    fn line_ends_of_code_do_not_change_a_hash() {
        let hash = |code: &str| {
            let entries = [
                ("code/n1.py", code.as_bytes()),
                ("testcase.json", b"{}".as_slice()),
            ];
            hashes(entries.into_iter()).unwrap()
        };
        assert_eq!(hash("a = 1\nb = 2\n"), hash("\u{feff}a = 1\r\nb = 2\r"));
        assert_ne!(hash("a = 1\nb = 2\n"), hash("a = 1\nb = 3\n"));
    }

    #[test]
    fn the_layout_and_the_screenshots_change_only_the_content_hash() {
        let with_layout = |layout: &'static str| {
            let entries = [
                (
                    "assets/files/data.json",
                    b"{ \"kept\" : \"as it is\" }".as_slice(),
                ),
                ("layout.json", layout.as_bytes()),
                ("manifest.json", b"not hashed".as_slice()),
                ("testcase.json", b"{}".as_slice()),
            ];
            hashes(entries.into_iter()).unwrap()
        };
        let (first, second) = (with_layout("{\"x\": 1}"), with_layout("{\"x\": 2}"));
        assert_eq!(first.logic, second.logic);
        assert_ne!(first.content, second.content);
        assert_ne!(first.logic, first.content);
        // The logic hash is the hash of the list that `sha256sum` would print.
        let list = format!(
            "{}  assets/files/data.json\n{}  testcase.json\n",
            Sha256Digest::of(b"{ \"kept\" : \"as it is\" }"),
            Sha256Digest::of(b"{}")
        );
        assert_eq!(first.logic, Sha256Digest::of(list.as_bytes()));
    }

    #[test]
    fn a_digest_is_read_only_in_its_one_written_form() {
        let text = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08";
        assert_eq!(Sha256Digest::of(b"test").to_string(), text);
        assert_eq!(
            text.parse::<Sha256Digest>().unwrap(),
            Sha256Digest::of(b"test")
        );
        assert!(text.to_uppercase().parse::<Sha256Digest>().is_err());
        assert!(text[1..].parse::<Sha256Digest>().is_err());
    }
}
