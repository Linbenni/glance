//! Native scorer for Glance. UTF-8 in, exact restricted Damerau distances out.
use std::{slice, str};

const MAX: usize = 128;
const NO: u8 = 255;

// Keep all scratch buffers local to the call. Adjacent transpositions cost 1.
fn distance(a: &[char], b: &[char], limit: usize) -> u8 {
    let (mut before, mut prev, mut curr) = ([0u16; MAX + 1], [0u16; MAX + 1], [0u16; MAX + 1]);
    for (i, v) in prev.iter_mut().enumerate().take(b.len() + 1) {
        *v = i as u16;
    }
    for i in 1..=a.len() {
        curr[0] = i as u16;
        let left = i.saturating_sub(limit).max(1);
        let right = (i + limit).min(b.len());
        if left > 1 {
            curr[left - 1] = NO as u16;
        }
        if right < b.len() {
            curr[right + 1] = NO as u16;
        }
        let mut best = curr[0];
        for j in left..=right {
            let mut d = (prev[j] + 1)
                .min(curr[j - 1] + 1)
                .min(prev[j - 1] + (a[i - 1] != b[j - 1]) as u16);
            if i > 1 && j > 1 && a[i - 1] == b[j - 2] && a[i - 2] == b[j - 1] {
                d = d.min(before[j - 2] + 1);
            }
            curr[j] = d;
            best = best.min(d);
        }
        if best > limit as u16 {
            return NO;
        }
        std::mem::swap(&mut before, &mut prev);
        std::mem::swap(&mut prev, &mut curr);
    }
    prev[b.len()] as u8
}

/// # Safety
/// Python owns the separate, live byte arrays for this call. The first two
/// lengths are bytes. The writable output has one byte per candidate.
/// No references to the caller's memory are retained.
#[no_mangle]
pub unsafe extern "C" fn glance_score_v1(
    query: *const u8,
    qlen: usize,
    words: *const u8,
    nbytes: usize,
    out: *mut u8,
    n: usize,
    limit: usize,
    cap: usize,
) -> bool {
    if query.is_null() || words.is_null() || out.is_null() || limit > 4 || n == 0 {
        return false;
    }
    let Ok(q) = str::from_utf8(slice::from_raw_parts(query, qlen)) else {
        return false;
    };
    let Ok(all) = str::from_utf8(slice::from_raw_parts(words, nbytes)) else {
        return false;
    };
    let q: Vec<char> = q.chars().collect();
    if q.is_empty() || q.len() + limit > MAX {
        return false;
    }
    let scores = slice::from_raw_parts_mut(out, n);
    scores.fill(NO);
    let mut candidate = Vec::with_capacity(MAX);
    let mut used = 0;
    for (i, word) in all.split('\0').enumerate() {
        if i >= n {
            return false;
        }
        candidate.clear();
        candidate.extend(word.chars().take(MAX + 1));
        if candidate.len().abs_diff(q.len()) > limit {
            continue;
        }
        if used == cap {
            break;
        }
        used += 1;
        scores[i] = distance(&candidate, &q, limit);
    }
    true
}
