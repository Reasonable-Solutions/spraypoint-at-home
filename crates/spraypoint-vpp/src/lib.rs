//! VPP interpretation of the portable forwarding contract. No routing decisions.
mod backend;
pub mod wire;
pub use backend::*;
#[cfg(all(feature = "native", target_os = "linux"))]
mod native;
#[cfg(all(feature = "native", target_os = "linux"))]
pub use native::NativeApi;

pub type Result<T> = std::result::Result<T, String>;
