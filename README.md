```
 _____ _   _ _   ________   _   _ _       _ _____                   _____ _____
/  ___| | | | | / /| ___ \ | | | (_)     (_)  __ \                 |  ___|  ___|
\ `--.| | | | |/ / | |_/ / | | | |___   ___| /  \/ __ _ _ __ ___   |___ \|___ \
 `--. \ | | |    \ |    /  | | | | \ \ / / | |    / _` | '_ ` _ \      \ \   \ \
/\__/ / |_| | |\  \| |\ \  \ \_/ / |\ V /| | \__/\ (_| | | | | | | /\__/ /\__/ /
\____/ \___/\_| \_/\_| \_|  \___/|_| \_/ |_|\____/\__,_|_| |_| |_| \____/\____/
```

# SUKR_ViviCam55

I didn’t know anyone would read this: you must have found an old ViviCam 55!

I found mine at a flea market near Paris. I couldn’t use it at first because its drivers were never updated for modern computers. Claude helped me find a way to get the files off the camera, interpret the raw data, and make the process easy for everyone. I’ve chosen to share all the source code and the script for free, to help the few people who will need it. It may also work with other cameras: the chip of this early-2000s camera (Mars MR97310, USB ID `093a:010f`) was used in tons of old toy cameras.

As mentioned, this script was vibe-coded. I’ve personally tested it on macOS, Windows 11 and Ubuntu.

| Menu | Webcam page | A photo from the camera |
|---|---|---|
| ![Terminal menu](docs/images/menu.png) | ![Webcam in the browser](docs/images/webcam.png) | ![Example photo](docs/images/photo.png) |

## Features

- **Photos**: download every photo as PNG, plus the untouched sensor data as `.raw` and as **`.dng`** (open RAW format for Lightroom, Camera Raw, darktable, RawTherapee, Preview, DaVinci Resolve).
- **Video clips**: the camera stores clips as a run of frames; each clip becomes an **H.264 MP4** (one by one or all at once). Frames can be kept as `.raw` / `.dng`.
- **Webcam** (macOS, Linux): live view in your browser, take photos, record H.264 MP4, a *Save as* window, and full manual shutter speed / ISO / white balance / tint. Works in **OBS** — and through *OBS Virtual Camera* in Photo Booth, FaceTime, Zoom, Teams, Discord…
- **Correct colours**: the camera's colour mosaic is BGGR (libgphoto2 assumes RGGB, which swaps red and blue), with automatic white balance. An `UNTOUCHED` mode reproduces the original libgphoto2 look.
- **Re-process** saved `.raw` files later, without the camera.
- A simple **menu**, or **gphoto2-style options** for scripts.
- **Easy setup**: one file, Python 3 and ffmpeg. `--check` shows what is missing and how to get it, and the tool offers to install it (Homebrew, apt, winget).

> ⚠️ The camera's memory is volatile: photos can be lost when the batteries run flat or stay out for long (a few seconds without them is fine). Download them before changing the batteries.

## Compatibility

| | Photos & clips | Webcam | Notes |
|---|---|---|---|
| **macOS** (tested on macOS 27, Apple Silicon) | ✅ | ✅ | Talks to USB through IOKit (no libusb: it crashes macOS with this camera). Built-in H.264 encoder. |
| **Linux** (tested on Ubuntu, live USB) | ✅ | ✅ | Webcam through the kernel driver `gspca_mr97310a` + libv4l2. |
| **Windows 10/11** (tested on Windows 11) | ✅ | ❌ | Needs the WinUSB driver (Zadig), installed once. |
| **WSL** | ⚠️ | ❌ | Possible with usbipd-win; webcam not supported. |

## Installation

You only need **Python 3** and the script. The tool checks the rest by itself: it tells you what is missing and how to get it (on Linux and Windows it offers to install it for you). To see the full list at any time:

```bash
python3 SUKR_ViviCam55.py --check
```

Turn the camera on and plug it in: its screen shows **PC**.

### macOS

Open **Terminal**, then download and start the tool with this one line:

```bash
curl -L -o ~/SUKR_ViviCam55.py https://raw.githubusercontent.com/beditorm/sukr-vivicam55/main/SUKR_ViviCam55.py && python3 ~/SUKR_ViviCam55.py
```

Next times: `python3 ~/SUKR_ViviCam55.py`

If you downloaded the script with your browser instead, type `python3 ` (with a space), drag the file into the Terminal window and press Enter.

- If Python 3 is missing, macOS offers to install Apple's command line tools (which include it) — accept, then run the line again. Or install Python from [python.org](https://www.python.org/downloads/macos/).
- **ffmpeg** is needed for MP4 videos: the tool offers `brew install ffmpeg` if you have [Homebrew](https://brew.sh), otherwise it shows the two lines to paste. The two small macOS helpers (USB, backup video encoder) are built into the script.
- Saving to Desktop, Documents or Downloads may make macOS ask once whether Terminal can access that folder: accept.

> **Do not use gphoto2 or libusb with this camera on macOS** — they trigger a kernel panic. The tool never uses them on macOS.

### Linux (Ubuntu / Debian)

```bash
python3 SUKR_ViviCam55.py
```

**Start the tool before plugging the camera in.** It restarts itself with `sudo` (needed for USB and the webcam driver), offers to install what is missing (`python3-usb`, `ffmpeg`, `libv4l-0`), stops Ubuntu's automatic camera mounting until the next reboot, and keeps Linux's own webcam driver from starting the camera by itself (see Troubleshooting). Your files stay in your own home folder and belong to you.

On a **live USB** session everything is erased at shutdown: save your photos to another USB drive or disk (`/media/...`).

Optional, to use the camera without `sudo` for photos (`SUKR_NO_SUDO=1 python3 SUKR_ViviCam55.py`):

```bash
sudo cp linux/60-vivicam55.rules /etc/udev/rules.d/ && sudo udevadm control --reload-rules
```

### Windows 10/11 (photos and clips)

1. Install Python 3 from [python.org](https://www.python.org/downloads/windows/) — tick **"Add Python to PATH"** (or `winget install -e --id Python.Python.3.12`).
2. In PowerShell, in the script's folder:
   ```powershell
   py SUKR_ViviCam55.py
   ```
   On first run the tool offers to install `pyusb`, `libusb-package` and `ffmpeg`.
3. Once: give the camera the **WinUSB** driver with [Zadig](https://zadig.akeo.ie): *Options → List All Devices*, pick the device with USB ID **093A 010F**, choose **WinUSB**, click **Replace Driver**, then unplug/replug. (The tool shows these steps if the driver is missing.)

To give the camera back to Windows: Device Manager → right-click the camera → *Uninstall device* (tick *delete the driver*), then unplug/replug.

## Usage

### The menu

Run the script without options:

```
ViviCam 55 - 7 photos and 2 video clips in camera
  1) Download all photos
  2) Make a video from a clip
  3) Webcam preview
  4) Re-process .raw files
  5) Settings (output folder, colours...)
  r) Refresh
  q) Quit
```

| Option | What it does | What you can type |
|---|---|---|
| **1) Download all photos** | Saves every photo (video frames are skipped) as `.png` (+ `.raw`, `.dng`). | Destination: a Finder window opens on macOS; otherwise type a path, **drag a folder** into the terminal, `Enter` = last folder, `q` = cancel. Existing files are never overwritten (`mr001_2.png`…). |
| **2) Make a video from a clip** | One H.264 MP4 per clip; frames kept as `.raw` / `.dng` in `…_frames/`. | Clip: `1`, `2`… or **`a` / `Enter` = all clips**, `q` = cancel. Frame rate: `Enter` = 10 fps, a number like `12`, or a length like `4s` (one clip only). |
| **3) Webcam preview** | Opens `http://127.0.0.1:8055/` in your browser. | `Enter` in the terminal stops the webcam. |
| **4) Re-process .raw files** | Decodes saved `.raw` files again with the current settings (no camera needed). | Drag files or a folder, then `Enter`. |
| **5) Settings** | See below. | The number of the setting to change, `b` = back. |

**Settings** (saved in `~/.sukr_vivicam55.json`):

| Setting | Values |
|---|---|
| 1) Output folder | any folder (drag & drop works) |
| 2) Colour mosaic | `BGGR` (right for this camera), `GBRG`, `GRBG`, `RGGB`, `UNTOUCHED` (original libgphoto2 look) |
| 3) White balance | `gray` (automatic, default), `gphoto` (libgphoto2's), `none` |
| 4) Keep .raw files | yes / no |
| 5) Save .dng files | yes / no |

### The webcam page

- **Take photo** → PNG (or JPEG if you name it `.jpg`)
- **Start / Stop recording** → H.264 MP4, 15 fps, real-time speed
- **Ask where to save** (on by default): a *Save as* window opens after each photo and each recording (Finder on macOS, zenity/kdialog on Linux). Off: files go straight to `<output folder>/Webcam/`. Cancelling a recording's window keeps the video there.
- **Mirror**
- **Full manual controls** (saved between sessions):
  - **Shutter speed** 1/15 – 1/2.5 s (the real speeds of this sensor; 1/15 s is the fastest): how long the sensor collects light for each image. Slower = brighter, but more motion blur and fewer frames per second.
  - **ISO** 0–31: the sensor's own gain (not calibrated to real ISO values); above 31, an *extended* range boosts the image digitally up to ×4 (brighter, noisier, no extra detail). In low light, slow the shutter first, then raise the ISO.
  - **White balance** 2500–10000 K: set it to the colour temperature of the light (≈3200 K tungsten, 5500–6500 K daylight, higher for shade/overcast).
  - **Tint** −100 (green) … +100 (magenta).
- **OBS**: add a *Media Source*, untick *Local File*, input `http://127.0.0.1:8055/stream.mjpg` (or a *Browser* source on `http://127.0.0.1:8055/obs`). Then *Start Virtual Camera* to use it in other apps.

> WhatsApp Desktop does not accept virtual cameras (black image): use web.whatsapp.com in a browser instead.

### Command-line options

```
python3 SUKR_ViviCam55.py [options]
```

| Option | Description |
|---|---|
| *(none)* | Interactive menu |
| `--auto-detect` | Is the camera connected? |
| `--summary` | Number of photos and clips |
| `-l`, `--list-files` | List the files, with the raw table bytes and the clips found |
| `-P`, `--get-all-files` | Download all photos (clips skipped) |
| `--clip-video` | Make MP4 videos from the clips |
| `--clip N` / `--clip all` | Which clip (as numbered by `--list-files`), or all of them |
| `--frames FIRST-LAST` | Use these table entries as a clip, e.g. `--frames 7-23` |
| `--fps N` / `--fps Ns` | Clip frame rate (default 10), or clip length in seconds, e.g. `--fps 4s` |
| `--webcam` | Webcam page in the browser (macOS, Linux) |
| `--port PORT` | Port of the webcam page (default 8055) |
| `-o`, `--folder FOLDER` | Save here without asking (and remember it) |
| `--decode FILE.raw …` | Re-process `.raw` files or folders (no camera needed) |
| `--bayer {BGGR,GBRG,GRBG,RGGB,UNTOUCHED}` | Colour mosaic |
| `--wb {gray,gphoto,none}` | White balance |
| `--no-raw` | Do not keep `.raw` files |
| `--dng` / `--no-dng` | Save / do not save `.dng` files |
| `--backend {iokit,libusb}` | USB backend (default: iokit on macOS, libusb elsewhere). **Never use libusb on macOS.** |
| `--check` | What this computer has and what is missing, with the install command |
| `--version`, `-h` | Version, help |

Examples:

```bash
python3 SUKR_ViviCam55.py -P -o ~/Pictures/ViviCam            # all photos, no questions
python3 SUKR_ViviCam55.py --clip-video --clip all --fps 12     # every clip as MP4
python3 SUKR_ViviCam55.py --decode ~/Pictures/ViviCam --bayer UNTOUCHED
python3 SUKR_ViviCam55.py --webcam --port 9000
```

## Files it creates

| File | Content |
|---|---|
| `mr001.png` | The photo, ready to use |
| `mr001.raw` | Exact data sent by the camera (12-byte header + sensor data) |
| `mr001.dng` | Sensor data as a standard RAW file |
| `ViviCam55_clip_007-023.mp4` | A video clip; its frames in `ViviCam55_clip_007-023_frames/` |
| `Webcam/ViviCam55_webcam_<date>.png / .mp4` | Webcam photos and recordings |
| `~/.sukr_vivicam55.json` | Settings |
| `~/.sukr_vivicam55.log` | Detailed log of the last run (send it when reporting a problem) |
| `~/.sukr_vivicam55_lib/` | macOS only: the two helpers compiled on first run |

## Troubleshooting

| Message | Fix |
|---|---|
| *Camera not found* | Camera on, screen shows **PC**? Try another USB port. Linux: `lsusb` should list `093a:010f`. |
| *Could not claim the camera* (Linux) | Another program holds it (gphoto2, a file manager). Unplug/replug and run again with `sudo`. |
| *The photo table could not be read* | Unplug the camera, switch it off and on with its button (keep the batteries in), plug it back in. On Linux, see below. |
| *clang was not found* (macOS) | `xcode-select --install` |
| *ffmpeg was not found* | macOS: `brew install ffmpeg` · Linux: `sudo apt install ffmpeg` · Windows: `winget install ffmpeg` |
| Webcam image frozen (Linux) | Close the page, unplug/replug the camera, start the webcam again. |

### Linux: "The photo table could not be read"

Linux has a webcam driver for this camera (`gspca_mr97310a`). When the camera is plugged in, Linux loads it by itself and it starts the camera **in webcam mode** — and in that mode the camera still answers but **sends no photos**, until its power is really cut (unplugging the cable is not enough: it runs on its batteries).

So on its first run the tool stops Linux from loading that driver by itself (file `/etc/modprobe.d/sukr-vivicam55.conf`; its own webcam mode still loads the driver when you use it). If the camera was already plugged in before, or after using the webcam mode:

1. unplug the camera;
2. cut its power: switch it off and on, or take the batteries out for a few seconds;
3. plug it back in and choose `r` (Refresh) in the menu.

By hand, the same thing is:

```bash
echo "blacklist gspca_mr97310a" | sudo tee /etc/modprobe.d/vivicam.conf
sudo udevadm control --reload
sudo modprobe -r gspca_mr97310a gspca_main
```

To give Linux its automatic webcam driver back: `sudo rm /etc/modprobe.d/sukr-vivicam55.conf`.

Ubuntu's file manager (gvfs/gphoto2) can also grab the camera when it is plugged in; the tool stops it until the next reboot.

## How it works (short)

- **Photos**: the camera speaks the *Mars MR97310* protocol over USB bulk transfers. Compared with libgphoto2, the script recognises the camera's "idle" packets, bounds every wait (gphoto2 waits forever for a status this camera never sends), aligns each photo on its signature, and uses the BGGR colour mosaic.
- **macOS**: libusb opens the device exclusively, which makes macOS panic with this camera. A small C helper (compiled once with `clang`) uses IOKit with a non-exclusive open instead. The webcam stream (isochronous USB) is decoded in that helper, and recordings use AVFoundation's H.264 encoder.
- **Linux webcam**: the kernel driver `gspca_mr97310a` + libv4l2 (decoding), JPEG via Pillow or ffmpeg.
- **Clips**: frames of a clip have bit `0x40` set in their photo-table entry; bit `0x80` alternates between consecutive files.

## For maintainers

The macOS helpers (C / Objective-C source inside the script) are shipped prebuilt as universal binaries in `MAC_PREBUILT`. After changing their source, rebuild them on a Mac with the command line tools:

```bash
python3 SUKR_ViviCam55.py --build-mac-helpers ~/Downloads
```

and paste the content of `SUKR_ViviCam55_mac_helpers.json` into `MAC_PREBUILT`. A prebuilt helper is only used if it was built from the exact source in the script (hash check); otherwise the tool compiles it locally.

## Credits and licence

This project is released under the **GNU General Public License, version 2 or (at your option) any later version** — see [LICENSE](LICENSE).

It contains ports and adaptations of free software, many thanks to their authors:

- **libgphoto2**, *mars* camlib — photo protocol, photo table, `mars_decompress`, `mars_white_balance`: © 2004–2008 Theodore Kilgore, Amauri Magagna — LGPL-2.1-or-later.
- **Linux kernel**, gspca `mr97310a` driver and `pac_common.h` — webcam start sequence, sensor registers, exposure/gain, frame marker: © 2005–2009 Kyle Guinn, Theodore Kilgore, Hans de Goede, Thomas Kaiser, Michel Xhaard — GPL-2.0-or-later.
- **libv4l** (v4l-utils), `mr97310a` decoder — webcam frame decoding: © 2004–2009 Theodore Kilgore — LGPL-2.1-or-later.

Not affiliated with Vivitar. "Vivitar" and "ViviCam" are trademarks of their owners.

*Vibe-coded by [brucemangeard.com](https://brucemangeard.com)*
