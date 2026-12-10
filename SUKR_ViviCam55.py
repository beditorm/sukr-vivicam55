#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-2.0-or-later
# @desc: Download photos and video clips (as MP4) from a Vivitar ViviCam 55 (Mars MR97310) and use it as a live webcam (macOS, Linux).
"""
SUKR_ViviCam55.py  (version 31)
----------------------------------------
Terminal tool for the Vivitar ViviCam 55 (Mars MR97310 chip, USB ID 093a:010f).

Run it without options for a simple menu, or with gphoto2-style options:

    python3 SUKR_ViviCam55.py                  # interactive menu
    python3 SUKR_ViviCam55.py --auto-detect    # is the camera connected?
    python3 SUKR_ViviCam55.py --summary        # number of photos
    python3 SUKR_ViviCam55.py --list-files
    python3 SUKR_ViviCam55.py --get-all-files  # download everything
    python3 SUKR_ViviCam55.py --clip-video     # make an MP4 from a clip
    python3 SUKR_ViviCam55.py --clip-video --clip 2 --fps 10
    python3 SUKR_ViviCam55.py --clip-video --clip all   # one MP4 per clip
    python3 SUKR_ViviCam55.py --decode FILE.raw [FILE.raw ...]
    python3 SUKR_ViviCam55.py --webcam         # live preview in the browser (macOS, Linux)
    python3 SUKR_ViviCam55.py --check          # what this computer has / is missing
    python3 SUKR_ViviCam55.py --help           # all options

Requirements: Python 3. Everything else is set up by the tool on first run
(it asks before installing anything):
  macOS   : nothing else. The two small macOS helpers (USB through IOKit, H.264
            recorder) are built into this file; if they cannot be used, they are
            compiled with the Xcode command line tools. libusb/gphoto2 are never
            used on macOS: they make it crash with this camera (kernel panic).
  Windows : pyusb + libusb-package (pip) and ffmpeg (winget); the camera must
            use the WinUSB driver, installed once with Zadig (the tool explains).
  Linux   : python3-usb, ffmpeg, libv4l-0 (apt); the tool restarts itself with sudo
            (the webcam uses the kernel driver gspca_mr97310a + libv4l2; the
            tool loads the driver and switches between photo and webcam mode)

Protocol based on libgphoto2's "mars" camlib (Theodore Kilgore, LGPL) and the
Linux kernel's gspca mr97310a driver, with fixes for this camera:
  - its idle packets (last status byte repeated) are recognised;
  - wait loops are bounded and every read has a timeout (no hangs);
  - photos are aligned on their signature (stale data is ignored);
  - the colour mosaic is BGGR (libgphoto2 assumes RGGB: red/blue swapped).

Video clips (version 7): the camera stores a clip as a run of consecutive
entries in its photo table. --list-files shows the 8 table bytes of every
entry and the clips it recognises; --clip-video downloads the frames of a
clip, decodes them with the current colour settings and writes an H.264 MP4
(macOS encoder, or ffmpeg).

Webcam controls (version 19): shutter speeds are the real ones (1/15 s to 1/2.5 s,
set by the sensor clock divider); every sensor change is sent three times,
because the camera ignores about one write in four while streaming; sliders
apply while they move.

Webcam image (version 20): frames cut short by the USB bandwidth (high ISO) are
completed with the previous frame instead of black.

Easy setup (version 21): Linux restarts itself with sudo and
installs missing packages (apt), Windows installs pyusb/libusb/ffmpeg (pip/winget),
and the macOS helpers ship prebuilt (MAC_PREBUILT, made with --build-mac-helpers).
--check (version 23) lists what the computer has and what is missing, with the
command to install it; the menu shows a one-line reminder when something is missing.
ffmpeg (version 24) is required on every system and makes all MP4 videos (the macOS
encoder is only a backup); the tool offers to install it (brew / apt / winget).
Linux photos (version 25): before talking to the camera, the tool stops everything
that grabs it on plug-in (gvfs/gphoto2 automount, kernel webcam driver).
Linux webcam controls (version 26): the kernel driver only sends a setting to the
camera while it streams and only when the value changes, and the camera ignores
some writes. Settings are now applied once frames arrive, and each one is sent
as "value-1, value" so that every repeat really reaches the sensor.
Linux photos (version 31), found on a real camera: when the camera is plugged in,
Linux loads its webcam driver (gspca_mr97310a), which starts the camera in webcam
mode; in that mode it still answers but sends no photo data, until its power is
really cut (switch off/on, or batteries out a few seconds). So the tool keeps that
driver from loading by itself (/etc/modprobe.d/sukr-vivicam55.conf); the webcam
mode loads it when needed.

Licence: GNU GPL version 2 or (at your option) any later version.
Vibe-coded by brucemangeard.com. Parts are ports of free software:
  - libgphoto2 "mars" camlib (photo protocol, photo table, mars_decompress,
    mars_white_balance): (C) 2004-2008 Theodore Kilgore, Amauri Magagna - LGPL-2.1+
  - Linux kernel gspca mr97310a driver and pac_common.h (webcam start sequence,
    sensor registers, exposure/gain, frame marker): (C) 2008-2009 Kyle Guinn,
    Theodore Kilgore, Hans de Goede, Thomas Kaiser, Michel Xhaard - GPL-2.0+
  - libv4l mr97310a decoder (webcam frame decoding in the macOS helper):
    (C) 2004-2009 Theodore Kilgore - LGPL-2.1+
"""

__version__ = "31"

import os
import sys
import time
import json
import shlex
import datetime
import ctypes
import subprocess

# Run with sudo on Linux: keep using the real user's home (settings, log, default
# folders) and give the files we create back to that user.
REAL_UID = REAL_GID = None
if sys.platform.startswith("linux") and hasattr(os, "geteuid") and os.geteuid() == 0:
    _sudo_user = os.environ.get("SUDO_USER")
    if _sudo_user and _sudo_user != "root":
        try:
            import pwd
            _pw = pwd.getpwnam(_sudo_user)
            os.environ["HOME"] = _pw.pw_dir
            REAL_UID, REAL_GID = _pw.pw_uid, _pw.pw_gid
        except (KeyError, ImportError):
            pass


def fix_owner(*paths):
    """Under sudo, give created files/folders back to the real user (best effort)."""
    if REAL_UID is None:
        return
    for path in paths:
        if not path or not os.path.exists(path):
            continue
        todo = [path]
        if os.path.isdir(path):
            for root, dirs, files in os.walk(path):
                todo += [os.path.join(root, n) for n in dirs + files]
        for f in todo:
            try:
                if os.stat(f).st_uid == 0:
                    os.chown(f, REAL_UID, REAL_GID)
            except OSError:
                pass   # FAT/exFAT/NTFS disks have no owners


def ask_save_path(default_path, what="file"):
    """Native "Save as" window (macOS: Finder dialog, Linux: zenity/kdialog).
    Returns the chosen path, "" if cancelled, None if no dialog is available."""
    folder, name = os.path.split(default_path)
    if sys.platform == "darwin":
        folder = folder if os.path.isdir(folder) else os.path.expanduser("~")
        esc = lambda t: t.replace("\\", "\\\\").replace('"', '\\"')
        script = [
            "activate",
            f'set f to choose file name with prompt "Save the ViviCam 55 {what} as:" '
            f'default name "{esc(name)}" default location (POSIX file "{esc(folder)}")',
            "POSIX path of f",
        ]
        cmd = ["osascript"]
        for line in script:
            cmd += ["-e", line]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True)
        except OSError:
            return None
        if res.returncode != 0:
            return "" if "-128" in res.stderr else None
        return res.stdout.strip() or ""
    if sys.platform.startswith("linux"):
        import shutil
        for tool in ("zenity", "kdialog"):
            if not shutil.which(tool):
                continue
            if tool == "zenity":
                cmd = ["zenity", "--file-selection", "--save", f"--title=Save the ViviCam 55 {what}",
                       f"--filename={default_path}"]
            else:
                cmd = ["kdialog", "--getsavefilename", default_path]
            res = run_as_user(cmd, capture=True, timeout=None)
            if res is None:
                continue
            rc, out = res
            return out.strip() if rc == 0 else ""
    return None


def run_as_user(cmd, wait=True, capture=False, timeout=15):
    """Run a command as the real (non-root) user, with their desktop session."""
    env_cmd = cmd
    if REAL_UID is not None:
        uid = REAL_UID
        env = [f"XDG_RUNTIME_DIR=/run/user/{uid}", f"DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{uid}/bus"]
        for k in ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY"):
            if os.environ.get(k):
                env.append(f"{k}={os.environ[k]}")
        env_cmd = ["sudo", "-u", os.environ.get("SUDO_USER", ""), "env"] + env + cmd
    try:
        if capture:
            res = subprocess.run(env_cmd, capture_output=True, text=True, timeout=timeout)
            return res.returncode, res.stdout
        if wait:
            return subprocess.run(env_cmd, capture_output=True, text=True, timeout=timeout).returncode
        subprocess.Popen(env_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return 0
    except (OSError, subprocess.TimeoutExpired):
        return None if capture else -1

try:
    import usb.core
    import usb.util
except ImportError:
    usb = None  # not needed on macOS (IOKit) nor for --decode


class USBErr(Exception):
    """USB error raised by the IOKit backend."""


class USBTimeout(USBErr):
    """USB timeout raised by the IOKit backend."""


USB_ERRORS = (USBErr,) + ((usb.core.USBError,) if usb else ())
USB_TIMEOUTS = (USBTimeout,) + ((usb.core.USBTimeoutError,) if usb else ())

BANNER = r"""
 _____ _   _ _   ________   _   _ _       _ _____                   _____ _____
/  ___| | | | | / /| ___ \ | | | (_)     (_)  __ \                 |  ___|  ___|
\ `--.| | | | |/ / | |_/ / | | | |___   ___| /  \/ __ _ _ __ ___   |___ \|___ \
 `--. \ | | |    \ |    /  | | | | \ \ / / | |    / _` | '_ ` _ \      \ \   \ \
/\__/ / |_| | |\  \| |\ \  \ \_/ / |\ V /| | \__/\ (_| | | | | | | /\__/ /\__/ /
\____/ \___/\_| \_/\_| \_|  \___/|_| \_/ |_|\____/\__,_|_| |_| |_| \____/\____/

Vibe-coded by brucemangeard.com
--"""

VENDOR_ID = 0x093A
PRODUCT_ID = 0x010F

EP_OUT = 0x04      # commands
EP_IN_CMD = 0x83   # command responses (16 bytes)
EP_IN_DATA = 0x82  # data (config, photos)

INIT = 0xB5
GET_DATA = 0x0F

CMD_TIMEOUT_MS = 1000
DATA_TIMEOUT_MS = 5000
MAX_READY_TRIES = 100
MAX_SCAN_BYTES = 4 * 1024 * 1024  # how far to look for a signature

CONFIG_SIGNATURE = bytes([0xFF, 0x00, 0xFF, 0x00, 0xFF, 0x00, 0xFF])
PHOTO_SIGNATURE = bytes([0xFF, 0xFF, 0x00, 0xFF])
MARS_SLEEP_S = 0.010

_log = None
BACKEND = "iokit" if sys.platform == "darwin" else "libusb"  # see --backend


# --------------------------------------------------------------------- log

def log(msg="", quiet=True):
    """Write to the detailed log file (and to the screen if quiet=False)."""
    stamp = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
    line = f"[{stamp}] {msg}"
    if not quiet:
        print(line)
    if _log:
        _log.write(line + "\n")
        _log.flush()


def hexs(data, limit=16):
    data = bytes(data)
    s = " ".join(f"{b:02x}" for b in data[:limit])
    return s + (" ..." if len(data) > limit else "")


def is_idle(data):
    """The camera's "nothing new" packet: its last status byte repeated 16
    times (seen: a2 a2 a2..., a8 a8 a8..., b5 b5 b5...). A real response
    to 0x21 is one status byte followed by zeros."""
    return len(data) == 16 and data[0] != 0 and all(b == data[0] for b in data)


def counts_str(counts):
    return ", ".join(f"{k:02x} x{v}" for k, v in sorted(counts.items())) or "none"


# ----------------------------------------------------------------- USB layer

class CameraError(Exception):
    pass


class Mars:
    def __init__(self, dev):
        self.dev = dev

    def write(self, data):
        data = bytes(data)
        try:
            self.dev.write(EP_OUT, data, timeout=CMD_TIMEOUT_MS)
            log(f"  -> {hexs(data)}", quiet=True)
        except USB_ERRORS as e:
            raise CameraError(f"could not send {hexs(data)}: {e}")

    def read_cmd(self, max_filler=20, skip_idle=True):
        """Read a 16-byte response on the response endpoint (0x83).
        When it has nothing new to say, the camera answers with an "idle"
        packet (one byte repeated 16 times): those are skipped, unless
        skip_idle is False (the 0x19 confirmation itself looks like that)."""
        if not skip_idle:
            max_filler = 0
        skipped = 0
        while True:
            try:
                data = bytes(self.dev.read(EP_IN_CMD, 16, timeout=CMD_TIMEOUT_MS))
            except USB_TIMEOUTS:
                log("  <- (no response)", quiet=True)
                return None
            except USB_ERRORS as e:
                raise CameraError(f"could not read a response: {e}")
            if is_idle(data) and skipped < max_filler:
                skipped += 1
                continue
            log(f"  <- {hexs(data)}" + (f"  ({skipped} idle packet(s) skipped)" if skipped else ""),
                quiet=True)
            return data

    def m_read(self):
        """Command 0x21: ask for status / confirmation."""
        self.write([0x21])
        return self.read_cmd()

    def m_command(self, cmd):
        self.write(cmd)
        return self.m_read()

    def stop_stream(self):
        """Webcam stream stop (stream_stop in the kernel driver: 01 00)."""
        self.write([0x01, 0x00])
        time.sleep(0.05)

    def drain(self, max_seconds=3.0):
        """Flush pending responses on 0x83 until the camera is idle (it answers
        with an all-0xa2 packet), silent, or max_seconds have passed.
        Returns True if real responses were still coming when we gave up."""
        n = 0
        seen = {}
        t0 = time.time()
        idle = False
        while time.time() - t0 < max_seconds:
            try:
                data = bytes(self.dev.read(EP_IN_CMD, 16, timeout=200))
            except USB_ERRORS:
                idle = True
                break
            if is_idle(data):
                idle = True
                break
            n += 1
            if data:
                seen[data[0]] = seen.get(data[0], 0) + 1
        if n:
            log(f"Flushed {n} stale response(s) (first bytes: {counts_str(seen)})")
        log("Camera is idle." if idle else "The camera is STILL sending real responses!")
        return not idle

    def drain_data(self, max_seconds=0.5):
        """Briefly flush stale data on 0x82 (time-limited: on this camera the
        data endpoint can stream for a very long time)."""
        total = 0
        first = None
        t0 = time.time()
        while time.time() - t0 < max_seconds:
            try:
                chunk = bytes(self.dev.read(EP_IN_DATA, 0x2000, timeout=100))
            except USB_ERRORS:
                break
            if not chunk:
                break
            if first is None:
                first = chunk[:16]
            total += len(chunk)
        if total:
            log(f"  Flushed {total} bytes of stale data (starting with {hexs(first)})", quiet=True)

    def routine(self, info, param, n):
        """Equivalent of mars_routine(): move the camera's memory pointer to
        entry n of the table (or 0 for the config) and prepare a download."""
        def addr(i):
            return [0x19, info[8 * n + i] if info else 0x00]

        self.m_read()
        self.m_command([0x19, 0x51])
        self.m_command([0x19, param])
        self.m_command(addr(1))

        self.write(addr(2))
        # gphoto2 waits here *forever* for 0x0a. This camera usually answers
        # 0x02 instead, yet the download works fine afterwards - so we only
        # poll a bounded number of times, without logging every poll.
        ready = False
        seen = {}
        for _ in range(MAX_READY_TRIES):
            try:
                self.dev.write(EP_OUT, b"\x21", timeout=CMD_TIMEOUT_MS)
                r = bytes(self.dev.read(EP_IN_CMD, 16, timeout=CMD_TIMEOUT_MS))
            except USB_ERRORS:
                seen[-1] = seen.get(-1, 0) + 1
                break
            if is_idle(r):
                continue
            seen[r[0]] = seen.get(r[0], 0) + 1
            if r[0] == 0x0A:
                ready = True
                break
        no_resp = seen.pop(-1, 0)
        log(f"  ready poll: {'ready (0x0a)' if ready else 'no 0x0a'} - responses: {counts_str(seen)}"
            + (f", {no_resp} timeout(s)" if no_resp else ""), quiet=True)

        self.m_command(addr(3))
        self.m_command(addr(4))
        self.m_command(addr(5))
        self.m_command(addr(6))
        self.write([0x19])
        r = self.read_cmd(skip_idle=False)
        time.sleep(MARS_SLEEP_S)
        return r[0] if r else None

    def read_aligned(self, signature, size, max_scan=MAX_SCAN_BYTES):
        """Read from the data endpoint (0x82) until 'signature' shows up, then
        return the 'size' bytes starting at the signature.
        Whatever arrives before the signature (stale data, junk) is ignored.
        Returns (data, offset_of_signature, bytes_read); data is None if the
        signature was not found within max_scan bytes."""
        buf = bytearray()
        pos = -1
        searched = 0
        while True:
            if pos >= 0 and len(buf) - pos >= size:
                break
            if pos < 0 and len(buf) > max_scan:
                break
            try:
                chunk = bytes(self.dev.read(EP_IN_DATA, 0x2000, timeout=DATA_TIMEOUT_MS))
            except USB_TIMEOUTS:
                log(f"  data: timed out after {len(buf)} bytes")
                break
            except USB_ERRORS as e:
                raise CameraError(f"could not read data: {e}")
            if not chunk:
                break
            buf.extend(chunk)
            if pos < 0:
                pos = buf.find(signature, max(0, searched - len(signature)))
                searched = len(buf)
        if pos < 0:
            return None, -1, len(buf)
        data = bytes(buf[pos:pos + size])
        if len(data) < size:
            log(f"  warning: only {len(data)} of {size} bytes received after the signature")
            data += bytes(size - len(data))
        return data, pos, len(buf)

    def read_picture_data(self, info, signature, size, n):
        self.drain_data()
        status = self.routine(info, GET_DATA, n)
        log(f"  confirmation before download: "
            f"{'none' if status is None else f'0x{status:02x}'} (expected 0xa8)")
        data, pos, total = self.read_aligned(signature, size)
        if data is None:
            log(f"  signature {hexs(signature)} NOT found in {total} bytes")
        else:
            log(f"  signature found at offset {pos} ({total} bytes read)")
        return data

    def reset(self):
        try:
            self.write([0x19, 0x54])
        except CameraError:
            pass


# ---------------------------------------------------------------- photo table

def num_pics(info):
    for i in range(0x3FE):
        if 8 * i >= len(info) or info[8 * i] == 0xFF:
            return i
    return 0


def pic_data_size(info, n):
    return (info[8 * n + 6] << 16) | (info[8 * n + 5] << 8) | info[8 * n + 4]


def entry_bytes(info, n):
    """The 8 bytes of entry n of the photo table:
    0 = code: low nibble = resolution, bit 5 (0x20) = compressed,
        bit 6 (0x40) = frame of a video clip,
        bit 7 (0x80) = flips from one file (photo or clip) to the next;
    1-3 = memory address (sent to the camera by routine()),
    4-6 = data size (little endian), 7 = varies with every frame (not a frame rate)."""
    return bytes(info[8 * n:8 * n + 8])


CLIP_FLAG = 0x40     # code bit set on every frame of a clip
FILE_TOGGLE = 0x80   # code bit that alternates between consecutive files


def find_clips(info):
    """Find the video clips in the photo table.

    Every frame of a clip has bit 6 of its code set (photos never do). Bit 7
    alternates from one file to the next (photo, photo, clip, clip...), so two
    clips recorded one after the other are told apart by it.
    Checked on a ViviCam 55 table: photos 26 a6 26 88 08 88..., clip 1 = e6 x17,
    clip 2 = 66 x51. Returns a list of (first, last) entry indexes (0-based)."""
    n = num_pics(info)
    clips = []
    k = 0
    while k < n:
        code = info[8 * k]
        if not code & CLIP_FLAG:
            k += 1
            continue
        first = k
        while (k + 1 < n and info[8 * (k + 1)] & CLIP_FLAG
               and (info[8 * (k + 1)] & FILE_TOGGLE) == (code & FILE_TOGGLE)):
            k += 1
        clips.append((first, k))
        k += 1
    return clips


def clip_entries(info):
    """Set of table entries (0-based) that are frames of a video clip."""
    return {k for first, last in find_clips(info) for k in range(first, last + 1)}


def parse_frame_range(text, count):
    """'12-47' or '12' (1-based, as shown by --list-files) -> (first, last), 0-based."""
    text = text.strip()
    try:
        if "-" in text:
            a, b = text.split("-", 1)
            first, last = int(a), int(b)
        else:
            first = last = int(text)
    except ValueError:
        raise CameraError(f"Frames must look like 12-47, not '{text}'.")
    if not 1 <= first <= last <= count:
        raise CameraError(f"Frames {text}: the camera has entries 1 to {count}.")
    return first - 1, last - 1


# --------------------------------------------------------------- decompression

def _precalc_table():
    table = []
    for i in range(256):
        is_abs, val, length = 0, 0, 0
        if (i & 0x80) == 0:
            val, length = 0, 1
        elif (i & 0xE0) == 0xC0:
            val, length = -3, 3
        elif (i & 0xE0) == 0xA0:
            val, length = 3, 3
        elif (i & 0xF0) == 0x80:
            val, length = 8, 4
        elif (i & 0xF0) == 0x90:
            val, length = -8, 4
        elif (i & 0xF0) == 0xF0:
            val, length = -20, 4
        elif (i & 0xF8) == 0xE0:
            val, length = 20, 5
        elif (i & 0xF8) == 0xE8:
            is_abs, length = 1, 5
        table.append((is_abs, val, length))
    return table


def mars_decompress(inp, w, h):
    """Direct port of mars_decompress() (libgphoto2)."""
    table = _precalc_table()
    inp = bytes(inp) + b"\x00\x00"
    out = bytearray(w * h)
    o = 0
    bitpos = 0
    lp = tp = tlp = trp = 0

    def get_code(bp):
        a = bp >> 3
        s = bp & 7
        return ((inp[a] << s) | (inp[a + 1] >> (8 - s))) & 0xFF

    for row in range(h):
        col = 0
        if row < 2:
            out[o] = get_code(bitpos); bitpos += 8; o += 1
            out[o] = get_code(bitpos); bitpos += 8; o += 1
            col += 2
        while col < w:
            if (bitpos >> 3) + 1 >= len(inp):
                return bytes(out)  # truncated data
            code = get_code(bitpos)
            is_abs, val, length = table[code]
            bitpos += length
            if is_abs:
                code = get_code(bitpos)
                val = code & 0xF8
                bitpos += 5
            else:
                lp = out[o - 2]
                if row > 1:
                    if col > 1:
                        tlp = out[o - 2 * w - 2]
                    tp = out[o - 2 * w]
                    if col < w - 2:
                        trp = out[o - 2 * w + 2]
                if row < 2:
                    val += lp
                elif col < 2:
                    val += (tp + trp) // 2
                elif col > w - 3:
                    val += (tp + lp + tlp + 1) // 3
                else:
                    tlp >>= 1
                    trp >>= 1
                    val += (lp + tp + tlp + trp + 1) // 3
            out[o] = 0 if val < 0 else (255 if val > 255 else val)
            o += 1
            col += 1
    return bytes(out)


# ------------------------------------------------------------ colour (Bayer)

# Position of the red and blue pixels in each 2x2 cell (row, col).
# The ViviCam 55 is BGGR: checked on a photo of SMPTE colour bars
# (libgphoto2 uses RGGB, which swaps red and blue on this camera).
BAYER_PATTERNS = {
    "RGGB": ((0, 0), (1, 1)),
    "BGGR": ((1, 1), (0, 0)),
    "GRBG": ((0, 1), (1, 0)),
    "GBRG": ((1, 0), (0, 1)),
}
DEFAULT_BAYER = "BGGR"
# "UNTOUCHED" = the colours of the very first photos: libgphoto2's own processing
# (RGGB mosaic + libgphoto2 gamma/white balance), before any colour fix.
UNTOUCHED = "UNTOUCHED"
MOSAIC_CHOICES = sorted(BAYER_PATTERNS) + [UNTOUCHED]


def demosaic(bayer, w, h, pattern=DEFAULT_BAYER):
    """Simple bilinear interpolation of a Bayer mosaic to RGB."""
    (ry, rx), (by, bx) = BAYER_PATTERNS[pattern]

    def px(y, x):
        if y < 0: y = -y
        if y >= h: y = 2 * h - 2 - y
        if x < 0: x = -x
        if x >= w: x = 2 * w - 2 - x
        return bayer[y * w + x]

    rgb = bytearray(w * h * 3)
    i = 0
    for y in range(h):
        yp = y & 1
        red_row = (yp == ry)          # this row holds red pixels
        for x in range(w):
            xp = x & 1
            c = bayer[y * w + x]
            if yp == ry and xp == rx:       # red pixel
                r = c
                g = (px(y - 1, x) + px(y + 1, x) + px(y, x - 1) + px(y, x + 1)) >> 2
                b = (px(y - 1, x - 1) + px(y - 1, x + 1) + px(y + 1, x - 1) + px(y + 1, x + 1)) >> 2
            elif yp == by and xp == bx:     # blue pixel
                b = c
                g = (px(y - 1, x) + px(y + 1, x) + px(y, x - 1) + px(y, x + 1)) >> 2
                r = (px(y - 1, x - 1) + px(y - 1, x + 1) + px(y + 1, x - 1) + px(y + 1, x + 1)) >> 2
            else:                           # green pixel
                g = c
                horiz = (px(y, x - 1) + px(y, x + 1)) >> 1
                vert = (px(y - 1, x) + px(y + 1, x)) >> 1
                if red_row:
                    r, b = horiz, vert
                else:
                    r, b = vert, horiz
            rgb[i] = r; rgb[i + 1] = g; rgb[i + 2] = b
            i += 3
    return rgb


def gray_world_balance(rgb, percentile=99.5):
    """Automatic white balance: scale each channel so that their averages are
    equal (compensates the sensor's weak red), then stretch so that the
    brightest 0.5 % of values reach white."""
    chans = [bytes(rgb[c::3]) for c in range(3)]
    n = len(chans[0])
    if n == 0:
        return rgb
    hists = [[ch.count(bytes([v])) for v in range(256)] for ch in chans]
    means = [sum(v * cnt for v, cnt in enumerate(hst)) / n for hst in hists]
    target = sum(means) / 3.0
    gains = [target / m if m > 0 else 1.0 for m in means]

    # brightness value reached by 'percentile' % of all (balanced) samples
    pairs = sorted((v * gains[c], hists[c][v]) for c in range(3) for v in range(256) if hists[c][v])
    limit = 3 * n * percentile / 100.0
    acc, top = 0, 255.0
    for val, cnt in pairs:
        acc += cnt
        if acc >= limit:
            top = val
            break
    scale = 255.0 / top if top > 0 else 1.0

    out = bytearray(len(rgb))
    for c in range(3):
        table = bytes(min(255, int(v * gains[c] * scale + 0.5)) for v in range(256))
        out[c::3] = chans[c].translate(table)
    return out


def gamma_correct(rgb, g):
    table = bytes(int(255 * ((x / 255.0) ** g)) for x in range(256))
    return bytearray(rgb.translate(table))


def _tdiv(a, b):
    """Integer division truncated toward zero, like C."""
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b > 0) else -q


def white_balance(data, size, saturation, image_gamma):
    """Port of mars_white_balance() (libgphoto2)."""
    def histograms():
        hr, hg, hb = [0] * 256, [0] * 256, [0] * 256
        for x in range(0, size * 3, 3):
            hr[data[x]] += 1; hg[data[x + 1]] += 1; hb[data[x + 2]] += 1
        return hr, hg, hb

    hr, hg, hb = histograms()
    x = 1
    for d in range(48, 208):
        x += hr[d] + hg[d] + hb[d]
    new_gamma = ((x * 1.5) / (size * 3)) ** 0.5
    saturation = saturation * new_gamma * new_gamma

    # bright dots
    mx = size // 200
    hr, hg, hb = histograms()

    def bright(hist):
        v, acc = 0xFE, 0
        while v > 32 and acc < mx:
            acc += hist[v]; v -= 1
        return v
    r, g, b = bright(hr), bright(hg), bright(hb)
    rf, gf, bf = 0xFD / r, 0xFD / g, 0xFD / b
    mf = max(rf, gf, bf)
    if mf >= 2.5:
        rf, gf, bf = rf / mf * 2.5, gf / mf * 2.5, bf / mf * 2.5
    if mf <= 2.5:
        for x in range(0, size * 3, 3):
            data[x] = min(0xFF, int((data[x] << 8) * rf) >> 8)
            data[x + 1] = min(0xFF, int((data[x + 1] << 8) * gf) >> 8)
            data[x + 2] = min(0xFF, int((data[x + 2] << 8) * bf) >> 8)

    # dark dots
    hr, hg, hb = histograms()

    def dark(hist):
        v, acc = 0, 0
        while v < 96 and acc < mx:
            acc += hist[v]; v += 1
        return v
    r, g, b = dark(hr), dark(hg), dark(hb)
    rf, gf, bf = 0xFE / (0xFF - r), 0xFE / (0xFF - g), 0xFE / (0xFF - b)
    mf = max(rf, gf, bf)
    if mf >= 1.15:
        rf, gf, bf = rf / mf * 1.15, gf / mf * 1.15, bf / mf * 1.15
    for x in range(0, size * 3, 3):
        for k, f in ((0, rf), (1, gf), (2, bf)):
            d = int(0xFF08 - (((0xFF - data[x + k]) << 8) * f)) >> 8
            data[x + k] = d if d > 0 else 0

    # colour enhance
    if saturation > 0.0:
        for x in range(0, size * 3, 3):
            vals = [data[x], data[x + 1], data[x + 2]]
            d = int((vals[0] + vals[1] + vals[2]) / 3.0)
            for k in range(3):
                v = vals[k]
                if v > d:
                    v = v + int(_tdiv((v - d) * (0xFF - v), (0x100 - d)) * saturation)
                else:
                    v = v + int(_tdiv((v - d) * (0xFF - d), (0x100 - v)) * saturation)
                data[x + k] = 0 if v < 0 else (255 if v > 255 else v)
    return data


def write_ppm(path, rgb, w, h):
    with open(path, "wb") as f:
        f.write(f"P6\n# CREATOR: vivicam_get.py (libgphoto2 Mars protocol)\n{w} {h}\n255\n".encode())
        f.write(bytes(rgb))


def write_png(path, rgb, w, h):
    """Write an RGB image as PNG using only the standard library."""
    import struct
    import zlib

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    rows = bytearray()
    stride = w * 3
    for y in range(h):
        rows.append(0)  # filter type: none
        rows.extend(rgb[y * stride:(y + 1) * stride])
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n")
        f.write(chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)))
        f.write(chunk(b"IDAT", zlib.compress(bytes(rows), 6)))
        f.write(chunk(b"IEND", b""))


def photo_bayer(data, w, h, compressed):
    """Sensor values (one byte per pixel, Bayer mosaic) of a photo."""
    if compressed:
        return mars_decompress(data[12:], w, h)
    return data[12:12 + w * h]


# sRGB (D65) XYZ -> RGB matrix: the ViviCam's colour filters are treated as sRGB-like.
DNG_COLOR_MATRIX = (3.2406, -1.5372, -0.4986,
                    -0.9689, 1.8758, 0.0415,
                    0.0557, -0.2040, 1.0570)


def write_dng(path, bayer, w, h, pattern=DEFAULT_BAYER):
    """Write the sensor data as a DNG (Adobe's open RAW format), so that Lightroom,
    Camera Raw, darktable, RawTherapee or Preview do the colour conversion."""
    import struct
    if pattern not in BAYER_PATTERNS:
        pattern = DEFAULT_BAYER
    (ry, rx), (by, bx) = BAYER_PATTERNS[pattern]
    cfa = [1, 1, 1, 1]                       # 0 = red, 1 = green, 2 = blue
    cfa[ry * 2 + rx] = 0
    cfa[by * 2 + bx] = 2
    # As-shot white balance: gray-world estimate on the mosaic.
    sums, counts = [0, 0, 0], [0, 0, 0]
    for y in range(0, h, 2):
        for x in range(0, w, 2):
            for dy in (0, 1):
                for dx in (0, 1):
                    c = cfa[dy * 2 + dx]
                    sums[c] += bayer[(y + dy) * w + x + dx]
                    counts[c] += 1
    mean = [max(1.0, sums[i] / max(1, counts[i])) for i in range(3)]
    neutral = [min(4.0, max(0.25, mean[0] / mean[1])), 1.0, min(4.0, max(0.25, mean[2] / mean[1]))]

    pixels = struct.pack(f"<{w * h}H", *bayer[:w * h])
    model = b"Vivitar ViviCam 55\0"
    software = f"SUKR_ViviCam55 v{__version__}\0".encode()

    def rational(v, den=10000):
        return (int(round(v * den)), den)

    # (tag, type, values) ; types: 1 BYTE, 2 ASCII, 3 SHORT, 4 LONG, 5 RATIONAL, 10 SRATIONAL
    entries = [
        (254, 4, [0]),                       # NewSubFileType: main image
        (256, 4, [w]), (257, 4, [h]),
        (258, 3, [16]),                      # BitsPerSample
        (259, 3, [1]),                       # no compression
        (262, 3, [32803]),                   # CFA
        (271, 2, b"Vivitar\0"), (272, 2, model),
        (273, 4, [0]),                       # StripOffsets (patched below)
        (274, 3, [1]),                       # Orientation
        (277, 3, [1]),                       # SamplesPerPixel
        (278, 4, [h]),                       # RowsPerStrip
        (279, 4, [len(pixels)]),             # StripByteCounts
        (284, 3, [1]),                       # PlanarConfiguration
        (305, 2, software),
        (33421, 3, [2, 2]),                  # CFARepeatPatternDim
        (33422, 1, cfa),                     # CFAPattern
        (50706, 1, [1, 4, 0, 0]),            # DNGVersion
        (50707, 1, [1, 1, 0, 0]),            # DNGBackwardVersion
        (50708, 2, model),                   # UniqueCameraModel
        (50710, 1, [0, 1, 2]),               # CFAPlaneColor
        (50711, 3, [1]),                     # CFALayout: rectangular
        (50714, 4, [0]),                     # BlackLevel
        (50717, 4, [255]),                   # WhiteLevel (8-bit sensor data)
        (50721, 10, [rational(v) for v in DNG_COLOR_MATRIX]),   # ColorMatrix1
        (50728, 5, [rational(v) for v in neutral]),             # AsShotNeutral
        (50778, 3, [21]),                    # CalibrationIlluminant1: D65
    ]
    entries.sort(key=lambda e: e[0])
    fmt = {1: "B", 2: "s", 3: "H", 4: "I", 5: "II", 10: "ii"}
    size_of = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 10: 8}

    ifd_offset = 8
    ifd_size = 2 + 12 * len(entries) + 4
    extra_offset = ifd_offset + ifd_size
    extra = bytearray()
    blobs = []
    for tag, typ, vals in entries:
        count = len(vals)
        if typ == 2:
            raw = bytes(vals)
        elif typ in (5, 10):
            raw = b"".join(struct.pack("<" + fmt[typ], *v) for v in vals)
        else:
            raw = struct.pack(f"<{count}{fmt[typ]}", *vals)
        blobs.append((tag, typ, count, raw))
        if len(raw) > 4:
            extra += raw + (b"\0" if len(raw) % 2 else b"")
    strip_offset = extra_offset + len(extra)

    out = bytearray(b"II*\0" + struct.pack("<I", ifd_offset))
    out += struct.pack("<H", len(blobs))
    pos = extra_offset
    for tag, typ, count, raw in blobs:
        if tag == 273:
            raw = struct.pack("<I", strip_offset)
        if len(raw) <= 4:
            out += struct.pack("<HHI", tag, typ, count) + raw.ljust(4, b"\0")
        else:
            out += struct.pack("<HHII", tag, typ, count, pos)
            pos += len(raw) + (len(raw) % 2)
    out += struct.pack("<I", 0)              # no next IFD
    out += extra
    assert len(out) == strip_offset
    out += pixels
    with open(path, "wb") as f:
        f.write(out)


def render(data, w, h, compressed, bayer_pattern=DEFAULT_BAYER, wb="gray"):
    """Turn photo data (starting at its 12-byte header) into RGB."""
    if bayer_pattern == UNTOUCHED:
        bayer_pattern, wb = "RGGB", "gphoto"
    bayer = photo_bayer(data, w, h, compressed)
    rgb = demosaic(bayer, w, h, bayer_pattern)
    if wb == "gphoto":
        gamma_factor = max(0.60, (data[7] / 100.0) ** 0.5)
        rgb = gamma_correct(rgb, gamma_factor)
        rgb = white_balance(rgb, w * h, 1.4, gamma_factor)
    elif wb == "gray":
        rgb = gray_world_balance(rgb)
    return rgb


SIZES = {0: (176, 144), 2: (352, 288), 6: (320, 240), 8: (640, 480)}


def decode_raw_file(path, bayer_pattern, wb, make_dng=False):
    """Re-process a saved .raw file (no camera needed)."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != PHOTO_SIGNATURE:
        print(f"{path}: does not start with the photo signature, skipping.")
        return
    # Uncompressed photos: the size tells the resolution directly.
    by_length = [wh for wh in SIZES.values() if len(data) == 12 + wh[0] * wh[1]]
    if by_length:
        (w, h), compressed = by_length[0], False
    else:
        w, h = SIZES.get(data[6] & 0x0F, (640, 480))
        compressed = len(data) < 12 + w * h
    rgb = render(data, w, h, compressed, bayer_pattern, wb)
    if bayer_pattern == UNTOUCHED:
        suffix = "_UNTOUCHED"
    elif (bayer_pattern, wb) != (DEFAULT_BAYER, "gray"):
        suffix = f"_{bayer_pattern}_{wb}"
    else:
        suffix = ""
    out = os.path.splitext(path)[0] + suffix + ".png"
    write_png(out, rgb, w, h)
    fix_owner(out)
    print(f"{path} -> {out} ({w}x{h}, {'compressed' if compressed else 'uncompressed'})")
    if make_dng:
        dng = os.path.splitext(path)[0] + ".dng"
        write_dng(dng, photo_bayer(data, w, h, compressed), w, h, bayer_pattern)
        fix_owner(dng)
        print(f"{path} -> {dng}")


# ------------------------------------------------------------------ settings

CONFIG_PATH = os.path.join(os.path.expanduser("~"), ".sukr_vivicam55.json")
LOG_PATH = os.path.join(os.path.expanduser("~"), ".sukr_vivicam55.log")

DEFAULT_SETTINGS = {
    "output_folder": os.path.join(os.path.expanduser("~"), "Pictures", "ViviCam55"),
    "bayer": DEFAULT_BAYER,
    "white_balance": "gray",
    "keep_raw": True,
    "keep_dng": True,
    "webcam_mirror": True,
    "webcam_exposure": 1000,
    "webcam_gain": 25,
    "webcam_wb_kelvin": 6500,     # manual white balance (colour temperature of the light)
    "webcam_tint": 0,             # green (-) / magenta (+) correction, -100..100
    "webcam_ask_save": True,      # open a "Save as" window for webcam photos/videos
    "webcam_save_folder": "",     # last folder chosen in that window
}


def load_settings():
    settings = dict(DEFAULT_SETTINGS)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            saved = json.load(f)
        settings.update({k: v for k, v in saved.items() if k in DEFAULT_SETTINGS})
    except (OSError, ValueError):
        pass
    if settings["bayer"] not in MOSAIC_CHOICES:
        settings["bayer"] = DEFAULT_BAYER
    if settings["white_balance"] not in ("gray", "gphoto", "none"):
        settings["white_balance"] = "gray"
    return settings


def save_settings(settings):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)
        fix_owner(CONFIG_PATH)
    except OSError as e:
        print(f"Could not save settings: {e}")


def open_log(verbose):
    """The detailed log goes to ~/.sukr_vivicam55.log (always writable)."""
    global _log
    try:
        _log = open(LOG_PATH, "w", encoding="utf-8")
        fix_owner(LOG_PATH)
    except OSError:
        _log = None


# ----------------------------------------------------------- macOS backend

IOKIT_HELPER_VERSION = "6"
IOKIT_HELPER_SOURCE = r'''/* SUKR_ViviCam55 - IOKit USB helper for macOS (version 6: + webcam, last-frame access, manual white balance,
 * cut-short frames completed with the previous frame).
 * Talks to the camera without libusb: non-exclusive open, synchronous
 * transfers only. libusb's exclusive open makes macOS 27 crash
 * (IOUSBHostFamily kernel panic) with this camera.
 * Built automatically by SUKR_ViviCam55 with:
 *   clang -dynamiclib -O2 -o libvivicam_iokit.dylib this.c -framework IOKit -framework CoreFoundation
 *         -framework CoreGraphics -framework ImageIO
 */
#include <string.h>
#include <stdlib.h>
#include <pthread.h>
#include <CoreGraphics/CoreGraphics.h>
#include <ImageIO/ImageIO.h>
#include <CoreFoundation/CoreFoundation.h>
#include <IOKit/IOKitLib.h>
#include <IOKit/IOCFPlugIn.h>
#include <IOKit/usb/IOUSBLib.h>

static IOUSBDeviceInterface **g_dev = NULL;
static IOUSBInterfaceInterface190 **g_intf = NULL;
static UInt8 g_pipe[32];          /* (IN ? 0x10 : 0) | endpoint number -> pipe ref */
static unsigned int g_last = 0;   /* last IOReturn error */

static io_service_t find_service(int vid, int pid)
{
    CFMutableDictionaryRef match = IOServiceMatching("IOUSBHostDevice");
    if (!match)
        return 0;
    CFNumberRef v = CFNumberCreate(kCFAllocatorDefault, kCFNumberIntType, &vid);
    CFNumberRef p = CFNumberCreate(kCFAllocatorDefault, kCFNumberIntType, &pid);
    CFDictionarySetValue(match, CFSTR("idVendor"), v);
    CFDictionarySetValue(match, CFSTR("idProduct"), p);
    CFRelease(v);
    CFRelease(p);
    return IOServiceGetMatchingService(kIOMainPortDefault, match); /* consumes match */
}

unsigned int vc_last_error(void) { return g_last; }

static void scan_pipes(void)
{
    memset(g_pipe, 0, sizeof g_pipe);
    UInt8 n = 0;
    (*g_intf)->GetNumEndpoints(g_intf, &n);
    for (UInt8 i = 1; i <= n; i++) {
        UInt8 dir = 0, num = 0, type = 0, interval = 0;
        UInt16 mps = 0;
        if ((*g_intf)->GetPipeProperties(g_intf, i, &dir, &num, &type, &mps, &interval) == kIOReturnSuccess)
            g_pipe[((dir == kUSBIn) ? 0x10 : 0) | (num & 0x0F)] = i;
    }
}

int vc_is_timeout(unsigned int kr)
{
    return kr == (unsigned int)kIOUSBTransactionTimeout || kr == (unsigned int)kIOReturnTimeout;
}

int vc_present(int vid, int pid)
{
    io_service_t s = find_service(vid, pid);
    if (!s)
        return 0;
    IOObjectRelease(s);
    return 1;
}

void vc_close(void)
{
    if (g_intf) {
        (*g_intf)->USBInterfaceClose(g_intf);
        (*g_intf)->Release(g_intf);
        g_intf = NULL;
    }
    if (g_dev) {
        (*g_dev)->USBDeviceClose(g_dev);
        (*g_dev)->Release(g_dev);
        g_dev = NULL;
    }
    memset(g_pipe, 0, sizeof g_pipe);
}

/* Returns 0 on success, a negative step number on failure (see vc_last_error). */
int vc_open(int vid, int pid)
{
    vc_close();
    g_last = 0;

    io_service_t service = find_service(vid, pid);
    if (!service)
        return -1;

    IOCFPlugInInterface **plugin = NULL;
    SInt32 score = 0;
    kern_return_t kr = IOCreatePlugInInterfaceForService(service, kIOUSBDeviceUserClientTypeID,
                                                         kIOCFPlugInInterfaceID, &plugin, &score);
    IOObjectRelease(service);
    if (kr != kIOReturnSuccess || !plugin) {
        g_last = kr;
        return -2;
    }
    HRESULT hr = (*plugin)->QueryInterface(plugin, CFUUIDGetUUIDBytes(kIOUSBDeviceInterfaceID),
                                           (LPVOID *)&g_dev);
    (*plugin)->Release(plugin);
    if (hr || !g_dev) {
        g_dev = NULL;
        g_last = (unsigned int)hr;
        return -2;
    }

    kr = (*g_dev)->USBDeviceOpen(g_dev);   /* NON-exclusive (libusb uses USBDeviceOpenSeize) */
    if (kr != kIOReturnSuccess) {
        g_last = kr;
        (*g_dev)->Release(g_dev);
        g_dev = NULL;
        return -3;
    }

    UInt8 cfg = 0;
    (*g_dev)->GetConfiguration(g_dev, &cfg);
    if (cfg == 0) {
        IOUSBConfigurationDescriptorPtr cdesc = NULL;
        kr = (*g_dev)->GetConfigurationDescriptorPtr(g_dev, 0, &cdesc);
        if (kr == kIOReturnSuccess && cdesc)
            kr = (*g_dev)->SetConfiguration(g_dev, cdesc->bConfigurationValue);
        if (kr != kIOReturnSuccess) {
            g_last = kr;
            vc_close();
            return -4;
        }
    }

    IOUSBFindInterfaceRequest req;
    req.bInterfaceClass = kIOUSBFindInterfaceDontCare;
    req.bInterfaceSubClass = kIOUSBFindInterfaceDontCare;
    req.bInterfaceProtocol = kIOUSBFindInterfaceDontCare;
    req.bAlternateSetting = kIOUSBFindInterfaceDontCare;
    io_iterator_t iter = 0;
    kr = (*g_dev)->CreateInterfaceIterator(g_dev, &req, &iter);
    io_service_t intfService = iter ? IOIteratorNext(iter) : 0;
    if (iter)
        IOObjectRelease(iter);
    if (!intfService) {
        g_last = kr;
        vc_close();
        return -5;
    }

    plugin = NULL;
    kr = IOCreatePlugInInterfaceForService(intfService, kIOUSBInterfaceUserClientTypeID,
                                           kIOCFPlugInInterfaceID, &plugin, &score);
    IOObjectRelease(intfService);
    if (kr != kIOReturnSuccess || !plugin) {
        g_last = kr;
        vc_close();
        return -6;
    }
    hr = (*plugin)->QueryInterface(plugin, CFUUIDGetUUIDBytes(kIOUSBInterfaceInterfaceID190),
                                   (LPVOID *)&g_intf);
    (*plugin)->Release(plugin);
    if (hr || !g_intf) {
        g_intf = NULL;
        g_last = (unsigned int)hr;
        vc_close();
        return -6;
    }

    kr = (*g_intf)->USBInterfaceOpen(g_intf);
    if (kr != kIOReturnSuccess) {
        g_last = kr;
        (*g_intf)->Release(g_intf);
        g_intf = NULL;
        vc_close();
        return -7;
    }

    scan_pipes();
    return 0;
}

static UInt8 pipe_for(int ep)
{
    return g_pipe[((ep & 0x80) ? 0x10 : 0) | (ep & 0x0F)];
}

static void recover(UInt8 p, IOReturn kr)
{
    if (vc_is_timeout((unsigned int)kr) || kr == kIOUSBPipeStalled) {
        if ((*g_intf)->ClearPipeStallBothEnds(g_intf, p) != kIOReturnSuccess)
            (*g_intf)->ClearPipeStall(g_intf, p);
    }
}

/* Returns the number of bytes written, or -1 (see vc_last_error). */
int vc_write(int ep, const unsigned char *buf, int len, int timeout_ms)
{
    if (!g_intf) {
        g_last = kIOReturnNotOpen;
        return -1;
    }
    UInt8 p = pipe_for(ep);
    if (!p) {
        g_last = kIOReturnBadArgument;
        return -1;
    }
    IOReturn kr = (*g_intf)->WritePipeTO(g_intf, p, (void *)buf, (UInt32)len,
                                         (UInt32)timeout_ms, (UInt32)timeout_ms);
    if (kr != kIOReturnSuccess) {
        g_last = kr;
        recover(p, kr);
        return -1;
    }
    return len;
}

/* Returns the number of bytes read, or -1 (see vc_last_error). */
int vc_read(int ep, unsigned char *buf, int len, int timeout_ms)
{
    if (!g_intf) {
        g_last = kIOReturnNotOpen;
        return -1;
    }
    UInt8 p = pipe_for(ep);
    if (!p) {
        g_last = kIOReturnBadArgument;
        return -1;
    }
    UInt32 size = (UInt32)len;
    IOReturn kr = (*g_intf)->ReadPipeTO(g_intf, p, buf, &size, (UInt32)timeout_ms, (UInt32)timeout_ms);
    if (kr != kIOReturnSuccess) {
        g_last = kr;
        recover(p, kr);
        return -1;
    }
    return (int)size;
}

/* ======================================================================
 * Webcam mode (version 3)
 * Same command sequence as the Linux kernel driver (gspca mr97310a, VGA
 * camera), isochronous capture on a background thread, frame assembly on
 * the 0xff 0xff 0x00 0xff 0x96 marker, decoding (MR97310A compression,
 * BGGR mosaic), automatic white balance and JPEG encoding.
 * ====================================================================== */

#define CAM_W 640
#define CAM_H 480
#define CAM_ALT 8
#define CAM_FPR 32                 /* USB frames (1 ms) per iso request */
#define CAM_NREQ 8                 /* iso requests in flight */
#define CAM_FRAME_MAX (CAM_W * CAM_H + 4096)

static pthread_mutex_t g_bulk_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t g_frame_lock = PTHREAD_MUTEX_INITIALIZER;

static int g_sensor_type = 1, g_lcd_stop = 0, g_adj_colors = 0;
static unsigned int g_sensor_id = 0;

/* ---- MR97310A commands (bulk OUT 4 / IN 3) ---- */

static int mr_write(const UInt8 *buf, int len)
{
    UInt8 tmp[32];
    memcpy(tmp, buf, len);
    IOReturn kr = (*g_intf)->WritePipeTO(g_intf, pipe_for(0x04), tmp, (UInt32)len, 500, 500);
    if (kr != kIOReturnSuccess) {
        g_last = kr;
        recover(pipe_for(0x04), kr);
        return -1;
    }
    return 0;
}

static int mr_read16(UInt8 *out)
{
    UInt32 size = 16;
    IOReturn kr = (*g_intf)->ReadPipeTO(g_intf, pipe_for(0x83), out, &size, 500, 500);
    if (kr != kIOReturnSuccess) {
        g_last = kr;
        recover(pipe_for(0x83), kr);
        return -1;
    }
    return (int)size;
}

static int mr_response16(UInt8 reg, UInt8 *out)
{
    if (mr_write(&reg, 1) < 0)
        return -1;
    return mr_read16(out);
}

static void mr_w2(UInt8 a, UInt8 b)
{
    UInt8 d[2] = {a, b};
    mr_write(d, 2);
}

static void zero_the_pointer(void)
{
    UInt8 r[16];
    mr_response16(0x21, r);
    mr_w2(0x19, 0x51);
    mr_response16(0x21, r);
    mr_w2(0x19, 0xba);
    mr_response16(0x21, r);
    mr_w2(0x19, 0x00);
    mr_response16(0x21, r);
    mr_w2(0x19, 0x00);
    UInt8 status = 0;
    for (int tries = 0; status != 0x0a && tries < 256; tries++) {
        if (mr_response16(0x21, r) < 0)
            break;
        status = r[0];
    }
    for (int i = 0; i < 4; i++) {
        mr_w2(0x19, 0x00);
        mr_response16(0x21, r);
    }
    UInt8 c = 0x19;
    mr_write(&c, 1);
    mr_read16(r);
}

static void sensor_write_reg(UInt8 reg, UInt8 flags, const UInt8 *data, int len)
{
    UInt8 buf[32];
    buf[0] = 0x1f;
    buf[1] = flags;
    buf[2] = reg;
    if (len > 0)
        memcpy(buf + 3, data, len);
    mr_write(buf, len + 3);
}

static void sensor_write1(UInt8 reg, UInt8 val)
{
    UInt8 one = 0x01;
    sensor_write_reg(reg, 0x00, &val, 1);
    sensor_write_reg(0x11, 0x00, &one, 1);
}

/* setbrightness(0) + setgain() + setexposure() of the Linux driver, VGA camera. */
static void set_controls(int expo, int gain)
{
    if (expo < 0) expo = 0;
    if (expo > 4095) expo = 4095;
    if (gain < 0) gain = 0;
    if (g_sensor_type == 0)
        return;                                  /* this sensor has no controls */
    if (g_sensor_type == 2) {
        int e = expo >> 3;
        if (gain > 0x7ff) gain = 0x7ff;
        sensor_write1(3, (UInt8)(e >> 8));
        sensor_write1(4, (UInt8)(e & 0xff));
        for (UInt8 reg = 0x0a; reg < 0x11; reg += 2) {
            sensor_write1(reg, (UInt8)(gain >> 8));
            sensor_write1(reg + 1, (UInt8)(gain & 0xff));
        }
        return;
    }
    if (gain > 31) gain = 31;
    sensor_write1(11, 0x01);                     /* brightness 0 */
    sensor_write1(12, 1);
    sensor_write1(0x10, (UInt8)gain);
    int clockdiv = (60 * expo + 7999) / 8000;
    if (clockdiv < 4) clockdiv = 4;              /* min clock divider 3, VGA minimum 4 */
    if (clockdiv > 255) clockdiv = 255;
    int exposure = (60 * 511 * expo) / (8000 * clockdiv);
    if (exposure > 511) exposure = 511;
    exposure = 511 - exposure;                   /* register is reversed */
    UInt8 e[2] = {(UInt8)(exposure & 0xff), (UInt8)(exposure >> 8)};
    sensor_write_reg(0x0e, 0x00, e, 2);
    sensor_write1(0x02, (UInt8)clockdiv);
}

static void start_vga_cam(void)
{
    UInt8 s[11] = {0x00, 0x0d, 0x01, 0x00, 0x00, 0x2b, 0x00, 0x00, 0x00, 0x50, 0xc0};
    if (g_sensor_type == 0) { s[5] = 0x00; s[10] = 0x91; }
    if (g_sensor_type == 2) { s[5] = 0x00; s[10] = 0x18; }
    s[3] = 0x50; s[4] = 0x78; s[6] = 0x04; s[8] = 0x03;     /* 640x480 */
    if (g_sensor_type == 2) { s[6] = 2; s[8] = 1; }
    if (g_lcd_stop) s[8] = 0x04;
    mr_write(s, 11);

    if (g_sensor_type == 0) {
        static const UInt8 a[] = {0x0c, 0x00, 0x04}, b[] = {0x01, 0xe4, 0x02, 0x84},
                           c[] = {0x00, 0x80, 0x00, 0x08}, d[] = {0x03, 0xa9, 0x80},
                           e[] = {0x30, 0x18, 0x10, 0x18}, z[] = {0};
        sensor_write_reg(0x01, 0, a, 3);
        sensor_write_reg(0x14, 0, b, 4);
        sensor_write_reg(0x20, 0, c, 4);
        sensor_write_reg(0x25, 0, d, 3);
        sensor_write_reg(0x30, 0, e, 4);
        sensor_write_reg(0x00, 0, z, 0);
    } else if (g_sensor_type == 1) {
        static const UInt8 adj[8] = {0x06, 0x59, 0x0c, 0x16, 0x00, 0x05, 0x01, 0x04};
        static const UInt8 noadj[8] = {0x06, 0x59, 0x0c, 0x16, 0x00, 0x07, 0x00, 0x01};
        static const UInt8 one[] = {0x01}, b[] = {0x00, 0x01, 0x00, 0x00, 0x01, 0x00, 0x0a},
                           d[] = {0x00, 0x63, 0x00, 0x70, 0x00, 0x00}, z[] = {0};
        sensor_write_reg(0x02, 0, g_adj_colors ? adj : noadj, 8);
        sensor_write_reg(0x11, 0x04, one, 1);
        sensor_write_reg(0x0a, 0x00, b, 7);
        sensor_write_reg(0x11, 0x04, one, 1);
        sensor_write_reg(0x12, 0x00, d, 6);
        sensor_write_reg(0x11, 0x04, one, 1);
        sensor_write_reg(0x00, 0x00, z, 0);      /* the driver also writes its table terminator */
    } else {
        static const UInt8 regs[][2] = {
            {0x01, 0x48}, {0x02, 0x22}, {0x05, 0x10}, {0x06, 0x00}, {0x07, 0x00}, {0x08, 0x00},
            {0x09, 0x00}, {0x12, 0x00}, {0x13, 0x04}, {0x14, 0x00}, {0x15, 0x06}, {0x16, 0x01},
            {0x17, 0xe2}, {0x18, 0x02}, {0x19, 0x82}, {0x1a, 0x00}, {0x1b, 0x20}, {0x1d, 0x80},
            {0x1e, 0x08}, {0x1f, 0x0c}, {0x20, 0x00}};
        for (unsigned i = 0; i < sizeof regs / sizeof regs[0]; i++)
            sensor_write_reg(regs[i][0], 0, &regs[i][1], 1);
        static const UInt8 z[] = {0};
        sensor_write_reg(0x00, 0, z, 0);
    }
}

/* ---- isochronous capture thread ---- */

typedef struct {
    UInt8 *buf;
    IOUSBIsocFrame frames[CAM_FPR];
} CamReq;

static CamReq g_creq[CAM_NREQ];
static UInt8 g_iso_pipe = 0;
static UInt16 g_iso_max = 0;
static UInt64 g_next_frame = 0;
static volatile int g_cam_running = 0;
static int g_inflight = 0;
static pthread_t g_cam_thread;
static int g_thread_started = 0;

static UInt8 *g_cur = NULL;        /* frame being assembled */
static size_t g_cur_len = 0;
static int g_in_frame = 0;
static UInt8 g_sof_state = 0;

static UInt8 *g_done = NULL;       /* last complete frame (compressed) */
static size_t g_done_len = 0;
static unsigned int g_done_id = 0;
static unsigned long g_frames_total = 0, g_frames_short = 0;

static const UInt8 SOF[5] = {0xff, 0xff, 0x00, 0xff, 0x96};

static void cur_append(const UInt8 *d, size_t n)
{
    if (!g_in_frame || n == 0)
        return;
    if (g_cur_len + n > CAM_FRAME_MAX) {          /* runaway frame: drop it */
        g_in_frame = 0;
        g_cur_len = 0;
        return;
    }
    memcpy(g_cur + g_cur_len, d, n);
    g_cur_len += n;
}

static void finish_frame(void)
{
    if (g_in_frame && g_cur_len > 1000) {
        pthread_mutex_lock(&g_frame_lock);
        memcpy(g_done, g_cur, g_cur_len);
        g_done_len = g_cur_len;
        g_done_id++;
        g_frames_total++;
        pthread_mutex_unlock(&g_frame_lock);
    } else if (g_in_frame) {
        g_frames_short++;
    }
    g_cur_len = 0;
}

/* Same logic as pac_find_sof() + sd_pkt_scan() in the Linux driver. */
static void scan_packet(UInt8 *data, UInt32 len)
{
    UInt32 i;
    for (i = 0; i < len; i++) {
        UInt8 m = data[i];
        switch (g_sof_state) {
        case 0: g_sof_state = (m == 0xff) ? 1 : 0; break;
        case 1: g_sof_state = (m == 0xff) ? 2 : 0; break;
        case 2: g_sof_state = (m == 0x00) ? 3 : (m == 0xff ? 2 : 0); break;
        case 3: g_sof_state = (m == 0xff) ? 4 : 0; break;
        case 4:
            if (m == 0x96) {
                g_sof_state = 0;
                UInt32 n = i + 1;                     /* bytes up to and including the marker */
                n = (n > sizeof SOF) ? n - sizeof SOF : 0;
                cur_append(data, n);
                finish_frame();
                g_in_frame = 1;
                cur_append(SOF, sizeof SOF);
                data += i + 1;
                len -= i + 1;
                i = (UInt32)-1;                       /* restart scanning after the marker */
                continue;
            }
            g_sof_state = (m == 0xff) ? 2 : 0;
            break;
        }
    }
    cur_append(data, len);
}

static void cam_callback(void *refcon, IOReturn result, void *arg0);

static int cam_submit(CamReq *r)
{
    for (int i = 0; i < CAM_FPR; i++) {
        r->frames[i].frStatus = 0;
        r->frames[i].frReqCount = g_iso_max;
        r->frames[i].frActCount = 0;
    }
    IOReturn kr = (*g_intf)->ReadIsochPipeAsync(g_intf, g_iso_pipe, r->buf, g_next_frame,
                                                CAM_FPR, r->frames, cam_callback, r);
    if (kr != kIOReturnSuccess) {
        /* Probably scheduled too late: resynchronise with the bus and retry once. */
        UInt64 frame = 0;
        AbsoluteTime at;
        (*g_intf)->GetBusFrameNumber(g_intf, &frame, &at);
        g_next_frame = frame + 20;
        kr = (*g_intf)->ReadIsochPipeAsync(g_intf, g_iso_pipe, r->buf, g_next_frame,
                                           CAM_FPR, r->frames, cam_callback, r);
        if (kr != kIOReturnSuccess) {
            g_last = kr;
            return -1;
        }
    }
    g_next_frame += CAM_FPR;
    g_inflight++;
    return 0;
}

static void cam_callback(void *refcon, IOReturn result, void *arg0)
{
    CamReq *r = (CamReq *)refcon;
    g_inflight--;
    UInt8 *p = r->buf;
    for (int i = 0; i < CAM_FPR; i++) {
        if (r->frames[i].frActCount > 0)
            scan_packet(p, r->frames[i].frActCount);
        p += r->frames[i].frReqCount;
    }
    if (g_cam_running)
        cam_submit(r);
}

static void *cam_thread_main(void *arg)
{
    CFRunLoopSourceRef src = NULL;
    if ((*g_intf)->CreateInterfaceAsyncEventSource(g_intf, &src) != kIOReturnSuccess || !src) {
        g_cam_running = 0;
        return NULL;
    }
    CFRunLoopAddSource(CFRunLoopGetCurrent(), src, kCFRunLoopDefaultMode);
    UInt64 frame = 0;
    AbsoluteTime at;
    (*g_intf)->GetBusFrameNumber(g_intf, &frame, &at);
    g_next_frame = frame + 50;
    for (int i = 0; i < CAM_NREQ; i++)
        cam_submit(&g_creq[i]);
    while (g_cam_running && g_inflight > 0)
        CFRunLoopRunInMode(kCFRunLoopDefaultMode, 0.25, false);
    (*g_intf)->AbortPipe(g_intf, g_iso_pipe);
    for (int i = 0; i < 40 && g_inflight > 0; i++)
        CFRunLoopRunInMode(kCFRunLoopDefaultMode, 0.05, false);
    CFRunLoopRemoveSource(CFRunLoopGetCurrent(), src, kCFRunLoopDefaultMode);
    g_cam_running = 0;
    return NULL;
}

unsigned int vc_cam_sensor_id(void) { return g_sensor_id; }
unsigned long vc_cam_frames(void) { return g_frames_total; }
int vc_cam_running(void) { return g_cam_running; }

/* Start the webcam. vc_open() must have succeeded. Returns 0 or a negative code. */
int vc_cam_start(int expo, int gain)
{
    if (!g_intf)
        return -1;
    if (g_cam_running)
        return 0;
    IOReturn kr = (*g_intf)->SetAlternateInterface(g_intf, CAM_ALT);
    if (kr != kIOReturnSuccess) {
        g_last = kr;
        return -2;
    }
    scan_pipes();
    g_iso_pipe = pipe_for(0x81);
    g_iso_max = 0;
    if (g_iso_pipe) {
        UInt8 dir = 0, num = 0, type = 0, interval = 0;
        (*g_intf)->GetPipeProperties(g_intf, g_iso_pipe, &dir, &num, &type, &g_iso_max, &interval);
    }
    if (!g_iso_pipe || !g_iso_max)
        return -3;

    if (!g_cur) g_cur = malloc(CAM_FRAME_MAX);
    if (!g_done) g_done = malloc(CAM_FRAME_MAX);
    for (int i = 0; i < CAM_NREQ; i++)
        if (!g_creq[i].buf) g_creq[i].buf = malloc((size_t)CAM_FPR * 1023);
    if (!g_cur || !g_done)
        return -4;

    pthread_mutex_lock(&g_bulk_lock);
    /* sd_config(): probe the sensor type, then stop */
    UInt8 r[16] = {0};
    zero_the_pointer();
    mr_w2(0x01, 0x01);                             /* stream_start */
    mr_response16(0x07, r);
    g_sensor_id = ((unsigned)r[0] << 16) | ((unsigned)r[1] << 8) | r[2];
    g_sensor_type = 1;
    g_lcd_stop = 0;
    g_adj_colors = 0;
    if (r[0] == 0x01)
        g_sensor_type = 2;
    if (r[0] == 0x03 && r[1] == 0x50)
        g_adj_colors = 1;
    if (r[0] == 0x04) {
        g_lcd_stop = 1;
        if (r[1] == 0x50)
            g_sensor_type = 0;
    }
    mr_w2(0x01, 0x00);                             /* stream_stop */
    zero_the_pointer();
    /* sd_start() */
    zero_the_pointer();
    mr_w2(0x01, 0x01);
    start_vga_cam();
    set_controls(expo, gain);
    mr_w2(0x00, 0x4d);                             /* isoc_enable */
    pthread_mutex_unlock(&g_bulk_lock);

    g_cur_len = 0;
    g_in_frame = 0;
    g_sof_state = 0;
    g_frames_total = g_frames_short = 0;
    g_cam_running = 1;
    if (pthread_create(&g_cam_thread, NULL, cam_thread_main, NULL) != 0) {
        g_cam_running = 0;
        return -5;
    }
    g_thread_started = 1;
    return 0;
}

int vc_cam_set(int expo, int gain)
{
    if (!g_intf || !g_cam_running)
        return -1;
    pthread_mutex_lock(&g_bulk_lock);
    set_controls(expo, gain);
    pthread_mutex_unlock(&g_bulk_lock);
    return 0;
}

void vc_cam_stop(void)
{
    if (!g_intf)
        return;
    g_cam_running = 0;
    if (g_thread_started) {
        pthread_join(g_cam_thread, NULL);
        g_thread_started = 0;
    }
    pthread_mutex_lock(&g_bulk_lock);
    mr_w2(0x01, 0x00);                             /* stream_stop */
    zero_the_pointer();
    if (g_lcd_stop)
        mr_w2(0x19, 0x54);
    pthread_mutex_unlock(&g_bulk_lock);
    (*g_intf)->SetAlternateInterface(g_intf, 0);
    scan_pipes();
}

/* ---- decoding ---- */

static UInt8 g_bayer[CAM_W * CAM_H];
static UInt8 g_rgb[CAM_W * CAM_H * 3];
static UInt8 g_in[CAM_FRAME_MAX + 8];
static double g_gain_r = 1, g_gain_g = 1, g_gain_b = 1, g_scale = 1;
static int g_wb_init = 0;
static double g_man_r = 1, g_man_g = 1, g_man_b = 1;   /* manual white balance gains */

void vc_cam_set_wb(double r, double g, double b) { g_man_r = r; g_man_g = g; g_man_b = b; }

typedef struct { UInt8 is_abs, len; signed char val; } CodeEntry;
static CodeEntry g_table[256];
static int g_table_ready = 0;

static void init_table(void)
{
    for (int i = 0; i < 256; i++) {
        int is_abs = 0, val = 0, len = 0;
        if ((i & 0x80) == 0) { val = 0; len = 1; }
        else if ((i & 0xe0) == 0xc0) { val = -3; len = 3; }
        else if ((i & 0xe0) == 0xa0) { val = 3; len = 3; }
        else if ((i & 0xf0) == 0x80) { val = 8; len = 4; }
        else if ((i & 0xf0) == 0x90) { val = -8; len = 4; }
        else if ((i & 0xf0) == 0xf0) { val = -20; len = 4; }
        else if ((i & 0xf8) == 0xe0) { val = 20; len = 5; }
        else if ((i & 0xf8) == 0xe8) { is_abs = 1; len = 5; }
        g_table[i].is_abs = (UInt8)is_abs;
        g_table[i].len = (UInt8)len;
        g_table[i].val = (signed char)val;
    }
    g_table_ready = 1;
}

/* Port of v4lconvert_decode_mr97310a() (libv4l). Returns 0, or -1 if the data ran out.
 * When the data runs out (a noisy frame at high gain is bigger than what USB 1.1 can
 * carry at 15 fps: measured 6-12 % of frames at ISO 31+), the rest of outp is left
 * as it is, i.e. the previous frame, instead of black. */
static int decode_frame(const UInt8 *inp, size_t src_len, UInt8 *outp, int width, int height)
{
    if (!g_table_ready)
        init_table();
    if (src_len <= 12)
        return -1;
    inp += 12;
    size_t avail_bits = (src_len - 12) * 8;
    UInt8 *out = outp;
    unsigned bitpos = 0;
    UInt8 lp = 0, tp = 0, tlp = 0, trp = 0;
#define GETB(bp) ((UInt8)((inp[(bp) >> 3] << ((bp) & 7)) | (inp[((bp) >> 3) + 1] >> (8 - ((bp) & 7)))))
    for (int row = 0; row < height; row++) {
        int col = 0;
        if (row < 2) {
            *out++ = GETB(bitpos); bitpos += 8;
            *out++ = GETB(bitpos); bitpos += 8;
            col += 2;
        }
        while (col < width) {
            if (bitpos + 16 > avail_bits)
                return -1;                       /* keep the previous frame's rows below */
            UInt8 code = GETB(bitpos);
            bitpos += g_table[code].len;
            int val;
            if (g_table[code].is_abs) {
                code = GETB(bitpos);
                val = code & 0xf8;
                bitpos += 5;
            } else {
                val = g_table[code].val;
                lp = out[-2];
                if (row > 1) {
                    tlp = out[-2 * width - 2];
                    tp = out[-2 * width];
                    trp = out[-2 * width + 2];
                }
                if (row < 2)
                    val += lp;
                else if (col < 2)
                    val += (tp + trp) / 2;
                else if (col > width - 3)
                    val += (tp + lp + tlp + 1) / 3;
                else {
                    tlp >>= 1;
                    trp >>= 1;
                    val += (lp + tp + tlp + trp + 1) / 3;
                }
            }
            *out++ = (UInt8)(val < 0 ? 0 : (val > 255 ? 255 : val));
            col++;
        }
    }
#undef GETB
    return 0;
}

/* Bilinear BGGR demosaic + automatic white balance + optional mirror. */
static void bayer_to_rgb(const UInt8 *b, UInt8 *rgb, int w, int h, int mirror, int auto_wb)
{
#define PX(y, x) b[((y) < 0 ? 1 : ((y) >= h ? h - 2 : (y))) * w + ((x) < 0 ? 1 : ((x) >= w ? w - 2 : (x)))]
    double sum[3] = {0, 0, 0};
    for (int y = 0; y < h; y++) {
        for (int x = 0; x < w; x++) {
            int r, g, bl;
            int c = b[y * w + x];
            int ye = !(y & 1), xe = !(x & 1);
            if (ye && xe) {                     /* blue */
                bl = c;
                g = (PX(y - 1, x) + PX(y + 1, x) + PX(y, x - 1) + PX(y, x + 1)) >> 2;
                r = (PX(y - 1, x - 1) + PX(y - 1, x + 1) + PX(y + 1, x - 1) + PX(y + 1, x + 1)) >> 2;
            } else if (!ye && !xe) {            /* red */
                r = c;
                g = (PX(y - 1, x) + PX(y + 1, x) + PX(y, x - 1) + PX(y, x + 1)) >> 2;
                bl = (PX(y - 1, x - 1) + PX(y - 1, x + 1) + PX(y + 1, x - 1) + PX(y + 1, x + 1)) >> 2;
            } else {                            /* green */
                g = c;
                int horiz = (PX(y, x - 1) + PX(y, x + 1)) >> 1;
                int vert = (PX(y - 1, x) + PX(y + 1, x)) >> 1;
                if (ye) { bl = horiz; r = vert; }   /* blue row */
                else { r = horiz; bl = vert; }      /* red row */
            }
            int ox = mirror ? (w - 1 - x) : x;
            UInt8 *o = rgb + (y * w + ox) * 3;
            o[0] = (UInt8)r; o[1] = (UInt8)g; o[2] = (UInt8)bl;
            sum[0] += r; sum[1] += g; sum[2] += bl;
        }
    }
#undef PX
    if (!auto_wb) {                     /* manual mode: fixed white balance gains only */
        UInt8 lm[3][256];
        double km[3] = {g_man_r, g_man_g, g_man_b};
        for (int c = 0; c < 3; c++)
            for (int v = 0; v < 256; v++) {
                double x = v * km[c];
                lm[c][v] = (UInt8)(x > 255 ? 255 : x);
            }
        for (int i = 0; i < w * h; i++) {
            rgb[i * 3] = lm[0][rgb[i * 3]];
            rgb[i * 3 + 1] = lm[1][rgb[i * 3 + 1]];
            rgb[i * 3 + 2] = lm[2][rgb[i * 3 + 2]];
        }
        return;
    }
    /* Gray-world gains, smoothed over frames to avoid flicker. */
    double n = (double)w * h;
    double m[3] = {sum[0] / n + 1, sum[1] / n + 1, sum[2] / n + 1};
    double avg = (m[0] + m[1] + m[2]) / 3.0;
    double gr = avg / m[0], gg = avg / m[1], gb = avg / m[2];
    /* Brightness: bring the 99.5th percentile of the green channel to white. */
    unsigned hist[256] = {0};
    for (int i = 0; i < w * h; i++) {
        int v = (int)(rgb[i * 3 + 1] * gg);
        hist[v > 255 ? 255 : v]++;
    }
    unsigned limit = (unsigned)(n * 0.995), acc = 0;
    int top = 255;
    for (int v = 0; v < 256; v++) {
        acc += hist[v];
        if (acc >= limit) { top = v; break; }
    }
    double sc = 255.0 / (top < 16 ? 16 : top);
    if (sc > 4) sc = 4;
    if (sc < 0.8) sc = 0.8;
    if (!g_wb_init) {
        g_gain_r = gr; g_gain_g = gg; g_gain_b = gb; g_scale = sc;
        g_wb_init = 1;
    } else {
        g_gain_r = 0.85 * g_gain_r + 0.15 * gr;
        g_gain_g = 0.85 * g_gain_g + 0.15 * gg;
        g_gain_b = 0.85 * g_gain_b + 0.15 * gb;
        g_scale = 0.85 * g_scale + 0.15 * sc;
    }
    UInt8 lut[3][256];
    double k[3] = {g_gain_r * g_scale, g_gain_g * g_scale, g_gain_b * g_scale};
    for (int c = 0; c < 3; c++)
        for (int v = 0; v < 256; v++) {
            double x = v * k[c];
            lut[c][v] = (UInt8)(x > 255 ? 255 : x);
        }
    for (int i = 0; i < w * h; i++) {
        rgb[i * 3] = lut[0][rgb[i * 3]];
        rgb[i * 3 + 1] = lut[1][rgb[i * 3 + 1]];
        rgb[i * 3 + 2] = lut[2][rgb[i * 3 + 2]];
    }
}

/* Decode the latest frame if it is newer than *frame_id (0 = always).
 * Returns 1 if g_rgb was updated, 0 if no new frame, -1 on error. */
static int decode_latest(unsigned int *frame_id, int mirror, int auto_wb)
{
    size_t len;
    unsigned int id;
    pthread_mutex_lock(&g_frame_lock);
    id = g_done_id;
    len = g_done_len;
    if (id == 0 || (frame_id && *frame_id == id && *frame_id != 0)) {
        pthread_mutex_unlock(&g_frame_lock);
        return 0;
    }
    memcpy(g_in, g_done, len);
    pthread_mutex_unlock(&g_frame_lock);
    memset(g_in + len, 0, 8);
    decode_frame(g_in, len, g_bayer, CAM_W, CAM_H);
    bayer_to_rgb(g_bayer, g_rgb, CAM_W, CAM_H, mirror, auto_wb);
    if (frame_id)
        *frame_id = id;
    return 1;
}

static int encode_jpeg(const UInt8 *rgb, int w, int h, int quality, unsigned char *out, int maxlen)
{
    int result = -1;
    CGColorSpaceRef cs = CGColorSpaceCreateDeviceRGB();
    CFDataRef data = CFDataCreate(kCFAllocatorDefault, rgb, (CFIndex)w * h * 3);
    CGDataProviderRef prov = CGDataProviderCreateWithCFData(data);
    CGImageRef img = CGImageCreate(w, h, 8, 24, (size_t)w * 3, cs,
                                   kCGImageAlphaNone | kCGBitmapByteOrderDefault,
                                   prov, NULL, false, kCGRenderingIntentDefault);
    CFMutableDataRef jd = CFDataCreateMutable(kCFAllocatorDefault, 0);
    CGImageDestinationRef dst = img ? CGImageDestinationCreateWithData(jd, CFSTR("public.jpeg"), 1, NULL) : NULL;
    if (dst) {
        float q = quality / 100.0f;
        CFNumberRef qn = CFNumberCreate(kCFAllocatorDefault, kCFNumberFloatType, &q);
        const void *keys[] = {kCGImageDestinationLossyCompressionQuality};
        const void *vals[] = {qn};
        CFDictionaryRef props = CFDictionaryCreate(kCFAllocatorDefault, keys, vals, 1,
                                                   &kCFTypeDictionaryKeyCallBacks,
                                                   &kCFTypeDictionaryValueCallBacks);
        CGImageDestinationAddImage(dst, img, props);
        if (CGImageDestinationFinalize(dst)) {
            CFIndex n = CFDataGetLength(jd);
            if (n <= maxlen) {
                memcpy(out, CFDataGetBytePtr(jd), (size_t)n);
                result = (int)n;
            } else {
                result = -2;
            }
        }
        CFRelease(props);
        CFRelease(qn);
        CFRelease(dst);
    }
    if (img) CGImageRelease(img);
    CFRelease(jd);
    CGDataProviderRelease(prov);
    CFRelease(data);
    CGColorSpaceRelease(cs);
    return result;
}

/* Latest frame as JPEG. *frame_id: last id seen (updated); pass 0 to force.
 * Returns the JPEG size, 0 if no new frame, negative on error. */
int vc_cam_jpeg(unsigned char *out, int maxlen, int mirror, int quality, int auto_wb, unsigned int *frame_id)
{
    int r = decode_latest(frame_id, mirror, auto_wb);
    if (r <= 0)
        return r;
    return encode_jpeg(g_rgb, CAM_W, CAM_H, quality, out, maxlen);
}

/* Latest frame as raw RGB (640x480x3). Same return convention. */
int vc_cam_rgb(unsigned char *out, int maxlen, int mirror, int auto_wb, unsigned int *frame_id)
{
    if (maxlen < CAM_W * CAM_H * 3)
        return -2;
    int r = decode_latest(frame_id, mirror, auto_wb);
    if (r <= 0)
        return r;
    memcpy(out, g_rgb, CAM_W * CAM_H * 3);
    return CAM_W * CAM_H * 3;
}

/* Copy of the frame decoded by the last vc_cam_jpeg/vc_cam_rgb call (no new decode). */
int vc_cam_last_rgb(unsigned char *out, int maxlen)
{
    if (maxlen < CAM_W * CAM_H * 3)
        return -2;
    memcpy(out, g_rgb, CAM_W * CAM_H * 3);
    return CAM_W * CAM_H * 3;
}
'''

# Prebuilt macOS helpers (universal arm64 + x86_64), made with --build-mac-helpers.
# Each is used only if it was built from exactly the source above (checked by hash);
# otherwise the helper is compiled on this Mac with clang.
MAC_PREBUILT = {
    "iokit": {"source_sha": "d172377d0d1b228e", "size": 121096, "data": [
        "yv66vgAAAAIBAAAHAAAAAwAAEAAAAIZYAAAADAEAAAwAAAAAAADAAAABGQgAAAAOAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAM/67f4HAAABAwAAAAYAAAATAAAAAAcAAIUAEAAA",
        "AAAAGQAAANgBAABfX1RFWFQAAAAAAAAAAAAAAAAAAAAAAAAAUAAAAAAAAAAAAAAAAAAAAFAAAAAAAAAFAAAABQAAAAUAAAAAAAAA",
        "X190ZXh0AAAAAAAAAAAAAF9fVEVYVAAAAAAAAAAAAABwBwAAAAAAACdCAAAAAAAAcAcAAAQAAAAAAAAAAAAAAAAEAIAAAAAAAAAA",
        "AAAAAABfX3N0dWJzAAAAAAAAAAAAX19URVhUAAAAAAAAAAAAAJhJAAAAAAAA3gAAAAAAAACYSQAAAQAAAAAAAAAAAAAACAQAgAAA",
        "AAAGAAAAAAAAAF9fY29uc3QAAAAAAAAAAABfX1RFWFQAAAAAAAAAAAAAgEoAAAAAAABfAQAAAAAAAIBKAAAEAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAX19jc3RyaW5nAAAAAAAAAF9fVEVYVAAAAAAAAAAAAADfSwAAAAAAAC8AAAAAAAAA30sAAAAAAAAAAAAA",
        "AAAAAAIAAAAAAAAAAAAAAAAAAABfX3Vud2luZF9pbmZvAAAAX19URVhUAAAAAAAAAAAAABBMAAAAAAAAyAAAAAAAAAAQTAAAAgAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABkAAADoAAAAX19EQVRBX0NPTlNUAAAAAABQAAAAAAAAABAAAAAAAAAAUAAAAAAAAAAQ",
        "AAAAAAAAAwAAAAMAAAACAAAAEAAAAF9fY2ZzdHJpbmcAAAAAAABfX0RBVEFfQ09OU1QAAAAAAFAAAAAAAABgAAAAAAAAAABQAAAD",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAX19nb3QAAAAAAAAAAAAAAF9fREFUQV9DT05TVAAAAABgUAAAAAAAAGABAAAAAAAA",
        "YFAAAAMAAAAAAAAAAAAAAAYAAAAlAAAAAAAAAAAAAAAZAAAA6AAAAF9fREFUQQAAAAAAAAAAAAAAYAAAAAAAAACQFwAAAAAAAGAA",
        "AAAAAAAAEAAAAAAAAAMAAAADAAAAAgAAAAAAAABfX2RhdGEAAAAAAAAAAAAAX19EQVRBAAAAAAAAAAAAAABgAAAAAAAAwAAAAAAA",
        "AAAAYAAAAwAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAF9fYnNzAAAAAAAAAAAAAABfX0RBVEEAAAAAAAAAAAAAwGAAAAAAAAAh",
        "jBcAAAAAAAAAAAAEAAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAAAAGQAAAEgAAABfX0xJTktFRElUAAAAAAAAAPAXAAAAAAAAIAAA",
        "AAAAAABwAAAAAAAAWBYAAAAAAAABAAAAAQAAAAAAAAAAAAAADQAAAGgAAAAYAAAAAQAAAAAAAAAAAAAAL3Zhci9mb2xkZXJzL2N6",
        "L20yMmw1aHIxNzRiM3hiNzZsZ21rOG1iNDAwMDBnbi9UL3RtcDcwa3ZvaGJlL2lva2l0LmR5bGliAAAAAAAAAAA0AACAEAAAAABw",
        "AADQBAAAMwAAgBAAAADQdAAACAEAAAIAAAAYAAAAEHYAAHgAAADYfgAAgAcAAAsAAABQAAAAAAAAADoAAAA6AAAAEQAAAEsAAAAt",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAkH0AAFEAAAAAAAAAAAAAAAAAAAAAAAAAGwAAABgAAABl+AQ7dd80PI4+zp7/aDGh",
        "MgAAACAAAAABAAAAAAAMAAACGwABAAAAAwAAAAAB4mkqAAAAEAAAAAAAAAAAAAAADAAAAFgAAAAYAAAAAgAAAAAAEwEAAAEAL1N5",
        "c3RlbS9MaWJyYXJ5L0ZyYW1ld29ya3MvSU9LaXQuZnJhbWV3b3JrL1ZlcnNpb25zL0EvSU9LaXQAAAAAAAwAAABoAAAAGAAAAAIA",
        "AAAIAaMTAACWAC9TeXN0ZW0vTGlicmFyeS9GcmFtZXdvcmtzL0NvcmVGb3VuZGF0aW9uLmZyYW1ld29yay9WZXJzaW9ucy9BL0Nv",
        "cmVGb3VuZGF0aW9uAAAADAAAAGgAAAAYAAAAAgAAAAYBAggAAEAAL1N5c3RlbS9MaWJyYXJ5L0ZyYW1ld29ya3MvQ29yZUdyYXBo",
        "aWNzLmZyYW1ld29yay9WZXJzaW9ucy9BL0NvcmVHcmFwaGljcwAAAAAAAAAMAAAAWAAAABgAAAACAAAAAAABAAAAAQAvU3lzdGVt",
        "L0xpYnJhcnkvRnJhbWV3b3Jrcy9JbWFnZUlPLmZyYW1ld29yay9WZXJzaW9ucy9BL0ltYWdlSU8ADAAAADgAAAAYAAAAAgAAAAMo",
        "TwUAAAEAL3Vzci9saWIvbGliU3lzdGVtLkIuZHlsaWIAAAAAAAAmAAAAEAAAANh1AAAwAAAAKQAAABAAAAAIdgAACAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "VUiJ5YsFRlkAAF3DDx9AAFVIieWB/1FAAOAPlMCB/9YCAOAPlMEIwQ+2wV3DDx8AVUiJ5egXAAAAhcB0DonH6HpCAAC4AQAAAF3D",
        "McBdw5BVSInlQVdBVlNQiX3giXXkSI09CEQAAOheQgAASIXAdHxIicNIiwUVSQAATIswSI1V4L4JAAAATIn36L1BAABJicdIjVXk",
        "vgkAAABMiffoqUEAAEmJxkiNNeNHAABIid9MifrojkEAAEiNNfFHAABIid9MifLofEEAAEyJ/+iAQQAATIn36HhBAABIiwU3SAAA",
        "izhIid7o2UEAAOsCMcBIg8QIW0FeQV9dw2YPH0QAAFVIieVIiz1NWAAASIX/dB5Iiwf/UEhIiz07WAAASIsH/1AYSMcFKlgAAAAA",
        "AABIiz0rWAAASIX/dB5Iiwf/UEhIiz0ZWAAASIsH/1AYSMcFCFgAAAAAAAAPV8APKQUeWAAADykFB1gAAF3DDx9EAABVSInlQVZT",
        "SIPsIInzQYn+SIs90VcAAEiF/3QeSIsH/1BISIs9v1cAAEiLB/9QGEjHBa5XAAAAAAAASIs9r1cAAEiF/3QeSIsH/1BISIs9nVcA",
        "AEiLB/9QGEjHBYxXAAAAAAAAD1fADykFolcAAA8pBYtXAADHBWFXAAAAAAAARIn3id7oV/7//4XAD4SfAQAAicNIx0XgAAAAAMdF",
        "2AAAAABIg+wIMf++nQAAALrHAAAAubcAAABBuIAAAABBuZ4AAABqYWooagVqJ2oKagBqT2ilAAAAaNQAAABqEWjAAAAA6BlAAABI",
        "g8RgSYnGSIPsCDH/vsIAAAC6RAAAALnoAAAAQbhYAAAAQbkQAAAAam9qQmjGAAAAaOQAAABqUGoAaNQAAABokQAAAGjUAAAAahFo",
        "nAAAAOjEPwAASIPEYEiNTeBMjUXYid9MifZIicLo7T8AAEGJxonf6O8/AABFhfYPlMBIi13gSIXbD5XBhMgPhMAAAABIiwNMi3AI",
        "SIPsCDH/vlwAAAC6gQAAALmHAAAAQbjQAAAAQbmeAAAAamFqKGoFaidqCmoAakVoiwAAAGjUAAAAahFo8wAAAOg9PwAASIPEYEiJ",
        "x+g3PwAASI0NGlYAAEiJ30iJxkH/1onDSIt94EiLB/9QGIXbD5TASIs9+VUAAEiF/w+VwYTIdD9Iiwf/UECFwHRUiQXPVQAASIs9",
        "2FUAAEiLB/9QGEjHBcdVAAAAAAAAuP3////rJrj/////6x9EiTWiVQAA6xFIxwWlVQAAAAAAAIkdj1UAALj+////SIPEIFtBXl3D",
        "xkXvAEiLPYZVAABIiwdIjXXv/5CwAAAAgH3vAA+EFQIAAEjHRdD/////x0XcAAAAAEiLPVlVAABIiwdIjXXQSI1V3P+Q4AAAAEGJ",
        "xot93IX/D4TKAQAA6I0+AACJw4t93IX/dAXohT4AAIXbD4SvAQAASMdF4AAAAABIg+wIMf++LQAAALqXAAAAuYYAAABBuMYAAABB",
        "uZ4AAABqYWooagVqJ2oKagBqUWitAAAAaNQAAABqEWjzAAAA6OI9AABIg8RgSYnGSIPsCDH/vsIAAAC6RAAAALnoAAAAQbhYAAAA",
        "QbkQAAAAam9qQmjGAAAAaOQAAABqUGoAaNQAAABokQAAAGjUAAAAahFonAAAAOiNPQAASIPEYEiNTeBMjUXYid9MifZIicLotj0A",
        "AEGJxonf6Lg9AABFhfYPlMBIi13gSIXbD5XBhMgPhFABAABIiwNMi3AISIPsCDH/vo8AAAC62wAAALmEAAAAQbhVAAAAQbl0AAAA",
        "aI4AAABqYGjTAAAAamVqMGoAaLEAAABolwAAAGjWAAAAahFopgAAAOj9PAAASIPEYEiJx+j3PAAASI0N0lMAAEiJ30iJxkH/1onD",
        "SIt94EiLB/9QGIXbD5TASIs9sVMAAEiF/w+VwYTID4TCAAAASIsH/1BAhcAPhNQAAACJBYdTAABIiz2IUwAASIsH/1AYSMcFd1MA",
        "AAAAAADoGvv//7j5////6db9//9EiTVZUwAA6AT7//+4+////+nA/f//SMdF0AAAAABIiz1LUwAASIsHSI1V0DH2/5CoAAAAhcAP",
        "lMJIi03QSIXJQA+VxkAg1kCA/gF1FEiLPRxTAABIiwcPtnEF/5C4AAAAhcAPhJj9//+JBfFSAADonPr//7j8////6Vj9//9EiTXb",
        "UgAA6xFIxwXWUgAAAAAAAIkdyFIAAOhz+v//uPr////pL/3//+gUAAAAMcDpI/3//2ZmZmYuDx+EAAAAAABVSInlQVdBVkFVQVRT",
        "SIPsGA9XwA8pBbVSAAAPKQWeUgAAxkXXAEiLPXtSAABIiwdIjXXX/5CYAAAAgH3XAA+EigAAAEG1AUiNXdVMjXXWTI1900yNZdDr",
        "EA8fgAAAAABB/sVEOm3Xd2XGRdUAxkXWAMZF0wDGRdQAZsdF0AAASIs9IlIAAEiLB0iNTdRIiQwkQQ+29UiJ2kyJ8U2J+E2J4f+Q",
        "0AAAAIXAdbUxwIB91QEPlMDB4AQPtk3Wg+EPSAnBSI0F+FEAAESILAjrkkiDxBhbQVxBXUFeQV9dww8fAFVIieVBVlOJ+EiLPbhR",
        "AABIhf8PhIoAAABBiciJwcHpA4PhEIPgDwnISI0NsFEAAA+2BAiEwHR3idNIifJMixdED7bwRIn2idlFicFB/5JAAQAAhcB0Z4kF",
        "Y1EAALv/////PdYCAOB0Dj1RQADgdAc9T0AA4HVHSIs9SlEAAEiLB0SJ9v+QaAEAAIXAdDBIiz0zUQAASIsHRIn2/5DwAAAA6xvH",
        "BRNRAADNAgDg6wrHBQdRAADCAgDgu/////+J2FtBXl3DZmYuDx+EAAAAAABBiciJ+UiLPexQAABIhf8PhJ0AAABIifCJzsHuA4Pm",
        "EIPhDwnxSI015FAAAA+2DDGEyQ+EigAAAFVIieVTUIlV9EyLFw+22UiNTfSJ3kiJwkWJwUH/kjgBAACFwHR0icGJBYpQAAC4////",
        "/4H51gIA4HQQgflRQADgdAiB+U9AAOB1UkiLPW5QAABIiweJ3v+QaAEAAIXAdBJIiz1YUAAASIsHid7/kPAAAAC4/////+sjxwU0",
        "UAAAzQIA4Lj/////w8cFJFAAAMICAOC4/////8OLRfRIg8QIW13DDx9AAFVIieWLBUZQAABdww8fQABVSInlSIsFPVAAAF3DDx8A",
        "VUiJ5YsFNlAAAF3DDx9AAFVIieVBV0FWQVVBVFNIg+xYSIsFkEAAAEiLAEiJRdBIiwXCTwAASIXAdDVFMf+DPftPAAAAdS+JfZiJ",
        "dZRIiwhIice+CAAAAP+RsAAAAIXAdDqJBYhPAABBv/7////rBkG//////0iLBTtAAABIiwBIO0XQD4VvDgAARIn4SIPEWFtBXEFd",
        "QV5BX13DD1fADykFek8AAA8pBWNPAADGRaAASIs9QE8AAEiLB0iNdaD/kJgAAACAfaAAD4SPAAAAQbYBTI19nkyNZZ9MjW2cSI1d",
        "sOsVZmZmLg8fhAAAAAAAQf7GRDp1oHdlxkWeAMZFnwDGRZwAxkWdAGbHRbAAAEiLPeJOAABIiwdIjU2dSIkMJEEPtvZMifpMieFN",
        "iehJidn/kNAAAACFwHW1McCAfZ4BD5TAweAED7ZNn4PhD0gJwUiNBbhOAABEiDQI65IPtgW8TgAAiAXZTgAAZscF0k4AAAAAQb/9",
        "////hMAPhPT+///GRbAAxkWgAMZFngDGRZ8ASIs9X04AAEyLF0iNTZ9IiQwkD7bwTI0NmE4AAEiNVbBIjU2gTI1FnkH/ktAAAACA",
        "PXxOAAAAD4So/v//ZoM9cE4AAAAPhJr+//9BtwFIgz1hTgAAALMBD4SJAQAASIM9WU4AAAAPhKABAABIgz1bTgAAAA+EuAEAAEiD",
        "PVVPAAAAD4TJAQAASIM9T1AAAAAPhNoBAABIgz1JUQAAAA+E6wEAAEiDPUNSAAAAD4T8AQAASIM9PVMAAAAPhA0CAABIgz03VAAA",
        "AA+EHgIAAEiDPTFVAAAAD4QvAgAARCD7Qb/8////gPsBD4X3/f//SI09qkwAAOgPNwAAD1fADylFoOhpDAAAZsdFsAEBSIs9VE0A",
        "AEiLBw+2NWZNAABIjVWwuQIAAABBuPQBAABBufQBAAD/kEABAACFwHRNiQUdTQAAD7YNOk0AAD3WAgDgdA49UUAA4HQHPU9AAOB1",
        "K0iLPQJNAABIiwcPttmJ3v+QaAEAAIXAdBJIiz3pTAAASIsHid7/kPAAAABIjXWgvwcAAADo2BEAAA+2TaCJysHiEA+2RaGJxsHm",
        "CAnWD7ZVognyiRXoTAAAxwUeTAAAAQAAAMYFR1UAAADGBURVAAAAg/kBD4VJAQAAxwX9SwAAAgAAAOltAQAAvwDABADoADYAAEiJ",
        "Bb9MAABIhcAPlcNIgz25TAAAAA+FYP7//78AwAQA6Ns1AABIiQWiTAAASIXAQQ+Vx0iDPaNMAAAAD4VI/v//v+B/AADotTUAAEiJ",
        "BYxMAABIgz2MTQAAAA+FN/7//7/gfwAA6JY1AABIiQV1TQAASIM9dU4AAAAPhSb+//+/4H8AAOh3NQAASIkFXk4AAEiDPV5PAAAA",
        "D4UV/v//v+B/AADoWDUAAEiJBUdPAABIgz1HUAAAAA+FBP7//7/gfwAA6Dk1AABIiQUwUAAASIM9MFEAAAAPhfP9//+/4H8AAOga",
        "NQAASIkFGVEAAEiDPRlSAAAAD4Xi/f//v+B/AADo+zQAAEiJBQJSAABIgz0CUwAAAA+F0f3//7/gfwAA6Nw0AABIiQXrUgAA6bv9",
        "//+JyoDyA4nGQID2UEAI1nUJxgXbUwAAAesagPkEdRXGBclTAAABPFB1CscFi0oAAAAAAABmx0WwAQBIiz0GSwAASIsHD7Y1GEsA",
        "AEiNVbC5AgAAAEG49AEAAEG59AEAAP+QQAEAAIXAdE2JBc9KAAAPtg3sSgAAPdYCAOB0Dj1RQADgdAc9T0AA4HUrSIs9tEoAAEiL",
        "Bw+22Yne/5BoAQAAhcB0EkiLPZtKAABIiweJ3v+Q8AAAAOiTCQAA6I4JAABmx0WwAQFIiz15SgAASIsHD7Y1i0oAAEiNVbC5AgAA",
        "AEG49AEAAEG59AEAAP+QQAEAAIXAdE2JBUJKAAAPtg1fSgAAPdYCAOB0Dj1RQADgdAc9T0AA4HUrSIs9J0oAAEiLBw+22Yne/5Bo",
        "AQAAhcB0EkiLPQ5KAABIiweJ3v+Q8AAAAIsNdUkAAIP5AnQMsASyA4XJdQ6xkesGsAKxGLIBMfbrBUC2K7HAgD1+UgAAAA+20r8E",
        "AAAAD0T6x0WwAA0BUMZFtHhAiHW1iEW2xkW3AECIfbjGRblQiE26SIs9o0kAAEiLBw+2NbVJAABIjVWwuQsAAABBuPQBAABBufQB",
        "AAD/kEABAACFwHRNiQVsSQAAD7YNiUkAAD3WAgDgdA49UUAA4HQHPU9AAOB1K0iLPVFJAABIiwcPttmJ3v+QaAEAAIXAdBJIiz04",
        "SQAASIsHid7/kPAAAACLBZ9IAACFwA+ECgMAAIP4AQ+FZgcAAIA9u1EAAABIuAZZDBYABQEESLkGWQwWAAcAAUgPRchmx0WwHwDG",
        "RbICSIlNs0iLPeJIAABIiwcPtjX0SAAASI1VsLkLAAAAQbj0AQAAQbn0AQAA/5BAAQAAhcB0TYkFq0gAAA+2DchIAAA91gIA4HQO",
        "PVFAAOB0Bz1PQADgdStIiz2QSAAASIsHD7bZid7/kGgBAACFwHQSSIs9d0gAAEiLB4ne/5DwAAAAx0WwHwQRAUiLPV5IAABIiwcP",
        "tjVwSAAASI1VsLkEAAAAQbj0AQAAQbn0AQAA/5BAAQAAhcB0TYkFJ0gAAA+2DURIAAA91gIA4HQOPVFAAOB0Bz1PQADgdStIiz0M",
        "SAAASIsHD7bZid7/kGgBAACFwHQSSIs980cAAEiLB4ne/5DwAAAAZsdFsB8AxkWyCsdFswABAADHRbYAAQAKSIs9yUcAAEiLBw+2",
        "NdtHAABIjVWwuQoAAABBuPQBAABBufQBAAD/kEABAACFwHRNiQWSRwAAD7YNr0cAAD3WAgDgdA49UUAA4HQHPU9AAOB1K0iLPXdH",
        "AABIiwcPttmJ3v+QaAEAAIXAdBJIiz1eRwAASIsHid7/kPAAAADHRbAfBBEBSIs9RUcAAEiLBw+2NVdHAABIjVWwuQQAAABBuPQB",
        "AABBufQBAAD/kEABAACFwHRNiQUORwAAD7YNK0cAAD3WAgDgdA49UUAA4HQHPU9AAOB1K0iLPfNGAABIiwcPttmJ3v+QaAEAAIXA",
        "dBJIiz3aRgAASIsHid7/kPAAAABmx0WwHwDGRbISx0WzAGMAcGbHRbcAAEiLPbFGAABIiwcPtjXDRgAASI1VsLkJAAAAQbj0AQAA",
        "Qbn0AQAA/5BAAQAAhcB0TYkFekYAAA+2DZdGAAA91gIA4HQOPVFAAOB0Bz1PQADgdStIiz1fRgAASIsHD7bZid7/kGgBAACFwHQS",
        "SIs9RkYAAEiLB4ne/5DwAAAAx0WwHwQRAUiLPS1GAABIiwcPtjU/RgAASI1VsLkEAAAA6WkCAABmx0WwHwDGRbIBZsdFswwAxkW1",
        "BEiLPfpFAABIiwcPtjUMRgAASI1VsLkGAAAAQbj0AQAAQbn0AQAA/5BAAQAAhcB0TYkFw0UAAA+2DeBFAAA91gIA4HQOPVFAAOB0",
        "Bz1PQADgdStIiz2oRQAASIsHD7bZid7/kGgBAACFwHQSSIs9j0UAAEiLB4ne/5DwAAAAZsdFsB8AxkWyFMdFswHkAoRIiz1sRQAA",
        "SIsHD7Y1fkUAAEiNVbC5BwAAAEG49AEAAEG59AEAAP+QQAEAAIXAdE2JBTVFAAAPtg1SRQAAPdYCAOB0Dj1RQADgdAc9T0AA4HUr",
        "SIs9GkUAAEiLBw+22Yne/5BoAQAAhcB0EkiLPQFFAABIiweJ3v+Q8AAAAGbHRbAfAMZFsiDHRbMAgAAISIs93kQAAEiLBw+2NfBE",
        "AABIjVWwuQcAAABBuPQBAABBufQBAAD/kEABAACFwHRNiQWnRAAAD7YNxEQAAD3WAgDgdA49UUAA4HQHPU9AAOB1K0iLPYxEAABI",
        "iwcPttmJ3v+QaAEAAIXAdBJIiz1zRAAASIsHid7/kPAAAABmx0WwHwDGRbIlZsdFswOpxkW1gEiLPU1EAABIiwcPtjVfRAAASI1V",
        "sLkGAAAAQbj0AQAAQbn0AQAA/5BAAQAAhcB0TYkFFkQAAA+2DTNEAAA91gIA4HQOPVFAAOB0Bz1PQADgdStIiz37QwAASIsHD7bZ",
        "id7/kGgBAACFwHQSSIs94kMAAEiLB4ne/5DwAAAAZsdFsB8AxkWyMMdFszAYEBhIiz2/QwAASIsHD7Y10UMAAEiNVbC5BwAAAEG4",
        "9AEAAEG59AEAAP+QQAEAAIXAdE2JBYhDAAAPtg2lQwAAPdYCAOB0Dj1RQADgdAc9T0AA4HUrSIs9bUMAAEiLBw+22Yne/5BoAQAA",
        "hcB0EkiLPVRDAABIiweJ3v+Q8AAAAGbHRbAfAMZFsgBIiz04QwAASIsHD7Y1SkMAAEiNVbC5AwAAAEG49AEAAEG59AEAAP+QQAEA",
        "AIXAdE2JBQFDAAAPtg0eQwAAPdYCAOB0Dj1RQADgdAc9T0AA4HUrSIs95kIAAEiLBw+22Yne/5BoAQAAhcB0EkiLPc1CAABIiweJ",
        "3v+Q8AAAAIt9mIt1lOj/CAAAZsdFsABNSIs9qkIAAEiLBw+2NbxCAABIjVWwuQIAAABBuPQBAABBufQBAAD/kEABAACFwHRNiQVz",
        "QgAAD7YNkEIAAD3WAgDgdA49UUAA4HQHPU9AAOB1K0iLPVhCAABIiwcPttmJ3v+QaAEAAIXAdBJIiz0/QgAASIsHid7/kPAAAABI",
        "jT1lQQAA6NArAABIxwXNSgAAAAAAAMYFzkoAAADGBchKAAAASMcFxEoAAAAAAABIxwU5QgAAAAAAAMcFN0IAAAEAAABIjT2wSgAA",
        "SI0VaQoAAEUx/zH2McnoaysAAIXAdBXHBQ9CAAAAAAAAQb/7////6Try///GBYVKAAAB6S7y//9FMeRMjS2OLAAATI19sOsOSYPE",
        "AkmD/CoPhEn+//9DD7cELMHgEIPIH4lFsEiLPX1BAABIiwcPtjWPQQAATIn6uQQAAABBuPQBAABBufQBAAD/kEABAACFwHS1iQVH",
        "QQAAD7YNZEEAAD3WAgDgdA49UUAA4HQHPU9AAOB1k0iLPSxBAABIiwcPttmJ3v+QaAEAAIXAD4R2////SIs9D0EAAEiLB4ne/5Dw",
        "AAAA6V/////ofioAAGaQVUiJ5UFWU0iD7EBIiwWmMQAASIsASIlF6EiNdbC/IQAAAOjZBQAAZsdFwBlRSIs9xEAAAEiLBw+2NdZA",
        "AABIjVXAuQIAAABBuPQBAABBufQBAAD/kEABAACFwHRNiQWNQAAAD7YNqkAAAD3WAgDgdA49UUAA4HQHPU9AAOB1K0iLPXJAAABI",
        "iwcPttmJ3v+QaAEAAIXAdBJIiz1ZQAAASIsHid7/kPAAAABIjXWwvyEAAADoSAUAAGbHRcAZukiLPTNAAABIiwcPtjVFQAAASI1V",
        "wLkCAAAAQbj0AQAAQbn0AQAA/5BAAQAAhcB0TYkF/D8AAA+2DRlAAAA91gIA4HQOPVFAAOB0Bz1PQADgdStIiz3hPwAASIsHD7bZ",
        "id7/kGgBAACFwHQSSIs9yD8AAEiLB4ne/5DwAAAASI11sL8hAAAA6LcEAABmx0XAGQBIiz2iPwAASIsHD7Y1tD8AAEiNVcC5AgAA",
        "AEG49AEAAEG59AEAAP+QQAEAAIXAdE2JBWs/AAAPtg2IPwAAPdYCAOB0Dj1RQADgdAc9T0AA4HUrSIs9UD8AAEiLBw+22Yne/5Bo",
        "AQAAhcB0EkiLPTc/AABIiweJ3v+Q8AAAAEiNdbC/IQAAAOgmBAAAZsdFwBkASIs9ET8AAEiLBw+2NSM/AABIjVXAuQIAAABBuPQB",
        "AABBufQBAAD/kEABAACFwHRNiQXaPgAAD7YN9z4AAD3WAgDgdA49UUAA4HQHPU9AAOB1K0iLPb8+AABIiwcPttmJ3v+QaAEAAIXA",
        "dBJIiz2mPgAASIsHid7/kPAAAABFMfZIjV2wZmZmLg8fhAAAAAAAvyEAAABIid7ogwMAAIXAeBaAfbAKdBBBgf7/AAAAQY1GAUGJ",
        "xnLZZsdFwBkASIs9VD4AAEiLBw+2NWY+AABIjVXAuQIAAABBuPQBAABBufQBAAD/kEABAACFwHRNiQUdPgAAD7YNOj4AAD3WAgDg",
        "dA49UUAA4HQHPU9AAOB1K0iLPQI+AABIiwcPttmJ3v+QaAEAAIXAdBJIiz3pPQAASIsHid7/kPAAAABIjXWwvyEAAADo2AIAAGbH",
        "RcAZAEiLPcM9AABIiwcPtjXVPQAASI1VwLkCAAAAQbj0AQAAQbn0AQAA/5BAAQAAhcB0TYkFjD0AAA+2Dak9AAA91gIA4HQOPVFA",
        "AOB0Bz1PQADgdStIiz1xPQAASIsHD7bZid7/kGgBAACFwHQSSIs9WD0AAEiLB4ne/5DwAAAASI11sL8hAAAA6EcCAABmx0XAGQBI",
        "iz0yPQAASIsHD7Y1RD0AAEiNVcC5AgAAAEG49AEAAEG59AEAAP+QQAEAAIXAdE2JBfs8AAAPtg0YPQAAPdYCAOB0Dj1RQADgdAc9",
        "T0AA4HUrSIs94DwAAEiLBw+22Yne/5BoAQAAhcB0EkiLPcc8AABIiweJ3v+Q8AAAAEiNdbC/IQAAAOi2AQAAZsdFwBkASIs9oTwA",
        "AEiLBw+2NbM8AABIjVXAuQIAAABBuPQBAABBufQBAAD/kEABAACFwHRNiQVqPAAAD7YNhzwAAD3WAgDgdA49UUAA4HQHPU9AAOB1",
        "K0iLPU88AABIiwcPttmJ3v+QaAEAAIXAdBJIiz02PAAASIsHid7/kPAAAABIjXWwvyEAAADoJQEAAMZFwBlIiz0SPAAASIsHD7Y1",
        "JDwAAEiNVcC5AQAAAEG49AEAAEG59AEAAP+QQAEAAIXAdE2JBds7AAAPtg34OwAAPdYCAOB0Dj1RQADgdAc9T0AA4HUrSIs9wDsA",
        "AEiLBw+22Yne/5BoAQAAhcB0EkiLPac7AABIiweJ3v+Q8AAAAMdFwBAAAABIiz2OOwAASIsHD7Y1rzsAAEiNVbBIjU3AQbj0AQAA",
        "Qbn0AQAA/5A4AQAAhcB0TYkFWDsAAA+2DYQ7AAA91gIA4HQOPVFAAOB0Bz1PQADgdStIiz09OwAASIsHD7bZid7/kGgBAACFwHQS",
        "SIs9JDsAAEiLB4ne/5DwAAAASIsF0isAAEiLAEg7Reh1CUiDxEBbQV5dw+h/JAAADx8AVUiJ5VNIg+woSInzSIsFpSsAAEiLAEiJ",
        "RfBAiH3QSIs90zoAAEiLBw+2NeU6AABIjVXQuQEAAABBuPQBAABBufQBAAD/kEABAACFwHQ1iQWcOgAAD7YNuToAAD3WAgDgdBI9",
        "UUAA4HQLPU9AAOAPhZsAAABIiz19OgAASIsHD7bZ627HRdAQAAAASIs9ZzoAAEiLBw+2NYg6AABIjU3QSInaQbj0AQAAQbn0AQAA",
        "/5A4AQAAhcB0c4nBiQUwOgAAuP////8PthVXOgAAgfnWAgDgdBCB+VFAAOB0CIH5T0AA4HUwSIs9DToAAEiLBw+22one/5BoAQAA",
        "hcB0EkiLPfQ5AABIiweJ3v+Q8AAAALj/////SIsNnSoAAEiLCUg7TfB1DEiDxChbXcOLRdDr5OhHIwAAZmYuDx+EAAAAAABVSInl",
        "QVdBVlNIg+woSIsFZCoAAEiLAEiJReAxwIX/D074gf//DwAAQb7/DwAARA9M94X2D0/Giw3zOAAAhckPhNsBAACD+QIPhcAAAABE",
        "ifPB6wM9/wcAAEG//wcAAEQPQvhBwe4LvwMAAABEifbo/AkAAA+2878EAAAA6O8JAABFif5Bwe4IvwoAAABEifbo2wkAAEEPtt+/",
        "CwAAAIne6MsJAAC/DAAAAESJ9ui+CQAAvw0AAACJ3uiyCQAAvw4AAABEifbopQkAAL8PAAAAid7omQkAAL8QAAAARIn26IwJAABI",
        "iwWNKQAASIsASDtF4A+FQwEAAL8RAAAAid5Ig8QoW0FeQV9d6WIJAACD+B+7HwAAAA9C2L8LAAAAvgEAAADoSAkAAL8MAAAAvgEA",
        "AADoOQkAAL8QAAAAid7oLQkAAEFrxjwFPx8AAEhpwNNNYhBIwegpg/gFuwQAAAAPQ9hBacbEdwAAactAHwAAMdL38T3/AQAAuf8B",
        "AAAPQsiB8f8BAABmx0XAHwDGRcIOZolNw0iLPR04AABIiwcPtjUvOAAASI1VwLkFAAAAQbj0AQAAQbn0AQAA/5BAAQAAhcB0UIkF",
        "5jcAAA+2DQM4AAA91gIA4HQOPVFAAOB0Bz1PQADgdS5Iiz3LNwAASIsHRA+28USJ9v+QaAEAAIXAdBNIiz2wNwAASIsHRIn2/5Dw",
        "AAAAvwIAAACJ3uhQCAAASIsFUSgAAEiLAEg7ReB1C0iDxChbQV5BX13D6PwgAABVSInlQVZTSIPsIEjHRegAAAAASIs9XjcAAEiL",
        "B0iNdej/UCCFwA+FTAEAAEiDfegAD4RBAQAA6EIgAABIi3XoSIsNcScAAEiLGUiJx0iJ2ugjIAAASMdF4AAAAABIiz0UNwAASIsH",
        "SI114EiNVdj/kLgAAABIi0XgSIPAMkiJBcxPDgBIjT1VNwAA6PAIAABIjT1ROAAA6OQIAABIjT1NOQAA6NgIAABIjT1JOgAA6MwI",
        "AABIjT1FOwAA6MAIAABIjT1BPAAA6LQIAABIjT09PQAA6KgIAABIjT05PgAA6JwIAACDPdU2AAAAdCcPHwCDPWFPDgAAfhtIid/y",
        "DxAFLCAAADH26H8fAACDPa42AAAAddxIiz1dNgAASIsHD7Y1nzYAAP+Q4AAAAIM9Jk8OAAB+MEUx9mYPH4QAAAAAAEiJ3/IPEAXt",
        "HwAAMfboOB8AAEGD/iZ3DEH/xoM99k4OAAB/3OgVHwAASIt16EiJx0iJ2ugMHwAAxwU+NgAAAAAAADHASIPEIFtBXl3DDx8AuP//",
        "//9Igz3bNQAAAHRHgz0aNgAAAHQ+VUiJ5UFXQVZTUEiNHfc0AABBif5Iid9BiffoUx8AAESJ90SJ/uju+///SInf6EYfAAAxwEiD",
        "xAhbQV5BX13DZg8fhAAAAAAAVUiJ5UFXQVZBVUFUU0iD7DhIiwUwJgAASIsASIlF0EiDPWE1AAAAD4QhAgAAxwWZNQAAAAAAAIA9",
        "Gj4AAAF1FUiLPQk+AAAx9ujWHgAAxgUDPgAAAEiNPWQ0AADoyR4AAGbHRbABAEiLPRo1AABIiwcPtjUsNQAASI1VsLkCAAAAQbj0",
        "AQAAQbn0AQAA/5BAAQAAhcB0TYkF4zQAAA+2DQA1AAA91gIA4HQOPVFAAOB0Bz1PQADgdStIiz3INAAASIsHD7bZid7/kGgBAACF",
        "wHQSSIs9rzQAAEiLB4ne/5DwAAAA6Kfz//+APUA9AAABD4WDAAAAZsdFsBlUSIs9hTQAAEiLBw+2NZc0AABIjVWwuQIAAABBuPQB",
        "AABBufQBAAD/kEABAACFwHRNiQVONAAAD7YNazQAAD3WAgDgdA49UUAA4HQHPU9AAOB1K0iLPTM0AABIiwcPttmJ3v+QaAEAAIXA",
        "dBJIiz0aNAAASIsHid7/kPAAAABIjT1AMwAA6KsdAABIiz38MwAASIsHMfb/kLAAAAAPV8APKQX/MwAADykFCDQAAMZFrwBIiz3V",
        "MwAASIsHSI11r/+QmAAAAIB9rwAPhIQAAABBtQFIjV2tTI11rkyNfatMjWWw6wqQQf7FRDptr3dlxkWtAMZFrgDGRasAxkWsAGbH",
        "RbAAAEiLPYIzAABIiwdIjU2sSIkMJEEPtvVIidpMifFNifhNieH/kNAAAACFwHW1McCAfa0BD5TAweAED7ZNroPhD0gJwUiNBVgz",
        "AABEiCwI65JIiwXzIwAASIsASDtF0HUPSIPEOFtBXEFdQV5BX13D6JocAABmZmZmZi4PH4QAAAAAAFVIieXyDxEFfDIAAPIPEQ18",
        "MgAA8g8RFXwyAABdw2aQVUiJ5UFXQVZBVUFUU0iD7EhBic9BifZIiftIiwWHIwAASIsASIlF0EyJz4nWRInC6OsBAACFwA+EewEA",
        "AESJdbxIiV2o6MIbAABIicNIiwXMIgAATIswSI01YjsAALoAEA4ATIn36E0bAABIiUWQSInH6KEbAABIg+wIv4ACAAC+4AEAALoI",
        "AAAAuRgAAABBuIAHAABJidlqAGoAagBIiUWYUGoA6HobAABIg8QwSYnFTIn3MfboAxsAAEmJxE2F7Q+E9gAAAEiJXaBIjTWOIQAA",
        "ugEAAABMiecxyehPGwAASIXAD4TbAAAASInD80EPKsfzD14F5hsAAPMPEUW4SI1VuL4MAAAATIn36MwaAABIiw1xIgAASIsJSIlN",
        "yEiJRbBIiUXATIsFAyIAAEyLDQQiAABIjXXISI1VwLkBAAAATIn36IcaAABJicdIid9Mie5IicLo0BoAAEiJ3+jUGgAAQb7/////",
        "hMB0MUyJ5+hWGgAASGNNvEG+/v///0g5yH8aTInnSYnG6DYaAABIi32oSInGTIny6NsaAABMif/oPRoAAEiLfbDoNBoAAEiJ3+gs",
        "GgAA6xNFMfbrPEG+/////+sSQb7/////TInv6GkaAABIi12gTInn6AMaAABIi32Y6DYaAABIi32Q6PEZAABIid/oGRoAAEiLBagh",
        "AABIiwBIO0XQdRJEifBIg8RIW0FcQV1BXkFfXcPoTBoAAFVIieVBV0FWQVVBVFNQidNBifZJifxIjT1DMAAA6EgaAABEiy2PSQ4A",
        "RYXtdBJMiz17SQ4ATYXkdBlFOSwkdVlIjT0ZMAAA6CQaAAAxwOmXAAAASIs1xjAAAEyNJV9JDgC5CMAEAEyJ50yJ+ujVGQAASI09",
        "6C8AAOjzGQAAS8cEJwAAAABMif/oUwYAAESJ94ne6FkJAADrTEiLNYAwAABIjT0ZSQ4AuQjABABMifrokhkAAEiNPaUvAADosBkA",
        "AEiNBflIDgBJxwQHAAAAAEyJ/+gJBgAARIn3id7oDwkAAEWJLCS4AQAAAEiDxAhbQVxBXUFeQV9dww8fgAAAAAC4/v///4H+ABAO",
        "AHw8VUiJ5VNQSIn7TInHidaJyuje/v//hcB0G0iNNXM4AAC6ABAOAEiJ3+geGQAAuAAQDgDrAjHASIPECFtdw2YPH0QAALj+////",
        "gf4AEA4AfBtVSInlSI01ODgAALoAEA4A6OYYAAC4ABAOAF3DDx+AAAAAAFVIieVTSIPsKEiLBfgfAABIiwBIiUXwwecQweYYjQQ3",
        "g8AfiUXQSIs9Gy8AAEiLBw+2NS0vAABIjVXQuQQAAABBuPQBAABBufQBAAD/kEABAACFwHRNiQXkLgAAD7YNAS8AAD3WAgDgdA49",
        "UUAA4HQHPU9AAOB1K0iLPckuAABIiwcPttmJ3v+QaAEAAIXAdBJIiz2wLgAASIsHid7/kPAAAADHRdAfABEBSIs9ly4AAEiLBw+2",
        "NakuAABIjVXQuQQAAABBuPQBAABBufQBAAD/kEABAACFwHRNiQVgLgAAD7YNfS4AAD3WAgDgdA49UUAA4HQHPU9AAOB1K0iLPUUu",
        "AABIiwcPttmJ3v+QaAEAAIXAdBJIiz0sLgAASIsHid7/kPAAAABIiwXaHgAASIsASDtF8HUHSIPEKFtdw+iJFwAAZmZmZi4PH4QA",
        "AAAAAFVIieVBV0FWU0iD7BhIiftMjXcIuCYAAAAPH4AAAAAAx0QD4gAAAAAPtw0XLgAAZolMA+Zmx0QD6AAAx0QD6gAAAAAPtw38",
        "LQAAZolMA+5mx0QD8AAAx0QD8gAAAAAPtw3hLQAAZolMA/Zmx0QD+AAAx0QD+gAAAAAPtw3GLQAAZolMA/5mxwQDAABIg8AgSD0m",
        "AQAAdYlIiz1aLQAASIsHD7Y1nC0AAEiLE0iLDR5GDgBMjT2nAAAAQbggAAAATYnxU0FX/5AYAQAASIPEEIXAdGVIx0XgAAAAAEiL",
        "PRYtAABIiwdIjXXgSI1V2P+QuAAAAEiLTeBIg8EUSIkNzkUOAEiLPe8sAABIiwcPtjUxLQAASIsTQbggAAAATYnxU0FX/5AYAQAA",
        "SIPEEIXAdAiJBbosAADrDkiDBZBFDgAg/wWSRQ4ASIPEGFtBXkFfXcNmZmZmZmYuDx+EAAAAAABVSInlQVdBVkFVQVRTSIPsKP8N",
        "YUUOAEiLH0yNNXMCAABBvAMAAAAxyUiJfdDrN0gDPbIsAABMif7o6hUAAEiJHQM1AABIi33QSItdwEiLTcgPt0TPDEgBw0j/wUiD",
        "+SAPhAECAABED7dszw5Fhe104EiJTcgx0g+2BdM0AABJid9IiV3A6yJmDx+EAAAAAACA+f8PlMAAwIgFszQAAP/CRDnqD4N3AQAA",
        "idFBD7YMDw+2wEljBIZMAfD/4ID5/w+UwOvUZmZmLg8fhAAAAAAAgPmWdbvGBXU0AAAAjUIBg8L8SIlFuIP4BrgAAAAAD0LQRA+2",
        "JVc0AABEieD20IXSD5TBSIs9PjQAAAjB9sEBdV1IjRwXSIH7AcAEAEEPksRzNUgDPb8rAABMif7o9xQAAOstgPn/D5TAAMCEyQ+2",
        "wEEPRMTpT////4D5/w+UwMDgAulB////xgXyMwAAADHbSIkd4TMAAEiJ30iLXcBIgf/pAwAAD5PARCDgPAF1UkiNPaoqAADorxQA",
        "AEiLPV4rAABIizVPKwAATIslqDMAAEyJ4uiAFAAA/wXaQw4ATIkly0MOAEj/BRwrAABIjT1tKgAA6HgUAAAPtgWCMwAA6w9B9sQB",
        "dAdI/wV6MwAAMcBBvAMAAADGBWMzAAABSIsN9CoAAMZBBJbHAf//AP9IxwU/MwAABQAAAEiLTbhJAc9BKc0x0kQ56g+Ci/7//2aQ",
        "RYXtSIt90EiLTcgPhCD+///2BRgzAAABD4QT/v//RInqSIs9ADMAAEiNHBdIgfsBwAQAD4LW/f//xgXwMgAAADHb6df9//+DPXIq",
        "AAAAdBNIg8QoW0FcQV1BXkFfXekd/P//SIPEKFtBXEFdQV5BX13DZpAo/v///P3//5/+//+1/v//PP7//w8fhAAAAAAAVUiJ5UFX",
        "QVZBVFOAPd6yFwAAD4X2AAAASI0F47IXADHJ6yuyA0C2/UUxwA8fRAAARIhA/ohQ/0CIMEj/wUiDwANIgfkAAQAAD4S5AAAASIH5",
        "gAAAAHMJsgFFMcAx9uvQicqA4uCA+sB0uYnKgeLgAAAAgfqgAAAAdQpAtgNFMcCyA+usic5AgObwsgRA9t5wLonOgebwAAAAgf7w",
        "AAAAdBOB/pAAAAB1IUC2+EUxwOl8////QLbsRTHA6XH///9AtghFMcDpZv///4nOQIDm+LIFQID+4HQYic6B5vgAAACB/ugAAAB1",
        "E0GwAels////QLYURTHA6TX///9FMcAx9jHS6Sn////GBeKxFwABSIP/DXMJW0FcQV5BX13DSI0E/aD///9IjRXEARMAMfZIjT2r",
        "QQ4ATI0FxLEXAEUxyYP+AXdcRInJwekDRA+2VDkND7ZcOQzB4whECdNEicmA4QfT44g6RY1RCEHB6gNFD7ZcOg1BD7ZcOgzB4whE",
        "CdvT44h6AUiDwgJBg8EQQboCAAAA6w9mZmYuDx+EAAAAAABFMdJBu34CAABFKdNJg8MC6x9mZmZmZi4PH4QAAAAAAIgaSP/CQf/C",
        "Sf/LD4QfAQAAQY1JEEg5yA+CNv///0SJycHpA0QPtnQ5DQ+2XDkMweMIRAnzRInJgOEH0+MPts9IjQxJQQ+2XAgBQQHZQYA8CAB0",
        "PESJycHpA0QPtnQ5DQ+2XDkMweMIRAnzRInJgOEH0+PB6wiB4/gAAABBg8EF6YoAAABmZi4PH4QAAAAAAEwBwQ++SQIPtlr+g/4B",
        "dm1ED7ayAPv//0QPtroC+///QYP6AXcORQH3QdHvQQHPRIn760tED7ai/vr//0GB+n4CAAByDkUPt/xEAftEAfP/w+shQdDsQdDv",
        "RQ+25EUPtv8Pt9tFD7f2QQHeRQHmQ40cN//DadtWVQAAwesQAcuF238CMduB+/8AAAAPjN/+//+7/wAAAOnV/v//Dx9EAAD/xoH+",
        "4AEAAA+FQf7//+kR/v//ZmZmZi4PH4QAAAAAAFVIieVBV0FWQVVBVFNIgexYBwAAibWc+P//iflIiwV1FwAASIsASIlF0GYP79Jm",
        "D1fJSI0Fp/8SADHSZg9vHa0QAABmD28llRAAAEiJhaD4//9mRQ9XwOsiDx+AAAAAAEj/wkiBhaD4//+AAgAASIH64AEAAA+EDwMA",
        "AEiJlcj4//9Ii5XI+P//SMHiB0yNPJIx9kiLlcj4//+D4gGJlZj4//9AD5TGQY2XgP3//0iDvcj4//8Av4ACAAAPRNdBjb+AAgAA",
        "SIG9yPj//98BAABBuACrBABBD0T4TGPvSGPSSImVsPj//0iLlcj4//9mD27GZg9wwES+fwIAAESJ/0iJvYD4//9mD3DA6GYPcvAf",
        "RTHb6QUBAAAPH4QAAAAAAEyLtbD4//9LjTweD7Y8OE+NBCtGD7YkAEEB/E2J2kmD6gG/AQAAAEQPQtdJY9pFjUMBSYH7fwIAAL9+",
        "AgAARA9Ex2ZBD27pSIu9gPj//0wBx0QPtgw4RQHhSY08Hw+2PDhBAflEifdJAfpGD7YUEEwBxw+2PDhEAddFiepNAcJEAetED7YE",
        "A0YPthQQRQHCQQH6QcHqAmZBDzoi6gFBwekChcmJ90EPRPtEAf+NPH9MjQXaLQAAZkIPOhQsBwRGiEwHAWZCDzoUbAcCAGYPODXt",
        "Zg/r62YPXOtmRA9YxQ9X7fJBDyrp8g9YzUn/w0j/zkmB+4ACAAAPhEP+//9Ii72g+P//Rg+2DB9Eid8J10D2xwEPhOj+//9EhZ2Y",
        "+P//D4SpAAAATIu1sPj//0uNPB4Ptjw4T40EK0IPthwAAftMid9Ig+8BugEAAAAPQvpMY+dPjQQnRY1TAUmB+38CAAC6fgIAAEQP",
        "RNJFifZMAfcPtjw4TQHWRg+2NDBBAf5FAexBD7Y8BEWJ7E0B1EYPtiQgQQH8RQH0SIuVyPj//2ZBD27sZg9y1QJmQQ86IukBSIu9",
        "gPj//0wB10QPtgw4QQHZQg+2PABBAfnpz/7//0yJ30iD7wFBuAEAAABJD0L4TAH/RY1DAUmB+38CAABBun4CAABFD0TCR40EB0yL",
        "lbD4//9PjRQaS41cHQAPtjw4Zg9u70IPtjwQZg86IO8BZg86Dur+QQ+2PABmD273D7Y8GGYPOiD3AWYPOg7y/mYPb/5mD9v9Zg/v",
        "9WYPcdYBZg/b9GYP/PdmDzgx9mYPcO7hZg84FO7pN/7//4O9nPj//wAPhHsBAABmRA9eBWANAADyD14N+AwAAPIPWA34DAAAZkQP",
        "WAVXDQAAZkEPKMBmQQ8VwPIPWMFmRA8phbD4///yQQ9YwPIPXgXTDAAAZg8phYD4///yD17BZg8phaD4//9Ijb3Q+///vgAEAADo",
        "TgwAAGYPKKWg+P//uAQAAADrJWZmZmZmZi4PH4QAAAAAAEhjyf+EjdD7//9Ig8AGSD0EEA4AdFtIjQ1zKwAAD7ZMCP0PV8DyDyrB",
        "8g9ZxPIPLMiB+f8AAAB8Bbn/AAAASGPJ/4SN0Pv//0iNDUErAAAPtgwID1fA8g8qwfIPWcTyDyzIgfn/AAAAfJa5/wAAAOuP8g8S",
        "hYD4//9mD16FsPj//zHJuAMAAAAPH4QAAAAAAAOMhcT7//+B+f+pBAAPhyIFAAADjIXI+///gfn/qQQAD4cVBQAAA4yFzPv//4H5",
        "/6kEAA+HCAUAAAOMhdD7//+B+f+pBAAPh/gEAABIg8AESD0DAQAAdai4/wAAAOniBAAA8g8QBUYhAAAPKYWw+P//8g8QBT8hAAAP",
        "KYWg+P//Zg9vJQgMAABmD28tEAwAAGYPbzUYDAAAZg9vPSAMAADyRA8SBf8gAAAxwGYPKAUdDAAAZg9vDSUMAAAPH0QAAGZED3DM",
        "7vNFD+bR80QP5txmRA9wze7zRQ/m4fNED+btZkQPcM7u80UP5vHzRA/m/mZED3DP7vNBD+bR8w/m32ZBD1nYZkEPWdBmRQ9Z+GZF",
        "D1nwZkUPWehmRQ9Z4GZFD1nYZkUPWdBmRA8oyGZFD13KZkQPKNBmRQ9d02ZEDyjYZkUPXdxmRA8o4GZFD13lZkQPKOhmRQ9d7mZE",
        "DyjwZkUPXfdmRA8o+GZED136Zg8o0GYPXdNmD+bSZkEP5t9mRQ/m9mYPFNNmQQ/m3WZEDxTzZkEP5txmRQ/m22ZBD2vWZkEPFNtm",
        "RQ/m0mZFD+bJZkUPFNFmQQ9r2mYPZ9NmD3+UBdD7//9Ig8AQZg/++WYP/vFmD/7pZg/+4Ug9AAEAAA+F2v7///IPEp2w+P//Zg9v",
        "JZoKAABmD28togoAAGYPbzWqCgAAZg9vPbIKAAC4AAEAAGZmZmYuDx+EAAAAAABmD3DU7vMP5tLzRA/mzGZED3DF7vNFD+bQ80QP",
        "5t1mRA9wxu7zRQ/m4PNED+buZkQPcMfu80UP5vDzRA/m/2ZED1n7ZkQPWfNmRA9Z62ZED1njZkQPWdtmRA9Z02ZED1nLZg9Z02ZE",
        "DyjAZkQPXcJmDyjQZkEPXdFmRA8oyGZFD13KZkQPKNBmRQ9d02ZEDyjYZkUPXdxmRA8o4GZFD13lZkQPKOhmRQ9d7mZEDyjwZkUP",
        "XfdmRQ/m9mZFD+btZkUP5uRmRQ8U9WZFD+bbZkUPFONmRQ/m0mZFD+bJZkUPa/RmRQ8U0WYP5tJmRQ/mwGZBDxTQZkQPa9JmRQ9n",
        "8mZED3+0BdD7//9mD/75Zg/+8WYP/ulmD/7hSIPAEEg9AAIAAA+F2P7///IPEpWg+P//Zg9vHTgJAABmD28lQAkAAGYPby1ICQAA",
        "Zg9vNVAJAAC4AAIAAGZmLg8fhAAAAAAAZg9w++7zRA/mx/NED+bLZg9w/O7zRA/m1/NED+bcZg9w/e7zRA/m5/NED+btZg9w/u7z",
        "RA/m9/NED+b+ZkQPWfpmRA9Z8mZED1nqZkQPWeJmRA9Z2mZED1nSZkQPWcpmRA9ZwmYPKPhmQQ9d+GZEDyjAZkUPXcFmRA8oyGZF",
        "D13KZkQPKNBmRQ9d02ZEDyjYZkUPXdxmRA8o4GZFD13lZkQPKOhmRQ9d7mZEDyjwZkUPXfdmRQ/m9mZFD+btZkUP5uRmRQ8U9WZF",
        "D+bbZkUPFONmRQ/m0mZFD+bJZkUPa/RmRQ8U0WZFD+bAZg/m/2ZEDxTHZkUPa9BmRQ9n8mZED3+0BdD7//9mD/7xZg/+6WYP/uFm",
        "D/7ZSIPAEEg9AAMAAA+F2f7//7gFAAAASI0VTSYAAGZmZmYuDx+EAAAAAAAPtkwQ+w+2jA3Q+///iEwQ+w+2TBD8D7aMDdD8//+I",
        "TBD8D7ZMEP0PtowN0P3//4hMEP0PtkwQ/g+2jA3Q+///iEwQ/g+2TBD/D7aMDdD8//+ITBD/D7YMEA+2jA3Q/f//iAwQSIPABkg9",
        "BRAOAHWQ6ZsFAABIg8D96wlIg8D+6wNI/8iD+BG5EAAAAA9DyA9XyfIPKsnyDxAVqgYAAPIPXtHyDxAdpgYAAPIPXdryDxANogYA",
        "APIPX8uAPb+oFwAAdE5mDygV5QYAAGYPWcJmDxThZg9Z4vIPEA1xHAAAZg8WDVkcAABmDygV0QYAAGYPWcpmD1jB8g8QDUkcAABm",
        "DxYNURwAAGYPWcpmD1jh6wvGBWioFwABZg8U4WYPKMhmDxXIZg8XBRQcAABmDxMlFBwAAGYPEwUUHAAAZg8o1GYPFdRmDxclDBwA",
        "APIPWeJmDymloPj///IPWcJmDymFsPj///IPWdHyDxLaZg9vJVwGAABmD28tZAYAAGYPbzVsBgAAZg9vPXQGAAAxwGYPKA16BgAA",
        "Zg9vFYIGAABmkGZED3DE7vNFD+bI80QP5tRmRA9wxe7zRQ/m2PNED+blZkQPcMbu80UP5ujzRA/m9mZED3DH7vNFD+b48w/mx2YP",
        "WcNmRA9Z+2ZED1nzZkQPWetmRA9Z42ZED1nbZkQPWdNmRA9Zy2ZEDyjBZkUPXcFmRA8oyWZFD13KZkQPKNFmRQ9d02ZEDyjZZkUP",
        "XdxmRA8o4WZFD13lZkQPKOlmRQ9d7mZEDyjxZkUPXfdmRA8o+WZED134ZkEP5sdmRQ/m9mZFD+btZkEPFMZmRQ/m5GZFDxTsZkUP",
        "5ttmRQ/m0mZBD2vFZkUPFNpmRQ/myWZFD+bAZkUPFMhmRQ9r2WZBD2fDZg9/hAXQ+P//SIPAEGYP/vpmD/7yZg/+6mYP/uJIPQAB",
        "AAAPhdb+///yDxKdoPj//2YPbyX2BAAAZg9vLf4EAABmD281BgUAAGYPbz0OBQAAuAABAABmDx+EAAAAAABmD3DE7vMP5sDzRA/m",
        "zGZED3DF7vNFD+bQ80QP5t1mRA9wxu7zRQ/m4PNED+buZkQPcMfu80UP5vDzRA/m/2ZED1n7ZkQPWfNmRA9Z62ZED1njZkQPWdtm",
        "RA9Z02ZED1nLZg9Zw2ZEDyjBZkQPXcBmDyjBZkEPXcFmRA8oyWZFD13KZkQPKNFmRQ9d02ZEDyjZZkUPXdxmRA8o4WZFD13lZkQP",
        "KOlmRQ9d7mZEDyjxZkUPXfdmRQ/m9mZFD+btZkUP5uRmRQ8U9WZFD+bbZkUPFONmRQ/m0mZFD+bJZkUPa/RmRQ8U0WYP5sBmRQ/m",
        "wGZBDxTAZkQPa9BmRQ9n8mZED3+0BdD4//9mD/76Zg/+8mYP/upmD/7iSIPAEEg9AAIAAA+F2P7///IPEoWw+P//Zg9vHZgDAABm",
        "D28loAMAAGYPby2oAwAAZg9vNbADAAC4AAIAAGZmLg8fhAAAAAAAZg9w++7zRA/mx/NED+bLZg9w/O7zRA/m1/NED+bcZg9w/e7z",
        "RA/m5/NED+btZg9w/u7zRA/m9/NED+b+ZkQPWfhmRA9Z8GZED1noZkQPWeBmRA9Z2GZED1nQZkQPWchmRA9ZwGYPKPlmQQ9d+GZE",
        "DyjBZkUPXcFmRA8oyWZFD13KZkQPKNFmRQ9d02ZEDyjZZkUPXdxmRA8o4WZFD13lZkQPKOlmRQ9d7mZEDyjxZkUPXfdmRQ/m9mZF",
        "D+btZkUP5uRmRQ8U9WZFD+bbZkUPFONmRQ/m0mZFD+bJZkUPa/RmRQ8U0WZFD+bAZg/m/2ZEDxTHZkUPa9BmRQ9n8mZED3+0BdD4",
        "//9mD/7yZg/+6mYP/uJmD/7aSIPAEEg9AAMAAA+F2f7//7gFAAAASI0VrSAAAGZmZmYuDx+EAAAAAAAPtkwQ+w+2jA3Q+P//iEwQ",
        "+w+2TBD8D7aMDdD5//+ITBD8D7ZMEP0PtowN0Pr//4hMEP0PtkwQ/g+2jA3Q+P//iEwQ/g+2TBD/D7aMDdD5//+ITBD/D7YMEA+2",
        "jA3Q+v//iAwQSIPABkg9BRAOAHWQSIsFEQgAAEiLAEg7RdB1EkiBxFgHAABbQVxBXUFeQV9dw+i1AAAAAP8l8gYAAP8l9AYAAP8l",
        "9gYAAP8l+AYAAP8l+gYAAP8l/AYAAP8l/gYAAP8lAAcAAP8lAgcAAP8lBAcAAP8lBgcAAP8lCAcAAP8lCgcAAP8lDAcAAP8lLgcA",
        "AP8lMAcAAP8lMgcAAP8lNAcAAP8lNgcAAP8lQAcAAP8lQgcAAP8lRAcAAP8lJgcAAP8lOAYAAP8lOgYAAP8lPAYAAP8lPgYAAP8l",
        "QAYAAP8lKgcAAP8lLAcAAP8lLgcAAP8lOAcAAP8lOgcAAP8lPAcAAP8lPgcAAP8lQAcAAP8lQgcAAAAAAAAAAAAAAAAAAAAAAADQ",
        "P5qZmZmZmak/AAAAAADAEkEAAAAAAADwPwAAAAAAAAhAAAAAAADgb0AAAAAAAAAQQJqZmZmZmek/AADIQgAAAAAAAAAAAAAAAH9/",
        "f39/f39/f39/f39/f38AAAAAAAAwQwAAAAAAADBDAAAAAADAEkEAAAAAAMASQQAAAAAAAPA/AAAAAAAA8D8zMzMzMzPDPzMzMzMz",
        "M8M/MzMzMzMz6z8zMzMzMzPrPwwAAAANAAAADgAAAA8AAAAIAAAACQAAAAoAAAALAAAABAAAAAUAAAAGAAAABwAAAAAAAAABAAAA",
        "AgAAAAMAAAAAAAAAAOBvQAAAAAAA4G9AEAAAABAAAAAQAAAAEAAAAAANAQAAKwAAAFDADAAEA6mAAAEAAAEACgBjAHAAAAAAAUgC",
        "IgUQBgAHAAgACQASABMEFAAVBhYBF+IYAhmCGgAbIB2AHggfDCAA//8A/5ZJT1VTQkhvc3REZXZpY2UAaWRWZW5kb3IAaWRQcm9k",
        "dWN0AHB1YmxpYy5qcGVnAAAAAQAAABwAAAAFAAAAMAAAAAAAAAAwAAAAAgAAANFYBQEAAAABAQABASEAAgFhAQMBcAcAAFQAAABU",
        "AAAAmEkAAAAAAABUAAAAAAAAAAAAAAAAAAAAAwAAAAwAGABsAAEAAAAAAVAAAAQAAQABcAEAA7AGAACQBwADYAgAAkAJAAFwCQAA",
        "YBgAA2AeAAKgHwAE4CEAA3AjAATQIwAAUCYAAXAmAACQKQAC4CkAARAqAAJgKwAEwCwAAHAvAAWAMgAAEQsEAQAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAIIDIBwAAAAAAAO9LAAAAACAA",
        "CAAAAAAAAAAAAAAAAAAggMgHAAAAAAAA+EsAAAAAIAAJAAAAAAAAAAAAAAAAACCAyAcAAAAAAAACTAAAAAAgAAsAAAAAAAAAAQAA",
        "AAAAEIACAAAAAAAQgAMAAAAAABCABAAAAAAAEIAFAAAAAAAQgAYAAAAAABCABwAAAAAAEIAIAAAAAAAQgAkAAAAAABCACgAAAAAA",
        "EIALAAAAAAAQgAwAAAAAABCADQAAAAAAEIAOAAAAAAAQgA8AAAAAABCAEAAAAAAAEIARAAAAAAAQgBIAAAAAABCAEwAAAAAAEIAU",
        "AAAAAAAQgBUAAAAAABCAFgAAAAAAEIAXAAAAAAAQgBgAAAAAABCAGQAAAAAAEIAaAAAAAAAQgBsAAAAAABCAHAAAAAAAEIAdAAAA",
        "AAAQgB4AAAAAABCAHwAAAAAAEIAgAAAAAAAQgCEAAAAAABCAIgAAAAAAEIAjAAAAAAAQgCQAAAAAABCAJQAAAAAAEIAmAAAAAAAQ",
        "gCcAAAAAABCAKAAAAAAAEIApAAAAAAAQgCoAAAAAABCAKwAAAAAAEIAsAAAAAAAAgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAKerqjIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAABAAAAAAAAAAAAAAAAAPA/AAAAAAAA8D8AAAAAAADwP6erqjIAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAADwPwAAAAAAAPA/AAAAAAAA8D8AAAAAAADwPwAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAIAAA",
        "AFAAAAAEAQAALQAAAAEAAAAAAAAAAAAAAAQAAAAAAAAAGAAAAAAAAAAAAAAAAAAAABgAAAAAEAYAAFAAAAAAAAAAAAAAAQAAAAIC",
        "AAABRgAAAYwAAAGsAAABzgAAAQgBAAEuAQACVgEAAnIBAAKcAQACwAEAAuIBAAIKAgACNgIAAlYCAAJsAgAClAIAAr4CAALsAgAC",
        "FAMAAlQDAAJ8AwACpgMAAtQDAAISBAADVAQAA44EAAO4BAAD+AQAAyYFAANEBQAEZAUABJwFAATgBQAEGAYABXAGAAWCBgAFngYA",
        "BcIGAAXoBgAF+AYABQgHAAUoBwAFRAcABWwHAABfX19DRkNvbnN0YW50U3RyaW5nQ2xhc3NSZWZlcmVuY2UAX0lPQ3JlYXRlUGx1",
        "Z0luSW50ZXJmYWNlRm9yU2VydmljZQBfSU9JdGVyYXRvck5leHQAX0lPT2JqZWN0UmVsZWFzZQBfSU9TZXJ2aWNlR2V0TWF0Y2hp",
        "bmdTZXJ2aWNlAF9JT1NlcnZpY2VNYXRjaGluZwBfa0lPTWFpblBvcnREZWZhdWx0AF9DRkRhdGFDcmVhdGUAX0NGRGF0YUNyZWF0",
        "ZU11dGFibGUAX0NGRGF0YUdldEJ5dGVQdHIAX0NGRGF0YUdldExlbmd0aABfQ0ZEaWN0aW9uYXJ5Q3JlYXRlAF9DRkRpY3Rpb25h",
        "cnlTZXRWYWx1ZQBfQ0ZOdW1iZXJDcmVhdGUAX0NGUmVsZWFzZQBfQ0ZSdW5Mb29wQWRkU291cmNlAF9DRlJ1bkxvb3BHZXRDdXJy",
        "ZW50AF9DRlJ1bkxvb3BSZW1vdmVTb3VyY2UAX0NGUnVuTG9vcFJ1bkluTW9kZQBfQ0ZVVUlER2V0Q29uc3RhbnRVVUlEV2l0aEJ5",
        "dGVzAF9DRlVVSURHZXRVVUlEQnl0ZXMAX2tDRkFsbG9jYXRvckRlZmF1bHQAX2tDRlJ1bkxvb3BEZWZhdWx0TW9kZQBfa0NGVHlw",
        "ZURpY3Rpb25hcnlLZXlDYWxsQmFja3MAX2tDRlR5cGVEaWN0aW9uYXJ5VmFsdWVDYWxsQmFja3MAX0NHQ29sb3JTcGFjZUNyZWF0",
        "ZURldmljZVJHQgBfQ0dDb2xvclNwYWNlUmVsZWFzZQBfQ0dEYXRhUHJvdmlkZXJDcmVhdGVXaXRoQ0ZEYXRhAF9DR0RhdGFQcm92",
        "aWRlclJlbGVhc2UAX0NHSW1hZ2VDcmVhdGUAX0NHSW1hZ2VSZWxlYXNlAF9DR0ltYWdlRGVzdGluYXRpb25BZGRJbWFnZQBfQ0dJ",
        "bWFnZURlc3RpbmF0aW9uQ3JlYXRlV2l0aERhdGEAX0NHSW1hZ2VEZXN0aW5hdGlvbkZpbmFsaXplAF9rQ0dJbWFnZURlc3RpbmF0",
        "aW9uTG9zc3lDb21wcmVzc2lvblF1YWxpdHkAX19fYnplcm8AX19fbWVtY3B5X2NoawBfX19zdGFja19jaGtfZmFpbABfX19zdGFj",
        "a19jaGtfZ3VhcmQAX21hbGxvYwBfbWVtY3B5AF9wdGhyZWFkX2NyZWF0ZQBfcHRocmVhZF9qb2luAF9wdGhyZWFkX211dGV4X2xv",
        "Y2sAX3B0aHJlYWRfbXV0ZXhfdW5sb2NrAAABX3ZjXwDDAQAAAAMAwCEAAwDgWwADANBiAAMAgGIAAwDQIQAAAmdiABt1bm5pbmcA",
        "IAMAsCEAAwDAWwADAOBVAV93YgA4AAJuc29yX2lkADN0AD0DAOAhAAMAwFYAAAJhcnQAVW9wAFoAAmUAR3QAXwAFZnJhbWVzAAxq",
        "cGVnABFsYXN0X3JnYgAWcgAlcwBqAwDwEAAAAmFtXwBybG9zZQCSAQMAgA8AAwDwDgADAOARAAMAoA8AAwDQHwADAIAeAAAHYwCX",
        "AWlzX3RpbWVvdXQApQFsYXN0X2Vycm9yAKoBb3BlbgCvAXByZXNlbnQAtAFyZWFkALkBd3JpdGUAvgEAAAAAAPAOECAgsAFwwArg",
        "AdAB4AEQEBDwHYAMwALABJADYIAFIKAEgAJQMNAC4AKwBZAGAMQ2AAAUAAQArgQAAA4BAADABwAAAAAAALwEAAAOAQAAIA4AAAAA",
        "AADIBAAADgEAANAfAAAAAAAA2gQAAA4BAADQJQAAAAAAAOkEAAAOAQAAECcAAAAAAAD3BAAADgEAAFApAAAAAAAACAUAAA4BAAAA",
        "MAAAAAAAABcFAAAOAQAAgDEAAAAAAAAmBQAADgEAANAyAAAAAAAAMgUAAA4BAAAwNAAAAAAAAEAFAAAOAQAA4DYAAAAAAABOBQAA",
        "DgEAAPA5AAAAAAAAXAUAAA4DAACbSwAAAAAAAG0FAAAOAwAAnksAAAAAAAB+BQAADgMAAKFLAAAAAAAAkQUAAA4DAACoSwAAAAAA",
        "AKQFAAAOAwAAsEsAAAAAAAC4BQAADgMAANpLAAAAAAAAvQUAAA4IAAAAYAAAAAAAAMoFAAAOCAAAQGAAAAAAAADZBQAADggAAEhg",
        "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",
        "WgAAAFsAAABcAAAAXQAAAF4AAABfAAAAYAAAAGEAAABiAAAAYwAAAGQAAABlAAAAZgAAAGgAAABpAAAAagAAAHIAAABzAAAAdAAA",
        "AHUAAAB2AAAAdwAAAGIAAABjAAAAZAAAAGUAAABmAAAAcQAAAEsAAABMAAAATQAAAE4AAABPAAAAUAAAAFEAAABSAAAAUwAAAFQA",
        "AABVAAAAVgAAAFcAAABYAAAAbAAAAG0AAABuAAAAbwAAAFkAAABaAAAAWwAAAFwAAABdAAAAYQAAAF4AAABfAAAAYAAAAHAAAABo",
        "AAAAaQAAAGoAAABrAAAAcgAAAHMAAAB0AAAAdQAAAHYAAAB3AAAAAAAAACAAX3ZjX2NhbV9mcmFtZXMAX3ZjX2NhbV9qcGVnAF92",
        "Y19jYW1fbGFzdF9yZ2IAX3ZjX2NhbV9yZ2IAX3ZjX2NhbV9ydW5uaW5nAF92Y19jYW1fc2Vuc29yX2lkAF92Y19jYW1fc2V0AF92",
        "Y19jYW1fc2V0X3diAF92Y19jYW1fc3RhcnQAX3ZjX2NhbV9zdG9wAF92Y19jbG9zZQBfdmNfaXNfdGltZW91dABfdmNfbGFzdF9l",
        "cnJvcgBfdmNfb3BlbgBfdmNfcHJlc2VudABfdmNfcmVhZABfdmNfd3JpdGUAX0NGRGF0YUNyZWF0ZQBfQ0ZEYXRhQ3JlYXRlTXV0",
        "YWJsZQBfQ0ZEYXRhR2V0Qnl0ZVB0cgBfQ0ZEYXRhR2V0TGVuZ3RoAF9DRkRpY3Rpb25hcnlDcmVhdGUAX0NGRGljdGlvbmFyeVNl",
        "dFZhbHVlAF9DRk51bWJlckNyZWF0ZQBfQ0ZSZWxlYXNlAF9DRlJ1bkxvb3BBZGRTb3VyY2UAX0NGUnVuTG9vcEdldEN1cnJlbnQA",
        "X0NGUnVuTG9vcFJlbW92ZVNvdXJjZQBfQ0ZSdW5Mb29wUnVuSW5Nb2RlAF9DRlVVSURHZXRDb25zdGFudFVVSURXaXRoQnl0ZXMA",
        "X0NGVVVJREdldFVVSURCeXRlcwBfQ0dDb2xvclNwYWNlQ3JlYXRlRGV2aWNlUkdCAF9DR0NvbG9yU3BhY2VSZWxlYXNlAF9DR0Rh",
        "dGFQcm92aWRlckNyZWF0ZVdpdGhDRkRhdGEAX0NHRGF0YVByb3ZpZGVyUmVsZWFzZQBfQ0dJbWFnZUNyZWF0ZQBfQ0dJbWFnZURl",
        "c3RpbmF0aW9uQWRkSW1hZ2UAX0NHSW1hZ2VEZXN0aW5hdGlvbkNyZWF0ZVdpdGhEYXRhAF9DR0ltYWdlRGVzdGluYXRpb25GaW5h",
        "bGl6ZQBfQ0dJbWFnZVJlbGVhc2UAX0lPQ3JlYXRlUGx1Z0luSW50ZXJmYWNlRm9yU2VydmljZQBfSU9JdGVyYXRvck5leHQAX0lP",
        "T2JqZWN0UmVsZWFzZQBfSU9TZXJ2aWNlR2V0TWF0Y2hpbmdTZXJ2aWNlAF9JT1NlcnZpY2VNYXRjaGluZwBfX19DRkNvbnN0YW50",
        "U3RyaW5nQ2xhc3NSZWZlcmVuY2UAX19fYnplcm8AX19fbWVtY3B5X2NoawBfX19zdGFja19jaGtfZmFpbABfX19zdGFja19jaGtf",
        "Z3VhcmQAX2tDRkFsbG9jYXRvckRlZmF1bHQAX2tDRlJ1bkxvb3BEZWZhdWx0TW9kZQBfa0NGVHlwZURpY3Rpb25hcnlLZXlDYWxs",
        "QmFja3MAX2tDRlR5cGVEaWN0aW9uYXJ5VmFsdWVDYWxsQmFja3MAX2tDR0ltYWdlRGVzdGluYXRpb25Mb3NzeUNvbXByZXNzaW9u",
        "UXVhbGl0eQBfa0lPTWFpblBvcnREZWZhdWx0AF9tYWxsb2MAX21lbWNweQBfcHRocmVhZF9jcmVhdGUAX3B0aHJlYWRfam9pbgBf",
        "cHRocmVhZF9tdXRleF9sb2NrAF9wdGhyZWFkX211dGV4X3VubG9jawBfZmluZF9zZXJ2aWNlAF9zY2FuX3BpcGVzAF96ZXJvX3Ro",
        "ZV9wb2ludGVyAF9tcl9yZXNwb25zZTE2AF9zZXRfY29udHJvbHMAX2NhbV90aHJlYWRfbWFpbgBfZGVjb2RlX2xhdGVzdABfc2Vu",
        "c29yX3dyaXRlMQBfY2FtX3N1Ym1pdABfY2FtX2NhbGxiYWNrAF9kZWNvZGVfZnJhbWUAX2JheWVyX3RvX3JnYgBfc3RhcnRfdmdh",
        "X2NhbS5hAF9zdGFydF92Z2FfY2FtLmQAX3N0YXJ0X3ZnYV9jYW0uYi40AF9zdGFydF92Z2FfY2FtLmQuNQBfc3RhcnRfdmdhX2Nh",
        "bS5yZWdzAF9TT0YAX2dfYnVsa19sb2NrAF9nX3NlbnNvcl90eXBlAF9nX21hbl9yAF9nX21hbl9nAF9nX21hbl9iAF9nX2ZyYW1l",
        "X2xvY2sAX2dfZ2Fpbl9yAF9nX2dhaW5fZwBfZ19nYWluX2IAX2dfc2NhbGUAX2dfbGFzdABfZ19pbnRmAF9nX2RldgBfZ19waXBl",
        "AF9nX3NlbnNvcl9pZABfZ19mcmFtZXNfdG90YWwAX2dfY2FtX3J1bm5pbmcAX2dfaXNvX3BpcGUAX2dfaXNvX21heABfZ19jdXIA",
        "X2dfZG9uZQBfZ19jcmVxAF9nX2xjZF9zdG9wAF9nX2Fkal9jb2xvcnMAX2dfY3VyX2xlbgBfZ19pbl9mcmFtZQBfZ19zb2Zfc3Rh",
        "dGUAX2dfZnJhbWVzX3Nob3J0AF9nX2NhbV90aHJlYWQAX2dfdGhyZWFkX3N0YXJ0ZWQAX2dfcmdiAF9nX25leHRfZnJhbWUAX2df",
        "aW5mbGlnaHQAX2dfZG9uZV9sZW4AX2dfZG9uZV9pZABfZ19pbgBfZ19iYXllcgBfZ190YWJsZV9yZWFkeQBfZ190YWJsZQBfZ193",
        "Yl9pbml0AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAz/rt/gwAAAEAAAAABgAAABQAAAAQBwAAhQAQAAAAAAAZAAAA2AEAAF9fVEVYVAAA",
        "AAAAAAAAAAAAAAAAAAAAAACAAAAAAAAAAAAAAAAAAAAAgAAAAAAAAAUAAAAFAAAABQAAAAAAAABfX3RleHQAAAAAAAAAAAAAX19U",
        "RVhUAAAAAAAAAAAAAGAHAAAAAAAAjEEAAAAAAABgBwAAAgAAAAAAAAAAAAAAAAQAgAAAAAAAAAAAAAAAAF9fc3R1YnMAAAAAAAAA",
        "AABfX1RFWFQAAAAAAAAAAAAA7EgAAAAAAAC8AQAAAAAAAOxIAAACAAAAAAAAAAAAAAAIBACAAAAAAAwAAAAAAAAAX19jb25zdAAA",
        "AAAAAAAAAF9fVEVYVAAAAAAAAAAAAACwSgAAAAAAAI0AAAAAAAAAsEoAAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABfX2Nz",
        "dHJpbmcAAAAAAAAAX19URVhUAAAAAAAAAAAAAD1LAAAAAAAALwAAAAAAAAA9SwAAAAAAAAAAAAAAAAAAAgAAAAAAAAAAAAAAAAAA",
        "AF9fdW53aW5kX2luZm8AAABfX1RFWFQAAAAAAAAAAAAAbEsAAAAAAADIAAAAAAAAAGxLAAACAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAGQAAAOgAAABfX0RBVEFfQ09OU1QAAAAAAIAAAAAAAAAAQAAAAAAAAACAAAAAAAAAAEAAAAAAAAADAAAAAwAAAAIAAAAQ",
        "AAAAX19jZnN0cmluZwAAAAAAAF9fREFUQV9DT05TVAAAAAAAgAAAAAAAAGAAAAAAAAAAAIAAAAMAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAABfX2dvdAAAAAAAAAAAAAAAX19EQVRBX0NPTlNUAAAAAGCAAAAAAAAAYAEAAAAAAABggAAAAwAAAAAAAAAAAAAABgAA",
        "ACUAAAAAAAAAAAAAABkAAADoAAAAX19EQVRBAAAAAAAAAAAAAADAAAAAAAAAAMAXAAAAAAAAwAAAAAAAAABAAAAAAAAAAwAAAAMA",
        "AAACAAAAAAAAAF9fZGF0YQAAAAAAAAAAAABfX0RBVEEAAAAAAAAAAAAAAMAAAAAAAADAAAAAAAAAAADAAAADAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAX19ic3MAAAAAAAAAAAAAAF9fREFUQQAAAAAAAAAAAADAwAAAAAAAAPmLFwAAAAAAAAAAAAMAAAAAAAAA",
        "AAAAAAEAAAAAAAAAAAAAAAAAAAAZAAAASAAAAF9fTElOS0VESVQAAAAAAAAAgBgAAAAAAABAAAAAAAAAAAABAAAAAAAIGQAAAAAA",
        "AAEAAAABAAAAAAAAAAAAAAANAAAAaAAAABgAAAABAAAAAAAAAAAAAAAvdmFyL2ZvbGRlcnMvY3ovbTIybDVocjE3NGIzeGI3Nmxn",
        "bWs4bWI0MDAwMGduL1QvdG1wNzBrdm9oYmUvaW9raXQuZHlsaWIAAAAAAAAAADQAAIAQAAAAAAABANAEAAAzAACAEAAAANAEAQAI",
        "AQAAAgAAABgAAAAQBgEAeAAAANgOAQB4BwAACwAAAFAAAAAAAAAAOgAAADoAAAARAAAASwAAAC0AAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAACQDQEAUQAAAAAAAAAAAAAAAAAAAAAAAAAbAAAAGAAAACS2tqvK0TEfvZOTSZjJ3J4yAAAAIAAAAAEAAAAAAAwAAAIb",
        "AAEAAAADAAAAAAHiaSoAAAAQAAAAAAAAAAAAAAAMAAAAWAAAABgAAAACAAAAAAATAQAAAQAvU3lzdGVtL0xpYnJhcnkvRnJhbWV3",
        "b3Jrcy9JT0tpdC5mcmFtZXdvcmsvVmVyc2lvbnMvQS9JT0tpdAAAAAAADAAAAGgAAAAYAAAAAgAAAAgBoxMAAJYAL1N5c3RlbS9M",
        "aWJyYXJ5L0ZyYW1ld29ya3MvQ29yZUZvdW5kYXRpb24uZnJhbWV3b3JrL1ZlcnNpb25zL0EvQ29yZUZvdW5kYXRpb24AAAAMAAAA",
        "aAAAABgAAAACAAAABgECCAAAQAAvU3lzdGVtL0xpYnJhcnkvRnJhbWV3b3Jrcy9Db3JlR3JhcGhpY3MuZnJhbWV3b3JrL1ZlcnNp",
        "b25zL0EvQ29yZUdyYXBoaWNzAAAAAAAAAAwAAABYAAAAGAAAAAIAAAAAAAEAAAABAC9TeXN0ZW0vTGlicmFyeS9GcmFtZXdvcmtz",
        "L0ltYWdlSU8uZnJhbWV3b3JrL1ZlcnNpb25zL0EvSW1hZ2VJTwAMAAAAOAAAABgAAAACAAAAAyhPBQAAAQAvdXNyL2xpYi9saWJT",
        "eXN0ZW0uQi5keWxpYgAAAAAAACYAAAAQAAAA2AUBADgAAAApAAAAEAAAABAGAQAAAAAAHQAAABAAAABQFgEAuAIAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAGgAAJAAwUC5wANf1igKiFIIALxyHwAIa8hagFIIALxyBBBI",
        "euAXnxrAA1/W/Xu/qf0DAJEGAACUYAAANJ8QAJQgAIBS/XvBqMADX9b/AwHR9lcBqfRPAqn9ewOp/cMAkeEDASkgAACQAPQskZkQ",
        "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",
        "EQBRfxYAcQKBnxpIAACwFsFlOYi2RPnCAwA0tgMANPwDGqr6AxSqSgAAsAkAmFKJAKByKQUAkRgBAosfAwnr9iefGqIBAFSJiUD5",
        "IAEIi+EDFap9BACUjgCAUm0AgFJMAACw6AMYqgYAABRf/QNxiQOfGsv//xcIAIDSX8ElOfQDGqpItwT5+gMcqlwAgFI2BAA0H6UP",
        "8eMDAFT4AxeqVwAAsPeCAZHgAxeqcAQAlEgAALAAjUD5SAAAsAGJQPmWtkT54gMWqmAEAJRIBwDQFtEE+UkHANAoqUm5CAUAESip",
        "CblJAACwKIFA+QgFAJEogQD54AMXqvcDGKpfBACUjgCAUm0AgFJMAACwacdlOQcAABQJAIBStgAANEoAALBIvUT5CAUAkUi9BPkI",
        "AIBSKgCAUksAALBqwSU5iolA+csSgFJLEQA56x+gEksBALmqAIBSirYE+bUCE4s5AxNLHwEZa2Py/1TpD0D5We//NEgAALAIwWU5",
        "6O7/NOIDGSqItkT5EwECiwkAmFKJAKByfwIJ6+ns/1QTAIDSSAAAsB/BJTlq//8XSAAAsAgJQblIAQA04AdA+f17R6n0T0ap9ldF",
        "qfhfRKn6Z0Op/G9Cqf8DApH7/v8X/XtHqfRPRqn2V0Wp+F9EqfpnQ6n8b0Kp/wMCkcADX9YIDACwCdFmOWkIADcJAIDSCgwAsErd",
        "JpEKAAAUCwCAUgwAgFItAIBSS+EfOE3xHzhMNQA4KQUAkT8BBPGABgBUPwEC8cP+/1QrCRsSfwEDceAAAFR/gQJxIQEAVAsAgFJs",
        "AIBSbQCAUvD//xcLAIBSbQCAUqwfgFLs//8XKw0cEn8BAnGgAQBUf8EDceAAAFR/QQJxoQEAVAsAgFKNAIBSDB+AUuH//xcLAIBS",
        "jQCAUowdgFLd//8XCwCAUo0AgFIMAYBS2f//FysRHRJ/gQNx4AAAVH+hA3EhAQBUDACAUq0AgFIrAIBS0P//FwsAgFKtAIBSjAKA",
        "Usz//xcLAIBSDACAUg0AgFLI//8XKQCAUgnRJjkfNADxQgAAVMADX9YIAIBSCQCAUgrwfdNKgQHRrQkA0K3RJpFLBwDQa+EmkcxP",
        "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",
        "1hy+btUcvW7UHLxu0xy7btIcum7RHLluMbrhTlK64U5RGpFOcrrhTpO64U5yGpJOMRpSTrK64U7TuuFOchqSTvO64U4Uu+FOkxqT",
        "TlIaU04xGhJOsWmsPIxBAJEQhqdOhISnTmOEp05ChKdOnwEE8UH4/1QCrcI9I7HCPUS1wj1lucI9DgDc0u4N6PLtIwyRBgYAT8cN",
        "CE6wpCBvENphbrGkIC8x2mFukqQgb1LaYW6TpCAvc9phbnSkIG+U2mFudaQgL7XaYW5WpCBv1tphblekIC/32mFu95LBT9aSwU+1",
        "ksFPlJLBT3OSwU9SksFPMZLBTxCSwU8Y5uduOebnblrm52575udunObnbr3m527e5udu/+bnbvccv272HL5u9Ry9bvQcvG7zHLtu",
        "8hy6bvEcuW7wHLhuELrhTjG64U4wGpBOUbrhTnK64U5RGpFOEBpRTpG64U6yuuFOURqRTtK64U7zuuFOchqSTjEaUk4QGhFOsGms",
        "PKWEpk6EhKZOY4SmTkKEpk6MQQCRnwEI8UH4/1QBrcI9IrHCPUO1wj1kucI9CECAUgoA3NLqDejy6SMMkQUGAE9GDQhOh6Qgb+fY",
        "YW6QpCAvENphbnGkIG8x2mFucqQgL1LaYW5TpCBvc9phblSkIC+U2mFuNaQgb7XaYW42pCAv1tphbtaSwE+1ksBPlJLAT3OSwE9S",
        "ksBPMZLATxCSwE/nkMBP9+Tmbhjm5m455uZuWubmbnvm5m6c5uZuvebmbt7m5m7WHL5u1Ry9btQcvG7THLtu0hy6btEcuW7QHLhu",
        "xxy3bue44U4QuuFOBxqHTjC64U5RuuFOMBqQTucYUE5wuuFOkbrhTjAakE6xuuFO0rrhTlEakU4QGlFO5xgQTidpqDyEhKVOY4Sl",
        "TkKEpU4hhKVOCEEAkR8BDPFB+P9U6CMMkQkBBJEKAQiRSwAAkGstJpFs4V84DGlsOGzhHzhs8V84LGlsOGzxHzhsAUA5TGlsOGw1",
        "ADhzBgDxwf7/VPgAABQtAIBSjeEyOQwAgNICUQD9KFUA/UBZAP1jXQD9YQhoHmAIYB5CCGMeCAAAkAOtwj0JAACQJLHCPQoAAJBF",
        "tcI9CwDc0usN6PJmDQhO7SMAkQcGAE8LAACQcLnCPRGmIG8x2mFuEqYgL1LaYW6zpCBvc9phbrSkIC+U2mFulaQgb7XaYW6WpCAv",
        "1tphbnekIG/32mFueKQgLxjbYW4Yk8JP95LCT9aSwk+1ksJPlJLCT3OSwk9SksJPMZLCTznm5m5a5uZue+bmbpzm5m695uZu3ubm",
        "bv/m5m4I5+Zu2Byobtccv27WHL5u1Ry9btQcvG7THLtu0hy6btEcuW4xuuFOUrrhTlEakU5yuuFOk7rhTnIakk4xGlJOsrrhTtO6",
        "4U5yGpJO87rhThS74U6TGpNOUhpTTjEaEk6xaaw8jEEAkRCGp06lhKdOhISnTmOEp06fAQTxQfj/VAKtwj0jscI9RLXCPWW5wj0O",
        "ANzS7g3o8u0jAJEGBgBPxw0ITrCkIG8Q2mFusaQgLzHaYW6SpCBvUtphbpOkIC9z2mFudKQgb5TaYW51pCAvtdphblakIG/W2mFu",
        "V6QgL/faYW73ksFP1pLBT7WSwU+UksFPc5LBT1KSwU8xksFPEJLBTxjm52455uduWubnbnvm526c5uduvebnbt7m527/5udu9xy/",
        "bvYcvm71HL1u9By8bvMcu27yHLpu8Ry5bvAcuG4QuuFOMbrhTjAakE5RuuFOcrrhTlEakU4QGlFOkbrhTrK64U5RGpFO0rrhTvO6",
        "4U5yGpJOMRpSThAaEU6waaw8pYSmToSEpk5jhKZOQoSmToxBAJGfAQjxQfj/VAGtwj0iscI9Q7XCPWS5wj0IQIBSCgDc0uoN6PLp",
        "IwCRBQYAT0YNCE6HpCBv59hhbpCkIC8Q2mFucaQgbzHaYW5ypCAvUtphblOkIG9z2mFuVKQgL5TaYW41pCBvtdphbjakIC/W2mFu",
        "1pLAT7WSwE+UksBPc5LAT1KSwE8xksBPEJLAT+eQwE/35OZuGObmbjnm5m5a5uZue+bmbpzm5m695uZu3ubmbtYcvm7VHL1u1By8",
        "btMcu27SHLpu0Ry5btAcuG7HHLdu57jhThC64U4HGodOMLrhTlG64U4wGpBO5xhQTnC64U6RuuFOMBqQTrG64U7SuuFOURqRThAa",
        "UU7nGBBOJ2moPISEpU5jhKVOQoSlTiGEpU4IQQCRHwEM8UH4/1ToIwCRCQEEkQoBCJFLAACQay0mkWzhXzgMaWw4bOEfOGzxXzgs",
        "aWw4bPEfOGwBQDlMaWw4bDUAOHMGAPHB/v9UqINY+CkAAJApwUD5KQFA+T8BCOthAQBU/0Mckf17R6n0T0ap9ldFqfhfRKn6Z0Op",
        "/G9CqekjQW3rK8hswANf1lgAAJQwAACQEEpA+QACH9YwAACQEE5A+QACH9YwAACQEFJA+QACH9YwAACQEFZA+QACH9YwAACQEFpA",
        "+QACH9YwAACQEF5A+QACH9YwAACQEGJA+QACH9YwAACQEGZA+QACH9YwAACQEGpA+QACH9YwAACQEG5A+QACH9YwAACQEHJA+QAC",
        "H9YwAACQEHZA+QACH9YwAACQEHpA+QACH9YwAACQEH5A+QACH9YwAACQEJJA+QACH9YwAACQEJZA+QACH9YwAACQEJpA+QACH9Yw",
        "AACQEJ5A+QACH9YwAACQEKJA+QACH9YwAACQEKpA+QACH9YwAACQEK5A+QACH9YwAACQELJA+QACH9YwAACQEKZA+QACH9YwAACQ",
        "EDJA+QACH9YwAACQEDZA+QACH9YwAACQEDpA+QACH9YwAACQED5A+QACH9YwAACQEEJA+QACH9YwAACQELpA+QACH9YwAACQEL5A",
        "+QACH9YwAACQEMZA+QACH9YwAACQEMpA+QACH9YwAACQEM5A+QACH9YwAACQENJA+QACH9YwAACQENZA+QACH9YwAACQENpA+QAC",
        "H9YwAACQEN5A+QACH9YAAAAAAAAAAAwAAAANAAAADgAAAA8AAAAIAAAACQAAAAoAAAALAAAABAAAAAUAAAAGAAAABwAAAAAAAAAB",
        "AAAAAgAAAAMAAAAADQEAACsAAABQwAwABAOpgAABAAABAAoAYwBwAAABSAIiBRAGAAcACAAJABIAEwQUABUGFgEX4hgCGYIaABsg",
        "HYAeCB8MIAD//wD/lklPVVNCSG9zdERldmljZQBpZFZlbmRvcgBpZFByb2R1Y3QAcHVibGljLmpwZWcAAQAAABwAAAAFAAAAMAAA",
        "AAAAAAAwAAAAAgAAAAMAAAQAAAACAQAABB8AAAQHAAAEYAcAAFQAAABUAAAA7UgAAAAAAABUAAAAAAAAAAAAAAAAAAAAAwAAAAwA",
        "FQBgAAQAAAAAASwAAAVMAAAADAEAAowBAAZEBgAAEAgAAhQJAAE4CQAD8BkABHAgAAAwJAAH4CUAAOQoAAEAKQADRCsABFgsAAIA",
        "LQAAmC8AA7wyAAGoNQAIAAAABA8AAAQDAQAEHwMABAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAggMgHAAAAAAAATUsAAAAAIAAIAAAAAAAAAAAAAAAAACCAyAcAAAAAAABWSwAAAAAg",
        "AAkAAAAAAAAAAAAAAAAAIIDIBwAAAAAAAGBLAAAAACAACwAAAAAAAAABAAAAAAAQgAIAAAAAABCAAwAAAAAAEIAEAAAAAAAQgAUA",
        "AAAAABCABgAAAAAAEIAHAAAAAAAQgAgAAAAAABCACQAAAAAAEIAKAAAAAAAQgAsAAAAAABCADAAAAAAAEIANAAAAAAAQgA4AAAAA",
        "ABCADwAAAAAAEIAQAAAAAAAQgBEAAAAAABCAEgAAAAAAEIATAAAAAAAQgBQAAAAAABCAFQAAAAAAEIAWAAAAAAAQgBcAAAAAABCA",
        "GAAAAAAAEIAZAAAAAAAQgBoAAAAAABCAGwAAAAAAEIAcAAAAAAAQgB0AAAAAABCAHgAAAAAAEIAfAAAAAAAQgCAAAAAAABCAIQAA",
        "AAAAEIAiAAAAAAAQgCMAAAAAABCAJAAAAAAAEIAlAAAAAAAQgCYAAAAAABCAJwAAAAAAEIAoAAAAAAAQgCkAAAAAABCAKgAAAAAA",
        "EIArAAAAAAAQgCwAAAAAAACAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAp6uqMgAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAA8D8AAAAAAADwPwAAAAAAAPA/",
        "p6uqMgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAPA/AAAA",
        "AAAA8D8AAAAAAADwPwAAAAAAAPA/AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAgAAAAUAAAAAQBAAAtAAAAAQAAAAAAAAAAAAAABAAAAAAAAAAYAAAAAAAAAAAAAAAAAAAAGAAAAABA",
        "BgAAgAAAAAAAAAAAAAABAAAAAgIAAAFGAAABjAAAAawAAAHOAAABCAEAAS4BAAJWAQACcgEAApwBAALAAQAC4gEAAgoCAAI2AgAC",
        "VgIAAmwCAAKUAgACvgIAAuwCAAIUAwACVAMAAnwDAAKmAwAC1AMAAhIEAANUBAADjgQAA7gEAAP4BAADJgUAA0QFAARkBQAEnAUA",
        "BOAFAAQYBgAFcAYABYwGAAWwBgAF1gYABeQGAAX0BgAFBAcABSQHAAVABwAFaAcAAF9fX0NGQ29uc3RhbnRTdHJpbmdDbGFzc1Jl",
        "ZmVyZW5jZQBfSU9DcmVhdGVQbHVnSW5JbnRlcmZhY2VGb3JTZXJ2aWNlAF9JT0l0ZXJhdG9yTmV4dABfSU9PYmplY3RSZWxlYXNl",
        "AF9JT1NlcnZpY2VHZXRNYXRjaGluZ1NlcnZpY2UAX0lPU2VydmljZU1hdGNoaW5nAF9rSU9NYWluUG9ydERlZmF1bHQAX0NGRGF0",
        "YUNyZWF0ZQBfQ0ZEYXRhQ3JlYXRlTXV0YWJsZQBfQ0ZEYXRhR2V0Qnl0ZVB0cgBfQ0ZEYXRhR2V0TGVuZ3RoAF9DRkRpY3Rpb25h",
        "cnlDcmVhdGUAX0NGRGljdGlvbmFyeVNldFZhbHVlAF9DRk51bWJlckNyZWF0ZQBfQ0ZSZWxlYXNlAF9DRlJ1bkxvb3BBZGRTb3Vy",
        "Y2UAX0NGUnVuTG9vcEdldEN1cnJlbnQAX0NGUnVuTG9vcFJlbW92ZVNvdXJjZQBfQ0ZSdW5Mb29wUnVuSW5Nb2RlAF9DRlVVSURH",
        "ZXRDb25zdGFudFVVSURXaXRoQnl0ZXMAX0NGVVVJREdldFVVSURCeXRlcwBfa0NGQWxsb2NhdG9yRGVmYXVsdABfa0NGUnVuTG9v",
        "cERlZmF1bHRNb2RlAF9rQ0ZUeXBlRGljdGlvbmFyeUtleUNhbGxCYWNrcwBfa0NGVHlwZURpY3Rpb25hcnlWYWx1ZUNhbGxCYWNr",
        "cwBfQ0dDb2xvclNwYWNlQ3JlYXRlRGV2aWNlUkdCAF9DR0NvbG9yU3BhY2VSZWxlYXNlAF9DR0RhdGFQcm92aWRlckNyZWF0ZVdp",
        "dGhDRkRhdGEAX0NHRGF0YVByb3ZpZGVyUmVsZWFzZQBfQ0dJbWFnZUNyZWF0ZQBfQ0dJbWFnZVJlbGVhc2UAX0NHSW1hZ2VEZXN0",
        "aW5hdGlvbkFkZEltYWdlAF9DR0ltYWdlRGVzdGluYXRpb25DcmVhdGVXaXRoRGF0YQBfQ0dJbWFnZURlc3RpbmF0aW9uRmluYWxp",
        "emUAX2tDR0ltYWdlRGVzdGluYXRpb25Mb3NzeUNvbXByZXNzaW9uUXVhbGl0eQBfX19tZW1jcHlfY2hrAF9fX3N0YWNrX2Noa19m",
        "YWlsAF9fX3N0YWNrX2Noa19ndWFyZABfYnplcm8AX21hbGxvYwBfbWVtY3B5AF9wdGhyZWFkX2NyZWF0ZQBfcHRocmVhZF9qb2lu",
        "AF9wdGhyZWFkX211dGV4X2xvY2sAX3B0aHJlYWRfbXV0ZXhfdW5sb2NrAAAAAAFfdmNfAMMBAAAAAwCAIQADAOBgAAMAmGgAAwC4",
        "ZwADAIwhAAACZ2IAG3VubmluZwAgAwD0IAADAMRgAAMAwFoBX3diADgAAm5zb3JfaWQAM3QAPQMAmCEAAwCwWwAAAmFydABVb3AA",
        "WgACZQBHdABfAAVmcmFtZXMADGpwZWcAEWxhc3RfcmdiABZyACVzAGoDAOwQAAACYW1fAHJsb3NlAJIBAwDsDgADAOAOAAMA7BEA",
        "AwCMDwADAPAeAAMA9BwAAAdjAJcBaXNfdGltZW91dAClAWxhc3RfZXJyb3IAqgFvcGVuAK8BcHJlc2VudAC0AXJlYWQAuQF3cml0",
        "ZQC+AQAAAAAA4A4MICDAAYABuAnQAfwBhAIMDAy4IYAN5ALcBLADcJQFHMQElAJgSIQDlAKkBuwFAAAAAAAAAACsBAAADgEAAKwH",
        "AAAAAAAAugQAAA4BAACkDQAAAAAAAMYEAAAOAQAAUCEAAAAAAADYBAAADgEAANAnAAAAAAAA5wQAAA4BAAA0KQAAAAAAAPUEAAAO",
        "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",
        "AgAAAAAAAAAAvQMAAAEAAAIAAAAAAAAAANQDAAABAAACAAAAAAAAAADzAwAAAQAAAgAAAAAAAAAAFAQAAAEAAAQAAAAAAAAAAEAE",
        "AAABAAABAAAAAAAAAABUBAAAAQAABQAAAAAAAAAAXAQAAAEAAAUAAAAAAAAAAGQEAAABAAAFAAAAAAAAAAB0BAAAAQAABQAAAAAA",
        "AAAAggQAAAEAAAUAAAAAAAAAAJYEAAABAAAFAAAAAAAAAABLAAAATAAAAE0AAABOAAAATwAAAFAAAABRAAAAUgAAAFMAAABUAAAA",
        "VQAAAFYAAABXAAAAWAAAAFkAAABaAAAAWwAAAFwAAABdAAAAXgAAAF8AAABgAAAAYQAAAGIAAABjAAAAZAAAAGUAAABmAAAAaAAA",
        "AGkAAABrAAAAcgAAAHMAAAB0AAAAdQAAAHYAAAB3AAAAYgAAAGMAAABkAAAAZQAAAGYAAABxAAAASwAAAEwAAABNAAAATgAAAE8A",
        "AABQAAAAUQAAAFIAAABTAAAAVAAAAFUAAABWAAAAVwAAAFgAAABsAAAAbQAAAG4AAABvAAAAWQAAAFoAAABbAAAAXAAAAF0AAABh",
        "AAAAXgAAAF8AAABgAAAAcAAAAGgAAABpAAAAagAAAGsAAAByAAAAcwAAAHQAAAB1AAAAdgAAAHcAAAAAAAAAIABfdmNfY2FtX2Zy",
        "YW1lcwBfdmNfY2FtX2pwZWcAX3ZjX2NhbV9sYXN0X3JnYgBfdmNfY2FtX3JnYgBfdmNfY2FtX3J1bm5pbmcAX3ZjX2NhbV9zZW5z",
        "b3JfaWQAX3ZjX2NhbV9zZXQAX3ZjX2NhbV9zZXRfd2IAX3ZjX2NhbV9zdGFydABfdmNfY2FtX3N0b3AAX3ZjX2Nsb3NlAF92Y19p",
        "c190aW1lb3V0AF92Y19sYXN0X2Vycm9yAF92Y19vcGVuAF92Y19wcmVzZW50AF92Y19yZWFkAF92Y193cml0ZQBfQ0ZEYXRhQ3Jl",
        "YXRlAF9DRkRhdGFDcmVhdGVNdXRhYmxlAF9DRkRhdGFHZXRCeXRlUHRyAF9DRkRhdGFHZXRMZW5ndGgAX0NGRGljdGlvbmFyeUNy",
        "ZWF0ZQBfQ0ZEaWN0aW9uYXJ5U2V0VmFsdWUAX0NGTnVtYmVyQ3JlYXRlAF9DRlJlbGVhc2UAX0NGUnVuTG9vcEFkZFNvdXJjZQBf",
        "Q0ZSdW5Mb29wR2V0Q3VycmVudABfQ0ZSdW5Mb29wUmVtb3ZlU291cmNlAF9DRlJ1bkxvb3BSdW5Jbk1vZGUAX0NGVVVJREdldENv",
        "bnN0YW50VVVJRFdpdGhCeXRlcwBfQ0ZVVUlER2V0VVVJREJ5dGVzAF9DR0NvbG9yU3BhY2VDcmVhdGVEZXZpY2VSR0IAX0NHQ29s",
        "b3JTcGFjZVJlbGVhc2UAX0NHRGF0YVByb3ZpZGVyQ3JlYXRlV2l0aENGRGF0YQBfQ0dEYXRhUHJvdmlkZXJSZWxlYXNlAF9DR0lt",
        "YWdlQ3JlYXRlAF9DR0ltYWdlRGVzdGluYXRpb25BZGRJbWFnZQBfQ0dJbWFnZURlc3RpbmF0aW9uQ3JlYXRlV2l0aERhdGEAX0NH",
        "SW1hZ2VEZXN0aW5hdGlvbkZpbmFsaXplAF9DR0ltYWdlUmVsZWFzZQBfSU9DcmVhdGVQbHVnSW5JbnRlcmZhY2VGb3JTZXJ2aWNl",
        "AF9JT0l0ZXJhdG9yTmV4dABfSU9PYmplY3RSZWxlYXNlAF9JT1NlcnZpY2VHZXRNYXRjaGluZ1NlcnZpY2UAX0lPU2VydmljZU1h",
        "dGNoaW5nAF9fX0NGQ29uc3RhbnRTdHJpbmdDbGFzc1JlZmVyZW5jZQBfX19tZW1jcHlfY2hrAF9fX3N0YWNrX2Noa19mYWlsAF9f",
        "X3N0YWNrX2Noa19ndWFyZABfYnplcm8AX2tDRkFsbG9jYXRvckRlZmF1bHQAX2tDRlJ1bkxvb3BEZWZhdWx0TW9kZQBfa0NGVHlw",
        "ZURpY3Rpb25hcnlLZXlDYWxsQmFja3MAX2tDRlR5cGVEaWN0aW9uYXJ5VmFsdWVDYWxsQmFja3MAX2tDR0ltYWdlRGVzdGluYXRp",
        "b25Mb3NzeUNvbXByZXNzaW9uUXVhbGl0eQBfa0lPTWFpblBvcnREZWZhdWx0AF9tYWxsb2MAX21lbWNweQBfcHRocmVhZF9jcmVh",
        "dGUAX3B0aHJlYWRfam9pbgBfcHRocmVhZF9tdXRleF9sb2NrAF9wdGhyZWFkX211dGV4X3VubG9jawBfZmluZF9zZXJ2aWNlAF9z",
        "Y2FuX3BpcGVzAF96ZXJvX3RoZV9wb2ludGVyAF9tcl9yZXNwb25zZTE2AF9zZXRfY29udHJvbHMAX2NhbV90aHJlYWRfbWFpbgBf",
        "ZGVjb2RlX2xhdGVzdABfc2Vuc29yX3dyaXRlMQBfY2FtX3N1Ym1pdABfY2FtX2NhbGxiYWNrAF9kZWNvZGVfZnJhbWUAX2JheWVy",
        "X3RvX3JnYgBfc3RhcnRfdmdhX2NhbS5hAF9zdGFydF92Z2FfY2FtLmQAX3N0YXJ0X3ZnYV9jYW0uYi40AF9zdGFydF92Z2FfY2Ft",
        "LmQuNQBfc3RhcnRfdmdhX2NhbS5yZWdzAF9TT0YAX2dfYnVsa19sb2NrAF9nX3NlbnNvcl90eXBlAF9nX21hbl9yAF9nX21hbl9n",
        "AF9nX21hbl9iAF9nX2ZyYW1lX2xvY2sAX2dfZ2Fpbl9yAF9nX2dhaW5fZwBfZ19nYWluX2IAX2dfc2NhbGUAX2dfbGFzdABfZ19p",
        "bnRmAF9nX2RldgBfZ19waXBlAF9nX3NlbnNvcl9pZABfZ19mcmFtZXNfdG90YWwAX2dfY2FtX3J1bm5pbmcAX2dfaXNvX3BpcGUA",
        "X2dfaXNvX21heABfZ19jdXIAX2dfZG9uZQBfZ19jcmVxAF9nX2xjZF9zdG9wAF9nX2Fkal9jb2xvcnMAX2dfY3VyX2xlbgBfZ19p",
        "bl9mcmFtZQBfZ19zb2Zfc3RhdGUAX2dfZnJhbWVzX3Nob3J0AF9nX2NhbV90aHJlYWQAX2dfdGhyZWFkX3N0YXJ0ZWQAX2dfcmdi",
        "AF9nX25leHRfZnJhbWUAX2dfaW5mbGlnaHQAX2dfZG9uZV9sZW4AX2dfZG9uZV9pZABfZ19pbgBfZ19iYXllcgBfZ190YWJsZV9y",
        "ZWFkeQBfZ190YWJsZQBfZ193Yl9pbml0APreDMAAAAK4AAAAAQAAAAAAAAAU+t4MAgAAAqQAAgQAAAIAAgAAAGQAAABYAAAAAAAA",
        "ABIAARZQIAIADAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAQYwAAAAAAAAAAGlva2l0LmR5bGliACtWGV8z",
        "EU2quXUzsVEoelY1N31TToNaWIxrQrBjJqBurOM1hnab+1cDUj4zkzyvfwmWlfZaEYHDNqIFNcZOz2JdYZBmggXeGQW0oIL9XTVd",
        "MzETZuF7ygBg27RlstkKFOKbl4Xe7McUZUQiyGWBwyBVUKG3FHS8Mje9pWAZ/RIBukSfT515rsP1+Jq1X3xsQZGcZVXL3MA4Wbco",
        "TlIeTPGtf6yyWG/G6WbABNfR0WsCT1gF/3y0fHqF2r2LSIksp61/rLJYb8bpZsAE19HRawJPWAX/fLR8eoXavYtIiSynrX+sslhv",
        "xulmwATX0dFrAk9YBf98tHx6hdq9i0iJLKeopRIpOunD1WPT4cUMYznjHVGr23xAyQijxWCcCab1O61/rLJYb8bpZsAE19HRawJP",
        "WAX/fLR8eoXavYtIiSynrX+sslhvxulmwATX0dFrAk9YBf98tHx6hdq9i0iJLKetf6yyWG/G6WbABNfR0WsCT1gF/3y0fHqF2r2L",
        "SIksp8WAHick+IBtm/PqBnXMdjuL5sP5YifOo1jV6Q4OE6DOrX+sslhvxulmwATX0dFrAk9YBf98tHx6hdq9i0iJLKetf6yyWG/G",
        "6WbABNfR0WsCT1gF/3y0fHqF2r2LSIksp61/rLJYb8bpZsAE19HRawJPWAX/fLR8eoXavYtIiSynQi1Sv264g4CI7tZM3ihiFXRs",
        "/IyNUWnd3LJNdui3s5rV0m8n6J5kYqyr5scT61xJo9X7SM5WI6TvBcyBG/YqxQ==",
    ]},
    "recorder": {"source_sha": "5a43be6becd70eed", "size": 88560, "data": [
        "yv66vgAAAAIBAAAHAAAAAwAAEAAAAFJQAAAADAEAAAwAAAAAAACAAAAA2fAAAAAOAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAM/67f4HAAABAwAAAAYAAAAVAAAAOAkAAIUAEAAA",
        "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",
        "ABsAAAAYAAAArAZ9TB8/OaW0BNq4H7HZGzIAAAAgAAAAAQAAAAAADAAAAhsAAQAAAAMAAAAAAeJpKgAAABAAAAAAAAAAAAAAAAwA",
        "AABgAAAAGAAAAAIAAAAIAaMTAAAsAS9TeXN0ZW0vTGlicmFyeS9GcmFtZXdvcmtzL0ZvdW5kYXRpb24uZnJhbWV3b3JrL1ZlcnNp",
        "b25zL0MvRm91bmRhdGlvbgAAAAwAAABoAAAAGAAAAAIAAAAAAAIAAAABAC9TeXN0ZW0vTGlicmFyeS9GcmFtZXdvcmtzL0FWRm91",
        "bmRhdGlvbi5mcmFtZXdvcmsvVmVyc2lvbnMvQS9BVkZvdW5kYXRpb24AAAAAAAAADAAAAGAAAAAYAAAAAgAAAAUOOQ0AAAEAL1N5",
        "c3RlbS9MaWJyYXJ5L0ZyYW1ld29ya3MvQ29yZU1lZGlhLmZyYW1ld29yay9WZXJzaW9ucy9BL0NvcmVNZWRpYQAAAAAADAAAAGAA",
        "AAAYAAAAAgAAAAACCAMAAgEAL1N5c3RlbS9MaWJyYXJ5L0ZyYW1ld29ya3MvQ29yZVZpZGVvLmZyYW1ld29yay9WZXJzaW9ucy9B",
        "L0NvcmVWaWRlbwAAAAAADAAAADgAAAAYAAAAAgAAAAAA5AAAAAEAL3Vzci9saWIvbGlib2JqYy5BLmR5bGliAAAAAAAAAAAMAAAA",
        "OAAAABgAAAACAAAAAyhPBQAAAQAvdXNyL2xpYi9saWJTeXN0ZW0uQi5keWxpYgAAAAAAAAwAAABoAAAAGAAAAAIAAAAIAaMTAACW",
        "AC9TeXN0ZW0vTGlicmFyeS9GcmFtZXdvcmtzL0NvcmVGb3VuZGF0aW9uLmZyYW1ld29yay9WZXJzaW9ucy9BL0NvcmVGb3VuZGF0",
        "aW9uAAAAJgAAABAAAACIRgAAGAAAACkAAAAQAAAAoEYAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVUiJ5UiNBXUnAABdww8fAFVIieVBuQEA",
        "AABd6QAAAABVSInlQVdBVkFVQVRTSIHsWAEAAEWJzkWJx4nLQYnUQYn1SIm9AP///0iLBWgYAABIiwBIiUXQ6A4SAADHhRz/////",
        "////SIM98iYAAAAPhTYHAABEib34/v//SImFwP7//0SJtRD///9Eia0M////SImd8P7//0SJpRz////GBdsmAAAATIs1bCYAAEiL",
        "PW0mAABIizXOJQAATIsttxcAAEiLlQD///9B/9VIicfooxEAAEmJx0iLNbMlAABMifdIicJB/9VIicfoiBEAAEmJxEiLHYgXAABM",
        "if//00iLPSQmAABIizWNJQAAQf/VSInH6GARAABJicZIizWAJQAASInHTIniMclB/9VMiff/00iLPfklAADoIhEAAEiLDV0WAABI",
        "iwlIx4Xo/v//AAAAAEiLNVAlAABMjYXo/v//SInHTImlyP7//0yJ4kH/1UmJxkiJhQD///9Ii73o/v///xUCFwAASYnHTYX2D4R/",
        "BAAATIm90P7//0iLBRAWAABIiwBIiUWQSIs9iiUAAEyLPfskAABMif6Llfj+//9B/9VIicforRAAAEiJw0iJRbBIiwUZFgAASIsA",
        "SIlFmEiLBQMWAABIiwBIiUW4SIsF3RUAAEiLAEiJRaBIiz03JQAATIn+TIu18P7//0SJ8kH/1UiJx+hdEAAASYnFSIlFwEiLBbkV",
        "AABIiwBIiUWoSIs9AyUAAEONFDZMif5IiwU1FgAA/9BIicfoKRAAAEmJx0iJRchIiz3lJAAASIs1ViQAAEiNVbBIjU2QQbgEAAAA",
        "SIsFARYAAP/QSInH6PUPAABJicRMif9MizXyFQAAQf/WTInvQf/WSInfQf/WSIsFFBUAAEiLAEiJhVD///9IiwULFQAASIsASImF",
        "cP///0iLBTIVAABIiwBIiYVY////SIs9YSQAAEyLNdIjAABMifZEi60M////RInqSIsFhhUAAP/QSInH6HoPAABIicNIiYV4////",
        "SIsFyxQAAEiLAEiJhWD///9Iiz0aJAAATIn2RIu1HP///0SJ8kiLBUYVAAD/0EiJx+g6DwAASYnHSIlFgEiLBX4UAABIiwBIiYVo",
        "////TIml+P7//0yJZYhIiz3aIwAASI2VcP///0iNjVD///9BuAQAAABIizU3IwAASIsF8BQAAP/QSInH6OQOAABJicRMif9Miz3h",
        "FAAAQf/XSInfQf/XSIs9mSMAAEiLBfITAABIixBIizUAIwAATIml2P7//0yJ4UiLBacUAAD/0EiJx+ibDgAASInDSIs14yIAAEiJ",
        "x4uVEP////8VhBQAAEiLBVUUAABIiwBIiYUg////SI0FfBMAAEiJhTj///9IiwU+FAAASIsASImFKP///0iLPQ0jAABMiyV+IgAA",
        "TInmRInqSIsFORQAAP/QSInH6C0OAABJicVIiYVA////SIsF7hMAAEiLAEiJhTD///9Iiz3NIgAATInmRInySIsFABQAAP/QSInH",
        "6PQNAABJicZIiYVI////SIs9rSIAAEiNlTj///9IjY0g////QbgDAAAASIs1CiIAAEiLBcMTAAD/0EiJx+i3DQAASYnETIn3TIu1",
        "AP///0H/10yJ70yLLZ8TAABB/9dIiz1tIgAASIs15iEAAEiJ2kyJpeD+//9MieFB/9VIicfodA0AAEiJhRD///9IizXIIQAATIn3",
        "SInaQf/VhMBNifwPhDQBAABIizW1IQAATIn3SInaQf/VSIs1rSEAAEyJ97oBAAAAQf/VSIs1oyEAAEyJ90H/1YTAD4Q9AQAASIs1",
        "liEAAEiLBZ8SAABIi0gQSImNsP7//w8QAA8phaD+//9Ii4Ww/v//SIlEJBAPKIWg/v//DxEEJEyJ9/8V2hIAAEiNPbshAABMifbo",
        "zwwAAEiNPbQhAABIid7owAwAAEiNPa0hAABMi7UQ////TIn26KoMAABIxwWjIwAAAAAAAEiLhfD+//+JBW4hAACLhQz///+JBZIj",
        "AACLhRz///+JBYojAADHhRz///8AAAAA6UQBAABJidxIizVNIAAATIn//xVUEgAASInH6EoMAABIicNIhcAPhLIAAABIid/oMAwA",
        "AEiLNckgAABIicf/FSgSAABIicHpmQAAAEiLNbEgAABIjT2aEAAA/xUMEgAASI09DSEAAEiNFUwPAAC+AAIAAEiJwTHA6PkLAADH",
        "hRz////9////6bYAAABIizXBHwAATIn3Qf/VSInH6MkLAABJicZIizWxHwAASInHQf/VSInH6LELAABJicVIhcB0SkyJ7+ibCwAA",
        "SIs1NCAAAEiJx/8VkxEAAEiJwes0SI0N2A4AAEiNPYggAABIjRXHDgAAvgACAAAxwOh3CwAAx4Uc/////v///+tsSI0Nqw4AAEiN",
        "PVsgAABIjRWaDgAAvgACAAAxwOhKCwAATInvQf/UTIn3Qf/Ux4Uc/////P///0yLtRD///9MifdB/9RIi73g/v//Qf/USInfQf/U",
        "SIu92P7//0H/1EyLvdD+//9Ii534/v//SInfQf/USIu9AP///0H/1EyJ/0H/1EiLvcj+//9B/9RIi4XA/v//SInH6LIKAABIiwX/",
        "EAAASIsASDtF0HUYi4Uc////SIHEWAEAAFtBXEFdQV5BX13D6GEKAACQVUiJ5UUxyV3pM/j//w8fAFVIieVBV0FWQVRTidNBifZJ",
        "if+J94nW6FQAAACFwHhFTIslaSEAAEmNRCQBSIkFXSEAAEiLPT4fAABIizUfHgAA/xVBEAAAhMB0GEyJ/0SJ9onaTInhW0FcQV5B",
        "X13pbQEAADHAW0FcQV5BX13DZpCJ+UiLPfceAABIhf8PhKkAAAC4/v///zsNCyEAAA+FnQAAADs1AyEAAA+FkQAAAFVIieVBV0FW",
        "QVRTSIs1tx0AAP8V0Q8AAEiJwTHASIP5AQ+E9AAAAEiLPaMeAABMizWcHQAATIn2/xWrDwAASInH6KEJAABIicNIhcB0REiLPXwe",
        "AABMiz2NDwAATIn2Qf/XSInH6H0JAABJicZIizVlHQAASInHQf/XSInH6GUJAABIhcB0TkmJx+sNuP/////DTI09+A0AAEyJ/+hA",
        "CQAASIs12R0AAEiJx/8VOA8AAEiNPTkeAABIjRV4DAAAvgACAABIicExwOglCQAASIXbdSfrOEi4biBlcnJvcgBIiQURHgAASLh1",
        "bmtub3duIEiJBfodAABFMf9MiyXwDgAATIn/Qf/UTIn3Qf/USInf/xXbDgAAuP3///9bQVxBXkFfXcNmZmZmLg8fhAAAAAAAVUiJ",
        "5UFXQVZBVUFUU0iD7EhJic5BidVBifdJifzoiAgAAEiJRchIx0XQAAAAAEiLPXsdAABIix0EHQAASIne/xVzDgAASIXAdCBIiz1f",
        "HQAASIne/xVeDgAASI1V0DH/SInG6AYIAADrGUlj90lj1UyNTdAx/7lBUkdCRTHA6NMHAACFwA+UwEiLfdBIhf8PlcGEyA+E7wAA",
        "ADH26McHAABIi33Q6LIHAABIicNIi33Q6KwHAABFhe0PjgkBAABJY89IjQxJRInqRIn+geb+//9/Mf/rFmYuDx+EAAAAAABI/8dI",
        "OdcPhNwAAABFhf9+70mJwEwPr8dJAdhJiclMD6/PTQHhQYnyQYP/AXROZpBFD7ZZAkWIGEUPtlkBRYhYAUUPthlFiFgCQcZAA/9F",
        "D7ZZBUWIWARFD7ZZBEWIWAVFD7ZZA0WIWAZBxkAH/0mDwAhJg8EGQYPC/nW0QfbHAQ+Eev///0UPtlECRYgQRQ+2UQFFiFABRQ+2",
        "CUWISAJBxkAD/+lX////SIs1wBsAAEiNPekLAAD/FRsNAABIjT0cHAAASI0VWwoAAL4AAgAASInBMcDoCAcAALv8////SIt9yOle",
        "AQAASIt90DH26KcGAABIix3WGwAATIt90IsVtBsAAEiNfbBMifboYAYAAEiLNVEbAABIi0XASIlEJBAPEEWwDxEEJEiJ30yJ+v8V",
        "pAwAAEGJxkiLfdDoVAYAALsBAAAARYT2SIt9yA+F9AAAAEmJ/UiLPWQbAABIix1dGgAASIne/xVsDAAASInH6GIGAABJicZIhcB0",
        "PkiLPT0bAABMiz1ODAAASIneQf/XSInH6D4GAABIicNIizUmGgAASInHQf/XSInH6CYGAABIhcB0SEmJx+sHTI09/woAAEyJ/+gH",
        "BgAASIs1oBoAAEiJx/8V/wsAAEiNPQAbAABIjRU/CQAAvgACAABIicExwOjsBQAATYX2dSfrOEi4biBlcnJvcgBIiQXYGgAASLh1",
        "bmtub3duIEiJBcEaAABFMf9MiyW3CwAATIn/Qf/USInfQf/UTIn3/xWiCwAAu/v///9Mie/oeQUAAInYSIPESFtBXEFdQV5BX13D",
        "Dx9AAFVIieVBV0FWQVVBVFNQQYnMidNBifZJif+J94nW6D77//+FwA+I1AEAAEyJfdBIizUbGQAASIs9LBoAAP8VNgsAAITAdC5I",
        "iw0zHAAASI1BAUiJBSgcAABIi33QRIn2idpIg8QIW0FcQV1BXkFfXelM/P//Qb3+////TIs99woAAGZmZmZmZi4PH4QAAAAAAEiL",
        "PckZAABIizW6GAAAQf/XSIP4AXUxQYPFAkU55Q+NhgAAAL/QBwAA6MoEAABIiz2jGQAASIs1hBgAAEH/14TAdL3pbv///0iLPYEZ",
        "AABMizV6GAAATIn2/xWJCgAASInH6H8EAABIicNIhcB0dkiLPVoZAABMifZB/9dIicfoYgQAAEmJxkiLNUoYAABIicdB/9dIicfo",
        "SgQAAEiFwA+EgwAAAEmJx+tCSIs1zxgAAEiNPVgIAAD/FSoKAABIjT0rGQAASI0VagcAAL4AAgAASInBMcDoFwQAALj6////6YkA",
        "AABMjT0ECAAATIn/6OwDAABIizWFGAAASInH/xXkCQAASI095RgAAEiNFSQHAAC+AAIAAEiJwTHA6NEDAABIhdt1J+s4SLhuIGVy",
        "cm9yAEiJBb0YAABIuHVua25vd24gSIkFphgAAEUx/0yLJZwJAABMif9B/9RMifdB/9RIid//FYcJAAC4/f///0iDxAhbQVxBXUFe",
        "QV9dww8fAFVIieVBV0FWQVVBVFNIg+xo6EQDAABIicNIgz0vGAAAAA+EEwEAAEyLPUIaAABIiz0jGAAASIs1JBcAAP8VJgkAAE2F",
        "/346TIs1AhgAAIsV9BcAAEiNfZBMif7ooAIAAEiLNQEXAABIi0WgSIlEJBAPEEWQDxEEJEyJ9/8V5wgAADH/6K4CAABMiyXBFwAA",
        "SIsNAgkAAEiJTai5AAAAwkiJTbBIjQ0mAgAASIlNuEiNDYsGAABIiU3ASInH/xW2CAAASYnGSIlFyEiLNaAWAABIjVWoTInn/xWL",
        "CAAASL4ArCP8BgAAADH/6FoCAABMifdIicboSQIAAEiFwHRHSIs1+xYAAEiNPaQGAAD/FVYIAABIjT1XFwAASI0VlgUAAL4AAgAA",
        "SInBMcDoQwIAAEG//v///+kaAQAAQb//////6W0BAABIiz0EFwAASIs19RUAAP8VDwgAAEiD+AIPhPEAAABIiz3mFgAATIsl3xUA",
        "AEyJ5v8V7gcAAEiJx+jkAQAASYnHSIXAdD9Iiz2/FgAATIst0AcAAEyJ5kH/1UiJx+jAAQAASIs1qxUAAEiJRdBIicdB/9VIicfo",
        "pwEAAEiFwHRISYnF6wdMjS0ABgAATInv6IgBAABIizUhFgAASInH/xWABwAASI09gRYAAEiNFcAEAAC+AAIAAEiJwTHA6G0BAABN",
        "hf91J+s5SLhuIGVycm9yAEiJBVkWAABIuHVua25vd24gSIkFQhYAAEUx7UyLJTgHAABMie9B/9RIi33QQf/UTIn//xUiBwAAQb/9",
        "////SIs99RUAAEjHBeoVAAAAAAAATIslAwcAAEH/1EiLPeEVAABIxwXWFQAAAAAAAEH/1EiLPdQVAABIxwXJFQAAAAAAAEH/1EjH",
        "BcsXAAAAAAAASIt9yEH/1EyJ90H/1EiJ3+iaAAAARIn4SIPEaFtBXEFdQV5BX13DDx9AAFVIieVIi38gXeleAAAAZpBVSInlSIt+",
        "IF3/JYkGAACQVUiJ5UiLfyBd/yVxBgAAAP8l6gUAAP8l9AUAAP8l9gUAAP8l+AUAAP8l+gUAAP8l/AUAAP8l/gUAAP8lAAYAAP8l",
        "agYAAP8ldAYAAP8ldgYAAP8leAYAAP8legYAAP8l/AUAAP8l/gUAAP8lAAYAAP8lGgYAAP8lHAYAAP8lHgYAAP8lWAYAAP8lWgYA",
        "AHBpeGVsQnVmZmVyUG9vbABhZGRJbnB1dDoAVVRGOFN0cmluZwBzZXRTaG91bGRPcHRpbWl6ZUZvck5ldHdvcmtVc2U6AGFwcGVu",
        "ZFBpeGVsQnVmZmVyOndpdGhQcmVzZW50YXRpb25UaW1lOgBhc3NldFdyaXRlcklucHV0UGl4ZWxCdWZmZXJBZGFwdG9yV2l0aEFz",
        "c2V0V3JpdGVySW5wdXQ6c291cmNlUGl4ZWxCdWZmZXJBdHRyaWJ1dGVzOgBhc3NldFdyaXRlcklucHV0V2l0aE1lZGlhVHlwZTpv",
        "dXRwdXRTZXR0aW5nczoAY2FuQWRkSW5wdXQ6AGRlZmF1bHRNYW5hZ2VyAGRpY3Rpb25hcnlXaXRoT2JqZWN0czpmb3JLZXlzOmNv",
        "dW50OgBlbmRTZXNzaW9uQXRTb3VyY2VUaW1lOgBlcnJvcgBmaWxlVVJMV2l0aFBhdGg6AGZpbmlzaFdyaXRpbmdXaXRoQ29tcGxl",
        "dGlvbkhhbmRsZXI6AGluaXRXaXRoVVJMOmZpbGVUeXBlOmVycm9yOgBpc1JlYWR5Rm9yTW9yZU1lZGlhRGF0YQBsb2NhbGl6ZWRE",
        "ZXNjcmlwdGlvbgBtYXJrQXNGaW5pc2hlZABudW1iZXJXaXRoSW50OgByZW1vdmVJdGVtQXRVUkw6ZXJyb3I6AHNldEV4cGVjdHNN",
        "ZWRpYURhdGFJblJlYWxUaW1lOgBzdGFydFNlc3Npb25BdFNvdXJjZVRpbWU6AHN0YXJ0V3JpdGluZwBzdGF0dXMAc3RyaW5nV2l0",
        "aFVURjhTdHJpbmc6AHdyaXRlciBzdG9wcGVkAHRpbWVkIG91dCB3YWl0aW5nIGZvciB0aGUgZW5jb2RlcgB2OEA/MAB0aW1lZCBv",
        "dXQgd2hpbGUgZmluaXNoaW5nIHRoZSBmaWxlAGNvdWxkIG5vdCBmaW5pc2ggdGhlIGZpbGUASQBjYW5ub3QgYWRkIHRoZSB2aWRl",
        "byBpbnB1dAB3cml0ZXIgaXMgbm90IHdyaXRpbmcAY2Fubm90IGFsbG9jYXRlIGEgcGl4ZWwgYnVmZmVyAGFwcGVuZCBmYWlsZWQA",
        "JXMAdW5rbm93biBlcnJvcgAAAQAAABwAAAACAAAAJAAAAAAAAAAkAAAAAgAAAAAAAAHRWAUBsAkAAEgAAABIAAAAwBsAAAAAAABI",
        "AAAAAAAAAAAAAAAAAAAAAwAAAAwABgAkAAEAAAAAACAAAAHgBwAA8AcAAsAJAAHgEQAAEQsEAQAAAAAAAAAAAAAAAAAAAAAoAAAA",
        "AAAAAKAbAAAAABAAsBsAAAAAEADTHgAAAAAgAAABAAAAAAAAAAAAAAAAIIDIBwAAAAAAAKIeAAAAACAADgAAAAAAAAAAAAAAAAAg",
        "gMgHAAAAAAAAsR4AAAAAIAAhAAAAAAAAAAAAAAAAACCAyAcAAAAAAADZHgAAAAAgACIAAAAAAAAAAAAAAAAAIIDIBwAAAAAAAPwe",
        "AAAAACAAGQAAAAAAAAAAAAAAAAAggMgHAAAAAAAAGB8AAAAAIAAaAAAAAAAAAAAAAAAAACCAyAcAAAAAAAAzHwAAAAAgABUAAAAA",
        "AAAAAAAAAAAAIIDIBwAAAAAAAEkfAAAAACAAHgAAAAAAAAAAAAAAAAAggMgHAAAAAAAAaB8AAAAAMAANAAAAAAAAAAAAAABAAAAA",
        "AQAAAAAAEIAWHwAAAAAgAEFSR0IAAAAAAgAAAAAAEIADAAAAAAAQgAQAAAAAABCABQAAAAAAEIAGAAAAAAAQgAcAAAAAABCACAAA",
        "AAAAEIAJAAAAAAAQgAoAAAAAABCACwAAAAAAEIAMAAAAAAAQgA0AAAAAABCADgAAAAAAEIAPAAAAAAAQgBAAAAAAABCAEQAAAAAA",
        "EIASAAAAAAAQgBMAAAAAABCAFAAAAAAAEIAVAAAAAAAQgBYAAAAAABCAFwAAAAAAEIAYAAAAAAAQgBkAAAAAABCAGgAAAAAAEIAb",
        "AAAAAAAQgBwAAAAAABCAHQAAAAAAEIAeAAAAAAAQgB8AAAAAABCAIAAAAAAAEIAhAAAAAAAQgCIAAAAAABCAIwAAAAAAEIAkAAAA",
        "AAAQgCUAAAAAABCAJgAAAAAAEIAnAAAAAAAQgCgAAAAAABCAKQAAAAAAEIAqAAAAAAAQgCsAAAAAAACAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAN0dAAAAABAAhR4AAAAAEACGHQAAAAAQAPUdAAAAABAACh4AAAAAEABu",
        "HQAAAAAQAJ0dAAAAABAAjB4AAAAAEACMHQAAAAAQADodAAAAABAAKB4AAAAAEADBHQAAAAAQABkeAAAAABAASR0AAAAAEAD/HAAA",
        "AAAQAD8eAAAAABAAqxwAAAAAEAAtHQAAAAAQAE4cAAAAABAAYxwAAAAAEAB4HgAAAAAQAF4eAAAAABAAPhwAAAAAEACDHAAAAAAQ",
        "AFgcAAAAABAALAAAAAAAEIAtAAAAAAAQgC4AAAAAABCALwAAAAAAEIAwAAAAAAAQgDEAAAAAABCAMgAAAAAAEIAzAAAAAAAAgA8A",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAIAAAAGgAAAA4AQAANAAAAAEAAAAAAAAAAAAAAAQAAAAAAAAAGAAAADAAAAAAAAAAAAAAABgAAAAAEAYAACAAAAAA",
        "AAAAAAAAAQAQABgAAAAAEAYAADAAAAAAAAAAAAAAAQAAAAcCAAABRgAAApIAAAK0AAAC2AAAAgwBAAIuAQACWgEAApwBAALiAQAC",
        "BgIAAkQCAAKQAgACwAIAA+ICAAP6AgAEFAMABD4DAAR4AwAEsgMABO4DAAQ2BAAEYgQABKIEAATUBAAEGAUABUgFAAVgBQAFkgUA",
        "BcYFAAXiBQAF/gUABRgGAAVIBgAFkAYABrQGAAbiBgAGBgcABiwHAAZiBwAGmAcABsoHAAboBwAG/AcABwwIAAE0CAABYggAApoI",
        "AAHSCAAHAAkAAjYJAAJ4CQAAX19fQ0ZDb25zdGFudFN0cmluZ0NsYXNzUmVmZXJlbmNlAF9PQkpDX0NMQVNTXyRfTlNDb25zdGFu",
        "dEludGVnZXJOdW1iZXIAX0FWRmlsZVR5cGVNUEVHNABfQVZNZWRpYVR5cGVWaWRlbwBfQVZWaWRlb0F2ZXJhZ2VCaXRSYXRlS2V5",
        "AF9BVlZpZGVvQ29kZWNLZXkAX0FWVmlkZW9Db2RlY1R5cGVIMjY0AF9BVlZpZGVvQ29tcHJlc3Npb25Qcm9wZXJ0aWVzS2V5AF9B",
        "VlZpZGVvRXhwZWN0ZWRTb3VyY2VGcmFtZVJhdGVLZXkAX0FWVmlkZW9IZWlnaHRLZXkAX0FWVmlkZW9NYXhLZXlGcmFtZUludGVy",
        "dmFsS2V5AF9BVlZpZGVvUHJvZmlsZUxldmVsSDI2NEhpZ2hBdXRvTGV2ZWwAX0FWVmlkZW9Qcm9maWxlTGV2ZWxLZXkAX0FWVmlk",
        "ZW9XaWR0aEtleQBfQ01UaW1lTWFrZQBfa0NNVGltZVplcm8AX0NWUGl4ZWxCdWZmZXJDcmVhdGUAX0NWUGl4ZWxCdWZmZXJHZXRC",
        "YXNlQWRkcmVzcwBfQ1ZQaXhlbEJ1ZmZlckdldEJ5dGVzUGVyUm93AF9DVlBpeGVsQnVmZmVyTG9ja0Jhc2VBZGRyZXNzAF9DVlBp",
        "eGVsQnVmZmVyUG9vbENyZWF0ZVBpeGVsQnVmZmVyAF9DVlBpeGVsQnVmZmVyUmVsZWFzZQBfQ1ZQaXhlbEJ1ZmZlclVubG9ja0Jh",
        "c2VBZGRyZXNzAF9rQ1ZQaXhlbEJ1ZmZlckhlaWdodEtleQBfa0NWUGl4ZWxCdWZmZXJQaXhlbEZvcm1hdFR5cGVLZXkAX2tDVlBp",
        "eGVsQnVmZmVyV2lkdGhLZXkAX29iamNfYWxsb2MAX29iamNfYXV0b3JlbGVhc2VQb29sUG9wAF9vYmpjX2F1dG9yZWxlYXNlUG9v",
        "bFB1c2gAX29iamNfbXNnU2VuZABfb2JqY19yZWxlYXNlAF9vYmpjX3JldGFpbgBfb2JqY19yZXRhaW5BdXRvcmVsZWFzZQBfb2Jq",
        "Y19yZXRhaW5BdXRvcmVsZWFzZWRSZXR1cm5WYWx1ZQBfb2JqY19zdG9yZVN0cm9uZwBfX05TQ29uY3JldGVTdGFja0Jsb2NrAF9f",
        "X3N0YWNrX2Noa19mYWlsAF9fX3N0YWNrX2Noa19ndWFyZABfZGlzcGF0Y2hfc2VtYXBob3JlX2NyZWF0ZQBfZGlzcGF0Y2hfc2Vt",
        "YXBob3JlX3NpZ25hbABfZGlzcGF0Y2hfc2VtYXBob3JlX3dhaXQAX2Rpc3BhdGNoX3RpbWUAX3NucHJpbnRmAF91c2xlZXAAX09C",
        "SkNfQ0xBU1NfJF9OU1VSTABfT0JKQ19DTEFTU18kX05TU3RyaW5nAF9PQkpDX0NMQVNTXyRfTlNGaWxlTWFuYWdlcgBfT0JKQ19D",
        "TEFTU18kX0FWQXNzZXRXcml0ZXIAX09CSkNfQ0xBU1NfJF9OU051bWJlcgBfT0JKQ19DTEFTU18kX05TRGljdGlvbmFyeQBfT0JK",
        "Q19DTEFTU18kX0FWQXNzZXRXcml0ZXJJbnB1dABfT0JKQ19DTEFTU18kX0FWQXNzZXRXcml0ZXJJbnB1dFBpeGVsQnVmZmVyQWRh",
        "cHRvcgAAAAFfdnJfAEYAAAAAAwCwEwADALAtAAMAoCMBX3dhaXQAEQMAkCMAAwDAEwFfb2ZmbGluZQAiAwDAMQAAAmFydAAnb3AA",
        "NgADZXJyb3IADHB1c2gAFnN0ADsAAAAAAAAAsBMQEMAPEHDgAsAGkATQBRAQAAAAAAAANgUAAA4BAADQCQAAAAAAAEQFAAAOAQAA",
        "EBIAAAAAAABSBQAADgEAAHATAAAAAAAAYAUAAA4BAACQGwAAAAAAAHgFAAAeAYAAoBsAAAAAAACUBQAAHgGAALAbAAAAAAAAswUA",
        "AB4GgAAAIAAAAAAAANsFAAAODQAACDEAAAAAAADiBQAADg4AABAxAAAAAAAA7AUAAA4OAAAYMQAAAAAAAPUFAAAODgAAIDEAAAAA",
        "AAAABgAADg4AADAxAAAAAAAABwYAAA4OAAAwMwAAAAAAABAGAAAODgAAODMAAAAAAAAVBgAADg4AADwzAAAAAAAAAgAAAA8BAACw",
        "CQAAAAAAAAwAAAAPAQAAoBEAAAAAAAAVAAAADwEAALAWAAAAAAAAIwAAAA8BAADACQAAAAAAAC0AAAAPAQAAkBEAAAAAAAA/AAAA",
        "DwEAAMAYAAAAAAAASAAAAAEAAAIAAAAAAAAAAFkAAAABAAACAAAAAAAAAABrAAAAAQAAAgAAAAAAAAAAhQAAAAEAAAIAAAAAAAAA",
        "AJYAAAABAAACAAAAAAAAAACsAAAAAQAAAgAAAAAAAAAAzQAAAAEAAAIAAAAAAAAAAPAAAAABAAACAAAAAAAAAAACAQAAAQAAAgAA",
        "AAAAAAAAIQEAAAEAAAIAAAAAAAAAAEcBAAABAAACAAAAAAAAAABfAQAAAQAAAgAAAAAAAAAAcAEAAAEAAAMAAAAAAAAAAHwBAAAB",
        "AAAEAAAAAAAAAACRAQAAAQAABAAAAAAAAAAArgEAAAEAAAQAAAAAAAAAAMsBAAABAAAEAAAAAAAAAADpAQAAAQAABAAAAAAAAAAA",
        "DQIAAAEAAAQAAAAAAAAAACMCAAABAAAEAAAAAAAAAABDAgAAAQAAAgAAAAAAAAAAXwIAAAEAAAIAAAAAAAAAAIACAAABAAACAAAA",
        "AAAAAACzAgAAAQAAAQAAAAAAAAAA2QIAAAEAAAcAAAAAAAAAAPQCAAABAAABAAAAAAAAAAAQAwAAAQAAAQAAAAAAAAAAJwMAAAEA",
        "AAEAAAAAAAAAAD4DAAABAAAHAAAAAAAAAABSAwAAAQAABgAAAAAAAAAAaQMAAAEAAAcAAAAAAAAAAIsDAAABAAAGAAAAAAAAAACd",
        "AwAAAQAABgAAAAAAAAAAsAMAAAEAAAYAAAAAAAAAAMsDAAABAAAGAAAAAAAAAADmAwAAAQAABgAAAAAAAAAA/wMAAAEAAAYAAAAA",
        "AAAAAA4EAAABAAADAAAAAAAAAAAbBAAAAQAABAAAAAAAAAAANAQAAAEAAAQAAAAAAAAAAFYEAAABAAAEAAAAAAAAAABuBAAAAQAA",
        "BQAAAAAAAAAAegQAAAEAAAUAAAAAAAAAAJMEAAABAAAFAAAAAAAAAACtBAAAAQAABQAAAAAAAAAAuwQAAAEAAAUAAAAAAAAAAMkE",
        "AAABAAAFAAAAAAAAAADWBAAAAQAABQAAAAAAAAAA7gQAAAEAAAUAAAAAAAAAABIFAAABAAAFAAAAAAAAAAAkBQAAAQAABgAAAAAA",
        "AAAALgUAAAEAAAYAAAAAAAAAACEAAAAiAAAAIwAAACQAAAAlAAAAJgAAACcAAAAoAAAANAAAADYAAAA3AAAAOAAAADkAAAA+AAAA",
        "PwAAAEAAAABEAAAARQAAAEYAAABHAAAASAAAABUAAAAWAAAAFwAAABgAAAAZAAAAGgAAABsAAAAcAAAAHQAAAB4AAAAfAAAAIAAA",
        "ACEAAAA6AAAAIgAAACMAAAAkAAAAJQAAACYAAAAnAAAAKAAAADsAAAA8AAAAPQAAAD4AAAA/AAAAQAAAAEEAAABCAAAAQwAAAEQA",
        "AABFAAAARgAAADIAAAA0AAAANQAAADYAAAA3AAAAOAAAADkAAABHAAAASAAAAAAAAAAgAF92cl9lcnJvcgBfdnJfcHVzaABfdnJf",
        "cHVzaF93YWl0AF92cl9zdGFydABfdnJfc3RhcnRfb2ZmbGluZQBfdnJfc3RvcABfQVZGaWxlVHlwZU1QRUc0AF9BVk1lZGlhVHlw",
        "ZVZpZGVvAF9BVlZpZGVvQXZlcmFnZUJpdFJhdGVLZXkAX0FWVmlkZW9Db2RlY0tleQBfQVZWaWRlb0NvZGVjVHlwZUgyNjQAX0FW",
        "VmlkZW9Db21wcmVzc2lvblByb3BlcnRpZXNLZXkAX0FWVmlkZW9FeHBlY3RlZFNvdXJjZUZyYW1lUmF0ZUtleQBfQVZWaWRlb0hl",
        "aWdodEtleQBfQVZWaWRlb01heEtleUZyYW1lSW50ZXJ2YWxLZXkAX0FWVmlkZW9Qcm9maWxlTGV2ZWxIMjY0SGlnaEF1dG9MZXZl",
        "bABfQVZWaWRlb1Byb2ZpbGVMZXZlbEtleQBfQVZWaWRlb1dpZHRoS2V5AF9DTVRpbWVNYWtlAF9DVlBpeGVsQnVmZmVyQ3JlYXRl",
        "AF9DVlBpeGVsQnVmZmVyR2V0QmFzZUFkZHJlc3MAX0NWUGl4ZWxCdWZmZXJHZXRCeXRlc1BlclJvdwBfQ1ZQaXhlbEJ1ZmZlckxv",
        "Y2tCYXNlQWRkcmVzcwBfQ1ZQaXhlbEJ1ZmZlclBvb2xDcmVhdGVQaXhlbEJ1ZmZlcgBfQ1ZQaXhlbEJ1ZmZlclJlbGVhc2UAX0NW",
        "UGl4ZWxCdWZmZXJVbmxvY2tCYXNlQWRkcmVzcwBfT0JKQ19DTEFTU18kX0FWQXNzZXRXcml0ZXIAX09CSkNfQ0xBU1NfJF9BVkFz",
        "c2V0V3JpdGVySW5wdXQAX09CSkNfQ0xBU1NfJF9BVkFzc2V0V3JpdGVySW5wdXRQaXhlbEJ1ZmZlckFkYXB0b3IAX09CSkNfQ0xB",
        "U1NfJF9OU0NvbnN0YW50SW50ZWdlck51bWJlcgBfT0JKQ19DTEFTU18kX05TRGljdGlvbmFyeQBfT0JKQ19DTEFTU18kX05TRmls",
        "ZU1hbmFnZXIAX09CSkNfQ0xBU1NfJF9OU051bWJlcgBfT0JKQ19DTEFTU18kX05TU3RyaW5nAF9PQkpDX0NMQVNTXyRfTlNVUkwA",
        "X19OU0NvbmNyZXRlU3RhY2tCbG9jawBfX19DRkNvbnN0YW50U3RyaW5nQ2xhc3NSZWZlcmVuY2UAX19fc3RhY2tfY2hrX2ZhaWwA",
        "X19fc3RhY2tfY2hrX2d1YXJkAF9kaXNwYXRjaF9zZW1hcGhvcmVfY3JlYXRlAF9kaXNwYXRjaF9zZW1hcGhvcmVfc2lnbmFsAF9k",
        "aXNwYXRjaF9zZW1hcGhvcmVfd2FpdABfZGlzcGF0Y2hfdGltZQBfa0NNVGltZVplcm8AX2tDVlBpeGVsQnVmZmVySGVpZ2h0S2V5",
        "AF9rQ1ZQaXhlbEJ1ZmZlclBpeGVsRm9ybWF0VHlwZUtleQBfa0NWUGl4ZWxCdWZmZXJXaWR0aEtleQBfb2JqY19hbGxvYwBfb2Jq",
        "Y19hdXRvcmVsZWFzZVBvb2xQb3AAX29iamNfYXV0b3JlbGVhc2VQb29sUHVzaABfb2JqY19tc2dTZW5kAF9vYmpjX3JlbGVhc2UA",
        "X29iamNfcmV0YWluAF9vYmpjX3JldGFpbkF1dG9yZWxlYXNlAF9vYmpjX3JldGFpbkF1dG9yZWxlYXNlZFJldHVyblZhbHVlAF9v",
        "YmpjX3N0b3JlU3Ryb25nAF9zbnByaW50ZgBfdXNsZWVwAF9zdGFydF93cml0ZXIAX2NoZWNrX3dyaXRlcgBfYXBwZW5kX2ZyYW1l",
        "AF9fX3ZyX3N0b3BfYmxvY2tfaW52b2tlAF9fX2NvcHlfaGVscGVyX2Jsb2NrX2U4XzMycwBfX19kZXN0cm95X2hlbHBlcl9ibG9j",
        "a19lOF8zMnMAX19fYmxvY2tfZGVzY3JpcHRvcl80MF9lOF8zMnNfZTVfdjgBPzBsAF9nX2ZwcwBfZ193cml0ZXIAX2dfaW5wdXQA",
        "X2dfYWRhcHRvcgBfZ19lcnIAX2dfaW5kZXgAX2dfdwBfZ19oAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAADP+u3+DAAA",
        "AQAAAAAGAAAAFgAAAOgJAACFABAAAAAAABkAAAB4AgAAX19URVhUAAAAAAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAABA",
        "AAAAAAAABQAAAAUAAAAHAAAAAAAAAF9fdGV4dAAAAAAAAAAAAABfX1RFWFQAAAAAAAAAAAAAOAoAAAAAAADwDwAAAAAAADgKAAAC",
        "AAAAAAAAAAAAAAAABACAAAAAAAAAAAAAAAAAX19zdHVicwAAAAAAAAAAAF9fVEVYVAAAAAAAAAAAAAAoGgAAAAAAABQBAAAAAAAA",
        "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",
        "GwABAAAAAwAAAAAB4mkqAAAAEAAAAAAAAAAAAAAADAAAAGAAAAAYAAAAAgAAAAgBoxMAACwBL1N5c3RlbS9MaWJyYXJ5L0ZyYW1l",
        "d29ya3MvRm91bmRhdGlvbi5mcmFtZXdvcmsvVmVyc2lvbnMvQy9Gb3VuZGF0aW9uAAAADAAAAGgAAAAYAAAAAgAAAAAAAgAAAAEA",
        "L1N5c3RlbS9MaWJyYXJ5L0ZyYW1ld29ya3MvQVZGb3VuZGF0aW9uLmZyYW1ld29yay9WZXJzaW9ucy9BL0FWRm91bmRhdGlvbgAA",
        "AAAAAAAMAAAAYAAAABgAAAACAAAABQ45DQAAAQAvU3lzdGVtL0xpYnJhcnkvRnJhbWV3b3Jrcy9Db3JlTWVkaWEuZnJhbWV3b3Jr",
        "L1ZlcnNpb25zL0EvQ29yZU1lZGlhAAAAAAAMAAAAYAAAABgAAAACAAAAAAIIAwACAQAvU3lzdGVtL0xpYnJhcnkvRnJhbWV3b3Jr",
        "cy9Db3JlVmlkZW8uZnJhbWV3b3JrL1ZlcnNpb25zL0EvQ29yZVZpZGVvAAAAAAAMAAAAOAAAABgAAAACAAAAAADkAAAAAQAvdXNy",
        "L2xpYi9saWJvYmpjLkEuZHlsaWIAAAAAAAAAAAwAAAA4AAAAGAAAAAIAAAADKE8FAAABAC91c3IvbGliL2xpYlN5c3RlbS5CLmR5",
        "bGliAAAAAAAADAAAAGgAAAAYAAAAAgAAAAgBoxMAAJYAL1N5c3RlbS9MaWJyYXJ5L0ZyYW1ld29ya3MvQ29yZUZvdW5kYXRpb24u",
        "ZnJhbWV3b3JrL1ZlcnNpb25zL0EvQ29yZUZvdW5kYXRpb24AAAAmAAAAEAAAAIjGAAAYAAAAKQAAABAAAACgxgAAAAAAAB0AAAAQ",
        "AAAAsNcAAEACAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABAAACQAKAEkcADX9YlAIBS",
        "AQAAFP8DBtH8bxKp+mcTqfhfFKn2VxWp9E8Wqf17F6n9wwWR/AMFqvUDBKr5AwOq9wMCqvgDAarzAwCqKAAAkAg1QfkIAUD5qAMa",
        "+BIEAJRIAACQCIlA+WgAALQaAIASWQEAFOAfAPlIAACQH6EEOUgAAJAUZUD5SAAAkABpQPniAxOq3QQAlP0DHaoOBACU9gMAquAD",
        "FKriAxaqZwQAlP0DHaoIBACU8wMAquADFqr8AwCUSAAAkABtQPk/BACU/QMdqgAEAJT0AwCq4gMTqgMAgNKZBACU4AMUqvEDAJRI",
        "AACQAHFA+eUDAJQoAACQCKlA+QMBQPn/LwD55GMBkeIDE6pdBACU9AMAquAvQPnnAwCU+wMAqtQaALT7zwKpKAAAkAixQPkIAUD5",
        "qAMW+FMAAJBgdkD54gMVqm8EAJT9Ax2q4AMAlPUDAKooAACQCNFA+QgBQPkpAACQKc1A+SkBQPmgJzipKQAAkCnBQPkpAUD5qKc2",
        "qWB2QPniAxmqXgQAlP0DHarPAwCU+gMAqqADGfgoAACQCMlA+QgBQPmogxf4YHZA+fkXALkiex9TUgQAlP0DHarDAwCU+wMAqqCD",
        "GfhWAACQwHpA+aIDAtGjgwLRhACAUgAEAJT9Ax2quQMAlPkDGKr4Axeq9wMAquADG6qrAwCU4AMaqqkDAJTgAxWqpwMAlCgAAJAI",
        "tUD5CAFA+SkAAJApuUD5KQFA+elbAPkpAACQKdVA+SkBQPnoJwmpYHZA+eIDGaovBACU/QMdqqADAJT1AwCq4F8A+SgAAJAIxUD5",
        "CAFA+ehTAPlgdkD54gMYqiQEAJT9Ax2qlQMAlPoDAKooAACQCL1A+QgBQPnoVwD54F8MqfcPAPn3AxiqwHpA+eLDApHjQwKRhACA",
        "Us0DAJT9Ax2qhgMAlPsDAKrgAxqqegMAlOADFap4AwCUSAAAkAB9QPkoAACQCK1A+QIBQPn7EwD54wMbqqYDAJT9Ax2qdwMAlPsD",
        "AKqfAwBx4gefGhgEAJQoAACQCAFB+QgBQPkpAACQKeEEkek/APkpAACQKQVB+SkBQPnoJwapYHZA+eIDGarzAwCU/QMdqmQDAJT1",
        "AwCq4EMA+SgAAJAI/UD5CAFA+eg7APlgdkD54gMYqugDAJT9Ax2qWQMAlPoDAKrgRwD5wHpA+eLjAZHjgwGRZACAUpcDAJT9Ax2q",
        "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",
        "EEJB+QACH9YQAADwEEZB+QACH9YQAADwEApB+QACH9YQAADwEA5B+QACH9YQAADwEBJB+QACH9YQAADwEBpB+QACH9YQAADwEB5B",
        "+QACH9YQAADwECJB+QACH9YQAADwECZB+QACH9YQAADwECpB+QACH9YQAADwEEpB+QACH9YQAADwEE5B+QACH9YAAAAAIQAA8CEA",
        "QPkQAADwEBZB+QACH9YgACDUIAAg1CAAINQhAADwIQRA+RAAAPAQFkH5AAIf1iAAINQgACDUIAAg1CEAAPAhCED5EAAA8BAWQfkA",
        "Ah/WIAAg1CAAINQgACDUIQAA8CEMQPkQAADwEBZB+QACH9YgACDUIAAg1CAAINQhAADwIRBA+RAAAPAQFkH5AAIf1iAAINQgACDU",
        "IAAg1CEAAPAhFED5EAAA8BAWQfkAAh/WIAAg1CAAINQgACDUIQAA8CEYQPkQAADwEBZB+QACH9YgACDUIAAg1CAAINQhAADwIRxA",
        "+RAAAPAQFkH5AAIf1iAAINQgACDUIAAg1CEAAPAhIED5EAAA8BAWQfkAAh/WIAAg1CAAINQgACDUIQAA8CEkQPkQAADwEBZB+QAC",
        "H9YgACDUIAAg1CAAINQhAADwIShA+RAAAPAQFkH5AAIf1iAAINQgACDUIAAg1CEAAPAhLED5EAAA8BAWQfkAAh/WIAAg1CAAINQg",
        "ACDUIQAA8CEwQPkQAADwEBZB+QACH9YgACDUIAAg1CAAINQhAADwITRA+RAAAPAQFkH5AAIf1iAAINQgACDUIAAg1CEAAPAhOED5",
        "EAAA8BAWQfkAAh/WIAAg1CAAINQgACDUIQAA8CE8QPkQAADwEBZB+QACH9YgACDUIAAg1CAAINQhAADwIUBA+RAAAPAQFkH5AAIf",
        "1iAAINQgACDUIAAg1CEAAPAhRED5EAAA8BAWQfkAAh/WIAAg1CAAINQgACDUIQAA8CFIQPkQAADwEBZB+QACH9YgACDUIAAg1CAA",
        "INQhAADwIUxA+RAAAPAQFkH5AAIf1iAAINQgACDUIAAg1CEAAPAhUED5EAAA8BAWQfkAAh/WIAAg1CAAINQgACDUIQAA8CFUQPkQ",
        "AADwEBZB+QACH9YgACDUIAAg1CAAINQhAADwIVhA+RAAAPAQFkH5AAIf1iAAINQgACDUIAAg1CEAAPAhXED5EAAA8BAWQfkAAh/W",
        "IAAg1CAAINQgACDUIQAA8CFgQPkQAADwEBZB+QACH9YgACDUIAAg1CAAINQAAADCAAAAAHdyaXRlciBzdG9wcGVkAHRpbWVkIG91",
        "dCB3YWl0aW5nIGZvciB0aGUgZW5jb2RlcgB2OEA/MAB0aW1lZCBvdXQgd2hpbGUgZmluaXNoaW5nIHRoZSBmaWxlAGNvdWxkIG5v",
        "dCBmaW5pc2ggdGhlIGZpbGUASQBjYW5ub3QgYWRkIHRoZSB2aWRlbyBpbnB1dAB3cml0ZXIgaXMgbm90IHdyaXRpbmcAY2Fubm90",
        "IGFsbG9jYXRlIGEgcGl4ZWwgYnVmZmVyAGFwcGVuZCBmYWlsZWQAJXMAdW5rbm93biBlcnJvcgBwaXhlbEJ1ZmZlclBvb2wAYWRk",
        "SW5wdXQ6AFVURjhTdHJpbmcAc2V0U2hvdWxkT3B0aW1pemVGb3JOZXR3b3JrVXNlOgBhcHBlbmRQaXhlbEJ1ZmZlcjp3aXRoUHJl",
        "c2VudGF0aW9uVGltZToAYXNzZXRXcml0ZXJJbnB1dFBpeGVsQnVmZmVyQWRhcHRvcldpdGhBc3NldFdyaXRlcklucHV0OnNvdXJj",
        "ZVBpeGVsQnVmZmVyQXR0cmlidXRlczoAYXNzZXRXcml0ZXJJbnB1dFdpdGhNZWRpYVR5cGU6b3V0cHV0U2V0dGluZ3M6AGNhbkFk",
        "ZElucHV0OgBkZWZhdWx0TWFuYWdlcgBkaWN0aW9uYXJ5V2l0aE9iamVjdHM6Zm9yS2V5czpjb3VudDoAZW5kU2Vzc2lvbkF0U291",
        "cmNlVGltZToAZXJyb3IAZmlsZVVSTFdpdGhQYXRoOgBmaW5pc2hXcml0aW5nV2l0aENvbXBsZXRpb25IYW5kbGVyOgBpbml0V2l0",
        "aFVSTDpmaWxlVHlwZTplcnJvcjoAaXNSZWFkeUZvck1vcmVNZWRpYURhdGEAbG9jYWxpemVkRGVzY3JpcHRpb24AbWFya0FzRmlu",
        "aXNoZWQAbnVtYmVyV2l0aEludDoAcmVtb3ZlSXRlbUF0VVJMOmVycm9yOgBzZXRFeHBlY3RzTWVkaWFEYXRhSW5SZWFsVGltZToA",
        "c3RhcnRTZXNzaW9uQXRTb3VyY2VUaW1lOgBzdGFydFdyaXRpbmcAc3RhdHVzAHN0cmluZ1dpdGhVVEY4U3RyaW5nOgAAAAABAAAA",
        "HAAAAAIAAAAkAAAAAAAAACQAAAACAAAAAAAAAh8AAAQ4CgAASAAAAEgAAAApGgAAAAAAAEgAAAAAAAAAAAAAAAAAAAADAAAADAAH",
        "ACgAAgAAAAAAFAAAARgGAAAgBgACzAcAAcgLAAPYDwAAAwAABA8AAAQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAoAAAAAAAAABgaAAAAABAAIBoAAAAAEACZHgAAAAAgAAABAAAAAAAA",
        "AAAAAAAAIIDIBwAAAAAAAGgeAAAAACAADgAAAAAAAAAAAAAAAAAggMgHAAAAAAAAdx4AAAAAIAAhAAAAAAAAAAAAAAAAACCAyAcA",
        "AAAAAACfHgAAAAAgACIAAAAAAAAAAAAAAAAAIIDIBwAAAAAAAMIeAAAAACAAGQAAAAAAAAAAAAAAAAAggMgHAAAAAAAA3h4AAAAA",
        "IAAaAAAAAAAAAAAAAAAAACCAyAcAAAAAAAD5HgAAAAAgABUAAAAAAAAAAAAAAAAAIIDIBwAAAAAAAA8fAAAAACAAHgAAAAAAAAAA",
        "AAAAAAAggMgHAAAAAAAALh8AAAAAMAANAAAAAAAAAAAAAABAAAAAAQAAAAAAEIDcHgAAAAAgAEFSR0IAAAAAAgAAAAAAEIADAAAA",
        "AAAQgAQAAAAAABCABQAAAAAAEIAGAAAAAAAQgAcAAAAAABCACAAAAAAAEIAJAAAAAAAQgAoAAAAAABCACwAAAAAAEIAMAAAAAAAQ",
        "gA0AAAAAABCADgAAAAAAEIAPAAAAAAAQgBAAAAAAABCAEQAAAAAAEIASAAAAAAAQgBMAAAAAABCAFAAAAAAAEIAVAAAAAAAQgBYA",
        "AAAAABCAFwAAAAAAEIAYAAAAAAAQgBkAAAAAABCAGgAAAAAAEIAbAAAAAAAQgBwAAAAAABCAHQAAAAAAEIAeAAAAAAAQgB8AAAAA",
        "ABCAIAAAAAAAEIAhAAAAAAAQgCIAAAAAABCAIwAAAAAAEIAkAAAAAAAQgCUAAAAAABCAJgAAAAAAEIAnAAAAAAAQgCgAAAAAABCA",
        "KQAAAAAAEIAqAAAAAAAQgCsAAAAAAACAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAGcfAAAAABAAXR8AAAAA",
        "EACSHwAAAAAQALofAAAAABAADiAAAAAAEAA8IAAAAAAQAEkgAAAAABAAWCAAAAAAEAB9IAAAAAAQAJUgAAAAABAAmyAAAAAAEACs",
        "IAAAAAAQANAgAAAAABAA7CAAAAAAEAAEIQAAAAAQABkhAAAAABAAKCEAAAAAEABNHwAAAAAQADchAAAAABAATiEAAAAAEAByHwAA",
        "AAAQAG0hAAAAABAAhyEAAAAAEACUIQAAAAAQAJshAAAAABAALAAAAAAAEIAtAAAAAAAQgC4AAAAAABCALwAAAAAAEIAwAAAAAAAQ",
        "gDEAAAAAABCAMgAAAAAAEIAzAAAAAAAAgA8AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAIAAAAGgAAAA4AQAANAAAAAEAAAAAAAAAAAAAAAQAAAAAAAAAGAAAADAAAAAAAAAAAAAA",
        "ABgAAAAAQAYAAEAAAAAAAAAAAAAAAQAQABgAAAAAQAYAAIAAAAAAAAAAAAAAAQAAAAcCAAABRgAAApIAAAK0AAAC2AAAAgwBAAIu",
        "AQACWgEAApwBAALiAQACBgIAAkQCAAKQAgACwAIAA+ICAAP6AgAEFAMABD4DAAR4AwAEsgMABO4DAAQ2BAAEYgQABKIEAATUBAAE",
        "GAUABUgFAAVgBQAFkgUABcYFAAXiBQAF/gUABRgGAAVIBgAFkAYABrQGAAbiBgAGBgcABiwHAAZiBwAGmAcABsoHAAboBwAG/AcA",
        "BwwIAAE0CAABYggAApoIAAHSCAAHAAkAAjYJAAJ4CQAAX19fQ0ZDb25zdGFudFN0cmluZ0NsYXNzUmVmZXJlbmNlAF9PQkpDX0NM",
        "QVNTXyRfTlNDb25zdGFudEludGVnZXJOdW1iZXIAX0FWRmlsZVR5cGVNUEVHNABfQVZNZWRpYVR5cGVWaWRlbwBfQVZWaWRlb0F2",
        "ZXJhZ2VCaXRSYXRlS2V5AF9BVlZpZGVvQ29kZWNLZXkAX0FWVmlkZW9Db2RlY1R5cGVIMjY0AF9BVlZpZGVvQ29tcHJlc3Npb25Q",
        "cm9wZXJ0aWVzS2V5AF9BVlZpZGVvRXhwZWN0ZWRTb3VyY2VGcmFtZVJhdGVLZXkAX0FWVmlkZW9IZWlnaHRLZXkAX0FWVmlkZW9N",
        "YXhLZXlGcmFtZUludGVydmFsS2V5AF9BVlZpZGVvUHJvZmlsZUxldmVsSDI2NEhpZ2hBdXRvTGV2ZWwAX0FWVmlkZW9Qcm9maWxl",
        "TGV2ZWxLZXkAX0FWVmlkZW9XaWR0aEtleQBfQ01UaW1lTWFrZQBfa0NNVGltZVplcm8AX0NWUGl4ZWxCdWZmZXJDcmVhdGUAX0NW",
        "UGl4ZWxCdWZmZXJHZXRCYXNlQWRkcmVzcwBfQ1ZQaXhlbEJ1ZmZlckdldEJ5dGVzUGVyUm93AF9DVlBpeGVsQnVmZmVyTG9ja0Jh",
        "c2VBZGRyZXNzAF9DVlBpeGVsQnVmZmVyUG9vbENyZWF0ZVBpeGVsQnVmZmVyAF9DVlBpeGVsQnVmZmVyUmVsZWFzZQBfQ1ZQaXhl",
        "bEJ1ZmZlclVubG9ja0Jhc2VBZGRyZXNzAF9rQ1ZQaXhlbEJ1ZmZlckhlaWdodEtleQBfa0NWUGl4ZWxCdWZmZXJQaXhlbEZvcm1h",
        "dFR5cGVLZXkAX2tDVlBpeGVsQnVmZmVyV2lkdGhLZXkAX29iamNfYWxsb2MAX29iamNfYXV0b3JlbGVhc2VQb29sUG9wAF9vYmpj",
        "X2F1dG9yZWxlYXNlUG9vbFB1c2gAX29iamNfbXNnU2VuZABfb2JqY19yZWxlYXNlAF9vYmpjX3JldGFpbgBfb2JqY19yZXRhaW5B",
        "dXRvcmVsZWFzZQBfb2JqY19yZXRhaW5BdXRvcmVsZWFzZWRSZXR1cm5WYWx1ZQBfb2JqY19zdG9yZVN0cm9uZwBfX05TQ29uY3Jl",
        "dGVTdGFja0Jsb2NrAF9fX3N0YWNrX2Noa19mYWlsAF9fX3N0YWNrX2Noa19ndWFyZABfZGlzcGF0Y2hfc2VtYXBob3JlX2NyZWF0",
        "ZQBfZGlzcGF0Y2hfc2VtYXBob3JlX3NpZ25hbABfZGlzcGF0Y2hfc2VtYXBob3JlX3dhaXQAX2Rpc3BhdGNoX3RpbWUAX3NucHJp",
        "bnRmAF91c2xlZXAAX09CSkNfQ0xBU1NfJF9OU1VSTABfT0JKQ19DTEFTU18kX05TU3RyaW5nAF9PQkpDX0NMQVNTXyRfTlNGaWxl",
        "TWFuYWdlcgBfT0JKQ19DTEFTU18kX0FWQXNzZXRXcml0ZXIAX09CSkNfQ0xBU1NfJF9OU051bWJlcgBfT0JKQ19DTEFTU18kX05T",
        "RGljdGlvbmFyeQBfT0JKQ19DTEFTU18kX0FWQXNzZXRXcml0ZXJJbnB1dABfT0JKQ19DTEFTU18kX0FWQXNzZXRXcml0ZXJJbnB1",
        "dFBpeGVsQnVmZmVyQWRhcHRvcgAAAAFfdnJfAEYAAAAAAwC4FAADAIAsAAMA2CABX3dhaXQAEQMA0CAAAwDEFAFfb2ZmbGluZQAi",
        "AwDELwAAAmFydAAnb3AANgADZXJyb3IADHB1c2gAFnN0ADsAAAAAAAAAuBQMCIQMCHywAvwHxAPMBAgIAAAAAAAANgUAAA4BAABM",
        "CgAAAAAAAEQFAAAOAQAA1BAAAAAAAABSBQAADgEAAAQSAAAAAAAAYAUAAA4BAAAQGgAAAAAAAHgFAAAeAYAAGBoAAAAAAACUBQAA",
        "HgGAACAaAAAAAAAAswUAAB4DAABAGwAAAAAAAMwFAAAeAwAAYBsAAAAAAADkBQAAHgMAAIAbAAAAAAAAGgYAAB4DAACgGwAAAAAA",
        "AHwGAAAeAwAAwBsAAAAAAAC4BgAAHgMAAOAbAAAAAAAA0wYAAB4DAAAAHAAAAAAAAPAGAAAeAwAAIBwAAAAAAAAjBwAAHgMAAEAc",
        "AAAAAAAASQcAAB4DAABgHAAAAAAAAF0HAAAeAwAAgBwAAAAAAAB8BwAAHgMAAKAcAAAAAAAArgcAAB4DAADAHAAAAAAAANgHAAAe",
        "AwAA4BwAAAAAAAD+BwAAHgMAAAAdAAAAAAAAIQgAAB4DAAAgHQAAAAAAAD4IAAAeAwAAQB0AAAAAAABbCAAAHgMAAGAdAAAAAAAA",
        "eQgAAB4DAACAHQAAAAAAAJ4IAAAeAwAAoB0AAAAAAADLCAAAHgMAAMAdAAAAAAAA+QgAAB4DAADgHQAAAAAAACEJAAAeAwAAAB4A",
        "AAAAAAA8CQAAHgMAACAeAAAAAAAAUQkAAB4DAABAHgAAAAAAAHUJAAAeCIAAAEAAAAAAAACdCQAADg8AAAiBAAAAAAAApAkAAA4Q",
        "AAAQgQAAAAAAAK4JAAAOEAAAGIEAAAAAAAC3CQAADhAAACCBAAAAAAAAwgkAAA4QAAAogQAAAAAAAMkJAAAOEAAAKIMAAAAAAADS",
        "CQAADhAAADCDAAAAAAAA1wkAAA4QAAA0gwAAAAAAAAIAAAAPAQAAOAoAAAAAAAAMAAAADwEAAFgQAAAAAAAAFQAAAA8BAAAAFgAA",
        "AAAAACMAAAAPAQAARAoAAAAAAAAtAAAADwEAAFAQAAAAAAAAPwAAAA8BAADEFwAAAAAAAEgAAAABAAACAAAAAAAAAABZAAAAAQAA",
        "AgAAAAAAAAAAawAAAAEAAAIAAAAAAAAAAIUAAAABAAACAAAAAAAAAACWAAAAAQAAAgAAAAAAAAAArAAAAAEAAAIAAAAAAAAAAM0A",
        "AAABAAACAAAAAAAAAADwAAAAAQAAAgAAAAAAAAAAAgEAAAEAAAIAAAAAAAAAACEBAAABAAACAAAAAAAAAABHAQAAAQAAAgAAAAAA",
        "AAAAXwEAAAEAAAIAAAAAAAAAAHABAAABAAADAAAAAAAAAAB8AQAAAQAABAAAAAAAAAAAkQEAAAEAAAQAAAAAAAAAAK4BAAABAAAE",
        "AAAAAAAAAADLAQAAAQAABAAAAAAAAAAA6QEAAAEAAAQAAAAAAAAAAA0CAAABAAAEAAAAAAAAAAAjAgAAAQAABAAAAAAAAAAAQwIA",
        "AAEAAAIAAAAAAAAAAF8CAAABAAACAAAAAAAAAACAAgAAAQAAAgAAAAAAAAAAswIAAAEAAAEAAAAAAAAAANkCAAABAAAHAAAAAAAA",
        "AAD0AgAAAQAAAQAAAAAAAAAAEAMAAAEAAAEAAAAAAAAAACcDAAABAAABAAAAAAAAAAA+AwAAAQAABwAAAAAAAAAAUgMAAAEAAAYA",
        "AAAAAAAAAGkDAAABAAAHAAAAAAAAAACLAwAAAQAABgAAAAAAAAAAnQMAAAEAAAYAAAAAAAAAALADAAABAAAGAAAAAAAAAADLAwAA",
        "AQAABgAAAAAAAAAA5gMAAAEAAAYAAAAAAAAAAP8DAAABAAAGAAAAAAAAAAAOBAAAAQAAAwAAAAAAAAAAGwQAAAEAAAQAAAAAAAAA",
        "ADQEAAABAAAEAAAAAAAAAABWBAAAAQAABAAAAAAAAAAAbgQAAAEAAAUAAAAAAAAAAHoEAAABAAAFAAAAAAAAAACTBAAAAQAABQAA",
        "AAAAAAAArQQAAAEAAAUAAAAAAAAAALsEAAABAAAFAAAAAAAAAADJBAAAAQAABQAAAAAAAAAA1gQAAAEAAAUAAAAAAAAAAO4EAAAB",
        "AAAFAAAAAAAAAAASBQAAAQAABQAAAAAAAAAAJAUAAAEAAAYAAAAAAAAAAC4FAAABAAAGAAAAAAAAAAA6AAAAOwAAADwAAAA9AAAA",
        "PgAAAD8AAABAAAAAQQAAAE0AAABPAAAAUAAAAFEAAABSAAAAVwAAAFgAAABZAAAAWwAAAFwAAABdAAAAXgAAAF8AAABgAAAAYQAA",
        "AC4AAAAvAAAAMAAAADEAAAAyAAAAMwAAADQAAAA1AAAANgAAADcAAAA4AAAAOQAAADoAAABTAAAAOwAAADwAAAA9AAAAPgAAAD8A",
        "AABAAAAAQQAAAFQAAABVAAAAVgAAAFcAAABYAAAAWQAAAFoAAABbAAAAXAAAAF0AAABeAAAAXwAAAEsAAABNAAAATgAAAE8AAABQ",
        "AAAAUQAAAFIAAABgAAAAYQAAAAAAAAAgAF92cl9lcnJvcgBfdnJfcHVzaABfdnJfcHVzaF93YWl0AF92cl9zdGFydABfdnJfc3Rh",
        "cnRfb2ZmbGluZQBfdnJfc3RvcABfQVZGaWxlVHlwZU1QRUc0AF9BVk1lZGlhVHlwZVZpZGVvAF9BVlZpZGVvQXZlcmFnZUJpdFJh",
        "dGVLZXkAX0FWVmlkZW9Db2RlY0tleQBfQVZWaWRlb0NvZGVjVHlwZUgyNjQAX0FWVmlkZW9Db21wcmVzc2lvblByb3BlcnRpZXNL",
        "ZXkAX0FWVmlkZW9FeHBlY3RlZFNvdXJjZUZyYW1lUmF0ZUtleQBfQVZWaWRlb0hlaWdodEtleQBfQVZWaWRlb01heEtleUZyYW1l",
        "SW50ZXJ2YWxLZXkAX0FWVmlkZW9Qcm9maWxlTGV2ZWxIMjY0SGlnaEF1dG9MZXZlbABfQVZWaWRlb1Byb2ZpbGVMZXZlbEtleQBf",
        "QVZWaWRlb1dpZHRoS2V5AF9DTVRpbWVNYWtlAF9DVlBpeGVsQnVmZmVyQ3JlYXRlAF9DVlBpeGVsQnVmZmVyR2V0QmFzZUFkZHJl",
        "c3MAX0NWUGl4ZWxCdWZmZXJHZXRCeXRlc1BlclJvdwBfQ1ZQaXhlbEJ1ZmZlckxvY2tCYXNlQWRkcmVzcwBfQ1ZQaXhlbEJ1ZmZl",
        "clBvb2xDcmVhdGVQaXhlbEJ1ZmZlcgBfQ1ZQaXhlbEJ1ZmZlclJlbGVhc2UAX0NWUGl4ZWxCdWZmZXJVbmxvY2tCYXNlQWRkcmVz",
        "cwBfT0JKQ19DTEFTU18kX0FWQXNzZXRXcml0ZXIAX09CSkNfQ0xBU1NfJF9BVkFzc2V0V3JpdGVySW5wdXQAX09CSkNfQ0xBU1Nf",
        "JF9BVkFzc2V0V3JpdGVySW5wdXRQaXhlbEJ1ZmZlckFkYXB0b3IAX09CSkNfQ0xBU1NfJF9OU0NvbnN0YW50SW50ZWdlck51bWJl",
        "cgBfT0JKQ19DTEFTU18kX05TRGljdGlvbmFyeQBfT0JKQ19DTEFTU18kX05TRmlsZU1hbmFnZXIAX09CSkNfQ0xBU1NfJF9OU051",
        "bWJlcgBfT0JKQ19DTEFTU18kX05TU3RyaW5nAF9PQkpDX0NMQVNTXyRfTlNVUkwAX19OU0NvbmNyZXRlU3RhY2tCbG9jawBfX19D",
        "RkNvbnN0YW50U3RyaW5nQ2xhc3NSZWZlcmVuY2UAX19fc3RhY2tfY2hrX2ZhaWwAX19fc3RhY2tfY2hrX2d1YXJkAF9kaXNwYXRj",
        "aF9zZW1hcGhvcmVfY3JlYXRlAF9kaXNwYXRjaF9zZW1hcGhvcmVfc2lnbmFsAF9kaXNwYXRjaF9zZW1hcGhvcmVfd2FpdABfZGlz",
        "cGF0Y2hfdGltZQBfa0NNVGltZVplcm8AX2tDVlBpeGVsQnVmZmVySGVpZ2h0S2V5AF9rQ1ZQaXhlbEJ1ZmZlclBpeGVsRm9ybWF0",
        "VHlwZUtleQBfa0NWUGl4ZWxCdWZmZXJXaWR0aEtleQBfb2JqY19hbGxvYwBfb2JqY19hdXRvcmVsZWFzZVBvb2xQb3AAX29iamNf",
        "YXV0b3JlbGVhc2VQb29sUHVzaABfb2JqY19tc2dTZW5kAF9vYmpjX3JlbGVhc2UAX29iamNfcmV0YWluAF9vYmpjX3JldGFpbkF1",
        "dG9yZWxlYXNlAF9vYmpjX3JldGFpbkF1dG9yZWxlYXNlZFJldHVyblZhbHVlAF9vYmpjX3N0b3JlU3Ryb25nAF9zbnByaW50ZgBf",
        "dXNsZWVwAF9zdGFydF93cml0ZXIAX2NoZWNrX3dyaXRlcgBfYXBwZW5kX2ZyYW1lAF9fX3ZyX3N0b3BfYmxvY2tfaW52b2tlAF9f",
        "X2NvcHlfaGVscGVyX2Jsb2NrX2U4XzMycwBfX19kZXN0cm95X2hlbHBlcl9ibG9ja19lOF8zMnMAX29iamNfbXNnU2VuZCRVVEY4",
        "U3RyaW5nAF9vYmpjX21zZ1NlbmQkYWRkSW5wdXQ6AF9vYmpjX21zZ1NlbmQkYXBwZW5kUGl4ZWxCdWZmZXI6d2l0aFByZXNlbnRh",
        "dGlvblRpbWU6AF9vYmpjX21zZ1NlbmQkYXNzZXRXcml0ZXJJbnB1dFBpeGVsQnVmZmVyQWRhcHRvcldpdGhBc3NldFdyaXRlcklu",
        "cHV0OnNvdXJjZVBpeGVsQnVmZmVyQXR0cmlidXRlczoAX29iamNfbXNnU2VuZCRhc3NldFdyaXRlcklucHV0V2l0aE1lZGlhVHlw",
        "ZTpvdXRwdXRTZXR0aW5nczoAX29iamNfbXNnU2VuZCRjYW5BZGRJbnB1dDoAX29iamNfbXNnU2VuZCRkZWZhdWx0TWFuYWdlcgBf",
        "b2JqY19tc2dTZW5kJGRpY3Rpb25hcnlXaXRoT2JqZWN0czpmb3JLZXlzOmNvdW50OgBfb2JqY19tc2dTZW5kJGVuZFNlc3Npb25B",
        "dFNvdXJjZVRpbWU6AF9vYmpjX21zZ1NlbmQkZXJyb3IAX29iamNfbXNnU2VuZCRmaWxlVVJMV2l0aFBhdGg6AF9vYmpjX21zZ1Nl",
        "bmQkZmluaXNoV3JpdGluZ1dpdGhDb21wbGV0aW9uSGFuZGxlcjoAX29iamNfbXNnU2VuZCRpbml0V2l0aFVSTDpmaWxlVHlwZTpl",
        "cnJvcjoAX29iamNfbXNnU2VuZCRpc1JlYWR5Rm9yTW9yZU1lZGlhRGF0YQBfb2JqY19tc2dTZW5kJGxvY2FsaXplZERlc2NyaXB0",
        "aW9uAF9vYmpjX21zZ1NlbmQkbWFya0FzRmluaXNoZWQAX29iamNfbXNnU2VuZCRudW1iZXJXaXRoSW50OgBfb2JqY19tc2dTZW5k",
        "JHBpeGVsQnVmZmVyUG9vbABfb2JqY19tc2dTZW5kJHJlbW92ZUl0ZW1BdFVSTDplcnJvcjoAX29iamNfbXNnU2VuZCRzZXRFeHBl",
        "Y3RzTWVkaWFEYXRhSW5SZWFsVGltZToAX29iamNfbXNnU2VuZCRzZXRTaG91bGRPcHRpbWl6ZUZvck5ldHdvcmtVc2U6AF9vYmpj",
        "X21zZ1NlbmQkc3RhcnRTZXNzaW9uQXRTb3VyY2VUaW1lOgBfb2JqY19tc2dTZW5kJHN0YXJ0V3JpdGluZwBfb2JqY19tc2dTZW5k",
        "JHN0YXR1cwBfb2JqY19tc2dTZW5kJHN0cmluZ1dpdGhVVEY4U3RyaW5nOgBfX19ibG9ja19kZXNjcmlwdG9yXzQwX2U4XzMyc19l",
        "NV92OAE/MGwAX2dfZnBzAF9nX3dyaXRlcgBfZ19pbnB1dABfZ19hZGFwdG9yAF9nX2VycgBfZ19pbmRleABfZ193AF9nX2gAAAAA",
        "AAAAAAAAAAAA+t4MwAAAAjsAAAABAAAAAAAAABT63gwCAAACJwACBAAAAgACAAAAZwAAAFgAAAAAAAAADgAA17AgAgAMAAAAAAAA",
        "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAP8AAAAAAAAAAAcmVjb3JkZXIuZHlsaWIAfWGhA8TDkYGyZS/8kX08jKnD",
        "Fp0epGURP8eEndlExgxoHU3X35703gxy/Qz/y7a4CY/UYtwD/CPiEzzG8a3N6/wEZif7qWkVRJAFVgFdIW3gpjzQx5eWI/uDR0dt",
        "Og3wrX+sslhvxulmwATX0dFrAk9YBf98tHx6hdq9i0iJLKfScFN7pMG438Ty5w7ERgMBKVCggUDy/pCS4+1ZqjiIVK1/rLJYb8bp",
        "ZsAE19HRawJPWAX/fLR8eoXavYtIiSynrX+sslhvxulmwATX0dFrAk9YBf98tHx6hdq9i0iJLKetf6yyWG/G6WbABNfR0WsCT1gF",
        "/3y0fHqF2r2LSIksp8LylEj57SVj5TvY0Qjr4vGJVWR7k2c4N9JyCpvwqWYbrX+sslhvxulmwATX0dFrAk9YBf98tHx6hdq9i0iJ",
        "LKetf6yyWG/G6WbABNfR0WsCT1gF/3y0fHqF2r2LSIksp61/rLJYb8bpZsAE19HRawJPWAX/fLR8eoXavYtIiSynYT1lYu3ayAAp",
        "w/pt2v9bqm1wjewxOT7d24Qu50seQ2X1/bCLz9hE7Jo/bu9nHsQJqQuYSvf4vP6HNSnF+0Vz7AAAAAAA",
    ]},
}


def _helper_spec(kind):
    if kind == "iokit":
        return (IOKIT_HELPER_SOURCE, IOKIT_HELPER_VERSION, "c", [],
                ["IOKit", "CoreFoundation", "CoreGraphics", "ImageIO"])
    return (RECORDER_SOURCE, RECORDER_VERSION, "objective-c", ["-fobjc-arc"],
            ["Foundation", "AVFoundation", "CoreMedia", "CoreVideo"])


def _source_digest(source):
    import hashlib
    return hashlib.sha256(source.encode("utf-8")).hexdigest()[:16]


def _helper_path(kind):
    source, version, _, _, _ = _helper_spec(kind)
    name = "iokit" if kind == "iokit" else "rec"
    libdir = os.path.join(os.path.expanduser("~"), ".sukr_vivicam55_lib")
    os.makedirs(libdir, exist_ok=True)
    return os.path.join(libdir, f"libvivicam_{name}_v{version}.dylib")


def compile_helper(kind, out_path, universal=False):
    """Compile a macOS helper with clang. Returns "" on success, else an error text
    ("noclang" if clang is missing)."""
    source, version, lang, extra, frameworks = _helper_spec(kind)
    ext = ".c" if lang == "c" else ".m"
    src = os.path.splitext(out_path)[0] + ext
    with open(src, "w", encoding="utf-8") as f:
        f.write(source)
    cmd = ["clang", "-dynamiclib", "-O2", "-x", lang] + extra + ["-o", out_path, src]
    if universal:
        cmd += ["-arch", "arm64", "-arch", "x86_64", "-mmacosx-version-min=12.0"]
    for fw in frameworks:
        cmd += ["-framework", fw]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError:
        return "noclang"
    if res.returncode != 0:
        if "xcrun: error" in res.stderr or "invalid active developer path" in res.stderr:
            return "noclang"
        log(f"clang output ({kind}):\n" + res.stdout + res.stderr, quiet=True)
        return (res.stderr or res.stdout)[-1500:] or f"clang exit code {res.returncode}"
    return ""


def load_helper(kind):
    """Path of a ready-to-load helper: prebuilt copy if it matches, else compiled.
    Raises CameraError if neither works."""
    import base64
    path = _helper_path(kind)
    if os.path.exists(path):
        return path
    source = _helper_spec(kind)[0]
    pre = MAC_PREBUILT.get(kind)
    if pre and pre.get("source_sha") == _source_digest(source):
        try:
            with open(path, "wb") as f:
                f.write(base64.b64decode("".join(pre["data"])))
            os.chmod(path, 0o755)
            log(f"Prebuilt {kind} helper installed.", quiet=True)
            return path
        except (OSError, ValueError) as e:
            log(f"Prebuilt {kind} helper not usable: {e}", quiet=True)
    print("First run on this Mac: preparing a helper (a few seconds)...")
    err = compile_helper(kind, path)
    if err == "noclang":
        try:
            subprocess.Popen(["xcode-select", "--install"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
        raise CameraError("This Mac needs Apple's command line tools once.\n"
                          "A window to install them should be open (otherwise run: xcode-select --install).\n"
                          "Install them, then start SUKR_ViviCam55 again.")
    if err:
        raise CameraError(f"Could not prepare the {kind} helper:\n{err}")
    return path


def _cdll_helper(kind):
    """Load a helper; if a prebuilt copy refuses to load, rebuild it locally once."""
    path = load_helper(kind)
    try:
        return ctypes.CDLL(path)
    except OSError as e:
        log(f"Could not load {path}: {e} - rebuilding it here", quiet=True)
        try:
            os.remove(path)
        except OSError:
            pass
        saved = MAC_PREBUILT.pop(kind, None)
        try:
            return ctypes.CDLL(load_helper(kind))
        finally:
            if saved is not None:
                MAC_PREBUILT[kind] = saved


def action_build_mac_helpers(out_dir):
    """Maintainers: compile both helpers as universal binaries and write a JSON file
    to paste into MAC_PREBUILT."""
    import base64
    import tempfile
    if sys.platform != "darwin":
        raise CameraError("--build-mac-helpers only works on a Mac.")
    out_dir = os.path.abspath(os.path.expanduser(out_dir))
    os.makedirs(out_dir, exist_ok=True)
    result = {"version": __version__}
    with tempfile.TemporaryDirectory() as tmp:
        for kind in ("iokit", "recorder"):
            lib = os.path.join(tmp, f"{kind}.dylib")
            print(f"Compiling the {kind} helper (arm64 + x86_64)...")
            err = compile_helper(kind, lib, universal=True)
            if err:
                raise CameraError("clang was not found: xcode-select --install" if err == "noclang"
                                  else f"Could not compile the {kind} helper:\n{err}")
            with open(lib, "rb") as f:
                data = f.read()
            result[kind] = {"source_sha": _source_digest(_helper_spec(kind)[0]),
                            "size": len(data),
                            "data": base64.b64encode(data).decode("ascii")}
            print(f"  ok, {len(data) // 1024} KB")
    out = os.path.join(out_dir, "SUKR_ViviCam55_mac_helpers.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(result, f)
    print(f"Written: {out}")
    return out


_iokit_lib = None


def iokit_library():
    """Load the IOKit helper (prebuilt, or compiled with clang the first time)."""
    global _iokit_lib
    if _iokit_lib is not None:
        return _iokit_lib
    lib = _cdll_helper("iokit")
    lib.vc_open.argtypes = [ctypes.c_int, ctypes.c_int]
    lib.vc_open.restype = ctypes.c_int
    lib.vc_present.argtypes = [ctypes.c_int, ctypes.c_int]
    lib.vc_present.restype = ctypes.c_int
    lib.vc_write.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
    lib.vc_write.restype = ctypes.c_int
    lib.vc_read.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
    lib.vc_read.restype = ctypes.c_int
    lib.vc_last_error.argtypes = []
    lib.vc_last_error.restype = ctypes.c_uint
    lib.vc_is_timeout.argtypes = [ctypes.c_uint]
    lib.vc_is_timeout.restype = ctypes.c_int
    lib.vc_close.argtypes = []
    lib.vc_close.restype = None
    lib.vc_cam_start.argtypes = [ctypes.c_int, ctypes.c_int]
    lib.vc_cam_start.restype = ctypes.c_int
    lib.vc_cam_set.argtypes = [ctypes.c_int, ctypes.c_int]
    lib.vc_cam_set.restype = ctypes.c_int
    lib.vc_cam_stop.argtypes = []
    lib.vc_cam_stop.restype = None
    lib.vc_cam_jpeg.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.POINTER(ctypes.c_uint)]
    lib.vc_cam_jpeg.restype = ctypes.c_int
    lib.vc_cam_rgb.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                               ctypes.POINTER(ctypes.c_uint)]
    lib.vc_cam_rgb.restype = ctypes.c_int
    lib.vc_cam_last_rgb.argtypes = [ctypes.c_char_p, ctypes.c_int]
    lib.vc_cam_last_rgb.restype = ctypes.c_int
    lib.vc_cam_set_wb.argtypes = [ctypes.c_double, ctypes.c_double, ctypes.c_double]
    lib.vc_cam_set_wb.restype = None
    lib.vc_cam_sensor_id.argtypes = []
    lib.vc_cam_sensor_id.restype = ctypes.c_uint
    lib.vc_cam_frames.argtypes = []
    lib.vc_cam_frames.restype = ctypes.c_ulong
    _iokit_lib = lib
    return lib


RECORDER_VERSION = "2"
RECORDER_SOURCE = r'''/* SUKR_ViviCam55 - native H.264 MP4 recorder for macOS (AVFoundation, version 2: + offline encoding).
 * Built automatically by SUKR_ViviCam55 with:
 *   clang -dynamiclib -fobjc-arc -O2 -x objective-c -o libvivicam_rec.dylib this.m
 *         -framework Foundation -framework AVFoundation -framework CoreMedia -framework CoreVideo
 * Frames (RGB24) are pushed at a constant rate; frame n is stamped n/fps.
 * Live recording: vr_start() + vr_push() (drops a frame when the encoder is busy).
 * Offline encoding: vr_start_offline() + vr_push_wait() (waits for the encoder, never drops).
 */
#import <Foundation/Foundation.h>
#import <AVFoundation/AVFoundation.h>
#import <CoreMedia/CoreMedia.h>
#import <CoreVideo/CoreVideo.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

static AVAssetWriter *g_writer = nil;
static AVAssetWriterInput *g_input = nil;
static AVAssetWriterInputPixelBufferAdaptor *g_adaptor = nil;
static int64_t g_index = 0;
static int32_t g_fps = 15;
static int g_w = 0, g_h = 0;
static char g_err[512] = "";

static void set_err(NSString *s)
{
    snprintf(g_err, sizeof g_err, "%s", s ? s.UTF8String : "unknown error");
}

const char *vr_error(void) { return g_err; }

/* Returns 0 on success, negative on error (see vr_error). */
static int start_writer(const char *path, int w, int h, int fps, int bitrate, int realtime)
{
    @autoreleasepool {
        if (g_writer)
            return -1;
        g_err[0] = 0;
        NSURL *url = [NSURL fileURLWithPath:[NSString stringWithUTF8String:path]];
        [[NSFileManager defaultManager] removeItemAtURL:url error:nil];
        NSError *err = nil;
        AVAssetWriter *writer = [[AVAssetWriter alloc] initWithURL:url fileType:AVFileTypeMPEG4 error:&err];
        if (!writer) {
            set_err(err.localizedDescription);
            return -2;
        }
        NSDictionary *compression = @{
            AVVideoAverageBitRateKey: @(bitrate),
            AVVideoProfileLevelKey: AVVideoProfileLevelH264HighAutoLevel,
            AVVideoExpectedSourceFrameRateKey: @(fps),
            AVVideoMaxKeyFrameIntervalKey: @(fps * 2),
        };
        NSDictionary *settings = @{
            AVVideoCodecKey: AVVideoCodecTypeH264,
            AVVideoWidthKey: @(w),
            AVVideoHeightKey: @(h),
            AVVideoCompressionPropertiesKey: compression,
        };
        AVAssetWriterInput *input = [AVAssetWriterInput assetWriterInputWithMediaType:AVMediaTypeVideo
                                                                       outputSettings:settings];
        input.expectsMediaDataInRealTime = realtime ? YES : NO;
        NSDictionary *pbAttrs = @{
            (__bridge NSString *)kCVPixelBufferPixelFormatTypeKey: @(kCVPixelFormatType_32BGRA),
            (__bridge NSString *)kCVPixelBufferWidthKey: @(w),
            (__bridge NSString *)kCVPixelBufferHeightKey: @(h),
        };
        AVAssetWriterInputPixelBufferAdaptor *adaptor =
            [AVAssetWriterInputPixelBufferAdaptor assetWriterInputPixelBufferAdaptorWithAssetWriterInput:input
                                                                             sourcePixelBufferAttributes:pbAttrs];
        if (![writer canAddInput:input]) {
            set_err(@"cannot add the video input");
            return -3;
        }
        [writer addInput:input];
        writer.shouldOptimizeForNetworkUse = YES;   /* moov atom at the start ("faststart") */
        if (![writer startWriting]) {
            set_err(writer.error.localizedDescription);
            return -4;
        }
        [writer startSessionAtSourceTime:kCMTimeZero];
        g_writer = writer;
        g_input = input;
        g_adaptor = adaptor;
        g_index = 0;
        g_fps = fps;
        g_w = w;
        g_h = h;
        return 0;
    }
}

int vr_start(const char *path, int w, int h, int fps, int bitrate)
{
    return start_writer(path, w, h, fps, bitrate, 1);
}

/* Same, for encoding stored frames as fast as the encoder allows (use vr_push_wait). */
int vr_start_offline(const char *path, int w, int h, int fps, int bitrate)
{
    return start_writer(path, w, h, fps, bitrate, 0);
}

static int check_writer(int w, int h)
{
    if (!g_writer)
        return -1;
    if (w != g_w || h != g_h)
        return -2;
    if (g_writer.status != AVAssetWriterStatusWriting) {
        set_err(g_writer.error ? g_writer.error.localizedDescription : @"writer is not writing");
        return -3;
    }
    return 0;
}

/* Convert one RGB24 frame to BGRA and append it with timestamp idx/fps. 1 = written, negative = error. */
static int append_frame(const unsigned char *rgb, int w, int h, int64_t idx)
{
    @autoreleasepool {
        CVPixelBufferRef buf = NULL;
        CVReturn cr;
        if (g_adaptor.pixelBufferPool)
            cr = CVPixelBufferPoolCreatePixelBuffer(NULL, g_adaptor.pixelBufferPool, &buf);
        else
            cr = CVPixelBufferCreate(NULL, w, h, kCVPixelFormatType_32BGRA, NULL, &buf);
        if (cr != kCVReturnSuccess || !buf) {
            set_err(@"cannot allocate a pixel buffer");
            return -4;
        }
        CVPixelBufferLockBaseAddress(buf, 0);
        unsigned char *base = (unsigned char *)CVPixelBufferGetBaseAddress(buf);
        size_t stride = CVPixelBufferGetBytesPerRow(buf);
        for (int y = 0; y < h; y++) {
            const unsigned char *s = rgb + (size_t)y * w * 3;
            unsigned char *d = base + (size_t)y * stride;
            for (int x = 0; x < w; x++) {
                d[0] = s[2];
                d[1] = s[1];
                d[2] = s[0];
                d[3] = 255;
                d += 4;
                s += 3;
            }
        }
        CVPixelBufferUnlockBaseAddress(buf, 0);
        BOOL ok = [g_adaptor appendPixelBuffer:buf withPresentationTime:CMTimeMake(idx, g_fps)];
        CVPixelBufferRelease(buf);
        if (!ok) {
            set_err(g_writer.error ? g_writer.error.localizedDescription : @"append failed");
            return -5;
        }
        return 1;
    }
}

/* Append one RGB24 frame. Returns 1 if written, 0 if dropped (encoder busy), negative on error. */
int vr_push(const unsigned char *rgb, int w, int h)
{
    int rc = check_writer(w, h);
    if (rc < 0)
        return rc;
    int64_t idx = g_index++;
    if (!g_input.readyForMoreMediaData)
        return 0;   /* keep the timing, drop this frame */
    return append_frame(rgb, w, h, idx);
}

/* Append one RGB24 frame, waiting (up to timeout_ms) until the encoder can take it.
 * Returns 1 if written, -6 on timeout, other negative values on error. Never drops a frame. */
int vr_push_wait(const unsigned char *rgb, int w, int h, int timeout_ms)
{
    int rc = check_writer(w, h);
    if (rc < 0)
        return rc;
    for (int waited = 0; !g_input.readyForMoreMediaData; waited += 2) {
        if (g_writer.status != AVAssetWriterStatusWriting) {
            set_err(g_writer.error ? g_writer.error.localizedDescription : @"writer stopped");
            return -3;
        }
        if (waited >= timeout_ms) {
            set_err(@"timed out waiting for the encoder");
            return -6;
        }
        usleep(2000);
    }
    return append_frame(rgb, w, h, g_index++);
}

/* Finish the file. Returns the number of frame slots (duration = n / fps), negative on error. */
int vr_stop(void)
{
    @autoreleasepool {
        if (!g_writer)
            return -1;
        int64_t frames = g_index;
        [g_input markAsFinished];
        if (frames > 0)
            [g_writer endSessionAtSourceTime:CMTimeMake(frames, g_fps)];
        dispatch_semaphore_t sem = dispatch_semaphore_create(0);
        [g_writer finishWritingWithCompletionHandler:^{
            dispatch_semaphore_signal(sem);
        }];
        long waited = dispatch_semaphore_wait(sem, dispatch_time(DISPATCH_TIME_NOW, 30 * NSEC_PER_SEC));
        int result = (int)frames;
        if (waited != 0) {
            set_err(@"timed out while finishing the file");
            result = -2;
        } else if (g_writer.status != AVAssetWriterStatusCompleted) {
            set_err(g_writer.error ? g_writer.error.localizedDescription : @"could not finish the file");
            result = -3;
        }
        g_writer = nil;
        g_input = nil;
        g_adaptor = nil;
        g_index = 0;
        return result;
    }
}
'''

_recorder_lib = None


def recorder_library():
    """Load the native H.264 recorder (AVFoundation), compiling it the first time.
    Returns None if it cannot be built; ffmpeg is then used instead."""
    global _recorder_lib
    if _recorder_lib is not None:
        return _recorder_lib or None
    _recorder_lib = False
    if sys.platform != "darwin":
        return None
    try:
        lib = _cdll_helper("recorder")
    except CameraError as e:
        log(f"Native recorder not available: {e}", quiet=True)
        return None
    lib.vr_start.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.vr_start.restype = ctypes.c_int
    lib.vr_push.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
    lib.vr_push.restype = ctypes.c_int
    lib.vr_start_offline.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.vr_start_offline.restype = ctypes.c_int
    lib.vr_push_wait.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int, ctypes.c_int]
    lib.vr_push_wait.restype = ctypes.c_int
    lib.vr_stop.argtypes = []
    lib.vr_stop.restype = ctypes.c_int
    lib.vr_error.argtypes = []
    lib.vr_error.restype = ctypes.c_char_p
    _recorder_lib = lib
    return lib


IOKIT_OPEN_STEPS = {
    -1: "camera not found",
    -2: "could not create the USB device interface",
    -3: "could not open the device",
    -4: "could not configure the device",
    -5: "no USB interface found",
    -6: "could not create the USB interface",
    -7: "could not open the USB interface",
}


class IOKitDevice:
    """Minimal pyusb-like device (write/read) backed by the IOKit helper."""

    idVendor = VENDOR_ID
    idProduct = PRODUCT_ID
    bus = 0
    address = 0

    def __init__(self, lib):
        self.lib = lib

    def _error(self, what):
        kr = self.lib.vc_last_error()
        if self.lib.vc_is_timeout(kr):
            return USBTimeout(f"{what}: timeout")
        return USBErr(f"{what}: IOKit error 0x{kr:08x}")

    def write(self, ep, data, timeout=1000):
        data = bytes(data)
        n = self.lib.vc_write(ep, data, len(data), int(timeout))
        if n < 0:
            raise self._error(f"write to endpoint 0x{ep:02x}")
        return n

    def read(self, ep, size, timeout=1000):
        buf = ctypes.create_string_buffer(size)
        n = self.lib.vc_read(ep, buf, size, int(timeout))
        if n < 0:
            raise self._error(f"read from endpoint 0x{ep:02x}")
        return buf.raw[:n]


def use_iokit():
    return BACKEND == "iokit"


# ------------------------------------------------------------- USB backend

def find_backend():
    """Locate libusb on macOS (Homebrew), Windows (libusb-package) or Linux."""
    try:
        import libusb_package  # bundles libusb for every platform
        backend = libusb_package.get_libusb1_backend()
        if backend is not None:
            return backend
    except ImportError:
        pass
    try:
        import usb.backend.libusb1 as libusb1
    except ImportError:
        return None
    candidates = [
        "/opt/homebrew/lib/libusb-1.0.dylib",   # Homebrew, Apple Silicon
        "/usr/local/lib/libusb-1.0.dylib",      # Homebrew, Intel Mac
        "/opt/local/lib/libusb-1.0.dylib",      # MacPorts
    ]
    for path in candidates:
        if os.path.exists(path):
            backend = libusb1.get_backend(find_library=lambda _name, p=path: p)
            if backend is not None:
                return backend
    return libusb1.get_backend()


def install_hint():
    if sys.platform == "darwin":
        return ("pyusb/libusb are not used on macOS by default (they make macOS crash\n"
                "with this camera). Run without --backend libusb.")
    if sys.platform.startswith("win"):
        return ("Install once:  py -m pip install pyusb libusb-package\n" + ZADIG_HELP)
    return "Install once:  sudo apt install python3-usb   (then run with sudo)"


ZADIG_HELP = (
    "Windows needs the WinUSB driver for this camera (once):\n"
    "  1. Download Zadig from https://zadig.akeo.ie and run it.\n"
    "  2. Menu Options > List All Devices.\n"
    "  3. Pick the device whose USB ID is 093A 010F.\n"
    "  4. Choose WinUSB on the right of the green arrow, click Replace Driver.\n"
    "  5. Unplug/replug the camera and start SUKR_ViviCam55 again."
)


BLACKLIST_HINT = (
    "On Linux, block the webcam driver, then unplug/replug the camera:\n"
    "    echo \"blacklist gspca_mr97310a\" | sudo tee /etc/modprobe.d/vivicam.conf\n"
    "    sudo modprobe -r gspca_mr97310a gspca_main"
)


_gvfs_done = False


def linux_stop_gvfs():
    """Ubuntu's gvfs grabs the camera for gphoto2 as soon as it is plugged in: stop it
    until the next reboot (best effort, once per run)."""
    global _gvfs_done
    if _gvfs_done or not sys.platform.startswith("linux"):
        return
    _gvfs_done = True
    rc = run_as_user(["systemctl", "--user", "mask", "--runtime", "--now",
                      "gvfs-gphoto2-volume-monitor.service"])
    killed = subprocess.run(["pkill", "-f", "gphoto2"], capture_output=True).returncode == 0
    log(f"gvfs gphoto2 monitor stopped until reboot (rc={rc}), gphoto2 processes killed: {killed}", quiet=True)


_linux_had_grabbers = False
_linux_driver_was_loaded = False     # the webcam driver had started the camera


def linux_release_camera():
    """Photos on Linux: stop what grabs the camera when it is plugged in.
    - Ubuntu's file manager (gvfs) opens it with gphoto2, which waits forever for an
      answer this camera never gives, leaving it stuck;
    - the kernel webcam driver (gspca_mr97310a) loads and sends its own commands.
    Returns True if something had grabbed it (the camera may then need a restart)."""
    global _linux_had_grabbers, _linux_driver_was_loaded
    gvfs_active = run_as_user(["systemctl", "--user", "is-active", "--quiet",
                               "gvfs-gphoto2-volume-monitor.service"]) == 0
    busy = subprocess.run(["pgrep", "-f", "gphoto2"], capture_output=True).returncode == 0
    linux_stop_gvfs()
    module = False
    try:
        with open("/proc/modules") as f:
            module = any(line.startswith(LINUX_WEBCAM_MODULE + " ") for line in f)
    except OSError:
        pass
    if os.geteuid() == 0:
        try:
            os.remove("/run/modprobe.d/sukr-vivicam55.conf")   # left by version 27
        except OSError:
            pass
    if module:
        _linux_driver_was_loaded = True
    if module and os.geteuid() == 0:
        res = subprocess.run(["modprobe", "-r", LINUX_WEBCAM_MODULE, "gspca_main"], capture_output=True, text=True)
        log(f"modprobe -r {LINUX_WEBCAM_MODULE}: rc={res.returncode} {res.stderr.strip()}", quiet=True)
        time.sleep(0.5)
    if gvfs_active or busy or module:
        _linux_had_grabbers = True
    return _linux_had_grabbers


def find_device():
    if usb is None:
        raise CameraError("pyusb is not installed.\n" + install_hint())
    backend = find_backend()
    if backend is None:
        raise CameraError("libusb was not found.\n" + install_hint())
    try:
        return usb.core.find(idVendor=VENDOR_ID, idProduct=PRODUCT_ID, backend=backend)
    except usb.core.NoBackendError:
        raise CameraError("libusb was not found.\n" + install_hint())


# ------------------------------------------------------------- camera session

class Session:
    """One connection to the camera: open, init, read the photo table."""

    def __init__(self):
        self.dev = None
        self.cam = None
        self.info = None
        self.kernel_was_active = False

    def open(self):
        if use_iokit():
            lib = iokit_library()
            rc = lib.vc_open(VENDOR_ID, PRODUCT_ID)
            if rc != 0:
                if rc == -1:
                    raise CameraError("Camera not found. Check that it is on, plugged in, and shows \"PC\".")
                why = IOKIT_OPEN_STEPS.get(rc, f"error {rc}")
                raise CameraError(f"USB: {why} (IOKit 0x{lib.vc_last_error():08x}).\n"
                                  "Unplug the camera, switch it off and on, plug it back in and try again.")
            log("Camera opened through IOKit (non-exclusive).", quiet=True)
            self.dev = IOKitDevice(lib)
            self.cam = Mars(self.dev)
            return self
        if sys.platform.startswith("linux"):
            linux_release_camera()
        dev = find_device()
        if dev is None:
            raise CameraError("Camera not found. Check that it is on, plugged in, and shows \"PC\".")
        log(f"Camera found: {dev.idVendor:04x}:{dev.idProduct:04x} (bus {dev.bus}, address {dev.address})",
            quiet=True)
        try:
            if dev.is_kernel_driver_active(0):
                self.kernel_was_active = True
                log("Detaching the kernel webcam driver.", quiet=True)
                dev.detach_kernel_driver(0)
        except (usb.core.USBError, NotImplementedError):
            pass  # macOS / Windows: nothing to detach
        try:
            dev.set_configuration()
        except usb.core.USBError as e:
            log(f"set_configuration: {e} (continuing)", quiet=True)
        try:
            usb.util.claim_interface(dev, 0)
        except usb.core.USBError as e:
            msg = f"Could not claim the camera: {e}\nAnother program may be using it."
            if sys.platform.startswith("linux"):
                msg += ("\nTry: pkill -9 gphoto2 ; "
                        "systemctl --user mask --now gvfs-gphoto2-volume-monitor.service")
            elif sys.platform.startswith("win"):
                msg += "\n\n" + ZADIG_HELP
            raise CameraError(msg)
        try:
            dev.set_interface_altsetting(interface=0, alternate_setting=0)
        except usb.core.USBError as e:
            log(f"set_interface_altsetting: {e} (continuing)", quiet=True)
        self.dev = dev
        self.cam = Mars(dev)
        return self

    def init(self):
        cam = self.cam
        cam.stop_stream()
        if cam.drain():
            raise CameraError("The camera keeps sending responses on its own.\n"
                              "Unplug it, switch it off and on, plug it back in and try again.")
        r = cam.m_read()
        if r is None:
            raise CameraError("The camera does not answer.")
        log(f"Initial status: 0x{r[0]:02x}", quiet=True)
        if r[0] == 0x02:
            cam.write([0x19])
            cam.read_cmd(skip_idle=False)
        else:
            cam.routine(None, INIT, 0)

        cfg = cam.read_picture_data(None, CONFIG_SIGNATURE, 0x2000, 0)
        if cfg is None:
            msg = ("The photo table could not be read.\n"
                   "Unplug the camera, switch it off and on, plug it back in and try again.")
            if sys.platform.startswith("linux"):
                why = ("The camera is still in webcam mode (Linux's webcam driver or this tool's\n"
                       "webcam started it), and in that mode it sends no photos."
                       if (_linux_driver_was_loaded or self.kernel_was_active) else
                       "Something used the camera before (file manager, webcam mode) and left it stuck.")
                msg = ("The photo table could not be read.\n" + why + "\n"
                       "Unplug the camera, cut its power (switch it off and on, or take the batteries\n"
                       "out for a few seconds), plug it back in, then choose r (Refresh).\n"
                       "The webcam driver no longer starts by itself, so this should not happen again\n"
                       "unless you use the webcam mode.")
            raise CameraError(msg)
        self.info = cfg[16:]
        n = num_pics(self.info)
        if n > 200:
            raise CameraError("The photo table looks wrong. Unplug/replug the camera and try again.")
        return self

    def photos(self):
        """List of dicts describing each photo in the camera."""
        out = []
        for k in range(num_pics(self.info)):
            code = self.info[8 * k]
            res = code & 0x0F
            w, h = SIZES.get(res, (640, 480))
            out.append({
                "index": k,
                "name": f"mr{k + 1:03d}",
                "sound": res == 1,
                "width": w, "height": h,
                "res": res,
                "compressed": ((code >> 4) & 2) != 0,
                "size": pic_data_size(self.info, k),
            })
        return out

    def download(self, photo):
        data = self.cam.read_picture_data(self.info, PHOTO_SIGNATURE, photo["size"], photo["index"])
        return data

    def close(self):
        if self.cam:
            self.cam.reset()
        if use_iokit():
            if _iokit_lib is not None:
                _iokit_lib.vc_close()
            self.dev = self.cam = None
            return
        if self.dev is not None:
            try:
                usb.util.release_interface(self.dev, 0)
                usb.util.dispose_resources(self.dev)
            except usb.core.USBError:
                pass
        self.dev = self.cam = None

    def __enter__(self):
        self.open()
        try:
            return self.init()
        except BaseException:
            self.close()
            raise

    def __exit__(self, *exc):
        self.close()
        return False


# ------------------------------------------------------------------- webcam

WEBCAM_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SUKR ViviCam55 - Webcam</title>
<style>
  :root { color-scheme: dark; }
  body { margin: 0; background: #111; color: #ddd; font: 14px -apple-system, Helvetica, sans-serif; }
  header { padding: 10px 16px; display: flex; align-items: center; gap: 16px; flex-wrap: wrap; }
  h1 { font-size: 15px; margin: 0; font-weight: 600; letter-spacing: .5px; }
  main { display: flex; justify-content: center; padding: 0 16px; }
  img { max-width: 100%; height: auto; background: #000; border-radius: 6px; image-rendering: auto; }
  .bar { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; padding: 12px 16px; justify-content: center; }
  button { background: #2a2a2a; color: #eee; border: 1px solid #444; border-radius: 6px; padding: 8px 14px; font-size: 14px; cursor: pointer; }
  button:hover { background: #333; }
  button.rec { border-color: #a33; }
  button.on { background: #a22; border-color: #d44; }
  label { display: flex; align-items: center; gap: 6px; }
  input[type=range] { width: 160px; }
  #status { color: #999; font-size: 13px; }
  #msg { color: #8c8; font-size: 13px; min-height: 18px; text-align: center; }
  code { background: #222; padding: 2px 6px; border-radius: 4px; }
</style></head>
<body>
<header><h1>SUKR_ViviCam55 &mdash; webcam</h1><span id="status">connecting...</span></header>
<main><img id="video" src="/stream.mjpg" width="640" height="480" alt="ViviCam 55 live video"></main>
<div class="bar">
  <button id="photo">Take photo</button>
  <button id="rec" class="rec">Start recording</button>
  <label><input type="checkbox" id="mirror"> Mirror</label>
  <label title="Open a Save window after each photo / recording"><input type="checkbox" id="asksave"> Ask where to save</label>
</div>
<div class="bar">
  <label title="How long the sensor collects light for each image: 1/15 s is the fastest this camera can do. Slower = brighter, more blur, fewer frames per second.">Shutter speed <input type="range" id="shutter" min="0" max="__NSHUT__" step="1"> <span id="shutterv"></span></label>
  <label title="Sensor gain 0-31 (not calibrated to real ISO), then digital boost up to x4. Higher = brighter, more noise.">ISO <input type="range" id="gain" min="0" max="__ISOMAX__" step="1"> <span id="gainv"></span></label>
  <label title="Colour temperature of the light: low for warm (tungsten) light, high for shade/cloudy.">White balance <input type="range" id="wb" min="2500" max="10000" step="100"> <span id="wbv"></span></label>
  <label title="Green (left) / magenta (right) correction.">Tint <input type="range" id="tint" min="-100" max="100" step="5"> <span id="tintv"></span></label>
</div>
<div id="msg"></div>
<div class="bar" style="color:#888;font-size:12px">OBS: add a <b>Media Source</b>, untick "Local File", input <code>http://127.0.0.1:__PORT__/stream.mjpg</code>
&nbsp;&mdash;&nbsp;then "Start Virtual Camera" in OBS to use it in Photo Booth, FaceTime, Zoom...</div>
<script>
const $ = id => document.getElementById(id);
async function api(path) { const r = await fetch(path, {method: 'POST'}); return r.json(); }
function show(s) { $('status').textContent = s.fps.toFixed(1) + ' fps - ' + s.frames + ' frames' + (s.recording ? ' - RECORDING' : '');
  $('rec').textContent = s.recording ? 'Stop recording' : 'Start recording'; $('rec').classList.toggle('on', s.recording); }
async function refresh() { try { const s = await (await fetch('/api/status')).json(); show(s);
  if (!refresh.done) { $('mirror').checked = s.mirror; $('asksave').checked = s.ask_save; $('gain').value = s.gain; $('wb').value = s.wb; $('tint').value = s.tint;
    let best = 0; SHUT.forEach((v, i) => { if (Math.abs(v[0] - s.exposure) < Math.abs(SHUT[best][0] - s.exposure)) best = i; });
    $('shutter').value = best; labels(); refresh.done = true; } } catch (e) { $('status').textContent = 'disconnected'; } }
setInterval(refresh, 1000); refresh();
function waiting(on) { $('photo').disabled = on; $('rec').disabled = on; }
$('photo').onclick = async () => { waiting(true); if ($('asksave').checked) $('msg').textContent = 'Choose where to save the photo (Save window)...';
  try { const r = await api('/api/photo'); $('msg').textContent = r.message; } finally { waiting(false); } };
$('rec').onclick = async () => { waiting(true); if (document.querySelector('#rec.on') && $('asksave').checked) $('msg').textContent = 'Choose where to save the video (Save window)...';
  try { const r = await api('/api/record'); $('msg').textContent = r.message; } finally { waiting(false); refresh(); } };
$('asksave').onchange = () => api('/api/asksave?on=' + ($('asksave').checked ? 1 : 0));
$('mirror').onchange = () => api('/api/mirror?on=' + ($('mirror').checked ? 1 : 0));
const SHUT = __SHUT__;
const DIG = __DIG__;
function isoLabel(v) { v = +v; return v <= 31 ? String(v) : '31 + digital x' + DIG[v - 32]; }
function labels() { $('shutterv').textContent = SHUT[$('shutter').value][1] + ' s';
  $('gainv').textContent = isoLabel($('gain').value); $('wbv').textContent = $('wb').value + ' K';
  const ti = +$('tint').value; $('tintv').textContent = ti === 0 ? '0' : (ti < 0 ? 'green ' + (-ti) : 'magenta ' + ti); }
// Send settings while a slider moves and when it is released, one request at a time:
// moves made during a request are merged into the next one (no flood).
let busy = false, again = false;
async function send() {
  if (busy) { again = true; return; }
  busy = true;
  do { again = false;
    try { const r = await api('/api/controls?exposure=' + SHUT[$('shutter').value][0] + '&gain=' + $('gain').value +
                              '&wb=' + $('wb').value + '&tint=' + $('tint').value); $('msg').textContent = r.message; }
    catch (e) {} } while (again);
  busy = false; }
for (const id of ['shutter', 'gain', 'wb', 'tint']) { $(id).oninput = () => { labels(); send(); }; $(id).onchange = send; }
</script></body></html>
"""

OBS_PAGE = """<!DOCTYPE html><html><head><meta charset="utf-8"><title>ViviCam55</title>
<style>html,body{margin:0;background:#000;height:100%}img{width:100%;height:100%;object-fit:contain}</style>
</head><body><img src="/stream.mjpg" alt=""></body></html>"""


RECORD_FPS = 15            # recordings are written at a constant frame rate
RECORD_BITRATE = 2500000   # H.264 bit rate for 640x480


def ffmpeg_install_hint():
    if sys.platform == "darwin":
        return "brew install ffmpeg   (Homebrew: https://brew.sh)"
    if os.name == "nt":
        return "winget install -e --id Gyan.FFmpeg"
    return "sudo apt install ffmpeg"


def find_ffmpeg():
    """Find ffmpeg even when Python was started without the user's PATH."""
    import shutil
    winget_links = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Links", "ffmpeg.exe")
    for path in (shutil.which("ffmpeg"), "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg",
                 "/opt/local/bin/ffmpeg", winget_links):
        if path and os.path.exists(path):
            return path
    if os.name == "nt":
        import glob
        found = glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages",
                                       "*FFmpeg*", "*", "bin", "ffmpeg.exe"))
        return found[0] if found else None
    try:  # ask the user's login shell (PATH from ~/.zprofile / ~/.zshrc)
        shell = os.environ.get("SHELL", "/bin/zsh")
        out = subprocess.run([shell, "-lc", "command -v ffmpeg"], capture_output=True, text=True, timeout=5)
        lines = out.stdout.strip().splitlines()
        if lines and os.path.exists(lines[-1]):
            return lines[-1]
    except (OSError, subprocess.TimeoutExpired):
        pass
    return None


# Manual webcam controls.
# Shutter. Measured on a ViviCam 55 (sensor id 000000): the sensor's exposure register
# (0x0e) barely changes the image (about 20 %). What really sets the exposure is the
# clock divider: from 8 up, one frame lasts clockdiv / 60 s, the sensor exposes for
# about the whole frame and the frame rate is 60 / clockdiv. Dividers 4 to 7 all give
# the same image at about 15 fps (4 is the minimum), and 25 and 30 look the same too,
# so only the dividers below are offered. The helper computes
# clockdiv = (60 x exposure + 7999) / 8000, so exposure = 133 x clockdiv picks one.
SHUTTER_SPEEDS = [(133 * cd, label) for cd, label in
                  ((4, "1/15"), (8, "1/8"), (10, "1/6"), (12, "1/5"),
                   (15, "1/4"), (20, "1/3"), (25, "1/2.5"))]


def shutter_label(exposure):
    """'1/15' ... for an exposure value (the nearest shutter speed)."""
    return min(SHUTTER_SPEEDS, key=lambda sp: abs(sp[0] - exposure))[1]


# White balance: gains that make a grey card neutral under ~6500 K light, measured on
# this camera (photo of a screen); other temperatures are derived with a blackbody model.
WB_REFERENCE_K = 6500
WB_REFERENCE_GAINS = (1 / 0.6545, 1.0, 1 / 0.6395)


def kelvin_to_rgb(kelvin):
    """Approximate colour of a light source (blackbody, Tanner Helland's fit), 0-255."""
    import math
    t = max(1000, min(40000, kelvin)) / 100.0
    if t <= 66:
        r = 255.0
        g = 99.4708025861 * math.log(t) - 161.1195681661
        b = 0.0 if t <= 19 else 138.5177312231 * math.log(t - 10) - 305.0447927307
    else:
        r = 329.698727446 * ((t - 60) ** -0.1332047592)
        g = 288.1221695283 * ((t - 60) ** -0.0755148492)
        b = 255.0
    return [min(255.0, max(1.0, c)) for c in (r, g, b)]


# ISO: the sensor's own gain goes 0..31; above that, extra steps multiply the image
# digitally (like the "extended ISO" of a camera: brighter, but no new detail).
SENSOR_GAIN_MAX = 31
DIGITAL_ISO_STEPS = [1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 3.5, 4.0]
ISO_MAX = SENSOR_GAIN_MAX + len(DIGITAL_ISO_STEPS)


def split_iso(value):
    """Slider value -> (sensor gain 0..31, digital multiplier)."""
    value = max(0, min(ISO_MAX, int(value)))
    if value <= SENSOR_GAIN_MAX:
        return value, 1.0
    return SENSOR_GAIN_MAX, DIGITAL_ISO_STEPS[value - SENSOR_GAIN_MAX - 1]


def channel_gains(kelvin, tint=0, iso=0):
    """R, G, B multipliers for the image: white balance + tint + digital ISO."""
    r, g, b = wb_gains(kelvin)
    g *= 1.0 - max(-100, min(100, tint)) * 0.003        # +100 = magenta (less green), -100 = green
    digital = split_iso(iso)[1]
    return (r * digital, g * digital, b * digital)


def wb_gains(kelvin):
    """Channel gains (R, G, B) for light of this colour temperature; green = 1."""
    ref = kelvin_to_rgb(WB_REFERENCE_K)
    cur = kelvin_to_rgb(kelvin)
    gains = [WB_REFERENCE_GAINS[c] * ref[c] / cur[c] for c in range(3)]
    return tuple(g / gains[1] for g in gains)


class MacSource:
    """Webcam frames from the IOKit helper (macOS): the helper decodes and encodes JPEG itself."""

    name = "macOS (IOKit)"

    def __init__(self):
        self.lib = iokit_library()
        self.w, self.h = 640, 480
        self.mirror = True
        self._jbuf = ctypes.create_string_buffer(1024 * 1024)
        self._fid = ctypes.c_uint(0)

    def start(self, exposure, gain):
        rc = self.lib.vc_open(VENDOR_ID, PRODUCT_ID)
        if rc != 0:
            if rc == -1:
                raise CameraError("Camera not found. Check that it is on, plugged in, and shows \"PC\".")
            raise CameraError(f"USB: {IOKIT_OPEN_STEPS.get(rc, rc)} (IOKit 0x{self.lib.vc_last_error():08x}).")
        rc = self.lib.vc_cam_start(exposure, gain)
        if rc != 0:
            self.lib.vc_close()
            raise CameraError(f"Could not start the webcam mode (code {rc}, IOKit 0x{self.lib.vc_last_error():08x}).\n"
                              "Unplug the camera, switch it off and on, plug it back in and try again.")
        log(f"Webcam started (IOKit), sensor id {self.lib.vc_cam_sensor_id():06x}", quiet=True)

    def next_jpeg(self):
        """A new frame as JPEG, or None if there is no new frame yet."""
        n = self.lib.vc_cam_jpeg(self._jbuf, len(self._jbuf), int(self.mirror), 85, 0, ctypes.byref(self._fid))
        return self._jbuf.raw[:n] if n > 0 else None

    def last_rgb(self):
        """The last decoded frame as RGB bytes (mirror applied), or None."""
        buf = ctypes.create_string_buffer(self.w * self.h * 3)
        n = self.lib.vc_cam_last_rgb(buf, len(buf))
        return buf.raw[:n] if n > 0 else None

    def set_controls(self, exposure, gain):
        self.lib.vc_cam_set(exposure, gain)

    def set_wb(self, gains):
        self.lib.vc_cam_set_wb(*gains)

    def stop(self):
        self.lib.vc_cam_stop()
        self.lib.vc_close()


# ---- Linux: kernel driver (gspca_mr97310a) + libv4l2 (decodes the camera's format)

class _V4L2PixFormat(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint32) for n in
                ("width", "height", "pixelformat", "field", "bytesperline", "sizeimage",
                 "colorspace", "priv", "flags", "ycbcr_enc", "quantization", "xfer_func")]


class _V4L2FmtUnion(ctypes.Union):
    _fields_ = [("pix", _V4L2PixFormat), ("raw", ctypes.c_uint8 * 200), ("_align", ctypes.c_void_p)]


class _V4L2Format(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("fmt", _V4L2FmtUnion)]


class _V4L2Control(ctypes.Structure):
    _fields_ = [("id", ctypes.c_uint32), ("value", ctypes.c_int32)]


def _iowr(nr, size):
    return (3 << 30) | (size << 16) | (ord("V") << 8) | nr


VIDIOC_S_FMT = _iowr(5, ctypes.sizeof(_V4L2Format))
VIDIOC_S_CTRL = _iowr(28, ctypes.sizeof(_V4L2Control))
V4L2_BUF_TYPE_VIDEO_CAPTURE = 1
V4L2_PIX_FMT_RGB24 = ord("R") | (ord("G") << 8) | (ord("B") << 16) | (ord("3") << 24)
V4L2_CID_EXPOSURE = 0x00980911
V4L2_CID_GAIN = 0x00980913
V4L2_CID_AUTO_WHITE_BALANCE = 0x0098090C
V4L2_CID_AUTOGAIN = 0x00980912
LINUX_WEBCAM_MODULE = "gspca_mr97310a"


def linux_video_node():
    """/dev/videoN of the ViviCam (kernel driver bound), or None."""
    import glob
    for d in sorted(glob.glob("/sys/class/video4linux/video*")):
        p = os.path.realpath(os.path.join(d, "device"))
        while p and p != "/":
            vid = os.path.join(p, "idVendor")
            if os.path.exists(vid):
                try:
                    with open(vid) as f:
                        v = f.read().strip().lower()
                    with open(os.path.join(p, "idProduct")) as f:
                        pr = f.read().strip().lower()
                except OSError:
                    break
                if (v, pr) == (f"{VENDOR_ID:04x}", f"{PRODUCT_ID:04x}"):
                    return "/dev/" + os.path.basename(d)
                break
            p = os.path.dirname(p)
    return None


def linux_prepare_webcam(timeout=8.0):
    """Load the kernel webcam driver, give it the camera back, and wait for /dev/videoN."""
    node = linux_video_node()
    if node:
        return node
    is_root = os.geteuid() == 0
    if is_root:
        res = subprocess.run(["modprobe", LINUX_WEBCAM_MODULE], capture_output=True, text=True)
        log(f"modprobe {LINUX_WEBCAM_MODULE}: rc={res.returncode} {res.stderr.strip()}", quiet=True)
        # If the camera was used for photos, its interface is still free: hand it back to the driver.
        if usb is not None:
            try:
                dev = find_device()
                if dev is not None and not dev.is_kernel_driver_active(0):
                    dev.attach_kernel_driver(0)
                    log("Kernel webcam driver re-attached.", quiet=True)
            except Exception as e:                       # pyusb raises several types here
                log(f"attach_kernel_driver: {e}", quiet=True)
    t0 = time.time()
    while time.time() - t0 < timeout:
        node = linux_video_node()
        if node:
            return node
        time.sleep(0.25)
    if not is_root:
        raise CameraError("The webcam driver is not active. Run the tool with sudo:\n"
                          "    sudo python3 " + os.path.basename(sys.argv[0]))
    raise CameraError("The camera did not show up as a webcam.\n"
                      "Unplug it, plug it back in (screen shows \"PC\"), wait 3 seconds and try again.")


class _JpegEncoder:
    """RGB -> JPEG: Pillow if installed, else a long-running ffmpeg process."""

    def __init__(self, w, h, on_jpeg):
        self.w, self.h, self.on_jpeg = w, h, on_jpeg
        self.proc = None
        self.pil = None
        try:
            from PIL import Image
            self.pil = Image
            return
        except ImportError:
            pass
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            raise CameraError("The Linux webcam needs ffmpeg (or Pillow) to show the image:\n"
                              "    sudo apt install ffmpeg")
        import threading
        cmd = [ffmpeg, "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
               "-s", f"{w}x{h}", "-i", "-", "-f", "image2pipe", "-c:v", "mjpeg", "-q:v", "4",
               "-flush_packets", "1", "-"]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        buf = bytearray()
        out = self.proc.stdout
        while True:
            chunk = out.read1(65536) if hasattr(out, "read1") else out.read(4096)
            if not chunk:
                return
            buf += chunk
            while True:
                start = buf.find(b"\xff\xd8")
                if start < 0:
                    buf.clear()
                    break
                end = buf.find(b"\xff\xd9", start + 2)
                if end < 0:
                    if start:
                        del buf[:start]
                    break
                self.on_jpeg(bytes(buf[start:end + 2]))
                del buf[:end + 2]

    def encode(self, rgb):
        if self.pil is not None:
            import io
            bio = io.BytesIO()
            self.pil.frombytes("RGB", (self.w, self.h), bytes(rgb)).save(bio, "JPEG", quality=85)
            self.on_jpeg(bio.getvalue())
            return
        try:
            self.proc.stdin.write(rgb)
            self.proc.stdin.flush()
        except (OSError, ValueError):
            pass

    def close(self):
        if self.proc:
            try:
                self.proc.stdin.close()
                self.proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()


def mirror_rgb(rgb, w, h):
    """Flip an RGB image horizontally."""
    stride = w * 3
    rev = bytearray(len(rgb))
    for y in range(h):
        rev[y * stride:(y + 1) * stride] = rgb[y * stride:(y + 1) * stride][::-1]   # BGR, mirrored
    out = bytearray(len(rgb))
    out[0::3] = rev[2::3]
    out[1::3] = rev[1::3]
    out[2::3] = rev[0::3]
    return out


class LinuxSource:
    """Webcam frames from the Linux kernel driver, decoded to RGB by libv4l2."""

    name = "Linux (V4L2)"

    def __init__(self):
        import ctypes.util
        import threading
        path = ctypes.util.find_library("v4l2") or "libv4l2.so.0"
        try:
            self.v4l = ctypes.CDLL(path)
        except OSError:
            raise CameraError("libv4l2 was not found. Install it with:\n    sudo apt install libv4l-0")
        self.v4l.v4l2_open.argtypes = [ctypes.c_char_p, ctypes.c_int]
        self.v4l.v4l2_open.restype = ctypes.c_int
        self.v4l.v4l2_ioctl.argtypes = [ctypes.c_int, ctypes.c_ulong, ctypes.c_void_p]
        self.v4l.v4l2_ioctl.restype = ctypes.c_int
        self.v4l.v4l2_read.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t]
        self.v4l.v4l2_read.restype = ctypes.c_ssize_t
        self.v4l.v4l2_close.argtypes = [ctypes.c_int]
        self.v4l.v4l2_close.restype = ctypes.c_int
        self.fd = -1
        self.w, self.h = 640, 480
        self.mirror = True
        self.running = False
        self.thread = None
        self.enc = None
        self.lock = threading.Lock()
        self._rgb = None
        self._jpeg = None
        self._jpeg_id = 0
        self._given_id = 0
        self._wb_luts = None
        self._pending = None          # sensor setting to apply once frames arrive
        self._streaming = False

    def start(self, exposure, gain):
        import threading
        node = linux_prepare_webcam()
        self.fd = self.v4l.v4l2_open(node.encode(), os.O_RDWR)
        if self.fd < 0:
            raise CameraError(f"Could not open {node} (error {ctypes.get_errno() or '?'}). "
                              "Is another program (guvcview, Cheese, OBS) using the camera?")
        fmt = _V4L2Format()
        fmt.type = V4L2_BUF_TYPE_VIDEO_CAPTURE
        fmt.fmt.pix.width, fmt.fmt.pix.height = 640, 480
        fmt.fmt.pix.pixelformat = V4L2_PIX_FMT_RGB24
        if self.v4l.v4l2_ioctl(self.fd, VIDIOC_S_FMT, ctypes.byref(fmt)) < 0:
            self.v4l.v4l2_close(self.fd)
            self.fd = -1
            raise CameraError("The webcam driver refused the RGB format (libv4l2).")
        self.w, self.h = fmt.fmt.pix.width, fmt.fmt.pix.height
        if fmt.fmt.pix.pixelformat != V4L2_PIX_FMT_RGB24:
            self.v4l.v4l2_close(self.fd)
            self.fd = -1
            raise CameraError("libv4l2 could not convert this camera's images to RGB.")
        # Full manual: switch off libv4l's software auto gain and auto white balance.
        for cid in (V4L2_CID_AUTOGAIN, V4L2_CID_AUTO_WHITE_BALANCE):
            c = _V4L2Control(cid, 0)
            if self.v4l.v4l2_ioctl(self.fd, VIDIOC_S_CTRL, ctypes.byref(c)) < 0:
                log(f"V4L2: control 0x{cid:08x} not available (ok)", quiet=True)
        # The driver ignores settings until the camera streams: apply them after the first frames.
        self._pending = (exposure, gain)
        self.enc = _JpegEncoder(self.w, self.h, self._on_jpeg)
        log(f"Webcam started (V4L2) on {node}, {self.w}x{self.h}, "
            f"JPEG by {'Pillow' if self.enc.pil else 'ffmpeg'}", quiet=True)
        self.running = True
        self.thread = threading.Thread(target=self._capture, daemon=True)
        self.thread.start()

    def _capture(self):
        size = self.w * self.h * 3
        buf = ctypes.create_string_buffer(size)
        errors = 0
        while self.running:
            n = self.v4l.v4l2_read(self.fd, buf, size)
            if n != size:
                errors += 1
                if errors > 50:
                    log("V4L2: too many read errors, stopping the capture.", quiet=True)
                    self.running = False
                    return
                time.sleep(0.02)
                continue
            errors = 0
            if not self._streaming:
                self._streaming = True
                pending, self._pending = self._pending, None
                if pending:
                    for _ in range(SENSOR_WRITE_REPEATS):
                        self.set_controls(*pending)
                        time.sleep(SENSOR_WRITE_GAP_S)
            rgb = buf.raw
            luts = self._wb_luts
            if luts:
                out = bytearray(rgb)
                for c in range(3):
                    out[c::3] = rgb[c::3].translate(luts[c])
                rgb = bytes(out)
            if self.mirror:
                rgb = bytes(mirror_rgb(rgb, self.w, self.h))
            with self.lock:
                self._rgb = rgb
            self.enc.encode(rgb)

    def _on_jpeg(self, data):
        with self.lock:
            self._jpeg = data
            self._jpeg_id += 1

    def next_jpeg(self):
        with self.lock:
            if self._jpeg_id == self._given_id:
                return None
            self._given_id = self._jpeg_id
            return self._jpeg

    def last_rgb(self):
        with self.lock:
            return self._rgb

    def set_wb(self, gains):
        self._wb_luts = [bytes(min(255, int(v * g + 0.5)) for v in range(256)) for g in gains]

    def set_controls(self, exposure, gain):
        if self.fd < 0:
            return
        if not self._streaming:
            self._pending = (exposure, gain)
            return
        # The driver skips a value equal to the current one, so a repeated write would
        # never reach the camera: send a neighbour value first, then the real one.
        exposure, gain = int(exposure), int(gain)
        for cid, val, near in ((V4L2_CID_EXPOSURE, exposure, exposure - 1 if exposure > 0 else 1),
                               (V4L2_CID_GAIN, gain, gain - 1 if gain > 0 else 1)):
            for v in (near, val):
                c = _V4L2Control(cid, v)
                if self.v4l.v4l2_ioctl(self.fd, VIDIOC_S_CTRL, ctypes.byref(c)) < 0:
                    log(f"V4L2: control 0x{cid:08x} = {v} not accepted", quiet=True)

    def stop(self):
        self.running = False
        if self.thread:
            self.thread.join(timeout=2)
        if self.enc:
            self.enc.close()
        if self.fd >= 0:
            self.v4l.v4l2_close(self.fd)
            self.fd = -1


def webcam_source():
    if use_iokit():
        return MacSource()
    if sys.platform.startswith("linux"):
        return LinuxSource()
    raise CameraError("The webcam mode works on macOS and Linux only.")


SENSOR_WRITE_REPEATS = 3     # each sensor setting is sent this many times...
SENSOR_WRITE_GAP_S = 0.12    # ...this far apart


class Webcam:
    """Runs the camera's webcam mode and keeps the latest JPEG (macOS or Linux source)."""

    def __init__(self, settings):
        import threading
        self.settings = settings
        self.src = webcam_source()
        self.lock = threading.Lock()          # serialises calls into the source
        self.cond = threading.Condition()
        # The camera ignores about one sensor write in four while streaming (measured:
        # 12/16 changes applied with one write, 16/16 with three). A background thread
        # sends each new sensor setting SENSOR_WRITE_REPEATS times, so a slider change
        # returns at once and a newer change replaces an older one still being sent.
        self.sensor_cond = threading.Condition()
        self.sensor_target = None
        self.sensor_thread = None
        self.jpeg = None
        self.jpeg_id = 0
        self.frames = 0
        self.fps = 0.0
        self.running = False
        self.thread = None
        self.recorder = None          # "native" or an ffmpeg Popen while recording
        self.record_path = None
        self.record_thread = None
        self.record_frames = 0
        self.record_error = ""
        self.mirror = bool(settings.get("webcam_mirror", True))
        expo = int(settings.get("webcam_exposure", 1000))
        self.exposure = min(SHUTTER_SPEEDS, key=lambda sp: abs(sp[0] - expo))[0]   # snap to a shutter speed
        self.gain = max(0, min(ISO_MAX, int(settings.get("webcam_gain", 25))))
        self.wb = int(settings.get("webcam_wb_kelvin", 6500))
        self.tint = int(settings.get("webcam_tint", 0))
        self.src.mirror = self.mirror
        self.src.set_wb(channel_gains(self.wb, self.tint, self.gain))
        self.ask_save = bool(settings.get("webcam_ask_save", True))

    def set_ask_save(self, on):
        self.ask_save = bool(on)
        self.settings["webcam_ask_save"] = self.ask_save
        save_settings(self.settings)

    def _choose_destination(self, tmp_path, what):
        """Ask where to save tmp_path (if enabled). Returns (final_path or None if cancelled, note)."""
        if not self.ask_save:
            return tmp_path, ""
        start = self.settings.get("webcam_save_folder") or os.path.dirname(tmp_path)
        chosen = ask_save_path(os.path.join(start, os.path.basename(tmp_path)), what)
        if chosen is None:
            return tmp_path, " (no Save window available on this system)"
        if not chosen:
            return None, ""
        ext = os.path.splitext(tmp_path)[1]
        if what == "video" and os.path.splitext(chosen)[1].lower() != ext:
            chosen += ext
        if what == "photo" and os.path.splitext(chosen)[1].lower() not in (".png", ".jpg", ".jpeg"):
            chosen += ext
        os.makedirs(os.path.dirname(chosen) or ".", exist_ok=True)
        self.settings["webcam_save_folder"] = os.path.dirname(chosen)
        save_settings(self.settings)
        return chosen, ""

    def start(self):
        import threading
        self.src.start(self.exposure, split_iso(self.gain)[0])
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        self.sensor_thread = threading.Thread(target=self._sensor_loop, daemon=True)
        self.sensor_thread.start()

    def _sensor_loop(self):
        """Send the latest sensor setting SENSOR_WRITE_REPEATS times, SENSOR_WRITE_GAP_S apart."""
        while True:
            with self.sensor_cond:
                while self.running and self.sensor_target is None:
                    self.sensor_cond.wait()
                if not self.running:
                    return
                target, self.sensor_target = self.sensor_target, None
            for i in range(SENSOR_WRITE_REPEATS):
                with self.lock:
                    self.src.set_controls(*target)
                with self.sensor_cond:
                    if self.sensor_target is not None or not self.running:
                        break                 # a newer setting arrived: send that one instead
                    if i < SENSOR_WRITE_REPEATS - 1:
                        self.sensor_cond.wait(SENSOR_WRITE_GAP_S)
                        if self.sensor_target is not None or not self.running:
                            break

    def _loop(self):
        t0 = time.time()
        count = 0
        while self.running:
            with self.lock:
                data = self.src.next_jpeg()
            if data:
                with self.cond:
                    self.jpeg = data
                    self.jpeg_id += 1
                    self.frames += 1
                    self.cond.notify_all()
                count += 1
                now = time.time()
                if now - t0 >= 1.0:
                    self.fps = count / (now - t0)
                    t0, count = now, 0
            else:
                time.sleep(0.01)

    def wait_frame(self, last_id, timeout=2.0):
        with self.cond:
            if self.jpeg_id == last_id:
                self.cond.wait(timeout)
            return self.jpeg_id, self.jpeg

    def set_controls(self, exposure=None, gain=None, wb=None, tint=None):
        old_sensor = (self.exposure, split_iso(self.gain)[0])
        if exposure is not None:
            self.exposure = max(1, min(4095, int(exposure)))
        if gain is not None:
            self.gain = max(0, min(ISO_MAX, int(gain)))
        if wb is not None:
            self.wb = max(2000, min(12000, int(wb)))
        if tint is not None:
            self.tint = max(-100, min(100, int(tint)))
        sensor = (self.exposure, split_iso(self.gain)[0])
        if sensor != old_sensor:              # only touch the sensor when its settings change
            with self.sensor_cond:
                self.sensor_target = sensor
                self.sensor_cond.notify_all()
        with self.lock:
            self.src.set_wb(channel_gains(self.wb, self.tint, self.gain))
        self.settings["webcam_exposure"] = self.exposure
        self.settings["webcam_gain"] = self.gain
        self.settings["webcam_wb_kelvin"] = self.wb
        self.settings["webcam_tint"] = self.tint
        save_settings(self.settings)

    def set_mirror(self, on):
        self.mirror = bool(on)
        self.src.mirror = self.mirror
        self.settings["webcam_mirror"] = self.mirror
        save_settings(self.settings)

    def _folder(self):
        folder = os.path.join(os.path.expanduser(self.settings["output_folder"]), "Webcam")
        os.makedirs(folder, exist_ok=True)
        fix_owner(folder)
        return folder

    def take_photo(self):
        """Grab the current frame at once, then ask where to save it. Returns a message."""
        with self.lock:
            rgb = self.src.last_rgb() if self.jpeg else None
            jpeg = self.jpeg
        if not rgb:
            return "No frame yet."
        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        default = os.path.join(self._folder(), f"ViviCam55_webcam_{stamp}.png")
        path, note = self._choose_destination(default, "photo")
        if path is None:
            return "Photo not saved (cancelled)."
        if os.path.splitext(path)[1].lower() in (".jpg", ".jpeg"):
            with open(path, "wb") as f:
                f.write(jpeg)
        else:
            write_png(path, rgb, self.src.w, self.src.h)
        fix_owner(path)
        return f"Saved {path}{note}"

    def toggle_recording(self):
        if self.recorder:
            return self.stop_recording()
        import threading
        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H%M%S")
        path = os.path.join(self._folder(), f"ViviCam55_webcam_{stamp}.mp4")
        self.record_frames = 0
        self.record_error = ""
        # 1) ffmpeg (same result on every system)
        ffmpeg = find_ffmpeg()
        if ffmpeg:
            cmd = [ffmpeg, "-loglevel", "error", "-y",
                   "-f", "image2pipe", "-framerate", str(RECORD_FPS), "-c:v", "mjpeg", "-i", "-",
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
                   "-pix_fmt", "yuv420p", "-profile:v", "high", "-tag:v", "avc1",
                   "-r", str(RECORD_FPS), "-movflags", "+faststart", path]
            try:
                self.recorder = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
            except OSError as e:
                self.recorder = None
                log(f"Could not start ffmpeg: {e}", quiet=True)
        # 2) backup on macOS: the built-in H.264 encoder
        if not self.recorder:
            rec = recorder_library()
            if rec is not None:
                rc = rec.vr_start(path.encode("utf-8"), self.src.w, self.src.h, RECORD_FPS, RECORD_BITRATE)
                if rc == 0:
                    self.recorder = "native"
                else:
                    log(f"Native recorder failed ({rc}): {rec.vr_error().decode(errors='replace')}", quiet=True)
        if not self.recorder:
            return f"Could not record: ffmpeg is needed. Install it with:  {ffmpeg_install_hint()}"
        self.record_path = path
        self.record_thread = threading.Thread(target=self._record_loop, args=(self.recorder,), daemon=True)
        self.record_thread.start()
        how = "macOS encoder" if self.recorder == "native" else "ffmpeg"
        log(f"Recording ({how}) to {path}", quiet=True)
        return f"Recording to {path}"

    def _record_loop(self, rec):
        """Feed one frame every 1/RECORD_FPS s (the latest one is repeated if the camera is slower)."""
        native = rec == "native"
        lib = recorder_library() if native else None
        period = 1.0 / RECORD_FPS
        next_t = time.time()
        while self.recorder is rec:
            if native:
                with self.lock:
                    rgb = self.src.last_rgb() if self.jpeg else None
                if rgb:
                    r = lib.vr_push(rgb, self.src.w, self.src.h)
                    if r < 0:
                        self.record_error = lib.vr_error().decode(errors="replace")
                        break
                    self.record_frames += 1
            else:
                data = self.jpeg
                if data:
                    try:
                        rec.stdin.write(data)
                        self.record_frames += 1
                    except (OSError, ValueError):
                        break
            next_t += period
            delay = next_t - time.time()
            if delay > 0:
                time.sleep(delay)
            else:
                next_t = time.time()

    def stop_recording(self):
        rec, self.recorder = self.recorder, None
        if not rec:
            return "Not recording."
        if self.record_thread:
            self.record_thread.join(timeout=2)
            self.record_thread = None
        if rec == "native":
            lib = recorder_library()
            n = lib.vr_stop()
            if n < 0 or self.record_error:
                err = self.record_error or lib.vr_error().decode(errors="replace")
                log("Recorder error: " + err, quiet=True)
                return f"Recording failed: {err}"
        else:
            err = ""
            try:
                rec.stdin.close()
                rec.wait(timeout=30)
                err = rec.stderr.read().decode(errors="replace").strip() if rec.stderr else ""
            except (OSError, subprocess.TimeoutExpired):
                pass
            if rec.returncode not in (0, None):
                log("ffmpeg error: " + err, quiet=True)
                return f"ffmpeg failed: {err[-300:] or rec.returncode}"
        fix_owner(self.record_path)
        secs = self.record_frames / RECORD_FPS
        path, note = self._choose_destination(self.record_path, "video")
        if path is None:
            return f"Kept in {self.record_path} ({secs:.1f} s, H.264 MP4) - Save window cancelled."
        if path != self.record_path:
            import shutil
            try:
                if os.path.exists(path):
                    os.remove(path)        # the Save window already asked to replace it
                shutil.move(self.record_path, path)
                fix_owner(path)
            except OSError as e:
                return f"Could not move the video ({e}). It is in {self.record_path}"
        return f"Saved {path} ({secs:.1f} s, H.264 MP4){note}"

    def stop(self):
        if self.recorder:
            self.stop_recording()
        self.running = False
        with self.sensor_cond:
            self.sensor_cond.notify_all()
        if self.sensor_thread:
            self.sensor_thread.join(timeout=2)
        if self.thread:
            self.thread.join(timeout=2)
        with self.lock:
            self.src.stop()


def make_webcam_handler(cam, port):
    from http.server import BaseHTTPRequestHandler
    from urllib.parse import urlparse, parse_qs

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            log("http: " + (fmt % args), quiet=True)

        def _send(self, code, body, ctype):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj):
            self._send(200, json.dumps(obj).encode(), "application/json")

        def do_GET(self):
            url = urlparse(self.path)
            if url.path in ("/", "/index.html"):
                page = (WEBCAM_PAGE.replace("__PORT__", str(port))
                        .replace("__SHUT__", json.dumps(SHUTTER_SPEEDS))
                        .replace("__NSHUT__", str(len(SHUTTER_SPEEDS) - 1))
                        .replace("__ISOMAX__", str(ISO_MAX))
                        .replace("__DIG__", json.dumps(DIGITAL_ISO_STEPS)))
                self._send(200, page.encode(), "text/html; charset=utf-8")
            elif url.path == "/obs":
                self._send(200, OBS_PAGE.encode(), "text/html; charset=utf-8")
            elif url.path == "/frame.jpg":
                _, data = cam.wait_frame(-1, 0.1)
                if data:
                    self._send(200, data, "image/jpeg")
                else:
                    self._send(503, b"no frame yet", "text/plain")
            elif url.path == "/stream.mjpg":
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=vivicamframe")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Connection", "close")
                self.end_headers()
                last = -1
                try:
                    while cam.running:
                        last, data = cam.wait_frame(last)
                        if not data:
                            continue
                        self.wfile.write(b"--vivicamframe\r\nContent-Type: image/jpeg\r\n"
                                         + f"Content-Length: {len(data)}\r\n\r\n".encode() + data + b"\r\n")
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass
                self.close_connection = True
            elif url.path == "/api/status":
                self._json({"fps": cam.fps, "frames": cam.frames, "recording": bool(cam.recorder),
                            "mirror": cam.mirror, "exposure": cam.exposure, "gain": cam.gain, "wb": cam.wb, "tint": cam.tint,
                            "ask_save": cam.ask_save})
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):
            url = urlparse(self.path)
            q = parse_qs(url.query)
            if url.path == "/api/photo":
                self._json({"message": cam.take_photo()})
            elif url.path == "/api/record":
                self._json({"message": cam.toggle_recording()})
            elif url.path == "/api/asksave":
                cam.set_ask_save(q.get("on", ["1"])[0] == "1")
                self._json({"message": "ok"})
            elif url.path == "/api/mirror":
                cam.set_mirror(q.get("on", ["1"])[0] == "1")
                self._json({"message": "ok"})
            elif url.path == "/api/controls":
                cam.set_controls(q.get("exposure", [None])[0], q.get("gain", [None])[0],
                                 q.get("wb", [None])[0], q.get("tint", [None])[0])
                sensor, digital = split_iso(cam.gain)
                iso = f"{sensor}" + (f" + digital x{digital:g}" if digital > 1 else "")
                self._json({"message": f"Shutter {shutter_label(cam.exposure)} s, ISO {iso}, "
                                       f"white balance {cam.wb} K, tint {cam.tint}"})
            else:
                self._send(404, b"not found", "text/plain")

    return Handler


def open_url(url):
    """Open a page in the user's browser (as the real user when running under sudo)."""
    if REAL_UID is not None:
        run_as_user(["xdg-open", url], wait=False)
        return
    import webbrowser
    webbrowser.open(url)


def run_webcam(settings, port=8055, open_browser=True):
    from http.server import ThreadingHTTPServer
    import threading

    cam = Webcam(settings)
    print(f"Starting the webcam ({cam.src.name})...")
    cam.start()
    server = None
    for p in range(port, port + 20):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", p), make_webcam_handler(cam, p))
            port = p
            break
        except OSError:
            continue
    if server is None:
        cam.stop()
        raise CameraError("No free local port for the preview server.")
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{port}/"
    print()
    print(f"Live preview : {url}")
    print(f"Video stream : {url}stream.mjpg   (OBS: Media Source, untick \"Local File\")")
    print(f"OBS page     : {url}obs           (OBS: Browser source)")
    print(f"Photos/videos: {os.path.join(os.path.expanduser(settings['output_folder']), 'Webcam')}")
    print()
    if open_browser:
        open_url(url)
    try:
        ask("Press Enter here to stop the webcam...")
    except KeyboardInterrupt:
        pass
    finally:
        print("Stopping the webcam...")
        server.shutdown()
        cam.stop()
        print(f"Stopped ({cam.frames} frames).")


run_webcam_mac = run_webcam   # older name


# ------------------------------------------------------------------ actions

def human_size(n):
    return f"{n / 1024:.0f} KB"


def action_auto_detect():
    if use_iokit():
        present = iokit_library().vc_present(VENDOR_ID, PRODUCT_ID)
        print("Model                          Port")
        print("----------------------------------------------------------")
        if not present:
            print("(no ViviCam 55 found)")
            return False
        print("Vivitar ViviCam 55             usb (IOKit)")
        return True
    dev = find_device()
    print("Model                          Port")
    print("----------------------------------------------------------")
    if dev is None:
        print("(no ViviCam 55 found)")
        return False
    print(f"Vivitar ViviCam 55             usb:{dev.bus:03d},{dev.address:03d}")
    return True


def action_summary():
    with Session() as s:
        in_clips = clip_entries(s.info)
        photos = [p for p in s.photos() if p["index"] not in in_clips]
        clips = find_clips(s.info)
    print("Camera summary:")
    print("  Model : Vivitar ViviCam 55 (Mars MR97310, 8 MB SDRAM)")
    print(f"  Photos: {len(photos)}")
    print(f"  Clips : {len(clips)}" + (f" ({sum(b - a + 1 for a, b in clips)} frames)" if clips else ""))
    if photos:
        sizes = sorted({f"{p['width']}x{p['height']}" for p in photos if not p["sound"]})
        print(f"  Sizes : {', '.join(sizes)}")
    print("  Note  : photos can be lost when the batteries are out for long or run flat.")


def action_list_files():
    with Session() as s:
        photos = s.photos()
        info = bytes(s.info)
    if not photos:
        print("There is no file in the camera.")
        return
    clips = find_clips(info)
    clip_of = {}
    for c, (first, last) in enumerate(clips):
        for k in range(first, last + 1):
            clip_of[k] = c + 1
    print(f"There {'is' if len(photos) == 1 else 'are'} {len(photos)} file{'' if len(photos) == 1 else 's'} in the camera:")
    print(f"{'#':<5} {'name':<13} {'kind':<18} {'size':>7}   "
          f"{'code':<4} {'addr 1-3':<8} {'size 4-6':<8} 7     clip")
    for p in photos:
        kind = "sound" if p["sound"] else f"{p['width']}x{p['height']}" + (" compressed" if p["compressed"] else "")
        e = entry_bytes(info, p["index"])
        raw = f"{e[0]:02x}   {e[1:4].hex(' ')} {e[4:7].hex(' ')} {e[7]:02x}"
        clip = f"clip {clip_of[p['index']]}" if p["index"] in clip_of else ""
        print(f"#{p['index'] + 1:<4} {p['name']}.png   {kind:<18} {human_size(p['size']):>7}   {raw}    {clip}")
    print("\nTable bytes: code = resolution (low nibble) + 0x20 compressed + 0x40 clip frame")
    print("+ 0x80 toggles between files; addr 1-3 = memory address; size 4-6 = data size")
    print("(little endian); 7 = changes with every frame.")
    if clips:
        for c, (first, last) in enumerate(clips):
            print(f"Clip {c + 1}: entries #{first + 1} to #{last + 1} ({last - first + 1} frames)")
    else:
        print("No clip in the camera (no entry has the clip flag 0x40 in its code).")
        print("If you know which entries form the clip, use:  --clip-video --frames FIRST-LAST")


def choose_folder_mac(default, what="photos"):
    """Finder 'Choose a folder' window. Returns a path, "" if cancelled, None if unavailable."""
    if sys.platform != "darwin":
        return None
    default = default if os.path.isdir(default) else os.path.expanduser("~")
    script = (f'POSIX path of (choose folder with prompt "Where should the ViviCam 55 {what} go?" '
              f'default location (POSIX file "{default}"))')
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    except OSError:
        return None
    if res.returncode != 0:
        return "" if "-128" in res.stderr else None   # -128 = user cancelled
    return res.stdout.strip().rstrip("/") or None


def ask_download_folder(settings, what="photos"):
    """Ask where to put the photos (every time). Returns a folder, or None to cancel."""
    default = os.path.expanduser(settings["output_folder"])
    print(f"Where should the {what} go?")
    if sys.platform == "darwin":
        print("  (a Finder window is open - pick a folder, or Cancel to type a path here)")
        picked = choose_folder_mac(default, what)
        if picked:
            folder = picked
        else:
            folder = None
    else:
        folder = None
    if not folder:
        answer = ask(f"Folder (you can drag one here) [Enter = {default}, q = cancel]: ")
        if answer.lower() == "q":
            return None
        folder = " ".join(split_paths(answer)) if answer else default
    folder = os.path.abspath(os.path.expanduser(folder))
    os.makedirs(folder, exist_ok=True)
    fix_owner(folder)
    settings["output_folder"] = folder   # proposed by default next time
    save_settings(settings)
    return folder


def unique_path(folder, name, ext):
    """folder/name.ext, or folder/name_2.ext, _3... if it already exists."""
    path = os.path.join(folder, name + ext)
    n = 2
    while os.path.exists(path):
        path = os.path.join(folder, f"{name}_{n}{ext}")
        n += 1
    return path


def action_get_all_files(settings, folder=None):
    if folder is None:
        folder = ask_download_folder(settings)
        if folder is None:
            print("Download cancelled.")
            return None
    os.makedirs(folder, exist_ok=True)
    with Session() as s:
        in_clips = clip_entries(s.info)
        photos = [p for p in s.photos() if not p["sound"] and p["index"] not in in_clips]
        n_clips = len(find_clips(s.info))
        if not photos:
            print("There is no photo in the camera"
                  + (f" (only {n_clips} video clip(s): use 'Make a video from a clip')." if n_clips else "."))
            return None
        print(f"Downloading {len(photos)} photo(s) to {folder}"
              + (f"  (video clips skipped: {n_clips})" if n_clips else ""))
        saved = 0
        for i, p in enumerate(photos):
            print(f"  [{i + 1}/{len(photos)}] {p['name']} ...", end="", flush=True)
            data = s.download(p)
            if data is None:
                print(" could not find the start of this photo, skipped.")
                continue
            png_path = unique_path(folder, p["name"], ".png")
            base = os.path.splitext(png_path)[0]
            if settings["keep_raw"]:
                raw = bytearray(data[:p["size"]])
                raw[6] = (raw[6] & 0xF0) | p["res"]
                with open(base + ".raw", "wb") as f:
                    f.write(raw)
            if settings["keep_dng"]:
                write_dng(base + ".dng", photo_bayer(data, p["width"], p["height"], p["compressed"]),
                          p["width"], p["height"], settings["bayer"])
            rgb = render(data, p["width"], p["height"], p["compressed"],
                         settings["bayer"], settings["white_balance"])
            write_png(png_path, rgb, p["width"], p["height"])
            saved += 1
            print(" saved.")
    fix_owner(folder)
    print(f"Done: {saved} photo(s) in {folder}")
    if saved and sys.platform == "darwin":
        print(f"Tip: open the folder with:  open \"{folder}\"")
    return folder


# ------------------------------------------------------------- video clips

DEFAULT_CLIP_FPS = 10        # the table and frame headers hold no frame rate; 10 fps looks right on a real clip
CLIP_BITRATE_PER_PIXEL = 8   # H.264 bit rate = width x height x this (2.5 Mbit/s at 640x480)


def header_report(headers):
    """Describe the 12-byte frame headers of a clip: constant bytes, varying bytes."""
    lines = []
    for i in range(12):
        vals = sorted({h[i] for h in headers})
        if len(vals) == 1:
            lines.append(f"    byte {i:2d}: always {vals[0]:02x} ({vals[0]})")
        else:
            lines.append(f"    byte {i:2d}: varies, {len(vals)} values from {vals[0]:02x} to {vals[-1]:02x}")
    return "\n".join(lines)


def clip_fps_hint(info, first, last):
    """A frame rate suggested by the photo table, or None.
    Byte 7 of each entry is undocumented: if it is the same for every frame
    of the clip, differs from the photos, and is a plausible frame rate, it
    is offered as a hint (never used without asking)."""
    n = num_pics(info)
    clip_b7 = {info[8 * k + 7] for k in range(first, last + 1)}
    other_b7 = {info[8 * k + 7] for k in range(n) if k < first or k > last}
    if len(clip_b7) == 1:
        v = next(iter(clip_b7))
        if 5 <= v <= 30 and v not in other_b7:
            return v
    return None


def parse_fps(text, frames, default):
    """'12' (frames per second) or '4s' / '4.5 s' (clip length) -> fps. '' -> default."""
    text = text.strip().lower().replace(",", ".")
    if not text:
        return default
    try:
        if text.endswith("s"):
            seconds = float(text[:-1])
            return max(1.0, min(60.0, frames / seconds))
        return max(1.0, min(60.0, float(text)))
    except (ValueError, ZeroDivisionError):
        raise CameraError(f"Frame rate: give a number (like 10) or a clip length (like 4s), not '{text}'.")


class ClipEncoder:
    """Writes RGB frames to an H.264 MP4: ffmpeg first, the macOS encoder as a backup.
    Offline: every frame is kept (ffmpeg's pipe blocks, the macOS encoder is waited for)."""

    def __init__(self, path, w, h, fps):
        self.path, self.w, self.h, self.fps = path, w, h, fps
        self.how = None
        self.proc = None
        self.lib = None
        ffmpeg = find_ffmpeg()
        if ffmpeg:
            cmd = [ffmpeg, "-loglevel", "error", "-y",
                   "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-framerate", f"{fps:g}", "-i", "-",
                   "-c:v", "libx264", "-preset", "medium", "-crf", "18",
                   "-pix_fmt", "yuv420p", "-profile:v", "high", "-tag:v", "avc1",
                   "-movflags", "+faststart", path]
            try:
                self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
                self.how = "ffmpeg"
                return
            except OSError as e:
                log(f"Could not start ffmpeg: {e}", quiet=True)
        bitrate = w * h * CLIP_BITRATE_PER_PIXEL
        rate = int(round(fps))
        if abs(fps - rate) < 0.01:
            self.lib = recorder_library()
            if self.lib is not None:
                rc = self.lib.vr_start_offline(path.encode("utf-8"), w, h, rate, bitrate)
                if rc == 0:
                    self.how = "macOS encoder (ffmpeg not found)"
                    return
                log(f"Native recorder failed ({rc}): {self.lib.vr_error().decode(errors='replace')}", quiet=True)
                self.lib = None
        raise CameraError("Could not make the video: ffmpeg is needed.\n"
                          f"Install it with:  {ffmpeg_install_hint()}")

    def push(self, rgb):
        rgb = bytes(rgb)
        if self.lib is not None:
            r = self.lib.vr_push_wait(rgb, self.w, self.h, 10000)
            if r != 1:
                raise CameraError(f"Video encoder error: {self.lib.vr_error().decode(errors='replace')}")
            return
        try:
            self.proc.stdin.write(rgb)
        except (OSError, ValueError):
            err = self.proc.stderr.read().decode(errors="replace").strip() if self.proc.stderr else ""
            raise CameraError(f"ffmpeg stopped: {err[-300:]}")

    def finish(self):
        if self.lib is not None:
            n = self.lib.vr_stop()
            if n < 0:
                raise CameraError(f"Could not finish the video: {self.lib.vr_error().decode(errors='replace')}")
            return
        err = ""
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=120)
            err = self.proc.stderr.read().decode(errors="replace").strip() if self.proc.stderr else ""
        except (OSError, subprocess.TimeoutExpired):
            pass
        if self.proc.returncode != 0:
            log("ffmpeg error: " + err, quiet=True)
            raise CameraError(f"ffmpeg failed: {err[-300:] or self.proc.returncode}")

    def abort(self):
        try:
            if self.lib is not None:
                self.lib.vr_stop()
            elif self.proc is not None:
                self.proc.kill()
        except Exception:
            pass
        try:
            os.remove(self.path)
        except OSError:
            pass


def choose_clips(info, frames_arg, interactive, clip_arg=None):
    """Return the clips to convert: a list of (first, last) 0-based entries, or None to cancel.
    clip_arg: None, a number (1, 2...) or "all"."""
    n = num_pics(info)
    if frames_arg:
        return [parse_frame_range(frames_arg, n)]
    clips = find_clips(info)
    if clip_arg is not None:
        if str(clip_arg).lower() == "all":
            if not clips:
                raise CameraError("No clip recognised in the photo table.")
            return clips
        try:
            k = int(clip_arg)
        except ValueError:
            raise CameraError(f"--clip takes a number or 'all', not '{clip_arg}'.")
        if not 1 <= k <= len(clips):
            raise CameraError(f"There is no clip {k} (the camera has {len(clips)}).")
        return [clips[k - 1]]
    if not clips:
        msg = ("No clip recognised in the photo table.\n"
               "Run --list-files to see the table, then give the frames with --frames FIRST-LAST.")
        if not interactive:
            raise CameraError(msg)
        print(msg.splitlines()[0])
        answer = ask(f"Frames of the clip, like 12-47 (1 to {n}) [Enter = cancel]: ")
        if not answer or answer.lower() == "q":
            return None
        return [parse_frame_range(answer, n)]
    if len(clips) == 1:
        return clips
    if not interactive:
        print(f"{len(clips)} clips found: converting all of them (choose one with --clip N).")
        return clips
    for c, (first, last) in enumerate(clips):
        print(f"  {c + 1}) entries #{first + 1} to #{last + 1} ({last - first + 1} frames)")
    print("  a) All clips (one MP4 each)")
    answer = ask(f"Which clip? [1-{len(clips)}, a = all, Enter = all, q = cancel]: ").lower()
    if answer == "q":
        return None
    if answer in ("", "a", "all"):
        return clips
    try:
        k = int(answer)
        if not 1 <= k <= len(clips):
            raise ValueError
        return [clips[k - 1]]
    except ValueError:
        raise CameraError(f"There is no clip '{answer}'.")


def action_clip_video(settings, folder=None, frames_arg=None, fps_arg=None, interactive=True, clip_arg=None):
    """Download the frames of one or more clips and assemble each into an H.264 MP4."""
    if folder is None:
        folder = ask_download_folder(settings, "videos")
        if folder is None:
            print("Cancelled.")
            return None
    os.makedirs(folder, exist_ok=True)
    done = []
    with Session() as s:
        info = bytes(s.info)
        photos = s.photos()
        chosen = choose_clips(info, frames_arg, interactive, clip_arg)
        if not chosen:
            print("Cancelled.")
            return None

        # One frame rate for the whole batch (the camera records every clip the same way).
        hints = {clip_fps_hint(info, a, b) for a, b in chosen}
        hint = hints.pop() if len(hints) == 1 else None
        default_fps = hint or DEFAULT_CLIP_FPS
        if fps_arg and not fps_arg.strip().lower().endswith("s"):
            fps_text = fps_arg
        elif fps_arg:
            fps_text = fps_arg if len(chosen) == 1 else None
            if fps_text is None:
                print("A clip length (like 4s) only works for one clip: using the default frame rate.")
        elif interactive:
            src = "suggested by the camera's table" if hint else "default"
            extra = ", or clip length like 4s" if len(chosen) == 1 else ""
            fps_text = ask(f"Frame rate in fps{extra} [Enter = {default_fps}, {src}]: ")
        else:
            fps_text = ""

        for c, (first, last) in enumerate(chosen):
            if len(chosen) > 1:
                print(f"\n=== Clip {c + 1}/{len(chosen)} ===")
            path = convert_clip(s, settings, folder, photos, first, last,
                                fps_text or "", default_fps)
            if path:
                done.append(path)
    print()
    if len(done) > 1:
        print(f"Done: {len(done)} videos in {folder}")
    print(f"Frame headers and details: {LOG_PATH}")
    if done and sys.platform == "darwin":
        print(f"Tip: open the folder with:  open \"{folder}\"")
    return done


def convert_clip(s, settings, folder, photos, first, last, fps_text, default_fps):
    """Make one MP4 from table entries first..last (0-based). Returns its path, or None."""
    frames = [p for p in photos[first:last + 1] if not p["sound"]]
    if not frames:
        print(f"Entries #{first + 1} to #{last + 1} contain no picture, skipped.")
        return None
    w, h = frames[0]["width"], frames[0]["height"]
    odd = [p for p in frames if (p["width"], p["height"]) != (w, h)]
    if odd:
        print(f"Warning: {len(odd)} frame(s) are not {w}x{h} and will be skipped.")
        frames = [p for p in frames if (p["width"], p["height"]) == (w, h)]
    fps = parse_fps(fps_text, len(frames), default_fps)
    print(f"Clip: entries #{first + 1} to #{last + 1}, {len(frames)} frames, {w}x{h}, "
          f"{fps:g} fps ({len(frames) / fps:.1f} s)")

    name = f"ViviCam55_clip_{first + 1:03d}-{last + 1:03d}"
    path = unique_path(folder, name, ".mp4")
    frames_dir = None
    if settings["keep_raw"] or settings["keep_dng"]:
        frames_dir = os.path.splitext(path)[0] + "_frames"
        os.makedirs(frames_dir, exist_ok=True)
    enc = ClipEncoder(path, w, h, fps)
    print(f"Encoding with the {enc.how} to {path}")
    headers = []
    written = 0
    last_rgb = None
    try:
        for i, p in enumerate(frames):
            print(f"  [{i + 1}/{len(frames)}] {p['name']} ...", end="", flush=True)
            data = s.download(p)
            if data is None:
                if last_rgb is None:
                    print(" could not find the start of this frame, skipped.")
                    continue
                print(" could not find the start of this frame, previous frame repeated.")
                enc.push(last_rgb)
                written += 1
                continue
            headers.append(bytes(data[:12]))
            if settings["keep_raw"]:
                raw = bytearray(data[:p["size"]])
                raw[6] = (raw[6] & 0xF0) | p["res"]
                with open(os.path.join(frames_dir, p["name"] + ".raw"), "wb") as f:
                    f.write(raw)
            if settings["keep_dng"]:
                write_dng(os.path.join(frames_dir, p["name"] + ".dng"),
                          photo_bayer(data, w, h, p["compressed"]), w, h, settings["bayer"])
            last_rgb = render(data, w, h, p["compressed"], settings["bayer"], settings["white_balance"])
            enc.push(last_rgb)
            written += 1
            print(" ok.")
        if not written:
            raise CameraError("No frame could be downloaded.")
        enc.finish()
    except BaseException:
        enc.abort()
        raise
    if headers:
        log(f"Clip {first + 1}-{last + 1} frame headers (12 bytes):\n" + header_report(headers), quiet=True)
        log("First header: " + hexs(headers[0], 12), quiet=True)
    fix_owner(path, frames_dir)
    print(f"Saved {path} ({written} frames, {written / fps:.1f} s at {fps:g} fps, H.264 MP4)")
    if frames_dir:
        kinds = " + ".join(k for k, on in ((".raw", settings["keep_raw"]), (".dng", settings["keep_dng"])) if on)
        print(f"Frames kept as {kinds} in {frames_dir}")
    return path


def expand_raw_paths(items):
    paths = []
    for item in items:
        item = os.path.expanduser(item)
        if os.path.isdir(item):
            paths += sorted(os.path.join(item, f) for f in os.listdir(item) if f.lower().endswith(".raw"))
        else:
            paths.append(item)
    return paths


def action_decode(items, settings):
    paths = expand_raw_paths(items)
    if not paths:
        print("No .raw file found.")
        return
    for path in paths:
        try:
            decode_raw_file(path, settings["bayer"], settings["white_balance"], settings["keep_dng"])
        except OSError as e:
            print(f"{path}: {e}")


def action_webcam(settings, port=8055):
    if use_iokit() or sys.platform.startswith("linux"):
        run_webcam(settings, port)
        return
    print("The webcam mode is only available on macOS and Linux.")


# --------------------------------------------------------------------- menu

def split_paths(text):
    """Split typed or dragged paths. On Windows, backslashes are path separators
    (shlex's POSIX mode would eat them), so only quotes are handled there."""
    if os.name == "nt":
        return [t[1:-1] if len(t) > 1 and t[0] == t[-1] and t[0] in "\"'" else t
                for t in shlex.split(text, posix=False)]
    return shlex.split(text)


def clear_screen():
    if sys.stdout.isatty():
        os.system("cls" if os.name == "nt" else "clear")


def ask(prompt):
    try:
        return input(prompt).strip()
    except EOFError:
        return "q"


def pause():
    ask("\nPress Enter to go back to the menu...")


def camera_status_line():
    try:
        with Session() as s:
            in_clips = clip_entries(s.info)
            n = len([p for p in s.photos() if not p["sound"] and p["index"] not in in_clips])
            c = len(find_clips(s.info))
        line = f"ViviCam 55 - {n} photo{'s' if n != 1 else ''}"
        if c:
            line += f" and {c} video clip{'s' if c != 1 else ''}"
        return line + " in camera"
    except CameraError as e:
        first = str(e).splitlines()[0]
        return f"ViviCam 55 - not ready ({first})"


def settings_menu(settings):
    while True:
        clear_screen()
        print(BANNER)
        print("Settings")
        print(f"  1) Output folder  : {settings['output_folder']}")
        print(f"  2) Colour mosaic  : {settings['bayer']}   (BGGR is right for the ViviCam 55; "
              f"UNTOUCHED = colours of the first photos)")
        wb_note = "  (ignored with UNTOUCHED)" if settings["bayer"] == UNTOUCHED else ""
        print(f"  3) White balance  : {settings['white_balance']}   (gray / gphoto / none){wb_note}")
        print(f"  4) Keep .raw files: {'yes' if settings['keep_raw'] else 'no'}")
        print(f"  5) Save .dng files: {'yes' if settings['keep_dng'] else 'no'}   "
              "(RAW for Lightroom, Camera Raw, darktable, Preview...)")
        print("  b) Back")
        choice = ask("\nChoice: ").lower()
        if choice == "1":
            path = ask("New output folder (you can drag a folder here): ")
            path = " ".join(split_paths(path)) if path else ""
            if path:
                settings["output_folder"] = os.path.expanduser(path)
        elif choice == "2":
            order = MOSAIC_CHOICES
            settings["bayer"] = order[(order.index(settings["bayer"]) + 1) % len(order)]
        elif choice == "3":
            order = ["gray", "gphoto", "none"]
            settings["white_balance"] = order[(order.index(settings["white_balance"]) + 1) % len(order)]
        elif choice == "4":
            settings["keep_raw"] = not settings["keep_raw"]
        elif choice == "5":
            settings["keep_dng"] = not settings["keep_dng"]
        elif choice in ("b", "q", ""):
            save_settings(settings)
            return
        save_settings(settings)


def menu(settings):
    status = None
    reminder = missing_summary()
    while True:
        clear_screen()
        print(BANNER)
        if status is None:
            print("Looking for the camera...")
            status = camera_status_line()
            clear_screen()
            print(BANNER)
        print(status)
        if reminder:
            print(reminder)
        print("  1) Download all photos")
        print("  2) Make a video from a clip")
        print("  3) Webcam preview")
        print("  4) Re-process .raw files")
        print("  5) Settings (output folder, colours...)")
        print("  r) Refresh")
        print("  q) Quit")
        choice = ask("\nChoice: ").lower()
        try:
            if choice == "1":
                print()
                action_get_all_files(settings)
                status = None
                pause()
            elif choice == "2":
                print()
                action_clip_video(settings)
                status = None
                pause()
            elif choice == "3":
                print()
                action_webcam(settings)
                status = None
                pause()
            elif choice == "4":
                print()
                items = ask("Drag .raw files or a folder here, then press Enter: ")
                if items:
                    action_decode(split_paths(items), settings)
                pause()
            elif choice == "5":
                settings_menu(settings)
            elif choice == "r":
                status = None
            elif choice == "q":
                return
        except CameraError as e:
            print(f"\nError: {e}")
            status = None
            pause()


# --------------------------------------------------------------------- main

def parse_args():
    import argparse
    p = argparse.ArgumentParser(
        prog="SUKR_ViviCam55",
        description="Download photos and video clips from a Vivitar ViviCam 55. Run without options for a menu.")
    p.add_argument("--version", action="version", version=f"SUKR_ViviCam55 v{__version__}")
    p.add_argument("--auto-detect", action="store_true", help="look for a connected camera")
    p.add_argument("--summary", action="store_true", help="show the number of photos")
    p.add_argument("-l", "--list-files", action="store_true", help="list the photos in the camera")
    p.add_argument("-P", "--get-all-files", action="store_true", help="download all photos (video clips are skipped)")
    p.add_argument("--decode", nargs="+", metavar="FILE.raw",
                   help="re-process saved .raw files (or folders) - no camera needed")
    p.add_argument("--clip-video", action="store_true",
                   help="make an H.264 MP4 from a video clip stored in the camera")
    p.add_argument("--clip", metavar="N|all",
                   help="which clip to convert (1, 2... as listed by --list-files), or 'all'")
    p.add_argument("--frames", metavar="FIRST-LAST",
                   help="entries of the clip, as numbered by --list-files (default: the clip found)")
    p.add_argument("--fps", metavar="N|Ns",
                   help=f"clip frame rate, or clip length in seconds like 4s (default: {DEFAULT_CLIP_FPS})")
    p.add_argument("--webcam", action="store_true", help="live webcam preview in the browser (macOS, Linux)")
    p.add_argument("--port", type=int, default=8055, help="local port for the webcam preview (default 8055)")
    p.add_argument("-o", "--folder", help="download into this folder without asking (saved as default)")
    p.add_argument("--bayer", choices=MOSAIC_CHOICES,
                   help="colour mosaic layout (default: BGGR; UNTOUCHED = colours of the first photos)")
    p.add_argument("--wb", choices=["gray", "gphoto", "none"], help="white balance (default: gray)")
    p.add_argument("--no-raw", action="store_true", help="do not keep .raw files")
    p.add_argument("--dng", action="store_true", help="also save .dng files (RAW for photo editors)")
    p.add_argument("--no-dng", action="store_true", help="do not save .dng files")
    p.add_argument("--check", action="store_true",
                   help="show what this computer has and what is missing (with the install command)")
    p.add_argument("--build-mac-helpers", metavar="FOLDER", nargs="?", const="~/Downloads",
                   help="maintainers: compile the macOS helpers (universal) into FOLDER/SUKR_ViviCam55_mac_helpers.json")
    p.add_argument("--backend", choices=["iokit", "libusb"],
                   help="USB backend (default: iokit on macOS, libusb elsewhere). "
                        "WARNING: libusb makes macOS crash with this camera.")
    return p.parse_args()


def ask_yes(question, default=True):
    if not sys.stdin.isatty():
        return False
    answer = ask(question + (" [Y/n] " if default else " [y/N] ")).lower()
    return default if not answer else answer.startswith(("y", "o"))


def restart_self(prefix=()):
    """Start this tool again (same options), e.g. after installing packages."""
    cmd = list(prefix) + [sys.executable, os.path.abspath(sys.argv[0])] + sys.argv[1:]
    if os.name == "nt":
        sys.exit(subprocess.call(cmd))
    os.execvp(cmd[0], cmd)


LINUX_BLACKLIST = "/etc/modprobe.d/sukr-vivicam55.conf"


def linux_block_webcam_driver():
    """Keep Linux from loading the webcam driver by itself when the camera is plugged
    in: it puts the camera in webcam mode, where it sends no photos until it is
    switched off and on. The tool's webcam mode loads the driver explicitly (a
    blacklist only stops the automatic loading). Undo: delete LINUX_BLACKLIST."""
    if os.geteuid() != 0:
        return
    if not os.path.exists(LINUX_BLACKLIST):
        try:
            with open(LINUX_BLACKLIST, "w") as f:
                f.write("# SUKR_ViviCam55: the Vivitar ViviCam 55 sends no photos once this webcam\n"
                        "# driver has started it. SUKR_ViviCam55 loads it itself for its webcam mode.\n"
                        f"# Remove this file to undo:  sudo rm {LINUX_BLACKLIST}\n"
                        f"blacklist {LINUX_WEBCAM_MODULE}\n")
            subprocess.run(["udevadm", "control", "--reload"], capture_output=True)
            print("Note: Linux's own webcam driver for this camera will no longer start it by itself")
            print("      (it blocks the photo download). SUKR_ViviCam55's webcam mode still works.")
            print(f"      To undo:  sudo rm {LINUX_BLACKLIST}")
            log(f"Wrote {LINUX_BLACKLIST}", quiet=True)
        except OSError as e:
            log(f"Could not write {LINUX_BLACKLIST}: {e}", quiet=True)
    try:
        os.remove("/run/modprobe.d/sukr-vivicam55.conf")     # left by version 27
    except OSError:
        pass


def setup_linux():
    """Linux: run as root (USB access + webcam driver) and install missing packages."""
    import shutil
    import ctypes.util
    if os.geteuid() != 0 and not os.environ.get("SUKR_NO_SUDO"):
        if not shutil.which("sudo"):
            print("Please run SUKR_ViviCam55 as root (it needs USB access).")
            sys.exit(1)
        print("SUKR_ViviCam55 needs administrator rights for the camera (USB + webcam driver).")
        print("Restarting with sudo (it may ask for your password)...")
        restart_self(["sudo"])
    linux_block_webcam_driver()
    missing = []
    if usb is None:
        missing.append("python3-usb")
    if not find_ffmpeg():
        missing.append("ffmpeg")
    if not ctypes.util.find_library("v4l2"):
        missing.append("libv4l-0")
    if not missing:
        return
    print("Missing on this computer: " + ", ".join(missing))
    if not shutil.which("apt-get"):
        print("Install them with your package manager (pyusb, ffmpeg, libv4l), then start again.")
        if "python3-usb" in missing:
            sys.exit(1)
        return
    if not ask_yes("Install them now with apt?"):
        if "python3-usb" in missing:
            sys.exit(1)
        return
    def apt(*packages):
        return subprocess.call(["apt-get", "install", "-y"] + list(packages)) == 0
    ok = apt(*missing)
    if not ok:   # live USB sessions: refresh the lists, enable 'universe', try again
        if shutil.which("add-apt-repository"):
            subprocess.call(["add-apt-repository", "-y", "universe"])
        subprocess.call(["apt-get", "update"])
        ok = apt(*missing)
    if not ok:
        print("The installation failed. Check the internet connection and try again.")
        sys.exit(1)
    print("Installed. Starting again...")
    restart_self()


def setup_windows():
    """Windows: install pyusb + libusb-package (pip) and ffmpeg (winget) if missing."""
    import shutil
    try:
        import libusb_package  # noqa: F401
        have_libusb = True
    except ImportError:
        have_libusb = False
    if usb is None or not have_libusb:
        print("SUKR_ViviCam55 needs two Python packages: pyusb and libusb-package.")
        if not ask_yes("Install them now with pip?"):
            sys.exit(1)
        rc = subprocess.call([sys.executable, "-m", "pip", "install", "--user", "pyusb", "libusb-package"])
        if rc != 0:
            print("pip failed. Try:  py -m pip install pyusb libusb-package")
            sys.exit(1)
        print("Installed. Starting again...")
        restart_self()
    if not find_ffmpeg():
        print("ffmpeg (needed to make MP4 videos) is not installed.")
        if not shutil.which("winget"):
            print("Install it from https://www.gyan.dev/ffmpeg/builds/ (or with winget), then start again.")
        elif ask_yes("Install it now with winget?"):
            subprocess.call(["winget", "install", "-e", "--id", "Gyan.FFmpeg",
                             "--accept-source-agreements", "--accept-package-agreements"])
            if not find_ffmpeg():
                print("ffmpeg will be found after you close this window and start SUKR_ViviCam55 again.")


def setup_mac():
    """macOS: ffmpeg (needed to make MP4 videos), through Homebrew."""
    import shutil
    if find_ffmpeg():
        return
    print("ffmpeg (needed to make MP4 videos) is not installed.")
    brew = shutil.which("brew") or next((b for b in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew")
                                         if os.path.exists(b)), None)
    if brew:
        if ask_yes("Install it now with Homebrew (brew install ffmpeg)?"):
            subprocess.call([brew, "install", "ffmpeg"])
        return
    print("Install Homebrew first (one line to paste in Terminal, from https://brew.sh):")
    print('  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"')
    print("then:  brew install ffmpeg   and start SUKR_ViviCam55 again.")
    print("(Photos and the webcam work without it; MP4 videos need it.)")
    ask("Press Enter to continue...")


def system_check():
    """What this computer has for SUKR_ViviCam55.
    Returns a list of (name, ok, needed_for, how_to_fix, required)."""
    import shutil
    import ctypes.util
    items = []
    py_ok = sys.version_info >= (3, 7)
    items.append((f"Python {sys.version.split()[0]}", py_ok, "everything",
                  "install Python 3.7 or newer from python.org", True))
    ffmpeg = find_ffmpeg()
    if sys.platform == "darwin":
        clang = shutil.which("clang") is not None and subprocess.run(
            ["xcode-select", "-p"], capture_output=True).returncode == 0
        for kind, label, required in (("iokit", "USB helper", True), ("recorder", "Video encoder", False)):
            pre = MAC_PREBUILT.get(kind)
            ok = (os.path.exists(_helper_path(kind)) or clang
                  or bool(pre and pre.get("source_sha") == _source_digest(_helper_spec(kind)[0])))
            items.append((label, ok, "camera access" if kind == "iokit" else "backup video encoder",
                          "xcode-select --install", required))
        items.append(("ffmpeg", bool(ffmpeg), "MP4 videos (clips, webcam recording)",
                      ffmpeg_install_hint(), True))
    elif sys.platform.startswith("linux"):
        items.append(("Administrator rights", os.geteuid() == 0, "USB access and the webcam driver",
                      "the tool restarts itself with sudo", True))
        items.append(("pyusb (python3-usb)", usb is not None, "photos and clips",
                      "sudo apt install python3-usb", True))
        items.append(("libv4l2 (libv4l-0)", bool(ctypes.util.find_library("v4l2")), "webcam",
                      "sudo apt install libv4l-0", False))
        items.append(("ffmpeg", bool(ffmpeg), "MP4 videos (clips, webcam recording)",
                      "sudo apt install ffmpeg", True))
        try:
            import PIL  # noqa: F401
            pil = True
        except ImportError:
            pil = False
        items.append(("Pillow", pil, "faster webcam preview (ffmpeg is used otherwise)",
                      "sudo apt install python3-pil  (optional)", False))
        items.append(("Save window (zenity)", bool(shutil.which("zenity") or shutil.which("kdialog")),
                      "\"Ask where to save\" in the webcam page", "sudo apt install zenity  (optional)", False))
    elif os.name == "nt":
        try:
            import libusb_package  # noqa: F401
            lp = True
        except ImportError:
            lp = False
        items.append(("pyusb", usb is not None, "photos and clips", "py -m pip install pyusb", True))
        items.append(("libusb-package", lp, "photos and clips", "py -m pip install libusb-package", True))
        items.append(("ffmpeg", bool(ffmpeg), "MP4 videos from clips", "winget install -e --id Gyan.FFmpeg", True))
        items.append(("WinUSB driver (Zadig)", None, "photos and clips",
                      "checked when the camera is used; the tool shows the steps if it is missing", True))
    return items


def action_check():
    print(f"SUKR_ViviCam55 v{__version__} on {sys.platform} - system check\n")
    missing = False
    for name, ok, needed_for, fix, required in system_check():
        mark = "ok " if ok else ("?  " if ok is None else ("MISSING" if required else "missing"))
        print(f"  [{mark:^7}] {name:<24} {needed_for}")
        if ok is False:
            missing = True
            print(f"  {'':9} {'':<24} -> {fix}")
    print("\nEverything needed is there." if not missing else
          "\nUPPERCASE = required; lowercase = only for the feature shown.")


def missing_summary():
    """One line for the menu, or '' if nothing is missing."""
    try:
        names = [f"{n} ({u})" for n, ok, u, fix, _ in system_check()
                 if ok is False and "(optional)" not in fix]
    except Exception:
        return ""
    return ("Missing: " + "; ".join(names) + "  -> run with --check for the fix") if names else ""


def setup_platform(args):
    """First-run checks, skipped for actions that do not need the camera."""
    if args.decode or getattr(args, "build_mac_helpers", None) or getattr(args, "check", False):
        return
    if sys.platform.startswith("linux") and BACKEND != "iokit":
        setup_linux()
    elif os.name == "nt":
        setup_windows()
    elif sys.platform == "darwin":
        setup_mac()


def main():
    global BACKEND
    args = parse_args()
    if args.backend:
        BACKEND = args.backend
    if BACKEND == "iokit" and sys.platform != "darwin":
        print("The iokit backend only exists on macOS.")
        sys.exit(2)
    if args.check:
        action_check()
        return
    if args.build_mac_helpers:
        try:
            action_build_mac_helpers(args.build_mac_helpers)
        except CameraError as e:
            print(f"Error: {e}")
            sys.exit(1)
        return
    setup_platform(args)
    open_log(False)
    settings = load_settings()
    if args.folder:
        settings["output_folder"] = os.path.expanduser(args.folder)
        save_settings(settings)
    if args.bayer:
        settings["bayer"] = args.bayer
    if args.wb:
        settings["white_balance"] = args.wb
    if args.no_raw:
        settings["keep_raw"] = False
    if args.dng:
        settings["keep_dng"] = True
    if args.no_dng:
        settings["keep_dng"] = False

    actions = [args.auto_detect, args.summary, args.list_files, args.get_all_files,
               bool(args.decode), args.webcam, args.clip_video]
    try:
        if not any(actions):
            menu(settings)
        else:
            if args.auto_detect:
                action_auto_detect()
            if args.summary:
                action_summary()
            if args.list_files:
                action_list_files()
            if args.get_all_files:
                action_get_all_files(settings, os.path.expanduser(args.folder) if args.folder else None)
            if args.clip_video:
                action_clip_video(settings, os.path.expanduser(args.folder) if args.folder else None,
                                  args.frames, args.fps, interactive=sys.stdin.isatty(), clip_arg=args.clip)
            if args.decode:
                action_decode(args.decode, settings)
            if args.webcam:
                action_webcam(settings, args.port)
    except CameraError as e:
        print(f"Error: {e}")
        sys.exit(1)
    except KeyboardInterrupt:
        print("\nInterrupted.")
        sys.exit(130)
    finally:
        if _log:
            _log.close()


if __name__ == "__main__":
    main()
