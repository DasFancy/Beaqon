"""
Network Layer — FiT-IoT Inter-Node Communication
HTTP/REST transport (easy to deploy on FiT-IoT without extra middleware).
Swap for raw sockets or ZMQ if you need sub-millisecond transport.
"""

import json
import time
import logging
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from typing import Dict, List, Optional, Tuple, Callable
from urllib.parse import urlparse

import requests

from beacon_config.settings import NODES, LISTEN_PORT, BROADCAST_TIMEOUT, MAX_RETRIES

logger = logging.getLogger(__name__)


# ── Message Schema ────────────────────────────────────────────────────────────

def make_commit_msg(epoch_id: int, node_id: int, commitment: bytes,
                    share_map: dict, feldman_coms: list) -> dict:
    return {
        "type":         "COMMIT",
        "epoch_id":     epoch_id,
        "node_id":      node_id,
        "commitment":   commitment.hex(),
        "shares":       {str(k): list(v) for k, v in share_map.items()},
        "feldman_coms": feldman_coms,
        "timestamp":    time.time(),
    }


def make_reveal_msg(epoch_id: int, node_id: int, entropy: bytes,
                    nonce: bytes, sample_meta: dict) -> dict:
    return {
        "type":        "REVEAL",
        "epoch_id":    epoch_id,
        "node_id":     node_id,
        "entropy":     entropy.hex(),
        "nonce":       nonce.hex(),
        "sample_meta": sample_meta,
        "timestamp":   time.time(),
    }


def make_share_msg(epoch_id: int, node_id: int,
                   target_node_id: int, share: Tuple[int, int]) -> dict:
    return {
        "type":           "SHARE",
        "epoch_id":       epoch_id,
        "node_id":        node_id,
        "target_node_id": target_node_id,
        "share":          list(share),
        "timestamp":      time.time(),
    }


# ── HTTP Request Handler ──────────────────────────────────────────────────────

class BeaconRequestHandler(BaseHTTPRequestHandler):
    """
    Minimal HTTP handler — all messages POST to /beacon.
    The network object is injected via server.network.
    """

    def do_POST(self):
        if self.path != "/beacon":
            self.send_response(404); self.end_headers(); return

        length = int(self.headers.get("Content-Length", 0))
        body   = self.rfile.read(length)
        try:
            msg = json.loads(body)
            self.server.network.on_message(msg)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')
        except Exception as e:
            logger.warning(f"[Net] bad message: {e}")
            self.send_response(400); self.end_headers()

    def log_message(self, fmt, *args):
        pass   # silence HTTP access log — use our own logger

    def do_POST(self):
        if self.path != "/beacon":
            self.send_response(404); self.end_headers(); return

        length = int(self.headers.get("Content-Length", 0))
        try:
            body = self.rfile.read(length)
            msg  = json.loads(body)
            self.server.network.on_message(msg)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"ok"}')
        except BrokenPipeError:
            pass
        except Exception as e:
            logger.warning(f"[Net] bad message: {e}")
            try:
                self.send_response(400); self.end_headers()
            except BrokenPipeError:
                pass

    def do_GET(self):
        if self.path == "/beacon":
            self.send_response(200); self.end_headers()
            self.wfile.write(b'{"status":"ok"}')
        else:
            self.send_response(404); self.end_headers()

    def handle_error(self, request, client_address):
        import sys
        if issubclass(sys.exc_info()[0], BrokenPipeError):
            pass
        else:
            super().handle_error(request, client_address)


# ── Network Manager ───────────────────────────────────────────────────────────

class BeaconNetwork:
    """
    Manages broadcast/receive for one node on FiT-IoT.

    Responsibilities:
    - Serve incoming messages via HTTP
    - Route messages to the active epoch handler
    - Broadcast to all peers (with retry)
    - Collect Shamir shares from peers for recovery
    """

    def __init__(self, node_id: int, nodes: list = None):
        self.node_id   = node_id
        self.nodes     = {n["id"]: n for n in (nodes if nodes is not None else NODES)}
        self._session  = requests.Session()
        self._handlers: Dict[int, object] = {}   # epoch_id → BeaconEpoch
        self._lock     = threading.Lock()

        # Pending share requests: {(epoch_id, target_id): [share, ...]}
        self._share_pool: Dict[Tuple[int, int], List] = {}

        # Start listener thread
        self._server  = None
        self._thread  = None

        self._pending: Dict[int, List[dict]] = {}  # epoch_id → buffered messages


    def start(self):
        """Start HTTP listener in background thread."""
        port = self.nodes[self.node_id]["port"]
        server = HTTPServer(("0.0.0.0", port), BeaconRequestHandler)
        server.network = self
        self._server = server
        self._thread = threading.Thread(target=server.serve_forever, daemon=True)
        self._thread.start()
        logger.info(f"[Net] Node {self.node_id} listening on :{port}")

    def stop(self):
        if self._server:
            self._server.shutdown()

    def register_epoch(self, epoch_id: int, handler):
        """Register a BeaconEpoch to receive messages for a given epoch."""
        with self._lock:
            self._handlers[epoch_id] = handler
            pending = self._pending.pop(epoch_id, [])

        # Deliver any messages that arrived before handler was registered
        for msg in pending:
            self.on_message(msg)

    def unregister_epoch(self, epoch_id: int):
        with self._lock:
            self._handlers.pop(epoch_id, None)

    # ── Broadcast Primitives ──────────────────────────────────────────────────

    def broadcast_commit(self, epoch_id: int, node_id: int,
                         commitment: bytes, share_map: dict,
                         feldman_coms: list):
        """Send our commit to every peer. Each peer gets only their own share."""
        for peer_id, peer in self.nodes.items():
            if peer_id == self.node_id:
                continue
            # Send only this peer's share (not all shares)
            peer_share_map = {peer_id: share_map[peer_id]} if peer_id in share_map else {}
            msg = make_commit_msg(epoch_id, node_id, commitment,
                                  peer_share_map, feldman_coms)
            self._send(peer, msg)

    def broadcast_reveal(self, epoch_id: int, node_id: int,
                         entropy: bytes, nonce: bytes, sample_meta: dict):
        """Broadcast reveal to all peers."""
        msg = make_reveal_msg(epoch_id, node_id, entropy, nonce, sample_meta)
        self._broadcast_all(msg)

    def collect_shares(self, epoch_id: int, target_node_id: int,
                       timeout: float = 4.0) -> List[Tuple[int, int]]:
        """
        Request Shamir shares from peers for recovery of a withheld node.
        Peers respond with the share they hold for target_node_id.
        """
        key = (epoch_id, target_node_id)
        with self._lock:
            self._share_pool[key] = []

        # Broadcast share request
        req = {
            "type":           "SHARE_REQUEST",
            "epoch_id":       epoch_id,
            "node_id":        self.node_id,
            "target_node_id": target_node_id,
            "timestamp":      time.time(),
        }
        self._broadcast_all(req)

        # Wait for replies
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._lock:
                if len(self._share_pool.get(key, [])) >= 1:
                    break
            time.sleep(0.05)

        with self._lock:
            shares = self._share_pool.pop(key, [])
        return [tuple(s) for s in shares]

    # ── Message Router ────────────────────────────────────────────────────────

    def on_message(self, msg: dict):
        epoch_id = msg.get("epoch_id")
        mtype    = msg.get("type")

        with self._lock:
            handler = self._handlers.get(epoch_id)

            if mtype in ("COMMIT", "REVEAL") and handler is None:
                # Buffer it — handler not registered yet
                self._pending.setdefault(epoch_id, []).append(msg)
                return

        if mtype == "COMMIT" and handler:
            msg["shares"] = {int(k): v for k, v in msg.get("shares", {}).items()}
            handler.on_commit(msg)
        elif mtype == "REVEAL" and handler:
            handler.on_reveal(msg)
        elif mtype == "SHARE_REQUEST":
            self._handle_share_request(msg)
        elif mtype == "SHARE":
            key = (epoch_id, msg["target_node_id"])
            with self._lock:
                if key in self._share_pool:
                    self._share_pool[key].append(msg["share"])


    def _handle_share_request(self, req: dict):
        """
        A peer is requesting our copy of target_node_id's Shamir share.
        We look it up from the epoch handler's stored commits.
        """
        epoch_id       = req["epoch_id"]
        target_node_id = req["target_node_id"]
        requester_id   = req["node_id"]

        with self._lock:
            handler = self._handlers.get(epoch_id)
        if handler is None:
            return

        # The share is stored in the commit we received from target_node_id
        commit = handler._commits.get(target_node_id)
        if commit is None:
            return

        share = commit.shares.get(self.node_id)
        if share is None or share[0] is None:
            return

        peer = self.nodes.get(requester_id)
        if peer:
            msg = make_share_msg(epoch_id, self.node_id, target_node_id, share)
            self._send(peer, msg)

    # ── Transport ─────────────────────────────────────────────────────────────

    def _broadcast_all(self, msg: dict):
        threads = []
        for peer_id, peer in self.nodes.items():
            if peer_id == self.node_id:
                continue
            t = threading.Thread(target=self._send, args=(peer, msg), daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join(timeout=BROADCAST_TIMEOUT + 0.5)

    def _send(self, peer: dict, msg: dict, retries: int = MAX_RETRIES):
        url = f"http://{peer['host']}:{peer['port']}/beacon"
        for attempt in range(retries):
            try:
                resp = self._session.post(
                    url, json=msg,
                    timeout=BROADCAST_TIMEOUT
                )
                if resp.status_code == 200:
                    return
                logger.warning(f"[Net] {url} returned {resp.status_code}")
            except requests.RequestException as e:
                logger.warning(f"[Net] send to {url} failed (attempt {attempt+1}): {e}")
                time.sleep(0.1 * (attempt + 1))
