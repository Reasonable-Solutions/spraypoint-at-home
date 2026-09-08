//! Small OpenCL 1.2 host binding. GPU devices only: never silently benchmark a CPU ICD.
use std::{
    ffi::{c_char, c_void, CString},
    ptr,
};
type Handle = *mut c_void;
#[link(name = "OpenCL")]
unsafe extern "C" {
    fn clGetPlatformIDs(n: u32, platforms: *mut Handle, count: *mut u32) -> i32;
    fn clGetDeviceIDs(
        platform: Handle,
        kind: u64,
        n: u32,
        devices: *mut Handle,
        count: *mut u32,
    ) -> i32;
    fn clGetDeviceInfo(
        device: Handle,
        param: u32,
        size: usize,
        data: *mut c_void,
        actual: *mut usize,
    ) -> i32;
    fn clCreateContext(
        properties: *const isize,
        n: u32,
        devices: *const Handle,
        callback: Option<unsafe extern "C" fn(*const c_char, *const c_void, usize, *mut c_void)>,
        user: *mut c_void,
        err: *mut i32,
    ) -> Handle;
    fn clCreateCommandQueue(
        context: Handle,
        device: Handle,
        properties: u64,
        err: *mut i32,
    ) -> Handle;
    fn clCreateProgramWithSource(
        context: Handle,
        n: u32,
        strings: *const *const c_char,
        lengths: *const usize,
        err: *mut i32,
    ) -> Handle;
    fn clBuildProgram(
        program: Handle,
        n: u32,
        devices: *const Handle,
        options: *const c_char,
        callback: Option<unsafe extern "C" fn(Handle, *mut c_void)>,
        user: *mut c_void,
    ) -> i32;
    fn clGetProgramBuildInfo(
        program: Handle,
        device: Handle,
        param: u32,
        size: usize,
        data: *mut c_void,
        actual: *mut usize,
    ) -> i32;
    fn clCreateKernel(program: Handle, name: *const c_char, err: *mut i32) -> Handle;
    fn clCreateBuffer(
        context: Handle,
        flags: u64,
        size: usize,
        host: *mut c_void,
        err: *mut i32,
    ) -> Handle;
    fn clSetKernelArg(kernel: Handle, index: u32, size: usize, value: *const c_void) -> i32;
    fn clEnqueueNDRangeKernel(
        queue: Handle,
        kernel: Handle,
        dim: u32,
        offset: *const usize,
        global: *const usize,
        local: *const usize,
        n: u32,
        wait: *const Handle,
        event: *mut Handle,
    ) -> i32;
    fn clEnqueueReadBuffer(
        queue: Handle,
        buffer: Handle,
        blocking: u32,
        offset: usize,
        size: usize,
        data: *mut c_void,
        n: u32,
        wait: *const Handle,
        event: *mut Handle,
    ) -> i32;
    fn clReleaseMemObject(x: Handle) -> i32;
    fn clReleaseKernel(x: Handle) -> i32;
    fn clReleaseProgram(x: Handle) -> i32;
    fn clReleaseCommandQueue(x: Handle) -> i32;
    fn clReleaseContext(x: Handle) -> i32;
}
fn check(code: i32, op: &str) -> Result<(), String> {
    if code == 0 {
        Ok(())
    } else {
        Err(format!("OpenCL {op}: {code}"))
    }
}
struct Resource(Handle, unsafe extern "C" fn(Handle) -> i32);
impl Drop for Resource {
    fn drop(&mut self) {
        unsafe {
            (self.1)(self.0);
        }
    }
}
fn resource(
    handle: Handle,
    code: i32,
    release: unsafe extern "C" fn(Handle) -> i32,
) -> Result<Resource, String> {
    check(code, "create")?;
    if handle.is_null() {
        return Err("OpenCL returned null resource".into());
    }
    Ok(Resource(handle, release))
}
pub struct Gpu {
    queue: Resource,
    program: Resource,
    context: Resource,
    pub name: String,
    pub driver: String,
}
impl Gpu {
    pub fn new() -> Result<Self, String> {
        unsafe {
            let mut n = 0;
            check(
                clGetPlatformIDs(0, ptr::null_mut(), &mut n),
                "platform count",
            )?;
            let mut platforms = vec![ptr::null_mut(); n as usize];
            check(
                clGetPlatformIDs(n, platforms.as_mut_ptr(), ptr::null_mut()),
                "platforms",
            )?;
            let mut devices = vec![];
            for p in platforms {
                let mut count = 0;
                let code = clGetDeviceIDs(p, 4, 0, ptr::null_mut(), &mut count);
                if code == -1 {
                    continue;
                } // CL_DEVICE_NOT_FOUND
                check(code, "GPU count")?;
                let mut ds = vec![ptr::null_mut(); count as usize];
                check(
                    clGetDeviceIDs(p, 4, count, ds.as_mut_ptr(), ptr::null_mut()),
                    "GPUs",
                )?;
                devices.extend(ds);
            }
            if devices.len() != 1 {
                return Err(format!(
                    "expected exactly one GPU in selected ICD, found {}",
                    devices.len()
                ));
            }
            let d = devices[0];
            let info = |param| -> Result<String, String> {
                let mut size = 0;
                check(
                    clGetDeviceInfo(d, param, 0, ptr::null_mut(), &mut size),
                    "info size",
                )?;
                let mut bytes = vec![0; size];
                check(
                    clGetDeviceInfo(d, param, size, bytes.as_mut_ptr().cast(), ptr::null_mut()),
                    "info",
                )?;
                Ok(String::from_utf8_lossy(&bytes)
                    .trim_end_matches('\0')
                    .into())
            };
            let name = info(0x102B)?;
            let driver = info(0x102D)?;
            let mut little = 0u32;
            check(
                clGetDeviceInfo(
                    d,
                    0x1026,
                    4,
                    (&mut little as *mut u32).cast(),
                    ptr::null_mut(),
                ),
                "endianness",
            )?;
            if little != 1 || !cfg!(target_endian = "little") {
                return Err("prototype requires little-endian host/GPU".into());
            }
            let mut err = 0;
            let context = resource(
                clCreateContext(ptr::null(), 1, &d, None, ptr::null_mut(), &mut err),
                err,
                clReleaseContext,
            )?;
            let queue = resource(
                clCreateCommandQueue(context.0, d, 0, &mut err),
                err,
                clReleaseCommandQueue,
            )?;
            let source = CString::new(include_str!("kernel.cl")).unwrap();
            let program = resource(
                clCreateProgramWithSource(context.0, 1, &source.as_ptr(), ptr::null(), &mut err),
                err,
                clReleaseProgram,
            )?;
            let options = CString::new("-cl-std=CL1.2").unwrap();
            let code = clBuildProgram(program.0, 1, &d, options.as_ptr(), None, ptr::null_mut());
            if code != 0 {
                let mut size = 0;
                clGetProgramBuildInfo(program.0, d, 0x1183, 0, ptr::null_mut(), &mut size);
                let mut bytes = vec![0; size];
                clGetProgramBuildInfo(
                    program.0,
                    d,
                    0x1183,
                    size,
                    bytes.as_mut_ptr().cast(),
                    ptr::null_mut(),
                );
                return Err(format!(
                    "OpenCL build {code}: {}",
                    String::from_utf8_lossy(&bytes)
                ));
            }
            Ok(Self {
                queue,
                program,
                context,
                name,
                driver,
            })
        }
    }
    /// Includes buffer creation/upload, execution and blocking readback. No hidden resident-input advantage.
    pub fn run(
        &self,
        name: &str,
        inputs: &[&[u64]],
        count: usize,
        output_words: usize,
    ) -> Result<Vec<u64>, String> {
        self.run_bounded(name, inputs, count, output_words, count)
    }
    /// Keep input/output buffers resident across bounded dispatches within a batch.
    /// Kernels used here must use global IDs and an explicit full-batch stride.
    pub fn run_bounded(
        &self,
        name: &str,
        inputs: &[&[u64]],
        count: usize,
        output_words: usize,
        max_dispatch: usize,
    ) -> Result<Vec<u64>, String> {
        if count == 0 || output_words == 0 || max_dispatch == 0 {
            return Err("empty GPU dispatch".into());
        }
        unsafe {
            let mut err = 0;
            let name = CString::new(name).map_err(|e| e.to_string())?;
            let kernel = resource(
                clCreateKernel(self.program.0, name.as_ptr(), &mut err),
                err,
                clReleaseKernel,
            )?;
            let mut buffers = vec![];
            let zero = [0u64];
            for (i, input) in inputs.iter().enumerate() {
                let input = if input.is_empty() { &zero[..] } else { input };
                let buffer = resource(
                    clCreateBuffer(
                        self.context.0,
                        4 | 32,
                        std::mem::size_of_val(input),
                        input.as_ptr().cast_mut().cast(),
                        &mut err,
                    ),
                    err,
                    clReleaseMemObject,
                )?;
                check(
                    clSetKernelArg(
                        kernel.0,
                        i as u32,
                        std::mem::size_of::<Handle>(),
                        (&buffer.0 as *const Handle).cast(),
                    ),
                    "input argument",
                )?;
                buffers.push(buffer);
            }
            let size = output_words
                .checked_mul(8)
                .ok_or("GPU buffer size overflow")?;
            let output = resource(
                clCreateBuffer(self.context.0, 1, size, ptr::null_mut(), &mut err),
                err,
                clReleaseMemObject,
            )?;
            check(
                clSetKernelArg(
                    kernel.0,
                    inputs.len() as u32,
                    std::mem::size_of::<Handle>(),
                    (&output.0 as *const Handle).cast(),
                ),
                "output argument",
            )?;
            for offset in (0..count).step_by(max_dispatch) {
                let size = (count - offset).min(max_dispatch);
                check(
                    clEnqueueNDRangeKernel(
                        self.queue.0,
                        kernel.0,
                        1,
                        &offset,
                        &size,
                        ptr::null(),
                        0,
                        ptr::null(),
                        ptr::null_mut(),
                    ),
                    "dispatch",
                )?;
            }
            let mut data = vec![0u64; output_words];
            check(
                clEnqueueReadBuffer(
                    self.queue.0,
                    output.0,
                    1,
                    0,
                    size,
                    data.as_mut_ptr().cast(),
                    0,
                    ptr::null(),
                    ptr::null_mut(),
                ),
                "readback",
            )?;
            Ok(data)
        }
    }
}
