//! Command line quoting as parsed by the Microsoft C runtime.

/// Append one argument to a UTF-16 command line, quoting when required.
pub fn append_argument(line: &mut Vec<u16>, argument: &[u16]) {
    const SPACE: u16 = b' ' as u16;
    const TAB: u16 = b'\t' as u16;
    const QUOTE: u16 = b'"' as u16;
    const BACKSLASH: u16 = b'\\' as u16;

    if !line.is_empty() {
        line.push(SPACE);
    }
    let plain = !argument.is_empty()
        && !argument
            .iter()
            .any(|&unit| unit == SPACE || unit == TAB || unit == QUOTE);
    if plain {
        line.extend_from_slice(argument);
        return;
    }
    line.push(QUOTE);
    let mut backslashes = 0;
    for &unit in argument {
        if unit == BACKSLASH {
            backslashes += 1;
        } else {
            if unit == QUOTE {
                // Escape the preceding backslashes and the quote itself.
                line.extend(std::iter::repeat_n(BACKSLASH, backslashes + 1));
            }
            backslashes = 0;
        }
        line.push(unit);
    }
    // Backslashes before the closing quote must be doubled.
    line.extend(std::iter::repeat_n(BACKSLASH, backslashes));
    line.push(QUOTE);
}

#[cfg(test)]
mod tests {
    use super::append_argument;

    fn quoted(arguments: &[&str]) -> String {
        let mut line = Vec::new();
        for argument in arguments {
            let units: Vec<u16> = argument.encode_utf16().collect();
            append_argument(&mut line, &units);
        }
        String::from_utf16(&line).unwrap()
    }

    #[test]
    fn follows_the_c_runtime_rules() {
        assert_eq!(quoted(&["-u", "-m", "x.y"]), "-u -m x.y");
        assert_eq!(quoted(&[""]), r#""""#);
        assert_eq!(
            quoted(&[r"C:\Program Files\p.exe"]),
            r#""C:\Program Files\p.exe""#
        );
        assert_eq!(quoted(&[r"a b\"]), r#""a b\\""#);
        assert_eq!(quoted(&[r#"say "hi""#]), r#""say \"hi\"""#);
        assert_eq!(quoted(&[r#"a\"b"#]), r#""a\\\"b""#);
        assert_eq!(quoted(&[r"C:\plain\"]), r"C:\plain\");
    }
}
