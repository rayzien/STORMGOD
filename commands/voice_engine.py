"""
commands/voice_engine.py — Discord Voice Messages (flags: 8192) & DAVE E2EE Voice Channel Audio Engine
"""
import asyncio
import base64
import hashlib
import json
import math
import os
import re
import shutil
import socket
import struct
import subprocess
import threading
import time
import uuid

from utils import BASE_DIR, normalize_token, send_voice_message_to_discord

VOICE_SILENCE_FRAME = b"\xf8\xff\xfe"


def _tok_id(token):
    return hashlib.sha256(normalize_token(token).encode("utf-8")).hexdigest()[:16]


def _has_ffmpeg():
    return shutil.which("ffmpeg") is not None


def _has_ffprobe():
    return shutil.which("ffprobe") is not None


def _probe_duration_secs(path):
    if _has_ffprobe():
        try:
            proc = subprocess.run(
                [
                    "ffprobe", "-v", "error", "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1", path,
                ],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                val = float(proc.stdout.strip().splitlines()[0])
                if val > 0:
                    return val
        except Exception:
            pass
    return 0.0


def _sanitize_http_url_header(val):
    """Permits only single-line http(s) URLs safe for FFmpeg -headers / Referer."""
    s = str(val or "").strip()
    if not s or any(c in s for c in ("\r", "\n", "\x00")):
        return ""
    if not re.match(r"^https?://", s, re.IGNORECASE):
        return ""
    return s


def _resolve_safe_local_media_path(src):
    """Allows local files ONLY inside media_engine.DOWNLOAD_DIRS (blocks arbitrary filesystem reads)."""
    raw = str(src or "").strip()
    if not raw or "\x00" in raw or not os.path.isfile(raw):
        return None
    try:
        from .media_engine import DOWNLOAD_DIRS
        real_src = os.path.normcase(os.path.realpath(raw))
        for base_dir in DOWNLOAD_DIRS.values():
            real_base = os.path.normcase(os.path.realpath(base_dir))
            if real_src.startswith(real_base + os.sep):
                return os.path.realpath(raw)
    except Exception:
        pass
    return None


def _compute_waveform_and_duration(ogg_path):
    """
    Decodes an audio file at 8kHz mono s16le via ffmpeg and builds Discord's
    <=256-sample RMS amplitude waveform (base64) + fallback duration calculation.
    """
    dur = _probe_duration_secs(ogg_path)
    samples = []
    if _has_ffmpeg():
        try:
            proc = subprocess.run(
                [
                    "ffmpeg", "-hide_banner", "-loglevel", "error",
                    "-i", ogg_path, "-ac", "1", "-ar", "8000", "-f", "s16le", "pipe:1",
                ],
                capture_output=True,
                timeout=45,
            )
            raw = proc.stdout or b""
            n_samp = len(raw) // 2
            if n_samp > 0:
                if dur <= 0:
                    dur = n_samp / 8000.0
                num_bins = min(256, max(16, int(math.ceil(dur * 10.0))))
                step = max(1, n_samp // num_bins)
                raw_rms = []
                for idx in range(0, n_samp, step):
                    chunk = raw[idx * 2 : min(n_samp, idx + step) * 2]
                    if len(chunk) < 2:
                        break
                    vals = struct.unpack_from(f"<{len(chunk) // 2}h", chunk)
                    sampled = vals[:: max(1, len(vals) // 32)]
                    rms = math.sqrt(sum(v * v for v in sampled) / len(sampled)) if sampled else 0.0
                    raw_rms.append(rms)
                    if len(raw_rms) >= 256:
                        break
                max_rms = max(raw_rms) if raw_rms else 1.0
                scale = max(1.0, max_rms)
                samples = [max(4, min(255, int((r / scale) * 255))) for r in raw_rms]
        except Exception:
            pass

    if not samples:
        samples = [96] * 32
    if dur <= 0:
        dur = 1.0
    waveform_b64 = base64.b64encode(bytes(samples[:256])).decode("ascii")
    return round(float(dur), 2), waveform_b64


def build_ogg_voice_message(source, out_ogg_path=None, max_bytes=9_000_000, max_duration=600, referer=""):
    """
    Transcodes an audio file or direct media URL into an Ogg/Opus voice message
    plus Discord duration_secs and 256-sample waveform.
    """
    if not _has_ffmpeg():
        return {"ok": False, "error": "ffmpeg is not installed."}

    tmp_dir = os.path.join(BASE_DIR, "downloads", ".tmp_voice")
    os.makedirs(tmp_dir, exist_ok=True)
    target_path = out_ogg_path or os.path.join(tmp_dir, f"vmsg_{uuid.uuid4().hex[:10]}.ogg")

    is_remote = str(source).lower().startswith(("http://", "https://"))
    in_args = []
    safe_referer = _sanitize_http_url_header(referer)
    if is_remote:
        ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        if safe_referer:
            in_args.extend(["-headers", f"Referer: {safe_referer}\r\nUser-Agent: {ua}\r\n"])
        else:
            in_args.extend(["-user_agent", ua])

    last_err = ""
    for bitrate in ("48k", "32k", "24k", "16k"):
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            *in_args,
            "-i", str(source),
            "-t", str(int(max_duration)),
            "-vn", "-ac", "1", "-ar", "48000",
            "-c:a", "libopus", "-b:a", bitrate, "-application", "voip",
            target_path,
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
            if proc.returncode == 0 and os.path.exists(target_path) and os.path.getsize(target_path) > 0:
                if os.path.getsize(target_path) <= max_bytes:
                    dur, wf_b64 = _compute_waveform_and_duration(target_path)
                    return {
                        "ok": True,
                        "ogg_path": target_path,
                        "duration_secs": dur,
                        "waveform": wf_b64,
                        "size_bytes": os.path.getsize(target_path),
                    }
                last_err = f"Voice clip exceeds {max_bytes} bytes even at {bitrate}"
            else:
                last_err = (proc.stderr or "").strip() or f"ffmpeg exit {proc.returncode}"
        except Exception as e:
            last_err = str(e)

    if os.path.exists(target_path):
        try:
            os.remove(target_path)
        except OSError:
            pass
    return {"ok": False, "error": last_err or "Failed to transcode Opus voice message."}


def send_voice_message_from_source(token, channel_id, target, reply_to_message_id=None, referer=""):
    """
    Resolves a song query, webpage/stream URL, or local audio file path, builds a compliant
    Opus .ogg + waveform, and sends it as a native Discord Voice Message (flags: 8192).
    """
    src = str(target or "").strip()
    if not src:
        return {"ok": False, "error": "Provide a song query, URL, or audio file."}

    temp_downloaded = None
    temp_ogg = None
    try:
        if "\x00" in src:
            return {"ok": False, "error": "Invalid NUL byte in target path."}
        local_src = _resolve_safe_local_media_path(src)
        is_remote = src.lower().startswith(("http://", "https://"))
        if not local_src and os.path.isfile(src):
            return {"ok": False, "error": "Local files outside downloads folder are not permitted."}
        title = os.path.basename(local_src) if local_src else src

        built = None
        if local_src:
            built = build_ogg_voice_message(local_src)
        else:
            # Resolve queries or webpages through yt-dlp/media_engine cleanly
            direct_audio_url = None
            is_direct_media_ext = bool(re.search(r"\.(?:mp3|ogg|opus|wav|m4a|flac|aac|webm|mp4)(?:\?|$)", src, re.I))
            if is_remote and is_direct_media_ext:
                direct_audio_url = src
                built = build_ogg_voice_message(direct_audio_url, referer=referer)

            if not built or not built.get("ok"):
                from .media_engine import download_media
                dl = download_media(src, "music", "medium", referer=referer)
                if not dl.get("ok"):
                    return {"ok": False, "error": dl.get("error") or "Could not extract audio."}
                temp_downloaded = dl.get("filepath")
                title = dl.get("title") or title
                built = build_ogg_voice_message(temp_downloaded)

        if not built or not built.get("ok"):
            return {"ok": False, "error": (built or {}).get("error") or "Voice conversion failed."}

        temp_ogg = built["ogg_path"]
        up = send_voice_message_to_discord(
            token,
            channel_id,
            temp_ogg,
            built["duration_secs"],
            built["waveform"],
            reply_to_message_id=reply_to_message_id,
        )
        up["title"] = title
        up["duration_secs"] = built["duration_secs"]
        return up
    finally:
        for p in (temp_ogg, temp_downloaded):
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass


def _read_exact(stream, n):
    chunks = []
    remaining = n
    while remaining > 0:
        b = stream.read(remaining)
        if not b:
            return b"".join(chunks)
        chunks.append(b)
        remaining -= len(b)
    return b"".join(chunks)


def iter_ogg_opus_frames(binary_stream):
    """
    Pure-Python Ogg page parser that yields raw 20ms Opus frames from an Ogg Opus
    stream (e.g. `ffmpeg -f ogg -page_duration 20000 pipe:1`), skipping OpusHead/OpusTags.
    Avoids requiring native libopus.dll / libopus0 bindings.
    """
    packet_buf = bytearray()
    header_packets_seen = 0

    while True:
        hdr = _read_exact(binary_stream, 27)
        if len(hdr) < 27:
            break
        if hdr[:4] != b"OggS":
            # Resync to next OggS capture pattern if mid-stream noise occurred
            tail = hdr[1:]
            found = False
            for _ in range(4096):
                nxt = binary_stream.read(1)
                if not nxt:
                    break
                buf = tail + nxt
                pos = buf.find(b"OggS")
                if pos != -1:
                    need = 27 - len(buf[pos:])
                    hdr = buf[pos:] + (_read_exact(binary_stream, need) if need > 0 else b"")
                    found = len(hdr) == 27
                    break
                tail = buf[-3:]
            if not found:
                break

        page_segments = hdr[26]
        lacing = _read_exact(binary_stream, page_segments)
        if len(lacing) < page_segments:
            break
        body_len = sum(lacing)
        body = _read_exact(binary_stream, body_len)
        if len(body) < body_len:
            break

        offset = 0
        for seg_len in lacing:
            if seg_len:
                packet_buf.extend(body[offset : offset + seg_len])
                offset += seg_len
            if seg_len < 255:
                pkt = bytes(packet_buf)
                packet_buf.clear()
                if not pkt:
                    continue
                if header_packets_seen < 2 and (pkt.startswith(b"OpusHead") or pkt.startswith(b"OpusTags")):
                    header_packets_seen += 1
                    continue
                yield pkt


def encrypt_rtp_aead_xchacha20_poly1305_rtpsize(secret_key, rtp_header, payload, nonce_counter):
    """Discord Voice AEAD XChaCha20-Poly1305 RTPSIZE packet formatter."""
    import nacl.secret
    box = nacl.secret.Aead(bytes(secret_key))
    nonce = bytearray(24)
    struct.pack_into(">I", nonce, 0, nonce_counter & 0xFFFFFFFF)
    encrypted = box.encrypt(bytes(payload), bytes(rtp_header), bytes(nonce))
    return bytes(rtp_header) + encrypted.ciphertext + bytes(nonce[:4])


def encrypt_rtp_aead_aes256_gcm_rtpsize(secret_key, rtp_header, payload, nonce_counter):
    """Discord Voice AEAD AES-256-GCM RTPSIZE fallback packet formatter."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    aesgcm = AESGCM(bytes(secret_key))
    nonce = bytearray(12)
    struct.pack_into(">I", nonce, 0, nonce_counter & 0xFFFFFFFF)
    ct = aesgcm.encrypt(bytes(nonce), bytes(payload), bytes(rtp_header))
    return bytes(rtp_header) + ct + bytes(nonce[:4])


class DiscordVoiceSession:
    """
    Manages one Discord Voice Gateway v8 + UDP RTP + DAVE E2EE audio playback session.
    """

    OP_IDENTIFY = 0
    OP_SELECT_PROTOCOL = 1
    OP_READY = 2
    OP_HEARTBEAT = 3
    OP_SESSION_DESCRIPTION = 4
    OP_SPEAKING = 5
    OP_HEARTBEAT_ACK = 6
    OP_HELLO = 8
    OP_RESUMED = 9
    OP_DAVE_PREPARE_TRANSITION = 21
    OP_DAVE_EXECUTE_TRANSITION = 22
    OP_DAVE_TRANSITION_READY = 23
    OP_DAVE_PREPARE_EPOCH = 24
    OP_MLS_EXTERNAL_SENDER = 25
    OP_MLS_KEY_PACKAGE = 26
    OP_MLS_PROPOSALS = 27
    OP_MLS_COMMIT_WELCOME = 28
    OP_MLS_ANNOUNCE_COMMIT_TRANSITION = 29
    OP_MLS_WELCOME = 30
    OP_MLS_INVALID_COMMIT_WELCOME = 31

    def __init__(self, manager, token, guild_id, channel_id, user_id, session_id, voice_token, endpoint):
        self.manager = manager
        self.token = token
        self.guild_id = str(guild_id)
        self.channel_id = str(channel_id)
        self.user_id = str(user_id)
        self.session_id = str(session_id)
        self.voice_token = str(voice_token)
        self.endpoint = str(endpoint).strip()

        self.stop_event = threading.Event()
        self.ready_event = threading.Event()
        self.dave_ready_event = threading.Event()
        self.connect_error = ""
        self.close_code = None

        self.seq_ack = -1
        self.ssrc = 0
        self.udp_sock = None
        self.secret_key = None
        self.mode = ""
        self.rtp_seq = 0
        self.rtp_ts = 0
        self.nonce_counter = 0
        self.packets_sent = 0

        self.dave_session = None
        self.dave_protocol_version = 0
        self.dave_pending_transitions = {}
        self.dave_downgraded = False

        self._ws = None
        self._loop = None
        self._queue_lock = threading.RLock()
        self._queue = []
        self._current_track = None
        self._skip_flag = threading.Event()
        self._ffmpeg_proc = None
        self._wake_player = threading.Event()
        self._speaking = False

    def start(self, timeout=15.0):
        t = threading.Thread(target=self._run_ws_thread, daemon=True)
        t.start()
        if not self.ready_event.wait(timeout=timeout):
            self.stop_event.set()
            return False, self.connect_error or "Voice handshake timed out."
        if self.connect_error:
            return False, self.connect_error
        p = threading.Thread(target=self._player_loop, daemon=True)
        p.start()
        return True, ""

    def stop(self):
        self.stop_event.set()
        self._skip_flag.set()
        self._wake_player.set()
        proc = self._ffmpeg_proc
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
        if self.udp_sock is not None:
            try:
                self.udp_sock.close()
            except Exception:
                pass
            self.udp_sock = None

    def enqueue(self, track):
        with self._queue_lock:
            self._queue.append(track)
            pos = len(self._queue)
        self._wake_player.set()
        return pos

    def skip_current(self):
        self._skip_flag.set()
        proc = self._ffmpeg_proc
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass

    def clear_and_stop_playback(self):
        with self._queue_lock:
            self._queue.clear()
            self._current_track = None
        self.skip_current()

    def status_snapshot(self):
        with self._queue_lock:
            return {
                "connected": self.ready_event.is_set() and not self.stop_event.is_set(),
                "guild_id": self.guild_id,
                "channel_id": self.channel_id,
                "dave_version": self.dave_protocol_version,
                "dave_ready": bool(self.dave_session and self.dave_session.ready) if self.dave_protocol_version > 0 else True,
                "mode": self.mode,
                "playing": bool(self._current_track) and not self.stop_event.is_set(),
                "packets_sent": self.packets_sent,
                "current": dict(self._current_track) if self._current_track else None,
                "queue_len": len(self._queue),
                "queue": [dict(x) for x in self._queue[:10]],
            }

    def _run_ws_thread(self):
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._ws_main())
        except Exception as e:
            if not self.connect_error:
                self.connect_error = str(e)
            self.ready_event.set()
        finally:
            try:
                loop.close()
            except Exception:
                pass
            self.stop()

    async def _send_json(self, payload):
        ws = self._ws
        if ws is not None:
            await ws.send(json.dumps(payload))

    async def _send_binary(self, opcode, data):
        ws = self._ws
        if ws is not None:
            await ws.send(bytes([opcode]) + bytes(data))

    def _send_json_threadsafe(self, payload):
        loop = self._loop
        if loop and self._ws and not self.stop_event.is_set():
            try:
                asyncio.run_coroutine_threadsafe(self._send_json(payload), loop)
            except Exception:
                pass

    async def _reinit_dave(self):
        import davey
        if self.dave_protocol_version > 0:
            self.dave_ready_event.clear()
            uid_int = int(self.user_id)
            cid_int = int(self.channel_id)
            if self.dave_session is not None:
                self.dave_session.reinit(self.dave_protocol_version, uid_int, cid_int)
            else:
                self.dave_session = davey.DaveSession(self.dave_protocol_version, uid_int, cid_int)
            kp = self.dave_session.get_serialized_key_package()
            await self._send_binary(self.OP_MLS_KEY_PACKAGE, kp)
        elif self.dave_session is not None:
            self.dave_session.reset()
            self.dave_session.set_passthrough_mode(True, 10)
            self.dave_ready_event.set()

    async def _execute_transition(self, transition_id):
        if transition_id not in self.dave_pending_transitions:
            return
        old_ver = self.dave_protocol_version
        self.dave_protocol_version = self.dave_pending_transitions.pop(transition_id)
        if old_ver != self.dave_protocol_version and self.dave_protocol_version == 0:
            self.dave_downgraded = True
            self.dave_ready_event.set()
        elif transition_id > 0 and self.dave_downgraded:
            self.dave_downgraded = False
            if self.dave_session:
                self.dave_session.set_passthrough_mode(True, 10)
        if self.dave_protocol_version == 0 or (self.dave_session and self.dave_session.ready):
            self.dave_ready_event.set()

    async def _recover_invalid_commit(self, transition_id):
        await self._send_json({"op": self.OP_MLS_INVALID_COMMIT_WELCOME, "d": {"transition_id": transition_id}})
        await self._reinit_dave()

    def _discover_ip(self, host_ip, port, ssrc):
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.settimeout(5.0)
            sock.connect((host_ip, int(port)))
            packet = bytearray(74)
            struct.pack_into(">HHI", packet, 0, 1, 70, int(ssrc))
            sock.sendall(packet)
            recv = sock.recv(74)
            if len(recv) < 74:
                raise RuntimeError("Invalid UDP IP discovery response from Discord Voice.")
            ip_end = recv.index(0, 8)
            ext_ip = recv[8:ip_end].decode("ascii")
            ext_port = struct.unpack_from(">H", recv, len(recv) - 2)[0]
            sock.settimeout(None)
            return sock, ext_ip, ext_port
        except Exception:
            try:
                sock.close()
            except OSError:
                pass
            raise

    async def _ws_main(self):
        import davey
        import websockets

        ws_url = f"wss://{self.endpoint.rstrip('/')}/?v=8"
        hb_task = None
        try:
            async with websockets.connect(ws_url, open_timeout=10, close_timeout=3) as ws:
                self._ws = ws
                await self._send_json({
                    "op": self.OP_IDENTIFY,
                    "d": {
                        "server_id": self.guild_id,
                        "user_id": self.user_id,
                        "session_id": self.session_id,
                        "token": self.voice_token,
                        "max_dave_protocol_version": davey.DAVE_PROTOCOL_VERSION,
                    },
                })

                async def _heartbeat_loop(interval_s):
                    while not self.stop_event.is_set():
                        await asyncio.sleep(interval_s)
                        if self.stop_event.is_set():
                            break
                        await self._send_json({
                            "op": self.OP_HEARTBEAT,
                            "d": {"t": int(time.time() * 1000), "seq_ack": self.seq_ack},
                        })

                while not self.stop_event.is_set():
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=1.0)
                    except asyncio.TimeoutError:
                        continue

                    if isinstance(raw, str):
                        msg = json.loads(raw)
                        op = msg.get("op")
                        data = msg.get("d") or {}
                        if "seq" in msg:
                            self.seq_ack = msg["seq"]

                        if op == self.OP_HELLO:
                            interval = min(float(data.get("heartbeat_interval", 41250)) / 1000.0, 15.0)
                            if hb_task is None:
                                hb_task = asyncio.create_task(_heartbeat_loop(max(2.0, interval)))
                        elif op == self.OP_READY:
                            self.ssrc = int(data["ssrc"])
                            host_ip = data["ip"]
                            port = data["port"]
                            modes = data.get("modes") or []
                            if "aead_xchacha20_poly1305_rtpsize" in modes:
                                chosen_mode = "aead_xchacha20_poly1305_rtpsize"
                            elif "aead_aes256_gcm_rtpsize" in modes:
                                chosen_mode = "aead_aes256_gcm_rtpsize"
                            else:
                                raise RuntimeError(f"Unsupported Discord voice modes: {modes}")
                            self.mode = chosen_mode
                            self.udp_sock, ext_ip, ext_port = self._discover_ip(host_ip, port, self.ssrc)
                            await self._send_json({
                                "op": self.OP_SELECT_PROTOCOL,
                                "d": {
                                    "protocol": "udp",
                                    "data": {"address": ext_ip, "port": ext_port, "mode": chosen_mode},
                                },
                            })
                        elif op == self.OP_SESSION_DESCRIPTION:
                            self.secret_key = bytes(data["secret_key"])
                            self.mode = data.get("mode", self.mode)
                            self.dave_protocol_version = int(data.get("dave_protocol_version", 0) or 0)
                            await self._send_json({
                                "op": self.OP_SPEAKING,
                                "d": {"speaking": 0, "delay": 0, "ssrc": self.ssrc},
                            })
                            if self.dave_protocol_version > 0:
                                await self._reinit_dave()
                            else:
                                self.dave_ready_event.set()
                            self.ready_event.set()
                        elif self.dave_session is not None:
                            if op == self.OP_DAVE_PREPARE_TRANSITION:
                                tid = int(data["transition_id"])
                                pver = int(data["protocol_version"])
                                self.dave_pending_transitions[tid] = pver
                                if tid == 0:
                                    await self._execute_transition(tid)
                                else:
                                    if pver == 0:
                                        self.dave_session.set_passthrough_mode(True, 120)
                                    await self._send_json({"op": self.OP_DAVE_TRANSITION_READY, "d": {"transition_id": tid}})
                            elif op == self.OP_DAVE_EXECUTE_TRANSITION:
                                await self._execute_transition(int(data["transition_id"]))
                            elif op == self.OP_DAVE_PREPARE_EPOCH:
                                if int(data.get("epoch", 0)) == 1:
                                    self.dave_protocol_version = int(data.get("protocol_version", 0) or 0)
                                    await self._reinit_dave()

                    elif isinstance(raw, (bytes, bytearray)):
                        if len(raw) < 3:
                            continue
                        self.seq_ack = struct.unpack_from(">H", raw, 0)[0]
                        op = raw[2]
                        if self.dave_session is None:
                            continue
                        if op == self.OP_MLS_EXTERNAL_SENDER:
                            self.dave_session.set_external_sender(bytes(raw[3:]))
                        elif op == self.OP_MLS_PROPOSALS:
                            if len(raw) < 4:
                                continue
                            optype = raw[3]
                            prop_type = (
                                davey.ProposalsOperationType.append if optype == 0 else davey.ProposalsOperationType.revoke
                            )
                            res = self.dave_session.process_proposals(prop_type, bytes(raw[4:]))
                            if isinstance(res, davey.CommitWelcome):
                                payload = res.commit + res.welcome if res.welcome else res.commit
                                await self._send_binary(self.OP_MLS_COMMIT_WELCOME, payload)
                        elif op == self.OP_MLS_ANNOUNCE_COMMIT_TRANSITION:
                            if len(raw) < 5:
                                continue
                            tid = struct.unpack_from(">H", raw, 3)[0]
                            try:
                                self.dave_session.process_commit(bytes(raw[5:]))
                                if tid != 0:
                                    self.dave_pending_transitions[tid] = self.dave_protocol_version
                                    await self._send_json({"op": self.OP_DAVE_TRANSITION_READY, "d": {"transition_id": tid}})
                                if self.dave_session.ready:
                                    self.dave_ready_event.set()
                            except Exception:
                                await self._recover_invalid_commit(tid)
                        elif op == self.OP_MLS_WELCOME:
                            if len(raw) < 5:
                                continue
                            tid = struct.unpack_from(">H", raw, 3)[0]
                            try:
                                self.dave_session.process_welcome(bytes(raw[5:]))
                                if tid != 0:
                                    self.dave_pending_transitions[tid] = self.dave_protocol_version
                                    await self._send_json({"op": self.OP_DAVE_TRANSITION_READY, "d": {"transition_id": tid}})
                                if self.dave_session.ready:
                                    self.dave_ready_event.set()
                            except Exception:
                                await self._recover_invalid_commit(tid)
        except Exception as exc:
            self.connect_error = f"Voice connection error: {exc}"
            self.ready_event.set()
        finally:
            if hb_task is not None:
                hb_task.cancel()
            self._ws = None
            self.stop_event.set()
            try:
                self.manager._prune_session(self)
            except Exception:
                pass

    def _send_audio_packet(self, opus_frame):
        if not self.udp_sock or not self.secret_key:
            return
        payload = opus_frame
        if self.dave_protocol_version != 0 and self.dave_session is not None and self.dave_session.ready:
            try:
                payload = self.dave_session.encrypt_opus(opus_frame)
            except Exception:
                return

        self.rtp_seq = (self.rtp_seq + 1) & 0xFFFF
        self.rtp_ts = (self.rtp_ts + 960) & 0xFFFFFFFF
        self.nonce_counter = (self.nonce_counter + 1) & 0xFFFFFFFF

        header = struct.pack(">BBHII", 0x80, 0x78, self.rtp_seq, self.rtp_ts, self.ssrc)
        if self.mode == "aead_aes256_gcm_rtpsize":
            pkt = encrypt_rtp_aead_aes256_gcm_rtpsize(self.secret_key, header, payload, self.nonce_counter)
        else:
            pkt = encrypt_rtp_aead_xchacha20_poly1305_rtpsize(self.secret_key, header, payload, self.nonce_counter)
        self.udp_sock.sendall(pkt)
        self.packets_sent += 1

    def _set_speaking(self, speaking):
        if self._speaking == bool(speaking):
            return
        self._speaking = bool(speaking)
        self._send_json_threadsafe({
            "op": self.OP_SPEAKING,
            "d": {"speaking": 1 if speaking else 0, "delay": 0, "ssrc": self.ssrc},
        })

    def _player_loop(self):
        while not self.stop_event.is_set():
            track = None
            with self._queue_lock:
                if self._queue:
                    track = self._queue.pop(0)
                    self._current_track = track
                else:
                    self._current_track = None
                    self._wake_player.clear()

            if track is None:
                self._set_speaking(False)
                self._wake_player.wait(timeout=0.5)
                continue

            self._skip_flag.clear()
            stream_url = track.get("audio_url") or ""
            quality = track.get("quality") or "high"
            if not stream_url or track.get("needs_resolve"):
                from .music_command import extract_audio_info
                fresh = extract_audio_info(track.get("query") or track.get("url") or "", quality=quality)
                if fresh:
                    track.update({k: v for k, v in fresh.items() if v})
                    stream_url = track.get("audio_url") or track.get("url") or ""

            if not stream_url or not _has_ffmpeg():
                continue

            # Briefly await DAVE MLS readiness if DAVE protocol active (short timeout so solo VC starts fast)
            if self.dave_protocol_version > 0:
                self.dave_ready_event.wait(timeout=1.2)

            in_flags = []
            if str(stream_url).lower().startswith(("http://", "https://")):
                in_flags.extend([
                    "-reconnect", "1",
                    "-reconnect_streamed", "1",
                    "-reconnect_delay_max", "5",
                    "-user_agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                ])
            cmd = [
                "ffmpeg", "-hide_banner", "-loglevel", "error",
                "-re", *in_flags,
                "-i", stream_url,
                "-vn", "-c:a", "libopus", "-b:a", "96k",
                "-ar", "48000", "-ac", "2",
                "-frame_duration", "20", "-page_duration", "20000",
                "-f", "ogg", "pipe:1",
            ]
            try:
                proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
                self._ffmpeg_proc = proc
                self._set_speaking(True)
                start_t = time.perf_counter()
                frame_idx = 0
                for opus_frame in iter_ogg_opus_frames(proc.stdout):
                    if self.stop_event.is_set() or self._skip_flag.is_set():
                        break
                    self._send_audio_packet(opus_frame)
                    frame_idx += 1
                    next_t = start_t + (0.020 * frame_idx)
                    delay = next_t - time.perf_counter()
                    if delay > 0.001:
                        time.sleep(min(delay, 0.05))
                for _ in range(5):
                    if self.stop_event.is_set():
                        break
                    self._send_audio_packet(VOICE_SILENCE_FRAME)
                    time.sleep(0.02)
            except Exception as e:
                print(f"[VOICE ENGINE] Stream error: {e}")
            finally:
                p = self._ffmpeg_proc
                self._ffmpeg_proc = None
                if p is not None:
                    try:
                        p.kill()
                        p.wait(timeout=2)
                    except Exception:
                        pass
                self._set_speaking(False)


class VoiceManager:
    """Tracks live Discord Gateway voice states and manages DAVE VC playback sessions."""

    def __init__(self):
        self._lock = threading.RLock()
        self._gateways = {}         # tok_id -> {"token": str, "bot": obj, "user_id": str}
        self._voice_states = {}     # tok_id -> {gid: {uid: ch_id}}
        self._pending_joins = {}    # (tok_id, gid) -> {"event": Event, "session_id": str, "voice_token": str, "endpoint": str}
        self._sessions = {}         # (tok_id, gid) -> DiscordVoiceSession

    def register_gateway(self, token, bot, user_id=""):
        tok = normalize_token(token)
        if not tok:
            return
        tid = _tok_id(tok)
        with self._lock:
            uid = str(user_id or "")
            if not uid:
                from utils import safe_session_user
                u = safe_session_user(getattr(bot, "gateway", None))
                uid = str(u.get("id") or "")
            self._gateways[tid] = {"token": tok, "bot": bot, "user_id": uid}
            self._voice_states.setdefault(tid, {})

    def ingest_gateway_event(self, token, raw_event):
        if not isinstance(raw_event, dict):
            return
        tid = _tok_id(token)
        t_name = raw_event.get("t")
        d = raw_event.get("d")
        if not isinstance(d, dict):
            return

        with self._lock:
            gw_entry = self._gateways.get(tid)
            if t_name == "READY":
                user = d.get("user") or {}
                uid = str(user.get("id") or "")
                if gw_entry is not None and uid:
                    gw_entry["user_id"] = uid
                vs_map = self._voice_states.setdefault(tid, {})
                for g in d.get("guilds") or []:
                    if not isinstance(g, dict):
                        continue
                    gid = str(g.get("id") or "")
                    if not gid:
                        continue
                    g_map = vs_map.setdefault(gid, {})
                    for vs in g.get("voice_states") or []:
                        if isinstance(vs, dict) and vs.get("user_id"):
                            cid = vs.get("channel_id")
                            if cid:
                                g_map[str(vs["user_id"])] = str(cid)
            elif t_name == "VOICE_STATE_UPDATE":
                gid = str(d.get("guild_id") or "")
                uid = str(d.get("user_id") or "")
                cid = str(d.get("channel_id") or "") if d.get("channel_id") else None
                sess_id = str(d.get("session_id") or "")
                if gid and uid:
                    g_map = self._voice_states.setdefault(tid, {}).setdefault(gid, {})
                    if cid:
                        g_map[uid] = cid
                    else:
                        g_map.pop(uid, None)
                self_uid = gw_entry["user_id"] if gw_entry else ""
                if gid and self_uid and uid == self_uid:
                    pj = self._pending_joins.get((tid, gid))
                    if pj is not None and cid:
                        pj["session_id"] = sess_id
                        if pj.get("session_id") and pj.get("voice_token") and pj.get("endpoint"):
                            pj["event"].set()
                    if not cid and (tid, gid) in self._sessions:
                        sess = self._sessions.pop((tid, gid), None)
                        if sess is not None:
                            sess.stop()
            elif t_name == "VOICE_SERVER_UPDATE":
                gid = str(d.get("guild_id") or "")
                if gid:
                    pj = self._pending_joins.get((tid, gid))
                    if pj is not None:
                        pj["voice_token"] = str(d.get("token") or "")
                        pj["endpoint"] = str(d.get("endpoint") or "")
                        if pj.get("session_id") and pj.get("voice_token") and pj.get("endpoint"):
                            pj["event"].set()

    def find_user_voice_channel(self, token, user_id=None, guild_id=None):
        tid = _tok_id(token)
        with self._lock:
            gw_entry = self._gateways.get(tid) or {}
            self_uid = str(gw_entry.get("user_id") or "")
            vs_by_guild = self._voice_states.get(tid, {})
            check_uids = [str(u) for u in (user_id, self_uid) if u]
            gids = [str(guild_id)] if guild_id else list(vs_by_guild.keys())
            for gid in gids:
                g_map = vs_by_guild.get(gid) or {}
                for uid in check_uids:
                    if uid in g_map and g_map[uid]:
                        return gid, g_map[uid]
            # Fallback inspect session guilds in discum gateway
            bot = gw_entry.get("bot")
            sess = getattr(getattr(bot, "gateway", None), "session", None)
            sr = getattr(sess, "settings_ready", None) if sess else None
            guilds_dict = (sr.get("guilds") if isinstance(sr, dict) else {}) or {}
            for gid in (gids or list(guilds_dict.keys())):
                g_obj = guilds_dict.get(str(gid)) or {}
                for vs in g_obj.get("voice_states") or []:
                    if isinstance(vs, dict) and str(vs.get("user_id") or "") in check_uids and vs.get("channel_id"):
                        return str(gid), str(vs["channel_id"])
        return None

    def _resolve_channel_guild(self, token, channel_id):
        from utils import discord_http_request, extract_channels_from_session, get_registered_discord_bot
        reg_bot = get_registered_discord_bot(token)
        if reg_bot is not None:
            for ch in extract_channels_from_session(getattr(getattr(reg_bot, "gateway", None), "session", None)):
                if str(ch.get("id")) == str(channel_id):
                    return str(ch.get("guild_id") or ""), str(ch.get("name") or channel_id)
        r = discord_http_request("GET", f"https://discord.com/api/v9/channels/{channel_id}", token, content_type=None, timeout=8)
        if r.status_code == 200:
            data = r.json() or {}
            return str(data.get("guild_id") or ""), str(data.get("name") or channel_id)
        return "", ""

    def join_vc(self, token, channel_id=None, guild_id=None, user_id=None, timeout=15.0):
        tok = normalize_token(token)
        tid = _tok_id(tok)
        with self._lock:
            gw_entry = self._gateways.get(tid)
            bot = gw_entry.get("bot") if gw_entry else None
            self_uid = gw_entry.get("user_id") if gw_entry else ""
        if not bot or not getattr(bot, "gateway", None) or not getattr(bot.gateway, "connected", False):
            return None, "Discord Gateway node is not connected yet."

        if not self_uid:
            from utils import safe_session_user
            self_uid = str(safe_session_user(bot.gateway).get("id") or "")
            if self_uid:
                with self._lock:
                    if tid in self._gateways:
                        self._gateways[tid]["user_id"] = self_uid

        target_gid = str(guild_id or "")
        target_cid = str(channel_id or "")
        if target_cid and not target_gid:
            target_gid, _ = self._resolve_channel_guild(tok, target_cid)
        if not target_cid:
            found = self.find_user_voice_channel(tok, user_id=user_id, guild_id=target_gid or None)
            if not found:
                return None, "You are not in a Voice Channel. Join a VC first or pass a Voice Channel ID."
            target_gid, target_cid = found
        if not target_gid:
            return None, "Could not resolve Server ID for that Voice Channel."

        with self._lock:
            existing = self._sessions.get((tid, target_gid))
            if existing and not existing.stop_event.is_set() and existing.ready_event.is_set() and existing.channel_id == target_cid:
                return existing, ""
            if existing:
                existing.stop()
                self._sessions.pop((tid, target_gid), None)

            waiter = {"event": threading.Event(), "session_id": "", "voice_token": "", "endpoint": ""}
            self._pending_joins[(tid, target_gid)] = waiter

        try:
            bot.gateway.send({
                "op": 4,
                "d": {"guild_id": target_gid, "channel_id": target_cid, "self_mute": False, "self_deaf": False},
            })
            if not waiter["event"].wait(timeout=timeout):
                return None, "Timed out waiting for Discord Voice Server response."
            sess_id = waiter["session_id"]
            v_tok = waiter["voice_token"]
            endpoint = waiter["endpoint"]
        finally:
            with self._lock:
                self._pending_joins.pop((tid, target_gid), None)

        if not self_uid:
            from utils import safe_session_user
            self_uid = str(safe_session_user(bot.gateway).get("id") or "")
            if self_uid:
                with self._lock:
                    if tid in self._gateways:
                        self._gateways[tid]["user_id"] = self_uid
        if not self_uid:
            return None, "Gateway self user ID unavailable."

        vc_session = DiscordVoiceSession(self, tok, target_gid, target_cid, self_uid, sess_id, v_tok, endpoint)
        ok, err = vc_session.start(timeout=timeout)
        if not ok:
            return None, err or "Failed to establish DAVE Voice connection."

        with self._lock:
            self._sessions[(tid, target_gid)] = vc_session
        return vc_session, ""

    def _prune_session(self, target_sess):
        with self._lock:
            for k, s in list(self._sessions.items()):
                if s is target_sess:
                    self._sessions.pop(k, None)

    def play_in_vc(self, token, query_or_url, channel_id=None, guild_id=None, user_id=None, quality="high", track_info=None):
        raw_q = str(query_or_url or "")
        if "\x00" in raw_q:
            return {"ok": False, "error": "Invalid NUL byte in target path."}
        safe_local = _resolve_safe_local_media_path(raw_q)
        if os.path.isfile(raw_q) and not safe_local:
            return {"ok": False, "error": "Local files outside downloads folder are not permitted."}

        vc_sess, err = self.join_vc(token, channel_id=channel_id, guild_id=guild_id, user_id=user_id)
        if not vc_sess:
            return {"ok": False, "error": err}

        if isinstance(track_info, dict) and track_info.get("audio_url"):
            info = dict(track_info)
        elif safe_local:
            info = {
                "title": os.path.basename(safe_local),
                "uploader": "Local File",
                "duration_str": "N/A",
                "url": "",
                "audio_url": safe_local,
                "source": "Local",
            }
        else:
            from .music_command import extract_audio_info
            info = extract_audio_info(query_or_url, quality=quality)
        if not info or not info.get("audio_url"):
            return {"ok": False, "error": f"Could not extract playable audio for '{query_or_url}'."}

        track = dict(info)
        track["query"] = query_or_url
        track["quality"] = quality
        track["needs_resolve"] = False
        pos = vc_sess.enqueue(track)
        snap = vc_sess.status_snapshot()
        return {
            "ok": True,
            "error": "",
            "guild_id": vc_sess.guild_id,
            "channel_id": vc_sess.channel_id,
            "track": track,
            "queue_pos": pos,
            "dave_version": snap["dave_version"],
            "mode": snap["mode"],
        }

    def leave_vc(self, token, guild_id=None):
        tok = normalize_token(token)
        tid = _tok_id(tok)
        left = 0
        with self._lock:
            gw_entry = self._gateways.get(tid) or {}
            bot = gw_entry.get("bot")
            keys = [k for k in self._sessions if k[0] == tid and (not guild_id or k[1] == str(guild_id))]
            for k in keys:
                sess = self._sessions.pop(k, None)
                if sess:
                    sess.stop()
                    left += 1
                if bot and getattr(bot, "gateway", None):
                    try:
                        bot.gateway.send({"op": 4, "d": {"guild_id": k[1], "channel_id": None, "self_mute": True, "self_deaf": False}})
                    except Exception:
                        pass
            if left == 0 and guild_id and bot and getattr(bot, "gateway", None):
                try:
                    bot.gateway.send({"op": 4, "d": {"guild_id": str(guild_id), "channel_id": None, "self_mute": True, "self_deaf": False}})
                except Exception:
                    pass
        return left

    def stop_playback(self, token, guild_id=None):
        tid = _tok_id(token)
        stopped = 0
        with self._lock:
            for (t_k, g_k), sess in self._sessions.items():
                if t_k == tid and (not guild_id or g_k == str(guild_id)):
                    sess.clear_and_stop_playback()
                    stopped += 1
        return stopped

    def skip_track(self, token, guild_id=None):
        tid = _tok_id(token)
        skipped = 0
        with self._lock:
            for (t_k, g_k), sess in self._sessions.items():
                if t_k == tid and (not guild_id or g_k == str(guild_id)):
                    sess.skip_current()
                    skipped += 1
        return skipped

    def status(self, token=None):
        tid = _tok_id(token) if token else None
        with self._lock:
            out = []
            for k, sess in list(self._sessions.items()):
                t_k = k[0]
                if sess.stop_event.is_set():
                    self._sessions.pop(k, None)
                    continue
                if tid is None or t_k == tid:
                    out.append(sess.status_snapshot())
            return out


VOICE_MANAGER = VoiceManager()


def _extract_replied_media_url(token, channel_id, raw_msg):
    """Finds an audio/video attachment URL on a replied Discord message when .vmsg has no query args."""
    if not isinstance(raw_msg, dict):
        return "", ""
    ref = raw_msg.get("referenced_message")
    if isinstance(ref, dict):
        for att in ref.get("attachments") or []:
            u = att.get("url") or att.get("proxy_url") or ""
            if u:
                return u, str(ref.get("id") or "")
    ref_meta = raw_msg.get("message_reference") or {}
    ref_mid = str(ref_meta.get("message_id") or "")
    if ref_mid and token and channel_id:
        try:
            from utils import discord_http_request
            r = discord_http_request(
                "GET",
                f"https://discord.com/api/v9/channels/{channel_id}/messages/{ref_mid}",
                token,
                content_type=None,
                timeout=6,
            )
            if r.status_code == 200:
                msg_obj = r.json() or {}
                for att in msg_obj.get("attachments") or []:
                    u = att.get("url") or att.get("proxy_url") or ""
                    if u:
                        return u, ref_mid
        except Exception:
            pass
    return "", ""


def handle_voice_message(bot, token, channel_id, args, state, author_id, raw_msg=None):
    """
    Text Command: .vmsg <song name | URL> (or reply to an audio/video attachment)
    Aliases: .voicemsg, .vm, .sendvoice
    """
    prefix = state.get("prefix", ".")
    target = " ".join(args[1:]).strip() if len(args) > 1 else ""
    reply_id = None
    if not target:
        att_url, rep_id = _extract_replied_media_url(token, channel_id, raw_msg)
        if att_url:
            target = att_url
            reply_id = rep_id

    if not target:
        lines = [
            "DISCORD VOICE MESSAGE SENDER",
            "------------------------------------------",
            f"Syntax: {prefix}vmsg <song name or URL>",
            f"Reply:  Reply to an audio/video file with {prefix}vmsg",
            "Examples:",
            f"  {prefix}vmsg lofi beats",
            f"  {prefix}vmsg sc:nujabes",
            f"  {prefix}vmsg https://youtu.be/...",
        ]
        text_msg = (
            f"[VOICE MESSAGE SENDER] {prefix}vmsg <song / URL> or reply to an audio/video file."
        )
        return lines, "VOICE MESSAGE GUIDE", text_msg

    def _worker():
        res = send_voice_message_from_source(token, channel_id, target, reply_to_message_id=reply_id)
        if not res.get("ok"):
            from utils import send_text_to_discord
            send_text_to_discord(
                token,
                channel_id,
                f"[x] Voice message failed for `{target[:80]}`: `{res.get('error') or 'unknown error'}`",
                bot=bot,
            )

    threading.Thread(target=_worker, daemon=True).start()
    return None, None, f"[VOICE] Converting & sending voice message for `{target[:80]}`..."


def handle_vc_join(bot, token, channel_id, args, state, author_id, guild_id=None):
    prefix = state.get("prefix", ".")
    explicit_vc = args[1].strip() if len(args) > 1 and args[1].strip().isdigit() else None
    vc_sess, err = VOICE_MANAGER.join_vc(
        token, channel_id=explicit_vc, guild_id=guild_id if not explicit_vc else None, user_id=author_id
    )
    if not vc_sess:
        return [f"VC Join Failed: {err[:46]}"], "VC JOIN FAILED", f"[x] {err}\nTip: Join a voice channel or pass `{prefix}vcjoin <vc_channel_id>`."
    snap = vc_sess.status_snapshot()
    lines = [
        f"Joined VC: {snap['channel_id']}",
        "------------------------------------------",
        f"Encryption: {snap['mode'] or 'AEAD'}",
        f"DAVE E2EE: v{snap['dave_version']} ({'READY' if snap['dave_ready'] else 'NEGOTIATING'})",
        f"Play music: {prefix}vcmusic <song or URL>",
    ]
    text_msg = (
        f"[VC] Joined Voice Channel <#{snap['channel_id']}> "
        f"(DAVE v{snap['dave_version']} | {snap['mode']}).\n"
        f"Run {prefix}vcmusic <song or URL> or {prefix}mplay <song> to stream audio."
    )
    return lines, "VOICE CHANNEL CONNECTED", text_msg


def handle_vc_leave(bot, token, channel_id, args, state, guild_id=None):
    left = VOICE_MANAGER.leave_vc(token, guild_id=guild_id)
    if left:
        return ["Disconnected from Voice Channel."], "VC DISCONNECTED", "[MUTE] Left Voice Channel."
    return ["Not connected to any active Voice Channel."], "VC STATUS", "[i] Not currently connected to a Voice Channel."
