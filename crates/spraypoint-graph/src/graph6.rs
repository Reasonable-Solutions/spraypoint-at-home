use crate::*;

/// Graph6 is an ordered unweighted simple-graph encoding, not canonical labeling.
/// Import deliberately assigns new dense identities and default metadata.
pub fn from_graph6(line: &str) -> Result<Network, String> {
    let line = line
        .trim()
        .strip_prefix(">>graph6<<")
        .unwrap_or(line.trim());
    if line.is_empty() || !line.bytes().all(|b| (63..=126).contains(&b)) {
        return Err("invalid graph6 characters".into());
    }
    let bytes: Vec<_> = line.bytes().map(|b| b - 63).collect();
    let (n, header) = if bytes[0] < 63 {
        (bytes[0] as usize, 1)
    } else if bytes.len() >= 4 && bytes[1] < 63 {
        (
            ((bytes[1] as usize) << 12) | ((bytes[2] as usize) << 6) | bytes[3] as usize,
            4,
        )
    } else {
        return Err("graph6 supports at most 258047 vertices here".into());
    };
    let bits = n.saturating_mul(n.saturating_sub(1)) / 2;
    if bytes.len() != header + bits.div_ceil(6) {
        return Err("incorrect graph6 length".into());
    }
    if !bits.is_multiple_of(6) && bytes.last().unwrap() & ((1 << (6 - bits % 6)) - 1) != 0 {
        return Err("nonzero graph6 padding".into());
    }
    let mut pairs = vec![];
    let mut index = 0;
    for b in 1..n {
        for a in 0..b {
            if bytes[header + index / 6] & (1 << (5 - index % 6)) != 0 {
                pairs.push((a as Id, b as Id));
            }
            index += 1;
        }
    }
    Network::from_edges(n as Id, &pairs)
}
pub fn to_graph6(graph: &Network) -> Result<String, String> {
    let mut graph = graph.clone();
    graph.normalize()?;
    let graph = graph.active();
    let n = graph.ids.len();
    if n > 258047 {
        return Err("graph6 size limit".into());
    }
    let mut bytes = if n <= 62 {
        vec![n as u8]
    } else {
        vec![
            63,
            ((n >> 12) & 63) as u8,
            ((n >> 6) & 63) as u8,
            (n & 63) as u8,
        ]
    };
    let mut value = 0;
    let mut count = 0;
    for b in 1..n {
        for a in 0..b {
            value = (value << 1) | u8::from(graph.adjacency[a].iter().any(|&(v, _)| v == b));
            count += 1;
            if count == 6 {
                bytes.push(value);
                value = 0;
                count = 0;
            }
        }
    }
    if count != 0 {
        bytes.push(value << (6 - count));
    }
    Ok(bytes.into_iter().map(|v| (v + 63) as char).collect())
}

/// Run the pinned nauty canonical labeler for a whole batch, amortizing startup.
/// The tool/version belongs in the experiment manifest. No shell interpretation.
pub fn canonical_shapes(graphs: &[Network]) -> Result<Vec<String>, String> {
    canonical_shapes_with(graphs, Labeler::NautyDense)
}

#[derive(Clone, Copy, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum Labeler {
    NautyDense,
    NautySparse,
    Traces,
}

/// Different engines may choose DIFFERENT canonical representatives. Record
/// the engine and nauty version with a shape ID; never mix these namespaces.
pub fn canonical_shapes_with(graphs: &[Network], labeler: Labeler) -> Result<Vec<String>, String> {
    use std::{
        io::Write,
        process::{Command, Stdio},
    };
    // Input/output are files: avoid pipe deadlock on a large corpus.
    static SEQUENCE: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    let token = format!(
        "spraypoint-labelg-{}-{}",
        std::process::id(),
        SEQUENCE.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
    );
    let dir = std::env::temp_dir().join(token);
    std::fs::create_dir(&dir).map_err(|e| format!("temporary directory: {e}"))?;
    let result = (|| {
        let input = dir.join("input.g6");
        let output = dir.join("output.g6");
        let mut file = std::fs::File::create(&input).map_err(|e| e.to_string())?;
        for graph in graphs {
            writeln!(file, "{}", to_graph6(graph)?).map_err(|e| e.to_string())?;
        }
        let mut command = Command::new("labelg");
        command.args(["-q", "-g"]);
        match labeler {
            Labeler::NautyDense => {}
            Labeler::NautySparse => {
                command.arg("-S");
            }
            Labeler::Traces => {
                command.arg("-t");
            }
        }
        let status = command
            .arg(&input)
            .arg(&output)
            .stdin(Stdio::null())
            .status()
            .map_err(|e| format!("labelg (use nix develop): {e}"))?;
        if !status.success() {
            return Err("labelg failed".into());
        }
        let text = std::fs::read_to_string(output).map_err(|e| e.to_string())?;
        let rows: Vec<_> = text.lines().map(str::to_owned).collect();
        if rows.len() != graphs.len() {
            return Err("labelg row count mismatch".into());
        }
        Ok(rows)
    })();
    for file in ["input.g6", "output.g6"] {
        let _ = std::fs::remove_file(dir.join(file));
    }
    let _ = std::fs::remove_dir(dir);
    result
}

/// Accept graph6 or non-incremental sparse6, rejecting loops/multiple links
/// rather than silently projecting sparse6's richer data model into ours.
pub fn from_compact(line: &str) -> Result<Network, String> {
    let line = line
        .trim()
        .strip_prefix(">>sparse6<<")
        .unwrap_or(line.trim());
    if !line.starts_with(':') {
        return from_graph6(line);
    }
    let bytes: Vec<_> = line[1..].bytes().collect();
    if bytes.is_empty() || !bytes.iter().all(|b| (63..=126).contains(b)) {
        return Err("invalid sparse6 characters".into());
    }
    let bytes: Vec<_> = bytes.iter().map(|b| b - 63).collect();
    let (n, header) = if bytes[0] < 63 {
        (bytes[0] as usize, 1)
    } else if bytes.len() >= 4 && bytes[1] < 63 {
        (
            ((bytes[1] as usize) << 12) | ((bytes[2] as usize) << 6) | bytes[3] as usize,
            4,
        )
    } else {
        return Err("sparse6 size limit".into());
    };
    let k = (usize::BITS - n.saturating_sub(1).leading_zeros()).max(1) as usize;
    let bits: Vec<_> = bytes[header..]
        .iter()
        .flat_map(|b| (0..6).rev().map(move |i| (b >> i) & 1))
        .collect();
    let mut v = 0;
    let mut pairs = vec![];
    for chunk in bits.chunks_exact(k + 1) {
        v += chunk[0] as usize;
        let x = chunk[1..]
            .iter()
            .fold(0usize, |x, b| (x << 1) | *b as usize);
        if v >= n || x >= n {
            break;
        }
        if x > v {
            v = x;
        } else {
            pairs.push((x as Id, v as Id));
        }
    }
    Network::from_edges(n as Id, &pairs)
}
pub fn to_sparse6(graph: &Network) -> Result<String, String> {
    let mut graph = graph.clone();
    graph.normalize()?;
    let g = graph.active();
    let n = g.ids.len();
    if n > 258047 {
        return Err("sparse6 size limit".into());
    }
    let k = (usize::BITS - n.saturating_sub(1).leading_zeros()).max(1) as usize;
    let mut pairs: Vec<_> = g
        .edges
        .iter()
        .map(|(a, b, _)| ((*a).max(*b), (*a).min(*b)))
        .collect();
    pairs.sort();
    let mut bits = vec![];
    let mut v = 0;
    let push = |bits: &mut Vec<u8>, b: u8, x: usize| {
        bits.push(b);
        bits.extend((0..k).rev().map(|i| ((x >> i) & 1) as u8));
    };
    for (target, x) in pairs {
        if target == v {
            push(&mut bits, 0, x);
        } else if target == v + 1 {
            v = target;
            push(&mut bits, 1, x);
        } else {
            v = target;
            push(&mut bits, 1, v);
            push(&mut bits, 0, x);
        }
    }
    let padding = (6 - bits.len() % 6) % 6;
    if k < 6 && n == (1 << k) && padding > k && v + 1 < n && padding > 0 {
        bits.push(0);
    }
    while !bits.len().is_multiple_of(6) {
        bits.push(1);
    }
    let mut bytes = if n <= 62 {
        vec![n as u8]
    } else {
        vec![
            63,
            ((n >> 12) & 63) as u8,
            ((n >> 6) & 63) as u8,
            (n & 63) as u8,
        ]
    };
    bytes.extend(
        bits.as_chunks::<6>()
            .0
            .iter()
            .map(|c| c.iter().fold(0, |v, b| (v << 1) | b)),
    );
    Ok(format!(
        ":{}",
        bytes
            .into_iter()
            .map(|b| (b + 63) as char)
            .collect::<String>()
    ))
}

/// Enumerate connected non-isomorphic simple graphs using pinned geng. Optional
/// edge/degree bounds are passed as arguments, never through a shell.
pub fn census(
    n: u32,
    min_degree: Option<u32>,
    max_degree: Option<u32>,
    edges: Option<(usize, usize)>,
) -> Result<Vec<Network>, String> {
    if !(1..=10).contains(&n) {
        return Err(
            "census safety limit: 1..=10; stream larger external corpora explicitly".into(),
        );
    }
    let mut command = std::process::Command::new("geng");
    command.args(["-cq", "-l"]);
    if let Some(d) = min_degree {
        command.arg(format!("-d{d}"));
    }
    if let Some(d) = max_degree {
        command.arg(format!("-D{d}"));
    }
    command.arg(n.to_string());
    if let Some((a, b)) = edges {
        command.arg(format!("{a}:{b}"));
    }
    let output = command
        .output()
        .map_err(|e| format!("geng (use nix develop): {e}"))?;
    if !output.status.success() {
        return Err(String::from_utf8_lossy(&output.stderr).into());
    }
    let text = String::from_utf8(output.stdout).map_err(|e| e.to_string())?;
    text.lines().map(from_compact).collect()
}
