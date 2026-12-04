# SS-Mastering v2.1.0-beta.1

This is a beta. Keep a copy of your original files, and please tell us what works and what breaks.

## How to run
Needs Python 3.9 or newer and Git.

```
git clone https://github.com/tanwirkhalidm/Mastering-Tools.git
cd Mastering-Tools
python3 run.py        # Windows: python run.py
```

The first start downloads the dependencies and takes a few minutes.

## Changes
- Fixed corrupted audio with 24-bit and 32-bit WAV input, and wrong loudness readings
- New true-peak limiter (4x oversampling, -1 dBTP ceiling for WAV and FLAC)
- TPDF dither; 24-bit presets now write real 24-bit files
- New **Compressor** switch, off by default. Additional Gain and Auto Gain work only when it is on
- YouTube target changed to -14 LUFS
- Before/after preview stays in sync when sample rates differ
- Error messages are shown, and invalid input is rejected

## Known limitations
- Input must be stereo WAV
- Linux: preview playback needs PortAudio (`sudo apt install libportaudio2`)
- MP3 export needs FFmpeg, and MP3 encoding can raise peaks slightly above -1 dBTP
- With the compressor off, very dynamic material may end up quieter than the target
- No ready-made app downloads for this beta; run it from source

## Feedback
Open an issue: https://github.com/tanwirkhalidm/Mastering-Tools/issues

---

## Bahasa Indonesia
Versi beta. Simpan salinan file asli. Perbaikan utama: WAV 24/32-bit, limiter true peak, dither, dan tombol Kompresor (default mati). Masukan silakan lewat halaman Issues di atas.
