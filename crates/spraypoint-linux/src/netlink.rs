//! Synchronous boundary around rtnetlink, plus the small RTM_*NEXTHOP UAPI
//! missing from netlink-packet-route. No shell commands or forwarding dataplane.
use crate::Result;
use futures_util::StreamExt;
use rtnetlink::packet_core::{Emitable, NetlinkMessage, NetlinkPayload, ParseableParametrized};
use rtnetlink::packet_route::RouteNetlinkMessage;
use rtnetlink::sys::{protocols::NETLINK_ROUTE, Socket, SocketAddr};
use std::{cell::Cell, collections::BTreeMap, os::fd::AsRawFd, time::Duration};

pub const REPLACE: u16 = 0x505; // REQUEST | ACK | CREATE | REPLACE
pub const CREATE: u16 = 0x605; // REQUEST | ACK | CREATE | EXCL
pub const DELETE: u16 = 5;
pub const DUMP: u16 = 0x301;
pub fn u32n(bytes: &[u8]) -> Result<u32> {
    Ok(u32::from_ne_bytes(
        bytes.try_into().map_err(|_| "expected u32")?,
    ))
}
pub fn attr(bytes: &mut Vec<u8>, kind: u16, value: &[u8]) {
    bytes.extend_from_slice(&((value.len() + 4) as u16).to_ne_bytes());
    bytes.extend_from_slice(&kind.to_ne_bytes());
    bytes.extend_from_slice(value);
    bytes.resize(bytes.len().next_multiple_of(4), 0);
}
pub fn number(bytes: &mut Vec<u8>, kind: u16, value: u32) {
    attr(bytes, kind, &value.to_ne_bytes());
}
pub fn attrs(mut bytes: &[u8]) -> Result<BTreeMap<u16, Vec<u8>>> {
    let mut out = BTreeMap::new();
    while !bytes.is_empty() {
        if bytes.len() < 4 {
            return Err("truncated netlink attribute".into());
        }
        let len = u16::from_ne_bytes([bytes[0], bytes[1]]) as usize;
        let kind = u16::from_ne_bytes([bytes[2], bytes[3]]) & 0x3fff;
        if len < 4 || len > bytes.len() || len.next_multiple_of(4) > bytes.len() {
            return Err("invalid netlink attribute length".into());
        }
        if out.insert(kind, bytes[4..len].to_vec()).is_some() {
            return Err("duplicate netlink attribute".into());
        }
        bytes = &bytes[len.next_multiple_of(4)..];
    }
    Ok(out)
}
pub fn field(a: &BTreeMap<u16, Vec<u8>>, key: u16) -> Result<u32> {
    u32n(
        a.get(&key)
            .ok_or_else(|| format!("missing netlink attribute {key}"))?,
    )
}

pub struct Kernel {
    runtime: tokio::runtime::Runtime,
    handle: rtnetlink::Handle,
    nh: Socket,
    sequence: Cell<u32>,
    pub writes: Cell<u64>,
}
impl Kernel {
    pub fn new() -> Result<Self> {
        let runtime = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|e| e.to_string())?;
        let guard = runtime.enter();
        let (connection, handle, _) = rtnetlink::new_connection().map_err(|e| e.to_string())?;
        runtime.spawn(connection);
        drop(guard);
        let mut nh = Socket::new(NETLINK_ROUTE).map_err(|e| e.to_string())?;
        nh.bind_auto().map_err(|e| e.to_string())?;
        nh.connect(&SocketAddr::new(0, 0))
            .map_err(|e| e.to_string())?;
        nh.set_ext_ack(true).map_err(|e| e.to_string())?;
        Ok(Self {
            runtime,
            handle,
            nh,
            sequence: Cell::new(0),
            writes: Cell::new(0),
        })
    }
    pub fn request(&self, kind: u16, flags: u16, data: Vec<u8>) -> Result<Vec<Vec<u8>>> {
        let result = if (104..=106).contains(&kind) {
            self.nexthop(kind, flags, data)
        } else {
            let message =
                RouteNetlinkMessage::parse_with_param(&data, kind).map_err(|e| e.to_string())?;
            let mut req = NetlinkMessage::from(message);
            req.header.flags = flags;
            let mut handle = self.handle.clone();
            self.runtime.block_on(async {
                tokio::time::timeout(Duration::from_secs(10), async {
                    let mut response = handle.request(req).map_err(|e| e.to_string())?;
                    let mut out = vec![];
                    while let Some(message) = response.next().await {
                        if message.header.flags & 0x10 != 0 {
                            return Err("interrupted netlink dump; retry".into());
                        }
                        match message.payload {
                            NetlinkPayload::InnerMessage(m) => {
                                let mut b = vec![0; m.buffer_len()];
                                m.emit(&mut b);
                                out.push(b);
                            }
                            NetlinkPayload::Error(e) if e.code.is_some() => {
                                return Err(format!("netlink {kind}: {e}"))
                            }
                            NetlinkPayload::Done(d) if d.code != 0 => {
                                return Err(format!("netlink dump error {}", d.code))
                            }
                            _ => {}
                        }
                    }
                    Ok(out)
                })
                .await
                .map_err(|_| "netlink request timed out".to_string())?
            })
        };
        if result.is_ok() && flags != DUMP {
            self.writes.set(self.writes.get() + 1);
        }
        result
    }
    fn nexthop(&self, kind: u16, flags: u16, data: Vec<u8>) -> Result<Vec<Vec<u8>>> {
        let seq = self.sequence.get().wrapping_add(1);
        self.sequence.set(seq);
        let mut req = Vec::with_capacity(16 + data.len());
        req.extend_from_slice(&((16 + data.len()) as u32).to_ne_bytes());
        req.extend_from_slice(&kind.to_ne_bytes());
        req.extend_from_slice(&flags.to_ne_bytes());
        req.extend_from_slice(&seq.to_ne_bytes());
        req.extend_from_slice(&0u32.to_ne_bytes());
        req.extend_from_slice(&data);
        self.nh.send(&req, 0).map_err(|e| e.to_string())?;
        let deadline = std::time::Instant::now() + Duration::from_secs(10);
        let mut out = vec![];
        loop {
            let remaining = deadline
                .saturating_duration_since(std::time::Instant::now())
                .as_millis()
                .min(10000) as i32;
            if remaining == 0 {
                return Err("nexthop request timed out".into());
            }
            let mut fd = libc::pollfd {
                fd: self.nh.as_raw_fd(),
                events: libc::POLLIN,
                revents: 0,
            };
            // SAFETY: fd is a valid stack pollfd and the socket outlives this call.
            let ready = unsafe { libc::poll(&mut fd, 1, remaining) };
            if ready < 0 {
                let e = std::io::Error::last_os_error();
                if e.kind() == std::io::ErrorKind::Interrupted {
                    continue;
                }
                return Err(e.to_string());
            }
            if ready == 0 {
                return Err("nexthop request timed out".into());
            }
            let (bytes, sender) = self.nh.recv_from_full().map_err(|e| e.to_string())?;
            if sender.port_number() != 0 {
                return Err("unexpected netlink sender".into());
            }
            let mut rest = bytes.as_slice();
            while !rest.is_empty() {
                if rest.len() < 16 {
                    return Err("truncated nexthop message".into());
                }
                let len = u32n(&rest[..4])? as usize;
                if len < 16 || len > rest.len() || len.next_multiple_of(4) > rest.len() {
                    return Err("invalid nexthop message length".into());
                }
                let msg_kind = u16::from_ne_bytes([rest[4], rest[5]]);
                let msg_flags = u16::from_ne_bytes([rest[6], rest[7]]);
                if u32n(&rest[8..12])? != seq {
                    return Err("unexpected nexthop sequence".into());
                }
                if msg_flags & 0x10 != 0 {
                    return Err("interrupted nexthop dump; retry".into());
                }
                let payload = &rest[16..len];
                match msg_kind {
                    2 | 3 => {
                        let code = if payload.len() >= 4 {
                            u32n(&payload[..4])? as i32
                        } else {
                            return Err("truncated netlink acknowledgement".into());
                        };
                        if code != 0 {
                            return Err(format!(
                                "nexthop {kind}: {}",
                                std::io::Error::from_raw_os_error(-code)
                            ));
                        }
                        return Ok(out);
                    }
                    104 => {
                        if payload.len() < 8 {
                            return Err("truncated nhmsg".into());
                        }
                        out.push(payload.to_vec());
                    }
                    _ => return Err(format!("unexpected nexthop response {msg_kind}")),
                }
                rest = &rest[len.next_multiple_of(4)..];
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn attributes_round_trip_and_reject_malformed() {
        let mut b = vec![];
        number(&mut b, 1, 42);
        attr(&mut b, 3, b"ab\0");
        let a = attrs(&b).unwrap();
        assert_eq!(field(&a, 1).unwrap(), 42);
        assert_eq!(a[&3], b"ab\0");
        for n in 1..8 {
            assert!(attrs(&b[..n]).is_err());
        }
        number(&mut b, 1, 7);
        assert!(attrs(&b).is_err());
    }
}
