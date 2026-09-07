//! Pure routing, portable forwarding state, and reconciliation for SprayPoint.
mod catalog;
mod index;
mod input;
mod model;
mod reconcile;
mod routing;
mod shared;
mod verify;

pub use catalog::*;
pub use index::{PrefixIndex, PrefixRoutes};
pub use input::*;
pub use model::*;
pub use reconcile::*;
pub use routing::*;
pub use shared::{Shared, SharedSlice};
pub use verify::*;

/// Frozen v1 mixing function; never use Rust's unspecified DefaultHasher.
pub fn mix(mut x: u64) -> u64 {
    x = x.wrapping_add(0x9e3779b97f4a7c15);
    x = (x ^ (x >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
    x = (x ^ (x >> 27)).wrapping_mul(0x94d049bb133111eb);
    x ^ (x >> 31)
}

/// Ordered, domain-separated fixed-width field hashing, version 1.
pub fn hash(seed: u64, fields: &[u64]) -> u64 {
    fields.iter().fold(seed, |x, v| mix(x ^ v.wrapping_add(1)))
}

/// Schema fields use declaration order, maps use ordered keys, and callers sort
/// semantic sets. No intermediate JSON tree (important at a million FIB entries).
pub fn canonical<T: serde::Serialize>(value: &T) -> Result<Vec<u8>, serde_json::Error> {
    let mut bytes = serde_json::to_vec(value)?;
    bytes.push(b'\n');
    Ok(bytes)
}

/// Streams canonical JSON with bounded buffering, including its final newline.
pub fn write_canonical<T: serde::Serialize>(
    value: &T,
    writer: impl std::io::Write,
) -> Result<(), serde_json::Error> {
    use std::io::Write;
    let mut writer = std::io::BufWriter::with_capacity(64 * 1024, writer);
    serde_json::to_writer(&mut writer, value)?;
    writer.write_all(b"\n").map_err(serde_json::Error::io)?;
    writer.flush().map_err(serde_json::Error::io)
}

pub fn digest<T: serde::Serialize>(domain: &str, value: &T) -> Result<String, serde_json::Error> {
    let mut h = blake3::Hasher::new();
    h.update(domain.as_bytes());
    h.update(&[0]);
    struct Sink<'a>(&'a mut blake3::Hasher);
    impl std::io::Write for Sink<'_> {
        fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
            self.0.update(bytes);
            Ok(bytes.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }
    write_canonical(value, Sink(&mut h))?;
    Ok(h.finalize().to_hex().to_string())
}
