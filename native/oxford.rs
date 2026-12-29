//! Narrow fast path for OALD9's repetitive semantic markup.
//! Anything outside this grammar falls back to the application's HTMLParser.
//! No script, active element, URL or arbitrary attribute is passed through.
use std::{slice, str};

fn known(tag: &str) -> bool {
    matches!(
        tag,
        "a" | "arrow"
            | "audio"
            | "audio-ams-liju"
            | "audio-brs-liju"
            | "audio-gb"
            | "audio-gb-liju"
            | "audio-gbs-liju"
            | "audio-us"
            | "audio-us-liju"
            | "audio-uss-liju"
            | "audio-wr"
            | "aunbox"
            | "b"
            | "body"
            | "boxblock"
            | "boxtag"
            | "brelabel"
            | "cf"
            | "cf-blk"
            | "chn"
            | "chnsep"
            | "cl"
            | "cl-blk"
            | "cset"
            | "def"
            | "def_qt"
            | "dh"
            | "dh-blk"
            | "dis-g"
            | "div"
            | "dr"
            | "dr-blk"
            | "dr-g"
            | "dr-g-blk"
            | "dr-gs"
            | "dr-l"
            | "drtri"
            | "dtxt"
            | "eb"
            | "eb-blk"
            | "ebi"
            | "ei"
            | "ei-blk"
            | "em"
            | "eph-blk"
            | "exp"
            | "form"
            | "fthzindex"
            | "fthzmark"
            | "ftindex"
            | "geo"
            | "geo-blk"
            | "gl"
            | "gl-blk"
            | "gram"
            | "gram-blk"
            | "gram-g"
            | "h"
            | "h-g"
            | "h2"
            | "h3"
            | "hawl"
            | "hcomma"
            | "hk"
            | "hkey"
            | "id-g"
            | "idm"
            | "idm-blk"
            | "idm-g"
            | "idm-gs"
            | "idm-gs-blk"
            | "idm-l"
            | "if"
            | "if-blk"
            | "if-g"
            | "if-g-blk"
            | "if-gs"
            | "if-gs-blk"
            | "ill"
            | "ill-g"
            | "img"
            | "index"
            | "infl"
            | "inlinelist"
            | "label-g"
            | "label-g-blk"
            | "li"
            | "licontent"
            | "namelabel"
            | "ndv"
            | "or"
            | "p"
            | "phon"
            | "phon-blk"
            | "pos"
            | "pos-blk"
            | "pos-g"
            | "pron"
            | "pron-g"
            | "pron-g-blk"
            | "pron-gs"
            | "pronform"
            | "pronfreq"
            | "ptl"
            | "pv"
            | "pv-blk"
            | "pv-g"
            | "pv-g-blk"
            | "pv-gs"
            | "pv-gs-blk"
            | "pv-l"
            | "pvp-g"
            | "pvp-g-blk"
            | "q"
            | "reg"
            | "reg-blk"
            | "res-g"
            | "rx-g"
            | "sdsymb"
            | "shcut"
            | "shcut-blk"
            | "sn-blk"
            | "sn-blk-nolist"
            | "sn-g"
            | "sn-gs"
            | "span"
            | "sub"
            | "subentry-g"
            | "subj"
            | "subj-blk"
            | "symbol"
            | "titled"
            | "top-g"
            | "topic"
            | "tw"
            | "ul"
            | "un"
            | "unbox"
            | "unbox_morelikethis"
            | "unbox_wordfinder"
            | "und"
            | "unsyn"
            | "use"
            | "use-blk"
            | "utitle"
            | "v"
            | "v-blk"
            | "v-g"
            | "v-g-blk"
            | "v-gs"
            | "v-gs-blk"
            | "vbar"
            | "ve"
            | "vgslabel"
            | "vp"
            | "vp-g"
            | "vp-gs"
            | "vpform"
            | "wdfd"
            | "wx"
            | "x"
            | "x-g-blk"
            | "x-gs"
            | "x-wr"
            | "xh"
            | "xh-blk"
            | "xhm"
            | "xhtml"
            | "xhtml:a"
            | "xhtml:br"
            | "xhtml:li"
            | "xhtml:ol"
            | "xhtml:table"
            | "xhtml:td"
            | "xhtml:th"
            | "xhtml:tr"
            | "xpos"
            | "xpos-blk"
            | "xr-g"
            | "xr-g-blk"
            | "xr-gs"
            | "xr-gs-inner"
            | "xrbold"
            | "xrhead"
            | "xrlabel"
            | "xs"
            | "xs-blk"
            | "xsymb"
            | "xw"
            | "xw-blk"
            | "xwonly"
    )
}

// Other characters escaped by html.escape(..., quote=True) use the Python fallback.
fn quoted(value: &str, out: &mut String) {
    if value.contains('\'') {
        out.push_str(&value.replace('\'', "&#x27;"));
    } else {
        out.push_str(value);
    }
}

// The quoted value has already been checked not to contain markup or entities.
fn link(value: &str, out: &mut String) -> Option<()> {
    if value.contains(['%', '\r', '\n', '\t']) || value.trim() != value {
        return None;
    }
    if let Some(path) = value.strip_prefix("sound://") {
        if path.contains(['?', '#']) || path.trim() != path {
            return None;
        }
        out.push_str(" data-sound=\"");
        quoted(path, out);
    } else if let Some(path) = value
        .strip_prefix("entry://")
        .or_else(|| value.strip_prefix("d:"))
        .or_else(|| value.strip_prefix("x:"))
        .or_else(|| value.strip_prefix("xi:"))
        .or_else(|| value.strip_prefix("xp:"))
    {
        if path.starts_with('#') || path.starts_with("//") {
            return None;
        }
        out.push_str(" data-entry=\"");
        quoted(path.split('#').next()?, out);
    } else if value.starts_with("help") || value.starts_with("add") || value.starts_with("xid:") {
        return Some(());
    } else {
        return None;
    }
    out.push_str("\" href=\"#\"");
    Some(())
}

fn attributes(tag: &str, mut rest: &str, out: &mut String) -> Option<()> {
    while !rest.is_empty() {
        let n = rest.find(['=', ' ']).unwrap_or(rest.len());
        let name = rest[..n].to_ascii_lowercase();
        rest = &rest[n..];
        let mut v = "";
        if rest.starts_with('=') {
            let q = *rest.as_bytes().get(1)?;
            if q != b'"' && q != b'\'' {
                return None;
            }
            let (val, r) = rest[2..].split_once(q as char)?;
            if val.contains(['"', '&', '<', '>']) {
                return None;
            }
            v = val;
            rest = r;
        }
        if !rest.is_empty() && !rest.starts_with(' ') {
            return None;
        }
        rest = rest.trim_start_matches(' ');
        if name.starts_with("on") {
            continue;
        }
        if name == "href" && (tag == "a" || tag == "xhtml:a") {
            link(v, out)?;
            continue;
        }
        if !matches!(
            name.as_str(),
            "bord"
                | "careful"
                | "class"
                | "contents"
                | "context"
                | "cset"
                | "dialog"
                | "e"
                | "gs"
                | "e_id"
                | "e_inline"
                | "e_targeteltid"
                | "eid"
                | "encontext"
                | "firstinblock"
                | "form"
                | "geo"
                | "id"
                | "idd"
                | "itemid"
                | "l1"
                | "l2"
                | "l3"
                | "margined"
                | "n"
                | "name"
                | "neh"
                | "new"
                | "noblk"
                | "nobullet"
                | "ps"
                | "psg"
                | "pub"
                | "reg"
                | "resource"
                | "shcut"
                | "source"
                | "start"
                | "status"
                | "subj"
                | "targeteltid"
                | "thumb"
                | "tofix"
                | "topic"
                | "tranid"
                | "type"
                | "un"
                | "wd"
                | "word"
                | "xt"
        ) && !(name == "href" && matches!(tag, "pron" | "rx-g"))
        {
            return None;
        }
        if v.contains(':') {
            return None;
        }
        out.push(' ');
        out.push_str(&name);
        out.push_str("=\"");
        quoted(v, out);
        out.push('"');
    }
    Some(())
}

// NUL is reserved for isolated start tags that Python will re-parse with _Rewriter.
// No stateful elements are allowed here. Unsupported markup retries the complete record.
fn rewrite(mut s: &str) -> Option<String> {
    if s.contains('\0') {
        return None;
    }
    let mut out = String::with_capacity(s.len() + 256);
    while !s.is_empty() {
        let n = s.find('<').unwrap_or(s.len());
        let text = &s[..n];
        if text.contains('>') || (text.contains('&') && text.replace("&amp;", "").contains('&')) {
            return None;
        }
        out.push_str(text);
        if n == s.len() {
            break;
        }
        let (token, r) = s[n + 1..].split_once('>')?;
        s = r;
        if token.contains('<') || token.ends_with('/') {
            return None;
        }
        let close = token.starts_with('/');
        let raw = if close { &token[1..] } else { token };
        let (name, rest) = raw.split_once(' ').unwrap_or((raw, ""));
        let tag = name.to_ascii_lowercase();
        if !known(&tag) || (close && !rest.is_empty()) {
            return None;
        }
        if matches!(tag.as_str(), "body" | "form") {
            continue;
        }
        if close {
            if !matches!(tag.as_str(), "img" | "audio") {
                out.push_str("</");
                out.push_str(&tag);
                out.push('>');
            }
            continue;
        }
        let begin = out.len();
        out.push('<');
        out.push_str(&tag);
        if tag == "img"
            || tag == "audio"
            || attributes(&tag, rest.trim_start_matches(' '), &mut out).is_none()
        {
            out.truncate(begin);
            out.push_str("\0<");
            out.push_str(token);
            out.push_str(">\0");
        } else {
            out.push('>');
        }
    }
    Some(out)
}

/// # Safety
/// Input and output must denote non-overlapping live arrays for the supplied sizes.
/// No pointers are retained. Zero asks Python to use its standard parser.
#[no_mangle]
pub unsafe extern "C" fn glance_oxford_v1(
    input: *const u8,
    n: usize,
    output: *mut u8,
    capacity: usize,
) -> usize {
    if input.is_null() || output.is_null() || n == 0 || n > 8 * 1024 * 1024 {
        return 0;
    }
    let Ok(text) = str::from_utf8(slice::from_raw_parts(input, n)) else {
        return 0;
    };
    let Some(result) = rewrite(text) else {
        return 0;
    };
    if result.len() > capacity {
        return 0;
    }
    std::ptr::copy_nonoverlapping(result.as_ptr(), output, result.len());
    result.len()
}
