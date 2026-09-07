//! Small host-endian ABI, independent of generated VPP message layout.
use crate::Result;

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, PartialOrd, Ord)]
#[repr(C)]
pub struct Path {
    pub index: u32,
    pub table: u32,
    pub address: u32,
    pub kind: u32,
    pub flags: u32,
    pub weight: u32,
}
impl Path {
    pub fn normal(index: u32, address: u32) -> Self {
        Self {
            index,
            address,
            weight: 1,
            ..Self::default()
        }
    }
}
#[derive(Clone, Debug, PartialEq, Eq)]
#[repr(C)]
pub struct Row {
    pub id: u32,
    pub address: u32,
    pub length: u32,
    pub n_paths: u32,
    pub name: [u8; 64],
    pub mac: [u8; 6],
    pub source: u8,
    pub padding: u8,
    pub paths: [Path; 255],
}
impl Default for Row {
    fn default() -> Self {
        Self {
            id: 0,
            address: 0,
            length: 0,
            n_paths: 0,
            name: [0; 64],
            mac: [0; 6],
            source: 0,
            padding: 0,
            paths: [Path::default(); 255],
        }
    }
}
impl Row {
    pub fn id(id: u32) -> Self {
        Self {
            id,
            ..Self::default()
        }
    }
    pub fn named(id: u32, name: &str) -> Result<Self> {
        if name.len() >= 64 || name.as_bytes().contains(&0) {
            return Err("invalid VPP name".into());
        }
        let mut row = Self::id(id);
        row.name[..name.len()].copy_from_slice(name.as_bytes());
        Ok(row)
    }
    pub fn name(&self) -> Result<&str> {
        let end = self.name.iter().position(|&b| b == 0).unwrap_or(64);
        std::str::from_utf8(&self.name[..end]).map_err(|e| e.to_string())
    }
    pub fn hops(&self) -> Result<&[Path]> {
        self.paths
            .get(..self.n_paths as usize)
            .ok_or_else(|| "oversized VPP group".into())
    }
    pub fn route(table: u32, address: u32, length: u8, paths: &[Path]) -> Result<Self> {
        if paths.is_empty() || paths.len() > 255 || length > 32 {
            return Err("invalid VPP route".into());
        }
        let mut r = Self {
            id: table,
            address,
            length: length as u32,
            n_paths: paths.len() as u32,
            ..Self::default()
        };
        r.paths[..paths.len()].copy_from_slice(paths);
        Ok(r)
    }
}
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u32)]
pub enum Operation {
    Tables,
    Interfaces,
    Routes,
    Table,
    Bind,
    GetTable,
    Address,
    Addresses,
    Route,
    Flags,
    Hash,
    RouterId,
    Sources,
    /// Reply: id = table, address = hash mask, length = global hash router ID.
    GetHash,
}
pub trait Api {
    fn call(&self, operation: Operation, input: &Row, add: bool) -> Result<Vec<Row>>;
}
