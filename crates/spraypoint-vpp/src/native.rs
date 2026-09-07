//! The only unsafe Rust in the adapter. One exclusively borrowed VAPI connection.
use crate::{wire::*, Result};
use std::{
    cell::RefCell,
    ffi::{c_int, c_void, CString},
    ptr::NonNull,
};

extern "C" {
    fn sp_open(path: *const std::ffi::c_char, error: *mut c_int) -> *mut c_void;
    fn sp_close(client: *mut c_void);
    fn sp_call(client: *mut c_void, operation: u32, input: *const Row, add: u32) -> c_int;
    fn sp_count(client: *mut c_void) -> u32;
    fn sp_get(client: *mut c_void, index: u32, output: *mut Row) -> c_int;
}
struct Connection(NonNull<c_void>);
impl Drop for Connection {
    fn drop(&mut self) {
        // SAFETY: the non-null allocation is owned exclusively by this object.
        unsafe { sp_close(self.0.as_ptr()) };
    }
}
pub struct NativeApi {
    socket: CString,
    connection: RefCell<Option<Connection>>,
}
impl NativeApi {
    pub fn new(socket: &str) -> Result<Self> {
        Ok(Self {
            socket: CString::new(socket).map_err(|e| e.to_string())?,
            connection: RefCell::new(None),
        })
    }
}
impl Api for NativeApi {
    fn call(&self, operation: Operation, input: &Row, add: bool) -> Result<Vec<Row>> {
        // The public transport API must not let malformed lengths cross the ABI.
        input.hops()?;
        if matches!(operation, Operation::Route | Operation::Address) && input.length > 32 {
            return Err("invalid native IPv4 prefix length".into());
        }
        if input.hops()?.iter().any(|p| p.weight > 255) {
            return Err("native VPP path weight exceeds u8".into());
        }
        let mut connection = self.connection.borrow_mut();
        if connection.is_none() {
            let mut error = 0;
            // SAFETY: NUL-terminated path, writable error, ownership transferred on success.
            let ptr = unsafe { sp_open(self.socket.as_ptr(), &mut error) };
            *connection = Some(Connection(
                NonNull::new(ptr).ok_or_else(|| format!("VAPI connect failed: {error}"))?,
            ));
        }
        let ptr = connection.as_ref().unwrap().0.as_ptr();
        // SAFETY: connection is exclusively borrowed; Row is repr(C), fully initialized.
        let code = unsafe { sp_call(ptr, operation as u32, input, u32::from(add)) };
        if code != 0 {
            *connection = None;
            return Err(format!("VAPI {operation:?} failed: {code}"));
        }
        // SAFETY: successful call owns its bounded response buffer until the next call.
        let count = unsafe { sp_count(ptr) };
        if count > 1_000_000 {
            *connection = None;
            return Err("oversized VAPI dump".into());
        }
        let mut rows = Vec::with_capacity(count as usize);
        for i in 0..count {
            let mut row = Row::default();
            // SAFETY: copies into owned, correctly sized storage, no callback pointers escape.
            let code = unsafe { sp_get(ptr, i, &mut row) };
            if code != 0 {
                return Err(format!("VAPI result copy failed: {code}"));
            }
            rows.push(row);
        }
        Ok(rows)
    }
}
