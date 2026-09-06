"""VM-only UDP endpoints; no packet forwarding or routing logic."""

import json
import socket
import struct
import sys

PORT = 45000
MAGIC = b"SPVM"
PAYLOAD = struct.Struct("!4sIQII")  # magic, epoch, flow ID, attempt, reserved


def serve(address):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_RECVTTL, 1)
    sock.bind((address, PORT))
    while True:
        data, ancillary, _, peer = sock.recvmsg(2048, socket.CMSG_SPACE(4))
        if data.startswith(MAGIC):
            ttl = next(
                struct.unpack("i", value)[0]
                for level, kind, value in ancillary
                if level == socket.IPPROTO_IP and kind == socket.IP_TTL
            )
            sock.sendto(data + struct.pack("!I", ttl), peer)


def send(job_path, result_path):
    job = json.load(open(job_path))
    results = []
    for dst in job["destinations"]:
        for index in range(job["flows_per_pair"] if dst["reachable"] else 1):
            flow = dst["pair_id"] * job["flows_per_pair"] + index
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, 64)
            sock.settimeout(2)
            sock.bind((job["address"], 10000 + index % 30000))
            sock.connect((dst["address"], PORT))
            delivered = False
            received_ttl = None
            attempt = 0
            for attempt in range(3 if dst["reachable"] else 1):
                data = PAYLOAD.pack(MAGIC, job["epoch"], flow, attempt, 0)
                try:
                    sock.send(data)
                    reply = sock.recv(2048)
                    delivered = len(reply) == len(data) + 4 and reply[:-4] == data
                    if delivered:
                        received_ttl = struct.unpack("!I", reply[-4:])[0]
                except (TimeoutError, ConnectionRefusedError, OSError):
                    delivered = False
                if delivered:
                    break
            sock.close()
            results.append(
                {
                    "src": job["host"],
                    "dst": dst["host"],
                    "flow_id": flow,
                    "attempt": attempt,
                    "delivered": delivered,
                    "received_ttl": received_ttl,
                    "reachable": dst["reachable"],
                }
            )
            if delivered != dst["reachable"]:
                json.dump(results, open(result_path, "w"))
                raise RuntimeError(f"unexpected UDP delivery: {results[-1]}")
    json.dump(results, open(result_path, "w"))


if __name__ == "__main__":
    if sys.argv[1] == "serve":
        serve(sys.argv[2])
    else:
        send(sys.argv[2], sys.argv[3])
